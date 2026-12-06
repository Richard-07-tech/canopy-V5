# Canopy India — Datasets & Local Data Layout

## 1. Datasets Used

| Dataset | Earth Engine Asset / Source | Resolution / Year | Licence & Attribution | Role |
| :--- | :--- | :--- | :--- | :--- |
| **GEDI L4A** | `LARSE/GEDI/GEDI04_A_002_MONTHLY` | 25 m, 2019–2023 | Public domain / NASA LP DAAC (Dubayah et al.) | Training biomass labels (`agbd`, Mg/ha) |
| **Sentinel-2 SR & Cloud Score+** | `COPERNICUS/S2_SR_HARMONIZED`, `GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED` | 10–20 m, 2019–2023 | Copernicus Open Access (ESA) | Dry & monsoon optical bands + NDVI |
| **Sentinel-1 GRD** | `COPERNICUS/S1_GRD` | 10 m, 2019–2023 | Copernicus Open Access (ESA) | C-band SAR backscatter (`VV`, `VH`) |
| **NASADEM** | `NASA/NASADEM_HGT/001` | 30 m, 2000 | Public domain / NASA JPL | Elevation, slope, aspect |
| **ESA WorldCover v200** | `ESA/WorldCover/v200` | 10 m, 2021 | CC-BY-4.0 (ESA) | Class 10 tree-cover mask (`forest == 1`) |
| **CHIRPS Daily** | `UCSB-CHG/CHIRPS/DAILY` | ~5.5 km, 2019–2023 | Public domain / UCSB CHG | Mean annual precipitation (`rain_annual_mm`) |
| **ERA5-Land Monthly** | `ECMWF/ERA5_LAND/MONTHLY_AGGR` | ~11 km, 2019–2023 | Copernicus Climate Data Store Licence | Mean annual air temperature (`temp_mean_c`) |
| **ESA CCI Biomass v6.0** | `projects/sat-io/open-datasets/ESA/ESA_CCI_AGB/CCI_BIOMASS_100m_AGB_2020_V6` | 100 m, 2020 | ESA CCI Data Policy (free & open, Santoro & Cartus) | Independent 1000 m cross-check (`v9`) |
| **GADM 4.1 (India)** | [gadm.org](https://gadm.org/download_country.html) (`IND` level 0 & 1 GeoJSON) | Vector | GADM Licence (**non-commercial / no redistribution** — download separately) | India national clip & state boundaries |
| **ALOS PALSAR-2 Yearly** *(rejected test only)* | `JAXA/ALOS/PALSAR/YEARLY/SAR_EPOCH` | 25 m, 2019–2023 | Free from JAXA EORC with attribution | Tested in `v8` ablation only (not in production) |
| **ETH Global Canopy Height** *(rejected test only)* | `users/nlang/ETH_GlobalCanopyHeight_2020_10m_v1` | 10 m, 2020 | CC-BY-4.0 (Lang et al., 2023) | Tested in `v8` ablation only (not in production) |

---

## 2. GADM 4.1 Boundary Download Instructions
Because the GADM licence prohibits redistribution, boundary files are not included in git. Download India level-0 and level-1 GeoJSON files from [gadm.org/download_country.html](https://gadm.org/download_country.html) (select **India**, format **GeoJSON**) and place them at:
```text
india/boundaries/gadm41_IND_0.json
india/boundaries/gadm41_IND_1.json
```

---

## 3. Expected `datasets/` & Large Artifact Layout
Google Drive exports from Earth Engine should be placed in `datasets/` before running local pipelines:
```text
datasets/
  western_ghats-*.zip
  moist_deciduous-*.zip
  dry_deciduous-*.zip
  northern_western_ghats-*.zip
  north_east-*.zip
  himalaya_west-*.zip
  south_india-*.zip
```
Large binary outputs (`india/outputs/india_combined_biomass_mosaic_v6_cog.tif`, regional `*_v5_india.tif` / `*_v6_india.tif` mosaics, and `*.joblib` models) are excluded from git and will be published separately (e.g. via a GitHub Release or Zenodo archive).
