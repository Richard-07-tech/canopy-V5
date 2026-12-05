"""
Phase 2: Build the 250 m GEDI training table for one region's test tile,
and report the % of GEDI shots removed by each quality/terrain/forest filter.
"""

import argparse
import ee

from feature_stack import init_ee, SCALE_M
from gedi_filters import (
    MAX_REL_ERROR,
    MAX_SLOPE_DEG,
    build_gedi_samples,
    download_table_csv,
)
from region_config import get_region


def compute_filter_breakdown(tile_geom, start, end):
    """Count how many 25 m GEDI shots survive each sequential filter on a tile."""
    dem = ee.Image("NASA/NASADEM_HGT/001").select("elevation")
    slope = ee.Terrain.slope(dem)
    forest = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(10)

    gedi_col = (
        ee.ImageCollection("LARSE/GEDI/GEDI04_A_002_MONTHLY")
        .filterBounds(tile_geom)
        .filterDate(start, end)
    )

    def stage_flags(img):
        agbd = img.select("agbd")
        agbd_se = img.select("agbd_se")
        rel_err = agbd_se.divide(agbd.max(1e-6))

        s0 = agbd.gt(0)
        s1 = s0.And(img.select("l4_quality_flag").eq(1))
        s2 = s1.And(img.select("degrade_flag").eq(0))
        s3 = s2.And(agbd.lte(600)).And(rel_err.lte(MAX_REL_ERROR))
        s4 = s3.And(slope.lte(MAX_SLOPE_DEG))
        s5 = s4.And(forest.eq(1))

        return ee.Image.cat([
            s0.selfMask().rename("raw_gt0"),
            s1.selfMask().rename("quality_ok"),
            s2.selfMask().rename("degrade_ok"),
            s3.selfMask().rename("rel_err_ok"),
            s4.selfMask().rename("slope_ok"),
            s5.selfMask().rename("forest_ok"),
        ])

    counts = (
        gedi_col.map(stage_flags)
        .count()
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=tile_geom,
            scale=SCALE_M,
            crs="EPSG:4326",
            maxPixels=1e8,
            bestEffort=True,
        )
        .getInfo()
    )
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True, choices=["moist_deciduous", "dry_deciduous"])
    parser.add_argument("--max-samples", type=int, default=3000)
    args = parser.parse_args()

    init_ee()
    cfg = get_region(args.region)
    tile_id = cfg["test_tile_id"]
    tile_geom = ee.Geometry.Rectangle(cfg["test_tile_bounds"])

    print(f"\n=== Phase 2: {cfg['label']} (test tile {tile_id}) ===", flush=True)

    # 1. Filter breakdown
    c = compute_filter_breakdown(tile_geom, cfg["start"], cfg["end"])
    raw = max(c.get("raw_gt0", 0), 1)
    steps = [
        ("l4_quality_flag == 1", "raw_gt0", "quality_ok"),
        ("degrade_flag == 0", "quality_ok", "degrade_ok"),
        (f"agbd_se/agbd <= {MAX_REL_ERROR}", "degrade_ok", "rel_err_ok"),
        (f"slope <= {MAX_SLOPE_DEG} deg", "rel_err_ok", "slope_ok"),
        ("WorldCover forest == 10", "slope_ok", "forest_ok"),
    ]
    print("GEDI shot filter breakdown (relative to raw agbd > 0):")
    for label, prev_k, cur_k in steps:
        dropped = max(0, c.get(prev_k, 0) - c.get(cur_k, 0))
        pct = (dropped / raw) * 100.0
        print(f"  Removed by {label:<24s}: {pct:5.1f}%")
    kept_pct = (c.get("forest_ok", 0) / raw) * 100.0
    print(f"  Retained after all filters        : {kept_pct:5.1f}%")

    # 2. Sample 250 m cells
    fc = build_gedi_samples(tile_geom, start=cfg["start"], end=cfg["end"], max_samples=args.max_samples)
    df = download_table_csv(fc)

    out_dir = cfg["root_dir"] / "tiles" / "gedi"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{tile_id}.parquet"
    df.to_parquet(out_path, index=False)

    print(f"\nSaved: {out_path}")
    print(f"Row count: {len(df):,}")
    if len(df) < 500:
        print(f"WARNING: Only {len(df)} rows (< 500) on {tile_id} — you will want multiple tiles for training!")
    if len(df) > 0:
        print(
            f"AGBD (Mg/ha) -> min: {df['agbd_mean'].min():.2f} | "
            f"median: {df['agbd_mean'].median():.2f} | "
            f"mean: {df['agbd_mean'].mean():.2f} | "
            f"max: {df['agbd_mean'].max():.2f} | "
            f"mean shots/cell: {df['n_shots'].mean():.2f}"
        )


if __name__ == "__main__":
    main()
