"""
Canopy India v8 — 8-Tile Ablation Test for PALSAR L-band SAR + ETH Canopy Height.
- LOCAL ONLY (zero Earth Engine calls).
- Saves all outputs as _v8; never overwrites earlier files.
- Compares 4 feature sets (A: existing 21, B: A+PALSAR, C: A+CHM, D: A+both) under
  8-tile Leave-One-Tile-Out CV with both HistGBR and RF on the exact same clean rows.
"""
from __future__ import annotations

import csv
import gc
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import LeaveOneGroupOut

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASETS_DIR = PROJECT_ROOT / "datasets"
INDIA_DIR = PROJECT_ROOT / "india"

BASE_FEATURES = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
]
PALSAR_FEATURES = ["palsar_hh_db", "palsar_hv_db", "palsar_hv_hh_ratio_db"]
CHM_FEATURES = ["chm_mean", "chm_p95", "chm_std"]
NEW_FEATURES = PALSAR_FEATURES + CHM_FEATURES

FEATURE_SETS = {
    "A_existing": BASE_FEATURES,
    "B_plus_palsar": BASE_FEATURES + PALSAR_FEATURES,
    "C_plus_chm": BASE_FEATURES + CHM_FEATURES,
    "D_plus_both": BASE_FEATURES + PALSAR_FEATURES + CHM_FEATURES,
}

REGION_ROOTS = {
    "western_ghats": INDIA_DIR,
    "moist_deciduous": INDIA_DIR / "moist_deciduous",
    "dry_deciduous": INDIA_DIR / "dry_deciduous",
    "northern_western_ghats": INDIA_DIR / "northern_western_ghats",
    "north_east": INDIA_DIR / "north_east",
    "himalaya_west": INDIA_DIR / "himalaya_west",
    "south_india": INDIA_DIR / "south_india",
}

TEST_TILES = [
    ("western_ghats", "N12_E75"),
    ("moist_deciduous", "N21_E85"),
    ("dry_deciduous", "N20_E80"),
    ("northern_western_ghats", "N15_E74"),
    ("north_east", "N23_E92"),
    ("himalaya_west", "N29_E79"),
    ("south_india", "N13_E75"),
    ("north_east", "N26_E96"),
]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def extract_lon_lat(df: pd.DataFrame) -> pd.DataFrame:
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
                if isinstance(c, list) and len(c) >= 2:
                    return (float(c[0]), float(c[1]))
            except Exception:
                pass
            return (np.nan, np.nan)
        parsed = df[".geo"].apply(_parse)
        df = df.copy()
        df["lon"] = parsed.apply(lambda c: c[0])
        df["lat"] = parsed.apply(lambda c: c[1])
        return df
    raise ValueError("No lon/lat columns found")


def compute_bias_by_bin(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    bins = {
        "low": y_true < 50.0,
        "medium": (y_true >= 50.0) & (y_true <= 120.0),
        "high": y_true > 120.0,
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


def load_and_join_tiles() -> tuple[pd.DataFrame, list[dict]]:
    log("=== Joining 8 new-band rasters to existing GEDI tables ===")
    dfs = []
    join_stats = []

    for reg, tid in TEST_TILES:
        key = f"{reg}_{tid}"
        gedi_fp = REGION_ROOTS[reg] / "tiles" / "gedi" / f"{tid}_gedi.csv"
        tif_fp = DATASETS_DIR / f"{key}_newfeat.tif"
        assert gedi_fp.exists(), f"Missing GEDI CSV: {gedi_fp}"
        assert tif_fp.exists(), f"Missing newfeat TIF: {tif_fp}"

        df = pd.read_csv(gedi_fp)
        if "agbd" not in df.columns and "agbd_mean" in df.columns:
            df = df.rename(columns={"agbd_mean": "agbd"})
        df = extract_lon_lat(df)
        df = df.dropna(subset=["agbd", "lon", "lat"] + BASE_FEATURES)
        df = df[df["agbd"] >= 0].drop_duplicates(subset=["lon", "lat", "agbd"]).reset_index(drop=True)
        n_gedi = len(df)

        # Sample the 6-band raster at each GEDI cell's (lon, lat) — nearest pixel
        coords = list(zip(df["lon"].to_numpy(dtype=np.float64), df["lat"].to_numpy(dtype=np.float64)))
        with rasterio.open(tif_fp) as src:
            descs = list(src.descriptions)
            assert descs == NEW_FEATURES, f"Unexpected bands in {tif_fp.name}: {descs}"
            sampled = np.array(list(src.sample(coords)), dtype=np.float32)  # (N, 6)

        nan_rates = {}
        for bi, bname in enumerate(NEW_FEATURES):
            col = sampled[:, bi]
            df[bname] = col
            nan_rates[bname] = round(float(np.mean(~np.isfinite(col))) * 100.0, 3)

        valid_new = np.all(np.isfinite(sampled), axis=1)
        n_dropped = int(np.sum(~valid_new))
        df = df[valid_new].reset_index(drop=True)
        df["tile_key"] = key
        df["region"] = reg
        df["tile_id"] = tid

        rec = {
            "tile_key": key,
            "gedi_rows_before": int(n_gedi),
            "dropped_new_nan": n_dropped,
            "clean_rows": int(len(df)),
            "nan_pct_by_band": nan_rates,
        }
        join_stats.append(rec)
        log(
            f"  {key:30s}: {n_gedi:7,d} GEDI -> dropped {n_dropped:5,d} NaN -> {len(df):7,d} clean | "
            f"max band NaN={max(nan_rates.values()):.2f}%"
        )
        dfs.append(df[["tile_key", "region", "tile_id", "lon", "lat", "agbd"] + BASE_FEATURES + NEW_FEATURES])

    full_df = pd.concat(dfs, ignore_index=True)
    total_before = sum(r["gedi_rows_before"] for r in join_stats)
    total_dropped = sum(r["dropped_new_nan"] for r in join_stats)
    log(
        f"TOTAL across 8 tiles: {total_before:,d} GEDI rows -> dropped {total_dropped:,d} "
        f"({total_dropped/total_before*100:.2f}%) -> {len(full_df):,d} clean rows."
    )
    return full_df, join_stats


def make_hgb():
    return HistGradientBoostingRegressor(
        max_iter=250,
        learning_rate=0.05,
        max_leaf_nodes=63,
        min_samples_leaf=20,
        random_state=42,
    )


def make_rf():
    return RandomForestRegressor(
        n_estimators=100,
        min_samples_leaf=5,
        max_features="sqrt",
        n_jobs=-1,
        random_state=42,
    )


def run_ablation(df: pd.DataFrame) -> dict:
    y = df["agbd"].to_numpy(dtype=np.float32)
    groups = df["tile_key"].to_numpy()
    unique_tiles = [f"{r}_{t}" for r, t in TEST_TILES]
    logo = LeaveOneGroupOut()
    folds = list(logo.split(np.zeros((len(y), 1)), y, groups=groups))

    results = {}
    rf_importances_D = None

    for model_name in ("hist_gbr", "rf"):
        log(f"=== Running 8-tile LOTO CV for model: {model_name} ===")
        results[model_name] = {}

        for set_name, cols in FEATURE_SETS.items():
            t0 = time.time()
            X = df[cols].to_numpy(dtype=np.float32)
            oof = np.zeros(len(y), dtype=np.float32)
            imps = np.zeros(len(cols), dtype=np.float64)

            for tr, te in folds:
                m = make_hgb() if model_name == "hist_gbr" else make_rf()
                m.fit(X[tr], y[tr])
                oof[te] = np.clip(m.predict(X[te]), 0, None)
                if model_name == "rf":
                    imps += m.feature_importances_ / len(folds)

            if model_name == "rf" and set_name == "D_plus_both":
                order = np.argsort(imps)[::-1]
                rf_importances_D = [
                    {"feature": cols[i], "importance": round(float(imps[i]), 4)}
                    for i in order
                ]

            per_tile = {}
            obs_means, pred_means = [], []
            for tk in unique_tiles:
                mask = groups == tk
                yt, yp = y[mask], oof[mask]
                obs_m = float(np.mean(yt))
                pred_m = float(np.mean(yp))
                obs_means.append(obs_m)
                pred_means.append(pred_m)
                per_tile[tk] = {
                    "n": int(np.sum(mask)),
                    "obs_mean": round(obs_m, 2),
                    "pred_mean": round(pred_m, 2),
                    "rmse": round(float(root_mean_squared_error(yt, yp)), 2),
                    "r2": round(float(r2_score(yt, yp)), 4),
                    "bias": round(float(np.mean(yp - yt)), 2),
                    "bias_by_bin": compute_bias_by_bin(yt, yp),
                }

            obs_means_arr = np.array(obs_means)
            pred_means_arr = np.array(pred_means)
            tile_mean_rmse = round(float(root_mean_squared_error(obs_means_arr, pred_means_arr)), 2)
            tile_mean_mae = round(float(mean_absolute_error(obs_means_arr, pred_means_arr)), 2)
            tile_mean_bias = round(float(np.mean(pred_means_arr - obs_means_arr)), 2)

            overall = {
                "rmse": round(float(root_mean_squared_error(y, oof)), 2),
                "r2": round(float(r2_score(y, oof)), 4),
                "bias": round(float(np.mean(oof - y)), 2),
                "bias_by_bin": compute_bias_by_bin(y, oof),
                "tile_mean_rmse": tile_mean_rmse,
                "tile_mean_mae": tile_mean_mae,
                "tile_mean_bias": tile_mean_bias,
                "per_tile": per_tile,
            }
            results[model_name][set_name] = overall
            dt = time.time() - t0
            hb = overall["bias_by_bin"]["high"]["bias"]
            log(
                f"  {model_name:8s} | {set_name:14s} ({dt:5.1f}s): RMSE={overall['rmse']:5.2f}, "
                f"R2={overall['r2']:.4f}, bias={overall['bias']:+5.2f}, high_bias={hb:+6.2f}, "
                f"tile_mean_RMSE={tile_mean_rmse:5.2f}"
            )
            del X, oof
            gc.collect()

        # Paired comparison vs A_existing
        base = results[model_name]["A_existing"]
        paired = {}
        for set_name in ("B_plus_palsar", "C_plus_chm", "D_plus_both"):
            cur = results[model_name][set_name]
            deltas = []
            wins = 0
            for tk in unique_tiles:
                d_rmse = cur["per_tile"][tk]["rmse"] - base["per_tile"][tk]["rmse"]
                deltas.append(d_rmse)
                if d_rmse < 0:
                    wins += 1
            rel_rmse_change_pct = (cur["rmse"] - base["rmse"]) / base["rmse"] * 100.0
            base_hb = abs(base["bias_by_bin"]["high"]["bias"])
            cur_hb = abs(cur["bias_by_bin"]["high"]["bias"])
            meets_rule = (
                (-rel_rmse_change_pct >= 8.0)
                and (wins >= 6)
                and (cur_hb <= base_hb)
            )
            paired[set_name] = {
                "rel_rmse_change_pct": round(float(rel_rmse_change_pct), 2),
                "tiles_beating_A": wins,
                "mean_tile_rmse_delta": round(float(np.mean(deltas)), 2),
                "std_tile_rmse_delta": round(float(np.std(deltas, ddof=1)), 2),
                "min_tile_rmse_delta": round(float(np.min(deltas)), 2),
                "max_tile_rmse_delta": round(float(np.max(deltas)), 2),
                "high_bias_A": base["bias_by_bin"]["high"]["bias"],
                "high_bias_cur": cur["bias_by_bin"]["high"]["bias"],
                "high_bias_not_worse": bool(cur_hb <= base_hb),
                "meets_recommendation_rule": bool(meets_rule),
            }
            log(
                f"  PAIRED {model_name:8s} {set_name:14s} vs A: rel_RMSE={rel_rmse_change_pct:+5.2f}%, "
                f"wins={wins}/8, mean_delta={np.mean(deltas):+.2f} ± {np.std(deltas, ddof=1):.2f} | "
                f"MEETS_RULE={meets_rule}"
            )
        results[model_name]["paired_vs_A"] = paired

    return {"models": results, "rf_feature_importances_D": rf_importances_D}


def main():
    t0 = time.time()
    full_df, join_stats = load_and_join_tiles()
    ablation = run_ablation(full_df)

    # Save summary CSV
    csv_rows = []
    for mname in ("hist_gbr", "rf"):
        for sname in FEATURE_SETS.keys():
            ov = ablation["models"][mname][sname]
            p = ablation["models"][mname]["paired_vs_A"].get(sname, {})
            csv_rows.append({
                "model": mname,
                "feature_set": sname,
                "rmse": ov["rmse"],
                "r2": ov["r2"],
                "bias": ov["bias"],
                "low_bias": ov["bias_by_bin"]["low"]["bias"],
                "med_bias": ov["bias_by_bin"]["medium"]["bias"],
                "high_bias": ov["bias_by_bin"]["high"]["bias"],
                "tile_mean_rmse": ov["tile_mean_rmse"],
                "tile_mean_mae": ov["tile_mean_mae"],
                "rel_rmse_change_pct": p.get("rel_rmse_change_pct", 0.0),
                "tiles_beating_A": p.get("tiles_beating_A", ""),
                "mean_tile_rmse_delta": p.get("mean_tile_rmse_delta", ""),
                "std_tile_rmse_delta": p.get("std_tile_rmse_delta", ""),
                "meets_rule": p.get("meets_recommendation_rule", ""),
            })

    csv_path = INDIA_DIR / "outputs" / "new_features_ablation_v8.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
        writer.writeheader()
        writer.writerows(csv_rows)

    json_path = INDIA_DIR / "outputs" / "new_features_ablation_v8.json"
    out = {
        "data_version": "v8",
        "elapsed_sec": round(time.time() - t0, 1),
        "total_clean_rows": int(len(full_df)),
        "circularity_note": (
            "Canopy height maps (ETH Global Canopy Height 2020) are partly derived from GEDI, "
            "so gains against GEDI-based biomass labels overstate real-world improvement."
        ),
        "join_stats": join_stats,
        **ablation,
    }
    json_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"=== DONE in {out['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
