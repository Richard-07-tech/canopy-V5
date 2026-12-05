"""
Phase 2: Build the 250 m GEDI training table for a tile (gedi_samples.py).

Steps:
1. Filter LARSE/GEDI/GEDI04_A_002_MONTHLY to good shots:
   - l4_quality_flag == 1 (GEDI L4A quality pass)
   - degrade_flag == 0    (no orbit/pointing degradation)
   - agbd > 0 and agbd <= 600 Mg/ha
   - agbd_se / agbd <= 0.5 (drop shots with >50% relative standard error)
   - slope <= 30 deg      (steep slopes distort LiDAR waveforms)
   - forest == 1          (ESA WorldCover v200 class 10)
2. Aggregate 25 m GEDI footprints to 250 m cells (EPSG:4326):
   - shot-weighted mean AGBD (agbd_mean)
   - total shot count (n_shots), requiring n_shots >= 3 per 250 m cell
3. Sample the Phase 1 feature stack at every valid 250 m cell.
4. Sanity check: run on tile N11_E76 (Nilgiri) and save india/tiles/gedi/N11_E76.parquet.
"""

from pathlib import Path
import io
import urllib.request
import ee
import pandas as pd

from features import (
    DEFAULT_START,
    DEFAULT_END,
    SCALE_M,
    build_feature_stack,
    init_ee,
)

# Relative error threshold: 0.5 means standard error <= 50% of predicted AGBD.
# Tight enough to remove noisy footprints, loose enough to retain dense forest shots.
MAX_REL_ERROR = 0.5
MAX_SLOPE_DEG = 30.0
MIN_SHOTS_PER_CELL = 3


def build_gedi_samples(tile_geom, start=DEFAULT_START, end=DEFAULT_END, max_samples=None):
    """
    Build an ee.FeatureCollection of 250 m training samples for one tile.
    Columns: lon, lat, agbd_mean, n_shots, plus all Phase 1 feature bands.
    If max_samples is set, randomly samples up to that many valid 250 m cells
    (fast and EECU-friendly for quick checks). Leave None for full batch export.
    """
    # Terrain slope and WorldCover forest mask for shot-level filtering
    dem = ee.Image("NASA/NASADEM_HGT/001").select("elevation")
    slope = ee.Terrain.slope(dem)
    forest = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(10)

    gedi_col = (
        ee.ImageCollection("LARSE/GEDI/GEDI04_A_002_MONTHLY")
        .filterBounds(tile_geom)
        .filterDate(start, end)
    )

    def mask_good_shots(img):
        agbd = img.select("agbd")
        agbd_se = img.select("agbd_se")
        rel_err = agbd_se.divide(agbd.max(1e-6))

        good = (
            img.select("l4_quality_flag").eq(1)
            .And(img.select("degrade_flag").eq(0))
            .And(agbd.gt(0))
            .And(agbd.lte(600))
            .And(rel_err.lte(MAX_REL_ERROR))
            .And(slope.lte(MAX_SLOPE_DEG))
            .And(forest.eq(1))
        )
        return agbd.updateMask(good)

    good_gedi = gedi_col.map(mask_good_shots)

    # Combine across all months at native ~25 m resolution:
    # sum of AGBD and count of valid shots per 25 m pixel (unmask to 0 before unweighted sum)
    agbd_sum_25m = good_gedi.sum().unmask(0).rename("agbd_sum")
    shot_cnt_25m = good_gedi.count().unmask(0).rename("n_shots")

    # Aggregate 25 m -> 250 m cell via unweighted sum (exact shot-weighted mean)
    proj_250 = ee.Projection("EPSG:4326").atScale(SCALE_M)
    gedi_proj = gedi_col.first().projection()
    agbd_sum_250 = (
        agbd_sum_25m.setDefaultProjection(gedi_proj)
        .reduceResolution(reducer=ee.Reducer.sum().unweighted(), maxPixels=256)
    )
    n_shots_250 = (
        shot_cnt_25m.setDefaultProjection(gedi_proj)
        .reduceResolution(reducer=ee.Reducer.sum().unweighted(), maxPixels=256)
    )

    agbd_mean_250 = agbd_sum_250.divide(n_shots_250).rename("agbd_mean")
    valid_cells = n_shots_250.gte(MIN_SHOTS_PER_CELL)

    # Phase 1 feature stack
    feat_stack = build_feature_stack(region=tile_geom, start=start, end=end)

    # Combine lon, lat, target, shot count, and all feature bands
    lonlat = ee.Image.pixelLonLat().rename(["lon", "lat"])
    combined = (
        ee.Image.cat([lonlat, agbd_mean_250, n_shots_250.rename("n_shots"), feat_stack])
        .updateMask(valid_cells)
        .toFloat()
    )

    sample_kwargs = dict(
        region=tile_geom,
        scale=SCALE_M,
        projection=proj_250,
        geometries=False,
        dropNulls=True,
        tileScale=8,
    )
    if max_samples is not None:
        sample_kwargs["numPixels"] = max_samples
        sample_kwargs["seed"] = 42

    samples = combined.sample(**sample_kwargs)
    return samples


def download_table_csv(fc):
    """Download a small tile-sized FeatureCollection as a pandas DataFrame via getDownloadURL."""
    url = fc.getDownloadURL(filetype="CSV")
    with urllib.request.urlopen(url, timeout=180) as resp:
        data = resp.read().decode("utf-8")
    if not data.strip():
        return pd.DataFrame()
    df = pd.read_csv(io.StringIO(data))
    # Drop GEE internal columns if present
    drop_cols = [c for c in ["system:index", ".geo"] if c in df.columns]
    if drop_cols:
        df = df.drop(columns=drop_cols)
    return df


def main():
    init_ee()

    # Sanity check on ONE 1-degree tile: N11_E76 (Nilgiri area).
    # Sample up to 3,000 valid 250 m forest GEDI cells across N11_E76 (fast & EECU-efficient).
    tile_id = "N11_E76"
    bounds = [76.0, 11.0, 77.0, 12.0]
    tile_geom = ee.Geometry.Rectangle(bounds)
    print(f"Building GEDI 250 m training samples for tile {tile_id} {bounds}...", flush=True)

    fc = build_gedi_samples(tile_geom, max_samples=3000)
    df = download_table_csv(fc)

    out_dir = Path(__file__).resolve().parent.parent / "tiles" / "gedi"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{tile_id}.parquet"
    df.to_parquet(out_path, index=False)

    print(f"Saved: {out_path}")
    print(f"Row count: {len(df):,}")
    print(f"Columns ({len(df.columns)}): {list(df.columns)}")
    print("\nAGBD stats (Mg/ha):")
    print(f"  min   : {df['agbd_mean'].min():.2f}")
    print(f"  median: {df['agbd_mean'].median():.2f}")
    print(f"  mean  : {df['agbd_mean'].mean():.2f}")
    print(f"  max   : {df['agbd_mean'].max():.2f}")
    print(f"  mean shots/cell: {df['n_shots'].mean():.2f}")


if __name__ == "__main__":
    main()
