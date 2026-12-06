# Integration and merge notes

Source: supplied `canopy_dev_package`. Root GitHub HEAD verified as `f0f412432a365128994b5b39b65cded510681c45`. No GitHub writes or history changes were made. The friend's merged v6 frontend is the baseline, not an overwrite with v5 App.tsx.

## Backend changes

- Added `api/zonal.py` and route registration at the end of `api/main.py` for POST `/stats/polygon` and `/stats/circle`.
- Added localhost:5179 to default CORS in `api/config.py`; existing origins retained. This sample package also defaults `CANOPY_DEV_SAMPLE` to 1, preventing accidental full-coverage advertising when started manually without the launcher.
- Existing `/health`, `/agb`, `/agb/batch`, `/stats` bbox, `/agb/region`, `/tiles`, `/states`, `/states/geojson`, `/coverage`, `/meta`, `/regions` retained.
- Added zonal tests. Original tests are unmodified.
- Original raster, slope sample, reports, CSV files, tile indices, sample shapes and golden reference remain byte-for-byte unchanged. `docs/INPUT_SHA256.json` records supplied-file hashes.

## Frontend changes

- Kept the existing Uilora-derived forest/glass design, transparent logo, 1.8 s text reveal, photographs, contacts, colleges, methods view and point/state behaviours.
- Added `AreaDrawing.tsx`, `AreaResults.tsx`, typed area API calls and Area tab. No drawing library/runtime dependency added.
- Kept the new atlas map styling and satellite option, with original scientific raster colours. The contextual basemap uses keyless OpenStreetMap tiles: a quiet OSM-based overview below zoom 7, then the familiar OSM map with full place names from zoom 7 upward. Background styling is applied only to these tiles, never to the scientific raster.
- Corrected landing metadata/totals from V5/six regions to V6/seven regions. Added explicit sample notice and caveats alongside totals.
- Refreshed stale fallback state/coverage snapshots from the new backend. Coverage snapshot is sample-only. GADM boundaries are fetched on demand, not redistributed as a static fallback in the ZIP.
- Added provenance to state CSV exports. All new area exports contain caveats or link geometry to the data version.
- Isolated API defaults on 8011, UI on 5179; the paired launcher coordinates URLs and CORS and refuses occupied ports.

## Merge into the main repository

Review `CHANGED_FILES.txt` and the input hashes. Apply backend additions to the **new v6** app only. In the repository's nested canopy-prototype layout, merge frontend source into its `frontend/` folder, retaining that repository's existing Vite root/output/package layout rather than blindly replacing it with this standalone package configuration. No science/model training change is included.

For production, keep the friend's production data path conventions; adapt environment variables instead of copying the sample COG over a full raster. Keep `CANOPY_DEV_SAMPLE=0` only with full data. Retest the four skipped full-dataset cases after supplying the production dataset. Run the added zonal tests against the supplied sample before changing the data source.

## Reference correction

See `REFERENCE_AUDIT.md`. A separate audited reference fixes an edge-window omission; the supplied golden file remains unchanged. This is documented so the friend can reproduce/review the discrepancy.

## Header and analysis polish
Removed the duplicate “Published V6 totals” line beneath the logo and its now-unused variables at the user’s request. Published totals remain on the landing and States views; caveats elsewhere are unchanged. The Area results panel was reorganised into a cleaner hierarchy with restyled tabs and spacing. Every metric, confidence tier, warning, caveat, method string and export is preserved.

## Basemap and performance notes
The contextual basemap is keyless OpenStreetMap: a quiet OSM-based overview below zoom 7 and the classic OSM map with full place names from zoom 7 upward. No map API key is required. Only one basemap layer is active at a time, and tile loading during zoom gestures is deferred. The CARTO basemap was removed because it now watermarks keyless tiles with “API KEY REQUIRED”. Scientific biomass raster colours and layers are unaffected.
