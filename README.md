# Canopy India (v6) — Forest Tree-Cover Biomass & Carbon Stock Atlas

Canopy estimates **250 m above-ground biomass (AGB, Mg/ha)**, **above-ground carbon stock (t C/ha)**, and **CO₂ equivalent (t CO₂e/ha)** of **tree cover** across **7 mapped regions of India** (148 one-degree tiles; **partial national coverage**, not all of India). Models are trained on **GEDI L4A** footprint biomass paired with **Sentinel-1/2**, **NASADEM** terrain, **CHIRPS** rainfall, **ERA5-Land** temperature, and **ESA WorldCover** tree cover using Random Forest and Histogram Gradient Boosting.

---

## Mapped Regions & Held-Out Validation (v5 / v6)

| Region | Tiles | Model | LOTO R² | LOTO RMSE (Mg/ha) | Confidence Tier | Source Report |
| :--- | :---: | :--- | :---: | :---: | :--- | :--- |
| `western_ghats` | 13 GEDI | `rf` | `0.4023` | `46.15` | Higher confidence | `india/v5_validation_report.json` |
| `moist_deciduous` | 19 GEDI | `rf` | `0.3182` | `33.82` | Medium confidence | `india/v5_validation_report.json` |
| `dry_deciduous` | 16 GEDI | `hist_gbr` | `0.1886` | `33.20` | Lower confidence | `india/v5_validation_report.json` |
| `northern_western_ghats` | 10 GEDI | `hist_gbr` | `0.3160` | `40.68` | Medium confidence | `india/v5_validation_report.json` |
| `north_east` | 41 GEDI | `rf_calibrated` | `0.4494` | `60.36` | Higher confidence | `india/v5_validation_report.json` |
| `himalaya_west` | 9 GEDI | `rf` | `0.3594` | `69.30` | Medium confidence | `india/v5_validation_report.json` |
| `south_india` | 37 (15 GEDI + 22 features-only) | `hist_gbr` (South India + WG) | `0.4716` | `38.10` | Higher (GEDI) / Medium (features-only) / Lower (extrapolated) | `india/south_india/outputs/v6_pipeline_report.json` |

- **Combined v6 India-clipped totals (7 regions, partial coverage):** **546,934.2 km²** tree-cover area, mean AGB **109.78 Mg/ha**, **2,822.06 Mt C** (**10,356.96 Mt CO₂e**) (`india/south_india/outputs/v6_pipeline_report.json`).

---

## Results Summary

- **How held-out error shrinks with spatial scale** (`india/outputs/error_by_scale_v7.json`, pooled across 3,085,964 held-out GEDI cells / 123 GEDI tiles):
  - **250 m cell:** RMSE `56.72 Mg/ha` (`37.0%` of mean)
  - **~1 km block** (4×4 cells, ≥8 cells): RMSE `36.02 Mg/ha` (`21.6%` of mean)
  - **~28 km (0.25°) block** (≥20 cells): RMSE `15.98 Mg/ha` (`14.2%` of mean)
  - **~110 km (1°) tile mean:** RMSE `9.29 Mg/ha` (`7.9%` of mean)
- **Independent cross-check vs ESA CCI Biomass 2020 (v6.0)** (`india/outputs/esa_cci_crosscheck_v9.json`, `india/outputs/gap_diagnosis_v10.json`, 133 India-clipped tiles):
  - Tile-mean spatial pattern correlates strongly (**`r = 0.877`** overall).
  - Absolute levels are roughly **2× ESA CCI** (`97.6` vs `46.7 Mg/ha`, `2.09×` overall). Unfiltered GEDI L4A itself reads **`1.83×` ESA CCI** (`85.3` vs `46.7 Mg/ha`), and our relative-error training filter (`agbd_se / agbd <= 0.5`) adds a further `1.21×` upward shift overall (`1.42–1.50×` in sparse/dry regions).

---

## Limitations

- **Above-ground biomass only:** Roots, litter, dead wood, and soil organic carbon are excluded.
- **Tree cover, not legal forest:** ESA WorldCover class 10 includes plantations, orchards, and agroforestry.
- **GEDI-calibrated, upper-range levels:** Independent global maps (ESA CCI) and Forest Survey of India reports read lower; treat carbon totals as upper-range, GEDI-calibrated estimates, not field-verified.
- **Compression of extremes:** Tree-based models systematically over-predict sparse cells (`<50 Mg/ha`) and under-predict dense cells (`>120 Mg/ha`).
- **Training filter bias in sparse regions:** Filtering `agbd_se / agbd <= 0.5` drops low-biomass GEDI shots, inflating sparse-forest means by roughly `1.3–1.5×` in `moist_deciduous`, `dry_deciduous`, and `south_india`.
- **Steep Himalayan slopes (>30°):** No GEDI training shots exist above 30° slope; predictions there are extrapolated and flagged as `Lower confidence`.
- **Partial national coverage:** Only 7 regions (148 tiles) are mapped; several states are `PARTIAL` (`<80%` tile coverage) or `UNCOVERED`.

---

## Running the Web App Locally

### 1. Backend (FastAPI v6 on `http://127.0.0.1:8001`)
```powershell
cd canopy-prototype/backend
py -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8001
```
- **API docs:** `docs/API.md`, `docs/openapi.json`, and interactive Swagger UI at `http://127.0.0.1:8001/docs`.
- **Environment variables** (`canopy-prototype/backend/.env.example`): `CANOPY_INDIA_DIR` (defaults to `../../india`), `CANOPY_CORS_ORIGINS` (defaults to `localhost`/`127.0.0.1` ports `5173`, `3000`, `8080`).

### 2. Frontend (React + Vite on `http://127.0.0.1:5173`)
```powershell
cd canopy-prototype
npm install
copy .env.example .env
npm run dev -- --host 127.0.0.1 --port 5173
```
- **Frontend `.env.example`:** `VITE_API_BASE_URL=http://127.0.0.1:8001`
- Open **`http://127.0.0.1:5173/#analysis`** in your browser.

---

## Getting the Data (Not Stored in Git)
Large GeoTIFF mosaics/COGs, GEDI CSVs, `.joblib` models, and GADM 4.1 boundaries are excluded from git. See [docs/DATA.md](docs/DATA.md) for Earth Engine asset IDs, GADM 4.1 download instructions, and folder layout.

> **Earth Engine Project ID Note:** Export scripts reference `project-c7612198-0a88-4823-8cc` (in `load_data.py`, `india/scripts/features.py`, `india/shared/feature_stack.py`, `india/shared/region_config.py`, `india/shared/run_v2_pipeline.py`, `india/shared/run_v3_pipeline.py`, `india/shared/export_new_features_test.py`, `india/shared/export_gedi_relaxed_test.py`, `india/shared/run_v9_esa_cci_crosscheck.py`, and `india/shared/run_v10_diagnose_gap.py`). Replace this with your own Google Earth Engine project ID before running any Earth Engine script.

---

## Licence
**Licence: to be decided.** Underlying satellite and boundary datasets (GEDI, Sentinel, NASADEM, WorldCover, CHIRPS, ERA5-Land, ESA CCI, GADM 4.1) carry their own licences (see [docs/DATA.md](docs/DATA.md)).

## Integrated Application (`canopy-app/`)

- **Integrated v6/v7/v12 app:** [`canopy-app/`](canopy-app/README.md) contains the merged production backend (including `POST /stats/polygon` and `POST /stats/circle`), frontend, verification scripts, and API docs as ordinary tracked files.
- **Legacy demo:** `canopy-prototype/` is the legacy v5 demo submodule and is left untouched.
