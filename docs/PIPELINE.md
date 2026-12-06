# Canopy India — Processing & Validation Pipeline

All pipeline scripts live under `india/shared/` (with early prototype scripts in `india/scripts/`).

## 1. Core Mapping & Validation Scripts (Ordered)

| Script | Purpose | Key Inputs / Outputs | Supersedes |
| :--- | :--- | :--- | :--- |
| `india/shared/feature_stack.py` | Shared 22-band Earth Engine feature stack (S2 dry/monsoon, S1 VV/VH, NASADEM, CHIRPS, ERA5, WorldCover). | EE assets → 22-band `ee.Image` | `india/scripts/features.py` |
| `india/shared/gedi_filters.py` | Shared GEDI L4A quality, slope (`<=30°`), relative-error (`<=0.5`), and `>=3` shots/cell filters. | `LARSE/GEDI/GEDI04_A_002_MONTHLY` → tile CSVs | `india/scripts/gedi_samples.py` |
| `india/shared/region_config.py` | Region bounds, date windows (`2019–2023`), and Drive export folders. | — | — |
| `india/shared/run_v2_pipeline.py` | Early Western Ghats v2 prototype training & mosaic. | Western Ghats tiles → `v2_pipeline_report.json` | `india/scripts/*` |
| `india/shared/run_v3_pipeline.py` | Western Ghats v3 spatial CV & pooled experiment. | Western Ghats tiles → `v3_pipeline_report.json` | `run_v2_pipeline.py` |
| `india/shared/run_v4_pipeline.py` | 6-region local training, bias-reduction variants, and regional/combined v4 mosaics. | `datasets/*.zip` → `*_v4_best.joblib`, `v4_pipeline_report.json` | `run_v3_pipeline.py` |
| `india/shared/run_v5_validation.py` | GADM 4.1 India clipping, per-state v5 table, and LOTO + 1° spatial CV for the 6 v5 regions. | v4 mosaics + GADM 4.1 → `india_state_biomass_v5.csv`, `v5_validation_report.json` | `run_v4_pipeline.py` (mosaics/stats) |
| `india/shared/build_v5_cog.py` | Builds 4-band tiled COG with overviews from v5 mosaics. | `india_combined_biomass_mosaic_v5.tif` → `*_v5_cog.tif` | — |
| `india/shared/export_south_india.py` | Queues South India Plan (c) Earth Engine exports (15 GEDI+features, 22 features-only). | `region_config.py` → Drive `canopy_india/south_india/` | — |
| `india/shared/run_v6_south_india.py` | Inventories South India downloads, trains `south_india + western_ghats` HistGBR, checks extrapolation, builds v6 combined mosaic & state table. | `datasets/south_india*.zip` → `tile_flags_v6.csv`, `india_state_biomass_v6.csv`, `v6_pipeline_report.json` | `run_v5_validation.py` (combined mosaic/states) |
| `india/shared/build_v6_cog.py` | Builds 4-band v6 COG with overviews (preserving `agb_std` for RF regions, `NaN` for HistGBR/`south_india`). | `india_combined_biomass_mosaic_v6.tif` → `*_v6_cog.tif` | `build_v5_cog.py` |
| `india/shared/run_v7_error_by_scale.py` | Runs LOTO CV across all 7 regions, saves OOF predictions, computes error at 250 m, 1 km, 0.25°, and 1° tile scales. | Local GEDI CSVs → `india/outputs/error_by_scale_v7.json`, `.csv` | — |
| `india/shared/run_v9_esa_cci_crosscheck.py` | One 1000 m EE `reduceRegions` cross-check against ESA CCI Biomass 2020 (v6.0) over 133 India-clipped tiles. | ESA CCI 2020 + v6 COG → `india/outputs/esa_cci_crosscheck_v9.json`, `.csv` | — |
| `india/shared/run_v10_diagnose_gap.py` | One 1000 m EE `reduceRegions` of GEDI L4A with basic flags only; decomposes the ~2× Canopy-vs-ESA gap. | GEDI basic + v9 + v6 COG → `india/outputs/gap_diagnosis_v10.json`, `.csv` | — |

---

## 2. What We Tested and Rejected (Documented in Reports)

1. **Adding ALOS PALSAR-2 L-band SAR + ETH Global Canopy Height 2020 (`export_new_features_test.py`, `run_v8_new_features_ablation.py`, `india/outputs/new_features_ablation_v8.json`)**
   - **Rule:** Adopt only if 8-tile LOTO RMSE falls by `>= 8%` relative AND improves `>= 6/8` tiles AND high-biomass bias does not worsen.
   - **Outcome:** **Rejected.** PALSAR alone gave `-0.91%` RMSE change (HistGBR) / `+0.02%` (RF). Canopy Height + PALSAR reached `-7.71%` (HistGBR) and `-7.56%` (RF, only `4/8` tiles improved), falling short of the `8%` threshold, with tile-to-tile spread (`±6.58 Mg/ha`) larger than the mean gain (`-5.04 Mg/ha`) and circularity from ETH Canopy Height being partly GEDI-derived.
2. **Re-exporting GEDI without the `agbd_se / agbd <= 0.5` relative-error filter (`export_gedi_relaxed_test.py`, `run_v11_relaxed_gedi_test.py`, `india/outputs/relaxed_gedi_test_v11.json`)**
   - **Rule:** Recommend full re-export only if relaxed-trained Model B's tile means are closer to unfiltered GEDI-basic in `>= 6/8` tiles AND cell-level RMSE on relaxed labels is no worse than Model A.
   - **Outcome:** **Rejected.** Model B was closer to GEDI-basic in only `2/7` India-clipped tiles, worsened tile-mean RMSE (`19.97 → 28.66 Mg/ha`), worsened cell RMSE on relaxed labels (`64.70 → 66.23 Mg/ha`), and worsened high-biomass under-prediction (`-31.5 → -39.6 Mg/ha`). Full re-export (`~73.8 EECU-hours` for 123 tiles) was not run.
3. **Post-hoc local tile-level calibration (`run_v12_calibration_test.py`, `india/outputs/calibration_test_v12.json`)**
   - **Rule:** Apply only if LOTO tile-mean RMSE drops `>= 25%` AND no region worsens by `> 5%` AND LORO CV improves.
   - **Outcome:** **Rejected.** Best candidate (`loglin_our_tc`) reduced LOTO RMSE by `22.5%` (`23.28 → 18.04 Mg/ha`), missing the `25%` bar, and introduced a `+13.47 Mg/ha` upward bias on dense `>70%` tree-cover tiles. No calibrated mosaics were generated.
