"""
Canopy India v10 — Root-Cause Diagnosis of the 2x Canopy-vs-ESA-CCI Gap.
- Quota guard: aborts if completed EE export EECU-hours > 140 of 150.
- Step 1: ONE reduceRegions call at 1000 m over the 133 India-clipped tiles using
  LARSE/GEDI/GEDI04_A_002_MONTHLY with ONLY l4_quality_flag == 1 and degrade_flag == 0
  over ESA WorldCover class 10 (tree cover).
- Step 2: Decompose the gap locally into (a) our project filters, (b) our model,
  and (c) GEDI vs ESA CCI themselves.
- Step 3: Check dependence on tile tree-cover fraction (fragmentation) and Himalaya slope classes.
- Saves india/outputs/gap_diagnosis_v10.csv and india/outputs/gap_diagnosis_v10.json.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import ee
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import from_bounds
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

EE_PROJECT = "project-c7612198-0a88-4823-8cc"
QUOTA_GUARD_HOURS = 140.0
GEDI_ASSET_ID = "LARSE/GEDI/GEDI04_A_002_MONTHLY"
WORLDCOVER_ID = "ESA/WorldCover/v200"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDIA_DIR = PROJECT_ROOT / "india"
ADM0_PATH = INDIA_DIR / "boundaries" / "gadm41_IND_0.json"
V9_CSV_PATH = INDIA_DIR / "outputs" / "esa_cci_crosscheck_v9.csv"
COG_V6_PATH = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"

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


def parse_bounds(tid: str) -> tuple[float, float, float, float]:
    lat = float(int(tid[1:3]))
    lon = float(int(tid[5:7]))
    return lon, lat, lon + 1.0, lat + 1.0


def load_local_gedi_means() -> dict[tuple[str, str], dict]:
    out = {}
    for reg in REGIONS:
        gdir = REGION_ROOTS[reg] / "tiles" / "gedi"
        if not gdir.exists():
            continue
        for fp in sorted(gdir.glob("*_gedi.csv")):
            tid = fp.name.replace("_gedi.csv", "")
            try:
                df = pd.read_csv(fp, usecols=lambda c: c in ("agbd", "agbd_mean"))
            except Exception:
                continue
            col = "agbd" if "agbd" in df.columns else ("agbd_mean" if "agbd_mean" in df.columns else None)
            if col is None:
                continue
            vals = df[col].dropna()
            vals = vals[vals >= 0]
            if len(vals) > 0:
                out[(reg, tid)] = {
                    "gedi_filtered_mean": round(float(vals.mean()), 2),
                    "gedi_filtered_rows": int(len(vals)),
                }
    return out


def load_tile_tc_fractions() -> dict[tuple[str, str], float]:
    tc = {}
    for reg in REGIONS:
        p = REGION_ROOTS[reg] / "tile_index.csv"
        with open(p, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                val = r.get("tree_cover_fraction") or r.get("forest_fraction")
                if val is not None and str(val).strip() != "":
                    try:
                        tc[(reg, r["tile_id"])] = float(val)
                    except ValueError:
                        pass
    return tc


def compute_himalaya_slope_classes() -> list[dict]:
    """Compute Canopy v6 mean AGB by NASADEM slope class in himalaya_west."""
    fdir = REGION_ROOTS["himalaya_west"] / "tiles" / "features"
    bins = [("<10", 0.0, 10.0), ("10-20", 10.0, 20.0), ("20-30", 20.0, 30.0), (">30", 30.0, 999.0)]
    sums = {b[0]: 0.0 for b in bins}
    cnts = {b[0]: 0 for b in bins}

    with rasterio.open(COG_V6_PATH) as cog:
        for fp in sorted(fdir.glob("*_features.tif")):
            with rasterio.open(fp) as fsrc:
                slope = fsrc.read(18).astype(np.float32)
                win = from_bounds(*fsrc.bounds, transform=cog.transform)
                agb = cog.read(1, window=win, out_shape=slope.shape)
            valid = np.isfinite(agb) & (agb > 0) & np.isfinite(slope)
            if not np.any(valid):
                continue
            s_v = slope[valid]
            a_v = agb[valid].astype(np.float64)
            for label, lo, hi in bins:
                m = (s_v >= lo) & (s_v < hi)
                if np.any(m):
                    sums[label] += float(a_v[m].sum())
                    cnts[label] += int(np.sum(m))

    res = []
    for label, _, _ in bins:
        n = cnts[label]
        mean_a = round(sums[label] / n, 2) if n > 0 else None
        res.append({"slope_deg_class": label, "n_pixels": n, "our_mean_agb": mean_a})
    return res


def main() -> None:
    t0 = time.time()
    ee.Initialize(project=EE_PROJECT)

    # Quota guard
    ops = ee.data.listOperations()
    used_h = sum(
        float(op.get("metadata", {}).get("batchEecuUsageSeconds", 0.0))
        for op in ops
        if op.get("done")
    ) / 3600.0
    log(f"QUOTA GUARD: {used_h:.4f} / 150 EECU-hours completed (limit={QUOTA_GUARD_HOURS}).")
    if used_h > QUOTA_GUARD_HOURS:
        raise SystemExit(f"ABORTED: {used_h:.2f} > {QUOTA_GUARD_HOURS}")

    # Load v9 per-tile table (133 India-clipped tiles)
    with open(V9_CSV_PATH, "r", encoding="utf-8") as f:
        v9_rows = list(csv.DictReader(f))
    log(f"Loaded {len(v9_rows)} tiles from {V9_CSV_PATH.name}.")

    # Build EE FeatureCollection of exact same 133 India-clipped tiles
    adm0 = json.loads(ADM0_PATH.read_text(encoding="utf-8"))
    india_geom = unary_union([shape(f["geometry"]).buffer(0) for f in adm0["features"]]).simplify(0.01, preserve_topology=True)

    ee_feats = []
    for r in v9_rows:
        tid = r["tile_id"]
        min_lon, min_lat, max_lon, max_lat = parse_bounds(tid)
        clipped = box(min_lon, min_lat, max_lon, max_lat).intersection(india_geom)
        if clipped.is_empty:
            continue
        ee_feats.append(ee.Feature(ee.Geometry(mapping(clipped)), {"tile_id": tid, "region": r["region"]}))
    fc = ee.FeatureCollection(ee_feats)

    # STEP 1: ONE reduceRegions call at 1000 m for GEDI L4A with ONLY l4_quality_flag==1 & degrade_flag==0
    wc_tree = ee.ImageCollection(WORLDCOVER_ID).first().select("Map").eq(10)
    gedi_col = (
        ee.ImageCollection(GEDI_ASSET_ID)
        .filterDate("2019-01-01", "2023-12-31")
        .map(
            lambda img: img.select("agbd").updateMask(
                img.select("l4_quality_flag").eq(1)
                .And(img.select("degrade_flag").eq(0))
            )
        )
    )
    gedi_basic = gedi_col.mean().updateMask(wc_tree).rename("agbd")

    reducer = ee.Reducer.mean().combine(ee.Reducer.count(), "", True)
    log(f"Running ONE reduceRegions call at 1000 m on {GEDI_ASSET_ID} (basic filters only) over {len(ee_feats)} tiles...")
    t_ee = time.time()
    ee_res = gedi_basic.reduceRegions(
        collection=fc,
        reducer=reducer,
        scale=1000,
        tileScale=4,
    ).getInfo()
    ee_sec = time.time() - t_ee
    log(f"reduceRegions finished in {ee_sec:.1f}s ({len(ee_res['features'])} features).")

    gedi_basic_by_tile = {}
    for feat in ee_res["features"]:
        p = feat["properties"]
        gedi_basic_by_tile[p["tile_id"]] = {
            "gedi_basic_mean": round(float(p["mean"]), 2) if p.get("mean") is not None else None,
            "gedi_basic_cells_1km": int(p.get("count", 0)),
        }

    # STEP 2: Local decomposition
    local_gedi = load_local_gedi_means()
    tc_fracs = load_tile_tc_fractions()

    # Fallback tree-cover fraction from v6 COG for any tile missing it in tile_index.csv
    tile_rows = []
    with rasterio.open(COG_V6_PATH) as cog:
        for r in v9_rows:
            tid = r["tile_id"]
            reg = r["region"]
            our_agb = float(r["our_mean_agb"])
            esa_agb = float(r["ref_mean_agb"])
            gb = gedi_basic_by_tile.get(tid, {})
            gb_mean = gb.get("gedi_basic_mean")
            gb_cnt = gb.get("gedi_basic_cells_1km", 0)
            gf = local_gedi.get((reg, tid), {})
            gf_mean = gf.get("gedi_filtered_mean")
            gf_rows = gf.get("gedi_filtered_rows", 0)

            tc = tc_fracs.get((reg, tid))
            if tc is None:
                min_lon, min_lat, max_lon, max_lat = parse_bounds(tid)
                win = from_bounds(min_lon, min_lat, max_lon, max_lat, transform=cog.transform)
                arr = cog.read(1, window=win)
                tc = float(np.mean(np.isfinite(arr) & (arr > 0))) if arr.size > 0 else 0.0

            tile_rows.append({
                "tile_id": tid,
                "region": reg,
                "tree_cover_fraction": round(tc, 4),
                "our_mean_agb": our_agb,
                "gedi_basic_mean": gb_mean,
                "gedi_basic_cells_1km": gb_cnt,
                "gedi_filtered_mean": gf_mean,
                "gedi_filtered_rows": gf_rows,
                "esa_mean_agb": esa_agb,
                "diff_our_minus_esa": round(our_agb - esa_agb, 2),
                "ratio_our_to_esa": round(our_agb / esa_agb, 3) if esa_agb > 0 else None,
                "ratio_our_to_gedi_basic": round(our_agb / gb_mean, 3) if (gb_mean and gb_mean > 0) else None,
                "ratio_gedi_filt_to_basic": round(gf_mean / gb_mean, 3) if (gf_mean and gb_mean and gb_mean > 0) else None,
                "ratio_gedi_basic_to_esa": round(gb_mean / esa_agb, 3) if (gb_mean and esa_agb > 0) else None,
            })

    def agg_rows(sub: list[dict]) -> dict:
        ours = [x["our_mean_agb"] for x in sub]
        esas = [x["esa_mean_agb"] for x in sub]
        gbs = [x["gedi_basic_mean"] for x in sub if x["gedi_basic_mean"] is not None]
        gfs = [x["gedi_filtered_mean"] for x in sub if x["gedi_filtered_mean"] is not None]
        # Matched subset where all 4 exist
        m_all = [x for x in sub if x["gedi_basic_mean"] is not None and x["gedi_filtered_mean"] is not None]
        m_our = float(np.mean(ours))
        m_esa = float(np.mean(esas))
        m_gb = float(np.mean(gbs)) if gbs else None
        m_gf = float(np.mean(gfs)) if gfs else None
        # Compute ratios from matched-tile means when available
        r_our_gb = round(m_our / m_gb, 3) if m_gb else None
        r_gf_gb = round(
            float(np.mean([x["gedi_filtered_mean"] for x in m_all]))
            / float(np.mean([x["gedi_basic_mean"] for x in m_all])),
            3,
        ) if m_all else None
        r_gb_esa = round(m_gb / m_esa, 3) if (m_gb and m_esa > 0) else None
        r_our_esa = round(m_our / m_esa, 3) if m_esa > 0 else None
        return {
            "n_tiles": len(sub),
            "n_gedi_filtered_tiles": len(gfs),
            "total_gedi_basic_1km_cells": int(sum(x["gedi_basic_cells_1km"] for x in sub)),
            "our_mean_agb": round(m_our, 2),
            "gedi_basic_mean": round(m_gb, 2) if m_gb is not None else None,
            "gedi_filtered_mean": round(m_gf, 2) if m_gf is not None else None,
            "esa_mean_agb": round(m_esa, 2),
            "ratio_ours_div_gedi_basic": r_our_gb,
            "ratio_gedi_filt_div_gedi_basic": r_gf_gb,
            "ratio_gedi_basic_div_esa": r_gb_esa,
            "ratio_ours_div_esa": r_our_esa,
        }

    log("=== STEP 2: GAP DECOMPOSITION BY REGION ===")
    by_region = {}
    for reg in REGIONS:
        sub = [x for x in tile_rows if x["region"] == reg]
        by_region[reg] = agg_rows(sub)
        s = by_region[reg]
        log(
            f"  {reg:24s} (n={s['n_tiles']:2d}): our={s['our_mean_agb']:6.1f} | "
            f"GEDI_basic={s['gedi_basic_mean']:6.1f} | GEDI_filt={s['gedi_filtered_mean']:6.1f} | "
            f"ESA={s['esa_mean_agb']:5.1f} || our/GB={s['ratio_ours_div_gedi_basic']:.2f} | "
            f"GF/GB={s['ratio_gedi_filt_div_gedi_basic']:.2f} | GB/ESA={s['ratio_gedi_basic_div_esa']:.2f} | "
            f"our/ESA={s['ratio_ours_div_esa']:.2f}"
        )

    overall = agg_rows(tile_rows)
    log(
        f"  {'ALL_7_REGIONS':24s} (n={overall['n_tiles']:3d}): our={overall['our_mean_agb']:6.1f} | "
        f"GEDI_basic={overall['gedi_basic_mean']:6.1f} | GEDI_filt={overall['gedi_filtered_mean']:6.1f} | "
        f"ESA={overall['esa_mean_agb']:5.1f} || our/GB={overall['ratio_ours_div_gedi_basic']:.2f} | "
        f"GF/GB={overall['ratio_gedi_filt_div_gedi_basic']:.2f} | GB/ESA={overall['ratio_gedi_basic_div_esa']:.2f} | "
        f"our/ESA={overall['ratio_ours_div_esa']:.2f}"
    )

    # STEP 3: Dependence on tree-cover fraction (fragmentation) & Himalaya slope
    log("=== STEP 3: GAP BY TREE-COVER FRACTION BINS ===")
    tc_bins = [("<15%", 0.0, 0.15), ("15-40%", 0.15, 0.40), ("40-70%", 0.40, 0.70), (">70%", 0.70, 1.01)]
    frag_summary = []
    for label, lo, hi in tc_bins:
        sub = [x for x in tile_rows if lo <= x["tree_cover_fraction"] < hi]
        if not sub:
            continue
        rec = {
            "tc_bin": label,
            "n_tiles": len(sub),
            "mean_our_agb": round(float(np.mean([x["our_mean_agb"] for x in sub])), 2),
            "mean_gedi_basic": round(float(np.mean([x["gedi_basic_mean"] for x in sub if x["gedi_basic_mean"] is not None])), 2),
            "mean_esa_agb": round(float(np.mean([x["esa_mean_agb"] for x in sub])), 2),
            "mean_diff_our_minus_esa": round(float(np.mean([x["diff_our_minus_esa"] for x in sub])), 2),
            "mean_ratio_our_to_esa": round(float(np.mean([x["ratio_our_to_esa"] for x in sub if x["ratio_our_to_esa"] is not None])), 3),
        }
        frag_summary.append(rec)
        log(
            f"  TC {label:6s} (n={rec['n_tiles']:2d}): our={rec['mean_our_agb']:6.1f}, "
            f"GEDI_basic={rec['mean_gedi_basic']:6.1f}, ESA={rec['mean_esa_agb']:5.1f} | "
            f"diff={rec['mean_diff_our_minus_esa']:+6.1f} | our/ESA={rec['mean_ratio_our_to_esa']:.2f}x"
        )

    tc_arr = np.array([x["tree_cover_fraction"] for x in tile_rows], dtype=np.float64)
    diff_arr = np.array([x["diff_our_minus_esa"] for x in tile_rows], dtype=np.float64)
    ratio_arr = np.array([x["ratio_our_to_esa"] for x in tile_rows if x["ratio_our_to_esa"] is not None], dtype=np.float64)
    tc_arr_r = np.array([x["tree_cover_fraction"] for x in tile_rows if x["ratio_our_to_esa"] is not None], dtype=np.float64)
    corr_tc_diff = round(float(np.corrcoef(tc_arr, diff_arr)[0, 1]), 4)
    corr_tc_ratio = round(float(np.corrcoef(tc_arr_r, ratio_arr)[0, 1]), 4)
    log(f"  Correlations with tree_cover_fraction: r(TC, our-ESA)={corr_tc_diff:+.4f}, r(TC, our/ESA)={corr_tc_ratio:+.4f}")

    him_slopes = compute_himalaya_slope_classes()
    log("=== STEP 3b: HIMALAYA_WEST MEAN AGB BY SLOPE CLASS ===")
    for hs in him_slopes:
        log(f"  Slope {hs['slope_deg_class']:5s} deg: n={hs['n_pixels']:7,d} px | our_mean_agb={hs['our_mean_agb']} Mg/ha")

    csv_path = INDIA_DIR / "outputs" / "gap_diagnosis_v10.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(tile_rows[0].keys()))
        writer.writeheader()
        writer.writerows(tile_rows)

    json_path = INDIA_DIR / "outputs" / "gap_diagnosis_v10.json"
    out = {
        "data_version": "v10",
        "elapsed_sec": round(time.time() - t0, 1),
        "ee_reduce_regions_sec": round(ee_sec, 1),
        "gedi_asset": {"id": GEDI_ASSET_ID, "native_resolution_m": 25, "years": "2019-2023", "filters": "l4_quality_flag==1 & degrade_flag==0 only, WorldCover class 10"},
        "overall": overall,
        "by_region": by_region,
        "fragmentation_bins": frag_summary,
        "correlations_with_tree_cover": {"r_tc_vs_diff": corr_tc_diff, "r_tc_vs_ratio": corr_tc_ratio},
        "himalaya_slope_classes": him_slopes,
    }
    json_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"=== DONE in {out['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
