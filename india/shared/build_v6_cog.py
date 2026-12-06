"""
Build a 4-band tiled Cloud-Optimized GeoTIFF with overviews from the v6 India mosaics:
  Band 1: agb_mg_ha
  Band 2: carbon_mg_ha
  Band 3: co2e_mg_ha
  Band 4: agb_std (populated for RF-based v5 regions; NaN/nodata for hist_gbr regions including south_india)
Never overwrites v5 COG or any earlier files.
"""
import gc
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import from_bounds

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDIA_DIR = PROJECT_ROOT / "india"
SRC_COMBINED = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v6.tif"
OUT_COG = INDIA_DIR / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"

RF_REGION_MOSAICS = [
    INDIA_DIR / "outputs" / "western_ghats_biomass_mosaic_v5_india.tif",
    INDIA_DIR / "moist_deciduous" / "outputs" / "moist_deciduous_biomass_mosaic_v5_india.tif",
    INDIA_DIR / "north_east" / "outputs" / "north_east_biomass_mosaic_v5_india.tif",
    INDIA_DIR / "himalaya_west" / "outputs" / "himalaya_west_biomass_mosaic_v5_india.tif",
]


def main():
    t0 = time.time()
    print(f"Building 4-band v6 COG -> {OUT_COG}", flush=True)

    with rasterio.open(SRC_COMBINED) as src:
        profile = src.profile.copy()
        h, w = src.height, src.width
        transform = src.transform

        profile.update(
            driver="GTiff",
            count=4,
            dtype="float32",
            nodata=np.nan,
            tiled=True,
            blockxsize=256,
            blockysize=256,
            compress="deflate",
            predictor=3,
            BIGTIFF="IF_SAFER",
        )

        with rasterio.open(OUT_COG, "w", **profile) as dst:
            # Copy bands 1-3 in horizontal strips to stay low-RAM; band 4 defaults to NaN
            strip_h = 1024
            for r0 in range(0, h, strip_h):
                rh = min(strip_h, h - r0)
                win = rasterio.windows.Window(0, r0, w, rh)
                data3 = src.read([1, 2, 3], window=win)
                dst.write(data3, indexes=[1, 2, 3], window=win)
                dst.write(np.full((1, rh, w), np.nan, dtype=np.float32), indexes=[4], window=win)

            # Paste band 4 (agb_std) from each RF-based regional v5 mosaic (south_india stays NaN)
            for rpath in RF_REGION_MOSAICS:
                if not rpath.exists():
                    continue
                with rasterio.open(rpath) as rsrc:
                    if rsrc.count < 4:
                        continue
                    win = from_bounds(*rsrc.bounds, transform=transform).round_offsets().round_lengths()
                    col_off = max(0, int(win.col_off))
                    row_off = max(0, int(win.row_off))
                    win_w = min(w - col_off, int(win.width))
                    win_h = min(h - row_off, int(win.height))
                    if win_w <= 0 or win_h <= 0:
                        continue
                    target_win = rasterio.windows.Window(col_off, row_off, win_w, win_h)
                    std_arr = rsrc.read(4, out_shape=(win_h, win_w), resampling=Resampling.nearest)
                    dst.write(std_arr.astype(np.float32), indexes=4, window=target_win)
                    print(f"  Merged agb_std from {rpath.name}", flush=True)

            for bi, name in enumerate(["agb_mg_ha", "carbon_mg_ha", "co2e_mg_ha", "agb_std"], 1):
                dst.set_band_description(bi, name)

            factors = [2, 4, 8, 16, 32, 64]
            print(f"Building overviews {factors}...", flush=True)
            dst.build_overviews(factors, Resampling.average)
            dst.update_tags(ns="rio_overview", resampling="average")

    gc.collect()
    sz_mb = OUT_COG.stat().st_size / (1024 * 1024)
    print(f"Done in {time.time() - t0:.1f}s! v6 COG size: {sz_mb:.1f} MB", flush=True)


if __name__ == "__main__":
    main()
