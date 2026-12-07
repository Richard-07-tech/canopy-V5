# Dev Package Changes vs Original Production Repo

Every change below was applied **only** inside `canopy_dev_package/` (the original workspace was not modified):

1. **`backend/api/config.py`**
   - Default `CANOPY_DATA_DIR` points to `../data_sample/` instead of `../../india/`.
   - Added `CANOPY_DEV_SAMPLE` (default `0`, set to `1` in `backend/.env.example`), `CANOPY_ALLOW_NO_BOUNDARIES` (default `0`), and `sample_tiles_path` (`data_sample/sample_tiles.json`).
   - Updated `himalaya_features_dir` default to `data_sample/himalaya_slope/` and `region_tile_index_paths` to `data_sample/tile_indices/<region>_tile_index.csv`.
2. **`backend/api/main.py`**
   - Added `CANOPY_DEV_SAMPLE=1` mode: filters `/coverage` and `STATE["tiles_list"]` to the 14 sample tiles, adds `"dev_sample": true` and `"sample_tiles"` to `/health` and `/meta`, returns `404 outside_dev_sample` on `/agb` and `/stats` outside the sample, and adds `"dev_sample_note"` to `/states`.
   - Added `CANOPY_ALLOW_NO_BOUNDARIES=1` fallback: skips GADM Admin-0/1 polygon loading when absent and appends `"boundaries not loaded"` to warnings; without the flag, missing GADM files fail loudly instructing the user to run `scripts/fetch_boundaries.py`.
   - Extended `_sample_himalaya_slope()` and `/stats` Himalaya slope check to read compact 2-band `*_slope.tif` rasters as well as full 22-band `*_features.tif` rasters.
3. **`backend/tests/test_api_v6.py`**
   - Marked full-dataset-only tests (`v5-vs-v6` regression, regions not in the 14-tile sample, `WITHIN_TRAINING_RANGE` South India tile) with `pytest.skip(...)` when `CFG.dev_sample` is enabled; kept all other tests active and verified `dev_sample` / `outside_dev_sample` behavior.
4. **`frontend/package.json` & `frontend/vite.config.ts`**
   - Adjusted `root: '.'`, `outDir: 'dist'`, and `tsc -p tsconfig.json` so `frontend/` builds standalone inside `canopy_dev_package/frontend/` without a parent `canopy-prototype/` wrapper.
5. **New Dev Package Files**
   - `README_FIRST.md`, `PROJECT_CONTEXT.md`, `docs/DEV_GUIDE.md`, `docs/DEV_CHANGES.md`, `docs/golden_zonal_results.json`, `data_sample/sample_shapes/*.geojson`, `scripts/fetch_boundaries.py`, `scripts/make_zonal_reference.py`, `scripts/run_dev.ps1`, `scripts/run_dev.sh`, `MANIFEST.txt`.
