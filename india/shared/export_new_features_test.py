"""
Export 8 test tiles of new input bands (ALOS PALSAR-2 L-band SAR + ETH Global Canopy Height 2020)
from Earth Engine on the EXACT same 250 m EPSG:4326 grid as existing feature tiles.

- Quota guard: aborts if completed EECU-hours (lower bound) > 135 of 150.
- Hard cap for this test: 3.0 EECU-hours. Submits 1st tile first, waits for completion,
  measures exact EECU seconds, extrapolates to 8 tiles, and only queues remaining 7 if <= 3.0 EECU-hours.
- Does NOT modify any existing feature stack, GEDI tables, models, or outputs.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import ee

EE_PROJECT = "project-c7612198-0a88-4823-8cc"
DRIVE_FOLDER = "canopy_india/new_features_test"
SCALE_M = 250
QUOTA_GUARD_HOURS = 135.0
TEST_HARD_CAP_HOURS = 3.0

PALSAR_ID = "JAXA/ALOS/PALSAR/YEARLY/SAR_EPOCH"
PALSAR_YEARS = (2019, 2023)
CHM_ID = "users/nlang/ETH_GlobalCanopyHeight_2020_10m_v1"

TEST_TILES = [
    {"region": "western_ghats", "tile_id": "N12_E75", "gedi_rows": 50553, "note": "Kodagu dense evergreen"},
    {"region": "moist_deciduous", "tile_id": "N21_E85", "gedi_rows": 22276, "note": "Odisha moist deciduous"},
    {"region": "dry_deciduous", "tile_id": "N20_E80", "gedi_rows": 15512, "note": "Central India dry deciduous"},
    {"region": "northern_western_ghats", "tile_id": "N15_E74", "gedi_rows": 30515, "note": "Goa / Uttara Kannada"},
    {"region": "north_east", "tile_id": "N23_E92", "gedi_rows": 105905, "note": "Mizoram semi-evergreen"},
    {"region": "himalaya_west", "tile_id": "N29_E79", "gedi_rows": 54304, "note": "Uttarakhand temperate conifer/oak"},
    {"region": "south_india", "tile_id": "N13_E75", "gedi_rows": 28760, "note": "Malnad GEDI-trained tile"},
    {"region": "north_east", "tile_id": "N26_E96", "gedi_rows": 89782, "note": "Eastern Arunachal mountain evergreen (2nd tile, highest variety region)"},
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = PROJECT_ROOT / "india" / "outputs" / "new_features_test_export_manifest.json"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_bounds(tile_id: str) -> list[float]:
    lat = int(tile_id[1:3])
    lon = int(tile_id[5:7])
    return [float(lon), float(lat), float(lon + 1), float(lat + 1)]


def get_completed_eecu_hours() -> tuple[float, int]:
    ops = ee.data.listOperations()
    total_s = sum(
        float(op.get("metadata", {}).get("batchEecuUsageSeconds", 0.0))
        for op in ops
        if op.get("done")
    )
    return total_s / 3600.0, len(ops)


def build_new_features_image(tile_geom: ee.Geometry) -> ee.Image:
    # 1. ALOS PALSAR-2 yearly mosaic (2019-2023 median), native ~25m
    palsar_ic = (
        ee.ImageCollection(PALSAR_ID)
        .filterDate(f"{PALSAR_YEARS[0]}-01-01", f"{PALSAR_YEARS[1]}-12-31")
        .filterBounds(tile_geom)
    )
    palsar_proj = palsar_ic.first().select("HH").projection()

    def _to_db(img: ee.Image) -> ee.Image:
        hh = img.select("HH").toFloat()
        hv = img.select("HV").toFloat()
        hh_db = hh.updateMask(hh.gt(0)).pow(2).log10().multiply(10.0).subtract(83.0).rename("palsar_hh_db")
        hv_db = hv.updateMask(hv.gt(0)).pow(2).log10().multiply(10.0).subtract(83.0).rename("palsar_hv_db")
        return hh_db.addBands(hv_db)

    palsar_med = palsar_ic.map(_to_db).median().setDefaultProjection(palsar_proj)
    palsar_250 = palsar_med.reduceResolution(
        reducer=ee.Reducer.mean(),
        bestEffort=True,
        maxPixels=256,
    )
    ratio_db = palsar_250.select("palsar_hv_db").subtract(palsar_250.select("palsar_hh_db")).rename("palsar_hv_hh_ratio_db")
    palsar_out = palsar_250.addBands(ratio_db)

    # 2. ETH Global Canopy Height 2020 (10m), aggregated to 250m with mean, p95, stdDev
    chm_img = ee.Image(CHM_ID).select("b1").toFloat()
    chm_reducer = (
        ee.Reducer.mean()
        .combine(ee.Reducer.percentile([95]), "", True)
        .combine(ee.Reducer.stdDev(), "", True)
    )
    chm_250 = (
        chm_img.reduceResolution(
            reducer=chm_reducer,
            bestEffort=True,
            maxPixels=1024,
        )
        .rename(["chm_mean", "chm_p95", "chm_std"])
    )

    return palsar_out.addBands(chm_250).toFloat()


def submit_tile(spec: dict) -> tuple[str, str]:
    reg = spec["region"]
    tid = spec["tile_id"]
    b = parse_bounds(tid)
    tile_geom = ee.Geometry.Rectangle(b)
    desc = f"{reg}_{tid}_newfeat"
    img = build_new_features_image(tile_geom)

    task = ee.batch.Export.image.toDrive(
        image=img,
        description=desc,
        folder=DRIVE_FOLDER,
        fileNamePrefix=desc,
        region=tile_geom,
        scale=SCALE_M,
        crs="EPSG:4326",
        maxPixels=1e9,
        fileFormat="GeoTIFF",
    )
    task.start()
    return desc, task.id


def find_operation_by_desc(desc: str) -> dict | None:
    for op in ee.data.listOperations():
        if op.get("metadata", {}).get("description") == desc:
            return op
    return None


def main() -> None:
    ee.Initialize(project=EE_PROJECT)

    # QUOTA GUARD
    used_h, n_ops = get_completed_eecu_hours()
    log(f"QUOTA GUARD: {used_h:.4f} EECU-hours completed across {n_ops} ops (limit={QUOTA_GUARD_HOURS} / 150).")
    if used_h > QUOTA_GUARD_HOURS:
        raise SystemExit(f"ABORTED: Completed EECU-hours ({used_h:.2f}) exceeds {QUOTA_GUARD_HOURS} guard.")

    # STEP 4a: Submit FIRST tile and wait for completion
    first = TEST_TILES[0]
    first_desc, first_id = submit_tile(first)
    log(f"Submitted 1st test tile: {first_desc} (task_id={first_id}). Polling until completion...")

    first_state = "UNKNOWN"
    first_eecu_s = 0.0
    t0 = time.time()
    while True:
        time.sleep(15)
        op = find_operation_by_desc(first_desc)
        if op is None:
            continue
        meta = op.get("metadata", {})
        first_state = meta.get("state", "UNKNOWN")
        first_eecu_s = float(meta.get("batchEecuUsageSeconds", 0.0))
        if op.get("done") or first_state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        if time.time() - t0 > 900:
            raise RuntimeError(f"Timed out waiting for first test tile {first_desc} (state={first_state})")

    first_eecu_h = first_eecu_s / 3600.0
    proj_8_h = first_eecu_h * len(TEST_TILES)
    log(
        f"1st tile finished: state={first_state} in {time.time() - t0:.1f}s | "
        f"EECU={first_eecu_s:.2f}s ({first_eecu_h:.5f} EECU-h) | "
        f"Projected 8 tiles={proj_8_h:.4f} EECU-h (cap={TEST_HARD_CAP_HOURS} EECU-h)"
    )

    if first_state != "SUCCEEDED":
        raise RuntimeError(f"First test tile FAILED: {op}")

    if proj_8_h > TEST_HARD_CAP_HOURS:
        log(f"STOPPING: Projected 8-tile cost ({proj_8_h:.3f} EECU-h) exceeds hard cap ({TEST_HARD_CAP_HOURS} EECU-h).")
        return

    # STEP 4b: Submit remaining 7 tiles straight to cloud queue
    submitted = [
        {
            **first,
            "description": first_desc,
            "task_id": first_id,
            "measured_eecu_seconds": round(first_eecu_s, 2),
        }
    ]
    for spec in TEST_TILES[1:]:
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
    for op in ops:
        m = op.get("metadata", {})
        d = m.get("description", "")
        if d in desc_set:
            st = m.get("state", "UNKNOWN")
            op_states[d] = st
            if st in active_states:
                confirmed_active += 1
            elif st in ("SUCCEEDED", "COMPLETED"):
                confirmed_done += 1

    # Projections for all ~160 tiles (low=0.75x, expected=1.0x, high=1.5x per-tile cost)
    n_all = 160
    proj_160 = {
        "tiles": n_all,
        "low_eecu_hours": round(first_eecu_h * n_all * 0.75, 2),
        "expected_eecu_hours": round(first_eecu_h * n_all, 2),
        "high_eecu_hours": round(first_eecu_h * n_all * 1.5, 2),
    }

    manifest = {
        "ee_project": EE_PROJECT,
        "quota_guard_completed_eecu_hours_before": round(used_h, 4),
        "drive_folder": DRIVE_FOLDER,
        "expected_file_count": len(submitted),
        "datasets": {
            "palsar": {
                "id": PALSAR_ID,
                "years_median": f"{PALSAR_YEARS[0]}-{PALSAR_YEARS[1]}",
                "native_resolution_m": 25,
                "bands_exported": ["palsar_hh_db", "palsar_hv_db", "palsar_hv_hh_ratio_db"],
                "formula": "10 * log10(DN^2) - 83.0 dB",
                "license": "Free of charge from JAXA EORC with attribution",
            },
            "canopy_height": {
                "id": CHM_ID,
                "year": 2020,
                "native_resolution_m": 10,
                "bands_exported": ["chm_mean", "chm_p95", "chm_std"],
                "units": "meters (m), scale=1, offset=0",
                "license": "CC-BY-4.0 (Lang et al., 2023)",
            },
        },
        "first_tile_cost": {
            "description": first_desc,
            "eecu_seconds": round(first_eecu_s, 2),
            "eecu_hours": round(first_eecu_h, 5),
        },
        "projected_8_tiles_eecu_hours": round(proj_8_h, 4),
        "projected_all_160_tiles": proj_160,
        "verification": {
            "submitted": len(submitted),
            "confirmed_active": confirmed_active,
            "confirmed_done": confirmed_done,
            "states": op_states,
        },
        "tasks": submitted,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log(
        f"VERIFICATION: submitted={len(submitted)} | confirmed_active={confirmed_active} | "
        f"confirmed_done={confirmed_done} | total_confirmed={confirmed_active + confirmed_done}"
    )
    log(f"Projected 160 tiles: low={proj_160['low_eecu_hours']}h | expected={proj_160['expected_eecu_hours']}h | high={proj_160['high_eecu_hours']}h")
    log(f"Saved manifest -> {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
