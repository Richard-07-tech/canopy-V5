"""
Phase 5: Tile-by-tile prediction, mosaic, and PNG preview for any region (predict_region.py).
"""

import argparse
import joblib
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.merge import merge

from region_config import get_region

PHASE1_BANDS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH", "elevation", "slope", "aspect", "rain_annual_mm", "temp_mean_c", "forest",
]


def predict_tile(tif_path, model, feature_names, out_path):
    with rasterio.open(tif_path) as src:
        descs = list(src.descriptions)
        band_names = descs if all(descs) else PHASE1_BANDS
        idx = {name: i for i, name in enumerate(band_names)}
        data = src.read().astype(np.float32)
        h, w = src.height, src.width

        forest = data[idx["forest"]]
        feats = np.stack([data[idx[f]] for f in feature_names], axis=-1)
        valid = (forest >= 0.5) & np.all(np.isfinite(feats), axis=-1)

        agb = np.full((h, w), np.nan, dtype=np.float32)
        if np.any(valid):
            agb[valid] = model.predict(feats[valid]).astype(np.float32)

        carbon = agb * np.float32(0.47)
        co2e = carbon * np.float32(3.67)

        profile = src.profile.copy()
        profile.update(count=3, dtype="float32", nodata=np.nan, compress="deflate")
        with rasterio.open(out_path, "w", **profile) as dst:
            dst.write(agb, 1)
            dst.write(carbon, 2)
            dst.write(co2e, 3)
            dst.set_band_description(1, "agb_mg_ha")
            dst.set_band_description(2, "carbon_t_ha")
            dst.set_band_description(3, "co2e_t_ha")
    return out_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True, choices=["moist_deciduous", "dry_deciduous"])
    args = parser.parse_args()

    cfg = get_region(args.region)
    feat_dir = cfg["root_dir"] / "tiles" / "features"
    out_dir = cfg["root_dir"] / "outputs"
    model_path = cfg["root_dir"] / "models" / f"{cfg['name']}_v1.joblib"

    bundle = joblib.load(model_path)
    model, feature_names = bundle["model"], bundle["feature_names"]
    tifs = sorted(feat_dir.glob("*.tif"))
    if not tifs:
        raise FileNotFoundError(f"No feature GeoTIFFs in {feat_dir}")

    out_dir.mkdir(parents=True, exist_ok=True)
    pred_files = []
    for tif in tifs:
        out_path = out_dir / (tif.stem.replace("_features", "") + "_pred.tif")
        pred_files.append(predict_tile(tif, model, feature_names, out_path))

    mosaic_path = out_dir / f"{cfg['name']}_biomass_mosaic.tif"
    srcs = [rasterio.open(p) for p in pred_files]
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

    agb = mosaic[0]
    vals = agb[np.isfinite(agb)]
    agb_min, agb_mean, agb_max = float(np.min(vals)), float(np.mean(vals)), float(np.max(vals))
    print(f"\n=== Phase 5: {cfg['label']} ===")
    print(f"Forest pixels: {vals.size:,} | AGB min/mean/max: {agb_min:.2f} / {agb_mean:.2f} / {agb_max:.2f} Mg/ha")
    print(f"Carbon mean: {agb_mean * 0.47:.2f} t/ha | CO2e mean: {agb_mean * 0.47 * 3.67:.2f} t/ha")

    preview_path = out_dir / f"{cfg['name']}_preview.png"
    fig, ax = plt.subplots(figsize=(7, 6), dpi=150)
    im = ax.imshow(agb, cmap="YlGn", vmin=0, vmax=max(120.0, np.percentile(vals, 98)))
    ax.set_title(f"{cfg['label']} — Mean AGB {agb_mean:.1f} Mg/ha")
    ax.axis("off")
    cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
    cbar.set_label("Aboveground Biomass (Mg/ha)")
    fig.tight_layout()
    fig.savefig(preview_path, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved mosaic: {mosaic_path}")
    print(f"Saved preview: {preview_path}")


if __name__ == "__main__":
    main()
