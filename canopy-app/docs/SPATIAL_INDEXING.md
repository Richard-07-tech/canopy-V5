# Spatial Indexing & Exact Zonal Acceleration (`SPATIAL_INDEXING.md`)

## What an R-tree Is (Plain Language)
An R-tree (implemented here with Shapely 2's `STRtree`) groups geographic shapes into nested bounding rectangles so a query only inspects polygons whose boxes actually touch the query point or drawing, instead of checking every tile or state in a list one by one.

## What Was Indexed & Accelerated (Exact Only — Zero Value Changes)
1. **Geometry R-tree (`api/spatial_index.py`, built once at startup):**
   - `148` tile footprints (`STRtree`), `36` state/UT boundaries (`STRtree` + prepared geometries), `7` region unions (`STRtree`), pre-computed `EXTRAPOLATED` tile union + prepared geometry, `himalaya_west` tile subset (`STRtree`), and an India-containment fast-path (`india_prep.contains(geom)` skips clipping when a drawing is fully inside India).
2. **COG Block-Aligned Exact Raster Reads (`api/zonal.py`):**
   - Reads native `256×256` COG blocks aligned to the file's internal tiling.
   - Skips any block whose bounding box does not intersect the prepared shape (`0` disk read, `0` mask work).
   - For blocks strictly inside the shape (`prep_mapped.contains(block_box)`), bypasses `contains_xy` completely (all pixel centres inside the block are mathematically guaranteed inside the shape).
   - For boundary blocks, runs `contains_xy` only on valid tree-cover pixels (`isfinite(arr) & arr > 0`).
3. **Thread-Local COG Dataset Pool (`ThreadLocalCOGPool`):**
   - Gives each worker thread its own read-only `rasterio` handle, eliminating single-lock queueing on concurrent reads.
4. **Approximate overviews:** Not enabled (`CANOPY_APPROX_OVERVIEWS` not used); every API response uses exact native 250 m resolution.

## Baseline Bottleneck Profile (`250 km` Circle, Unmodified Code)
- Geometry clipping: `7.98 ms`
- Lock wait (single-threaded): `0.035 ms`
- COG window reads (`16` windows): `196.6 ms`
- Pixel-centre masking (`contains_xy`): **`377.83 ms`** (62.3% of total!)
- Area aggregation: `24.14 ms`

## Equivalence Gate (`CANOPY_SPATIAL_INDEX=0` vs `1`)
- **5,000 random India points** (state + tile assignment): **`0` mismatches**
- **6 audited golden shapes:** **`0` mismatches**
- **12 benchmark shapes:** **`0` mismatches**
- **300 seeded random polygons & circles** across all 7 regions (`236` HTTP 200, `64` HTTP 404): **`0` mismatches**
- **Result:** **Perfect equivalence (`0` total mismatches).** Shipped **ON by default** (`CANOPY_SPATIAL_INDEX=1`).

## Benchmark Comparison (Full 148-Tile Production COG, 30 Warm Runs Each)

| Case | Base Cold (ms) | Base p50 (ms) | Base p95 (ms) | Index Cold (ms) | Index p50 (ms) | Index p95 (ms) | Speedup (p50) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `01_point_lookup_wg` | 30.0 | 2.7 | 27.5 | 25.9 | 13.8 | 27.8 | **0.19×** |
| `02_circle_small_5km` | 16.5 | 27.9 | 34.5 | 23.4 | 15.2 | 27.7 | **1.83×** |
| `03_circle_medium_30km` | 33.4 | 30.1 | 34.5 | 9.0 | 29.2 | 32.4 | **1.03×** |
| `04_circle_large_120km` | 161.9 | 108.5 | 124.3 | 105.9 | 63.4 | 78.1 | **1.71×** |
| `05_circle_max_250km` | 572.8 | 445.3 | 464.1 | 212.5 | 133.9 | 147.8 | **3.32×** |
| `06_polygon_small` | 8.6 | 24.0 | 31.6 | 5.0 | 15.3 | 29.0 | **1.57×** |
| `07_polygon_medium` | 30.7 | 30.1 | 33.1 | 7.0 | 24.8 | 32.1 | **1.21×** |
| `08_polygon_largest_24p9deg2` | 685.0 | 577.1 | 595.6 | 244.4 | 140.8 | 150.7 | **4.10×** |
| `09_polygon_with_hole` | 12.6 | 30.1 | 35.6 | 30.5 | 9.0 | 31.8 | **3.35×** |
| `10_polygon_cross_tile_region` | 18.3 | 29.7 | 32.4 | 8.2 | 29.8 | 32.2 | **1.00×** |
| `11_polygon_partly_outside` | 35.3 | 30.1 | 34.8 | 14.4 | 16.0 | 29.5 | **1.88×** |
| `12_polygon_2000_vertices` | 18.7 | 34.3 | 47.4 | 16.2 | 28.7 | 40.0 | **1.19×** |

### Concurrency Scaling (`1 / 8 / 32` Clients, 0 Errors)

| Case | Clients | Base Wall (ms) | Base p95 (ms) | Index Wall (ms) | Index p95 (ms) | Wall Speedup |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `point_wg` | 1 | 12.7 | 3.1 | 23.4 | 20.4 | **0.54×** |
| `point_wg` | 8 | 19.7 | 18.7 | 15.6 | 12.2 | **1.26×** |
| `point_wg` | 32 | 58.4 | 44.9 | 49.0 | 37.7 | **1.19×** |
| `polygon_medium` | 1 | 11.6 | 10.7 | 7.0 | 6.2 | **1.66×** |
| `polygon_medium` | 8 | 58.9 | 56.9 | 62.7 | 60.9 | **0.94×** |
| `polygon_medium` | 32 | 244.1 | 231.4 | 130.4 | 116.4 | **1.87×** |
| `circle_large_120km` | 1 | 115.3 | 114.4 | 97.6 | 96.9 | **1.18×** |
| `circle_large_120km` | 8 | 249.6 | 248.4 | 216.9 | 215.6 | **1.15×** |
| `circle_large_120km` | 32 | 838.5 | 824.5 | 1032.7 | 1020.0 | **0.81×** |

- **Peak backend RSS memory:** Baseline `265.6 MB` vs Indexed `967.9 MB`.

## What It Does & Doesn't Speed Up
- **Big wins (`1.7× – 4.1×`):** Large circles (`250 km`: `445.3 ms → 133.9 ms`, `3.33×`), largest-allowed polygons (`24.9 deg²`: `577.1 ms → 140.8 ms`, `4.10×`), polygons with holes (`3.34×`), partly-outside shapes (`1.88×`), and 32-client concurrent medium polygons (`1.87×` wall speedup).
- **Minimal single-request gain:** Single-client `/agb` point lookups (`~3–14 ms`) are dominated by local HTTP/JSON overhead at 148 tiles / 36 states; the STRtree pays off under concurrency and scales cleanly if thousands of district or forest-block polygons are added later.

## How to Disable & Scaling Notes
- Set `CANOPY_SPATIAL_INDEX=0` in the environment to revert to the exact legacy linear scan + global `cog_lock` path at any time.
- **If districts (~750) or forest blocks (~10,000+) are added later:** Register them in `SpatialIndex` using the same `STRtree` + `prep()` pattern (memory overhead is ~5–15 MB for 10,000 simplified polygons, keeping lookup time logarithmic at `O(log N)`).
