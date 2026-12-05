"""
Phase 4: Train one RandomForestRegressor per region with Spatial Block CV (train_region.py).

- Merges all .parquet and .csv GEDI tables in india/<region>/tiles/gedi/.
- Uses 0.25-degree spatial blocks with GroupKFold CV.
- Reports R2, RMSE, Bias per fold and overall + predict-the-mean baseline.
- Reports bias separately for Low (<50), Medium (50-120), and High (>120 Mg/ha) biomass cells.
- Saves india/<region>/models/<region>_v1.joblib with model + feature_names + cv_metrics.
"""

import argparse
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

from region_config import get_region

BLOCK_DEG = 0.25
NON_FEATURE_COLS = {"lon", "lat", "agbd_mean", "n_shots", "forest", "block_id", "system:index", ".geo"}


def load_tables(gedi_dir):
    files = sorted(list(gedi_dir.glob("*.parquet")) + list(gedi_dir.glob("*.csv")))
    if not files:
        raise FileNotFoundError(f"No GEDI tables found in {gedi_dir}")
    dfs = [pd.read_parquet(f) if f.suffix == ".parquet" else pd.read_csv(f) for f in files]
    merged = pd.concat(dfs, ignore_index=True).drop_duplicates(subset=["lon", "lat"]).reset_index(drop=True)
    return merged


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True, choices=["moist_deciduous", "dry_deciduous"])
    args = parser.parse_args()

    cfg = get_region(args.region)
    gedi_dir = cfg["root_dir"] / "tiles" / "gedi"
    model_path = cfg["root_dir"] / "models" / f"{cfg['name']}_v1.joblib"

    df = load_tables(gedi_dir)
    feature_cols = [c for c in df.columns if c not in NON_FEATURE_COLS]
    df = df.dropna(subset=["lon", "lat", "agbd_mean"] + feature_cols).reset_index(drop=True)

    bx = np.floor(df["lon"] / BLOCK_DEG).astype(int)
    by = np.floor(df["lat"] / BLOCK_DEG).astype(int)
    df["block_id"] = bx.astype(str) + "_" + by.astype(str)

    n_blocks = df["block_id"].nunique()
    n_splits = min(5, n_blocks)
    if n_splits < 2:
        raise RuntimeError(f"Need at least 2 spatial blocks, found {n_blocks}.")

    X = df[feature_cols].to_numpy(dtype=np.float32)
    y = df["agbd_mean"].to_numpy(dtype=np.float32)
    groups = df["block_id"].to_numpy()

    gkf = GroupKFold(n_splits=n_splits)
    oof_pred = np.zeros_like(y, dtype=np.float64)
    oof_base = np.zeros_like(y, dtype=np.float64)

    print(f"\n=== Phase 4: {cfg['label']} ===")
    print(f"Samples: {len(df):,} | Spatial blocks (0.25°): {n_blocks} | Features: {len(feature_cols)}")
    print(f"{'Fold':<6} {'N':<6} {'R2':>8} {'RMSE':>9} {'Bias':>9} | {'Base R2':>8} {'Base RMSE':>10}")
    print("-" * 68)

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
            f"{fold:<6} {len(te):<6} {r2_score(y[te], pred):>8.4f} "
            f"{root_mean_squared_error(y[te], pred):>9.2f} {np.mean(pred - y[te]):>+9.2f} | "
            f"{r2_score(y[te], base):>8.4f} {root_mean_squared_error(y[te], base):>10.2f}"
        )

    ov_r2 = r2_score(y, oof_pred)
    ov_rmse = root_mean_squared_error(y, oof_pred)
    ov_bias = float(np.mean(oof_pred - y))
    b_r2 = r2_score(y, oof_base)
    b_rmse = root_mean_squared_error(y, oof_base)
    print("-" * 68)
    print(f"{'ALL':<6} {len(y):<6} {ov_r2:>8.4f} {ov_rmse:>9.2f} {ov_bias:>+9.2f} | {b_r2:>8.4f} {b_rmse:>10.2f}")

    # Bias by biomass tier (Low / Medium / High)
    print("\nBias by biomass tier (predicted - actual, Mg/ha):")
    tier_metrics = {}
    for label, mask in [
        ("Low (<50)", y < 50),
        ("Medium (50-120)", (y >= 50) & (y <= 120)),
        ("High (>120)", y > 120),
    ]:
        n_t = int(np.sum(mask))
        if n_t > 0:
            t_bias = float(np.mean(oof_pred[mask] - y[mask]))
            t_rmse = float(root_mean_squared_error(y[mask], oof_pred[mask]))
            tier_metrics[label] = {"n": n_t, "bias": t_bias, "rmse": t_rmse}
            print(f"  {label:<16s}: n={n_t:<4d} | bias={t_bias:>+7.2f} Mg/ha | RMSE={t_rmse:>6.2f} Mg/ha")
        else:
            print(f"  {label:<16s}: n=0")

    # Fit final model on all data
    final_model = RandomForestRegressor(
        n_estimators=250, min_samples_leaf=3, max_features="sqrt", random_state=42, n_jobs=-1
    )
    final_model.fit(X, y)

    imps = sorted(zip(feature_cols, final_model.feature_importances_), key=lambda x: x[1], reverse=True)
    print("\nTop 8 feature importances:")
    for rank, (name, imp) in enumerate(imps[:8], start=1):
        print(f"  {rank}. {name:<16s} {imp:.4f}")

    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "region": cfg["name"],
            "model": final_model,
            "feature_names": feature_cols,
            "cv_metrics": {
                "r2": float(ov_r2),
                "rmse_mg_ha": float(ov_rmse),
                "bias_mg_ha": float(ov_bias),
                "baseline_r2": float(b_r2),
                "baseline_rmse_mg_ha": float(b_rmse),
                "tiers": tier_metrics,
                "n_samples": int(len(df)),
                "n_blocks": int(n_blocks),
            },
        },
        model_path,
    )
    print(f"Saved: {model_path}")


if __name__ == "__main__":
    main()
