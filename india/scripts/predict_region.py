"""
Phase 5: Predict biomass, carbon, and CO2e tile by tile, then mosaic (predict_region.py).

- Reads each feature GeoTIFF in india/tiles/features/ one at a time (low RAM).
- Predicts AGB (Mg/ha) only where forest == 1 (else NaN).
- Computes:
    Band 1: agb_mg_ha   (Aboveground Biomass, Mg/ha)
    Band 2: carbon_t_ha (AGB * 0.47, t C/ha)
    Band 3: co2e_t_ha   (Carbon * 3.67, t CO2e/ha)
- Writes per-tile 3-band GeoTIFFs to india/outputs/, mosaics them into
  india/outputs/western_ghats_biomass_mosaic.tif, saves a PNG preview, and
  compares the regional mean with the Nilgiri prototype (~59 Mg/ha).
"""

from pathlib import Path
import joblib
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.merge import merge

ROOT_DIR = Path(__file__).resolve().parent.parent
FEATURES_DIR = ROOT_DIR / "tiles" / "features"
OUTPUTS_DIR = ROOT_DIR / "outputs"
MODEL_PATH = ROOT_DIR / "models" / "western_ghats_v1.joblib"

# Exact band order produced by Phase 1 features.py
PHASE1_BANDS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH",
    "elevation", "slope", "aspect",
    "rain_annual_mm", "temp_mean_c",
    "forest",
]

OLD_NILGIRI_MEAN_AGB = 59.07


def predict_tile(tif_path, model, feature_names, out_path):
    """Predict AGB, carbon, and CO2e for one feature GeoTIFF."""
    with rasterio.open(tif_path) as src:
        band_descs = list(src.descriptions)
        if all(band_descs):
            band_names = band_descs
        elif src.count == len(PHASE1_BANDS):
            band_names = PHASE1_BANDS
        else:
            raise ValueError(
                f"{tif_path.name} has {src.count} bands without descriptions; expected {len(PHASE1_BANDS)}."
            )

        name_to_idx = {name: i for i, name in enumerate(band_names)}
        data = src.read().astype(np.float32)  # shape: (bands, H, W)
        h, w = src.height, src.width

        forest_band = data[name_to_idx["forest"]]
        feat_stack = np.stack([data[name_to_idx[f]] for f in feature_names], axis=-1)  # (H, W, F)

        valid = (forest_band >= 0.5) & np.all(np.isfinite(feat_stack), axis=-1)

        agb = np.full((h, w), np.nan, dtype=np.float32)
        if np.any(valid):
            X_valid = feat_stack[valid]
            agb[valid] = model.predict(X_valid).astype(np.float32)

        carbon = agb * np.float32(0.47)
        co2e = carbon * np.float32(3.67)

        profile = src.profile.copy()
        profile.update(
            count=3,
            dtype="float32",
            nodata=np.nan,
            compress="deflate",
        )

        with rasterio.open(out_path, "w", **profile) as dst:
            dst.write(agb, 1)
            dst.write(carbon, 2)
            dst.write(co2e, 3)
            dst.set_band_description(1, "agb_mg_ha")
            dst.set_band_description(2, "carbon_t_ha")
            dst.set_band_description(3, "co2e_t_ha")

    n_forest = int(np.sum(valid))
    mean_agb = float(np.nanmean(agb)) if n_forest else float("nan")
    print(f"  Predicted {tif_path.name} -> {out_path.name} ({n_forest:,} forest px, mean AGB {mean_agb:.2f} Mg/ha)")
    return out_path


def main():
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"Model not found at {MODEL_PATH}. Run train_region.py first.")

    bundle = joblib.load(MODEL_PATH)
    model = bundle["model"]
    feature_names = bundle["feature_names"]

    tif_files = sorted(FEATURES_DIR.glob("*.tif"))
    if not tif_files:
        raise FileNotFoundError(f"No feature GeoTIFFs found in {FEATURES_DIR}")

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    pred_files = []
    print(f"Predicting {len(tif_files)} feature tile(s)...")
    for tif in tif_files:
        out_name = tif.stem.replace("_features", "") + "_pred.tif"
        out_path = OUTPUTS_DIR / out_name
        pred_files.append(predict_tile(tif, model, feature_names, out_path))

    # Mosaic all predicted tiles into one region raster
    mosaic_path = OUTPUTS_DIR / "western_ghats_biomass_mosaic.tif"
    srcs = [rasterio.open(p) for p in pred_files]
    try:
        mosaic, out_transform = merge(srcs, nodata=np.nan)
        meta = srcs[0].meta.copy()
        meta.update(
            height=mosaic.shape[1],
            width=mosaic.shape[2],
            transform=out_transform,
            compress="deflate",
            nodata=np.nan,
        )
        with rasterio.open(mosaic_path, "w", **meta) as dst:
            dst.write(mosaic)
            dst.set_band_description(1, "agb_mg_ha")
            dst.set_band_description(2, "carbon_t_ha")
            dst.set_band_description(3, "co2e_t_ha")
    finally:
        for s in srcs:
            s.close()

    agb_band = mosaic[0]
    valid_vals = agb_band[np.isfinite(agb_band)]
    if valid_vals.size == 0:
        print("Warning: no valid forest pixels in mosaic.")
        return

    agb_min = float(np.min(valid_vals))
    agb_mean = float(np.mean(valid_vals))
    agb_max = float(np.max(valid_vals))
    diff_pct = ((agb_mean - OLD_NILGIRI_MEAN_AGB) / OLD_NILGIRI_MEAN_AGB) * 100.0

    print(f"\nSaved mosaic: {mosaic_path}")
    print(f"Valid forest pixels: {valid_vals.size:,}")
    print(f"AGB (Mg/ha) -> min: {agb_min:.2f} | mean: {agb_mean:.2f} | max: {agb_max:.2f}")
    print(f"Carbon mean : {agb_mean * 0.47:.2f} t/ha | CO2e mean: {agb_mean * 0.47 * 3.67:.2f} t/ha")
    print(
        f"Sanity check vs old Nilgiri prototype (~{OLD_NILGIRI_MEAN_AGB:.2f} Mg/ha): "
        f"{agb_mean:.2f} Mg/ha ({diff_pct:+.1f}%)"
    )

    # Quick PNG preview
    preview_path = OUTPUTS_DIR / "western_ghats_preview.png"
    fig, ax = plt.subplots(figsize=(8, 7), dpi=150)
    im = ax.imshow(agb_band, cmap="YlGn", vmin=0, vmax=max(150.0, np.percentile(valid_vals, 98)))
    ax.set_title(f"Western Ghats Predicted AGB (mean {agb_mean:.1f} Mg/ha)")
    ax.axis("off")
    cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
    cbar.set_label("Aboveground Biomass (Mg/ha)")
    fig.tight_layout()
    fig.savefig(preview_path, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved preview PNG: {preview_path}")


if __name__ == "__main__":
    main()
