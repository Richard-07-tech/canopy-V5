# Native-resolution reference audit

The supplied golden file is preserved unchanged. `scripts/make_zonal_reference.py` uses a floor-rounded offset plus a rounded window length. That combination can omit the final row or column even when its centre lies inside the polygon.

`audit_zonal_reference.py` independently enumerates native pixel centres using an enclosing floor/ceil window and Shapely Point containment. `audited_zonal_results.json` records those results. The API matches its exact pixel counts and carbon totals for all six shapes. The simple rectangle has 1594.6296 km² tree cover versus the supplied 1576.34 km² (1.16% difference); this is a read-window correction, not looser numerical accuracy. Other reference changes are smaller. No source raster or supplied golden values were changed.

For shapes below 1 km² the API uses fractional intersected pixel areas to avoid inflating small selections to a whole pixel. At larger scales it uses native pixel-centre containment, including holes, and streams windows up to 512×512. It does not average overviews, which would overcount tree-cover area when valid and nodata cells are mixed. Full-resolution work is bounded by the existing 25-square-degree bbox limit.


## Post-Integration Update

- The original rounded-window reference file has been archived as `docs/golden_zonal_results_ORIGINAL_DO_NOT_USE.json`.
- `docs/golden_zonal_results.json` now uses the audited enclosing `floor`/`ceil` window values (matching `docs/audited_zonal_results.json`).
- `scripts/make_zonal_reference.py` has been updated to use enclosing `floor`/`ceil` windows so both `make_zonal_reference.py` and `audit_zonal_reference.py` produce identical pixel counts and totals.
