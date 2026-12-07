"""Generate 6 GeoJSON test shapes in data_sample/sample_shapes/ and compute
deliberately simple, obviously-correct pixel-centre reference zonal statistics
against data_sample/canopy_sample_cog.tif -> docs/golden_zonal_results.json.

Method:
- Read Band 1 (agb_mg_ha) over the shape's bounding box at native 250 m resolution.
- Test each pixel centre (lon, lat) against the polygon using shapely.prepared.prep(geom).contains().
- Compute true pixel area at each latitude row:
    area_km2(lat) = (|dlat| * 111.132) * (|dlon| * 111.320 * cos(radians(lat)))
- Include only valid tree-cover pixels (isfinite(agb) & agb > 0).
- Carbon (Mt C) = sum(agb * 0.47 * area_km2 * 100) / 1e6.
- Covered fraction = area(shape intersection mapped_sample_tiles) / area(shape).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window, from_bounds
from shapely.geometry import Point, Polygon, box, mapping
from shapely.ops import unary_union
from shapely.prepared import prep

PKG_ROOT = Path(__file__).resolve().parent.parent
COG_PATH = PKG_ROOT / "data_sample" / "canopy_sample_cog.tif"
SHAPES_DIR = PKG_ROOT / "data_sample" / "sample_shapes"
SAMPLE_TILES_JSON = PKG_ROOT / "data_sample" / "sample_tiles.json"
OUT_GOLDEN = PKG_ROOT / "docs" / "golden_zonal_results.json"


def make_circle_poly(center_lon: float, center_lat: float, radius_km: float, n_pts: int = 64) -> Polygon:
    dlat = radius_km / 111.132
    dlon = radius_km / (111.320 * math.cos(math.radians(center_lat)))
    angles = np.linspace(0.0, 2.0 * math.pi, n_pts, endpoint=False)
    coords = [(round(center_lon + dlon * math.cos(a), 6), round(center_lat + dlat * math.sin(a), 6)) for a in angles]
    coords.append(coords[0])
    return Polygon(coords)


def geom_area_km2(geom) -> float:
    if geom.is_empty:
        return 0.0
    lat = geom.centroid.y
    return float(geom.area * 111.132 * (111.320 * math.cos(math.radians(lat))))


def build_sample_shapes() -> dict[str, tuple[str, Polygon]]:
    return {
        "01_small_circle.geojson": (
            "Small 5 km circle inside Nilgiri/Wayanad (N11_E76)",
            make_circle_poly(76.45, 11.45, 5.0),
        ),
        "02_large_circle_cross_tile.geojson": (
            "Large 25 km circle crossing the E76/E77 and N11/N12 tile edges in the 3x3 block",
            make_circle_poly(76.95, 11.95, 25.0),
        ),
        "03_simple_polygon.geojson": (
            "Simple quadrilateral in Kodagu / Western Ghats (N12_E75)",
            Polygon([(75.35, 12.20), (75.75, 12.20), (75.75, 12.55), (75.35, 12.55), (75.35, 12.20)]),
        ),
        "04_irregular_polygon_with_hole.geojson": (
            "Irregular polygon with an interior hole in N11_E76",
            Polygon(
                shell=[
                    (76.20, 11.20), (76.65, 11.22), (76.72, 11.55),
                    (76.50, 11.72), (76.18, 11.60), (76.20, 11.20),
                ],
                holes=[[
                    (76.35, 11.35), (76.52, 11.35), (76.52, 11.50),
                    (76.35, 11.50), (76.35, 11.35),
                ]],
            ),
        ),
        "05_thin_diagonal_polygon.geojson": (
            "Thin diagonal corridor crossing from N10_E76 into N11_E77",
            Polygon([
                (76.60, 10.75), (76.66, 10.72),
                (77.25, 11.25), (77.19, 11.28),
                (76.60, 10.75),
            ]),
        ),
        "06_partly_outside_sample.geojson": (
            "Polygon straddling the northern edge of the 3x3 block (half in N12_E76, half outside sample in N13_E76)",
            Polygon([(76.30, 12.75), (76.75, 12.75), (76.75, 13.25), (76.30, 13.25), (76.30, 12.75)]),
        ),
    }


def main() -> None:
    SHAPES_DIR.mkdir(parents=True, exist_ok=True)

    sample_tiles = json.loads(SAMPLE_TILES_JSON.read_text(encoding="utf-8"))["sample_tiles"]
    tile_boxes = []
    for tid in sample_tiles:
        lat = float(int(tid[1:3]))
        lon = float(int(tid[5:7]))
        tile_boxes.append(box(lon, lat, lon + 1.0, lat + 1.0))
    sample_union = unary_union(tile_boxes)

    shapes = build_sample_shapes()
    golden = {
        "method": "native 250 m windowed read + shapely pixel-centre containment + true latitude pixel area (cos(lat))",
        "recommended_tolerance": {
            "mean_agb_mg_ha": "+/- 0.5 Mg/ha (or +/- 1.5% when using overview resampling on large shapes)",
            "tree_cover_area_km2": "+/- 1.0% (native pixel-centre) or +/- 3.0% (overview)",
            "total_carbon_mt_c": "+/- 1.5% (native pixel-centre) or +/- 3.5% (overview)",
        },
        "shapes": {},
    }

    with rasterio.open(COG_PATH) as src:
        dlon = abs(src.transform.a)
        dlat = abs(src.transform.e)

        for fname, (desc, poly) in shapes.items():
            fc = {
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "properties": {"name": fname.replace(".geojson", ""), "description": desc},
                    "geometry": mapping(poly),
                }],
            }
            (SHAPES_DIR / fname).write_text(json.dumps(fc, indent=2), encoding="utf-8")

            shape_area = geom_area_km2(poly)
            cov_area = geom_area_km2(poly.intersection(sample_union))
            cov_frac = round(min(1.0, cov_area / shape_area), 4) if shape_area > 0 else 0.0

            minx, miny, maxx, maxy = poly.bounds
            w_raw = from_bounds(minx, miny, maxx, maxy, transform=src.transform)
            c0, r0 = max(0, math.floor(w_raw.col_off)), max(0, math.floor(w_raw.row_off))
            c1, r1 = min(src.width, math.ceil(w_raw.col_off + w_raw.width)), min(src.height, math.ceil(w_raw.row_off + w_raw.height))
            win = Window(c0, r0, c1 - c0, r1 - r0)
            arr = src.read(1, window=win)
            w_trans = src.window_transform(win)

            h, w = arr.shape
            rows = np.arange(h, dtype=np.float64)
            cols = np.arange(w, dtype=np.float64)
            lats = w_trans.f + (rows + 0.5) * w_trans.e
            lons = w_trans.c + (cols + 0.5) * w_trans.a
            row_areas = (dlat * 111.132) * (dlon * 111.320 * np.cos(np.deg2rad(lats)))

            p_poly = prep(poly)
            tc_area = 0.0
            agb_area_sum = 0.0
            carbon_mt = 0.0
            n_tc_px = 0

            for r_i in range(h):
                lat_v = float(lats[r_i])
                ra = float(row_areas[r_i])
                for c_i in range(w):
                    v = float(arr[r_i, c_i])
                    if not np.isfinite(v) or v <= 0.0:
                        continue
                    if p_poly.contains(Point(float(lons[c_i]), lat_v)):
                        n_tc_px += 1
                        tc_area += ra
                        agb_area_sum += v * ra
                        carbon_mt += (v * 0.47 * ra * 100.0) / 1e6

            mean_agb = (agb_area_sum / tc_area) if tc_area > 0 else 0.0
            golden["shapes"][fname] = {
                "description": desc,
                "shape_area_km2": round(shape_area, 2),
                "covered_fraction": cov_frac,
                "tree_cover_pixels": n_tc_px,
                "tree_cover_area_km2": round(tc_area, 2),
                "mean_agb_mg_ha": round(mean_agb, 2),
                "total_carbon_mt_c": round(carbon_mt, 4),
                "total_co2e_mt": round(carbon_mt * 3.67, 4),
            }
            print(
                f"  {fname:38s}: cov={cov_frac*100:5.1f}% | px={n_tc_px:5,d} | "
                f"TC={tc_area:6.1f} km2 | AGB={mean_agb:6.2f} Mg/ha | C={carbon_mt:.4f} Mt C"
            )

    OUT_GOLDEN.write_text(json.dumps(golden, indent=2), encoding="utf-8")
    print(f"[OK] Saved {OUT_GOLDEN}")


if __name__ == "__main__":
    main()
