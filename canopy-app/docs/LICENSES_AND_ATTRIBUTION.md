# Licences & Attribution (`LICENSES_AND_ATTRIBUTION.md`)

> **Repository Licence Notice:** The `Richard-07-tech/canopy-V5` repository currently has **no `LICENSE` file**. Add one (e.g., MIT or Apache-2.0) before public release if you intend others to reuse the code.

## 1. Scientific Datasets & Map Services

| Source | Role in Canopy | Licence / Terms | UI Attribution | Decision Needed |
| :--- | :--- | :--- | :--- | :--- |
| **NASA GEDI L4A (v2.1)** | Training biomass footprints | NASA Open Data / Public Domain (CC0 / unrestricted with citation) | Cited in Methods & `/meta` | None |
| **Copernicus Sentinel-1 & Sentinel-2 + Cloud Score+** | Radar & optical predictors | Copernicus Data Policy (free, full, open with attribution) | Cited in Methods & `/meta` | None |
| **NASADEM** | Elevation & slope predictors | NASA Open Data (free, open with citation) | Cited in Methods & `/meta` | None |
| **ESA WorldCover (2021, v200)** | Tree-cover mask (class 10) | CC BY 4.0 | Cited in Methods & `/meta` | None |
| **CHIRPS (UCSB)** | Precipitation climatology | Public Domain / Open Data (attribution requested) | Cited in Methods & `/meta` | None |
| **ERA5-Land (ECMWF / C3S)** | Climate predictors | Copernicus Licence (free, open with attribution) | Cited in Methods & `/meta` | None |
| **ESA CCI Biomass (v6, 2020)** | Independent cross-check only (not training) | CC BY 4.0 | Cited in Methods & `/meta` | None |
| **GADM 4.1 (India Admin-0 / Admin-1)** | National & state boundaries (downloaded locally via `fetch_boundaries.py`; **not** committed to git) | **Academic & non-commercial use only; no redistribution** (`https://gadm.org/license.html`) | Cited in `/states` & docs | **YES:** Replace with an open-licence boundary set (e.g., geoBoundaries CC BY 4.0 or Survey of India open data) if deploying commercially or redistributing. |
| **OpenStreetMap (OSM) & HOT Tiles** | Default basemap tiles | ODbL 1.0 (data) / CC BY-SA 2.0 (tiles); subject to **OSM Tile Usage Policy** (no heavy public app traffic on `tile.openstreetmap.org`) | Shown in Leaflet map attribution control | **YES:** Switch to a self-hosted or commercial tile provider (MapTiler, Stadia, Protomaps) before public deployment. |
| **Esri World Imagery** | Optional satellite basemap toggle | Esri Master Licence Agreement / ArcGIS Online Terms (requires attribution; commercial/high-volume limits apply) | Shown in Leaflet attribution when Satellite layer is active | **YES:** Confirm Esri World Imagery terms for your deployment tier before public launch. |
| **Forest Hero Photo (Paul Summers / Unsplash)** | Landing page background (`misty-mountains.jpg`) | Unsplash License (free for commercial & non-commercial use; attribution appreciated) | Credited in `LandingPage.tsx` footer (`Paul Summers / Unsplash`) | None |
| **System / Web Fonts** | Typography (`forest.css`) | System UI font stack / bundled CSS (unverified external webfont CDN if any) | N/A | None |

## 2. Backend Python Packages (`canopy-app/backend/requirements.txt` & transitive deps)
Extracted directly from installed package metadata (`importlib.metadata`, Python 3.14.3):

| Package | Version | Licence |
| :--- | :--- | :--- |
| `affine` | `3.0.1` | BSD-3-Clause |
| `annotated-doc` | `0.0.7` | MIT |
| `annotated-types` | `0.8.0` | MIT |
| `anyio` | `4.16.0` | MIT |
| `attrs` | `26.1.0` | MIT |
| `certifi` | `2026.11.20` | MPL-2.0 |
| `click` | `8.5.1` | BSD-3-Clause |
| `colorama` | `0.4.6` | BSD License |
| `fastapi` | `0.165.0` | MIT |
| `h11` | `0.16.0` | MIT |
| `httpcore` | `1.0.9` | BSD-3-Clause |
| `httpx` | `0.29.0` | BSD-3-Clause |
| `idna` | `3.21` | BSD-3-Clause |
| `iniconfig` | `2.3.1` | MIT |
| `numpy` | `2.5.5` | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| `opentelemetry-api` | `1.46.1` | Apache-2.0 |
| `packaging` | `26.4` | Apache-2.0 OR BSD-2-Clause |
| `pandas` | `3.1.2` | BSD-3-Clause |
| `pillow` | `13.0.0` | MIT-CMU |
| `pip` | `25.3` | MIT |
| `pluggy` | `1.7.0` | MIT |
| `pydantic` | `2.14.4` | MIT |
| `pydantic_core` | `2.50.5` | MIT |
| `Pygments` | `2.21.0` | BSD-2-Clause |
| `pyparsing` | `3.3.3` | MIT |
| `pytest` | `9.2.0` | MIT |
| `python-dateutil` | `4.0.0` | BSD-3-Clause |
| `rasterio` | `1.5.2` | BSD-3-Clause |
| `shapely` | `2.2.0` | BSD-3-Clause |
| `starlette` | `1.10.0` | BSD-3-Clause |
| `typing-inspection` | `0.4.5` | MIT |
| `typing_extensions` | `4.16.0` | PSF-2.0 |
| `tzdata` | `2026.6` | Apache-2.0 |
| `uvicorn` | `0.55.0` | BSD-3-Clause |

## 3. Frontend Production npm Packages (`canopy-app/frontend/package-lock.json`)
Extracted directly from `package-lock.json` (`dev: false` production dependencies):

| Package | Version | Licence |
| :--- | :--- | :--- |
| `@react-leaflet/core` | `2.1.0` | Hippocratic-2.1 |
| `js-tokens` | `4.0.0` | MIT |
| `leaflet` | `1.9.4` | BSD-2-Clause |
| `loose-envify` | `1.4.0` | MIT |
| `react` | `18.3.1` | MIT |
| `react-dom` | `18.3.1` | MIT |
| `react-leaflet` | `4.2.1` | Hippocratic-2.1 |
| `scheduler` | `0.23.2` | MIT |
