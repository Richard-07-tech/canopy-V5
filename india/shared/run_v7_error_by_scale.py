"""
Canopy India v7 — Held-out LOTO Error by Spatial Scale (All 7 Regions).
- LOCAL ONLY: zero Earth Engine calls.
- Never overwrites earlier outputs (saves everything as _v7).
- Uses the exact chosen best model for each region (and south_india + western_ghats for south_india).
- Saves LOTO out-of-fold predictions per region to india/outputs/oof_loto_v7/<region>_oof_loto_v7.csv.gz.
- Computes held-out error at 4 scales:
    1) 250 m cell
    2) 1 km block (4x4 cells = 0.0089831528 deg, >= 8 GEDI cells)
    3) 0.25-degree block (>= 20 GEDI cells)
    4) 1-degree tile means
- Saves india/outputs/error_by_scale_v7.csv and india/outputs/error_by_scale_v7.json.
"""
from __future__ import annotations

import csv
import gc
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import LeaveOneGroupOut

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDIA_DIR = PROJECT_ROOT / "india"
OOF_DIR = INDIA_DIR / "outputs" / "oof_loto_v7"
OOF_DIR.mkdir(parents=True, exist_ok=True)

FEATURE_COLS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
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

CHOSEN_MODELS = {
    "western_ghats": "rf",
    "moist_deciduous": "rf",
    "dry_deciduous": "hist_gbr",
    "northern_western_ghats": "hist_gbr",
    "north_east": "rf_calibrated",
    "himalaya_west": "rf",
    "south_india": "hist_gbr_plus_wg",
}

# 4 x 250m pixel spacing in EPSG:4326 (approx 1 km)
BLOCK_1KM_DEG = 4.0 * 0.002245788210298804
BLOCK_025_DEG = 0.25


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _extract_lon_lat(df: pd.DataFrame) -> pd.DataFrame:
    if "lon" in df.columns and "lat" in df.columns:
        return df
    if "longitude" in df.columns and "latitude" in df.columns:
        df = df.copy()
        df["lon"] = df["longitude"]
        df["lat"] = df["latitude"]
        return df
    if ".geo" in df.columns:
        def _parse(s):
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
        parsed = df[".geo"].apply(_parse)
        df = df.copy()
        df["lon"] = parsed.apply(lambda c: c[0])
        df["lat"] = parsed.apply(lambda c: c[1])
        return df
    raise ValueError(f"No coordinate columns found in GEDI CSV: {list(df.columns)}")


def load_region_gedi_df(reg: str) -> pd.DataFrame:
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
        df = _extract_lon_lat(df)
        req = ["agbd", "lon", "lat"] + FEATURE_COLS
        df = df.dropna(subset=[c for c in req if c in df.columns])
        df = df[df["agbd"] >= 0]
        if len(df) == 0:
            continue
        df["tile_id"] = tid
        dfs.append(df[["tile_id", "lon", "lat", "agbd"] + FEATURE_COLS])
    full = pd.concat(dfs, ignore_index=True)
    full = full.drop_duplicates(subset=["lon", "lat", "agbd"]).reset_index(drop=True)
    return full


def fit_predict(mtype: str, X_tr, y_tr, X_te, fast_large: bool = False) -> np.ndarray:
    if mtype in ("hist_gbr", "hist_gbr_plus_wg"):
        m = HistGradientBoostingRegressor(
            max_iter=250, learning_rate=0.05, max_leaf_nodes=63, min_samples_leaf=20, random_state=42
        )
        m.fit(X_tr, y_tr)
        return np.clip(m.predict(X_te), 0, None).astype(np.float32)
    else:
        if fast_large and len(y_tr) > 500000:
            m = RandomForestRegressor(
                n_estimators=50, max_samples=200000, min_samples_leaf=5,
                max_features="sqrt", n_jobs=-1, random_state=42,
            )
        else:
            m = RandomForestRegressor(
                n_estimators=100, min_samples_leaf=5,
                max_features="sqrt", n_jobs=-1, random_state=42,
            )
        m.fit(X_tr, y_tr)
        return np.clip(m.predict(X_te), 0, None).astype(np.float32)


def run_loto_for_region(reg: str, wg_df: pd.DataFrame | None = None) -> pd.DataFrame:
    oof_path = OOF_DIR / f"{reg}_oof_loto_v7.csv.gz"
    if oof_path.exists():
        log(f"  [{reg}] Loading cached LOTO OOF -> {oof_path.name}")
        return pd.read_csv(oof_path)

    mtype = CHOSEN_MODELS[reg]
    df = load_region_gedi_df(reg)
    X = df[FEATURE_COLS].to_numpy(dtype=np.float32)
    y = df["agbd"].to_numpy(dtype=np.float32)
    tiles = df["tile_id"].to_numpy()
    n_tiles = int(pd.Series(tiles).nunique())

    t0 = time.time()
    logo = LeaveOneGroupOut()
    folds = list(logo.split(X, y, groups=tiles))
    oof = np.zeros(len(y), dtype=np.float32)

    if mtype == "hist_gbr_plus_wg":
        assert wg_df is not None
        X_si_r = np.hstack([X, np.ones((len(X), 1), dtype=np.float32)])
        X_wg_r = np.hstack([
            wg_df[FEATURE_COLS].to_numpy(dtype=np.float32),
            np.zeros((len(wg_df), 1), dtype=np.float32),
        ])
        y_wg = wg_df["agbd"].to_numpy(dtype=np.float32)
        for tr, te in folds:
            X_tr = np.vstack([X_si_r[tr], X_wg_r])
            y_tr = np.concatenate([y[tr], y_wg])
            oof[te] = fit_predict("hist_gbr", X_tr, y_tr, X_si_r[te])
    else:
        fast_large = (reg == "north_east")
        for tr, te in folds:
            oof[te] = fit_predict(mtype, X[tr], y[tr], X[te], fast_large=fast_large)

        if mtype == "rf_calibrated":
            oof_cal = np.zeros(len(y), dtype=np.float32)
            for tr, te in folds:
                lr = LinearRegression().fit(oof[tr].reshape(-1, 1), y[tr])
                oof_cal[te] = np.clip(lr.predict(oof[te].reshape(-1, 1)), 0, None)
            oof = oof_cal

    out_df = pd.DataFrame({
        "cell_id": [f"{reg}_{i}" for i in range(len(df))],
        "region": reg,
        "lon": np.round(df["lon"].to_numpy(dtype=np.float64), 6),
        "lat": np.round(df["lat"].to_numpy(dtype=np.float64), 6),
        "tile_id": tiles,
        "observed_agbd": np.round(y.astype(np.float64), 3),
        "predicted_agbd": np.round(oof.astype(np.float64), 3),
    })
    out_df.to_csv(oof_path, index=False, compression="gzip")
    dt = time.time() - t0
    log(
        f"  [{reg}] LOTO ({mtype}, {n_tiles} tiles, {len(y):,} cells) done in {dt:.1f}s | "
        f"cell R2={r2_score(y, oof):.4f}, RMSE={root_mean_squared_error(y, oof):.2f} -> {oof_path.name}"
    )
    del df, X, y, oof
    gc.collect()
    return out_df


def compute_metrics(obs: np.ndarray, pred: np.ndarray, region: str, scale: str) -> dict:
    n = int(len(obs))
    if n == 0:
        return {
            "region": region,
            "scale": scale,
            "n_units": 0,
            "mean_obs_agb": None,
            "mean_pred_agb": None,
            "rmse": None,
            "mae": None,
            "bias": None,
            "r2": None,
            "rmse_pct_of_mean": None,
            "mae_pct_of_mean": None,
            "reliability_note": "NO_UNITS",
        }
    mean_obs = float(np.mean(obs))
    mean_pred = float(np.mean(pred))
    rmse = float(root_mean_squared_error(obs, pred))
    mae = float(mean_absolute_error(obs, pred))
    bias = float(np.mean(pred - obs))
    r2 = float(r2_score(obs, pred)) if n >= 2 else None
    rmse_pct = (rmse / mean_obs * 100.0) if mean_obs > 0 else None
    mae_pct = (mae / mean_obs * 100.0) if mean_obs > 0 else None
    note = "LOW_N (<15 units — treat with caution)" if n < 15 else "OK"
    return {
        "region": region,
        "scale": scale,
        "n_units": n,
        "mean_obs_agb": round(mean_obs, 2),
        "mean_pred_agb": round(mean_pred, 2),
        "rmse": round(rmse, 2),
        "mae": round(mae, 2),
        "bias": round(bias, 2),
        "r2": round(r2, 4) if r2 is not None else None,
        "rmse_pct_of_mean": round(rmse_pct, 1) if rmse_pct is not None else None,
        "mae_pct_of_mean": round(mae_pct, 1) if mae_pct is not None else None,
        "reliability_note": note,
    }


def evaluate_scales(df: pd.DataFrame, region_label: str) -> list[dict]:
    rows = []
    # 1. 250 m cell
    rows.append(compute_metrics(
        df["observed_agbd"].to_numpy(),
        df["predicted_agbd"].to_numpy(),
        region_label,
        "250m_cell",
    ))

    # 2. 1 km block (4x4 cells, >= 8 GEDI cells)
    bx_1k = np.floor(df["lon"].to_numpy() / BLOCK_1KM_DEG).astype(np.int64)
    by_1k = np.floor(df["lat"].to_numpy() / BLOCK_1KM_DEG).astype(np.int64)
    g1 = df.groupby([by_1k, bx_1k], sort=False).agg(
        n=("observed_agbd", "size"),
        obs=("observed_agbd", "mean"),
        pred=("predicted_agbd", "mean"),
    )
    g1 = g1[g1["n"] >= 8]
    rows.append(compute_metrics(g1["obs"].to_numpy(), g1["pred"].to_numpy(), region_label, "1km_block_min8"))

    # 3. 0.25-degree block (>= 20 GEDI cells)
    bx_025 = np.floor(df["lon"].to_numpy() / BLOCK_025_DEG).astype(np.int64)
    by_025 = np.floor(df["lat"].to_numpy() / BLOCK_025_DEG).astype(np.int64)
    g025 = df.groupby([by_025, bx_025], sort=False).agg(
        n=("observed_agbd", "size"),
        obs=("observed_agbd", "mean"),
        pred=("predicted_agbd", "mean"),
    )
    g025 = g025[g025["n"] >= 20]
    rows.append(compute_metrics(g025["obs"].to_numpy(), g025["pred"].to_numpy(), region_label, "0.25deg_block_min20"))

    # 4. 1-degree tile means (use region+tile_id for overall so tiles never collide)
    tile_key = df["region"].astype(str) + ":" + df["tile_id"].astype(str)
    gt = df.groupby(tile_key, sort=False).agg(
        n=("observed_agbd", "size"),
        obs=("observed_agbd", "mean"),
        pred=("predicted_agbd", "mean"),
    )
    rows.append(compute_metrics(gt["obs"].to_numpy(), gt["pred"].to_numpy(), region_label, "1deg_tile_mean"))
    return rows


def main():
    t0 = time.time()
    log("=== Canopy v7: Held-Out LOTO Error by Spatial Scale (7 Regions) ===")

    wg_df = load_region_gedi_df("western_ghats")
    all_oof_dfs = []
    all_rows = []
    by_region = {}

    for reg in CHOSEN_MODELS.keys():
        oof_df = run_loto_for_region(reg, wg_df=wg_df if reg == "south_india" else None)
        reg_rows = evaluate_scales(oof_df, reg)
        all_rows.extend(reg_rows)
        by_region[reg] = {
            "model_type": CHOSEN_MODELS[reg],
            "scales": {r["scale"]: r for r in reg_rows},
        }
        for r in reg_rows:
            log(
                f"    {reg:22s} | {r['scale']:20s} | n={r['n_units']:7,d} | "
                f"RMSE={r['rmse']:5.2f} ({r['rmse_pct_of_mean']:4.1f}%) | "
                f"MAE={r['mae']:5.2f} | bias={r['bias']:+5.2f} | R2={r['r2']} | {r['reliability_note']}"
            )
        all_oof_dfs.append(oof_df)

    del wg_df
    gc.collect()

    # Overall pooled across all 7 regions
    pooled_df = pd.concat(all_oof_dfs, ignore_index=True)
    overall_rows = evaluate_scales(pooled_df, "ALL_7_REGIONS")
    all_rows.extend(overall_rows)
    log("=== OVERALL (ALL 7 REGIONS POOLED) ===")
    for r in overall_rows:
        log(
            f"    {'ALL_7_REGIONS':22s} | {r['scale']:20s} | n={r['n_units']:7,d} | "
            f"RMSE={r['rmse']:5.2f} ({r['rmse_pct_of_mean']:4.1f}%) | "
            f"MAE={r['mae']:5.2f} | bias={r['bias']:+5.2f} | R2={r['r2']}"
        )

    csv_path = INDIA_DIR / "outputs" / "error_by_scale_v7.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        writer.writeheader()
        writer.writerows(all_rows)

    json_path = INDIA_DIR / "outputs" / "error_by_scale_v7.json"
    payload = {
        "data_version": "v7",
        "elapsed_sec": round(time.time() - t0, 1),
        "state_totals_error_note": (
            "Error for state-level totals is NOT directly measured here because states span multiple "
            "tiles, several states have partial tile coverage, and GEDI footprints sample only a "
            "subset of tree-cover pixels rather than full-state censuses."
        ),
        "scales_definition": {
            "250m_cell": "Individual held-out 250 m GEDI grid cells (LOTO CV).",
            "1km_block_min8": "Mean of 4x4 cell (~1 km, 0.008983 deg) blocks with >= 8 GEDI cells.",
            "0.25deg_block_min20": "Mean of 0.25-degree blocks with >= 20 GEDI cells.",
            "1deg_tile_mean": "Mean of 1-degree tiles (predicted tile mean vs observed GEDI tile mean).",
        },
        "overall": {r["scale"]: r for r in overall_rows},
        "by_region": by_region,
        "oof_files_dir": str(OOF_DIR),
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    log(f"=== DONE in {payload['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
