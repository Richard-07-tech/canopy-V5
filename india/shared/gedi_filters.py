"""
Shared GEDI L4A filtering and 250 m aggregation logic (copied from Western Ghats Phase 2).

Exact same filters:
- l4_quality_flag == 1
- degrade_flag == 0
- agbd > 0 and agbd <= 600 Mg/ha
- agbd_se / agbd <= 0.5 (relative standard error <= 50%)
- slope <= 30 degrees (NASADEM)
- forest == 1 (ESA WorldCover v200 class 10)
- 25 m -> 250 m unweighted sum aggregation (shot-weighted mean)
- n_shots >= 3 per 250 m cell
"""

import io
import urllib.request
import ee
import pandas as pd

from feature_stack import (
    DEFAULT_START,
    DEFAULT_END,
    SCALE_M,
    build_feature_stack,
)

MAX_REL_ERROR = 0.5
MAX_SLOPE_DEG = 30.0
MIN_SHOTS_PER_CELL = 3


def build_gedi_samples(tile_geom, start=DEFAULT_START, end=DEFAULT_END, max_samples=None):
    """
    Build an ee.FeatureCollection of 250 m training samples for one tile.
    Columns: lon, lat, agbd_mean, n_shots, plus all Phase 1 feature bands.
    """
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

    agbd_sum_25m = good_gedi.sum().unmask(0).rename("agbd_sum")
    shot_cnt_25m = good_gedi.count().unmask(0).rename("n_shots")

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

    feat_stack = build_feature_stack(region=tile_geom, start=start, end=end)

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

    return combined.sample(**sample_kwargs)


def download_table_csv(fc):
    """Download a small tile-sized FeatureCollection as a pandas DataFrame via getDownloadURL."""
    url = fc.getDownloadURL(filetype="CSV")
    with urllib.request.urlopen(url, timeout=180) as resp:
        data = resp.read().decode("utf-8")
    if not data.strip():
        return pd.DataFrame()
    df = pd.read_csv(io.StringIO(data))
    drop_cols = [c for c in ["system:index", ".geo"] if c in df.columns]
    if drop_cols:
        df = df.drop(columns=drop_cols)
    return df
