"""
Canopy India v6 — South India End-to-End Local Pipeline (Steps 1–6).
- LOCAL ONLY: zero Earth Engine calls.
- Never overwrites earlier outputs (saves everything as _v6).
- Does NOT change shared feature stack or GEDI filters.
- Low RAM: tile-by-tile rasterio processing, float32 arrays, chunked RF std.
"""

import csv
import gc
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.mask import mask as rio_mask
from rasterio.merge import merge
from rasterio.windows import from_bounds
from scipy.spatial import cKDTree
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold, LeaveOneGroupOut

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASETS_DIR = PROJECT_ROOT / "datasets"
EXTRACTED_DIR = DATASETS_DIR / "extracted"
INDIA_DIR = PROJECT_ROOT / "india"
SOUTH_DIR = INDIA_DIR / "south_india"
BOUNDARIES_DIR = INDIA_DIR / "boundaries"
ADM0_PATH = BOUNDARIES_DIR / "gadm41_IND_0.json"
ADM1_PATH = BOUNDARIES_DIR / "gadm41_IND_1.json"

EXPECTED_BANDS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
    "forest",
]
FEATURE_COLS = [b for b in EXPECTED_BANDS if b != "forest"]

V5_REGIONS = [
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
    "south_india": SOUTH_DIR,
}

KNOWN_FORESTED_STATES = {
    "Odisha", "Chhattisgarh", "Andhra Pradesh", "Telangana", "Sikkim",
    "Jammu and Kashmir", "Himachal Pradesh", "Andaman and Nicobar",
    "West Bengal", "Madhya Pradesh", "Maharashtra", "Karnataka",
    "Kerala", "Tamil Nadu", "Uttarakhand", "Jharkhand", "Arunachal Pradesh",
    "Assam", "Meghalaya", "Manipur", "Mizoram", "Nagaland", "Tripura", "Goa",
}

SOUTH_STATES = ["Tamil Nadu", "Karnataka", "Andhra Pradesh", "Telangana", "Puducherry"]

TILE_RE = re.compile(r"(N\d{2}_E\d{2})_(features\.tif|gedi\.csv)$")


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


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


def compute_bias_by_bin(y_true, y_pred):
    bins = {
        "low": y_true < 50,
        "medium": (y_true >= 50) & (y_true <= 120),
        "high": y_true > 120,
    }
    out = {}
    for k, m in bins.items():
        n = int(np.sum(m))
        if n == 0:
            out[k] = {"n": 0, "bias": None, "rmse": None}
        else:
            out[k] = {
                "n": n,
                "bias": round(float(np.mean(y_pred[m] - y_true[m])), 2),
                "rmse": round(float(root_mean_squared_error(y_true[m], y_pred[m])), 2),
            }
    return out


def pixel_area_km2_per_row(transform, height):
    dlon = abs(transform.a)
    dlat = abs(transform.e)
    rows = np.arange(height, dtype=np.float64)
    lats = transform.f + (rows + 0.5) * transform.e
    lat_rad = np.deg2rad(lats)
    return (dlat * 111.132) * (dlon * 111.320 * np.cos(lat_rad))


def geom_area_km2(geom):
    if geom.is_empty:
        return 0.0
    lat = geom.centroid.y
    km_per_deg_lat = 111.132
    km_per_deg_lon = 111.320 * np.cos(np.deg2rad(lat))
    return float(geom.area * km_per_deg_lat * km_per_deg_lon)


def compute_raster_stats(tif_path):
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
            ra = row_areas[r0:r1][:, None]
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


def predict_with_bundle(bundle, X, return_std=False):
    mtype = bundle["model_type"]
    model = bundle["model"]
    if mtype == "rf":
        preds = np.clip(model.predict(X), 0, None)
        if return_std:
            std = rf_predict_std_chunked(model, X)
            return preds, std
        return preds
    elif mtype == "hist_gbr":
        preds = np.clip(model.predict(X), 0, None)
        if return_std:
            return preds, None
        return preds
    elif mtype == "rf_log_duan":
        smear = bundle["smear"]
        p_log = model.predict(X)
        preds = np.clip(np.exp(p_log) * smear - 1.0, 0, None)
        if return_std:
            std = rf_predict_std_chunked(model, X, log_smear=smear)
            return preds, std
        return preds
    elif mtype == "rf_calibrated":
        lr = bundle["calibrator"]
        raw = model.predict(X)
        preds = np.clip(lr.predict(raw.reshape(-1, 1)), 0, None)
        if return_std:
            slope = float(lr.coef_[0])
            std = rf_predict_std_chunked(model, X) * abs(slope)
            return preds, std
        return preds
    else:
        raise ValueError(f"Unknown model_type: {mtype}")


def rf_predict_std_chunked(rf_model, X, chunk_size=20000, log_smear=None):
    n = X.shape[0]
    out = np.empty(n, dtype=np.float32)
    estimators = rf_model.estimators_
    for s in range(0, n, chunk_size):
        e = min(n, s + chunk_size)
        Xc = X[s:e]
        tree_preds = np.stack([t.predict(Xc) for t in estimators], axis=0)
        if log_smear is not None:
            tree_preds = np.clip(np.exp(tree_preds) * log_smear - 1.0, 0, None)
        out[s:e] = np.std(tree_preds, axis=0).astype(np.float32)
    return out


# =====================================================================
# STEP 1: Inventory and Sanity
# =====================================================================
def step1_inventory(issues):
    log("=== STEP 1: Inventory and Sanity (south_india) ===")
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)

    # Extract south_india zips (and any other unextracted zips in datasets/)
    for zf in sorted(DATASETS_DIR.glob("south_india*.zip")):
        log(f"Extracting {zf.name}...")
        with zipfile.ZipFile(zf, "r") as z:
            for member in z.infolist():
                if member.is_dir():
                    continue
                target = EXTRACTED_DIR / member.filename
                if not target.exists() or target.stat().st_size != member.file_size:
                    z.extract(member, EXTRACTED_DIR)

    # Load tile_index.csv
    idx_path = SOUTH_DIR / "tile_index.csv"
    with open(idx_path, "r", newline="", encoding="utf-8") as f:
        idx_rows = list(csv.DictReader(f))
        idx_fieldnames = list(idx_rows[0].keys())

    expected_tiles = {r["tile_id"]: r for r in idx_rows}
    expected_feat_tids = set(expected_tiles.keys())
    expected_gedi_tids = {tid for tid, r in expected_tiles.items() if r["export_type"] == "features_gedi"}

    feat_dir = SOUTH_DIR / "tiles" / "features"
    gedi_dir = SOUTH_DIR / "tiles" / "gedi"
    feat_dir.mkdir(parents=True, exist_ok=True)
    gedi_dir.mkdir(parents=True, exist_ok=True)

    # Stage matching files from datasets/extracted
    staged = 0
    for fp in sorted(EXTRACTED_DIR.rglob("*")):
        if not fp.is_file():
            continue
        m = TILE_RE.search(fp.name)
        if not m:
            continue
        tid, kind = m.group(1), m.group(2)
        if kind == "features.tif" and tid in expected_feat_tids:
            dst = feat_dir / f"{tid}_features.tif"
        elif kind == "gedi.csv" and tid in expected_gedi_tids:
            dst = gedi_dir / f"{tid}_gedi.csv"
        else:
            continue
        if not dst.exists() or dst.stat().st_size != fp.stat().st_size:
            shutil.copy2(fp, dst)
            staged += 1
    log(f"Staged {staged} new/updated south_india tile file(s).")

    # Verify all 37 GeoTIFFs
    missing_feat = []
    truncated_feat = []
    band_mismatch = []
    crs_set = set()
    res_set = set()
    nan_fracs = []
    temp_min, temp_max = np.inf, -np.inf
    ndvi_min, ndvi_max = np.inf, -np.inf
    valid_feat_tids = set()

    for tid in sorted(expected_feat_tids):
        fp = feat_dir / f"{tid}_features.tif"
        if not fp.exists():
            missing_feat.append(tid)
            continue
        try:
            with rasterio.open(fp) as src:
                descs = list(src.descriptions)
                if descs != EXPECTED_BANDS:
                    band_mismatch.append((tid, descs))
                crs_set.add(str(src.crs))
                res_set.add((round(abs(src.transform.a), 6), round(abs(src.transform.e), 6)))
                # Read bands cleanly
                arr = src.read().astype(np.float32)
                nan_fracs.append(float(np.mean(~np.isfinite(arr))))
                # Temp band
                t_idx = EXPECTED_BANDS.index("temp_mean_c")
                t_arr = arr[t_idx]
                t_fin = t_arr[np.isfinite(t_arr)]
                if t_fin.size > 0:
                    temp_min = min(temp_min, float(t_fin.min()))
                    temp_max = max(temp_max, float(t_fin.max()))
                # NDVI bands
                for nb in ("s2_dry_NDVI", "s2_mon_NDVI"):
                    n_idx = EXPECTED_BANDS.index(nb)
                    n_arr = arr[n_idx]
                    n_fin = n_arr[np.isfinite(n_arr)]
                    if n_fin.size > 0:
                        ndvi_min = min(ndvi_min, float(n_fin.min()))
                        ndvi_max = max(ndvi_max, float(n_fin.max()))
                del arr
            valid_feat_tids.add(tid)
        except Exception as exc:
            truncated_feat.append((tid, str(exc)))
            issues.append(("HIGH", f"Corrupt/truncated GeoTIFF {tid}: {exc}"))

    # Verify all 15 GEDI CSVs
    missing_gedi = []
    truncated_gedi = []
    gedi_dfs = []
    gedi_per_tile = {}
    dropped_nan = 0
    dropped_neg = 0
    dropped_oob = 0
    dropped_dup = 0
    valid_gedi_tids = set()

    for tid in sorted(expected_gedi_tids):
        fp = gedi_dir / f"{tid}_gedi.csv"
        if not fp.exists():
            missing_gedi.append(tid)
            continue
        try:
            df = pd.read_csv(fp)
        except Exception as exc:
            truncated_gedi.append((tid, str(exc)))
            issues.append(("HIGH", f"Corrupt/empty GEDI CSV {tid}: {exc}"))
            continue

        if "agbd" not in df.columns and "agbd_mean" in df.columns:
            df = df.rename(columns={"agbd_mean": "agbd"})

        raw_n = len(df)
        r = expected_tiles[tid]
        min_lon, max_lon = float(r["min_lon"]), float(r["max_lon"])
        min_lat, max_lat = float(r["min_lat"]), float(r["max_lat"])

        # Drop NaNs in required columns
        req_cols = ["agbd"] + FEATURE_COLS
        if "lon" in df.columns and "lat" in df.columns and "longitude" not in df.columns:
            df["longitude"] = df["lon"]
            df["latitude"] = df["lat"]
        has_coords = ("longitude" in df.columns and "latitude" in df.columns)
        if not has_coords and ".geo" in df.columns:
            def _parse_geo(s):
                if not isinstance(s, str):
                    return (np.nan, np.nan)
                try:
                    g = json.loads(s)
                    c = g.get("coordinates", [])
                    if isinstance(c, list) and len(c) >= 2 and isinstance(c[0], (int, float)):
                        return (float(c[0]), float(c[1]))
                except Exception:
                    pass
                return (np.nan, np.nan)
            parsed = df[".geo"].apply(_parse_geo)
            df["longitude"] = parsed.apply(lambda c: c[0])
            df["latitude"] = parsed.apply(lambda c: c[1])
            has_coords = df["longitude"].notna().any()

        n0 = len(df)
        df = df.dropna(subset=[c for c in req_cols if c in df.columns])
        dropped_nan += (n0 - len(df))

        # Drop negative agbd
        n0 = len(df)
        df = df[df["agbd"] >= 0]
        dropped_neg += (n0 - len(df))

        # Drop out-of-bounds
        if has_coords:
            n0 = len(df)
            oob_mask = (
                (df["longitude"] >= min_lon - 0.01) & (df["longitude"] <= max_lon + 0.01) &
                (df["latitude"] >= min_lat - 0.01) & (df["latitude"] <= max_lat + 0.01)
            )
            df = df[oob_mask]
            dropped_oob += (n0 - len(df))

        # Drop duplicates
        n0 = len(df)
        dup_subset = ["longitude", "latitude", "agbd"] if has_coords else None
        df = df.drop_duplicates(subset=dup_subset)
        dropped_dup += (n0 - len(df))

        df["tile_id"] = tid
        gedi_per_tile[tid] = {"raw": int(raw_n), "clean": int(len(df))}
        gedi_dfs.append(df)
        valid_gedi_tids.add(tid)

    full_gedi_df = pd.concat(gedi_dfs, ignore_index=True) if gedi_dfs else pd.DataFrame()

    # Update tile_index.csv statuses
    for r in idx_rows:
        tid = r["tile_id"]
        r["features_status"] = "DOWNLOADED" if tid in valid_feat_tids else "MISSING"
        if r["export_type"] == "features_gedi":
            r["gedi_status"] = "DOWNLOADED" if tid in valid_gedi_tids else "MISSING"
        else:
            r["gedi_status"] = "NOT_REQUESTED"

    with open(idx_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=idx_fieldnames)
        writer.writeheader()
        writer.writerows(idx_rows)

    clean_counts = [v["clean"] for v in gedi_per_tile.values()]
    inv_report = {
        "expected_features": len(expected_feat_tids),
        "arrived_features": len(valid_feat_tids),
        "missing_features": missing_feat,
        "truncated_features": truncated_feat,
        "expected_gedi": len(expected_gedi_tids),
        "arrived_gedi": len(valid_gedi_tids),
        "missing_gedi": missing_gedi,
        "truncated_gedi": truncated_gedi,
        "total_files_arrived": len(valid_feat_tids) + len(valid_gedi_tids),
        "band_order_ok": len(band_mismatch) == 0,
        "band_mismatches": band_mismatch,
        "crs": sorted(crs_set),
        "resolutions": [list(x) for x in sorted(res_set)],
        "mean_nan_frac": round(float(np.mean(nan_fracs)), 4) if nan_fracs else None,
        "temp_c_range": [round(temp_min, 2), round(temp_max, 2)] if np.isfinite(temp_min) else None,
        "ndvi_range": [round(ndvi_min, 3), round(ndvi_max, 3)] if np.isfinite(ndvi_min) else None,
        "total_gedi_rows": int(len(full_gedi_df)),
        "rows_per_tile_min": int(min(clean_counts)) if clean_counts else 0,
        "rows_per_tile_median": float(np.median(clean_counts)) if clean_counts else 0.0,
        "rows_per_tile_max": int(max(clean_counts)) if clean_counts else 0,
        "dropped_nan": int(dropped_nan),
        "dropped_neg": int(dropped_neg),
        "dropped_oob": int(dropped_oob),
        "dropped_dup": int(dropped_dup),
        "gedi_per_tile": gedi_per_tile,
    }

    if band_mismatch:
        issues.append(("HIGH", f"Band mismatch in {len(band_mismatch)} tiles"))
    if temp_min < -5 or temp_max > 50:
        issues.append(("MEDIUM", f"Temperature out of expected Celsius range: [{temp_min:.1f}, {temp_max:.1f}]"))
    if ndvi_min < -1.05 or ndvi_max > 1.05:
        issues.append(("MEDIUM", f"NDVI out of [-1, 1] range: [{ndvi_min:.3f}, {ndvi_max:.3f}]"))

    log(
        f"Inventory: {inv_report['arrived_features']}/37 features, {inv_report['arrived_gedi']}/15 GEDI "
        f"(total {inv_report['total_files_arrived']}/52). Band order OK={inv_report['band_order_ok']}. "
        f"Temp={inv_report['temp_c_range']} C, NDVI={inv_report['ndvi_range']}, mean NaN={inv_report['mean_nan_frac']}."
    )
    log(
        f"GEDI rows: {inv_report['total_gedi_rows']:,} clean (min={inv_report['rows_per_tile_min']}, "
        f"med={inv_report['rows_per_tile_median']:.0f}, max={inv_report['rows_per_tile_max']}) | "
        f"dropped: nan={dropped_nan}, neg={dropped_neg}, oob={dropped_oob}, dup={dropped_dup}"
    )
    return inv_report, full_gedi_df, idx_rows


# =====================================================================
# STEP 2: South India Model
# =====================================================================
def step2_train_models(df, issues):
    log("=== STEP 2: South India Model (LOTO + 1-deg GroupKFold) ===")
    X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
    y = df["agbd"].to_numpy(dtype=np.float32)
    tiles = df["tile_id"].to_numpy()
    unique_tiles = sorted(df["tile_id"].unique())
    n_rows = len(df)

    # (a) Leave-One-Tile-Out CV (MAIN)
    logo = LeaveOneGroupOut()
    loto_splits = list(logo.split(X, y, groups=tiles))

    oof_base_loto = np.zeros(n_rows, dtype=np.float32)
    oof_rf_loto = np.zeros(n_rows, dtype=np.float32)
    oof_hgb_loto = np.zeros(n_rows, dtype=np.float32)
    feat_imps = np.zeros(len(FEATURE_COLS), dtype=np.float64)

    for tr, te in loto_splits:
        X_tr, y_tr = X[tr], y[tr]
        X_te = X[te]

        oof_base_loto[te] = float(np.mean(y_tr))

        rf = make_rf().fit(X_tr, y_tr)
        oof_rf_loto[te] = np.clip(rf.predict(X_te), 0, None)
        feat_imps += rf.feature_importances_ / len(loto_splits)

        hgb = make_hgb().fit(X_tr, y_tr)
        oof_hgb_loto[te] = np.clip(hgb.predict(X_te), 0, None)

    # RF + OOF linear calibration (leak-free LOTO)
    oof_rf_cal_loto = np.zeros(n_rows, dtype=np.float32)
    for tr, te in loto_splits:
        lr = LinearRegression().fit(oof_rf_loto[tr].reshape(-1, 1), y[tr])
        oof_rf_cal_loto[te] = np.clip(lr.predict(oof_rf_loto[te].reshape(-1, 1)), 0, None)

    # (b) 1-degree spatial blocks (5-fold GroupKFold on 1-deg blocks)
    if "latitude" in df.columns and "longitude" in df.columns:
        deg1_blocks = (
            np.floor(df["latitude"].to_numpy()).astype(int).astype(str)
            + "_"
            + np.floor(df["longitude"].to_numpy()).astype(int).astype(str)
        )
    else:
        deg1_blocks = tiles

    n_deg1 = len(np.unique(deg1_blocks))
    gkf = GroupKFold(n_splits=min(5, n_deg1))
    gkf_splits = list(gkf.split(X, y, groups=deg1_blocks))

    oof_base_gkf = np.zeros(n_rows, dtype=np.float32)
    oof_rf_gkf = np.zeros(n_rows, dtype=np.float32)
    oof_hgb_gkf = np.zeros(n_rows, dtype=np.float32)
    for tr, te in gkf_splits:
        oof_base_gkf[te] = float(np.mean(y[tr]))
        oof_rf_gkf[te] = np.clip(make_rf().fit(X[tr], y[tr]).predict(X[te]), 0, None)
        oof_hgb_gkf[te] = np.clip(make_hgb().fit(X[tr], y[tr]).predict(X[te]), 0, None)

    oof_rf_cal_gkf = np.zeros(n_rows, dtype=np.float32)
    for tr, te in gkf_splits:
        lr = LinearRegression().fit(oof_rf_gkf[tr].reshape(-1, 1), y[tr])
        oof_rf_cal_gkf[te] = np.clip(lr.predict(oof_rf_gkf[te].reshape(-1, 1)), 0, None)

    def eval_variant(preds_loto, preds_gkf):
        per_tile = []
        for tid in unique_tiles:
            m = (tiles == tid)
            yt, yp = y[m], preds_loto[m]
            per_tile.append({
                "tile_id": tid,
                "n": int(np.sum(m)),
                "gedi_mean": round(float(np.mean(yt)), 2),
                "pred_mean": round(float(np.mean(yp)), 2),
                "r2": round(float(r2_score(yt, yp)), 4) if len(yt) > 1 else None,
                "rmse": round(float(root_mean_squared_error(yt, yp)), 2),
                "bias": round(float(np.mean(yp - yt)), 2),
            })
        best_t = max(per_tile, key=lambda d: d["r2"] if d["r2"] is not None else -999)
        worst_t = min(per_tile, key=lambda d: d["r2"] if d["r2"] is not None else 999)
        return {
            "loto_r2": round(float(r2_score(y, preds_loto)), 4),
            "loto_rmse": round(float(root_mean_squared_error(y, preds_loto)), 2),
            "loto_bias": round(float(np.mean(preds_loto - y)), 2),
            "deg1_gkf_r2": round(float(r2_score(y, preds_gkf)), 4),
            "deg1_gkf_rmse": round(float(root_mean_squared_error(y, preds_gkf)), 2),
            "deg1_gkf_bias": round(float(np.mean(preds_gkf - y)), 2),
            "bias_by_bin": compute_bias_by_bin(y, preds_loto),
            "best_tile": best_t,
            "worst_tile": worst_t,
            "per_tile": per_tile,
        }

    variants_report = {
        "rf": eval_variant(oof_rf_loto, oof_rf_gkf),
        "hist_gbr": eval_variant(oof_hgb_loto, oof_hgb_gkf),
        "rf_calibrated": eval_variant(oof_rf_cal_loto, oof_rf_cal_gkf),
    }

    baseline_loto_rmse = round(float(root_mean_squared_error(y, oof_base_loto)), 2)
    baseline_gkf_rmse = round(float(root_mean_squared_error(y, oof_base_gkf)), 2)

    top5_idx = np.argsort(feat_imps)[::-1][:5]
    top5 = [(FEATURE_COLS[i], round(float(feat_imps[i]), 4)) for i in top5_idx]

    best_variant = min(variants_report.keys(), key=lambda k: variants_report[k]["loto_rmse"])

    # Fit final models on all south_india data and save each variant + _v6_best
    models_dir = SOUTH_DIR / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    rf_full = make_rf().fit(X, y)
    hgb_full = make_hgb().fit(X, y)
    lr_full = LinearRegression().fit(oof_rf_loto.reshape(-1, 1), y)

    bundles = {
        "rf": {
            "region": "south_india",
            "model_type": "rf",
            "feature_cols": FEATURE_COLS,
            "cv_metrics": variants_report["rf"],
            "model": rf_full,
        },
        "hist_gbr": {
            "region": "south_india",
            "model_type": "hist_gbr",
            "feature_cols": FEATURE_COLS,
            "cv_metrics": variants_report["hist_gbr"],
            "model": hgb_full,
        },
        "rf_calibrated": {
            "region": "south_india",
            "model_type": "rf_calibrated",
            "feature_cols": FEATURE_COLS,
            "cv_metrics": variants_report["rf_calibrated"],
            "model": rf_full,
            "calibrator": lr_full,
        },
    }

    saved_paths = {}
    for vname, b in bundles.items():
        p = models_dir / f"south_india_v6_{vname}.joblib"
        joblib.dump(b, p)
        saved_paths[vname] = str(p)

    best_path = models_dir / "south_india_v6_best.joblib"
    joblib.dump(bundles[best_variant], best_path)
    saved_paths["best"] = str(best_path)

    for vname, vr in variants_report.items():
        log(
            f"  {vname:14s}: LOTO R2={vr['loto_r2']:.4f}, RMSE={vr['loto_rmse']:.2f}, bias={vr['loto_bias']:+.2f} | "
            f"1-deg GKF R2={vr['deg1_gkf_r2']:.4f}, RMSE={vr['deg1_gkf_rmse']:.2f}"
        )
    log(f"  Baseline (predict-mean): LOTO RMSE={baseline_loto_rmse:.2f}, 1-deg GKF RMSE={baseline_gkf_rmse:.2f}")
    log(f"  Best variant: {best_variant} -> {best_path}")
    log(f"  Top 5 features: {top5}")

    step2_report = {
        "n_rows": int(n_rows),
        "n_tiles": len(unique_tiles),
        "baseline_loto_rmse": baseline_loto_rmse,
        "baseline_deg1_gkf_rmse": baseline_gkf_rmse,
        "variants": variants_report,
        "best_variant": best_variant,
        "top5_features": top5,
        "saved_models": saved_paths,
    }
    return step2_report, bundles[best_variant]


# =====================================================================
# STEP 3: Neighbour-Model Comparison
# =====================================================================
def load_region_gedi_clean(reg):
    gedi_dir = REGION_ROOTS[reg] / "tiles" / "gedi"
    dfs = []
    for fp in sorted(gedi_dir.glob("*_gedi.csv")):
        try:
            d = pd.read_csv(fp)
        except Exception:
            continue
        if "agbd" not in d.columns and "agbd_mean" in d.columns:
            d = d.rename(columns={"agbd_mean": "agbd"})
        req = ["agbd"] + FEATURE_COLS
        if not all(c in d.columns for c in req):
            continue
        d = d.dropna(subset=req)
        d = d[d["agbd"] >= 0]
        dfs.append(d[req])
    return pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()


def step3_neighbour_comparison(si_df, step2_report, si_best_bundle):
    log("=== STEP 3: Neighbour-Model Comparison ===")
    X_si = si_df[FEATURE_COLS].to_numpy(dtype=np.float32)
    y_si = si_df["agbd"].to_numpy(dtype=np.float32)
    tiles_si = si_df["tile_id"].to_numpy()

    best_v = step2_report["best_variant"]
    comp = {
        "south_india_v6_best": {
            "model_type": best_v,
            "r2": step2_report["variants"][best_v]["loto_r2"],
            "rmse": step2_report["variants"][best_v]["loto_rmse"],
            "bias": step2_report["variants"][best_v]["loto_bias"],
        }
    }

    # (ii) Existing neighbour v4 best models applied directly
    neighbours = {
        "western_ghats_v4_best": INDIA_DIR / "models" / "western_ghats_v4_best.joblib",
        "dry_deciduous_v4_best": INDIA_DIR / "dry_deciduous" / "models" / "dry_deciduous_v4_best.joblib",
        "moist_deciduous_v4_best": INDIA_DIR / "moist_deciduous" / "models" / "moist_deciduous_v4_best.joblib",
    }
    for name, mpath in neighbours.items():
        b = joblib.load(mpath)
        preds = predict_with_bundle(b, X_si, return_std=False)
        comp[name] = {
            "model_type": b["model_type"],
            "r2": round(float(r2_score(y_si, preds)), 4),
            "rmse": round(float(root_mean_squared_error(y_si, preds)), 2),
            "bias": round(float(np.mean(preds - y_si)), 2),
        }
        log(f"  {name:26s}: R2={comp[name]['r2']:.4f}, RMSE={comp[name]['rmse']:.2f}, bias={comp[name]['bias']:+.2f}")

    # (iii) Combined south_india + western_ghats with region feature (LOTO on south_india tiles)
    wg_df = load_region_gedi_clean("western_ghats")
    X_wg = wg_df[FEATURE_COLS].to_numpy(dtype=np.float32)
    y_wg = wg_df["agbd"].to_numpy(dtype=np.float32)
    # Add region indicator: 1.0 = south_india, 0.0 = western_ghats
    X_si_r = np.hstack([X_si, np.ones((len(X_si), 1), dtype=np.float32)])
    X_wg_r = np.hstack([X_wg, np.zeros((len(X_wg), 1), dtype=np.float32)])

    logo = LeaveOneGroupOut()
    oof_comb = np.zeros(len(y_si), dtype=np.float32)
    for tr, te in logo.split(X_si_r, y_si, groups=tiles_si):
        X_tr = np.vstack([X_si_r[tr], X_wg_r])
        y_tr = np.concatenate([y_si[tr], y_wg])
        if best_v == "hist_gbr":
            m = make_hgb().fit(X_tr, y_tr)
            oof_comb[te] = np.clip(m.predict(X_si_r[te]), 0, None)
        else:
            m = make_rf().fit(X_tr, y_tr)
            oof_comb[te] = np.clip(m.predict(X_si_r[te]), 0, None)

    comp["south_india_plus_western_ghats"] = {
        "model_type": f"{best_v}_with_region_flag",
        "wg_rows_added": int(len(y_wg)),
        "r2": round(float(r2_score(y_si, oof_comb)), 4),
        "rmse": round(float(root_mean_squared_error(y_si, oof_comb)), 2),
        "bias": round(float(np.mean(oof_comb - y_si)), 2),
    }
    log(
        f"  {'south_india+western_ghats':26s}: R2={comp['south_india_plus_western_ghats']['r2']:.4f}, "
        f"RMSE={comp['south_india_plus_western_ghats']['rmse']:.2f}, "
        f"bias={comp['south_india_plus_western_ghats']['bias']:+.2f} (+{len(y_wg):,} WG rows)"
    )

    # Fit final combined south_india + western_ghats model and save
    X_all_comb = np.vstack([X_si_r, X_wg_r])
    y_all_comb = np.concatenate([y_si, y_wg])
    comb_model = make_hgb().fit(X_all_comb, y_all_comb) if best_v == "hist_gbr" else make_rf().fit(X_all_comb, y_all_comb)
    comb_bundle = {
        "region": "south_india_plus_western_ghats",
        "model_type": "hist_gbr" if best_v == "hist_gbr" else "rf",
        "feature_cols": FEATURE_COLS + ["is_south_india"],
        "has_region_flag": True,
        "cv_metrics": comp["south_india_plus_western_ghats"],
        "model": comb_model,
    }
    comb_model_path = SOUTH_DIR / "models" / "south_india_v6_plus_wg.joblib"
    joblib.dump(comb_bundle, comb_model_path)
    log(f"  Saved combined model -> {comb_model_path}")

    best_approach = min(comp.keys(), key=lambda k: comp[k]["rmse"])
    log(f"  Best overall approach on south_india LOTO: {best_approach} (RMSE={comp[best_approach]['rmse']:.2f})")

    chosen_bundle = comb_bundle if best_approach == "south_india_plus_western_ghats" else si_best_bundle
    return {
        "comparison": comp,
        "best_approach": best_approach,
        "comb_model_path": str(comb_model_path),
    }, chosen_bundle


# =====================================================================
# STEP 4: Features-Only Tiles Extrapolation Check
# =====================================================================
def step4_extrapolation(si_df, idx_rows):
    log("=== STEP 4: Features-Only Tiles Extrapolation Check ===")
    X_train = si_df[FEATURE_COLS].to_numpy(dtype=np.float32)
    p1 = np.percentile(X_train, 1, axis=0)
    p99 = np.percentile(X_train, 99, axis=0)

    mean_tr = np.mean(X_train, axis=0)
    std_tr = np.std(X_train, axis=0)
    std_tr = np.where(std_tr < 1e-6, 1.0, std_tr)

    rng = np.random.default_rng(42)
    n_sub = min(20000, len(X_train))
    sub_idx = rng.choice(len(X_train), size=n_sub, replace=False)
    X_tr_std = (X_train[sub_idx] - mean_tr) / std_tr
    tree = cKDTree(X_tr_std)

    feat_dir = SOUTH_DIR / "tiles" / "features"
    feat_only_rows = [r for r in idx_rows if r["export_type"] == "features_only"]

    flag_rows = []
    for r in feat_only_rows:
        tid = r["tile_id"]
        fp = feat_dir / f"{tid}_features.tif"
        with rasterio.open(fp) as src:
            arr = src.read().astype(np.float32)  # (22, H, W)
        forest_mask = arr[21] == 1
        feats = arr[:21, forest_mask].T  # (N_forest, 21)
        finite_mask = np.all(np.isfinite(feats), axis=1)
        feats = feats[finite_mask]
        n_forest = len(feats)

        if n_forest == 0:
            oor_frac = 0.0
            mean_nn_dist = 0.0
        else:
            oor_bands = (feats < p1) | (feats > p99)
            oor_px = np.sum(oor_bands, axis=1) > 3
            oor_frac = float(np.mean(oor_px))

            n_q = min(5000, n_forest)
            q_idx = rng.choice(n_forest, size=n_q, replace=False)
            Xq_std = (feats[q_idx] - mean_tr) / std_tr
            dists, _ = tree.query(Xq_std, k=1, workers=-1)
            mean_nn_dist = float(np.mean(dists))

        if oor_frac < 0.10:
            flag = "WITHIN_TRAINING_RANGE"
        elif oor_frac <= 0.30:
            flag = "EXTRAPOLATED"
        else:
            flag = "STRONGLY_EXTRAPOLATED"

        flag_rows.append({
            "tile_id": tid,
            "states": r["states"],
            "forest_pixels": int(n_forest),
            "oor_fraction": round(oor_frac, 4),
            "oor_pct": round(oor_frac * 100.0, 2),
            "mean_nn_dist": round(mean_nn_dist, 3),
            "flag": flag,
        })
        del arr, feats

    flag_rows.sort(key=lambda d: d["oor_fraction"], reverse=True)
    flags_csv = SOUTH_DIR / "tile_flags_v6.csv"
    with open(flags_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(flag_rows[0].keys()))
        writer.writeheader()
        writer.writerows(flag_rows)

    counts = {
        "WITHIN_TRAINING_RANGE": sum(1 for r in flag_rows if r["flag"] == "WITHIN_TRAINING_RANGE"),
        "EXTRAPOLATED": sum(1 for r in flag_rows if r["flag"] == "EXTRAPOLATED"),
        "STRONGLY_EXTRAPOLATED": sum(1 for r in flag_rows if r["flag"] == "STRONGLY_EXTRAPOLATED"),
    }
    log(f"  Flags summary: {counts}")
    for r in flag_rows:
        log(f"    {r['tile_id']} ({r['states']}): OOR={r['oor_pct']:5.2f}%, NN_dist={r['mean_nn_dist']:.3f} -> {r['flag']}")

    return {
        "counts": counts,
        "tiles": flag_rows,
        "csv_path": str(flags_csv),
    }


# =====================================================================
# STEP 5: Predict, Mosaic (v6), India Clip, Combined v6, State Tables
# =====================================================================
def step5_predict_and_mosaic(idx_rows, si_best_bundle, issues):
    log("=== STEP 5: Predict Tiles, Mosaic v6, India Clip & State Tables ===")
    feat_dir = SOUTH_DIR / "tiles" / "features"
    pred_dir = SOUTH_DIR / "outputs" / "pred_tiles_v6"
    pred_dir.mkdir(parents=True, exist_ok=True)

    is_rf_based = si_best_bundle["model_type"] in ("rf", "rf_calibrated", "rf_log_duan")
    n_bands = 4 if is_rf_based else 3
    band_names = ["agb_mg_ha", "carbon_t_ha", "co2e_t_ha"] + (["agb_std_mg_ha"] if is_rf_based else [])

    pred_paths = []
    tile_pred_means = {}

    for r in idx_rows:
        tid = r["tile_id"]
        in_tif = feat_dir / f"{tid}_features.tif"
        out_tif = pred_dir / f"{tid}_pred_v6.tif"

        with rasterio.open(in_tif) as src:
            arr = src.read().astype(np.float32)
            meta = src.meta.copy()

        H, W = arr.shape[1], arr.shape[2]
        forest_mask = arr[21] == 1
        out_arr = np.full((n_bands, H, W), np.nan, dtype=np.float32)

        if np.any(forest_mask):
            feats = arr[:21, forest_mask].T
            fin = np.all(np.isfinite(feats), axis=1)
            if np.any(fin):
                X_valid = feats[fin]
                if si_best_bundle.get("has_region_flag"):
                    X_valid = np.hstack([X_valid, np.ones((len(X_valid), 1), dtype=np.float32)])
                if is_rf_based:
                    preds, std = predict_with_bundle(si_best_bundle, X_valid, return_std=True)
                else:
                    preds = predict_with_bundle(si_best_bundle, X_valid, return_std=False)
                    std = None
                carbon = preds * 0.47
                co2e = carbon * 3.67

                # Map back to 2D
                f_rows, f_cols = np.where(forest_mask)
                v_rows, v_cols = f_rows[fin], f_cols[fin]
                out_arr[0, v_rows, v_cols] = preds.astype(np.float32)
                out_arr[1, v_rows, v_cols] = carbon.astype(np.float32)
                out_arr[2, v_rows, v_cols] = co2e.astype(np.float32)
                if is_rf_based and std is not None:
                    out_arr[3, v_rows, v_cols] = std.astype(np.float32)

                tile_pred_means[tid] = round(float(np.mean(preds)), 2)
            else:
                tile_pred_means[tid] = None
        else:
            tile_pred_means[tid] = None

        meta.update({
            "count": n_bands,
            "dtype": "float32",
            "nodata": np.nan,
            "compress": "lzw",
        })
        with rasterio.open(out_tif, "w", **meta) as dst:
            dst.write(out_arr)
            for bi, bn in enumerate(band_names, 1):
                dst.set_band_description(bi, bn)

        pred_paths.append(out_tif)
        del arr, out_arr
    gc.collect()
    log(f"  Predicted {len(pred_paths)} south_india tiles -> {pred_dir}")

    # Mosaic south_india
    si_mosaic_path = SOUTH_DIR / "outputs" / "south_india_biomass_mosaic_v6.tif"
    si_preview_path = SOUTH_DIR / "outputs" / "south_india_biomass_preview_v6.png"
    srcs = [rasterio.open(p) for p in pred_paths]
    mosaic_arr, mosaic_trans = merge(srcs, nodata=np.nan)
    meta = srcs[0].meta.copy()
    for s in srcs:
        s.close()
    meta.update({
        "height": mosaic_arr.shape[1],
        "width": mosaic_arr.shape[2],
        "transform": mosaic_trans,
        "nodata": np.nan,
        "compress": "lzw",
    })
    with rasterio.open(si_mosaic_path, "w", **meta) as dst:
        dst.write(mosaic_arr)
        for bi, bn in enumerate(band_names, 1):
            dst.set_band_description(bi, bn)
    del mosaic_arr
    gc.collect()

    si_raw_stats = compute_raster_stats(si_mosaic_path)
    save_preview_png(si_mosaic_path, si_preview_path, "South India Biomass v6 (AGB Mg/ha)")
    log(f"  South India mosaic: {si_raw_stats['forest_area_km2']:,.1f} km2, mean AGB={si_raw_stats['agb_mean']} Mg/ha, {si_raw_stats['total_carbon_mt_c']} Mt C")

    # Clip south_india mosaic to India (GADM 4.1)
    adm0_data = json.loads(ADM0_PATH.read_text(encoding="utf-8"))
    india_geoms = [feat["geometry"] for feat in adm0_data["features"]]

    si_india_path = SOUTH_DIR / "outputs" / "south_india_biomass_mosaic_v6_india.tif"
    si_india_preview = SOUTH_DIR / "outputs" / "south_india_biomass_preview_v6_india.png"
    with rasterio.open(si_mosaic_path) as src:
        out_img, out_trans = rio_mask(src, india_geoms, crop=True, nodata=np.nan)
        out_meta = src.meta.copy()
        out_meta.update({
            "height": out_img.shape[1],
            "width": out_img.shape[2],
            "transform": out_trans,
            "nodata": np.nan,
            "compress": "lzw",
        })
    with rasterio.open(si_india_path, "w", **out_meta) as dst:
        dst.write(out_img)
        for bi, bn in enumerate(band_names, 1):
            dst.set_band_description(bi, bn)
    del out_img
    gc.collect()

    si_india_stats = compute_raster_stats(si_india_path)
    save_preview_png(si_india_path, si_india_preview, "South India Biomass v6 (India Clipped, AGB Mg/ha)")
    log(f"  South India (India clipped): {si_india_stats['forest_area_km2']:,.1f} km2, mean AGB={si_india_stats['agb_mean']} Mg/ha, {si_india_stats['total_carbon_mt_c']} Mt C")

    # Check tile overlaps between south_india and the 6 v5 regions
    v5_tile_to_reg = {}
    for reg in V5_REGIONS:
        p = REGION_ROOTS[reg] / "tile_index.csv"
        with open(p, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("features_status") in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP"):
                    continue
                v5_tile_to_reg[row["tile_id"]] = reg

    overlapping_tiles = []
    for r in idx_rows:
        tid = r["tile_id"]
        if tid in v5_tile_to_reg:
            overlapping_tiles.append({"tile_id": tid, "existing_v5_region": v5_tile_to_reg[tid]})
    log(f"  Overlapping tiles with v5 regions: {len(overlapping_tiles)} ({overlapping_tiles})")

    # Merge 6 v5 India-clipped mosaics FIRST (so v5 wins on any overlap), then south_india_v6_india LAST
    v5_mosaic_paths = [
        REGION_ROOTS[reg] / "outputs" / f"{reg}_biomass_mosaic_v5_india.tif"
        for reg in V5_REGIONS
    ]
    all_mosaic_paths = v5_mosaic_paths + [si_india_path]

    # Merge bands 1-3 (agb_mg_ha, carbon_t_ha, co2e_t_ha) so mixed 3-band/4-band regional mosaics merge cleanly
    comb_v6_path = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v6.tif"
    comb_v6_preview = INDIA_DIR / "outputs" / "india_combined_biomass_preview_v6.png"

    srcs = [rasterio.open(p) for p in all_mosaic_paths]
    comb_arr, comb_trans = merge(srcs, indexes=[1, 2, 3], method="first", nodata=np.nan)
    comb_meta = srcs[0].meta.copy()
    for s in srcs:
        s.close()

    comb_meta.update({
        "count": 3,
        "height": comb_arr.shape[1],
        "width": comb_arr.shape[2],
        "transform": comb_trans,
        "dtype": "float32",
        "nodata": np.nan,
        "compress": "lzw",
    })
    with rasterio.open(comb_v6_path, "w", **comb_meta) as dst:
        dst.write(comb_arr.astype(np.float32))
        dst.set_band_description(1, "agb_mg_ha")
        dst.set_band_description(2, "carbon_t_ha")
        dst.set_band_description(3, "co2e_t_ha")
    del comb_arr
    gc.collect()

    comb_stats = compute_raster_stats(comb_v6_path)
    save_preview_png(comb_v6_path, comb_v6_preview, "Canopy India Combined Biomass v6 (7 Regions, AGB Mg/ha)")
    log(f"  COMBINED v6: {comb_stats['forest_area_km2']:,.1f} km2, mean AGB={comb_stats['agb_mean']} Mg/ha, {comb_stats['total_carbon_mt_c']} Mt C")

    # Per-state table (all 7 regions' tile footprints)
    tile_boxes = []
    for reg in V5_REGIONS + ["south_india"]:
        p = REGION_ROOTS[reg] / "tile_index.csv"
        with open(p, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("features_status") in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP", "MISSING"):
                    continue
                tile_boxes.append(box(
                    float(row["min_lon"]), float(row["min_lat"]),
                    float(row["max_lon"]), float(row["max_lat"]),
                ))
    tiles_union = unary_union(tile_boxes)

    adm1_data = json.loads(ADM1_PATH.read_text(encoding="utf-8"))
    state_rows = []
    with rasterio.open(comb_v6_path) as src:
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
    state_csv_v6 = INDIA_DIR / "outputs" / "india_state_biomass_v6.csv"
    with open(state_csv_v6, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(state_rows[0].keys()))
        writer.writeheader()
        writer.writerows(state_rows)

    # Compare v5 vs v6 for the 5 South Indian states
    v5_csv = INDIA_DIR / "outputs" / "india_state_biomass_v5.csv"
    v5_map = {}
    if v5_csv.exists():
        with open(v5_csv, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v5_map[r["state"]] = r
    v6_map = {r["state"]: r for r in state_rows}

    south_state_comp = []
    for st in SOUTH_STATES:
        r5 = v5_map.get(st, {})
        r6 = v6_map.get(st, {})
        south_state_comp.append({
            "state": st,
            "v5_cov_pct": float(r5.get("tile_coverage_pct", 0)),
            "v6_cov_pct": r6.get("tile_coverage_pct", 0),
            "v6_status": r6.get("status", "UNCOVERED"),
            "v5_forest_km2": float(r5.get("forest_area_km2", 0)),
            "v6_forest_km2": r6.get("forest_area_km2", 0),
            "v5_mean_agb": float(r5.get("mean_agb_mg_ha", 0)),
            "v6_mean_agb": r6.get("mean_agb_mg_ha", 0),
            "v5_carbon_mt_c": float(r5.get("total_carbon_mt_c", 0)),
            "v6_carbon_mt_c": r6.get("total_carbon_mt_c", 0),
        })
        c = south_state_comp[-1]
        log(
            f"    {st:16s}: cov {c['v5_cov_pct']:5.1f}% -> {c['v6_cov_pct']:5.1f}% ({c['v6_status']}) | "
            f"forest {c['v5_forest_km2']:7.1f} -> {c['v6_forest_km2']:7.1f} km2 | "
            f"AGB {c['v5_mean_agb']:5.1f} -> {c['v6_mean_agb']:5.1f} | "
            f"C {c['v5_carbon_mt_c']:5.2f} -> {c['v6_carbon_mt_c']:5.2f} Mt C"
        )

    return {
        "south_india_raw_stats": si_raw_stats,
        "south_india_india_stats": si_india_stats,
        "combined_v6_stats": comb_stats,
        "overlapping_tiles": overlapping_tiles,
        "tile_pred_means": tile_pred_means,
        "south_state_comparison": south_state_comp,
        "outputs": {
            "pred_tiles_dir": str(pred_dir),
            "south_india_mosaic_v6": str(si_mosaic_path),
            "south_india_preview_v6": str(si_preview_path),
            "south_india_mosaic_v6_india": str(si_india_path),
            "south_india_preview_v6_india": str(si_india_preview),
            "india_combined_mosaic_v6": str(comb_v6_path),
            "india_combined_preview_v6": str(comb_v6_preview),
            "india_state_biomass_v6_csv": str(state_csv_v6),
        },
    }


# =====================================================================
# STEP 6: Sanity Checks
# =====================================================================
def step6_sanity(si_df, step5_report):
    log("=== STEP 6: Sanity Checks ===")
    # 1. Compare predicted tile mean AGB vs GEDI mean of the 15 training tiles
    tile_pred_means = step5_report["tile_pred_means"]
    per_tile_sanity = []
    for tid, grp in si_df.groupby("tile_id"):
        gedi_mean = round(float(grp["agbd"].mean()), 2)
        pred_mean = tile_pred_means.get(tid)
        diff = round(pred_mean - gedi_mean, 2) if pred_mean is not None else None
        per_tile_sanity.append({
            "tile_id": tid,
            "gedi_rows": int(len(grp)),
            "gedi_mean_agb": gedi_mean,
            "tile_pred_mean_agb": pred_mean,
            "diff_pred_minus_gedi": diff,
        })
        log(f"  {tid}: GEDI mean={gedi_mean:6.2f}, Tile pred mean={pred_mean:6.2f}, diff={diff:+6.2f}")

    # 2. Spot-check 5 well-known South India forest areas on combined v6 mosaic
    comb_path = step5_report["outputs"]["india_combined_mosaic_v6"]
    wg_path = INDIA_DIR / "outputs" / "western_ghats_biomass_mosaic_v5_india.tif"
    wg_stats = compute_raster_stats(wg_path)

    spot_boxes = [
        ("Nallamala Hills (AP/TS)", 78.7, 15.8, 79.2, 16.3),
        ("Papikonda (AP)", 81.4, 17.3, 81.8, 17.7),
        ("Seshachalam Hills (AP)", 79.1, 13.6, 79.5, 13.9),
        ("Kolli / Shevaroy Hills (TN)", 78.2, 11.2, 78.5, 11.9),
        ("Malnad / Chikkamagaluru (KA)", 75.2, 13.1, 75.8, 13.6),
    ]
    spot_results = []
    with rasterio.open(comb_path) as src:
        for name, minx, miny, maxx, maxy in spot_boxes:
            win = from_bounds(minx, miny, maxx, maxy, src.transform)
            arr = src.read(1, window=win)
            valid = np.isfinite(arr) & (arr > 0)
            if np.any(valid):
                v = arr[valid].astype(np.float64)
                res = {
                    "area": name,
                    "bbox": [minx, miny, maxx, maxy],
                    "forest_pixels": int(v.size),
                    "mean_agb": round(float(np.mean(v)), 2),
                    "p10_agb": round(float(np.percentile(v, 10)), 2),
                    "p90_agb": round(float(np.percentile(v, 90)), 2),
                }
            else:
                res = {
                    "area": name,
                    "bbox": [minx, miny, maxx, maxy],
                    "forest_pixels": 0,
                    "mean_agb": None,
                    "p10_agb": None,
                    "p90_agb": None,
                }
            spot_results.append(res)
            log(f"  Spot check {name:30s}: mean AGB={res['mean_agb']} Mg/ha (p10={res['p10_agb']}, p90={res['p90_agb']}, n={res['forest_pixels']:,})")

    log(f"  Reference Western Ghats v5 mean AGB: {wg_stats['agb_mean']} Mg/ha")
    return {
        "per_tile_gedi_vs_pred": per_tile_sanity,
        "spot_checks": spot_results,
        "western_ghats_ref_mean_agb": wg_stats["agb_mean"],
    }


def main():
    t0 = time.time()
    issues = []

    inv_report, si_df, idx_rows = step1_inventory(issues)
    step2_report, si_best_bundle = step2_train_models(si_df, issues)
    step3_report, chosen_bundle = step3_neighbour_comparison(si_df, step2_report, si_best_bundle)
    step4_report = step4_extrapolation(si_df, idx_rows)
    step5_report = step5_predict_and_mosaic(idx_rows, chosen_bundle, issues)
    step6_report = step6_sanity(si_df, step5_report)

    full_report = {
        "elapsed_sec": round(time.time() - t0, 1),
        "issues": issues,
        "step1_inventory": inv_report,
        "step2_model": step2_report,
        "step3_neighbour_comparison": step3_report,
        "step4_extrapolation": step4_report,
        "step5_mosaic_and_states": step5_report,
        "step6_sanity": step6_report,
    }

    report_path = SOUTH_DIR / "outputs" / "v6_pipeline_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(full_report, indent=2), encoding="utf-8")
    log(f"=== DONE in {full_report['elapsed_sec']}s! Full report -> {report_path} ===")


if __name__ == "__main__":
    main()
