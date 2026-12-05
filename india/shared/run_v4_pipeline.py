"""
End-to-end v4 Local Pipeline for Canopy India (6 regions, 111 tiles, Steps 1-7).
- Zero Earth Engine calls. Local files only.
- Never overwrites v1/v2/v3 outputs (saves all new artifacts as _v4 / _v4_best).
- Low-RAM: float32 arrays and tile-by-tile rasterio prediction + chunked RF std.
"""

import csv
import gc
import json
import math
import re
import shutil
import time
import zipfile
from collections import defaultdict
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.merge import merge
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

PROJECT_ROOT = Path(r"c:\Users\estha\Downloads\skill")
DATASETS_DIR = PROJECT_ROOT / "datasets"
EXTRACTED_DIR = DATASETS_DIR / "extracted"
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

TILE_RE = re.compile(r"(N\d{2}_E\d{2})_(features\.tif|gedi\.csv)$")


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def extract_and_stage_all(issues):
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    for zf in sorted(DATASETS_DIR.glob("*.zip")):
        log(f"Extracting {zf.name}...")
        with zipfile.ZipFile(zf, "r") as z:
            for member in z.infolist():
                if member.is_dir():
                    continue
                target = EXTRACTED_DIR / member.filename
                if not target.exists() or target.stat().st_size != member.file_size:
                    z.extract(member, EXTRACTED_DIR)

    # Map tile_ids from each region's tile_index.csv
    tile_to_regions = defaultdict(list)
    for reg in REGIONS:
        idx_path = REGION_ROOTS[reg] / "tile_index.csv"
        with open(idx_path, "r", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                tile_to_regions[r["tile_id"]].append(reg)

    staged = 0
    for fp in sorted(DATASETS_DIR.rglob("*")):
        if not fp.is_file() or fp.suffix.lower() == ".zip":
            continue
        m = TILE_RE.search(fp.name)
        if not m:
            continue
        tid, kind = m.group(1), m.group(2)
        regs = tile_to_regions.get(tid, [])
        if not regs:
            issues.append(("LOW", f"Unmapped tile file in datasets/: {fp.name}"))
            continue
        # If tile belongs to multiple regions, route by folder name if possible, else all matching
        parent_str = str(fp.parent).lower()
        chosen_regs = [r for r in regs if r in parent_str] or regs
        sub = "features" if kind == "features.tif" else "gedi"
        for reg in chosen_regs:
            dst = REGION_ROOTS[reg] / "tiles" / sub / f"{tid}_{kind}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists() or dst.stat().st_size != fp.stat().st_size:
                shutil.copy2(fp, dst)
                staged += 1
    log(f"Staged {staged} new/updated file(s) into region tile folders.")


def load_index(reg):
    path = REGION_ROOTS[reg] / "tile_index.csv"
    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames


def save_index(reg, rows, fieldnames):
    path = REGION_ROOTS[reg] / "tile_index.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def compute_bias_by_bin(y_true, y_pred):
    res = {}
    bins = [("low", y_true < 50), ("medium", (y_true >= 50) & (y_true <= 120)), ("high", y_true > 120)]
    for name, mask in bins:
        n = int(mask.sum())
        if n > 0:
            res[name] = {
                "n": n,
                "bias": float(np.mean(y_pred[mask] - y_true[mask])),
                "rmse": float(root_mean_squared_error(y_true[mask], y_pred[mask])),
            }
        else:
            res[name] = {"n": 0, "bias": None, "rmse": None}
    return res


def assign_spatial_blocks(df, block_deg=BLOCK_DEG):
    bx = np.floor(df["lon"].values / block_deg).astype(int)
    by = np.floor(df["lat"].values / block_deg).astype(int)
    return pd.Series([f"{x}_{y}" for x, y in zip(bx, by)], index=df.index)


def parse_lon_lat_from_geo(df):
    if "lon" in df.columns and "lat" in df.columns:
        return df
    if ".geo" in df.columns:
        lons, lats = [], []
        for g in df[".geo"]:
            try:
                obj = json.loads(g)
                coords = obj["coordinates"]
                lons.append(float(coords[0]))
                lats.append(float(coords[1]))
            except Exception:
                lons.append(np.nan)
                lats.append(np.nan)
        df["lon"] = lons
        df["lat"] = lats
    return df


def step1_inventory_and_sanity(issues):
    log("=== STEP 1: Inventory and Sanity Checks ===")
    extract_and_stage_all(issues)
    inv_report = {}
    region_dfs = {}
    slope_gt30_forest_frac = {}

    for reg in REGIONS:
        rows, fieldnames = load_index(reg)
        expected_tiles = [
            r for r in rows
            if r.get("features_status") not in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP")
        ]
        feat_dir = REGION_ROOTS[reg] / "tiles" / "features"
        gedi_dir = REGION_ROOTS[reg] / "tiles" / "gedi"

        present_both = []
        missing_feat = []
        missing_gedi = []
        band_mismatch = []
        crs_set = set()
        res_set = set()
        nan_fracs = []
        gedi_row_counts = []
        dfs = []

        forest_px_total = 0
        forest_px_slope_gt30 = 0
        temp_min, temp_max = np.inf, -np.inf
        ndvi_min, ndvi_max = np.inf, -np.inf

        dropped_nan = 0
        dropped_neg = 0
        dropped_oob = 0

        for r in expected_tiles:
            tid = r["tile_id"]
            f_path = feat_dir / f"{tid}_features.tif"
            g_path = gedi_dir / f"{tid}_gedi.csv"
            has_f = f_path.exists()
            has_g = g_path.exists()
            if not has_f:
                missing_feat.append(tid)
            if not has_g:
                missing_gedi.append(tid)
            if has_f and has_g:
                present_both.append(tid)
                r["features_status"] = "DOWNLOADED"
                r["gedi_status"] = "DOWNLOADED"

            if has_f:
                with rasterio.open(f_path) as src:
                    crs_set.add(str(src.crs))
                    res_set.add((round(abs(src.res[0]), 6), round(abs(src.res[1]), 6)))
                    descs = list(src.descriptions)
                    if descs != EXPECTED_BANDS:
                        band_mismatch.append((tid, descs))
                    # Read only forest, slope, temp_mean_c, s2_dry_NDVI for fast sanity
                    idx_forest = EXPECTED_BANDS.index("forest") + 1
                    idx_slope = EXPECTED_BANDS.index("slope") + 1
                    idx_temp = EXPECTED_BANDS.index("temp_mean_c") + 1
                    idx_ndvi = EXPECTED_BANDS.index("s2_dry_NDVI") + 1
                    b_forest = src.read(idx_forest)
                    b_slope = src.read(idx_slope)
                    b_temp = src.read(idx_temp)
                    b_ndvi = src.read(idx_ndvi)

                    nan_fracs.append(float(np.isnan(b_ndvi).mean()))
                    fmask = (b_forest == 1) & np.isfinite(b_slope)
                    forest_px_total += int(fmask.sum())
                    forest_px_slope_gt30 += int((fmask & (b_slope > 30.0)).sum())

                    t_fin = b_temp[np.isfinite(b_temp)]
                    if t_fin.size > 0:
                        temp_min = min(temp_min, float(t_fin.min()))
                        temp_max = max(temp_max, float(t_fin.max()))
                    n_fin = b_ndvi[np.isfinite(b_ndvi)]
                    if n_fin.size > 0:
                        ndvi_min = min(ndvi_min, float(n_fin.min()))
                        ndvi_max = max(ndvi_max, float(n_fin.max()))

            if has_g:
                try:
                    df = pd.read_csv(g_path)
                except pd.errors.EmptyDataError:
                    issues.append(("LOW", f"{reg}: {tid}_gedi.csv is empty (0 GEDI rows)"))
                    gedi_row_counts.append(0)
                    continue
                if "agbd" not in df.columns and "agbd_mean" in df.columns:
                    df = df.rename(columns={"agbd_mean": "agbd"})
                if "agbd" not in df.columns:
                    issues.append(("LOW", f"{reg}: {tid}_gedi.csv missing agbd/agbd_mean column"))
                    gedi_row_counts.append(0)
                    continue
                df = parse_lon_lat_from_geo(df)
                n0 = len(df)
                if n0 == 0:
                    gedi_row_counts.append(0)
                    continue
                # Drop NaN agbd or NaN features
                req_cols = ["agbd"] + FEATURE_COLS + ["lon", "lat"]
                avail_req = [c for c in req_cols if c in df.columns]
                before = len(df)
                df = df.dropna(subset=avail_req)
                dropped_nan += before - len(df)

                # Drop negative agbd
                before = len(df)
                df = df[df["agbd"] >= 0]
                dropped_neg += before - len(df)

                # Bounds check (allow tiny 0.01 deg buffer)
                min_lon, min_lat = float(r["min_lon"]) - 0.01, float(r["min_lat"]) - 0.01
                max_lon, max_lat = float(r["max_lon"]) + 0.01, float(r["max_lat"]) + 0.01
                before = len(df)
                df = df[(df["lon"] >= min_lon) & (df["lon"] <= max_lon) & (df["lat"] >= min_lat) & (df["lat"] <= max_lat)]
                dropped_oob += before - len(df)

                df["tile_id"] = tid
                df["region"] = reg
                gedi_row_counts.append(len(df))
                if len(df) > 0:
                    dfs.append(df)

        save_index(reg, rows, fieldnames)

        if dfs:
            full_df = pd.concat(dfs, ignore_index=True)
            before_dup = len(full_df)
            full_df = full_df.drop_duplicates(subset=["lon", "lat", "agbd"])
            dropped_dup = before_dup - len(full_df)
        else:
            full_df = pd.DataFrame()
            dropped_dup = 0

        if dropped_nan > 0:
            issues.append(("LOW", f"{reg}: dropped {dropped_nan} GEDI rows with NaN agbd/features"))
        if dropped_neg > 0:
            issues.append(("LOW", f"{reg}: dropped {dropped_neg} GEDI rows with negative agbd"))
        if dropped_oob > 0:
            issues.append(("LOW", f"{reg}: dropped {dropped_oob} GEDI rows outside tile bounds"))
        if dropped_dup > 0:
            issues.append(("LOW", f"{reg}: dropped {dropped_dup} duplicate GEDI rows across tiles"))
        if band_mismatch:
            issues.append(("HIGH", f"{reg}: {len(band_mismatch)} tiles had band mismatch"))
        if missing_feat or missing_gedi:
            issues.append(("MEDIUM", f"{reg}: missing features={missing_feat}, missing gedi={missing_gedi}"))

        slope_gt30_frac = (forest_px_slope_gt30 / forest_px_total) if forest_px_total > 0 else 0.0
        slope_gt30_forest_frac[reg] = {
            "forest_px_total": forest_px_total,
            "forest_px_slope_gt30": forest_px_slope_gt30,
            "frac_slope_gt30": round(slope_gt30_frac, 4),
        }

        inv_report[reg] = {
            "expected_tiles": len(expected_tiles),
            "present_both": len(present_both),
            "missing_features": missing_feat,
            "missing_gedi": missing_gedi,
            "band_order_ok": len(band_mismatch) == 0,
            "crs": sorted(crs_set),
            "resolutions": [list(x) for x in sorted(res_set)],
            "mean_nan_frac": round(float(np.mean(nan_fracs)), 4) if nan_fracs else None,
            "temp_c_range": [round(temp_min, 2), round(temp_max, 2)] if np.isfinite(temp_min) else None,
            "ndvi_range": [round(ndvi_min, 3), round(ndvi_max, 3)] if np.isfinite(ndvi_min) else None,
            "total_gedi_rows": int(len(full_df)),
            "rows_per_tile_min": int(min(gedi_row_counts)) if gedi_row_counts else 0,
            "rows_per_tile_median": float(np.median(gedi_row_counts)) if gedi_row_counts else 0.0,
            "rows_per_tile_max": int(max(gedi_row_counts)) if gedi_row_counts else 0,
            "dropped_nan": int(dropped_nan),
            "dropped_neg": int(dropped_neg),
            "dropped_oob": int(dropped_oob),
            "dropped_dup": int(dropped_dup),
        }
        region_dfs[reg] = full_df
        log(f"  {reg}: {len(present_both)}/{len(expected_tiles)} tiles | {len(full_df):,} GEDI rows | rows/tile min={inv_report[reg]['rows_per_tile_min']} med={inv_report[reg]['rows_per_tile_median']:.0f} max={inv_report[reg]['rows_per_tile_max']} | forest slope>30deg={slope_gt30_frac*100:.1f}%")

    return inv_report, region_dfs, slope_gt30_forest_frac


def make_rf():
    return RandomForestRegressor(
        n_estimators=100,
        min_samples_leaf=5,
        max_features="sqrt",
        n_jobs=-1,
        random_state=42,
    )


def make_hgb():
    return HistGradientBoostingRegressor(
        max_iter=250,
        learning_rate=0.05,
        max_leaf_nodes=63,
        min_samples_leaf=20,
        random_state=42,
    )


def step2_and_step5_per_region(region_dfs, issues):
    log("=== STEP 2 & STEP 5: Per-Region Models (v4) & Bias Reduction ===")
    step2_report = {}
    step5_report = {}
    best_models_info = {}
    oof_store = {}

    for reg in REGIONS:
        df = region_dfs[reg]
        n_rows = len(df)
        low_conf = n_rows < 500
        if low_conf:
            issues.append(("HIGH", f"{reg}: LOW-CONFIDENCE (<500 GEDI rows: {n_rows})"))

        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd"].to_numpy(dtype=np.float32)
        blocks = assign_spatial_blocks(df)
        n_blocks = int(blocks.nunique())
        n_splits = min(5, n_blocks)
        gkf = GroupKFold(n_splits=n_splits)
        folds = list(gkf.split(X, y, groups=blocks))

        # Baseline: predict-the-mean per fold
        oof_base = np.zeros(n_rows, dtype=np.float32)
        oof_rf = np.zeros(n_rows, dtype=np.float32)
        oof_hgb = np.zeros(n_rows, dtype=np.float32)
        oof_log_duan = np.zeros(n_rows, dtype=np.float32)

        fold_metrics_rf = []
        feat_imps = np.zeros(len(FEATURE_COLS), dtype=np.float64)

        for fi, (tr, te) in enumerate(folds):
            X_tr, y_tr = X[tr], y[tr]
            X_te, y_te = X[te], y[te]

            oof_base[te] = float(np.mean(y_tr))

            # (a) RF
            rf = make_rf()
            rf.fit(X_tr, y_tr)
            p_rf = rf.predict(X_te)
            oof_rf[te] = p_rf
            feat_imps += rf.feature_importances_ / n_splits
            fold_metrics_rf.append({
                "fold": fi + 1,
                "n": int(len(te)),
                "r2": round(float(r2_score(y_te, p_rf)), 4),
                "rmse": round(float(root_mean_squared_error(y_te, p_rf)), 2),
                "bias": round(float(np.mean(p_rf - y_te)), 2),
            })

            # (b) HistGBR
            hgb = make_hgb()
            hgb.fit(X_tr, y_tr)
            oof_hgb[te] = np.clip(hgb.predict(X_te), 0, None)

            # (c) RF on log(1+y) + Duan smearing
            rf_log = make_rf()
            y_tr_log = np.log1p(y_tr)
            rf_log.fit(X_tr, y_tr_log)
            resid_log = y_tr_log - rf_log.predict(X_tr)
            smear = float(np.mean(np.exp(resid_log)))
            p_log_te = rf_log.predict(X_te)
            oof_log_duan[te] = np.clip(np.exp(p_log_te) * smear - 1.0, 0, None)

        # (d) RF + out-of-fold linear calibration (leak-free: fit on other folds' OOF)
        oof_rf_cal = np.zeros(n_rows, dtype=np.float32)
        for fi, (tr, te) in enumerate(folds):
            lr = LinearRegression()
            lr.fit(oof_rf[tr].reshape(-1, 1), y[tr])
            oof_rf_cal[te] = np.clip(lr.predict(oof_rf[te].reshape(-1, 1)), 0, None)

        top5_idx = np.argsort(feat_imps)[::-1][:5]
        top5 = [(FEATURE_COLS[i], round(float(feat_imps[i]), 4)) for i in top5_idx]

        best_fold = max(fold_metrics_rf, key=lambda d: d["r2"])
        worst_fold = min(fold_metrics_rf, key=lambda d: d["r2"])

        step2_report[reg] = {
            "tiles": int(df["tile_id"].nunique()),
            "rows": int(n_rows),
            "blocks": n_blocks,
            "low_confidence": low_conf,
            "baseline_rmse": round(float(root_mean_squared_error(y, oof_base)), 2),
            "rf_r2": round(float(r2_score(y, oof_rf)), 4),
            "rf_rmse": round(float(root_mean_squared_error(y, oof_rf)), 2),
            "rf_bias": round(float(np.mean(oof_rf - y)), 2),
            "folds": fold_metrics_rf,
            "best_fold": best_fold,
            "worst_fold": worst_fold,
            "top5_features": top5,
            "bias_by_bin": compute_bias_by_bin(y, oof_rf),
        }

        variants = {
            "rf": oof_rf,
            "hist_gbr": oof_hgb,
            "rf_log_duan": oof_log_duan,
            "rf_calibrated": oof_rf_cal,
        }
        v_stats = {}
        for vname, preds in variants.items():
            v_stats[vname] = {
                "r2": round(float(r2_score(y, preds)), 4),
                "rmse": round(float(root_mean_squared_error(y, preds)), 2),
                "bias": round(float(np.mean(preds - y)), 2),
                "bias_by_bin": compute_bias_by_bin(y, preds),
            }

        best_by_rmse = min(v_stats.keys(), key=lambda k: v_stats[k]["rmse"])
        best_by_high_bias = min(
            v_stats.keys(),
            key=lambda k: abs(v_stats[k]["bias_by_bin"]["high"]["bias"]) if v_stats[k]["bias_by_bin"]["high"]["bias"] is not None else 1e9,
        )
        step5_report[reg] = {
            "variants": v_stats,
            "best_by_rmse": best_by_rmse,
            "best_by_high_bias": best_by_high_bias,
        }

        # Fit final best_by_rmse model on all region data and save as models/<region>_v4_best.joblib
        models_dir = REGION_ROOTS[reg] / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        model_path = models_dir / f"{reg}_v4_best.joblib"

        bundle = {
            "region": reg,
            "model_type": best_by_rmse,
            "feature_cols": FEATURE_COLS,
            "cv_metrics": v_stats[best_by_rmse],
        }
        if best_by_rmse == "rf":
            m = make_rf().fit(X, y)
            bundle["model"] = m
        elif best_by_rmse == "hist_gbr":
            m = make_hgb().fit(X, y)
            bundle["model"] = m
        elif best_by_rmse == "rf_log_duan":
            m = make_rf().fit(X, np.log1p(y))
            smear = float(np.mean(np.exp(np.log1p(y) - m.predict(X))))
            bundle["model"] = m
            bundle["smear"] = smear
        elif best_by_rmse == "rf_calibrated":
            m = make_rf().fit(X, y)
            lr = LinearRegression().fit(oof_rf.reshape(-1, 1), y)
            bundle["model"] = m
            bundle["calibrator"] = lr

        joblib.dump(bundle, model_path, compress=3)
        best_models_info[reg] = str(model_path)
        oof_store[reg] = {
            "y": y,
            "oof_best": variants[best_by_rmse],
            "oof_rf": oof_rf,
            "slope": df["slope"].to_numpy(dtype=np.float32),
            "elevation": df["elevation"].to_numpy(dtype=np.float32),
        }
        log(f"  {reg}: RF R2={step2_report[reg]['rf_r2']:.4f} RMSE={step2_report[reg]['rf_rmse']:.2f} | Best={best_by_rmse} (R2={v_stats[best_by_rmse]['r2']:.4f}, RMSE={v_stats[best_by_rmse]['rmse']:.2f}) | Best high-bias={best_by_high_bias}")
        gc.collect()

    return step2_report, step5_report, best_models_info, oof_store


def step3_pooled_vs_per_region(region_dfs):
    log("=== STEP 3: Pooled vs Per-Region Models ===")
    all_df = pd.concat([region_dfs[r] for r in REGIONS], ignore_index=True)
    y = all_df["agbd"].to_numpy(dtype=np.float32)
    X_no_reg = all_df[FEATURE_COLS].to_numpy(dtype=np.float32)
    reg_dummies = pd.get_dummies(all_df["region"], prefix="reg", dtype=np.float32)
    X_with_reg = np.hstack([X_no_reg, reg_dummies.to_numpy(dtype=np.float32)])

    blocks = assign_spatial_blocks(all_df)
    gkf = GroupKFold(n_splits=5)
    folds = list(gkf.split(X_with_reg, y, groups=blocks))

    oof_with = np.zeros(len(y), dtype=np.float32)
    oof_without = np.zeros(len(y), dtype=np.float32)

    for tr, te in folds:
        m1 = make_rf().fit(X_with_reg[tr], y[tr])
        oof_with[te] = m1.predict(X_with_reg[te])
        m2 = make_rf().fit(X_no_reg[tr], y[tr])
        oof_without[te] = m2.predict(X_no_reg[te])

    res = {
        "overall_with_region": {
            "r2": round(float(r2_score(y, oof_with)), 4),
            "rmse": round(float(root_mean_squared_error(y, oof_with)), 2),
            "bias": round(float(np.mean(oof_with - y)), 2),
        },
        "overall_without_region": {
            "r2": round(float(r2_score(y, oof_without)), 4),
            "rmse": round(float(root_mean_squared_error(y, oof_without)), 2),
            "bias": round(float(np.mean(oof_without - y)), 2),
        },
        "by_region": {},
    }
    reg_arr = all_df["region"].to_numpy()
    for reg in REGIONS:
        m = reg_arr == reg
        res["by_region"][reg] = {
            "pooled_with_r2": round(float(r2_score(y[m], oof_with[m])), 4),
            "pooled_with_rmse": round(float(root_mean_squared_error(y[m], oof_with[m])), 2),
            "pooled_without_r2": round(float(r2_score(y[m], oof_without[m])), 4),
            "pooled_without_rmse": round(float(root_mean_squared_error(y[m], oof_without[m])), 2),
        }
    log(f"  Pooled WITH region: R2={res['overall_with_region']['r2']:.4f}, RMSE={res['overall_with_region']['rmse']:.2f}")
    log(f"  Pooled WITHOUT region: R2={res['overall_without_region']['r2']:.4f}, RMSE={res['overall_without_region']['rmse']:.2f}")
    gc.collect()
    return res


def step4_cross_region_transfer(region_dfs):
    log("=== STEP 4: Cross-Region Transfer Matrix (30 pairs) ===")
    models = {}
    data = {}
    for reg in REGIONS:
        df = region_dfs[reg]
        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd"].to_numpy(dtype=np.float32)
        data[reg] = (X, y)
        models[reg] = make_rf().fit(X, y)

    matrix = {}
    for src in REGIONS:
        matrix[src] = {}
        for dst in REGIONS:
            if src == dst:
                continue
            X_te, y_te = data[dst]
            pred = models[src].predict(X_te)
            matrix[src][dst] = {
                "r2": round(float(r2_score(y_te, pred)), 4),
                "rmse": round(float(root_mean_squared_error(y_te, pred)), 2),
            }
    del models
    gc.collect()
    log("  Completed all 30 cross-region transfer pairs.")
    return matrix


def step6_himalaya_check(oof_store, slope_gt30_forest_frac):
    log("=== STEP 6: Himalaya Slope & Elevation Check ===")
    h = oof_store["himalaya_west"]
    y = h["y"]
    p = h["oof_best"]
    slope = h["slope"]
    elev = h["elevation"]

    slope_bins = [("<10", slope < 10), ("10-20", (slope >= 10) & (slope < 20)), ("20-30", (slope >= 20) & (slope <= 30))]
    by_slope = {}
    for name, mask in slope_bins:
        n = int(mask.sum())
        by_slope[name] = {
            "n": n,
            "r2": round(float(r2_score(y[mask], p[mask])), 4) if n >= 10 else None,
            "rmse": round(float(root_mean_squared_error(y[mask], p[mask])), 2) if n >= 10 else None,
            "bias": round(float(np.mean(p[mask] - y[mask])), 2) if n >= 10 else None,
        }

    elev_bins = [
        ("<1000m", elev < 1000),
        ("1000-2000m", (elev >= 1000) & (elev < 2000)),
        ("2000-3000m", (elev >= 2000) & (elev < 3000)),
        (">3000m", elev >= 3000),
    ]
    by_elev = {}
    for name, mask in elev_bins:
        n = int(mask.sum())
        by_elev[name] = {
            "n": n,
            "r2": round(float(r2_score(y[mask], p[mask])), 4) if n >= 10 else None,
            "rmse": round(float(root_mean_squared_error(y[mask], p[mask])), 2) if n >= 10 else None,
            "bias": round(float(np.mean(p[mask] - y[mask])), 2) if n >= 10 else None,
        }

    return {
        "forest_slope_gt30_by_region": slope_gt30_forest_frac,
        "himalaya_by_slope": by_slope,
        "himalaya_by_elevation": by_elev,
    }


def predict_chunk(bundle, X_chunk):
    mtype = bundle["model_type"]
    model = bundle["model"]
    if mtype == "rf":
        pred = model.predict(X_chunk).astype(np.float32)
        # Compute tree std in chunks to keep RAM low
        tree_preds = np.stack([t.predict(X_chunk) for t in model.estimators_], axis=0)
        std = np.std(tree_preds, axis=0).astype(np.float32)
        return np.clip(pred, 0, None), std
    elif mtype == "hist_gbr":
        pred = np.clip(model.predict(X_chunk), 0, None).astype(np.float32)
        return pred, None
    elif mtype == "rf_log_duan":
        smear = bundle["smear"]
        tree_preds = np.stack([np.clip(np.exp(t.predict(X_chunk)) * smear - 1.0, 0, None) for t in model.estimators_], axis=0)
        pred = np.mean(tree_preds, axis=0).astype(np.float32)
        std = np.std(tree_preds, axis=0).astype(np.float32)
        return pred, std
    elif mtype == "rf_calibrated":
        lr = bundle["calibrator"]
        raw = model.predict(X_chunk)
        pred = np.clip(lr.predict(raw.reshape(-1, 1)), 0, None).astype(np.float32)
        tree_preds = np.stack([t.predict(X_chunk) for t in model.estimators_], axis=0)
        std = (np.std(tree_preds, axis=0) * abs(float(lr.coef_[0]))).astype(np.float32)
        return pred, std
    raise ValueError(mtype)


def pixel_area_km2_per_row(transform, height):
    """Exact geodesic area (km2) of one pixel at each raster row in EPSG:4326."""
    dlon = abs(transform.a)
    dlat = abs(transform.e)
    rows = np.arange(height, dtype=np.float64)
    lats = transform.f + (rows + 0.5) * transform.e
    lat_rad = np.deg2rad(lats)
    km_per_deg_lat = 111.132
    km_per_deg_lon = 111.320 * np.cos(lat_rad)
    return (dlat * km_per_deg_lat) * (dlon * km_per_deg_lon)


def save_preview_png(tif_path, png_path, title):
    with rasterio.open(tif_path) as src:
        # Downsample if huge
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


def step7_predict_and_mosaic(best_models_info):
    log("=== STEP 7: Tile-by-Tile Prediction and Mosaics (v4) ===")
    mosaic_report = {}
    region_mosaic_paths = {}
    all_pred_tiles = defaultdict(list)

    for reg in REGIONS:
        bundle = joblib.load(best_models_info[reg])
        is_rf_based = bundle["model_type"] != "hist_gbr"
        feat_dir = REGION_ROOTS[reg] / "tiles" / "features"
        pred_dir = REGION_ROOTS[reg] / "outputs" / "pred_tiles_v4"
        pred_dir.mkdir(parents=True, exist_ok=True)
        out_dir = REGION_ROOTS[reg] / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)

        tif_files = sorted(feat_dir.glob("*_features.tif"))
        pred_paths = []
        total_forest_km2 = 0.0
        total_carbon_mt = 0.0
        agb_min, agb_max = np.inf, -np.inf
        agb_sum, agb_cnt = 0.0, 0

        for tf in tif_files:
            tid = tf.name.replace("_features.tif", "")
            out_tile = pred_dir / f"{tid}_pred_v4.tif"
            with rasterio.open(tf) as src:
                profile = src.profile.copy()
                h, w = src.height, src.width
                data = src.read()  # (22, h, w)
                forest = data[21]
                feats = data[:21]
                valid = (forest == 1) & np.all(np.isfinite(feats), axis=0)

                n_bands = 4 if is_rf_based else 3
                out_arr = np.full((n_bands, h, w), np.nan, dtype=np.float32)

                ys, xs = np.where(valid)
                if ys.size > 0:
                    X_valid = feats[:, ys, xs].T.astype(np.float32)
                    preds = np.empty(ys.size, dtype=np.float32)
                    stds = np.empty(ys.size, dtype=np.float32) if is_rf_based else None
                    chunk = 25000
                    for start in range(0, ys.size, chunk):
                        end = min(ys.size, start + chunk)
                        p_c, s_c = predict_chunk(bundle, X_valid[start:end])
                        preds[start:end] = p_c
                        if is_rf_based:
                            stds[start:end] = s_c

                    carbon = preds * 0.47
                    co2e = carbon * 3.67
                    out_arr[0, ys, xs] = preds
                    out_arr[1, ys, xs] = carbon
                    out_arr[2, ys, xs] = co2e
                    if is_rf_based:
                        out_arr[3, ys, xs] = stds

                    row_areas_km2 = pixel_area_km2_per_row(src.transform, h)
                    px_km2 = row_areas_km2[ys]
                    total_forest_km2 += float(px_km2.sum())
                    # 1 km2 = 100 ha; carbon is Mg/ha (= tonnes/ha); /1e6 -> Mt C
                    total_carbon_mt += float((carbon * px_km2 * 100.0).sum() / 1e6)
                    agb_min = min(agb_min, float(preds.min()))
                    agb_max = max(agb_max, float(preds.max()))
                    agb_sum += float(preds.sum())
                    agb_cnt += int(preds.size)

                profile.update(count=n_bands, dtype="float32", nodata=np.nan, compress="lzw")
                with rasterio.open(out_tile, "w", **profile) as dst:
                    dst.write(out_arr)
                    band_names = ["agb_mg_ha", "carbon_mg_ha", "co2e_mg_ha"] + (["agb_std"] if is_rf_based else [])
                    for bi, bname in enumerate(band_names, 1):
                        dst.set_band_description(bi, bname)

            pred_paths.append(out_tile)
            all_pred_tiles[tid].append((reg, out_tile))

        # Mosaic per region
        mosaic_path = out_dir / f"{reg}_biomass_mosaic_v4.tif"
        png_path = out_dir / f"{reg}_biomass_preview_v4.png"
        srcs = [rasterio.open(p) for p in pred_paths]
        mosaic_arr, out_trans = merge(srcs, nodata=np.nan)
        out_meta = srcs[0].meta.copy()
        out_meta.update({
            "height": mosaic_arr.shape[1],
            "width": mosaic_arr.shape[2],
            "transform": out_trans,
            "nodata": np.nan,
            "compress": "lzw",
        })
        for s in srcs:
            s.close()

        with rasterio.open(mosaic_path, "w", **out_meta) as dst:
            dst.write(mosaic_arr)
            band_names = ["agb_mg_ha", "carbon_mg_ha", "co2e_mg_ha"] + (["agb_std"] if is_rf_based else [])
            for bi, bname in enumerate(band_names, 1):
                dst.set_band_description(bi, bname)

        del mosaic_arr
        gc.collect()

        save_preview_png(mosaic_path, png_path, f"{reg} Biomass v4 (AGB Mg/ha)")
        region_mosaic_paths[reg] = str(mosaic_path)
        agb_mean = (agb_sum / agb_cnt) if agb_cnt > 0 else 0.0

        mosaic_report[reg] = {
            "tiles_predicted": len(pred_paths),
            "has_agb_std": is_rf_based,
            "agb_min": round(agb_min, 2) if np.isfinite(agb_min) else None,
            "agb_mean": round(agb_mean, 2),
            "agb_max": round(agb_max, 2) if np.isfinite(agb_max) else None,
            "forest_area_km2": round(total_forest_km2, 1),
            "total_carbon_mt_c": round(total_carbon_mt, 2),
            "total_co2e_mt": round(total_carbon_mt * 3.67, 2),
            "mosaic_path": str(mosaic_path),
            "preview_path": str(png_path),
        }
        log(f"  {reg}: AGB mean={agb_mean:.1f} (min={agb_min:.1f}, max={agb_max:.1f}) | Forest={total_forest_km2:,.0f} km2 | Carbon={total_carbon_mt:.1f} Mt C")

    # Combined 6-region mosaic (3 common bands: agb, carbon, co2e)
    overlap_tiles = {tid: [r for r, _ in lst] for tid, lst in all_pred_tiles.items() if len(lst) > 1}
    chosen_paths = [lst[0][1] for tid, lst in sorted(all_pred_tiles.items())]
    combined_path = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v4.tif"
    combined_png = INDIA_DIR / "outputs" / "india_combined_biomass_preview_v4.png"

    srcs = [rasterio.open(p) for p in chosen_paths]
    comb_arr, comb_trans = merge(srcs, indexes=[1, 2, 3], nodata=np.nan)
    comb_meta = srcs[0].meta.copy()
    comb_meta.update({
        "count": 3,
        "height": comb_arr.shape[1],
        "width": comb_arr.shape[2],
        "transform": comb_trans,
        "nodata": np.nan,
        "compress": "lzw",
    })
    for s in srcs:
        s.close()

    with rasterio.open(combined_path, "w", **comb_meta) as dst:
        dst.write(comb_arr)
        for bi, bname in enumerate(["agb_mg_ha", "carbon_mg_ha", "co2e_mg_ha"], 1):
            dst.set_band_description(bi, bname)
    del comb_arr
    gc.collect()

    save_preview_png(combined_path, combined_png, "Canopy India Combined Biomass v4 (6 Regions, AGB Mg/ha)")
    log(f"  Saved combined 6-region mosaic -> {combined_path} (overlap tiles: {len(overlap_tiles)})")

    return mosaic_report, {
        "combined_mosaic_path": str(combined_path),
        "combined_preview_path": str(combined_png),
        "overlap_tiles": overlap_tiles,
        "total_forest_area_km2": round(sum(v["forest_area_km2"] for v in mosaic_report.values()), 1),
        "total_carbon_mt_c": round(sum(v["total_carbon_mt_c"] for v in mosaic_report.values()), 2),
        "total_co2e_mt": round(sum(v["total_co2e_mt"] for v in mosaic_report.values()), 2),
    }


def main():
    t0 = time.time()
    issues = []

    inv_report, region_dfs, slope_gt30_forest_frac = step1_inventory_and_sanity(issues)
    step2_report, step5_report, best_models_info, oof_store = step2_and_step5_per_region(region_dfs, issues)
    step3_report = step3_pooled_vs_per_region(region_dfs)
    step4_report = step4_cross_region_transfer(region_dfs)
    step6_report = step6_himalaya_check(oof_store, slope_gt30_forest_frac)

    # Free training DataFrames before raster prediction
    del region_dfs, oof_store
    gc.collect()

    step7_report, combined_info = step7_predict_and_mosaic(best_models_info)

    # Load v3 report if present
    v3_path = INDIA_DIR / "v3_pipeline_report.json"
    v3_ref = json.loads(v3_path.read_text(encoding="utf-8")) if v3_path.exists() else {}

    report = {
        "elapsed_sec": round(time.time() - t0, 1),
        "step1_inventory": inv_report,
        "step2_per_region_v4": step2_report,
        "step3_pooled": step3_report,
        "step4_transfer_matrix": step4_report,
        "step5_bias_reduction": step5_report,
        "step6_himalaya": step6_report,
        "step7_mosaics": step7_report,
        "step7_combined": combined_info,
        "best_model_paths": best_models_info,
        "v3_reference": v3_ref.get("step2_per_region", {}),
        "issues": issues,
    }
    out_json = INDIA_DIR / "v4_pipeline_report.json"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    log(f"ALL DONE in {report['elapsed_sec']}s! Full report saved to {out_json}")


if __name__ == "__main__":
    main()
