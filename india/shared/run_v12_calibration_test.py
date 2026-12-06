"""
Canopy India v12 — Free, Local Tile-Level Calibration Test (Analysis Only).
- LOCAL ONLY (zero Earth Engine calls).
- Evaluates simple calibration models predicting unfiltered GEDI-basic tile mean from
  Canopy v6 tile mean (+ tree_cover_fraction / region) under both LOTO and LORO CV.
- Checks the strict recommendation rule:
    1) LOTO tile-mean RMSE drops >= 25%
    2) No region gets worse by > 5% in LOTO RMSE
    3) Leave-one-region-out (LORO) RMSE also improves
- If met, writes separate calibrated regional mosaics (*_v12_calibrated.tif) without
  touching existing mosaics or switching the API.
- Saves india/outputs/calibration_test_v12.json and .csv.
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
from sklearn.linear_model import LinearRegression
from sklearn.metrics import root_mean_squared_error

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDIA_DIR = PROJECT_ROOT / "india"
V10_CSV = INDIA_DIR / "outputs" / "gap_diagnosis_v10.csv"
V5_REPORT = INDIA_DIR / "v5_validation_report.json"
V6_REPORT = INDIA_DIR / "south_india" / "outputs" / "v6_pipeline_report.json"

REGIONS = [
    "western_ghats",
    "moist_deciduous",
    "dry_deciduous",
    "northern_western_ghats",
    "north_east",
    "himalaya_west",
    "south_india",
]

REGION_MOSAICS = {
    "western_ghats": INDIA_DIR / "outputs" / "western_ghats_biomass_mosaic_v5_india.tif",
    "moist_deciduous": INDIA_DIR / "moist_deciduous" / "outputs" / "moist_deciduous_biomass_mosaic_v5_india.tif",
    "dry_deciduous": INDIA_DIR / "dry_deciduous" / "outputs" / "dry_deciduous_biomass_mosaic_v5_india.tif",
    "northern_western_ghats": INDIA_DIR / "northern_western_ghats" / "outputs" / "northern_western_ghats_biomass_mosaic_v5_india.tif",
    "north_east": INDIA_DIR / "north_east" / "outputs" / "north_east_biomass_mosaic_v5_india.tif",
    "himalaya_west": INDIA_DIR / "himalaya_west" / "outputs" / "himalaya_west_biomass_mosaic_v5_india.tif",
    "south_india": INDIA_DIR / "south_india" / "outputs" / "south_india_biomass_mosaic_v6_india.tif",
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def fit_predict_model(model_name: str, tr: pd.DataFrame, te: pd.DataFrame) -> np.ndarray:
    x_tr = tr["our_mean_agb"].to_numpy(dtype=np.float64)
    y_tr = tr["gedi_basic_mean"].to_numpy(dtype=np.float64)
    tc_tr = tr["tree_cover_fraction"].to_numpy(dtype=np.float64)

    x_te = te["our_mean_agb"].to_numpy(dtype=np.float64)
    tc_te = te["tree_cover_fraction"].to_numpy(dtype=np.float64)

    if model_name == "mult_by_region":
        k_global = float(np.sum(x_tr * y_tr) / np.sum(x_tr * x_tr))
        k_reg = {}
        for reg, grp in tr.groupby("region"):
            xg = grp["our_mean_agb"].to_numpy(dtype=np.float64)
            yg = grp["gedi_basic_mean"].to_numpy(dtype=np.float64)
            k_reg[reg] = float(np.sum(xg * yg) / np.sum(xg * xg))
        ks = np.array([k_reg.get(r, k_global) for r in te["region"]], dtype=np.float64)
        return np.clip(x_te * ks, 0.0, None)

    elif model_name == "loglin_tc_ratio":
        # log(y / x) = a + b * tc
        z_tr = np.log(np.maximum(y_tr, 1e-3) / np.maximum(x_tr, 1e-3))
        lr = LinearRegression().fit(tc_tr.reshape(-1, 1), z_tr)
        z_te = lr.predict(tc_te.reshape(-1, 1))
        return np.clip(x_te * np.exp(z_te), 0.0, None)

    elif model_name == "loglin_our_tc":
        # log(y) = a + b * log(x) + c * tc
        Xtr = np.column_stack([np.log(np.maximum(x_tr, 1e-3)), tc_tr])
        Xte = np.column_stack([np.log(np.maximum(x_te, 1e-3)), tc_te])
        lr = LinearRegression().fit(Xtr, np.log(np.maximum(y_tr, 1e-3)))
        return np.clip(np.exp(lr.predict(Xte)), 0.0, None)

    raise ValueError(model_name)


def eval_preds(df: pd.DataFrame, preds: np.ndarray) -> dict:
    y = df["gedi_basic_mean"].to_numpy(dtype=np.float64)
    overall = {
        "rmse": round(float(root_mean_squared_error(y, preds)), 2),
        "bias": round(float(np.mean(preds - y)), 2),
    }

    by_region = {}
    for reg in REGIONS:
        m = (df["region"] == reg).to_numpy()
        if not np.any(m):
            continue
        n = int(np.sum(m))
        by_region[reg] = {
            "n_tiles": n,
            "low_n": n < 15,
            "rmse": round(float(root_mean_squared_error(y[m], preds[m])), 2),
            "bias": round(float(np.mean(preds[m] - y[m])), 2),
        }

    by_tc = {}
    for label, lo, hi in [("<15%", 0.0, 0.15), ("15-40%", 0.15, 0.40), ("40-70%", 0.40, 0.70), (">70%", 0.70, 1.01)]:
        m = ((df["tree_cover_fraction"] >= lo) & (df["tree_cover_fraction"] < hi)).to_numpy()
        if not np.any(m):
            continue
        by_tc[label] = {
            "n_tiles": int(np.sum(m)),
            "rmse": round(float(root_mean_squared_error(y[m], preds[m])), 2),
            "bias": round(float(np.mean(preds[m] - y[m])), 2),
        }

    return {"overall": overall, "by_region": by_region, "by_tc_bin": by_tc}


def write_calibrated_mosaics(region_factors: dict[str, float]) -> dict[str, str]:
    saved = {}
    for reg, factor in region_factors.items():
        in_tif = REGION_MOSAICS[reg]
        out_tif = in_tif.parent / f"{reg}_biomass_mosaic_v12_calibrated.tif"
        with rasterio.open(in_tif) as src:
            meta = src.meta.copy()
            descs = src.descriptions
            meta.update(compress="lzw")
            with rasterio.open(out_tif, "w", **meta) as dst:
                for _, win in src.block_windows(1):
                    data = src.read(window=win).astype(np.float32)
                    # Scale AGB, carbon, co2e (bands 1-3); scale band 4 (agb_std) if present
                    valid = np.isfinite(data)
                    data[valid] = data[valid] * np.float32(factor)
                    dst.write(data, window=win)
                for bi, d in enumerate(descs, 1):
                    if d:
                        dst.set_band_description(bi, d)
        saved[reg] = str(out_tif)
        log(f"  Wrote calibrated mosaic ({factor:.4f}x) -> {out_tif.name}")
        gc.collect()
    return saved


def main() -> None:
    t0 = time.time()
    df = pd.read_csv(V10_CSV)
    df = df.dropna(subset=["our_mean_agb", "gedi_basic_mean", "tree_cover_fraction"]).reset_index(drop=True)
    log(f"Loaded {len(df)} tiles from {V10_CSV.name}.")

    # Uncalibrated baseline
    base_preds = df["our_mean_agb"].to_numpy(dtype=np.float64)
    base_eval = eval_preds(df, base_preds)
    log(f"BASELINE (uncalibrated): RMSE={base_eval['overall']['rmse']:.2f}, bias={base_eval['overall']['bias']:+.2f}")

    models = ["mult_by_region", "loglin_tc_ratio", "loglin_our_tc"]
    model_results = {}

    for mname in models:
        # LOTO CV
        loto_preds = np.zeros(len(df), dtype=np.float64)
        for i in range(len(df)):
            tr = df.drop(index=i)
            te = df.iloc[[i]]
            loto_preds[i] = fit_predict_model(mname, tr, te)[0]
        loto_eval = eval_preds(df, loto_preds)

        # LORO CV
        loro_preds = np.zeros(len(df), dtype=np.float64)
        for reg in REGIONS:
            m = (df["region"] == reg).to_numpy()
            if not np.any(m):
                continue
            tr = df.loc[~m]
            te = df.loc[m]
            loro_preds[m] = fit_predict_model(mname, tr, te)
        loro_eval = eval_preds(df, loro_preds)

        loto_drop_pct = (base_eval["overall"]["rmse"] - loto_eval["overall"]["rmse"]) / base_eval["overall"]["rmse"] * 100.0
        loro_improves = loro_eval["overall"]["rmse"] < base_eval["overall"]["rmse"]

        worst_reg_change_pct = -999.0
        worst_reg_name = None
        for reg, r_after in loto_eval["by_region"].items():
            r_before = base_eval["by_region"][reg]["rmse"]
            chg_pct = (r_after["rmse"] - r_before) / r_before * 100.0
            if chg_pct > worst_reg_change_pct:
                worst_reg_change_pct = chg_pct
                worst_reg_name = reg

        no_reg_worse_5pct = worst_reg_change_pct <= 5.0
        meets_rule = (loto_drop_pct >= 25.0) and no_reg_worse_5pct and loro_improves

        model_results[mname] = {
            "loto": loto_eval,
            "loro": loro_eval,
            "loto_rmse_drop_pct": round(loto_drop_pct, 2),
            "loro_rmse_before": base_eval["overall"]["rmse"],
            "loro_rmse_after": loro_eval["overall"]["rmse"],
            "loro_improves": bool(loro_improves),
            "worst_region_loto_change_pct": round(worst_reg_change_pct, 2),
            "worst_region_name": worst_reg_name,
            "no_region_worse_by_gt_5pct": bool(no_reg_worse_5pct),
            "meets_recommendation_rule": bool(meets_rule),
        }
        log(
            f"  {mname:16s}: LOTO RMSE={loto_eval['overall']['rmse']:5.2f} ({-loto_drop_pct:+5.1f}%), "
            f"bias={loto_eval['overall']['bias']:+5.2f} | "
            f"LORO RMSE={loro_eval['overall']['rmse']:5.2f} (improves={loro_improves}) | "
            f"worst_reg={worst_reg_name} ({worst_reg_change_pct:+5.1f}%) | MEETS_RULE={meets_rule}"
        )

    # Pick best model that meets rule (or best by LOTO RMSE for carbon impact reporting)
    passing = [m for m in models if model_results[m]["meets_recommendation_rule"]]
    best_model = min(passing, key=lambda m: model_results[m]["loto"]["overall"]["rmse"]) if passing else min(
        models, key=lambda m: model_results[m]["loto"]["overall"]["rmse"]
    )
    recommended = len(passing) > 0

    # Fit best model on all 133 tiles to get implied per-region carbon impact & factors
    full_preds = fit_predict_model(best_model, df, df)
    v5_data = json.loads(V5_REPORT.read_text(encoding="utf-8"))
    v6_data = json.loads(V6_REPORT.read_text(encoding="utf-8"))

    region_carbon_before = {
        reg: float(v5_data["step1_v5_regions"][reg]["total_carbon_mt_c"])
        for reg in REGIONS if reg != "south_india"
    }
    region_carbon_before["south_india"] = float(
        v6_data["step5_mosaic_and_states"]["south_india_india_stats"]["total_carbon_mt_c"]
    )

    carbon_impact = {}
    region_factors = {}
    for reg in REGIONS:
        m = (df["region"] == reg).to_numpy()
        mean_before = float(df.loc[m, "our_mean_agb"].mean())
        mean_after = float(full_preds[m].mean())
        factor = mean_after / mean_before
        region_factors[reg] = round(factor, 4)
        c_before = region_carbon_before[reg]
        c_after = c_before * factor
        carbon_impact[reg] = {
            "factor": round(factor, 4),
            "carbon_before_mt_c": round(c_before, 2),
            "carbon_after_mt_c": round(c_after, 2),
            "carbon_delta_mt_c": round(c_after - c_before, 2),
        }
        log(
            f"  Carbon impact {reg:22s}: factor={factor:.3f}x | "
            f"{c_before:6.1f} -> {c_after:6.1f} Mt C ({c_after - c_before:+6.1f} Mt C)"
        )

    tot_before = sum(v["carbon_before_mt_c"] for v in carbon_impact.values())
    tot_after = sum(v["carbon_after_mt_c"] for v in carbon_impact.values())
    log(f"  TOTAL 7-REGION CARBON: {tot_before:.1f} -> {tot_after:.1f} Mt C ({tot_after - tot_before:+.1f} Mt C)")

    # Write calibrated mosaics ONLY if recommended
    calibrated_mosaics = {}
    if recommended:
        log(f"=== Rule MET by {best_model}! Writing separate *_v12_calibrated.tif regional mosaics (API NOT switched) ===")
        calibrated_mosaics = write_calibrated_mosaics(region_factors)
    else:
        log("=== Rule NOT met by any model; skipping calibrated mosaic generation ===")

    # Save CSV summary
    csv_rows = []
    for mname in models:
        r = model_results[mname]
        csv_rows.append({
            "model": mname,
            "base_rmse": base_eval["overall"]["rmse"],
            "loto_rmse": r["loto"]["overall"]["rmse"],
            "loto_rmse_drop_pct": r["loto_rmse_drop_pct"],
            "loto_bias": r["loto"]["overall"]["bias"],
            "loro_rmse": r["loro"]["overall"]["rmse"],
            "loro_bias": r["loro"]["overall"]["bias"],
            "worst_region": r["worst_region_name"],
            "worst_region_change_pct": r["worst_region_loto_change_pct"],
            "meets_rule": r["meets_recommendation_rule"],
        })
    csv_path = INDIA_DIR / "outputs" / "calibration_test_v12.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
        writer.writeheader()
        writer.writerows(csv_rows)

    json_path = INDIA_DIR / "outputs" / "calibration_test_v12.json"
    out = {
        "data_version": "v12",
        "elapsed_sec": round(time.time() - t0, 1),
        "n_tiles": len(df),
        "baseline_uncalibrated": base_eval,
        "models": model_results,
        "best_model": best_model,
        "recommended": recommended,
        "region_factors_best_model": region_factors,
        "carbon_impact": carbon_impact,
        "total_carbon_before_mt_c": round(tot_before, 2),
        "total_carbon_after_mt_c": round(tot_after, 2),
        "calibrated_mosaics": calibrated_mosaics,
        "note": (
            "Calibration pulls Canopy tile means toward unfiltered GEDI-basic, which still reads "
            "about 1.8x ESA CCI; it addresses only the part of the gap caused by our relative-error filter."
        ),
    }
    json_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log(f"=== DONE in {out['elapsed_sec']}s! Saved {csv_path} and {json_path} ===")


if __name__ == "__main__":
    main()
