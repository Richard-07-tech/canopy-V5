"""
Canopy India v9 — Independent Cross-Check against ESA CCI Biomass 2020 (v6.0).
- Quota guard: aborts if completed EE export EECU-hours > 140 of 150.
- Makes ONE cheap reduceRegions call at 1000 m over all 148 India-clipped 1-degree tiles
  masked to ESA WorldCover v200 class 10 (Tree cover). Zero raster exports.
- Compares locally against Canopy v6 combined COG tile means and error_by_scale_v7.json.
- Saves outputs as india/outputs/esa_cci_crosscheck_v9.csv and .json.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import ee
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from sklearn.metrics import root_mean_squared_error

EE_PROJECT = "project-c7612198-0a88-4823-8cc"
QUOTA_GUARD_HOURS = 140.0
ESA_CCI_IMG_ID = "projects/sat-io/open-datasets/ESA/ESA_CCI_AGB/CCI_BIOMASS_100m_AGB_2020_V6"
WORLDCOVER_ID = "ESA/WorldCover/v200"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDIA_DIR = PROJECT_ROOT / "india"
COG_V6_PATH = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"
ADM0_PATH = INDIA_DIR / "boundaries" / "gadm41_IND_0.json"
V7_SCALE_PATH = INDIA_DIR / "outputs" / "error_by_scale_v7.json"

REGIONS = [
    "western_ghats",
    "moist_deciduous",
    "dry_deciduous",
    "northern_western_ghats",
    "north_east",
    "himalaya_west",
    "south_india",
]

REGION_ROOTS = {
    "western_ghats": INDIA_DIR,
    "moist_deciduous": INDIA_DIR / "moist_deciduous",
    "dry_deciduous": INDIA_DIR / "dry_deciduous",
    "northern_western_ghats": INDIA_DIR / "northern_western_ghats",
    "north_east": INDIA_DIR / "north_east",
    "himalaya_west": INDIA_DIR / "himalaya_west",
    "south_india": INDIA_DIR / "south_india",
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_all_tiles() -> list[dict]:
    tiles = []
    seen = set()
    for reg in REGIONS:
        p = REGION_ROOTS[reg] / "tile_index.csv"
        with open(p, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("features_status") in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP", "MISSING"):
                    continue
                tid = r["tile_id"]
                if tid in seen:
                    continue
                seen.add(tid)
                tiles.append({
                    "tile_id": tid,
                    "region": reg,
                    "min_lon": float(r["min_lon"]),
                    "min_lat": float(r["min_lat"]),
                    "max_lon": float(r["max_lon"]),
                    "max_lat": float(r["max_lat"]),
                })
    return tiles


def main() -> None:
    t0 = time.time()
    ee.Initialize(project=EE_PROJECT)

    # STEP 2a: Quota guard
    ops = ee.data.listOperations()
    used_h = sum(
        float(op.get("metadata", {}).get("batchEecuUsageSeconds", 0.0))
        for op in ops
        if op.get("done")
    ) / 3600.0
    log(f"QUOTA GUARD: {used_h:.4f} / 150 EECU-hours completed ({len(ops)} ops; stop limit={QUOTA_GUARD_HOURS}).")
    if used_h > QUOTA_GUARD_HOURS:
        raise SystemExit(f"ABORTED: Completed EECU-hours ({used_h:.2f}) > {QUOTA_GUARD_HOURS}.")

    # Load India Admin-0 (simplified slightly for compact EE FeatureCollection)
    adm0 = json.loads(ADM0_PATH.read_text(encoding="utf-8"))
    india_geom = unary_union([shape(f["geometry"]).buffer(0) for f in adm0["features"]]).simplify(0.01, preserve_topology=True)

    tiles = load_all_tiles()
    log(f"Loaded {len(tiles)} unique 1-degree tiles across 7 regions.")

    # Build EE FeatureCollection of India-clipped tile polygons
    ee_feats = []
    valid_tiles = []
    for t in tiles:
        t_box = box(t["min_lon"], t["min_lat"], t["max_lon"], t["max_lat"])
        clipped = t_box.intersection(india_geom)
        if clipped.is_empty or clipped.area < 1e-4:
            continue
        ee_geom = ee.Geometry(mapping(clipped))
        ee_feats.append(ee.Feature(ee_geom, {"tile_id": t["tile_id"], "region": t["region"]}))
        valid_tiles.append(t)

    fc = ee.FeatureCollection(ee_feats)

    # STEP 2b: ONE reduceRegions call at 1000 m masked to ESA WorldCover class 10 (Tree cover)
    esa_img = ee.Image(ESA_CCI_IMG_ID).select(["AGB", "SD"])
    wc_tree = ee.ImageCollection(WORLDCOVER_ID).first().select("Map").eq(10)
    esa_masked = esa_img.updateMask(wc_tree)

    log(f"Running ONE ee.Image.reduceRegions call at 1000 m over {len(ee_feats)} India-clipped tiles...")
    t_ee = time.time()
    reduced = esa_masked.reduceRegions(
        collection=fc,
        reducer=ee.Reducer.mean(),
        scale=1000,
        tileScale=4,
    )
    ee_result = reduced.getInfo()
    ee_elapsed = time.time() - t_ee
    log(f"reduceRegions finished in {ee_elapsed:.1f}s ({len(ee_result['features'])} features returned).")

    ref_by_tile = {}
    for feat in ee_result["features"]:
        props = feat["properties"]
        ref_by_tile[props["tile_id"]] = {
            "ref_mean_agb": props.get("AGB"),
            "ref_mean_sd": props.get("SD"),
        }

    # STEP 3: Compute OUR mean AGB per tile from v6 combined COG (already India-clipped, tree cover only)
    log(f"Computing local v6 tile means from {COG_V6_PATH.name}...")
    rows = []
    with rasterio.open(COG_V6_PATH) as src:
        cb = src.bounds
        for t in valid_tiles:
            tid = t["tile_id"]
            ref = ref_by_tile.get(tid, {})
            ref_agb = ref.get("ref_mean_agb")
            ref_sd = ref.get("ref_mean_sd")
            if ref_agb is None or not np.isfinite(ref_agb):
                continue

            q_min_lon = max(t["min_lon"], cb.left)
            q_min_lat = max(t["min_lat"], cb.bottom)
            q_max_lon = min(t["max_lon"], cb.right)
            q_max_lat = min(t["max_lat"], cb.top)
            if q_min_lon >= q_max_lon or q_min_lat >= q_max_lat:
                continue

            win = from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, transform=src.transform)
            arr = src.read(1, window=win)
            valid = np.isfinite(arr) & (arr > 0)
            if not np.any(valid):
                continue

            our_agb = float(np.mean(arr[valid].astype(np.float64)))
            ref_agb_f = float(ref_agb)
            ref_sd_f = float(ref_sd) if (ref_sd is not None and np.isfinite(ref_sd)) else None
            diff = our_agb - ref_agb_f

            rows.append({
                "tile_id": tid,
                "region": t["region"],
                "our_n_pixels": int(np.sum(valid)),
                "our_mean_agb": round(our_agb, 2),
                "ref_mean_agb": round(ref_agb_f, 2),
                "ref_mean_sd": round(ref_sd_f, 2) if ref_sd_f is not None else None,
                "diff_our_minus_ref": round(diff, 2),
            })

    # Load v7 1-degree RMSE vs GEDI
    v7_data = json.loads(V7_SCALE_PATH.read_text(encoding="utf-8"))

    def summarize_group(sub_rows: list[dict], gedi_1deg_rmse: float | None) -> dict:
        ours = np.array([r["our_mean_agb"] for r in sub_rows], dtype=np.float64)
        refs = np.array([r["ref_mean_agb"] for r in sub_rows], dtype=np.float64)
        sds = np.array([r["ref_mean_sd"] for r in sub_rows if r["ref_mean_sd"] is not None], dtype=np.float64)
        diffs = ours - refs
        rmse = float(root_mean_squared_error(refs, ours))
        corr = float(np.corrcoef(refs, ours)[0, 1]) if len(ours) >= 2 else None
        slope, intercept = (np.polyfit(refs, ours, 1).tolist() if len(ours) >= 2 else (None, None))
        return {
            "n_tiles": len(sub_rows),
            "our_mean_agb": round(float(np.mean(ours)), 2),
            "ref_mean_agb": round(float(np.mean(refs)), 2),
            "ref_mean_sd": round(float(np.mean(sds)), 2) if len(sds) > 0 else None,
            "mean_diff_our_minus_ref": round(float(np.mean(diffs)), 2),
            "rmse_vs_ref": round(rmse, 2),
            "gedi_1deg_rmse_v7": gedi_1deg_rmse,
            "pearson_r": round(corr, 4) if corr is not None else None,
            "ols_slope_our_vs_ref": round(float(slope), 3) if slope is not None else None,
            "ols_intercept": round(float(intercept), 2) if intercept is not None else None,
        }

    by_region = {}
    for reg in REGIONS:
        sub = [r for r in rows if r["region"] == reg]
        if not sub:
            continue
        gedi_rmse = v7_data["by_region"].get(reg, {}).get("scales", {}).get("1deg_tile_mean", {}).get("rmse")
        by_region[reg] = summarize_group(sub, gedi_rmse)
        s = by_region[reg]
        log(
            f"  {reg:24s} (n={s['n_tiles']:2d}): our={s['our_mean_agb']:6.1f} vs ref={s['ref_mean_agb']:6.1f} "
            f"(SD={s['ref_mean_sd']:5.1f}) | diff={s['mean_diff_our_minus_ref']:+6.2f} | "
            f"RMSE_ref={s['rmse_vs_ref']:5.2f} (vs GEDI={s['gedi_1deg_rmse_v7']}) | "
            f"r={s['pearson_r']:.3f} | slope={s['ols_slope_our_vs_ref']:.3f}"
        )

    overall_gedi = v7_data["overall"]["1deg_tile_mean"]["rmse"]
    overall = summarize_group(rows, overall_gedi)
    log(
        f"  {'ALL_7_REGIONS':24s} (n={overall['n_tiles']:2d}): our={overall['our_mean_agb']:6.1f} vs ref={overall['ref_mean_agb']:6.1f} "
        f"(SD={overall['ref_mean_sd']:5.1f}) | diff={overall['mean_diff_our_minus_ref']:+6.2f} | "
        f"RMSE_ref={overall['rmse_vs_ref']:5.2f} (vs GEDI={overall['gedi_1deg_rmse_v7']}) | "
        f"r={overall['pearson_r']:.3f} | slope={overall['ols_slope_our_vs_ref']:.3f}"
    )

    # Check bias by reference biomass level (<75, 75-150, >150 Mg/ha)
    bins = {}
    for label, lo, hi in [("low (<75)", -1, 75), ("medium (75-150)", 75, 150), ("high (>150)", 150, 9999)]:
        sub = [r for r in rows if lo < r["ref_mean_agb"] <= hi]
        if sub:
            diffs = [r["diff_our_minus_ref"] for r in sub]
            bins[label] = {
                "n_tiles": len(sub),
                "mean_diff_our_minus_ref": round(float(np.mean(diffs)), 2),
                "our_mean": round(float(np.mean([r["our_mean_agb"] for r in sub])), 2),
                "ref_mean": round(float(np.mean([r["ref_mean_agb"] for r in sub])), 2),
            }
    log(f"  Bias by reference biomass bin: {bins}")

    # Save CSV and JSON
    csv_path = INDIA_DIR / "outputs" / "esa_cci_crosscheck_v9.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    json_path = INDIA_DIR / "outputs" / "esa_cci_crosscheck_v9.json"
    out = {
        "data_version": "v9",
        "elapsed_sec": round(time.time() - t0, 1),
        "ee_reduce_regions_sec": round(ee_elapsed, 1),
        "quota_guard_completed_eecu_hours": round(used_h, 4),
        "reference_dataset": {
            "id": ESA_CCI_IMG_ID,
            "version": "6.0",
            "year": 2020,
            "native_resolution_m": 100,
            "extraction_scale_m": 1000,
            "units": "Mg/ha",
            "bands": ["AGB", "SD"],
            "built_from": "ALOS-2 PALSAR-2 (L-band SAR) + Sentinel-1A/B (C-band SAR) via BIOMASAR physical water-cloud inversion, calibrated globally with ICESat-2 and GEDI spaceborne LiDAR and allometric models.",
            "uses_gedi": True,
            "uses_gedi_note": "Yes — ESA CCI v6 uses GEDI and ICESat-2 LiDAR to calibrate global allometric retrieval parameters, though its wall-to-wall predictor is physical L+C-band SAR backscatter rather than direct pixel-level ML on GEDI footprints.",
            "license": "ESA CCI Data Policy: free and open access (Santoro & Cartus, GAMMA Remote Sensing)",
        },
        "overall": overall,
        "by_region": by_region,
        "bias_by_ref_bin": bins,
        "per_tile_csv": str(csv_path),
    }
    json_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"=== DONE in {out['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
