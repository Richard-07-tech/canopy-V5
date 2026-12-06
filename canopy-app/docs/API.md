# Canopy India v6 — Backend API Documentation

**Base URL (local):** `http://127.0.0.1:8011`  
**Data version:** `v6` (returned in every JSON body as `"data_version": "v6"` and in HTTP response header `X-Canopy-Data-Version: v6`).  
**OpenAPI schema:** [openapi.json](./openapi.json) (interactive docs at `http://127.0.0.1:8011/docs`).

---

## Error Format

Every error response (`400`, `404`, `422`, `500`, `503`) uses the same JSON envelope (never raw stack traces):

```json
{
  "data_version": "v6",
  "detail": {
    "error": "outside_india",
    "message": "Point (5.0000, 70.0000) is outside India's national boundary (GADM 4.1).",
    "warnings": [
      "Outside India national boundary."
    ]
  }
}
```

### Error Codes
| HTTP | `detail.error` | Meaning |
| :--- | :--- | :--- |
| `400` | `outside_india` | Coordinate is outside India's national boundary (GADM 4.1). |
| `400` | `invalid_bbox` / `missing_bbox` | Malformed or inverted bounding box. |
| `400` | `bbox_too_large` | `/stats` bounding box exceeds the 25 sq deg area limit. |
| `400` | `empty_batch` / `batch_too_large` | `/agb/batch` has 0 or >100 points. |
| `404` | `outside_coverage` | Coordinate is inside India, but outside the 148 mapped v6 tiles. |
| `422` | `non_forest` | Inside a mapped tile, but the 250 m cell has no ESA WorldCover tree cover. |
| `422` | `validation_error` / `invalid_coordinates` | Missing/invalid query parameters or out-of-range lat/lon. |
| `503` | `service_unavailable` | Data files failed to load. |

---

## Endpoints

### 1. `GET /health`
Returns service health, data version, loaded COG path, tile count, state count, and v6 national (partial-coverage) summary.

**Example Request:**
```http
GET /health
```

**Example Response (`200 OK`):**
```json
{
  "status": "healthy",
  "data_version": "v6",
  "mode": "india_v6",
  "model_version": "india_v6_regional_cog",
  "cog_path": "<local-path> V5\\india\\outputs\\india_combined_biomass_mosaic_v6_cog.tif",
  "cog_found": true,
  "tile_count": 148,
  "covered_tiles": 148,
  "states_loaded": 36,
  "grid_resolution_m": 250,
  "tree_cover_area_km2": 546934.2,
  "total_carbon_mt_c": 2822.06,
  "total_co2e_mt": 10356.96,
  "mean_tree_cover_agb_mg_ha": 109.78
}
```

---

### 2. `GET /agb`
Sample 250 m above-ground biomass, carbon, CO₂e, uncertainty, training provenance, warnings, and caveats at a single WGS84 coordinate.

**Query Parameters:**
- `lat` (float, required, `-90..90`)
- `lon` (float, required, `-180..180`)

**Example Request:**
```http
GET /agb?lat=13.35&lon=75.45
```

**Example Response (`200 OK`):**
```json
{
  "data_version": "v6",
  "agb_mg_ha": 106.68,
  "carbon_t_ha": 50.14,
  "co2e_t_ha": 184.02,
  "carbon_tons_per_ha": 50.14,
  "co2_equivalent_tons_per_ha": 184.02,
  "typical_error_mg_ha": 38.1,
  "error_by_scale": {
    "cell_250m": { "rmse": 38.1, "pct": 40.3, "n": 116485, "low_n": false },
    "block_1km": { "rmse": 26.97, "pct": 23.1, "n": 3337, "low_n": false },
    "block_0p25deg": { "rmse": 15.22, "pct": 23.6, "n": 177, "low_n": false },
    "tile_1deg": { "rmse": 11.26, "pct": 16.8, "n": 15, "low_n": false }
  },
  "model_spread_mg_ha": null,
  "region": "south_india",
  "region_label": "South India",
  "tile_id": "N13_E75",
  "model_type": "hist_gbr (South India + Western Ghats)",
  "state": "Karnataka",
  "state_status": "PARTIAL",
  "confidence_tier": "Higher confidence",
  "confidence_explanation": "Explains about 47% of the cell-to-cell variation in tiles the model hadn't seen.",
  "loto_r2": 0.4716,
  "loto_rmse": 38.1,
  "cv_1deg_rmse": 40.46,
  "training_data": "local_gedi",
  "extrapolation_flag": null,
  "slope_deg": null,
  "level_note": "Levels are GEDI-calibrated; independent global maps (ESA CCI) and field inventories read lower.",
  "warnings": [
    "State 'Karnataka' has partial tile coverage (56.9%): state-level totals reflect covered area only."
  ],
  "caveats": [
    "Accurate for regional patterns; individual 250 m cells can be off by tens of Mg/ha.",
    "Counts all tree cover (ESA WorldCover), which can include plantations and orchards.",
    "Above-ground biomass only; roots and soil organic carbon are not included."
  ],
  "grid_cell_lat": 13.35009,
  "grid_cell_lon": 75.45062,
  "distance_to_cell_m": 68.2
}
```

---

### 3. `POST /agb/batch`
Query up to **100** coordinates in one request. Each point is evaluated independently; a bad point never fails the whole batch.

**Request Body:**
```json
{
  "points": [
    { "lat": 13.35, "lon": 75.45 },
    { "lat": 5.0, "lon": 70.0 }
  ]
}
```

**Example Response (`200 OK`):**
```json
{
  "data_version": "v6",
  "count": 2,
  "succeeded": 1,
  "failed": 1,
  "results": [
    {
      "index": 0,
      "lat": 13.35,
      "lon": 75.45,
      "ok": true,
      "data": {
        "data_version": "v6",
        "agb_mg_ha": 106.68,
        "carbon_t_ha": 50.14,
        "co2e_t_ha": 184.02,
        "typical_error_mg_ha": 38.1,
        "region": "south_india",
        "confidence_tier": "Higher confidence",
        "training_data": "local_gedi",
        "extrapolation_flag": null
      }
    },
    {
      "index": 1,
      "lat": 5.0,
      "lon": 70.0,
      "ok": false,
      "status_code": 400,
      "error": {
        "error": "outside_india",
        "message": "Point (5.0000, 70.0000) is outside India's national boundary (GADM 4.1).",
        "warnings": ["Outside India national boundary."]
      }
    }
  ]
}
```

---

### 4. `GET /stats`
Fast zonal statistics over a bounding box using COG overviews and true geodesic pixel area at latitude. Maximum allowed bounding box area is `25.0` sq deg (larger boxes return `400 bbox_too_large`).

**Query Parameters:**
- `bbox` (string, required): `minLon,minLat,maxLon,maxLat`

**Example Request:**
```http
GET /stats?bbox=75.2,13.1,75.8,13.6
```

**Example Response (`200 OK`):**
```json
{
  "data_version": "v6",
  "bbox": [75.2, 13.1, 75.8, 13.6],
  "bbox_area_km2": 3611.1,
  "tree_cover_area_km2": 3456.08,
  "mean_agb_mg_ha": 127.47,
  "total_carbon_mt_c": 20.7064,
  "total_co2e_mt": 75.9925,
  "mapped_tile_coverage_pct": 100.0,
  "predicted_without_local_gedi_pct": 0.0,
  "typical_error_at_this_scale": {
    "scale_used": "tile_1deg",
    "region_used": "south_india",
    "rmse_mg_ha": 11.26,
    "rmse_pct": 16.8,
    "basis": "vs_gedi_heldout",
    "low_n": false
  },
  "bias_not_removed_by_averaging": true,
  "level_caveat": "Canopy is calibrated to GEDI L4A. Pattern across India agrees with the independent ESA CCI biomass map (r about 0.88 at 100 km), but absolute levels are about 2x ESA's. GEDI itself reads about 1.8x ESA CCI. Forest Survey of India inventory figures are also lower than GEDI-based estimates, so treat absolute biomass and carbon totals as upper-range, GEDI-calibrated values, not field-verified.",
  "steep_extrapolated_share": 0.115,
  "caveats": [
    "Accurate for regional patterns; individual 250 m cells can be off by tens of Mg/ha.",
    "Counts all tree cover (ESA WorldCover), which can include plantations and orchards.",
    "Above-ground biomass only; roots and soil organic carbon are not included."
  ]
}
```

---

### 5. `GET /agb/region`
Returns a downsampled grid of tree-cover cells inside a bounding box (kept for backwards compatibility with legacy map overlays).

**Query Parameters:** `bbox=minLon,minLat,maxLon,maxLat` (or `min_lat`, `min_lon`, `max_lat`, `max_lon`), `max_dim` (`10..120`, default `80`).

---

### 6. `GET /tiles/{z}/{x}/{y}.png`
Slippy-map 256×256 RGBA PNG heatmap tiles (Web Mercator `EPSG:3857`, zoom `0..14`), cached in memory and served with `Cache-Control: public, max-age=3600`.

---

### 7. `GET /states` & `GET /states/geojson`
- `GET /states`: Per-state v6 table (36 normalised GADM 4.1 states/UTs) with `tree_cover_area_km2`, `mean_agb_mg_ha`, `total_carbon_mt_c`, `total_co2e_mt`, `coverage_pct`, `status` (`COMPLETE` / `PARTIAL` / `UNCOVERED`), and `partial` boolean.
- `GET /states/geojson`: Simplified GADM 4.1 state boundary polygons with matching normalised state names and status properties.

**Example `/states` snippet (`200 OK`):**
```json
{
  "data_version": "v6",
  "boundary_source": "GADM 4.1",
  "total_states": 36,
  "summary": {
    "forest_area_km2": 546934.2,
    "agb_mean": 109.78,
    "total_carbon_mt_c": 2822.06,
    "total_co2e_mt": 10356.96
  },
  "states": [
    {
      "state": "Odisha",
      "state_area_km2": 156190.3,
      "tree_cover_area_km2": 64961.4,
      "mean_agb_mg_ha": 82.24,
      "total_carbon_mt_c": 251.1,
      "total_co2e_mt": 921.54,
      "coverage_pct": 81.7,
      "status": "COMPLETE",
      "partial": false
    }
  ]
}
```

---

### 8. `GET /coverage`
GeoJSON `FeatureCollection` of all **148** mapped 1°×1° tile footprints across 7 regions. Each feature includes `tile_id`, `region`, `region_label`, `confidence_tier`, `export_type` (`features_gedi` or `features_only`), and `extrapolation_flag` (`WITHIN_TRAINING_RANGE`, `EXTRAPOLATED`, or `null` for GEDI-trained tiles).

---

### 9. `GET /meta` & `GET /regions`
- `GET /meta`: Single metadata payload with `data_version`, `sources`, `methods`, `limitations`, `regions`, `confidence_rules`, `units`, `caveats`, `error_basis` (`"vs_gedi_heldout"`), `how_to_read`, `error_by_scale` (no coarse-scale R²), `reference_comparison` (per-region and overall Canopy vs unfiltered GEDI vs ESA CCI 2020 v6 means, ratios, tile counts, and `r ≈ 0.88`), `level_caveat`, and `known_biases`.
- `GET /regions`: Standalone 7-region validation table (`name`, `label`, `model_type`, `loto_r2`, `loto_rmse`, `confidence_label`, `tiles`, `has_local_gedi`).

---

## Field Definitions & Units

| Field | Unit / Type | Description |
| :--- | :--- | :--- |
| `agb_mg_ha` | Mg/ha | Above-ground dry biomass density per hectare. |
| `carbon_t_ha` | t C/ha | Above-ground carbon stock (`agb_mg_ha * 0.47`). |
| `co2e_t_ha` | t CO₂e/ha | CO₂ equivalent (`carbon_t_ha * 3.67`). |
| `typical_error_mg_ha` | Mg/ha | Held-out spatial CV RMSE for the region's model. |
| `model_spread_mg_ha` | Mg/ha or `null` | Per-tree RF standard deviation (`null` for HistGBR regions such as `south_india`, `dry_deciduous`, `northern_western_ghats`). |
| `loto_r2` | unitless | Leave-one-tile-out R² on held-out GEDI tiles. |
| `training_data` | string | `"local_gedi"` or `"predicted_without_local_gedi"`. |
| `extrapolation_flag` | string or `null` | `null` for GEDI-trained tiles; `"WITHIN_TRAINING_RANGE"`, `"EXTRAPOLATED"`, or `"STRONGLY_EXTRAPOLATED"` for features-only tiles. |
| `tree_cover_area_km2` | km² | Mapped tree-cover area computed using true pixel area at latitude. |
| `total_carbon_mt_c` | Mt C | Million tonnes of above-ground carbon. |
| `total_co2e_mt` | Mt CO₂e | Million tonnes of CO₂ equivalent. |

---

## What a Frontend Should Always Show

To present Canopy data honestly to users, any frontend consuming this API should always display:

1. **Typical error (`± typical_error_mg_ha` Mg/ha)** right alongside the point AGB estimate—never present a single pixel value as exact.
2. **Confidence label (`confidence_tier`) paired with held-out `loto_r2`** (e.g., *"Higher confidence · LOTO R² = 0.47"*), respecting the capped labels on features-only and extrapolated tiles.
3. **`training_data` note** whenever `training_data === "predicted_without_local_gedi"` (and badge `extrapolation_flag` when it is `EXTRAPOLATED`).
4. **All `warnings` and `caveats`** returned by `/agb` and `/stats` (including steep Himalayan slope warnings and partial-state warnings).
5. **"Tree-cover area" wording** (not "forest area")—ESA WorldCover tree cover includes plantations, orchards, and agroforestry.
6. **PARTIAL-state handling** in `/states`: clearly badge any state where `status === "PARTIAL"` (`coverage_pct < 80%`) and explain that totals only cover the mapped tiles, not the entire state.


## Integrated drawing API

POST `/stats/polygon` and `/stats/circle` are now implemented. See [AREA_API.md](AREA_API.md) for shape contracts and [REFERENCE_AUDIT.md](REFERENCE_AUDIT.md) for the native pixel-centre reference correction.
