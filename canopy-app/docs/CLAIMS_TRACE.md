# Scientific Claims & Numbers Trace (`CLAIMS_TRACE.md`)

Every published scientific figure appearing in `README.md`, `canopy-app/docs/`, `/meta`, and the frontend UI (`LandingPage.tsx`, `App.tsx`, `AreaResults.tsx`, exports) is traced below to its saved source report.

| Claim / Figure | Where Displayed | Source Report / File | Status |
| :--- | :--- | :--- | :--- |
| `546,934.2 km²` mapped tree-cover area | `LandingPage.tsx`, `API.md`, `/health`, `/states` | `india/south_india/outputs/v6_pipeline_report.json` & `india/outputs/india_state_biomass_v6.csv` | Verified |
| `2,822.06 Mt C` estimated above-ground carbon | `LandingPage.tsx`, `API.md`, `/health`, `/states` | `india/south_india/outputs/v6_pipeline_report.json` & `india/outputs/india_state_biomass_v6.csv` | Verified |
| `10,356.96 Mt CO₂e` (`× 3.67`) | `API.md`, `/health`, `/states` | `india/south_india/outputs/v6_pipeline_report.json` | Verified |
| `109.78 Mg/ha` mean tree-cover AGB | `API.md`, `/health` | `india/south_india/outputs/v6_pipeline_report.json` | Verified |
| `148` tiles across `7` regions, `36` states/UTs | `LandingPage.tsx`, `/health`, `/coverage`, `/states` | `india/*/tile_index.csv` (7 files) & `india/outputs/india_state_biomass_v6.csv` | Verified |
| `250 m` nominal grid resolution | `LandingPage.tsx`, `/health`, `AreaResults.tsx` | `india/outputs/india_combined_biomass_mosaic_v6_cog.tif` (`0.002246°`) | Verified |
| Multi-scale held-out RMSE (`250 m`, `1 km`, `0.25°`, `1°`) | `/agb`, `/stats`, `/stats/polygon`, `/stats/circle`, `/meta`, `AreaResults.tsx` | `india/outputs/error_by_scale_v7.json` | Verified (no `R²` shown at coarse scales) |
| ESA CCI 2020 cross-check (`r ≈ 0.88`, Canopy ≈ 2× ESA, GEDI ≈ 1.8× ESA) | `/meta` (`reference_comparison`, `level_caveat`), Methods tab, `LandingPage.tsx` | `india/outputs/esa_cci_crosscheck_v9.json` & `india/outputs/gap_diagnosis_v10.json` | Verified |
| Per-region LOTO `R²` & RMSE (`western_ghats` .. `south_india`) | `/regions`, `/meta`, point inspector | `india/v5_validation_report.json` & `india/south_india/outputs/v6_pipeline_report.json` | Verified |
| South India extrapolation flags (`WITHIN_TRAINING_RANGE`, `EXTRAPOLATED`) | `/agb`, `/coverage`, `/stats/*`, `AreaResults.tsx` | `india/south_india/tile_flags_v6.csv` | Verified |
| Himalaya steep-slope (>30°) extrapolation share & `Lower confidence` cap | `/agb`, `/stats`, `/stats/polygon`, `/stats/circle`, `AreaResults.tsx` | `india/himalaya_west/tiles/features/N*_E*_features.tif` (bands 18 & 22) | Verified |
| Audited golden zonal results (6 sample shapes) | `docs/golden_zonal_results.json`, `docs/audited_zonal_results.json`, `docs/REFERENCE_AUDIT.md` | `scripts/audit_zonal_reference.py` & fixed `scripts/make_zonal_reference.py` | Verified |

## Honesty Checklist Results
- **"tree-cover area" vs "forest area":** `0` occurrences of `"forest area"` in `frontend/`; `docs/API.md:315` only mentions `"forest area"` to instruct readers to use `"tree-cover area"`.
- **Old v5 numbers (`3,798`, `615,090`, `437,034`, `"six regions"`, `"111 tiles"`):** `0` occurrences in `frontend/` and active docs (only a changelog note in `docs/INTEGRATION_CHANGES.md:18` stating v5/six regions were replaced by v6/seven regions).
- **Level caveat adjacency:** `"GEDI-calibrated, upper-range estimate; not field-verified"` appears directly beneath the totals in `LandingPage.tsx`, in every `AreaResults.tsx` card (`estimate_label` + `level_caveat`), in `/agb` (`level_note`), and in Methods.
- **No coarse-scale `R²`:** Confirmed `typical_error_at_this_scale` and `error_by_scale` omit `R²` at `0.25°` and `1°` scales.
- **Confidence caps:** Steep Himalaya (>30°) capped at `Lower confidence`; `EXTRAPOLATED` tiles capped at `Lower confidence`; `features_only` tiles capped at `Medium confidence`.
- **Partial states & missing coverage:** `PARTIAL` states carry explicit coverage notes; uncovered areas are never zero-filled (all-nodata shapes return `mean_agb_mg_ha: null` with warning; outside-coverage shapes return `404`).
- **Exports:** JSON, GeoJSON, and CSV exports include `data_version`, `estimate_label`, `level_caveat`, and `caveats`.
- **Untraceable / stale UI copy flagged:** `LandingPage.tsx:39` still prints static text *"This dev build serves 14 sample tiles."* even when connected to the 148-tile production backend (logged in `AUDIT_REPORT.md` as Low; left untouched per no-UI-redesign rule).
