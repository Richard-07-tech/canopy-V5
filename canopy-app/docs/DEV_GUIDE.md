> Integration update: circle/polygon endpoints are implemented in `backend/api/zonal.py`. Read `AREA_API.md` and `REFERENCE_AUDIT.md` for the final contract and calculation choices. The design suggestions below are retained as original context.

# Developer Guide: Spatial Indexing, Circle Search & Polygon/Freehand Area Aggregation

## 1. How the Current Backend Reads the COG
- **Single handle + lock:** `backend/api/main.py` opens `CFG.cog_path` once in `_load_india_v6()` and guards reads with `STATE["cog_lock"]`.
- **Windowed overview reads:** See `get_stats()` in `backend/api/main.py` (`window_from_bounds(...)`, `out_shape=(out_h, out_w)`, `Resampling.average`) and `pixel_area_km2_per_row()`.
- **Scale error selection:** `get_stats()` selects `cell_250m` (`<1 km`), `block_1km` (`1–5.3 km`), `block_0p25deg` (`5.3–55.5 km`), or `tile_1deg` (`>=55.5 km` or `>1°`) from `STATE["error_by_scale"]` (dominant region if `>=75%` of mapped area, else pooled `overall`).

## 2. Suggested API Contracts (Design Notes — Not Yet Implemented)

### `POST /stats/polygon`
- **Request:** GeoJSON `Polygon` or `MultiPolygon` (holes allowed) in `EPSG:4326`.
- **Limits & Validation:** Max `2,000` vertices, max area `25.0 sq deg` (~`300,000 km²`, return `400 bbox_too_large`), repair self-intersections with `shapely.make_valid(geom)`, clip to India (`STATE["india_prep"]`) when boundaries are loaded.
- **Freehand drawings:** Simplify on the client (Douglas–Peucker tolerance `~0.0005°` ≈ 50 m) and send to `POST /stats/polygon`.

### `POST /stats/circle`
- **Request:** `{"lat": float, "lon": float, "radius_km": float}` (cap `radius_km <= 250.0`, return `400` if exceeded).
- **Geometry:** Build a 64-vertex geodesic/cosine-corrected polygon around `(lon, lat)` and delegate to the same polygon zonal-stats core.

### Shared Response Shape (Keep All Honesty Fields!)
```json
{
  "data_version": "v6",
  "shape_area_km2": 1234.5,
  "tree_cover_area_km2": 890.2,
  "mean_agb_mg_ha": 112.4,
  "total_carbon_mt_c": 4.703,
  "total_co2e_mt": 17.26,
  "mapped_tile_coverage_pct": 85.0,
  "predicted_without_local_gedi_pct": 0.0,
  "steep_extrapolated_share": 0.12,
  "typical_error_at_this_scale": {
    "scale_used": "block_0p25deg",
    "region_used": "western_ghats",
    "rmse_mg_ha": 12.39,
    "rmse_pct": 12.5,
    "basis": "vs_gedi_heldout",
    "low_n": false
  },
  "bias_not_removed_by_averaging": true,
  "level_caveat": "...",
  "caveats": ["..."],
  "warnings": []
}
```
- **Partial coverage / outside India:** Never silently treat missing/outside-India area as `0 Mg/ha`. Compute `mean_agb_mg_ha` and `total_carbon_mt_c` only over valid tree-cover pixels inside the mapped India portion, report `mapped_tile_coverage_pct`, and add a warning whenever `mapped_tile_coverage_pct < 100`.

## 3. Pixel-Inclusion Rules & Edge Cases
- **Recommendation:** Use **pixel-centre containment** (`rasterio.features.geometry_mask(..., all_touched=False)` or `shapely` pixel centres) for shapes `>= 1 km²`, and fall back to **`all_touched=True`** (or single-pixel `/agb` sampling at centroid) for tiny shapes smaller than 1 pixel (`< 0.0625 km²`). Area-weighted partial pixels are unnecessary at 250 m given ±37% cell noise.
- **Edge cases to handle:** Shapes crossing 1° tile edges (tested by `02_large_circle_cross_tile.geojson` and `05_thin_diagonal_polygon.geojson`), interior holes (`04_irregular_polygon_with_hole.geojson`), self-intersections (`make_valid`), all-nodata shapes (return `tree_cover_area_km2 = 0`, `mean_agb_mg_ha = null`), and shapes partly outside coverage (`06_partly_outside_sample.geojson`).

## 4. Performance & Spatial Indexing Guidance
- **Windowed reads:** Always crop the COG to `poly.bounds` first (`window_from_bounds`); never read the full raster.
- **Overviews for large shapes:** If `max(win.width, win.height) > 512`, read at `out_shape <= 512` (`Resampling.average`) for fast `<100 ms` responses.
- **Spatial indexing:** Replace linear scans in `_find_tile()` and `_find_state()` with `shapely.STRtree` built once at startup over tile footprints and state polygons, paired with `shapely.prepared.prep()` geometries.
- **Thread safety:** Keep COG reads inside `STATE["cog_lock"]` (or open one dataset per worker thread via `threading.local()`).

## 5. Testing Plan & Golden Values
- 6 GeoJSON test shapes live in `data_sample/sample_shapes/` (small circle, large cross-tile circle, simple polygon, polygon with hole, thin diagonal, partly-outside polygon).
- Run `python scripts/make_zonal_reference.py` to inspect the slow, obviously-correct reference implementation; its outputs are saved in `docs/golden_zonal_results.json`.
- **Target tolerances vs `docs/golden_zonal_results.json`:**
  - Native 250 m implementation: `mean_agb_mg_ha` within **`±0.5 Mg/ha`**, `tree_cover_area_km2` within **`±1.0%`**, `total_carbon_mt_c` within **`±1.5%`**.
  - Overview-downsampled implementation (large shapes): `mean_agb_mg_ha` within **`±1.5%`**, `tree_cover_area_km2` within **`±3.0%`**, `total_carbon_mt_c` within **`±3.5%`**.
