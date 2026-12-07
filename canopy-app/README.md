> **Note on repository layout:** `canopy-app/` is the integrated Canopy India v6/v7/v12 application (production backend + zonal polygon/circle API + redesigned frontend), tracked directly as ordinary files on branch `integrated-ui`. The top-level `canopy-prototype/` git submodule is the legacy v5 demo and is left untouched.

# Canopy — integrated frontend + v6 sample backend

This is a self-contained development package built from **canopy_dev_package**, not the old v5 backend. It preserves the existing forest/glass UI, transparent logo, slow scramble reveal, team photos, point inspector, state filtering/exports, metadata/methods, confidence caps and reference caveats. It adds circle, polygon and freehand area queries and a themed map. Original source folders were left untouched.

## Requirements

- Python **3.12 or newer**. This package was tested on **Python 3.14.3, macOS ARM64**. The supplied NumPy pin does not install on Python 3.11.
- Node.js **20.19+ or 22+** and npm. Keep `package-lock.json` and use `npm ci`.
- Internet for the first dependency install, boundary download, map background tiles and optional web fonts. No map API key, token or account is required. The biomass raster itself is local.
- Approximately 500 MB free for dependencies. The source/sample ZIP is under 100 MB; the full production dataset is NOT included.

## 1. Unzip

Extract `Canopy-Integrated.zip` into a new folder. Do not overwrite your old backend or mix its data into this folder. Open a terminal in the extracted **Canopy-Integrated** directory (where this README lives).

## 2. Install backend dependencies

macOS / Linux:

```sh
python3 --version
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
```

Windows PowerShell:

```powershell
py -3 --version
py -3 -m venv backend/.venv
backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

Use an explicitly selected Python 3.12+ if `python3` or `py -3` resolves to an older version. Do not reuse the old project's virtual environment.

## 3. Download state/national boundaries

macOS / Linux:

```sh
backend/.venv/bin/python scripts/fetch_boundaries.py
```

Windows:

```powershell
backend\.venv\Scripts\python.exe scripts/fetch_boundaries.py
```

Boundaries are downloaded from GADM into `data_sample/boundaries/` and are excluded from the shareable ZIP. See GADM's licence for use/redistribution conditions. If the download is unavailable, set `CANOPY_ALLOW_NO_BOUNDARIES=1` before running; the API then explicitly warns that India clipping and state assignment are unavailable. Boundary-free mode is a fallback, not equivalent validation.

## 4. Install frontend dependencies

```sh
cd frontend
npm ci
cd ..
```

## 5. Start both services

macOS / Linux:

```sh
bash scripts/run_dev.sh
```

Windows PowerShell:

```powershell
backend\.venv\Scripts\python.exe scripts/run_dev.py
```

The optional `scripts/run_dev.ps1` wrapper invokes the same Python launcher:

```powershell
backend\.venv\Scripts\python.exe scripts/run_dev.py
```

On macOS, `Start-Canopy.command` launches the same script after setup.

- **UI:** http://127.0.0.1:5179/
- **Analysis:** http://127.0.0.1:5179/#analysis
- **Backend health:** http://127.0.0.1:8011/health
- **Interactive API docs:** http://127.0.0.1:8011/docs

Keep the terminal open. Press Ctrl+C to stop both services. These ports intentionally differ from the old v5 demo (5173/8001). The launcher refuses occupied ports and waits for this backend to report `india_v6` before starting the frontend. Override `CANOPY_BACKEND_PORT` / `CANOPY_FRONTEND_PORT` if needed; the launcher keeps API URL and CORS aligned.

The backend reads **process environment variables**, not `.env` automatically. `.env.example` documents the settings. Both this package and the launcher enable sample mode by default. Vite reads `frontend/.env.local` for standalone/manual development; restart Vite after changing it.

## 6. Try real sample results

1. Select **Start analysis**. Confirm **Analysis ready** and the **14-tile development sample** banner.
2. Select **Area**, then **Try the 5 km sample circle**. This focuses the Western Ghats and returns real local raster results.
3. **Circle:** click its centre on the map, then click an edge. Radius is limited to 250 km and the shared 25-square-degree bounding-box limit also applies.
4. **Polygon:** click corners around any irregular outline, then **Finish polygon**. **Undo** removes the last corner.
5. **Freehand:** hold the pointer down and drag around an area; release to close it. Short/straight gestures are rejected. Freehand points are simplified by about 1.5 screen pixels before submission.
6. **Cancel** or Escape exits drawing. **Clear** removes the shape/result and cancels the active request. Inspect mode restores normal point clicks and map panning.
7. Use **Circle by coordinates** as a keyboard-accessible alternative. Export results as JSON/CSV and the analysed geometry as GeoJSON. The API supports Polygon holes and MultiPolygon, although the drawing toolbar creates a single outline.
8. Inspector, States, Methods, theme switching, map layers and satellite toggle continue to work. The default map is a keyless, forest-tinted OSM atlas: a quiet country/region overview below zoom 7, then the classic OSM map with full place names from zoom 7 upward. Scientific biomass tile colours are not filtered.

Example 5 km circle: centre **11.45 N, 76.45 E**. Expected approximately **70.45 km² tree cover**, **141.75 Mg/ha mean AGB**, **0.4693 Mt C** with this sample. These are GEDI-calibrated, upper-range estimates, not field-verified.

## Interface updates in this revision

- **Map and place names:** the contextual basemap is now keyless OpenStreetMap. Below zoom 7 it uses a quiet OSM-based overview with only country/state names and a few anchors; from zoom 7 it switches to the classic OSM map with city, town, district and water-body names. Labels therefore appear as you zoom in, without the previous country-scale clutter.
- **No API key:** map tiles need no token, account or `.env` entry. The previous CARTO basemap was removed after CARTO began returning “API KEY REQUIRED” watermark tiles. Satellite imagery remains available through Esri.
- **Performance:** only one basemap layer is active at a time, tile reloads during a zoom gesture are deferred, and preconnect hints are set for the tile hosts. Scientific biomass tiles remain local.
- **Analysis workspace:** the Area results panel was reorganised for clearer hierarchy and spacing, with a restyled tab rail and an empty state. All metrics, confidence tiers, warnings, caveats, methods and exports are unchanged.
- **Header:** the duplicate “Published V6 totals” line beneath the logo was removed. Published totals remain on the landing page and the States view.
- No endpoint contracts, scientific values, colour scales, confidence rules or data files were changed.

## Data and scientific limitations

The package includes the original **14-tile sample COG (~32 MB)**, slope sample, reports and six reference shapes. Only those tiles contain queryable biomass. Points/shapes outside them produce `outside_dev_sample`; partial shapes report mapped coverage and never silently treat missing area as zero. A shape with no valid tree-cover pixels returns a null mean with an explicit warning.

The landing and state summaries describe the full published V6 mapped coverage (148 tiles, seven regions), not the 14-tile sample. The offline snapshots have been refreshed from this v6 backend; no v5 snapshot data is substituted. No local copy of the full 16 GB dataset is needed to develop/test the sample.

Area statistics use native-resolution masked window reads, latitude-adjusted pixel area, true geometry (including holes), and a 2,000-vertex / 25-square-degree bbox cap. Shapes below 1 km² use fractional intersected pixel area. Error values come from the appropriate spatial scale; coarse-scale R² is never displayed. Aggregation does not remove absolute-level bias. See `docs/REFERENCE_AUDIT.md` for a corrected edge-window issue found in the supplied golden reference.

To use production data, set `CANOPY_DEV_SAMPLE=0` and provide the production `CANOPY_COG_PATH`, report/CSV/tile-index paths and GADM/slope paths described by `backend/api/config.py`. `CANOPY_DATA_DIR` must have the expected structure, or use the individual environment overrides. Do not merely turn off sample mode while retaining the sample COG: that would falsely advertise unavailable tiles. Production-scale data have not been tested here.

## Build and tests

```sh
cd frontend
npm run build
cd ..
CANOPY_DEV_SAMPLE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python scripts/audit_zonal_reference.py
```

Windows test equivalent:

```powershell
$env:CANOPY_DEV_SAMPLE='1'
$env:PYTHONPATH='backend'
backend\.venv\Scripts\python.exe -m pytest backend/tests -q
```

`frontend/dist` includes a ready-built frontend. To preview it, run `npm run preview -- --host 127.0.0.1 --port 5179 --strictPort` inside `frontend` while the new backend runs on 8011. Do not open `dist/index.html` directly with `file://`.

See `docs/VERIFICATION.md` for executed checks and limits, `docs/AREA_API.md` for new API contracts, `docs/INTEGRATION_CHANGES.md` for merge guidance, and `HANDOFF.md` for a complete continuation prompt.
