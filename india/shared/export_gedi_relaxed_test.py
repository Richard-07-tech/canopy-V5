"""
Re-export GEDI training tables WITHOUT the relative-error filter (agbd_se/agbd <= 0.5)
for the 8 test tiles from new_features_test_export_manifest.json.

- Reuses the exact existing feature_stack.py and gedi_filters.py grid/logic, with ONLY:
    1) Removed agbd_se/agbd <= 0.5 condition
    2) Added agbd_se_mean column alongside n_shots
- Quota guard: aborts if completed EE export EECU-hours > 140 of 150.
- Hard cap for this 8-tile test: 6.0 EECU-hours (submits 1st tile, waits, extrapolates).
- Does NOT modify any existing exports, models, or outputs.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import ee

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHARED_DIR = PROJECT_ROOT / "india" / "shared"
sys.path.insert(0, str(SHARED_DIR))

from feature_stack import DEFAULT_END, DEFAULT_START, SCALE_M, build_feature_stack  # noqa: E402

EE_PROJECT = "project-c7612198-0a88-4823-8cc"
DRIVE_FOLDER = "canopy_india/gedi_relaxed_test"
QUOTA_GUARD_HOURS = 140.0
TEST_HARD_CAP_HOURS = 6.0
MAX_SLOPE_DEG = 30.0
MIN_SHOTS_PER_CELL = 3
TOTAL_GEDI_TILES_ALL_REGIONS = 123

INPUT_MANIFEST = PROJECT_ROOT / "india" / "outputs" / "new_features_test_export_manifest.json"
OUT_MANIFEST = PROJECT_ROOT / "india" / "outputs" / "gedi_relaxed_test_export_manifest.json"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_bounds(tid: str) -> list[float]:
    lat = float(int(tid[1:3]))
    lon = float(int(tid[5:7]))
    return [lon, lat, lon + 1.0, lat + 1.0]


def get_completed_eecu_hours() -> tuple[float, int]:
    ops = ee.data.listOperations()
    total_s = sum(
        float(op.get("metadata", {}).get("batchEecuUsageSeconds", 0.0))
        for op in ops
        if op.get("done")
    )
    return total_s / 3600.0, len(ops)


def build_gedi_samples_relaxed(tile_geom: ee.Geometry, start: str = DEFAULT_START, end: str = DEFAULT_END) -> ee.FeatureCollection:
    """Exact copy of gedi_filters.build_gedi_samples WITHOUT rel_err <= 0.5, plus agbd_se_mean."""
    dem = ee.Image("NASA/NASADEM_HGT/001").select("elevation")
    slope = ee.Terrain.slope(dem)
    forest = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(10)

    gedi_col = (
        ee.ImageCollection("LARSE/GEDI/GEDI04_A_002_MONTHLY")
        .filterBounds(tile_geom)
        .filterDate(start, end)
    )

    def mask_good_shots(img):
        agbd = img.select("agbd")
        agbd_se = img.select("agbd_se")
        good = (
            img.select("l4_quality_flag").eq(1)
            .And(img.select("degrade_flag").eq(0))
            .And(agbd.gt(0))
            .And(agbd.lte(600))
            .And(slope.lte(MAX_SLOPE_DEG))
            .And(forest.eq(1))
        )
        return ee.Image.cat([agbd.rename("agbd"), agbd_se.rename("agbd_se")]).updateMask(good)

    good_gedi = gedi_col.map(mask_good_shots)

    agbd_sum_25m = good_gedi.select("agbd").sum().unmask(0).rename("agbd_sum")
    se_sum_25m = good_gedi.select("agbd_se").sum().unmask(0).rename("agbd_se_sum")
    shot_cnt_25m = good_gedi.select("agbd").count().unmask(0).rename("n_shots")

    proj_250 = ee.Projection("EPSG:4326").atScale(SCALE_M)
    gedi_proj = gedi_col.first().projection()

    agbd_sum_250 = (
        agbd_sum_25m.setDefaultProjection(gedi_proj)
        .reduceResolution(reducer=ee.Reducer.sum().unweighted(), maxPixels=256)
    )
    se_sum_250 = (
        se_sum_25m.setDefaultProjection(gedi_proj)
        .reduceResolution(reducer=ee.Reducer.sum().unweighted(), maxPixels=256)
    )
    n_shots_250 = (
        shot_cnt_25m.setDefaultProjection(gedi_proj)
        .reduceResolution(reducer=ee.Reducer.sum().unweighted(), maxPixels=256)
    )

    agbd_mean_250 = agbd_sum_250.divide(n_shots_250).rename("agbd_mean")
    agbd_se_mean_250 = se_sum_250.divide(n_shots_250).rename("agbd_se_mean")
    valid_cells = n_shots_250.gte(MIN_SHOTS_PER_CELL)

    feat_stack = build_feature_stack(region=tile_geom, start=start, end=end)
    lonlat = ee.Image.pixelLonLat().rename(["lon", "lat"])

    combined = (
        ee.Image.cat([
            lonlat,
            agbd_mean_250,
            agbd_se_mean_250,
            n_shots_250.rename("n_shots"),
            feat_stack,
        ])
        .updateMask(valid_cells)
        .toFloat()
    )

    return combined.sample(
        region=tile_geom,
        scale=SCALE_M,
        projection=proj_250,
        geometries=False,
        dropNulls=True,
        tileScale=8,
    )


def submit_tile(spec: dict) -> tuple[str, str]:
    reg = spec["region"]
    tid = spec["tile_id"]
    desc = f"{reg}_{tid}_gedi_relaxed"
    tile_geom = ee.Geometry.Rectangle(parse_bounds(tid))
    fc = build_gedi_samples_relaxed(tile_geom)
    task = ee.batch.Export.table.toDrive(
        collection=fc,
        description=desc,
        folder=DRIVE_FOLDER,
        fileNamePrefix=desc,
        fileFormat="CSV",
    )
    task.start()
    return desc, task.id


def find_op_by_desc(desc: str) -> dict | None:
    for op in ee.data.listOperations():
        if op.get("metadata", {}).get("description") == desc:
            return op
    return None


def main() -> None:
    ee.Initialize(project=EE_PROJECT)

    # Quota guard
    used_h, n_ops = get_completed_eecu_hours()
    log(f"QUOTA GUARD: {used_h:.4f} / 150 EECU-hours completed ({n_ops} ops; limit={QUOTA_GUARD_HOURS}).")
    if used_h > QUOTA_GUARD_HOURS:
        raise SystemExit(f"ABORTED: Completed EECU-hours ({used_h:.2f}) exceeds {QUOTA_GUARD_HOURS}.")

    src_manifest = json.loads(INPUT_MANIFEST.read_text(encoding="utf-8"))
    tiles = [
        {"region": t["region"], "tile_id": t["tile_id"], "old_gedi_rows": t["gedi_rows"], "note": t.get("note", "")}
        for t in src_manifest["tasks"]
    ]
    log(f"Loaded {len(tiles)} test tiles from {INPUT_MANIFEST.name}.")

    # Submit 1st tile first and measure exact EECU cost
    first = tiles[0]
    first_desc, first_id = submit_tile(first)
    log(f"Submitted 1st tile: {first_desc} (task_id={first_id}). Polling until completion...")

    t0 = time.time()
    first_state = "UNKNOWN"
    first_eecu_s = 0.0
    op = None
    while True:
        time.sleep(15)
        op = find_op_by_desc(first_desc)
        if op is None:
            continue
        meta = op.get("metadata", {})
        first_state = meta.get("state", "UNKNOWN")
        first_eecu_s = float(meta.get("batchEecuUsageSeconds", 0.0))
        if op.get("done") or first_state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        if time.time() - t0 > 1200:
            raise RuntimeError(f"Timed out waiting for {first_desc} (state={first_state})")

    first_eecu_h = first_eecu_s / 3600.0
    proj_8_h = first_eecu_h * len(tiles)
    log(
        f"1st tile finished: state={first_state} in {time.time() - t0:.1f}s | "
        f"EECU={first_eecu_s:.2f}s ({first_eecu_h:.5f} EECU-h) | "
        f"Projected 8 tiles={proj_8_h:.4f} EECU-h (cap={TEST_HARD_CAP_HOURS} EECU-h)"
    )

    if first_state != "SUCCEEDED":
        raise RuntimeError(f"1st tile FAILED: {op}")

    if proj_8_h > TEST_HARD_CAP_HOURS:
        log(f"STOPPING: Projected 8-tile cost ({proj_8_h:.3f} EECU-h) > hard cap ({TEST_HARD_CAP_HOURS} EECU-h).")
        return

    # Submit remaining 7 tiles straight to cloud queue
    submitted = [
        {
            **first,
            "description": first_desc,
            "task_id": first_id,
            "measured_eecu_seconds": round(first_eecu_s, 2),
        }
    ]
    for spec in tiles[1:]:
        desc, tid_id = submit_tile(spec)
        log(f"  Queued {desc} -> task_id={tid_id}")
        submitted.append({**spec, "description": desc, "task_id": tid_id})

    # Verify queued/completed count via ee.data.listOperations()
    time.sleep(3)
    ops = ee.data.listOperations()
    desc_set = {s["description"] for s in submitted}
    active_states = {"PENDING", "READY", "RUNNING"}
    confirmed_active = 0
    confirmed_done = 0
    op_states = {}
    for o in ops:
        m = o.get("metadata", {})
        d = m.get("description", "")
        if d in desc_set:
            st = m.get("state", "UNKNOWN")
            op_states[d] = st
            if st in active_states:
                confirmed_active += 1
            elif st in ("SUCCEEDED", "COMPLETED"):
                confirmed_done += 1

    proj_all_gedi = {
        "gedi_tiles": TOTAL_GEDI_TILES_ALL_REGIONS,
        "low_eecu_hours": round(first_eecu_h * TOTAL_GEDI_TILES_ALL_REGIONS * 0.75, 2),
        "expected_eecu_hours": round(first_eecu_h * TOTAL_GEDI_TILES_ALL_REGIONS, 2),
        "high_eecu_hours": round(first_eecu_h * TOTAL_GEDI_TILES_ALL_REGIONS * 1.5, 2),
    }

    manifest = {
        "ee_project": EE_PROJECT,
        "quota_guard_completed_eecu_hours_before": round(used_h, 4),
        "drive_folder": DRIVE_FOLDER,
        "expected_file_count": len(submitted),
        "filter_change": "Removed agbd_se/agbd <= 0.5; added agbd_se_mean alongside n_shots",
        "first_tile_cost": {
            "description": first_desc,
            "eecu_seconds": round(first_eecu_s, 2),
            "eecu_hours": round(first_eecu_h, 5),
        },
        "projected_8_tiles_eecu_hours": round(proj_8_h, 4),
        "projected_all_123_gedi_tiles": proj_all_gedi,
        "verification": {
            "submitted": len(submitted),
            "confirmed_active": confirmed_active,
            "confirmed_done": confirmed_done,
            "states": op_states,
        },
        "tasks": submitted,
    }
    OUT_MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log(
        f"VERIFICATION: submitted={len(submitted)} | confirmed_active={confirmed_active} | "
        f"confirmed_done={confirmed_done} | total={confirmed_active + confirmed_done}"
    )
    log(
        f"Projected all {TOTAL_GEDI_TILES_ALL_REGIONS} GEDI tiles: "
        f"low={proj_all_gedi['low_eecu_hours']}h | expected={proj_all_gedi['expected_eecu_hours']}h | "
        f"high={proj_all_gedi['high_eecu_hours']}h"
    )
    log(f"Saved manifest -> {OUT_MANIFEST}")


if __name__ == "__main__":
    main()
