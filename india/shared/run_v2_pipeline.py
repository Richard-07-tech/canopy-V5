"""
End-to-end v2 Local Pipeline for Canopy India (Steps 1-6).
Runs 100% on local downloaded files (no new Earth Engine tasks submitted).
Never overwrites v1 models or v1 mosaics; saves all new artifacts with _v2 suffix.
"""

import csv
import json
import re
import shutil
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.merge import merge
from rasterio.windows import from_bounds
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

PROJECT_ROOT = Path(r"c:\Users\estha\Downloads\skill")
EXTRACTED_DIR = PROJECT_ROOT / "datasets" / "extracted"
INDIA_DIR = PROJECT_ROOT / "india"

EXPECTED_BANDS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
    "forest",
]
FEATURE_COLS = [b for b in EXPECTED_BANDS if b != "forest"]
BLOCK_DEG = 0.25
OLD_NILGIRI_MEAN = 59.07
NILGIRI_BOUNDS = (76.20, 11.20, 76.90, 11.90)

REGION_META = {
    "western_ghats": {
        "extract_dir": EXTRACTED_DIR / "canopy_india",
        "root_dir": INDIA_DIR,
        "v1_model": INDIA_DIR / "models" / "western_ghats_v1.joblib",
        "v2_model": INDIA_DIR / "models" / "western_ghats_v2.joblib",
    },
    "moist_deciduous": {
        "extract_dir": EXTRACTED_DIR / "canopy_india_moist_deciduous",
        "root_dir": INDIA_DIR / "moist_deciduous",
        "v1_model": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v1.joblib",
        "v2_model": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v2.joblib",
    },
    "dry_deciduous": {
        "extract_dir": EXTRACTED_DIR / "canopy_india_dry_deciduous",
        "root_dir": INDIA_DIR / "dry_deciduous",
        "v1_model": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v1.joblib",
        "v2_model": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v2.joblib",
    },
}

TILE_RE = re.compile(r"^(N\d{2}_E\d{2})_(features\.tif|gedi\.csv)$")


def stage_extracted_files(issues):
    """Copy Drive-exported *_features.tif and *_gedi.csv into each region's tiles/ folders."""
    for region, cfg in REGION_META.items():
        src_dir = cfg["extract_dir"]
        feat_dst = cfg["root_dir"] / "tiles" / "features"
        gedi_dst = cfg["root_dir"] / "tiles" / "gedi"
        feat_dst.mkdir(parents=True, exist_ok=True)
        gedi_dst.mkdir(parents=True, exist_ok=True)
        if not src_dir.exists():
            issues.append(("HIGH", f"{region}: extracted folder missing ({src_dir})"))
            continue
        for fp in sorted(src_dir.iterdir()):
            if not fp.is_file():
                continue
            if fp.name.endswith("_features.tif"):
                shutil.copy2(fp, feat_dst / fp.name)
            elif fp.name.endswith("_gedi.csv"):
                shutil.copy2(fp, gedi_dst / fp.name)


def load_index(index_path):
    with open(index_path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_index(index_path, rows):
    fields = ["tile_id", "region", "min_lon", "min_lat", "max_lon", "max_lat", "features_status", "gedi_status"]
    with open(index_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def step1_and_2_inventory_and_sanity(issues):
    print("=" * 80)
    print("STEP 1 & 2: INVENTORY AND SANITY CHECKS")
    print("=" * 80)

    region_data = {}

    for region, cfg in REGION_META.items():
        root = cfg["root_dir"]
        feat_dir = root / "tiles" / "features"
        gedi_dir = root / "tiles" / "gedi"
        index_path = root / "tile_index.csv"

        feat_tiles = {}
        for fp in sorted(feat_dir.glob("*_features.tif")):
            m = TILE_RE.match(fp.name)
            if m:
                feat_tiles[m.group(1)] = fp

        gedi_tiles = {}
        for fp in sorted(gedi_dir.glob("*_gedi.csv")):
            m = TILE_RE.match(fp.name)
            if m:
                gedi_tiles[m.group(1)] = fp

        all_found = sorted(set(feat_tiles) | set(gedi_tiles))
        only_feat = sorted(set(feat_tiles) - set(gedi_tiles))
        only_gedi = sorted(set(gedi_tiles) - set(feat_tiles))

        # Update tile_index.csv to match local reality
        rows = load_index(index_path)
        bounds_map = {}
        for r in rows:
            tid = r["tile_id"]
            bounds_map[tid] = (
                float(r["min_lon"]), float(r["min_lat"]),
                float(r["max_lon"]), float(r["max_lat"]),
            )
            r["features_status"] = "COMPLETED" if tid in feat_tiles else "PENDING"
            r["gedi_status"] = "COMPLETED" if tid in gedi_tiles else "PENDING"
        save_index(index_path, rows)

        print(f"\n--- Region: {region} ({len(all_found)}/{len(rows)} tiles present locally) ---")
        if only_feat or only_gedi:
            print(f"  Incomplete pairs -> features-only: {only_feat}, gedi-only: {only_gedi}")
        else:
            print("  All present tiles have both features GeoTIFF and GEDI CSV.")

        # Inspect features GeoTIFFs
        tif_info = []
        for tid, fp in feat_tiles.items():
            size_mb = fp.stat().st_size / (1024 * 1024)
            with rasterio.open(fp) as src:
                descs = list(src.descriptions)
                bands_ok = (descs == EXPECTED_BANDS)
                if not bands_ok:
                    issues.append(("MEDIUM", f"{region}/{fp.name}: band descriptions {descs[:4]}... != expected; falling back to positional order"))
                data = src.read().astype(np.float32)
                nan_frac = float(np.mean(~np.isfinite(data)))
                idx = {b: i for i, b in enumerate(EXPECTED_BANDS)}
                forest = data[idx["forest"]]
                forest_frac = float(np.nanmean(forest >= 0.5))
                temp = data[idx["temp_mean_c"]]
                ndvi_dry = data[idx["s2_dry_NDVI"]]
                ndvi_mon = data[idx["s2_mon_NDVI"]]
                rain = data[idx["rain_annual_mm"]]
                elev = data[idx["elevation"]]

                t_min, t_max = float(np.nanmin(temp)), float(np.nanmax(temp))
                n_min = float(min(np.nanmin(ndvi_dry), np.nanmin(ndvi_mon)))
                n_max = float(max(np.nanmax(ndvi_dry), np.nanmax(ndvi_mon)))
                r_min, r_max = float(np.nanmin(rain)), float(np.nanmax(rain))
                e_min, e_max = float(np.nanmin(elev)), float(np.nanmax(elev))

                if t_max > 60 or t_min < -20:
                    issues.append(("HIGH", f"{region}/{tid}: temp_mean_c out of Celsius range ({t_min:.1f}..{t_max:.1f})"))
                if n_min < -1.01 or n_max > 1.01:
                    issues.append(("MEDIUM", f"{region}/{tid}: NDVI outside [-1,1] ({n_min:.3f}..{n_max:.3f})"))

                res = src.res
                print(
                    f"  [TIF] {tid}: {size_mb:.2f} MB | {src.crs} | res=({res[0]:.5f}, {res[1]:.5f}) | "
                    f"bands_match={bands_ok} | NaN={nan_frac*100:.2f}% | forest={forest_frac*100:.1f}%"
                )
                print(
                    f"        Sanity: temp={t_min:.1f}..{t_max:.1f} C | NDVI={n_min:.2f}..{n_max:.2f} | "
                    f"rain={r_min:.0f}..{r_max:.0f} mm/yr | elev={e_min:.0f}..{e_max:.0f} m"
                )
                tif_info.append({
                    "tile_id": tid, "path": str(fp), "size_mb": round(size_mb, 2),
                    "forest_frac": round(forest_frac, 4), "nan_frac": round(nan_frac, 4),
                })

        # Inspect and clean GEDI tables
        dfs = []
        raw_total = 0
        for tid, fp in gedi_tiles.items():
            size_mb = fp.stat().st_size / (1024 * 1024)
            df = pd.read_csv(fp)
            drop_meta = [c for c in ["system:index", ".geo"] if c in df.columns]
            if drop_meta:
                df = df.drop(columns=drop_meta)
            n_raw = len(df)
            raw_total += n_raw
            n_nan_agb = int(df["agbd_mean"].isna().sum())
            n_neg_agb = int((df["agbd_mean"] <= 0).sum())
            n_nan_feat = int(df[FEATURE_COLS].isna().any(axis=1).sum())

            # Bounds check
            n_oob = 0
            if tid in bounds_map:
                w, s, e, n = bounds_map[tid]
                oob = (df["lon"] < w - 0.01) | (df["lon"] > e + 0.01) | (df["lat"] < s - 0.01) | (df["lat"] > n + 0.01)
                n_oob = int(oob.sum())
                if n_oob > 0:
                    issues.append(("LOW", f"{region}/{tid}: {n_oob} GEDI points outside tile bounds (dropped)"))
                    df = df[~oob]

            # Clean NaN/negative agbd and NaN features
            if n_nan_agb > 0 or n_neg_agb > 0:
                issues.append(("MEDIUM", f"{region}/{tid}: dropped {n_nan_agb} NaN and {n_neg_agb} <=0 agbd_mean rows"))
            if n_nan_feat > 0:
                issues.append(("LOW", f"{region}/{tid}: dropped {n_nan_feat} rows with NaN feature values"))

            df = df.dropna(subset=["lon", "lat", "agbd_mean"] + FEATURE_COLS)
            df = df[df["agbd_mean"] > 0].copy()
            df["tile_id"] = tid

            print(
                f"  [GEDI] {tid}: {size_mb:.2f} MB | raw={n_raw:,} -> clean={len(df):,} | cols={len(df.columns)-1} | "
                f"AGBD min/mean/max = {df['agbd_mean'].min():.1f} / {df['agbd_mean'].mean():.1f} / {df['agbd_mean'].max():.1f} | "
                f"nan_agb={n_nan_agb}, neg_agb={n_neg_agb}, oob={n_oob}"
            )
            dfs.append(df)

        if not dfs:
            raise RuntimeError(f"No GEDI data found for {region}!")

        merged = pd.concat(dfs, ignore_index=True)
        before_dup = len(merged)
        merged = merged.drop_duplicates(subset=["lon", "lat"]).reset_index(drop=True)
        n_dups = before_dup - len(merged)
        if n_dups > 0:
            issues.append(("LOW", f"{region}: dropped {n_dups} duplicate (lon, lat) rows across tiles"))
            print(f"  Dropped {n_dups} duplicate rows across tiles -> {len(merged):,} unique rows.")

        region_data[region] = {
            "df": merged,
            "feat_tiles": feat_tiles,
            "gedi_tiles": gedi_tiles,
            "index_rows": rows,
            "tif_info": tif_info,
        }

    return region_data


def evaluate_tiers(y_true, y_pred):
    tiers = {}
    for label, mask in [
        ("Low (<50)", y_true < 50),
        ("Medium (50-120)", (y_true >= 50) & (y_true <= 120)),
        ("High (>120)", y_true > 120),
    ]:
        n_t = int(np.sum(mask))
        if n_t > 0:
            tiers[label] = {
                "n": n_t,
                "bias": float(np.mean(y_pred[mask] - y_true[mask])),
                "rmse": float(root_mean_squared_error(y_true[mask], y_pred[mask])),
            }
        else:
            tiers[label] = {"n": 0, "bias": float("nan"), "rmse": float("nan")}
    return tiers


def step3_retrain_v2(region_data, issues):
    print("\n" + "=" * 80)
    print("STEP 3: RETRAIN REGIONAL MODELS (v2) WITH SPATIAL BLOCK CV")
    print("=" * 80)

    v2_models = {}
    v2_summaries = {}

    for region, rdata in region_data.items():
        cfg = REGION_META[region]
        df = rdata["df"]
        n_rows = len(df)
        low_conf = n_rows < 500
        if low_conf:
            issues.append(("MEDIUM", f"{region}: only {n_rows} training rows (<500) -> marked LOW-CONFIDENCE"))

        bx = np.floor(df["lon"] / BLOCK_DEG).astype(int)
        by = np.floor(df["lat"] / BLOCK_DEG).astype(int)
        groups = (bx.astype(str) + "_" + by.astype(str)).to_numpy()
        n_blocks = int(pd.Series(groups).nunique())
        n_splits = min(5, n_blocks)

        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd_mean"].to_numpy(dtype=np.float32)

        gkf = GroupKFold(n_splits=n_splits)
        oof_pred = np.zeros_like(y, dtype=np.float64)
        oof_base = np.zeros_like(y, dtype=np.float64)

        print(f"\n--- {region} v2 ({'LOW-CONFIDENCE' if low_conf else 'OK'}) ---")
        print(f"Rows: {n_rows:,} | Spatial blocks (0.25°): {n_blocks} | {n_splits}-fold GroupKFold")
        print(f"{'Fold':<6} {'N':<7} {'R2':>8} {'RMSE':>9} {'Bias':>9} | {'Base RMSE':>10}")
        print("-" * 60)

        for fold, (tr, te) in enumerate(gkf.split(X, y, groups), start=1):
            rf = RandomForestRegressor(
                n_estimators=200, min_samples_leaf=3, max_features="sqrt", random_state=42 + fold, n_jobs=-1
            )
            rf.fit(X[tr], y[tr])
            pred = rf.predict(X[te])
            base = np.full(len(te), y[tr].mean())
            oof_pred[te] = pred
            oof_base[te] = base

            print(
                f"{fold:<6} {len(te):<7} {r2_score(y[te], pred):>8.4f} "
                f"{root_mean_squared_error(y[te], pred):>9.2f} {np.mean(pred - y[te]):>+9.2f} | "
                f"{root_mean_squared_error(y[te], base):>10.2f}"
            )

        ov_r2 = float(r2_score(y, oof_pred))
        ov_rmse = float(root_mean_squared_error(y, oof_pred))
        ov_bias = float(np.mean(oof_pred - y))
        base_rmse = float(root_mean_squared_error(y, oof_base))
        tiers = evaluate_tiers(y, oof_pred)

        print("-" * 60)
        print(f"{'ALL':<6} {n_rows:<7} {ov_r2:>8.4f} {ov_rmse:>9.2f} {ov_bias:>+9.2f} | {base_rmse:>10.2f}")
        print("Tier bias (pred - actual):")
        for tl, tm in tiers.items():
            print(f"  {tl:<16s}: n={tm['n']:<5d} | bias={tm['bias']:>+7.2f} | RMSE={tm['rmse']:>6.2f}")

        # Fit final v2 model on all rows
        final_rf = RandomForestRegressor(
            n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1
        )
        final_rf.fit(X, y)

        imps = sorted(zip(FEATURE_COLS, final_rf.feature_importances_), key=lambda x: x[1], reverse=True)
        top5 = [(k, round(float(v), 4)) for k, v in imps[:5]]
        print("Top 5 features:", ", ".join(f"{k} ({v:.3f})" for k, v in top5))

        # Read v1 metrics for comparison (read-only)
        v1_cv = None
        if cfg["v1_model"].exists():
            v1_bundle = joblib.load(cfg["v1_model"])
            v1_cv = v1_bundle.get("cv_metrics")

        # Save v2 model bundle (never overwrite v1)
        cfg["v2_model"].parent.mkdir(parents=True, exist_ok=True)
        bundle = {
            "region": region,
            "version": "v2",
            "low_confidence": low_conf,
            "model": final_rf,
            "feature_names": FEATURE_COLS,
            "cv_metrics": {
                "r2": ov_r2,
                "rmse_mg_ha": ov_rmse,
                "bias_mg_ha": ov_bias,
                "baseline_rmse_mg_ha": base_rmse,
                "n_samples": n_rows,
                "n_blocks": n_blocks,
                "tiers": tiers,
                "top5_features": top5,
            },
        }
        joblib.dump(bundle, cfg["v2_model"])
        print(f"Saved: {cfg['v2_model']}")

        v2_models[region] = final_rf
        v2_summaries[region] = {
            "n_tiles": len(rdata["feat_tiles"]),
            "n_rows": n_rows,
            "n_blocks": n_blocks,
            "low_confidence": low_conf,
            "v1_cv": v1_cv,
            "v2_cv": bundle["cv_metrics"],
            "model_path": str(cfg["v2_model"]),
        }

    return v2_models, v2_summaries


def step4_cross_region(region_data, v2_models):
    print("\n" + "=" * 80)
    print("STEP 4: CROSS-REGION GENERALIZATION CHECK (ALL 6 PAIRINGS)")
    print("=" * 80)

    regions = list(REGION_META.keys())
    results = []
    print(f"{'Train Region':<18} -> {'Test Region':<18} | {'R2':>8} | {'RMSE (Mg/ha)':>12} | {'Bias (Mg/ha)':>12}")
    print("-" * 80)
    for tr_r in regions:
        model = v2_models[tr_r]
        for te_r in regions:
            if tr_r == te_r:
                continue
            df_te = region_data[te_r]["df"]
            X_te = df_te[FEATURE_COLS].to_numpy(dtype=np.float32)
            y_te = df_te["agbd_mean"].to_numpy(dtype=np.float32)
            pred = model.predict(X_te)
            r2 = float(r2_score(y_te, pred))
            rmse = float(root_mean_squared_error(y_te, pred))
            bias = float(np.mean(pred - y_te))
            print(f"{tr_r:<18} -> {te_r:<18} | {r2:>8.4f} | {rmse:>12.2f} | {bias:>+12.2f}")
            results.append({"train": tr_r, "test": te_r, "r2": r2, "rmse": rmse, "bias": bias})
    return results


def step5_predict_and_mosaic_v2(region_data, v2_models):
    print("\n" + "=" * 80)
    print("STEP 5: PREDICT TILE-BY-TILE AND MOSAIC (v2)")
    print("=" * 80)

    mosaic_summaries = {}

    for region, rdata in region_data.items():
        cfg = REGION_META[region]
        out_dir = cfg["root_dir"] / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        model = v2_models[region]

        pred_paths = []
        for tid, tif_path in sorted(rdata["feat_tiles"].items()):
            out_tile = out_dir / f"{tid}_pred_v2.tif"
            with rasterio.open(tif_path) as src:
                descs = list(src.descriptions)
                bnames = descs if descs == EXPECTED_BANDS else EXPECTED_BANDS
                idx = {b: i for i, b in enumerate(bnames)}
                data = src.read().astype(np.float32)
                h, w = src.height, src.width

                forest = data[idx["forest"]]
                feats = np.stack([data[idx[f]] for f in FEATURE_COLS], axis=-1)
                valid = (forest >= 0.5) & np.all(np.isfinite(feats), axis=-1)

                agb = np.full((h, w), np.nan, dtype=np.float32)
                if np.any(valid):
                    agb[valid] = model.predict(feats[valid]).astype(np.float32)
                carbon = agb * np.float32(0.47)
                co2e = carbon * np.float32(3.67)

                profile = src.profile.copy()
                profile.update(count=3, dtype="float32", nodata=np.nan, compress="deflate")
                with rasterio.open(out_tile, "w", **profile) as dst:
                    dst.write(agb, 1)
                    dst.write(carbon, 2)
                    dst.write(co2e, 3)
                    dst.set_band_description(1, "agb_mg_ha")
                    dst.set_band_description(2, "carbon_t_ha")
                    dst.set_band_description(3, "co2e_t_ha")
            pred_paths.append(out_tile)
            print(f"  Predicted {region}/{tid} -> {out_tile.name} ({int(np.sum(valid)):,} forest px)")

        mosaic_path = out_dir / f"{region}_biomass_mosaic_v2.tif"
        srcs = [rasterio.open(p) for p in pred_paths]
        try:
            mosaic, transform = merge(srcs, nodata=np.nan)
            meta = srcs[0].meta.copy()
            meta.update(height=mosaic.shape[1], width=mosaic.shape[2], transform=transform, compress="deflate", nodata=np.nan)
            with rasterio.open(mosaic_path, "w", **meta) as dst:
                dst.write(mosaic)
                dst.set_band_description(1, "agb_mg_ha")
                dst.set_band_description(2, "carbon_t_ha")
                dst.set_band_description(3, "co2e_t_ha")
        finally:
            for s in srcs:
                s.close()

        agb_band = mosaic[0]
        vals = agb_band[np.isfinite(agb_band)]
        agb_min, agb_mean, agb_max = float(np.min(vals)), float(np.mean(vals)), float(np.max(vals))

        # Nilgiri comparison specifically on western_ghats within [76.20, 11.20, 76.90, 11.90]
        nilgiri_mean = None
        if region == "western_ghats":
            with rasterio.open(mosaic_path) as msrc:
                win = from_bounds(*NILGIRI_BOUNDS, transform=msrc.transform)
                nil_arr = msrc.read(1, window=win, boundless=True, fill_value=np.nan)
                nil_vals = nil_arr[np.isfinite(nil_arr)]
                if nil_vals.size > 0:
                    nilgiri_mean = float(np.mean(nil_vals))

        # Preview PNG
        preview_path = out_dir / f"{region}_preview_v2.png"
        fig, ax = plt.subplots(figsize=(8, 6), dpi=150)
        im = ax.imshow(agb_band, cmap="YlGn", vmin=0, vmax=max(120.0, float(np.percentile(vals, 98))))
        ax.set_title(f"{region} v2 AGB (mean {agb_mean:.1f} Mg/ha)")
        ax.axis("off")
        cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
        cbar.set_label("Aboveground Biomass (Mg/ha)")
        fig.tight_layout()
        fig.savefig(preview_path, bbox_inches="tight")
        plt.close(fig)

        print(
            f"  [MOSAIC] {mosaic_path.name}: {vals.size:,} forest px | "
            f"AGB min/mean/max = {agb_min:.2f} / {agb_mean:.2f} / {agb_max:.2f} Mg/ha"
        )
        if nilgiri_mean is not None:
            diff_pct = ((nilgiri_mean - OLD_NILGIRI_MEAN) / OLD_NILGIRI_MEAN) * 100.0
            print(
                f"  [NILGIRI CHECK] [76.2-76.9E, 11.2-11.9N] mean = {nilgiri_mean:.2f} Mg/ha "
                f"vs old prototype {OLD_NILGIRI_MEAN:.2f} Mg/ha ({diff_pct:+.1f}%)"
            )

        mosaic_summaries[region] = {
            "forest_pixels": int(vals.size),
            "agb_min": agb_min,
            "agb_mean": agb_mean,
            "agb_max": agb_max,
            "carbon_mean": agb_mean * 0.47,
            "co2e_mean": agb_mean * 0.47 * 3.67,
            "nilgiri_mean": nilgiri_mean,
            "mosaic_path": str(mosaic_path),
            "preview_path": str(preview_path),
        }

    return mosaic_summaries


def step6_gap_report(region_data):
    print("\n" + "=" * 80)
    print("STEP 6: GAP REPORT AND EECU COST ESTIMATE (READ-ONLY, NO EXPORTS)")
    print("=" * 80)

    # Read EECU usage of completed tasks via ee.batch.Task.list / ee.data.getOperation
    eecu_per_tile_hrs = None
    eecu_details = []
    try:
        import ee
        ee.Initialize(project="project-c7612198-0a88-4823-8cc")
        tasks = ee.batch.Task.list()[:12]
        feat_sec, gedi_sec = [], []
        for t in tasks:
            if t.state != "COMPLETED":
                continue
            st = t.status()
            desc = t.config.get("description", "")
            eecu_s = st.get("batch_eecu_usage_seconds")
            if eecu_s is None and "name" in st:
                try:
                    op = ee.data.getOperation(st["name"])
                    eecu_s = op.get("metadata", {}).get("batchEecuUsageSeconds")
                except Exception:
                    pass
            if eecu_s is not None:
                eecu_details.append((desc, float(eecu_s)))
                if "features" in desc:
                    feat_sec.append(float(eecu_s))
                elif "gedi" in desc:
                    gedi_sec.append(float(eecu_s))
        if feat_sec or gedi_sec:
            avg_feat = float(np.mean(feat_sec)) if feat_sec else 0.0
            avg_gedi = float(np.mean(gedi_sec)) if gedi_sec else 0.0
            eecu_per_tile_hrs = (avg_feat + avg_gedi) / 3600.0
            print(
                f"Observed EECU usage across {len(eecu_details)} finished tasks: "
                f"avg feature={avg_feat:.1f}s, avg GEDI={avg_gedi:.1f}s -> ~{eecu_per_tile_hrs:.3f} EECU-hrs/tile"
            )
    except Exception as ex:
        print(f"Could not read EECU usage from EE operations ({ex}); listing missing tiles only.")

    gaps = {}
    total_missing = 0
    for region, rdata in region_data.items():
        missing = [
            r["tile_id"] for r in rdata["index_rows"]
            if r["features_status"] != "COMPLETED" or r["gedi_status"] != "COMPLETED"
        ]
        total_missing += len(missing)
        est = f" (~{len(missing) * eecu_per_tile_hrs:.2f} EECU-hrs)" if eecu_per_tile_hrs is not None else ""
        print(f"  {region:<16s}: {len(missing):2d} missing of {len(rdata['index_rows']):2d} tiles{est}")
        print(f"    Missing: {', '.join(missing)}")
        gaps[region] = {
            "total": len(rdata["index_rows"]),
            "done": len(rdata["index_rows"]) - len(missing),
            "missing": missing,
            "est_eecu_hrs": round(len(missing) * eecu_per_tile_hrs, 2) if eecu_per_tile_hrs is not None else None,
        }

    if eecu_per_tile_hrs is not None:
        print(f"  TOTAL missing across 3 regions: {total_missing} tiles (~{total_missing * eecu_per_tile_hrs:.2f} EECU-hrs of 150 quota)")

    return gaps, eecu_per_tile_hrs


def main():
    issues = []
    stage_extracted_files(issues)
    region_data = step1_and_2_inventory_and_sanity(issues)
    v2_models, v2_summaries = step3_retrain_v2(region_data, issues)
    cross_res = step4_cross_region(region_data, v2_models)
    mosaic_summaries = step5_predict_and_mosaic_v2(region_data, v2_models)
    gaps, eecu_per_tile_hrs = step6_gap_report(region_data)

    report = {
        "v2_summaries": v2_summaries,
        "cross_region": cross_res,
        "mosaics": mosaic_summaries,
        "gaps": gaps,
        "eecu_per_tile_hrs": eecu_per_tile_hrs,
        "issues": issues,
    }
    out_json = INDIA_DIR / "v2_pipeline_report.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved full JSON report to: {out_json}")
    print("\n--- ISSUES & FIXES LOG ---")
    if not issues:
        print("  None.")
    for sev, msg in issues:
        print(f"  [{sev}] {msg}")


if __name__ == "__main__":
    main()
