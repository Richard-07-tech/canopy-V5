"""
Canopy India v11 — Does Removing the Relative-Error Filter Fix the Upward Bias?
- LOCAL ONLY (zero Earth Engine calls).
- Saves outputs as _v11; never overwrites earlier files.
- Joins the 8 relaxed GEDI CSVs and 8 old filtered GEDI CSVs to the local 21-feature rasters,
  trains HistGBR under 8-tile LOTO CV on (A) old filtered labels and (B) relaxed labels,
  evaluates both on relaxed and old held-out labels, and predicts full tree-cover tile means
  against GEDI-basic (v10) and ESA CCI (v9).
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
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASETS_DIR = PROJECT_ROOT / "datasets"
INDIA_DIR = PROJECT_ROOT / "india"
V10_CSV = INDIA_DIR / "outputs" / "gap_diagnosis_v10.csv"
V9_CSV = INDIA_DIR / "outputs" / "esa_cci_crosscheck_v9.csv"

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
    raise ValueError("No coordinate columns found")


def sample_features_from_raster(df: pd.DataFrame, feat_tif: Path) -> pd.DataFrame:
    coords = list(zip(df["lon"].to_numpy(dtype=np.float64), df["lat"].to_numpy(dtype=np.float64)))
    with rasterio.open(feat_tif) as src:
        vals = np.array(list(src.sample(coords, indexes=list(range(1, 22)))), dtype=np.float32)
    valid = np.all(np.isfinite(vals), axis=1)
    out = df.loc[valid, ["tile_key", "lon", "lat", "agbd"]].reset_index(drop=True)
    feat_df = pd.DataFrame(vals[valid], columns=FEATURE_COLS)
    return pd.concat([out, feat_df], axis=1)


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    bins = {
        "low": y_true < 50.0,
        "medium": (y_true >= 50.0) & (y_true <= 120.0),
        "high": y_true > 120.0,
    }
    bb = {}
    for k, m in bins.items():
        n = int(np.sum(m))
        bb[k] = {
            "n": n,
            "bias": round(float(np.mean(y_pred[m] - y_true[m])), 2) if n > 0 else None,
            "rmse": round(float(root_mean_squared_error(y_true[m], y_pred[m])), 2) if n > 0 else None,
        }
    return {
        "n": int(len(y_true)),
        "rmse": round(float(root_mean_squared_error(y_true, y_pred)), 2),
        "r2": round(float(r2_score(y_true, y_pred)), 4),
        "bias": round(float(np.mean(y_pred - y_true)), 2),
        "bias_by_bin": bb,
    }


def make_hgb():
    return HistGradientBoostingRegressor(
        max_iter=250,
        learning_rate=0.05,
        max_leaf_nodes=63,
        min_samples_leaf=20,
        random_state=42,
    )


def main() -> None:
    t0 = time.time()

    # Load GEDI-basic (v10) and ESA CCI (v9) reference tile means
    v10_map = {}
    with open(V10_CSV, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            v10_map[(r["region"], r["tile_id"])] = float(r["gedi_basic_mean"]) if r["gedi_basic_mean"] else None
    v9_map = {}
    with open(V9_CSV, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            v9_map[(r["region"], r["tile_id"])] = float(r["ref_mean_agb"])

    log("=== STEP 1: Load & Join Old vs Relaxed GEDI Tables to 21-Feature Rasters ===")
    old_dfs = {}
    rel_dfs = {}
    table_comp = []

    for reg, tid in TEST_TILES:
        key = f"{reg}_{tid}"
        feat_tif = REGION_ROOTS[reg] / "tiles" / "features" / f"{tid}_features.tif"
        old_csv = REGION_ROOTS[reg] / "tiles" / "gedi" / f"{tid}_gedi.csv"
        rel_csv = DATASETS_DIR / f"{key}_gedi_relaxed.csv"

        d_old = pd.read_csv(old_csv)
        if "agbd" not in d_old.columns and "agbd_mean" in d_old.columns:
            d_old = d_old.rename(columns={"agbd_mean": "agbd"})
        d_old = extract_lon_lat(d_old)
        d_old = d_old.dropna(subset=["agbd", "lon", "lat"])
        d_old = d_old[d_old["agbd"] >= 0].drop_duplicates(subset=["lon", "lat", "agbd"]).reset_index(drop=True)
        d_old["tile_key"] = key
        d_old = sample_features_from_raster(d_old, feat_tif)

        d_rel = pd.read_csv(rel_csv)
        if "agbd" not in d_rel.columns and "agbd_mean" in d_rel.columns:
            d_rel = d_rel.rename(columns={"agbd_mean": "agbd"})
        d_rel = extract_lon_lat(d_rel)
        d_rel = d_rel.dropna(subset=["agbd", "lon", "lat"])
        d_rel = d_rel[d_rel["agbd"] >= 0].drop_duplicates(subset=["lon", "lat", "agbd"]).reset_index(drop=True)
        d_rel["tile_key"] = key
        d_rel = sample_features_from_raster(d_rel, feat_tif)

        old_dfs[key] = d_old
        rel_dfs[key] = d_rel

        rec = {
            "tile_key": key,
            "old_rows": len(d_old),
            "relaxed_rows": len(d_rel),
            "row_gain_pct": round((len(d_rel) - len(d_old)) / len(d_old) * 100.0, 1),
            "old_mean_agb": round(float(d_old["agbd"].mean()), 2),
            "relaxed_mean_agb": round(float(d_rel["agbd"].mean()), 2),
            "old_pct_lt50": round(float((d_old["agbd"] < 50).mean() * 100.0), 1),
            "relaxed_pct_lt50": round(float((d_rel["agbd"] < 50).mean() * 100.0), 1),
        }
        table_comp.append(rec)
        log(
            f"  {key:30s}: rows {rec['old_rows']:7,d} -> {rec['relaxed_rows']:7,d} ({rec['row_gain_pct']:+5.1f}%) | "
            f"mean {rec['old_mean_agb']:6.2f} -> {rec['relaxed_mean_agb']:6.2f} | "
            f"<50 Mg/ha {rec['old_pct_lt50']:4.1f}% -> {rec['relaxed_pct_lt50']:4.1f}%"
        )

    log("=== STEP 2 & 3: 8-Tile LOTO HistGBR (A=old vs B=relaxed) & Full Tree-Cover Tile Means ===")
    oof_A_on_rel, oof_B_on_rel, y_rel_all = [], [], []
    oof_A_on_old, oof_B_on_old, y_old_all = [], [], []
    tile_mean_rows = []

    keys = [f"{r}_{t}" for r, t in TEST_TILES]
    for reg, tid in TEST_TILES:
        tk = f"{reg}_{tid}"
        train_keys = [k for k in keys if k != tk]

        tr_old = pd.concat([old_dfs[k] for k in train_keys], ignore_index=True)
        tr_rel = pd.concat([rel_dfs[k] for k in train_keys], ignore_index=True)

        mA = make_hgb().fit(tr_old[FEATURE_COLS].to_numpy(dtype=np.float32), tr_old["agbd"].to_numpy(dtype=np.float32))
        mB = make_hgb().fit(tr_rel[FEATURE_COLS].to_numpy(dtype=np.float32), tr_rel["agbd"].to_numpy(dtype=np.float32))

        # Eval on held-out relaxed labels
        te_rel = rel_dfs[tk]
        Xr = te_rel[FEATURE_COLS].to_numpy(dtype=np.float32)
        yr = te_rel["agbd"].to_numpy(dtype=np.float32)
        pA_r = np.clip(mA.predict(Xr), 0, None)
        pB_r = np.clip(mB.predict(Xr), 0, None)
        oof_A_on_rel.append(pA_r)
        oof_B_on_rel.append(pB_r)
        y_rel_all.append(yr)

        # Eval on held-out old labels
        te_old = old_dfs[tk]
        Xo = te_old[FEATURE_COLS].to_numpy(dtype=np.float32)
        yo = te_old["agbd"].to_numpy(dtype=np.float32)
        pA_o = np.clip(mA.predict(Xo), 0, None)
        pB_o = np.clip(mB.predict(Xo), 0, None)
        oof_A_on_old.append(pA_o)
        oof_B_on_old.append(pB_o)
        y_old_all.append(yo)

        # Predict full WorldCover class 10 (forest == 1) tile mean with held-out models A and B
        feat_tif = REGION_ROOTS[reg] / "tiles" / "features" / f"{tid}_features.tif"
        with rasterio.open(feat_tif) as src:
            arr = src.read().astype(np.float32)
        fmask = arr[21] == 1
        feats = arr[:21, fmask].T
        fin = np.all(np.isfinite(feats), axis=1)
        Xf = feats[fin]
        mean_A = float(np.mean(np.clip(mA.predict(Xf), 0, None)))
        mean_B = float(np.mean(np.clip(mB.predict(Xf), 0, None)))
        del arr, feats, Xf

        gb = v10_map.get((reg, tid))
        esa = v9_map.get((reg, tid))
        closer_B = (abs(mean_B - gb) < abs(mean_A - gb)) if gb is not None else None

        row = {
            "tile_key": tk,
            "region": reg,
            "tile_id": tid,
            "model_A_mean": round(mean_A, 2),
            "model_B_mean": round(mean_B, 2),
            "gedi_basic_mean": gb,
            "esa_mean": esa,
            "A_div_gedi_basic": round(mean_A / gb, 3) if gb else None,
            "B_div_gedi_basic": round(mean_B / gb, 3) if gb else None,
            "A_div_esa": round(mean_A / esa, 3) if esa else None,
            "B_div_esa": round(mean_B / esa, 3) if esa else None,
            "B_closer_to_gedi_basic": closer_B,
        }
        tile_mean_rows.append(row)
        gb_s = f"{gb:6.2f}" if gb is not None else "   N/A"
        esa_s = f"{esa:5.2f}" if esa is not None else "  N/A"
        a_gb_s = f"{row['A_div_gedi_basic']:.2f}" if row["A_div_gedi_basic"] is not None else "N/A"
        b_gb_s = f"{row['B_div_gedi_basic']:.2f}" if row["B_div_gedi_basic"] is not None else "N/A"
        log(
            f"  {tk:30s}: A={mean_A:6.2f} | B={mean_B:6.2f} | GEDI_basic={gb_s} | ESA={esa_s} | "
            f"A/GB={a_gb_s}, B/GB={b_gb_s} | B_closer={closer_B}"
        )
        gc.collect()

    y_rel_cat = np.concatenate(y_rel_all)
    pA_rel_cat = np.concatenate(oof_A_on_rel)
    pB_rel_cat = np.concatenate(oof_B_on_rel)

    y_old_cat = np.concatenate(y_old_all)
    pA_old_cat = np.concatenate(oof_A_on_old)
    pB_old_cat = np.concatenate(oof_B_on_old)

    eval_summary = {
        "on_relaxed_labels": {
            "A_old_trained": compute_metrics(y_rel_cat, pA_rel_cat),
            "B_relaxed_trained": compute_metrics(y_rel_cat, pB_rel_cat),
        },
        "on_old_labels": {
            "A_old_trained": compute_metrics(y_old_cat, pA_old_cat),
            "B_relaxed_trained": compute_metrics(y_old_cat, pB_old_cat),
        },
    }

    log("=== CELL-LEVEL LOTO SUMMARY ===")
    for target_name, res in eval_summary.items():
        for mname, met in res.items():
            bb = met["bias_by_bin"]
            log(
                f"  {target_name:18s} | {mname:18s}: RMSE={met['rmse']:5.2f}, R2={met['r2']:.4f}, "
                f"bias={met['bias']:+6.2f} (low={bb['low']['bias']:+5.1f}, med={bb['medium']['bias']:+5.1f}, high={bb['high']['bias']:+5.1f})"
            )

    # Tile-mean summary & Recommendation rule (over tiles with GEDI-basic available)
    valid_tm = [r for r in tile_mean_rows if r["gedi_basic_mean"] is not None]
    gbs = np.array([r["gedi_basic_mean"] for r in valid_tm], dtype=np.float64)
    mAs = np.array([r["model_A_mean"] for r in valid_tm], dtype=np.float64)
    mBs = np.array([r["model_B_mean"] for r in valid_tm], dtype=np.float64)
    esas = np.array([r["esa_mean"] for r in valid_tm if r["esa_mean"] is not None], dtype=np.float64)

    wins_B = sum(1 for r in valid_tm if r["B_closer_to_gedi_basic"])
    rmse_A_rel = eval_summary["on_relaxed_labels"]["A_old_trained"]["rmse"]
    rmse_B_rel = eval_summary["on_relaxed_labels"]["B_relaxed_trained"]["rmse"]
    recommend = (wins_B >= 6) and (rmse_B_rel <= rmse_A_rel)

    tile_summary = {
        "n_tiles_with_gedi_basic": len(valid_tm),
        "mean_A": round(float(np.mean(mAs)), 2),
        "mean_B": round(float(np.mean(mBs)), 2),
        "mean_gedi_basic": round(float(np.mean(gbs)), 2),
        "mean_esa": round(float(np.mean(esas)), 2),
        "tile_rmse_A_vs_gedi_basic": round(float(root_mean_squared_error(gbs, mAs)), 2),
        "tile_rmse_B_vs_gedi_basic": round(float(root_mean_squared_error(gbs, mBs)), 2),
        "tile_bias_A_vs_gedi_basic": round(float(np.mean(mAs - gbs)), 2),
        "tile_bias_B_vs_gedi_basic": round(float(np.mean(mBs - gbs)), 2),
        "B_closer_tiles": wins_B,
        "B_rmse_on_relaxed_le_A": bool(rmse_B_rel <= rmse_A_rel),
        "RECOMMEND_FULL_REEXPORT": bool(recommend),
    }
    log(
        f"=== TILE MEANS & RULE === B closer in {wins_B}/{len(valid_tm)} tiles | "
        f"Tile RMSE vs GEDI-basic: A={tile_summary['tile_rmse_A_vs_gedi_basic']} -> B={tile_summary['tile_rmse_B_vs_gedi_basic']} | "
        f"Cell RMSE (relaxed): A={rmse_A_rel} -> B={rmse_B_rel} | RECOMMEND={recommend}"
    )

    csv_path = INDIA_DIR / "outputs" / "relaxed_gedi_test_v11.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(tile_mean_rows[0].keys()))
        writer.writeheader()
        writer.writerows(tile_mean_rows)

    json_path = INDIA_DIR / "outputs" / "relaxed_gedi_test_v11.json"
    out = {
        "data_version": "v11",
        "elapsed_sec": round(time.time() - t0, 1),
        "table_comparison": table_comp,
        "cell_level_loto": eval_summary,
        "tile_means": tile_mean_rows,
        "tile_summary_and_rule": tile_summary,
    }
    json_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"=== DONE in {out['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
