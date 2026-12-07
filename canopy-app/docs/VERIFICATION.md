# Verification record

## Executed

- Fresh backend virtual environment: Python 3.14.3, macOS ARM64; all original dependency pins installed. Python 3.11 installation correctly failed because NumPy 2.5.5 requires 3.12+; README corrected.
- `npm ci` and production `tsc` + Vite build passed.
- Original + new API suite: **35 passed, 4 skipped** in sample mode. The four skips require full production data and remain unchanged. New cases cover all six native-resolution geometry references, circle, holes, MultiPolygon, invalid and oversized shapes, repair, outside sample, tiny shapes, nodata/null mean, vertex cap, extrapolation and steep slope.
- Independent pixel-by-pixel reference audit reproduces the new endpoint's exact pixel counts and rounded carbon totals for all six shapes.
- Live API/frontend on isolated localhost ports 8011/5179: health ready, 14-tile sample badge, biomass tiles rendered, sample circle result, a manually clicked irregular polygon, and a two-click circle all returned real results.
- Existing Kerala point inspector returned 90.7 Mg/ha with typical error, confidence, model spread, caveats and metadata. About us shows the correct two portraits.
- Freehand drag event handling and rejection of a straight/too-short gesture checked in browser. The automation interface supports straight drags only; a curved freehand loop has not been visually exercised end-to-end. Polygon backend geometry processing is covered independently.
- Production npm dependency audit: zero reported vulnerabilities (`npm-audit-production.json`). Existing development-tool dependency advisories were not auto-upgraded during this task; the Vite server is bound to loopback for local development.

## Limits

No full 16 GB production dataset, production-scale latency certification, Windows execution, mobile pointer drawing test, or public deployment was performed. A cancelled browser request does not interrupt an already-running native server calculation. Third-party background map tiles require internet. GADM files are downloaded locally for validation but excluded from the shareable archive. No claim of zero CPU use or universally lag-free animation is made.

## Feature preservation

The incoming merged v6 frontend retained point queries, coordinate inputs, map navigation, raster/coverage/state layers, satellite toggle, state search/filter/sort/CSV, methods/scale errors/reference comparisons, JSON point export, light/dark mode, offline states, project story, motion control, team contacts/photos and branding. New drawing controls are additive. The scientific backend's existing endpoints and tests are preserved.

- Paired launcher tested on alternate ports 8012/5180: startup health readiness, coordinated API URL/CORS and Ctrl+C cleanup passed; both ports were closed afterwards.
- Archive CRC check, forward-slash paths, size cap and byte-for-byte original science-input hashes passed.
