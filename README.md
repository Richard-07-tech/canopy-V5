# Canopy India (v5) — Forest Biomass & Carbon Stock Atlas

Canopy estimates **250 m above-ground biomass (AGB, Mg/ha)**, **carbon stock (t C/ha)**, and **CO₂ equivalent (t/ha)** across India using **GEDI** LiDAR footprints, **Sentinel-1/2** imagery, **NASADEM** terrain, **CHIRPS/ERA5** climate, and **ESA WorldCover** tree cover.

---

## Current Status (v5)
- **6 Regions Mapped & Validated (111 tiles, ~2.97M GEDI cells)**:
  - `western_ghats` (15 tiles) — RF, LOTO R² `0.4023` (**Higher confidence**)
  - `moist_deciduous` (20 tiles) — RF, LOTO R² `0.3182` (**Medium confidence**)
  - `dry_deciduous` (16 tiles) — HistGBR, LOTO R² `0.1886` (**Lower confidence**)
  - `northern_western_ghats` (10 tiles) — HistGBR, LOTO R² `0.3160` (**Medium confidence**)
  - `north_east` (41 tiles) — Calibrated RF, LOTO R² `0.4494` (**Higher confidence**)
  - `himalaya_west` (9 tiles) — RF, LOTO R² `0.3594` (**Medium confidence**)
- **India-Clipped Totals (GADM 4.1)**: **437,034 km²** tree-cover area, **2,449.6 Mt C** (**8,990.0 Mt CO₂e**).
- **In Progress**: `south_india` (37 tiles / 52 Earth Engine export tasks queued for Tamil Nadu, Karnataka, Andhra Pradesh, Telangana & Puducherry).

---

## Repository Structure
- `india/shared/` — Shared 22-band Earth Engine feature stack (`feature_stack.py`), GEDI filters (`gedi_filters.py`), region config (`region_config.py`), training/mosaic pipelines (`run_v4_pipeline.py`, `run_v5_validation.py`), and COG builder (`build_v5_cog.py`).
- `india/<region>/` — Per-region `tile_index.csv` and validation outputs.
- `india/outputs/` — Per-state CSV (`india_state_biomass_v5.csv`), preview PNGs, and Playwright verification screenshots (`app_checks/`). *(Large `.tif` mosaics and `.joblib` models are gitignored.)*
- `canopy-prototype/` — Web application:
  - `backend/` — FastAPI service (`api/main.py`) serving `/agb`, `/agb/region`, `/tiles/{z}/{x}/{y}.png`, `/states`, `/coverage`, `/health`.
  - `frontend/` — React 19 + TypeScript + Vite + Leaflet explorer (`App.tsx`, `clientApi.ts`, `index.css`).

---

## Quick Start (Local Web App)

### 1. Backend (FastAPI on port `8001`)
```powershell
cd canopy-prototype\backend
py -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt rasterio shapely
.\.venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8001
```
*(Note: If `india/outputs/india_combined_biomass_mosaic_v5_cog.tif` is not present locally, the backend automatically falls back to the Nilgiri prototype grid.)*

### 2. Frontend (React + Vite on port `5173`)
```powershell
cd canopy-prototype
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```
Open **`http://127.0.0.1:5173`** in your browser.
