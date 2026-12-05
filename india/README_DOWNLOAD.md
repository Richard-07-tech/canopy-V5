# Downloading Exported Tiles from Google Drive

Phase 3 (`india/scripts/export_tiles.py`) exports files to a folder named **`canopy_india`** in your Google Drive.

## Where to place downloaded files

1. Open [Google Drive](https://drive.google.com) and open the **`canopy_india`** folder.
2. Download the feature GeoTIFF files (`*_features.tif`) into:
   ```text
   india/tiles/features/
   ```
   Example: `india/tiles/features/N11_E76_features.tif` (or `N11_E76.tif`).
3. Download the GEDI training CSV files (`*_gedi.csv`) into:
   ```text
   india/tiles/gedi/
   ```
   Example: `india/tiles/gedi/N11_E76_gedi.csv` (or `.parquet` — `train_region.py` reads both `.parquet` and `.csv`).

## Resuming exports

`india/tile_index.csv` tracks `features_status` and `gedi_status` for every 1°×1° tile.
Re-running `py india/scripts/export_tiles.py` automatically skips any tile already marked `COMPLETED`.
