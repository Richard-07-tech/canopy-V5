# Canopy Final Audit Report (`AUDIT_REPORT.md`)

Audited on a fresh clone of branch `integrated-ui` (`Python 3.14.3`, `CANOPY_DEV_SAMPLE=0`, full 148-tile production v6 COG).

## Summary by Severity

| Severity | Count | Fixed | Remaining |
| :--- | :---: | :---: | :---: |
| **Critical** | 0 | 0 | 0 |
| **High** | 0 | 0 | 0 |
| **Medium** | 4 | 3 | 1 (user decision: licences/basemap/contacts for public deployment) |
| **Low** | 3 | 2 | 1 (`LandingPage.tsx:39` static dev-sample sentence) |

## Detailed Findings

1. **[MEDIUM — FIXED] Local filesystem path exposed in `/health`:** `GET /health` returned the full local Windows path in `cog_path`. Fixed to return filename only (`CFG.cog_path.name`).
2. **[MEDIUM — FIXED] Unbounded POST request body size:** `POST /stats/polygon` accepted a 3 MB padded JSON body with `200 OK`. Added a `1 MiB` (`CANOPY_MAX_REQUEST_BYTES`) middleware returning structured `413 payload_too_large`.
3. **[MEDIUM — FIXED] Earth Engine project ID in 13 inherited pipeline files:** Replaced with `your-gee-project-id` on `integrated-ui` (0 occurrences in `canopy-app/`). Full git history scan confirmed **0 real secrets** (`sk_`, `AIza`, `ghp_`, `AKIA`, private keys).
4. **[MEDIUM — OPEN / USER DECISION] Public deployment governance:**
   - Repo `Richard-07-tech/canopy-V5` is **Public** with **no `LICENSE` file**.
   - `canopy-app/frontend/LandingPage.tsx:40` contains personal emails and phone numbers.
   - GADM 4.1 is non-commercial/no-redistribution; OSM public tile servers and Esri World Imagery have public-deployment usage limits (see `docs/LICENSES_AND_ATTRIBUTION.md`).
5. **[LOW — FIXED] `affine 3.0` `PendingDeprecationWarning` in `zonal.py:101`:** Replaced `*` with `@`.
6. **[LOW — FIXED] Stale `<local-path>` example in `docs/API.md:57`:** Updated to filename only.
7. **[LOW — OPEN] Static copy in `LandingPage.tsx:39`:** Says *"This dev build serves 14 sample tiles."* even in production mode (left unchanged per no-UI-edit rule; workspace banner checks `health?.dev_sample` dynamically).

## Dependency & Contract Checks
- **`openapi.json`:** Live `/openapi.json` matches `docs/openapi.json` identically (all 13 routes).
- **Security probes (A3):** NaN, Infinity, out-of-range, 3D coords, empty coords, wrong geometry types, `GeometryCollection`, deeply nested JSON, malformed JSON, wrong content type, path traversal, and disallowed CORS origins all returned clean structured `4xx` responses with **0 stack traces** and **0 local paths**.
- **`npm audit --omit=dev`:** `0` production vulnerabilities.
- **`pip-audit`:** 0 known vulnerabilities in all 10 pinned application packages (fastapi, uvicorn, rasterio, shapely, numpy, pandas, pillow, pydantic, httpx, pytest); venv bootstrap `pip==25.3` has 5 advisories (`PYSEC-2026-1796`, `-2875`, `-2876`, `-196`, `-3721`, fixed in `pip>=26.2`).
