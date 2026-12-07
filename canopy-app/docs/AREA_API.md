# Area analysis API (additive)

The existing endpoints and response fields remain in place. Base URL: `http://127.0.0.1:8011`. The authoritative interactive schema is `/docs`; `docs/openapi.json` is regenerated from this build.

## POST /stats/circle

```json
{"lat":11.45,"lon":76.45,"radius_km":5}
```

Latitude ±85, longitude ±180, finite numbers only, radius >0 and ≤250 km. A 128-vertex spherical destination-point circle is analysed. The shared 25-square-degree bbox cap still applies, so a maximum-radius circle can exceed that cap at some latitudes.

## POST /stats/polygon

Accepts a raw GeoJSON Polygon/MultiPolygon, a GeoJSON Feature with polygon geometry, or `{ "geometry": ... }`. Coordinates are `[longitude, latitude]` in EPSG:4326. Interior rings exclude holes. GeometryCollections and non-area geometries are rejected. Maximum 2,000 coordinate pairs, finite 2D coordinates, and bbox area ≤25 square degrees. Self-intersections are repaired with Shapely `make_valid`; a warning and the actual repaired geometry are returned.

```json
{"type":"Polygon","coordinates":[[[76.3,11.3],[76.5,11.3],[76.5,11.5],[76.3,11.5],[76.3,11.3]]]}
```

## Response

- `data_version`, `dev_sample`, analysed `geometry`, `bbox`.
- `shape_area_km2`, `mapped_area_km2`, `covered_fraction` (0–1), `mapped_tile_coverage_pct` (0–100).
- `tree_cover_area_km2`, `tree_cover_pixels`, `mean_agb_mg_ha` (null if no valid tree-cover cells), `total_carbon_mt_c`, `total_co2e_mt`.
- `predicted_without_local_gedi_pct`, `extrapolated_coverage_pct`: percentages of mapped geometry area, not shares of carbon.
- `steep_extrapolated_share`: fraction of available Himalayan tree-cover area with slope >30°, null when no usable slope sample exists; `slope_share_basis` states the denominator. Missing slope files generate an explicit warning and conservative Lower confidence.
- `confidence_tier`: conservative worst regional tier, capped for predictions without local GEDI, extrapolation and steep terrain.
- `typical_error_at_this_scale`: scale, dominant region (≥75% mapped area, otherwise pooled overall), RMSE, percent of mean, validation basis and low-n flag. No coarse-scale R².
- `estimate_label`, `bias_not_removed_by_averaging`, `level_caveat`, `caveats`, `warnings`, `method`.
- Circle responses also return the submitted `circle` parameters.

Calculations clip to India when boundaries are loaded, then intersect available mapped tiles. Mean biomass uses valid tree-cover cells only; missing/outside coverage is never zero-filled. Carbon is `sum(AGB * latitude-adjusted pixel km² * 100 * 0.47) / 1e6`; CO₂e uses the existing 3.67 factor. Shapes below 1 km² weight intersected pixel fractions. Larger shapes use native pixel-centre inclusion. Processing streams ≤512×512 chunks under the existing raster lock. Existing GET /stats behaviour is unchanged.

## Errors

Uses the same versioned error envelope as existing API endpoints. `400 invalid_geometry`, `400 too_many_vertices`, `400 bbox_too_large`, `404 outside_dev_sample` / `outside_coverage`, `422 validation_error`, `503 service_unavailable`. An all-nodata shape within mapped coverage returns 200 with zero valid tree-cover area, **null mean**, and a clear warning. Cancellation stops the browser request; an already-running bounded server calculation may finish.

## Client behaviour

A 60-second timeout, abort on replacement/clear/unmount, and request sequencing prevent stale results from overwriting a later selection. Drawing paths are previewed without changing analysis values. Freehand simplification uses 1.5 display pixels; exported GeoJSON is the actual analysed shape. Failed requests show their server message. Coordinate-based circles offer an accessible alternative to pointer drawing.
