# Pull Request: `spatial-index` → `integrated-ui`

## Summary
Adds an exact Shapely 2 `STRtree` spatial index, COG block-aligned raster chunk skipping with interior-block mask bypass, and a thread-local `rasterio` COG handle pool — delivering **1.7×–4.1× faster zonal queries** on the full 148-tile India v6 COG with **0 scientific value changes** (`0` mismatches across `5,318` equivalence tests).

Also adds permanent correctness invariant & fuzz tests (`backend/tests/test_invariants.py`), reproducible benchmarks (`benchmarks/`), full-load/E2E/mobile/accessibility verification, and human phone testing guide (`docs/MANUAL_TESTS.md`).

## Key Changes
- **Spatial index (`canopy-app/backend/api/spatial_index.py`):** Startup-built `STRtree` + prepared geometries over all 148 tiles, 36 states/UTs, 7 region unions, precomputed `EXTRAPOLATED` tile union, `himalaya_west` tiles, and India-containment fast-path.
- **Exact raster acceleration (`canopy-app/backend/api/zonal.py`):** Native `256×256` COG-block-aligned window iteration, skipping non-intersecting blocks, bypassing `contains_xy` on strictly interior blocks, and filtering valid tree-cover pixels before boundary masking; thread-local `rasterio` handles (`ThreadLocalCOGPool`) replace the single global `cog_lock`.
- **Feature flag (`CANOPY_SPATIAL_INDEX`):** Default `1` (ON). Set `CANOPY_SPATIAL_INDEX=0` to revert to the exact legacy linear scan + global lock at any time.
- **Pure ASGI body-size middleware (`canopy-app/backend/api/main.py`):** Replaced `BaseHTTPMiddleware` body read with `RequestSizeLimitMiddleware` so real HTTP `POST` streams are never consumed.
- **Tests & Docs:** `tests/test_invariants.py` (9 permanent invariants + 500-request fuzz), `benchmarks/bench_zonal.py`, `benchmarks/baseline.json`, `benchmarks/indexed.json`, `benchmarks/load_test.json`, `docs/SPATIAL_INDEXING.md`, `docs/MANUAL_TESTS.md`.

## Verification Evidence
- **Equivalence gate (`CANOPY_SPATIAL_INDEX=0` vs `1`):** `0` mismatches across `5,000` random India points + `6` audited golden shapes + `12` benchmark shapes + `300` seeded random polygons & circles across all 7 regions.
- **Benchmarks (148-tile production COG, 30 warm runs):**
  - `250 km` circle: `445.3 ms → 133.9 ms` (**3.33× faster**)
  - Largest polygon (`24.9 deg²`): `577.1 ms → 140.8 ms` (**4.10× faster**)
  - Polygon with hole: `30.1 ms → 9.0 ms` (**3.34× faster**)
  - 32 concurrent medium polygons: wall `244.1 ms → 130.4 ms` (**1.87× faster**)
- **Pytest:** `48 passed, 0 failed` (`PROD + INDEX=1`), `48 passed, 0 failed` (`PROD + INDEX=0`), `43 passed, 5 skipped, 0 failed` (`SAMPLE + INDEX=1`).
- **60s Mixed Load Test:** `0` errors at 10 clients (`358.4 req/s`, `p95=56.9 ms`) and 30 clients (`291.6 req/s`, `p95=154.8 ms`); mid-flight client disconnect recovery `200 OK`.
- **Frontend E2E + Mobile + `axe-core`:** Desktop Chromium + mobile (`375×812`, `768×1024`) all green (`0` console errors, `0` failed API requests, `0` critical axe violations).

## Rollback
Set `CANOPY_SPATIAL_INDEX=0` in the backend environment, or close/revert this PR without touching `integrated-ui`.
