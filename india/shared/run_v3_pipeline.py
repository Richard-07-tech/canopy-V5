"""
End-to-end v3 Local Pipeline for Canopy India (Steps 1-7).
- Uses ALL locally available tiles in datasets/ and india/.
- Zero Earth Engine export/batch tasks submitted.
- Never overwrites v1 or v2 models/mosaics (saves all new artifacts as _v3 / _v3_best).
- Low-RAM tile-by-tile rasterio prediction.
"""

import csv
import json
import math
import re
import shutil
import zipfile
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
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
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
NILGIRI_BOUNDS = (76.20, 11.20, 76.90, 11.90)
OLD_NILGIRI_MEAN = 59.07

REGION_META = {
    "western_ghats": {
        "root_dir": INDIA_DIR,
        "v2_model": INDIA_DIR / "models" / "western_ghats_v2.joblib",
        "v3_model": INDIA_DIR / "models" / "western_ghats_v3.joblib",
        "v3_best": INDIA_DIR / "models" / "western_ghats_v3_best.joblib",
    },
    "moist_deciduous": {
        "root_dir": INDIA_DIR / "moist_deciduous",
        "v2_model": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v2.joblib",
        "v3_model": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v3.joblib",
        "v3_best": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v3_best.joblib",
    },
    "dry_deciduous": {
        "root_dir": INDIA_DIR / "dry_deciduous",
        "v2_model": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v2.joblib",
        "v3_model": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v3.joblib",
        "v3_best": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v3_best.joblib",
    },
}

TILE_RE = re.compile(r"(N\d{2}_E\d{2})_(features\.tif|gedi\.csv)$")


def extract_and_stage_all(issues):
    """Extract any zips in datasets/ and copy any loose or extracted tile files into region folders."""
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    for zf in sorted(DATASETS_DIR.glob("*.zip")):
        with zipfile.ZipFile(zf, "r") as z:
            for member in z.infolist():
                if member.is_dir():
                    continue
                target = EXTRACTED_DIR / member.filename
                if not target.exists():
                    z.extract(member, EXTRACTED_DIR)

    # Map tile_ids from each region's tile_index.csv so any file routes to its exact region
    tile_to_region = {}
    for region, cfg in REGION_META.items():
        idx_path = cfg["root_dir"] / "tile_index.csv"
        with open(idx_path, "r", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                tile_to_region[r["tile_id"]] = region

    staged_count = 0
    for fp in sorted(DATASETS_DIR.rglob("*")):
        if not fp.is_file() or fp.suffix == ".zip":
            continue
        m = TILE_RE.search(fp.name)
        if not m:
            continue
        tid, kind = m.group(1), m.group(2)
        region = tile_to_region.get(tid)
        if not region:
            issues.append(("LOW", f"Unmapped tile file in datasets/: {fp.name}"))
            continue
        sub = "features" if kind == "features.tif" else "gedi"
        dst = REGION_META[region]["root_dir"] / "tiles" / sub / f"{tid}_{kind}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or dst.stat().st_size != fp.stat().st_size:
            shutil.copy2(fp, dst)
            staged_count += 1
    if staged_count > 0:
        print(f"Staged {staged_count} new/updated file(s) from datasets/.", flush=True)


def load_index(path):
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_index(path, rows):
    fields = ["tile_id", "region", "min_lon", "min_lat", "max_lon", "max_lat", "features_status", "gedi_status"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def tier_stats(y_true, y_pred):
    out = {}
    for name, mask in [
        ("Low (<50)", y_true < 50),
        ("Medium (50-120)", (y_true >= 50) & (y_true <= 120)),
        ("High (>120)", y_true > 120),
    ]:
        n = int(np.sum(mask))
        if n > 0:
            out[name] = {
                "n": n,
                "bias": float(np.mean(y_pred[mask] - y_true[mask])),
                "rmse": float(root_mean_squared_error(y_true[mask], y_pred[mask])),
            }
        else:
            out[name] = {"n": 0, "bias": float("nan"), "rmse": float("nan")}
    return out


def step1_inventory(issues):
    print("=" * 84)
    print("STEP 1: INVENTORY & DATA QUALITY")
    print("=" * 84, flush=True)

    region_data = {}
    for region, cfg in REGION_META.items():
        root = cfg["root_dir"]
        feat_dir = root / "tiles" / "features"
        gedi_dir = root / "tiles" / "gedi"
        idx_path = root / "tile_index.csv"

        feat_tiles = {}
        for fp in sorted(feat_dir.glob("*_features.tif")):
            m = TILE_RE.search(fp.name)
            if m:
                feat_tiles[m.group(1)] = fp

        gedi_tiles = {}
        for fp in sorted(gedi_dir.glob("*_gedi.csv")):
            m = TILE_RE.search(fp.name)
            if m:
                gedi_tiles[m.group(1)] = fp

        rows = load_index(idx_path)
        bounds_map = {}
        for r in rows:
            tid = r["tile_id"]
            bounds_map[tid] = (float(r["min_lon"]), float(r["min_lat"]), float(r["max_lon"]), float(r["max_lat"]))
            r["features_status"] = "COMPLETED" if tid in feat_tiles else "PENDING"
            r["gedi_status"] = "COMPLETED" if tid in gedi_tiles else "PENDING"
        save_index(idx_path, rows)

        missing = [r["tile_id"] for r in rows if r["features_status"] != "COMPLETED" or r["gedi_status"] != "COMPLETED"]
        only_feat = sorted(set(feat_tiles) - set(gedi_tiles))
        only_gedi = sorted(set(gedi_tiles) - set(feat_tiles))

        print(f"\n[{region}] features={len(feat_tiles)}/{len(rows)}, gedi={len(gedi_tiles)}/{len(rows)}, missing={len(missing)}")
        if only_feat or only_gedi:
            print(f"  One-sided tiles: only_features={only_feat}, only_gedi={only_gedi}")

        for tid, fp in feat_tiles.items():
            with rasterio.open(fp) as src:
                descs = list(src.descriptions)
                bands_ok = (descs == EXPECTED_BANDS)
                data = src.read().astype(np.float32)
                nan_pct = float(np.mean(~np.isfinite(data)) * 100.0)
                forest_pct = float(np.nanmean(data[EXPECTED_BANDS.index("forest")] >= 0.5) * 100.0)
                print(f"  TIF {tid}: {fp.stat().st_size/1e6:.2f} MB | bands_ok={bands_ok} | NaN={nan_pct:.2f}% | forest={forest_pct:.1f}%")

        dfs = []
        for tid, fp in gedi_tiles.items():
            df = pd.read_csv(fp)
            drop_meta = [c for c in ["system:index", ".geo"] if c in df.columns]
            if drop_meta:
                df = df.drop(columns=drop_meta)
            n_raw = len(df)
            n_nan = int(df["agbd_mean"].isna().sum())
            n_neg = int((df["agbd_mean"] <= 0).sum())
            w, s, e, n = bounds_map[tid]
            oob = (df["lon"] < w - 0.01) | (df["lon"] > e + 0.01) | (df["lat"] < s - 0.01) | (df["lat"] > n + 0.01)
            n_oob = int(oob.sum())
            if n_oob:
                issues.append(("LOW", f"{region}/{tid}: dropped {n_oob} out-of-bounds GEDI points"))
                df = df[~oob]
            if n_nan or n_neg:
                issues.append(("MEDIUM", f"{region}/{tid}: dropped {n_nan} NaN and {n_neg} <=0 agbd_mean rows"))
            df = df.dropna(subset=["lon", "lat", "agbd_mean"] + FEATURE_COLS)
            df = df[df["agbd_mean"] > 0].copy()
            df["tile_id"] = tid
            df["region"] = region
            print(f"  GEDI {tid}: raw={n_raw:,} clean={len(df):,} | nan={n_nan} neg={n_neg} oob={n_oob}")
            dfs.append(df)

        merged = pd.concat(dfs, ignore_index=True)
        b_dup = len(merged)
        merged = merged.drop_duplicates(subset=["lon", "lat"]).reset_index(drop=True)
        n_dup = b_dup - len(merged)
        if n_dup:
            issues.append(("LOW", f"{region}: dropped {n_dup} duplicate (lon, lat) rows"))

        # Add spatial block id
        bx = np.floor(merged["lon"] / BLOCK_DEG).astype(int)
        by = np.floor(merged["lat"] / BLOCK_DEG).astype(int)
        merged["block_id"] = region + "_" + bx.astype(str) + "_" + by.astype(str)

        region_data[region] = {
            "df": merged,
            "feat_tiles": feat_tiles,
            "gedi_tiles": gedi_tiles,
            "missing": missing,
            "total_tiles": len(rows),
        }

    total_present = sum(len(v["feat_tiles"]) for v in region_data.values())
    if total_present <= 4:
        issues.append((
            "HIGH",
            f"Only {total_present} full tiles exist locally across all 3 regions (same 4 tiles as v2; 47 tiles still pending export/download)."
        ))
    return region_data


def step2_per_region_v3(region_data):
    print("\n" + "=" * 84)
    print("STEP 2: PER-REGION RANDOM FOREST MODELS (v3) — SPATIAL BLOCK CV")
    print("=" * 84, flush=True)

    v3_models = {}
    v3_summary = {}

    for region, rdata in region_data.items():
        cfg = REGION_META[region]
        df = rdata["df"]
        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd_mean"].to_numpy(dtype=np.float32)
        groups = df["block_id"].to_numpy()
        n_blocks = int(df["block_id"].nunique())
        n_splits = min(5, n_blocks)

        gkf = GroupKFold(n_splits=n_splits)
        oof_pred = np.zeros_like(y, dtype=np.float64)
        oof_base = np.zeros_like(y, dtype=np.float64)
        fold_rows = []

        print(f"\n--- {region} v3: {len(rdata['feat_tiles'])} tile(s), {len(df):,} rows, {n_blocks} blocks ---")
        print(f"{'Fold':<6} {'N':<7} {'R2':>8} {'RMSE':>9} {'Bias':>9} | {'Base RMSE':>10}")
        for fold, (tr, te) in enumerate(gkf.split(X, y, groups), start=1):
            rf = RandomForestRegressor(
                n_estimators=200, min_samples_leaf=3, max_features="sqrt", random_state=42 + fold, n_jobs=-1
            )
            rf.fit(X[tr], y[tr])
            pred = rf.predict(X[te])
            base = np.full(len(te), y[tr].mean())
            oof_pred[te] = pred
            oof_base[te] = base
            fr2 = float(r2_score(y[te], pred))
            frmse = float(root_mean_squared_error(y[te], pred))
            fbias = float(np.mean(pred - y[te]))
            brmse = float(root_mean_squared_error(y[te], base))
            fold_rows.append({"fold": fold, "n": len(te), "r2": fr2, "rmse": frmse, "bias": fbias})
            print(f"{fold:<6} {len(te):<7} {fr2:>8.4f} {frmse:>9.2f} {fbias:>+9.2f} | {brmse:>10.2f}")

        ov_r2 = float(r2_score(y, oof_pred))
        ov_rmse = float(root_mean_squared_error(y, oof_pred))
        ov_bias = float(np.mean(oof_pred - y))
        base_rmse = float(root_mean_squared_error(y, oof_base))
        best_f = max(fold_rows, key=lambda d: d["r2"])
        worst_f = min(fold_rows, key=lambda d: d["r2"])
        tiers = tier_stats(y, oof_pred)

        print(f"ALL    {len(y):<7} {ov_r2:>8.4f} {ov_rmse:>9.2f} {ov_bias:>+9.2f} | {base_rmse:>10.2f}")
        print(f"Best fold: #{best_f['fold']} (R2={best_f['r2']:.4f}, RMSE={best_f['rmse']:.2f}) | Worst fold: #{worst_f['fold']} (R2={worst_f['r2']:.4f}, RMSE={worst_f['rmse']:.2f})")

        final_rf = RandomForestRegressor(
            n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1
        )
        final_rf.fit(X, y)
        top5 = [(k, round(float(v), 4)) for k, v in sorted(zip(FEATURE_COLS, final_rf.feature_importances_), key=lambda x: x[1], reverse=True)[:5]]

        # Read v2 metrics for comparison
        v2_cv = joblib.load(cfg["v2_model"]).get("cv_metrics") if cfg["v2_model"].exists() else None

        bundle = {
            "region": region,
            "version": "v3",
            "model_type": "RandomForestRegressor",
            "is_log_target": False,
            "model": final_rf,
            "feature_names": FEATURE_COLS,
            "cv_metrics": {
                "r2": ov_r2, "rmse_mg_ha": ov_rmse, "bias_mg_ha": ov_bias,
                "baseline_rmse_mg_ha": base_rmse, "n_samples": len(df), "n_blocks": n_blocks,
                "best_fold": best_f, "worst_fold": worst_f, "tiers": tiers, "top5_features": top5,
            },
        }
        joblib.dump(bundle, cfg["v3_model"])
        v3_models[region] = final_rf
        v3_summary[region] = {"v2_cv": v2_cv, "v3_cv": bundle["cv_metrics"], "oof_pred": oof_pred}

    return v3_models, v3_summary


def step3_pooled_vs_per_region(region_data, v3_summary):
    print("\n" + "=" * 84)
    print("STEP 3: POOLED MODEL (ALL 3 REGIONS + ONE-HOT REGION) VS PER-REGION")
    print("=" * 84, flush=True)

    all_df = pd.concat([r["df"] for r in region_data.values()], ignore_index=True)
    reg_dummies = pd.get_dummies(all_df["region"], prefix="region", dtype=np.float32)
    pooled_features = FEATURE_COLS + list(reg_dummies.columns)
    X_all = pd.concat([all_df[FEATURE_COLS].astype(np.float32), reg_dummies], axis=1).to_numpy(dtype=np.float32)
    y_all = all_df["agbd_mean"].to_numpy(dtype=np.float32)
    groups = all_df["block_id"].to_numpy()

    gkf = GroupKFold(n_splits=5)
    oof_pooled = np.zeros_like(y_all, dtype=np.float64)
    for fold, (tr, te) in enumerate(gkf.split(X_all, y_all, groups), start=1):
        rf = RandomForestRegressor(
            n_estimators=200, min_samples_leaf=3, max_features="sqrt", random_state=42 + fold, n_jobs=-1
        )
        rf.fit(X_all[tr], y_all[tr])
        oof_pooled[te] = rf.predict(X_all[te])

    p_r2 = float(r2_score(y_all, oof_pooled))
    p_rmse = float(root_mean_squared_error(y_all, oof_pooled))
    p_bias = float(np.mean(oof_pooled - y_all))
    print(f"Pooled overall ({len(y_all):,} rows, {all_df['block_id'].nunique()} blocks): R2={p_r2:.4f} | RMSE={p_rmse:.2f} | Bias={p_bias:+.2f}")

    breakdown = {}
    print(f"{'Region':<18} | {'Pooled R2':>10} {'Pooled RMSE':>12} {'Pooled Bias':>12} | {'Local R2':>9} {'Local RMSE':>11}")
    print("-" * 82)
    for region in REGION_META:
        mask = (all_df["region"] == region).to_numpy()
        rr2 = float(r2_score(y_all[mask], oof_pooled[mask]))
        rrmse = float(root_mean_squared_error(y_all[mask], oof_pooled[mask]))
        rbias = float(np.mean(oof_pooled[mask] - y_all[mask]))
        loc = v3_summary[region]["v3_cv"]
        print(f"{region:<18} | {rr2:>10.4f} {rrmse:>12.2f} {rbias:>+12.2f} | {loc['r2']:>9.4f} {loc['rmse_mg_ha']:>11.2f}")
        breakdown[region] = {"pooled_r2": rr2, "pooled_rmse": rrmse, "pooled_bias": rbias, "local_r2": loc["r2"], "local_rmse": loc["rmse_mg_ha"]}

    # Save pooled model too
    pooled_rf = RandomForestRegressor(n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1)
    pooled_rf.fit(X_all, y_all)
    pooled_path = INDIA_DIR / "models" / "pooled_all_regions_v3.joblib"
    joblib.dump({"model": pooled_rf, "feature_names": pooled_features, "overall": {"r2": p_r2, "rmse": p_rmse, "bias": p_bias}, "breakdown": breakdown}, pooled_path)
    return {"overall": {"r2": p_r2, "rmse": p_rmse, "bias": p_bias}, "breakdown": breakdown, "path": str(pooled_path)}


def step4_cross_region(region_data, v3_models):
    print("\n" + "=" * 84)
    print("STEP 4: CROSS-REGION TRANSFER (ALL 6 PAIRINGS, v3)")
    print("=" * 84, flush=True)
    results = []
    for tr_r, model in v3_models.items():
        for te_r, rdata in region_data.items():
            if tr_r == te_r:
                continue
            X_te = rdata["df"][FEATURE_COLS].to_numpy(dtype=np.float32)
            y_te = rdata["df"]["agbd_mean"].to_numpy(dtype=np.float32)
            pred = model.predict(X_te)
            r2 = float(r2_score(y_te, pred))
            rmse = float(root_mean_squared_error(y_te, pred))
            bias = float(np.mean(pred - y_te))
            print(f"  {tr_r:<16} -> {te_r:<16} | R2={r2:>7.4f} | RMSE={rmse:>6.2f} | Bias={bias:>+7.2f}")
            results.append({"train": tr_r, "test": te_r, "r2": r2, "rmse": rmse, "bias": bias})
    return results


def step5_bias_experiment(region_data):
    print("\n" + "=" * 84)
    print("STEP 5: BIAS-REDUCTION EXPERIMENT (RF vs Log-RF vs HistGBR)")
    print("=" * 84, flush=True)

    best_bundles = {}
    exp_results = {}

    for region, rdata in region_data.items():
        cfg = REGION_META[region]
        df = rdata["df"]
        X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
        y = df["agbd_mean"].to_numpy(dtype=np.float32)
        groups = df["block_id"].to_numpy()
        gkf = GroupKFold(n_splits=min(5, int(df["block_id"].nunique())))

        variants = {
            "rf": {"oof": np.zeros_like(y, dtype=np.float64), "log": False},
            "log_rf": {"oof": np.zeros_like(y, dtype=np.float64), "log": True},
            "hist_gbr": {"oof": np.zeros_like(y, dtype=np.float64), "log": False},
        }

        for fold, (tr, te) in enumerate(gkf.split(X, y, groups), start=1):
            # (a) RF
            m_rf = RandomForestRegressor(n_estimators=200, min_samples_leaf=3, max_features="sqrt", random_state=42 + fold, n_jobs=-1)
            m_rf.fit(X[tr], y[tr])
            variants["rf"]["oof"][te] = m_rf.predict(X[te])

            # (b) Log-RF
            m_lrf = RandomForestRegressor(n_estimators=200, min_samples_leaf=3, max_features="sqrt", random_state=42 + fold, n_jobs=-1)
            m_lrf.fit(X[tr], np.log1p(y[tr]))
            variants["log_rf"]["oof"][te] = np.expm1(m_lrf.predict(X[te]))

            # (c) HistGradientBoostingRegressor
            m_hgb = HistGradientBoostingRegressor(max_iter=300, max_leaf_nodes=31, min_samples_leaf=20, l2_regularization=1.0, random_state=42 + fold)
            m_hgb.fit(X[tr], y[tr])
            variants["hist_gbr"]["oof"][te] = m_hgb.predict(X[te])

        print(f"\n--- {region} ---")
        print(f"{'Variant':<10} | {'R2':>7} {'RMSE':>7} {'Bias':>7} | {'LowBias':>8} {'MedBias':>8} {'HighBias':>9}")
        reg_res = {}
        for vname, vinfo in variants.items():
            pred = vinfo["oof"]
            r2 = float(r2_score(y, pred))
            rmse = float(root_mean_squared_error(y, pred))
            bias = float(np.mean(pred - y))
            ts = tier_stats(y, pred)
            reg_res[vname] = {"r2": r2, "rmse": rmse, "bias": bias, "tiers": ts}
            print(
                f"{vname:<10} | {r2:>7.4f} {rmse:>7.2f} {bias:>+7.2f} | "
                f"{ts['Low (<50)']['bias']:>+8.2f} {ts['Medium (50-120)']['bias']:>+8.2f} {ts['High (>120)']['bias']:>+9.2f}"
            )

        best_by_rmse = min(reg_res.keys(), key=lambda k: reg_res[k]["rmse"])
        best_by_high = min(reg_res.keys(), key=lambda k: abs(reg_res[k]["tiers"]["High (>120)"]["bias"]))
        print(f"  Best by RMSE: {best_by_rmse} ({reg_res[best_by_rmse]['rmse']:.2f}) | Best High-AGB bias: {best_by_high} ({reg_res[best_by_high]['tiers']['High (>120)']['bias']:+.2f})")

        # Fit best-by-RMSE model on full region dataset and save as <region>_v3_best.joblib
        if best_by_rmse == "rf":
            final_m = RandomForestRegressor(n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1)
            final_m.fit(X, y)
            is_log = False
        elif best_by_rmse == "log_rf":
            final_m = RandomForestRegressor(n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1)
            final_m.fit(X, np.log1p(y))
            is_log = True
        else:
            final_m = HistGradientBoostingRegressor(max_iter=300, max_leaf_nodes=31, min_samples_leaf=20, l2_regularization=1.0, random_state=42)
            final_m.fit(X, y)
            is_log = False

        bundle = {
            "region": region,
            "version": "v3_best",
            "model_type": best_by_rmse,
            "is_log_target": is_log,
            "model": final_m,
            "feature_names": FEATURE_COLS,
            "best_by_rmse": best_by_rmse,
            "best_by_high_bias": best_by_high,
            "comparison": reg_res,
        }
        joblib.dump(bundle, cfg["v3_best"])
        best_bundles[region] = bundle
        exp_results[region] = {"best_by_rmse": best_by_rmse, "best_by_high_bias": best_by_high, "variants": reg_res, "path": str(cfg["v3_best"])}

    return best_bundles, exp_results


def step6_nilgiri_reconciliation(region_data, best_bundles, issues):
    print("\n" + "=" * 84)
    print("STEP 6: NILGIRI RECONCILIATION [76.2-76.9E, 11.2-11.9N]")
    print("=" * 84, flush=True)

    w, s, e, n = NILGIRI_BOUNDS
    wg_df = region_data["western_ghats"]["df"]
    nil_df = wg_df[(wg_df["lon"] >= w) & (wg_df["lon"] <= e) & (wg_df["lat"] >= s) & (wg_df["lat"] <= n)]
    mean_a_v2_filters = float(nil_df["agbd_mean"].mean())
    print(f"  (a) Local GEDI table mean (v2 filters, n={len(nil_df):,} cells): {mean_a_v2_filters:.2f} Mg/ha")

    # (b) Read-only GEE reduceRegion check (NO export/task) for quality_flag==1 & degrade_flag==0 only
    mean_b_q_only = None
    mean_b_q_forest = None
    try:
        import ee
        ee.Initialize(project="project-c7612198-0a88-4823-8cc")
        nil_geom = ee.Geometry.Rectangle(list(NILGIRI_BOUNDS))
        forest = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(10)
        gedi_col = ee.ImageCollection("LARSE/GEDI/GEDI04_A_002_MONTHLY").filterBounds(nil_geom).filterDate("2019-01-01", "2023-12-31")

        def q_only(img):
            m = img.select("l4_quality_flag").eq(1).And(img.select("degrade_flag").eq(0))
            return img.select("agbd").updateMask(m)

        q_mean_img = gedi_col.map(q_only).mean()
        r1 = q_mean_img.reduceRegion(ee.Reducer.mean(), nil_geom, scale=250, crs="EPSG:4326", maxPixels=1e8, bestEffort=True).getInfo()
        r2 = q_mean_img.updateMask(forest).reduceRegion(ee.Reducer.mean(), nil_geom, scale=250, crs="EPSG:4326", maxPixels=1e8, bestEffort=True).getInfo()
        mean_b_q_only = float(r1.get("agbd")) if r1.get("agbd") is not None else None
        mean_b_q_forest = float(r2.get("agbd")) if r2.get("agbd") is not None else None
        print(f"  (b) GEDI quality==1 & degrade==0 ONLY (all land cover): {mean_b_q_only:.2f} Mg/ha")
        print(f"      GEDI quality==1 & degrade==0 + WorldCover forest==10 (no rel_err/slope/n_shots): {mean_b_q_forest:.2f} Mg/ha")
    except Exception as ex:
        issues.append(("LOW", f"Could not compute unfiltered GEDI mean via read-only reduceRegion: {ex}"))
        print(f"  (b) Unfiltered GEDI mean unavailable locally (local CSVs are pre-filtered): {ex}")

    return {
        "old_prototype_mean": OLD_NILGIRI_MEAN,
        "a_local_v2_filters_mean": mean_a_v2_filters,
        "a_local_n_cells": int(len(nil_df)),
        "b_quality_degrade_only_all_land": mean_b_q_only,
        "b_quality_degrade_forest_only": mean_b_q_forest,
    }


def step7_predict_mosaic_v3(region_data, best_bundles, nilgiri_rec):
    print("\n" + "=" * 84)
    print("STEP 7: PREDICT TILE-BY-TILE & MOSAIC (v3 BEST MODELS) + TOTAL CARBON")
    print("=" * 84, flush=True)

    mosaic_out = {}
    for region, rdata in region_data.items():
        cfg = REGION_META[region]
        out_dir = cfg["root_dir"] / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        bundle = best_bundles[region]
        model = bundle["model"]
        is_log = bundle["is_log_target"]

        pred_paths = []
        for tid, tif_path in sorted(rdata["feat_tiles"].items()):
            out_tile = out_dir / f"{tid}_pred_v3.tif"
            with rasterio.open(tif_path) as src:
                data = src.read().astype(np.float32)
                h, w = src.height, src.width
                idx = {b: i for i, b in enumerate(EXPECTED_BANDS)}
                forest = data[idx["forest"]]
                feats = np.stack([data[idx[f]] for f in FEATURE_COLS], axis=-1)
                valid = (forest >= 0.5) & np.all(np.isfinite(feats), axis=-1)

                agb = np.full((h, w), np.nan, dtype=np.float32)
                if np.any(valid):
                    raw_p = model.predict(feats[valid])
                    if is_log:
                        raw_p = np.expm1(raw_p)
                    agb[valid] = np.clip(raw_p, 0.0, None).astype(np.float32)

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

        mosaic_path = out_dir / f"{region}_biomass_mosaic_v3.tif"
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
        carbon_band = mosaic[1]
        valid_mask = np.isfinite(agb_band)
        vals = agb_band[valid_mask]

        # Accurate geodetic pixel area in hectares per row in EPSG:4326
        dx_deg = abs(transform.a)
        dy_deg = abs(transform.e)
        rows_idx = np.arange(agb_band.shape[0])
        lats = transform.f + (rows_idx + 0.5) * transform.e
        lat_rad = np.deg2rad(lats)
        # 1 deg lat ~ 111.32 km, 1 deg lon ~ 111.32 * cos(lat) km; 1 km^2 = 100 ha
        row_area_ha = (dy_deg * 111.32) * (dx_deg * 111.32 * np.cos(lat_rad)) * 100.0
        pixel_area_ha = np.broadcast_to(row_area_ha[:, None], agb_band.shape)

        total_forest_ha = float(np.sum(pixel_area_ha[valid_mask]))
        total_forest_km2 = total_forest_ha / 100.0
        total_carbon_mt = float(np.sum(carbon_band[valid_mask] * pixel_area_ha[valid_mask]) / 1e6)

        agb_min, agb_mean, agb_max = float(np.min(vals)), float(np.mean(vals)), float(np.max(vals))

        # Nilgiri box (c) v3 mean prediction
        if region == "western_ghats":
            with rasterio.open(mosaic_path) as msrc:
                win = from_bounds(*NILGIRI_BOUNDS, transform=msrc.transform)
                nil_arr = msrc.read(1, window=win, boundless=True, fill_value=np.nan)
                nil_vals = nil_arr[np.isfinite(nil_arr)]
                nilgiri_rec["c_v3_best_pred_mean"] = float(np.mean(nil_vals))
                nilgiri_rec["c_v3_best_model_type"] = bundle["model_type"]
                print(f"  [NILGIRI (c)] v3 best ({bundle['model_type']}) mean forest AGB: {nilgiri_rec['c_v3_best_pred_mean']:.2f} Mg/ha")

        preview_path = out_dir / f"{region}_preview_v3.png"
        fig, ax = plt.subplots(figsize=(8, 6), dpi=150)
        im = ax.imshow(agb_band, cmap="YlGn", vmin=0, vmax=max(120.0, float(np.percentile(vals, 98))))
        ax.set_title(f"{region} v3 ({bundle['model_type']}) — Mean {agb_mean:.1f} Mg/ha | {total_carbon_mt:.2f} Mt C")
        ax.axis("off")
        cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
        cbar.set_label("Aboveground Biomass (Mg/ha)")
        fig.tight_layout()
        fig.savefig(preview_path, bbox_inches="tight")
        plt.close(fig)

        print(
            f"  [{region}] {bundle['model_type']} | forest={total_forest_km2:,.1f} km² ({total_forest_ha:,.0f} ha) | "
            f"AGB min/mean/max = {agb_min:.1f} / {agb_mean:.1f} / {agb_max:.1f} Mg/ha | Total Carbon = {total_carbon_mt:.2f} Mt C"
        )
        mosaic_out[region] = {
            "model_type": bundle["model_type"],
            "forest_pixels": int(vals.size),
            "forest_area_km2": round(total_forest_km2, 1),
            "forest_area_ha": round(total_forest_ha, 0),
            "agb_min": round(agb_min, 2),
            "agb_mean": round(agb_mean, 2),
            "agb_max": round(agb_max, 2),
            "total_carbon_mt": round(total_carbon_mt, 2),
            "mosaic_path": str(mosaic_path),
            "preview_path": str(preview_path),
        }
    return mosaic_out


def main():
    issues = []
    extract_and_stage_all(issues)
    region_data = step1_inventory(issues)
    v3_models, v3_summary = step2_per_region_v3(region_data)
    pooled_res = step3_pooled_vs_per_region(region_data, v3_summary)
    cross_res = step4_cross_region(region_data, v3_models)
    best_bundles, exp_results = step5_bias_experiment(region_data)
    nilgiri_rec = step6_nilgiri_reconciliation(region_data, best_bundles, issues)
    mosaic_out = step7_predict_mosaic_v3(region_data, best_bundles, nilgiri_rec)

    report = {
        "v3_summary": {k: {"v2_cv": v["v2_cv"], "v3_cv": v["v3_cv"]} for k, v in v3_summary.items()},
        "pooled": pooled_res,
        "cross_region": cross_res,
        "bias_experiment": exp_results,
        "nilgiri_reconciliation": nilgiri_rec,
        "mosaics_v3": mosaic_out,
        "issues": issues,
    }
    out_json = INDIA_DIR / "v3_pipeline_report.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved full v3 JSON report to: {out_json}", flush=True)


if __name__ == "__main__":
    main()
