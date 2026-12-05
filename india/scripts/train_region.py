"""
Phase 4: Train regional Random Forest biomass model with Spatial Block CV (train_region.py).

- Merges all .parquet and .csv GEDI tables in india/tiles/gedi/.
- Assigns each sample to a 0.25-degree spatial block (~28 km) and runs GroupKFold CV
  (so nearby pixels never leak between train and test folds).
- Reports R2, RMSE, and Bias per fold and overall, plus a simple mean-prediction baseline.
- Prints feature importances and saves india/models/western_ghats_v1.joblib.
"""

from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

ROOT_DIR = Path(__file__).resolve().parent.parent
GEDI_DIR = ROOT_DIR / "tiles" / "gedi"
MODEL_PATH = ROOT_DIR / "models" / "western_ghats_v1.joblib"

BLOCK_DEG = 0.25
NON_FEATURE_COLS = {"lon", "lat", "agbd_mean", "n_shots", "forest", "block_id", "system:index", ".geo"}


def load_all_gedi_tables():
    """Merge all parquet and CSV files in india/tiles/gedi/."""
    files = sorted(list(GEDI_DIR.glob("*.parquet")) + list(GEDI_DIR.glob("*.csv")))
    if not files:
        raise FileNotFoundError(f"No .parquet or .csv files found in {GEDI_DIR}")

    dfs = []
    for fp in files:
        df = pd.read_parquet(fp) if fp.suffix == ".parquet" else pd.read_csv(fp)
        dfs.append(df)
        print(f"Loaded {fp.name}: {len(df):,} rows")

    merged = pd.concat(dfs, ignore_index=True)
    # Drop duplicate coordinates if both .csv and .parquet exist for the same tile
    merged = merged.drop_duplicates(subset=["lon", "lat"]).reset_index(drop=True)
    return merged


def assign_spatial_blocks(df, block_deg=BLOCK_DEG):
    """Assign each (lon, lat) point to a ~0.25-degree spatial block ID."""
    bx = np.floor(df["lon"] / block_deg).astype(int)
    by = np.floor(df["lat"] / block_deg).astype(int)
    return bx.astype(str) + "_" + by.astype(str)


def main():
    df = load_all_gedi_tables()

    # Keep only valid rows with finite target and features
    feature_cols = [c for c in df.columns if c not in NON_FEATURE_COLS]
    df = df.dropna(subset=["lon", "lat", "agbd_mean"] + feature_cols).reset_index(drop=True)
    df["block_id"] = assign_spatial_blocks(df)

    n_blocks = df["block_id"].nunique()
    n_splits = min(5, n_blocks)
    if n_splits < 2:
        raise RuntimeError(f"Need at least 2 spatial blocks for GroupKFold, found {n_blocks}.")

    print(f"\nMerged training rows : {len(df):,}")
    print(f"Spatial blocks (0.25°): {n_blocks} ({n_splits}-fold GroupKFold)")
    print(f"Feature count        : {len(feature_cols)}")

    X = df[feature_cols].to_numpy(dtype=np.float32)
    y = df["agbd_mean"].to_numpy(dtype=np.float32)
    groups = df["block_id"].to_numpy()

    gkf = GroupKFold(n_splits=n_splits)
    oof_preds = np.zeros_like(y, dtype=np.float64)
    oof_base = np.zeros_like(y, dtype=np.float64)

    print("\n--- Spatial Block Cross-Validation ---")
    print(f"{'Fold':<6} {'N_test':<8} {'R2':>8} {'RMSE':>10} {'Bias':>10} | {'Base R2':>8} {'Base RMSE':>10}")
    print("-" * 72)

    for fold, (tr_idx, te_idx) in enumerate(gkf.split(X, y, groups), start=1):
        rf = RandomForestRegressor(
            n_estimators=200,
            min_samples_leaf=3,
            max_features="sqrt",
            random_state=42 + fold,
            n_jobs=-1,
        )
        rf.fit(X[tr_idx], y[tr_idx])
        pred = rf.predict(X[te_idx])
        base = np.full(len(te_idx), y[tr_idx].mean())

        oof_preds[te_idx] = pred
        oof_base[te_idx] = base

        r2 = r2_score(y[te_idx], pred)
        rmse = root_mean_squared_error(y[te_idx], pred)
        bias = float(np.mean(pred - y[te_idx]))

        b_r2 = r2_score(y[te_idx], base)
        b_rmse = root_mean_squared_error(y[te_idx], base)
        print(f"{fold:<6} {len(te_idx):<8} {r2:>8.4f} {rmse:>10.2f} {bias:>+10.2f} | {b_r2:>8.4f} {b_rmse:>10.2f}")

    overall_r2 = r2_score(y, oof_preds)
    overall_rmse = root_mean_squared_error(y, oof_preds)
    overall_bias = float(np.mean(oof_preds - y))
    base_r2 = r2_score(y, oof_base)
    base_rmse = root_mean_squared_error(y, oof_base)

    print("-" * 72)
    print(
        f"{'ALL':<6} {len(y):<8} {overall_r2:>8.4f} {overall_rmse:>10.2f} {overall_bias:>+10.2f} "
        f"| {base_r2:>8.4f} {base_rmse:>10.2f}"
    )

    # Fit final model on all training samples
    final_model = RandomForestRegressor(
        n_estimators=250,
        min_samples_leaf=3,
        max_features="sqrt",
        random_state=42,
        n_jobs=-1,
    )
    final_model.fit(X, y)

    # Feature importances
    importances = sorted(
        zip(feature_cols, final_model.feature_importances_),
        key=lambda x: x[1],
        reverse=True,
    )
    print("\nTop feature importances:")
    for rank, (name, imp) in enumerate(importances[:12], start=1):
        bar = "#" * int(imp * 60)
        print(f"  {rank:2d}. {name:<18s} {imp:.4f}  {bar}")

    # Save bundle (model + feature names + CV summary)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        "region": "western_ghats",
        "model": final_model,
        "feature_names": feature_cols,
        "cv_metrics": {
            "r2": float(overall_r2),
            "rmse_mg_ha": float(overall_rmse),
            "bias_mg_ha": float(overall_bias),
            "baseline_r2": float(base_r2),
            "baseline_rmse_mg_ha": float(base_rmse),
            "n_samples": int(len(df)),
            "n_blocks": int(n_blocks),
        },
    }
    joblib.dump(bundle, MODEL_PATH)
    print(f"\nSaved model bundle to: {MODEL_PATH}")


if __name__ == "__main__":
    main()
