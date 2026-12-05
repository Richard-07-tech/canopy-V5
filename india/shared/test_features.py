"""
Phase 1: Test the shared 22-band feature stack on one 1-degree tile per region.

Checks:
- Band list matches Western Ghats exactly (22 bands, exact names & order)
- Sampled values at a real forest point (forest == 1): NDVI, temp (°C), rain (mm/yr)
- WorldCover v200 land cover fractions on the test tile:
    class 10 (Tree cover), class 20 (Shrubland), class 30 (Grassland), class 40 (Cropland)
"""

import argparse
import ee

from feature_stack import build_feature_stack, init_ee, SCALE_M
from region_config import get_region

EXPECTED_WG_BANDS = [
    "s2_dry_B2", "s2_dry_B3", "s2_dry_B4", "s2_dry_B8", "s2_dry_B11", "s2_dry_B12", "s2_dry_NDVI",
    "s2_mon_B2", "s2_mon_B3", "s2_mon_B4", "s2_mon_B8", "s2_mon_B11", "s2_mon_B12", "s2_mon_NDVI",
    "s1_VV", "s1_VH", "elevation", "slope", "aspect", "rain_annual_mm", "temp_mean_c", "forest",
]


def run_region_check(region_name: str):
    cfg = get_region(region_name)
    tile_id = cfg["test_tile_id"]
    tile_geom = ee.Geometry.Rectangle(cfg["test_tile_bounds"])

    print(f"\n=== Phase 1: {cfg['label']} (test tile {tile_id}) ===", flush=True)
    stack = build_feature_stack(region=tile_geom, start=cfg["start"], end=cfg["end"])

    bands = stack.bandNames().getInfo()
    matches_wg = bands == EXPECTED_WG_BANDS
    print(f"Bands ({len(bands)}): matches Western Ghats exactly = {matches_wg}")
    if not matches_wg:
        print("  ACTUAL  :", bands)
        print("  EXPECTED:", EXPECTED_WG_BANDS)

    # WorldCover v200 class fractions at 250 m across the 1-degree test tile
    wc = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")
    fracs = (
        ee.Image.cat([
            wc.eq(10).rename("tree_10"),
            wc.eq(20).rename("shrub_20"),
            wc.eq(30).rename("grass_30"),
            wc.eq(40).rename("crop_40"),
        ])
        .reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=tile_geom,
            scale=SCALE_M,
            crs="EPSG:4326",
            maxPixels=1e8,
            bestEffort=True,
        )
        .getInfo()
    )
    print(f"WorldCover fractions on {tile_id}:")
    print(f"  Tree cover (class 10) : {fracs.get('tree_10', 0) * 100:5.1f}%")
    print(f"  Shrubland  (class 20) : {fracs.get('shrub_20', 0) * 100:5.1f}%")
    print(f"  Grassland  (class 30) : {fracs.get('grass_30', 0) * 100:5.1f}%")
    print(f"  Cropland   (class 40) : {fracs.get('crop_40', 0) * 100:5.1f}%")

    # Sample 1 real forest pixel (forest == 1) inside the test tile
    forest_only = stack.addBands(ee.Image.pixelLonLat()).updateMask(stack.select("forest").eq(1))
    pt_fc = forest_only.sample(
        region=tile_geom,
        scale=SCALE_M,
        numPixels=30,
        seed=42,
        geometries=False,
        dropNulls=True,
        tileScale=4,
    )
    pt = pt_fc.first().toDictionary().getInfo()
    print(f"\nSample forest point ({pt.get('longitude', 0):.4f}, {pt.get('latitude', 0):.4f}):")
    for b in bands:
        val = pt.get(b)
        print(f"  {b:<16s}: {val:.4f}" if isinstance(val, (int, float)) else f"  {b:<16s}: {val}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True, choices=["moist_deciduous", "dry_deciduous"])
    args = parser.parse_args()
    init_ee()
    run_region_check(args.region)


if __name__ == "__main__":
    main()
