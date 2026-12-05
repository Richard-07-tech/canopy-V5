"""
v5 Cleanup & Validation Pipeline for Canopy India (Steps 1-4).
- Local only (ZERO Earth Engine calls).
- Never overwrites v4 outputs (saves everything as _v5).
- Uses GADM 4.1 (gadm41_IND_0.json & gadm41_IND_1.json) for India clipping & per-state stats.
"""

import csv
import gc
import json
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.mask import mask as rio_mask
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold, LeaveOneGroupOut

PROJECT_ROOT = Path(r"c:\Users\estha\Downloads\skill")
INDIA_DIR = PROJECT_ROOT / "india"
BOUNDARIES_DIR = INDIA_DIR / "boundaries"
ADM0_PATH = BOUNDARIES_DIR / "gadm41_IND_0.json"
ADM1_PATH = BOUNDARIES_DIR / "gadm41_IND_1.json"

REGIONS = [
    "western_ghats",
    "moist_deciduous",
    "dry_deciduous",
    "northern_western_ghats",
    "north_east",
    "himalaya_west",
]

REGION_ROOTS = {
    "western_ghats": INDIA_DIR,
    "moist_deciduous": INDIA_DIR / "moist_deciduous",
    "dry_deciduous": INDIA_DIR / "dry_deciduous",
    "northern_western_ghats": INDIA_DIR / "northern_western_ghats",
    "north_east": INDIA_DIR / "north_east",
    "himalaya_west": INDIA_DIR / "himalaya_west",
}

FEATURE_COLS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
]

KNOWN_FORESTED_STATES = {
    "Odisha", "Chhattisgarh", "Andhra Pradesh", "Telangana", "Sikkim",
    "Jammu and Kashmir", "Himachal Pradesh", "Andaman and Nicobar",
    "West Bengal", "Madhya Pradesh", "Maharashtra", "Karnataka",
    "Kerala", "Tamil Nadu", "Uttarakhand", "Jharkhand", "Arunachal Pradesh",
    "Assam", "Meghalaya", "Manipur", "Mizoram", "Nagaland", "Tripura", "Goa",
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def pixel_area_km2_per_row(transform, height):
    dlon = abs(transform.a)
    dlat = abs(transform.e)
    rows = np.arange(height, dtype=np.float64)
    lats = transform.f + (rows + 0.5) * transform.e
    lat_rad = np.deg2rad(lats)
    return (dlat * 111.132) * (dlon * 111.320 * np.cos(lat_rad))


def geom_area_km2(geom):
    """Approximate geodesic area (km2) of a shapely geometry in EPSG:4326 using its centroid latitude."""
    if geom.is_empty:
        return 0.0
    lat = geom.centroid.y
    km_per_deg_lat = 111.132
    km_per_deg_lon = 111.320 * np.cos(np.deg2rad(lat))
    return float(geom.area * km_per_deg_lat * km_per_deg_lon)


def compute_raster_stats(tif_path):
    """Compute true geodesic forest area (km2), mean AGB, total carbon (Mt C), CO2e (Mt) in low-RAM row blocks."""
    with rasterio.open(tif_path) as src:
        row_areas = pixel_area_km2_per_row(src.transform, src.height)
        forest_km2 = 0.0
        carbon_mt = 0.0
        agb_weighted_sum = 0.0
        agb_min, agb_max = np.inf, -np.inf

        for _, window in src.block_windows(1):
            agb = src.read(1, window=window)
            valid = np.isfinite(agb) & (agb > 0)
            if not np.any(valid):
                continue
            r0 = window.row_off
            r1 = r0 + window.height
            ra = row_areas[r0:r1][:, None]  # (h, 1)
            area_grid = np.broadcast_to(ra, agb.shape)
            v_agb = agb[valid].astype(np.float64)
            v_area = area_grid[valid]

            forest_km2 += float(v_area.sum())
            agb_weighted_sum += float((v_agb * v_area).sum())
            carbon_mt += float((v_agb * 0.47 * v_area * 100.0).sum() / 1e6)
            agb_min = min(agb_min, float(v_agb.min()))
            agb_max = max(agb_max, float(v_agb.max()))

    mean_agb = (agb_weighted_sum / forest_km2) if forest_km2 > 0 else 0.0
    return {
        "forest_area_km2": round(forest_km2, 1),
        "agb_min": round(agb_min, 2) if np.isfinite(agb_min) else None,
        "agb_mean": round(mean_agb, 2),
        "agb_max": round(agb_max, 2) if np.isfinite(agb_max) else None,
        "total_carbon_mt_c": round(carbon_mt, 2),
        "total_co2e_mt": round(carbon_mt * 3.67, 2),
    }


def save_preview_png(tif_path, png_path, title):
    with rasterio.open(tif_path) as src:
        scale = max(1, max(src.width, src.height) // 1600)
        h = max(1, src.height // scale)
        w = max(1, src.width // scale)
        arr = src.read(1, out_shape=(h, w))
    arr = np.where(np.isfinite(arr) & (arr > 0), arr, np.nan)
    fig, ax = plt.subplots(figsize=(8, 6), dpi=150)
    im = ax.imshow(arr, cmap="YlGn", vmin=0, vmax=250)
    ax.set_title(title)
    ax.axis("off")
    cbar = plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("AGB (Mg/ha)")
    plt.tight_layout()
    plt.savefig(png_path, dpi=150)
    plt.close(fig)


def step1_clip_to_india(v4_report):
    log("=== STEP 1: Clip v4 Mosaics to India (GADM 4.1 Admin-0) ===")
    adm0_data = json.loads(ADM0_PATH.read_text(encoding="utf-8"))
    india_geoms = [feat["geometry"] for feat in adm0_data["features"]]

    v5_regions = {}
    for reg in REGIONS:
        in_tif = Path(v4_report["step7_mosaics"][reg]["mosaic_path"])
        out_tif = in_tif.parent / f"{reg}_biomass_mosaic_v5_india.tif"
        out_png = in_tif.parent / f"{reg}_biomass_preview_v5_india.png"

        with rasterio.open(in_tif) as src:
            band_descs = src.descriptions
            out_img, out_trans = rio_mask(src, india_geoms, crop=True, nodata=np.nan)
            out_meta = src.meta.copy()
            out_meta.update({
                "height": out_img.shape[1],
                "width": out_img.shape[2],
                "transform": out_trans,
                "nodata": np.nan,
                "compress": "lzw",
            })
        with rasterio.open(out_tif, "w", **out_meta) as dst:
            dst.write(out_img)
            for bi, d in enumerate(band_descs, 1):
                if d:
                    dst.set_band_description(bi, d)
        del out_img
        gc.collect()

        stats = compute_raster_stats(out_tif)
        save_preview_png(out_tif, out_png, f"{reg} Biomass v5 (India Clipped, AGB Mg/ha)")
        v4_s = v4_report["step7_mosaics"][reg]
        outside_km2 = round(v4_s["forest_area_km2"] - stats["forest_area_km2"], 1)
        outside_c = round(v4_s["total_carbon_mt_c"] - stats["total_carbon_mt_c"], 2)
        v5_regions[reg] = {
            **stats,
            "v4_forest_area_km2": v4_s["forest_area_km2"],
            "v4_total_carbon_mt_c": v4_s["total_carbon_mt_c"],
            "outside_india_forest_km2": outside_km2,
            "outside_india_carbon_mt_c": outside_c,
            "mosaic_path": str(out_tif),
            "preview_path": str(out_png),
        }
        log(f"  {reg}: v4={v4_s['forest_area_km2']:,.0f} km2 ({v4_s['total_carbon_mt_c']:.1f} Mt C) -> v5 India={stats['forest_area_km2']:,.0f} km2 ({stats['total_carbon_mt_c']:.1f} Mt C) | outside={outside_km2:,.0f} km2")

    # Clip combined mosaic
    comb_in = Path(v4_report["step7_combined"]["combined_mosaic_path"])
    comb_out = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v5.tif"
    comb_png = INDIA_DIR / "outputs" / "india_combined_biomass_preview_v5.png"

    with rasterio.open(comb_in) as src:
        band_descs = src.descriptions
        out_img, out_trans = rio_mask(src, india_geoms, crop=True, nodata=np.nan)
        out_meta = src.meta.copy()
        out_meta.update({
            "height": out_img.shape[1],
            "width": out_img.shape[2],
            "transform": out_trans,
            "nodata": np.nan,
            "compress": "lzw",
        })
    with rasterio.open(comb_out, "w", **out_meta) as dst:
        dst.write(out_img)
        for bi, d in enumerate(band_descs, 1):
            if d:
                dst.set_band_description(bi, d)
    del out_img
    gc.collect()

    comb_stats = compute_raster_stats(comb_out)
    save_preview_png(comb_out, comb_png, "Canopy India Combined Biomass v5 (India Clipped, AGB Mg/ha)")
    comb_v4 = v4_report["step7_combined"]
    comb_report = {
        **comb_stats,
        "v4_forest_area_km2": comb_v4["total_forest_area_km2"],
        "v4_total_carbon_mt_c": comb_v4["total_carbon_mt_c"],
        "outside_india_forest_km2": round(comb_v4["total_forest_area_km2"] - comb_stats["forest_area_km2"], 1),
        "outside_india_carbon_mt_c": round(comb_v4["total_carbon_mt_c"] - comb_stats["total_carbon_mt_c"], 2),
        "mosaic_path": str(comb_out),
        "preview_path": str(comb_png),
    }
    log(f"  COMBINED: v4={comb_v4['total_forest_area_km2']:,.0f} km2 ({comb_v4['total_carbon_mt_c']:.1f} Mt C) -> v5 India={comb_stats['forest_area_km2']:,.0f} km2 ({comb_stats['total_carbon_mt_c']:.1f} Mt C)")
    return v5_regions, comb_report


def step2_and_step4_states(comb_tif_path):
    log("=== STEP 2 & STEP 4: Per-State Biomass Table & Coverage Gaps ===")
    # Build union of all 111 exported tile footprints
    tile_boxes = []
    for reg in REGIONS:
        idx_path = REGION_ROOTS[reg] / "tile_index.csv"
        with open(idx_path, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("features_status") in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP"):
                    continue
                tile_boxes.append(box(
                    float(r["min_lon"]), float(r["min_lat"]),
                    float(r["max_lon"]), float(r["max_lat"])
                ))
    tiles_union = unary_union(tile_boxes)

    adm1_data = json.loads(ADM1_PATH.read_text(encoding="utf-8"))
    state_rows = []

    with rasterio.open(comb_tif_path) as src:
        raster_box = box(*src.bounds)
        for feat in adm1_data["features"]:
            st_name = feat["properties"].get("NAME_1", "Unknown")
            st_geom = shape(feat["geometry"])
            if not st_geom.is_valid:
                st_geom = st_geom.buffer(0)
            st_area_km2 = geom_area_km2(st_geom)
            covered_geom = st_geom.intersection(tiles_union)
            covered_km2 = geom_area_km2(covered_geom)
            cov_pct = (covered_km2 / st_area_km2 * 100.0) if st_area_km2 > 0 else 0.0
            uncovered_km2 = max(0.0, st_area_km2 - covered_km2)

            forest_km2 = 0.0
            mean_agb = 0.0
            carbon_mt = 0.0

            if st_geom.intersects(raster_box):
                try:
                    out_img, out_trans = rio_mask(src, [mapping(st_geom)], crop=True, nodata=np.nan)
                    agb = out_img[0]
                    valid = np.isfinite(agb) & (agb > 0)
                    if np.any(valid):
                        ra = pixel_area_km2_per_row(out_trans, agb.shape[0])[:, None]
                        area_grid = np.broadcast_to(ra, agb.shape)
                        v_agb = agb[valid].astype(np.float64)
                        v_area = area_grid[valid]
                        forest_km2 = float(v_area.sum())
                        mean_agb = float((v_agb * v_area).sum() / forest_km2)
                        carbon_mt = float((v_agb * 0.47 * v_area * 100.0).sum() / 1e6)
                except ValueError:
                    pass

            status = "COMPLETE" if cov_pct >= 80.0 else ("PARTIAL" if cov_pct > 0.5 else "UNCOVERED")
            state_rows.append({
                "state": st_name,
                "state_area_km2": round(st_area_km2, 1),
                "tile_coverage_pct": round(cov_pct, 1),
                "uncovered_area_km2": round(uncovered_km2, 1),
                "status": status,
                "forest_area_km2": round(forest_km2, 1),
                "mean_agb_mg_ha": round(mean_agb, 2),
                "total_carbon_mt_c": round(carbon_mt, 2),
                "known_forested": st_name in KNOWN_FORESTED_STATES,
            })

    state_rows.sort(key=lambda r: r["forest_area_km2"], reverse=True)
    csv_out = INDIA_DIR / "outputs" / "india_state_biomass_v5.csv"
    with open(csv_out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(state_rows[0].keys()))
        writer.writeheader()
        writer.writerows(state_rows)

    log(f"  Saved per-state table ({len(state_rows)} states/UTs) -> {csv_out}")
    return state_rows, str(csv_out)


def load_region_gedi_df(reg):
    gedi_dir = REGION_ROOTS[reg] / "tiles" / "gedi"
    dfs = []
    for fp in sorted(gedi_dir.glob("*_gedi.csv")):
        tid = fp.name.replace("_gedi.csv", "")
        try:
            df = pd.read_csv(fp)
        except pd.errors.EmptyDataError:
            continue
        if "agbd" not in df.columns and "agbd_mean" in df.columns:
            df = df.rename(columns={"agbd_mean": "agbd"})
        if "agbd" not in df.columns or len(df) == 0:
            continue
        req = ["agbd", "lon", "lat"] + FEATURE_COLS
        df = df.dropna(subset=[c for c in req if c in df.columns])
        df = df[df["agbd"] >= 0]
        if len(df) == 0:
            continue
        df["tile_id"] = tid
        dfs.append(df)
    full = pd.concat(dfs, ignore_index=True)
    full = full.drop_duplicates(subset=["lon", "lat", "agbd"])
    return full


def fit_predict_variant(mtype, X_tr, y_tr, X_te, fast_large=False):
    if mtype == "hist_gbr":
        m = HistGradientBoostingRegressor(
            max_iter=250, learning_rate=0.05, max_leaf_nodes=63, min_samples_leaf=20, random_state=42
        )
        m.fit(X_tr, y_tr)
        return np.clip(m.predict(X_te), 0, None).astype(np.float32)
    else:
        # rf or rf_calibrated
        if fast_large and len(y_tr) > 500000:
            m = RandomForestRegressor(
                n_estimators=50, max_samples=200000, min_samples_leaf=5,
                max_features="sqrt", n_jobs=-1, random_state=42
            )
        else:
            m = RandomForestRegressor(
                n_estimators=100, min_samples_leaf=5,
                max_features="sqrt", n_jobs=-1, random_state=42
            )
        m.fit(X_tr, y_tr)
        return m.predict(X_te).astype(np.float32)


def run_cv_scheme(mtype, X, y, groups, use_loto=False, fast_large=False):
    oof = np.zeros(len(y), dtype=np.float32)
    if use_loto:
        splitter = LeaveOneGroupOut()
        folds = list(splitter.split(X, y, groups=groups))
    else:
        n_splits = min(5, int(pd.Series(groups).nunique()))
        splitter = GroupKFold(n_splits=n_splits)
        folds = list(splitter.split(X, y, groups=groups))

    for tr, te in folds:
        oof[te] = fit_predict_variant(mtype, X[tr], y[tr], X[te], fast_large=fast_large)

    if mtype == "rf_calibrated":
        oof_cal = np.zeros(len(y), dtype=np.float32)
        for tr, te in folds:
            lr = LinearRegression().fit(oof[tr].reshape(-1, 1), y[tr])
            oof_cal[te] = np.clip(lr.predict(oof[te].reshape(-1, 1)), 0, None)
        oof = oof_cal

    return {
        "n_folds": len(folds),
        "r2": round(float(r2_score(y, oof)), 4),
        "rmse": round(float(root_mean_squared_error(y, oof)), 2),
        "bias": round(float(np.mean(oof - y)), 2),
        "mean_gedi_agb": round(float(np.mean(y)), 2),
        "mean_pred_agb": round(float(np.mean(oof)), 2),
    }


def step3_stricter_cv(v4_report):
    log("=== STEP 3: Stricter Spatial Validation (LOTO & 1-Degree Blocks) ===")
    cv_report = {}
    for reg in REGIONS:
        mtype = v4_report["step5_bias_reduction"][reg]["best_by_rmse"]
        v4_best_metrics = v4_report["step5_bias_reduction"][reg]["variants"][mtype]
        df = load_region_gedi_df(reg)
        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd"].to_numpy(dtype=np.float32)
        tiles = df["tile_id"].to_numpy()
        blocks_1deg = np.array([
            f"{int(np.floor(lo))}_{int(np.floor(la))}"
            for lo, la in zip(df["lon"].values, df["lat"].values)
        ])

        fast_large = (reg == "north_east")
        t0 = time.time()
        loto = run_cv_scheme(mtype, X, y, tiles, use_loto=True, fast_large=fast_large)
        b1deg = run_cv_scheme(mtype, X, y, blocks_1deg, use_loto=False, fast_large=fast_large)
        dt = time.time() - t0

        cv_report[reg] = {
            "model_type": mtype,
            "rows": int(len(y)),
            "tiles": int(pd.Series(tiles).nunique()),
            "cv_025deg_r2": v4_best_metrics["r2"],
            "cv_025deg_rmse": v4_best_metrics["rmse"],
            "cv_025deg_bias": v4_best_metrics["bias"],
            "cv_1deg": b1deg,
            "cv_loto": loto,
            "note": "RF subsampled max_samples=200k, n_estimators=50 for 41-tile LOTO speed" if fast_large else "",
        }
        log(f"  {reg} ({mtype}, {dt:.0f}s): 0.25deg R2={v4_best_metrics['r2']:.4f} | 1deg R2={b1deg['r2']:.4f} (RMSE={b1deg['rmse']:.2f}) | LOTO R2={loto['r2']:.4f} (RMSE={loto['rmse']:.2f}) | mean GEDI={loto['mean_gedi_agb']:.1f} vs Pred={loto['mean_pred_agb']:.1f}")
        del df, X, y
        gc.collect()

    return cv_report


def main():
    t0 = time.time()
    v4_report = json.loads((INDIA_DIR / "v4_pipeline_report.json").read_text(encoding="utf-8"))

    v5_regions, v5_combined = step1_clip_to_india(v4_report)
    state_rows, state_csv = step2_and_step4_states(v5_combined["mosaic_path"])
    cv_report = step3_stricter_cv(v4_report)

    out = {
        "elapsed_sec": round(time.time() - t0, 1),
        "boundary_source": "GADM 4.1 (gadm41_IND_0.json & gadm41_IND_1.json)",
        "disputed_area_note": "GADM 4.1 uses de facto boundaries (includes J&K, Ladakh, Arunachal Pradesh; excludes Aksai Chin and Pakistan-administered Kashmir).",
        "step1_v5_regions": v5_regions,
        "step1_v5_combined": v5_combined,
        "step2_state_csv": state_csv,
        "step2_states": state_rows,
        "step3_stricter_cv": cv_report,
    }
    out_json = INDIA_DIR / "v5_validation_report.json"
    out_json.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"ALL DONE in {out['elapsed_sec']}s! Saved {out_json}")


if __name__ == "__main__":
    main()
