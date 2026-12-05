"""
Phase 1: Build the 250 m multi-band feature stack for Canopy (Southern Western Ghats).

Combines:
- Sentinel-2 dry (Jan-Apr) and monsoon (Jun-Sep) medians: B2, B3, B4, B8, B11, B12, NDVI
  (cloud-masked with Cloud Score+ cs_cdf >= 0.6)
- Sentinel-1 C-band SAR median: VV, VH (dB)
- NASADEM terrain: elevation (m), slope (degrees), aspect (degrees)
- CHIRPS climate: mean annual rainfall (mm/year, 2019-2023)
- ERA5-Land climate: mean annual 2 m air temperature (deg C, 2019-2023)
- ESA WorldCover v200: binary forest mask (class 10 = Tree cover -> 1, else 0)

All bands are cast to float32 and reprojected/resampled to a 250 m EPSG:4326 grid
when sampled or exported.
"""

import ee

# Earth Engine project and default Southern Western Ghats study box
EE_PROJECT = "project-c7612198-0a88-4823-8cc"
DEFAULT_BOUNDS = [75.0, 8.0, 77.8, 13.0]  # [West, South, East, North]
DEFAULT_START = "2019-01-01"
DEFAULT_END = "2023-12-31"

S2_BANDS = ["B2", "B3", "B4", "B8", "B11", "B12"]
# 250 m in degrees at the equator (~0.002245788 deg)
SCALE_M = 250


def init_ee():
    """Initialize Earth Engine with the configured project."""
    ee.Initialize(project=EE_PROJECT)


def _s2_seasonal_composite(region, start, end, start_month, end_month, prefix):
    """Build a cloud-masked Sentinel-2 median composite for one season."""
    s2 = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(region)
        .filterDate(start, end)
        .filter(ee.Filter.calendarRange(start_month, end_month, "month"))
    )
    csp = (
        ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
        .filterBounds(region)
        .filterDate(start, end)
        .filter(ee.Filter.calendarRange(start_month, end_month, "month"))
    )

    # Link Cloud Score+ cs_cdf band directly to each Sentinel-2 image
    linked = s2.linkCollection(csp, ["cs_cdf"])

    def mask_and_scale(img):
        clear = img.select("cs_cdf").gte(0.6)
        # Scale reflectance to 0..1 so values are clean floats
        optical = img.select(S2_BANDS).divide(10000.0)
        ndvi = optical.normalizedDifference(["B8", "B4"]).rename("NDVI")
        return optical.addBands(ndvi).updateMask(clear)

    comp = linked.map(mask_and_scale).median()
    in_names = S2_BANDS + ["NDVI"]
    out_names = [f"{prefix}_{b}" for b in in_names]
    return comp.select(in_names, out_names)


def build_feature_stack(region=None, start=DEFAULT_START, end=DEFAULT_END):
    """
    Build the full multi-band feature image for a region and date range.
    Returns an ee.Image with all bands as float32, ready for 250 m EPSG:4326 sampling/export.
    """
    if region is None:
        region = ee.Geometry.Rectangle(DEFAULT_BOUNDS)

    # 1. Sentinel-2 dry season (Jan-Apr) and monsoon season (Jun-Sep)
    s2_dry = _s2_seasonal_composite(region, start, end, 1, 4, "s2_dry")
    s2_mon = _s2_seasonal_composite(region, start, end, 6, 9, "s2_mon")

    # 2. Sentinel-1 GRD (IW mode, dual-pol VV + VH) median backscatter in dB
    s1 = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(region)
        .filterDate(start, end)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
        .select(["VV", "VH"])
        .median()
        .rename(["s1_VV", "s1_VH"])
    )

    # 3. NASADEM terrain: elevation (m), slope (deg), aspect (deg)
    dem = ee.Image("NASA/NASADEM_HGT/001").select("elevation")
    slope = ee.Terrain.slope(dem).rename("slope")
    aspect = ee.Terrain.aspect(dem).rename("aspect")
    terrain = dem.rename("elevation").addBands([slope, aspect])

    # 4. CHIRPS daily precipitation -> mean annual rainfall (mm/year)
    n_years = (
        ee.Date(end).difference(ee.Date(start), "year")
    )
    rain_total = (
        ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY")
        .filterBounds(region)
        .filterDate(start, end)
        .select("precipitation")
        .sum()
    )
    rain_annual = rain_total.divide(n_years).rename("rain_annual_mm")

    # 5. ERA5-Land monthly mean 2 m temperature -> Kelvin to Celsius
    temp_c = (
        ee.ImageCollection("ECMWF/ERA5_LAND/MONTHLY_AGGR")
        .filterBounds(region)
        .filterDate(start, end)
        .select("temperature_2m")
        .mean()
        .subtract(273.15)
        .rename("temp_mean_c")
    )

    # 6. ESA WorldCover v200 binary forest mask (class 10 = Tree cover)
    worldcover = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")
    forest_mask = worldcover.eq(10).rename("forest")

    # Combine all bands, cast to float32 (required for multi-band GeoTIFF export)
    stack = (
        ee.Image.cat([s2_dry, s2_mon, s1, terrain, rain_annual, temp_c, forest_mask])
        .toFloat()
        .setDefaultProjection(crs="EPSG:4326", scale=SCALE_M)
    )
    return stack


def main():
    init_ee()

    # Use a tiny 0.05-degree box around the test point (76.5, 11.5) to save EECU-hours
    test_lon, test_lat = 76.5, 11.5
    test_pt = ee.Geometry.Point([test_lon, test_lat])
    tiny_region = test_pt.buffer(5000).bounds()

    stack = build_feature_stack(region=tiny_region)

    # Print band names
    bands = stack.bandNames().getInfo()
    print(f"Total bands: {len(bands)}")
    print("Band list:", bands)

    # Sample a single 250 m pixel at the test point (very cheap in EECU-hours)
    sample = stack.reduceRegion(
        reducer=ee.Reducer.first(),
        geometry=test_pt,
        scale=SCALE_M,
        crs="EPSG:4326",
        bestEffort=True,
    ).getInfo()

    print(f"\nValues at test point ({test_lon}, {test_lat}) on 250 m EPSG:4326 grid:")
    for b in bands:
        val = sample.get(b)
        if isinstance(val, (int, float)):
            print(f"  {b:<18s}: {val:.4f}")
        else:
            print(f"  {b:<18s}: {val}")


if __name__ == "__main__":
    main()
