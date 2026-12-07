"""Additive shape statistics. Native-resolution, bounded window reads; no bbox substitution.

Supports STRtree geometry indexing, COG block-aligned chunk skipping, interior-block
mask bypass, and thread-local COG handles when CANOPY_SPATIAL_INDEX=1 (default).
Set CANOPY_SPATIAL_INDEX=0 to run the exact legacy linear + global-lock path.
"""
from __future__ import annotations
import math
from typing import Any
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.windows import Window, from_bounds
from shapely import make_valid, contains_xy
from shapely.geometry import Polygon, MultiPolygon, box, mapping, shape
from shapely.ops import unary_union
from shapely.prepared import prep
from fastapi import Body
from pydantic import BaseModel, Field


class CircleRequest(BaseModel):
    lat: float = Field(ge=-85, le=85, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    radius_km: float = Field(gt=0, le=250, allow_inf_nan=False)


def core():
    from api import main
    return main


def fail(code: str, message: str, status: int = 400):
    core()._raise_api_error(status, code, message)


def parse_geometry(payload: dict):
    obj = payload.get('geometry') if payload.get('type') == 'Feature' or 'geometry' in payload else payload
    if not isinstance(obj, dict) or obj.get('type') not in ('Polygon', 'MultiPolygon'):
        fail('invalid_geometry', 'Provide a GeoJSON Polygon or MultiPolygon in longitude, latitude order.')
    coords = obj.get('coordinates')
    count = 0

    def validate(v, depth=0):
        nonlocal count
        if depth > 4 or not isinstance(v, (list, tuple)) or not v:
            fail('invalid_geometry', 'Coordinates must contain non-empty polygon rings.')
        if isinstance(v[0], (int, float)):
            if len(v) != 2 or any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in v):
                fail('invalid_geometry', 'Use finite two-dimensional coordinates.')
            if not -180 <= v[0] <= 180 or not -85 <= v[1] <= 85:
                fail('invalid_geometry', 'Longitude must be ±180 and latitude ±85 degrees.')
            count += 1
            if count > 2000:
                fail('too_many_vertices', 'Use at most 2,000 vertices; simplify the drawing.')
        else:
            for part in v:
                validate(part, depth + 1)

    validate(coords)
    try:
        geom = shape(obj)
    except Exception:
        fail('invalid_geometry', 'The polygon coordinates are malformed.')
    repaired = not geom.is_valid
    if repaired:
        geom = make_valid(geom)
        if geom.geom_type == 'GeometryCollection':
            geom = unary_union([g for g in geom.geoms if g.geom_type in ('Polygon', 'MultiPolygon')])
    if geom.is_empty or geom.geom_type not in ('Polygon', 'MultiPolygon') or geom.area <= 0:
        fail('invalid_geometry', 'Draw an area with at least three distinct non-collinear points.')
    x0, y0, x1, y1 = geom.bounds
    if (x1 - x0) * (y1 - y0) > core().CFG.stats_max_bbox_deg_area:
        fail('bbox_too_large', 'The drawing spans more than 25 square degrees. Zoom in and draw a smaller area.')
    return geom, repaired


def windows(src, geom):
    b = geom.bounds
    cb = src.bounds
    x0, y0, x1, y1 = max(b[0], cb.left), max(b[1], cb.bottom), min(b[2], cb.right), min(b[3], cb.top)
    if x0 >= x1 or y0 >= y1:
        return
    w = from_bounds(x0, y0, x1, y1, src.transform)
    c0, r0 = max(0, math.floor(w.col_off)), max(0, math.floor(w.row_off))
    c1, r1 = min(src.width, math.ceil(w.col_off + w.width)), min(src.height, math.ceil(w.row_off + w.height))
    for r in range(r0, r1, 512):
        for c in range(c0, c1, 512):
            yield Window(c, r, min(512, c1 - c), min(512, r1 - r))


def block_windows(src, geom, block_size: int = 256):
    """Yield COG-block-aligned windows covering geom's bounding box."""
    b = geom.bounds
    cb = src.bounds
    x0, y0, x1, y1 = max(b[0], cb.left), max(b[1], cb.bottom), min(b[2], cb.right), min(b[3], cb.top)
    if x0 >= x1 or y0 >= y1:
        return
    w = from_bounds(x0, y0, x1, y1, src.transform)
    c0, r0 = max(0, math.floor(w.col_off)), max(0, math.floor(w.row_off))
    c1, r1 = min(src.width, math.ceil(w.col_off + w.width)), min(src.height, math.ceil(w.row_off + w.height))
    r_start = (r0 // block_size) * block_size
    c_start = (c0 // block_size) * block_size
    for rb in range(r_start, r1, block_size):
        rr0 = max(r0, rb)
        rr1 = min(r1, rb + block_size)
        for cb_i in range(c_start, c1, block_size):
            cc0 = max(c0, cb_i)
            cc1 = min(c1, cb_i + block_size)
            yield Window(cc0, rr0, cc1 - cc0, rr1 - rr0)


def statistics(geom, repaired=False):
    m = core()
    state = m.STATE
    cfg = m.CFG
    if state['cog'] is None:
        fail('service_unavailable', 'Biomass raster is not loaded.', 503)
    use_idx = bool(cfg.spatial_index and state.get('spatial_index') is not None)
    idx = state['spatial_index'] if use_idx else None

    warnings = []
    if repaired:
        warnings.append('Self-intersections were repaired before analysis; exported geometry shows the analysed shape.')
    area = m.geom_area_km2(geom)

    if use_idx:
        if idx.india_prep is None:
            eligible = geom
            warnings.append('Boundaries not loaded: India clipping and state assignment are unavailable.')
        else:
            eligible = idx.clip_to_india(geom)
        hit_tiles = idx.intersecting_tiles(eligible) if not eligible.is_empty else []
        if hit_tiles:
            local_mapped_union = unary_union([b for _, b in hit_tiles])
            mapped = eligible.intersection(local_mapped_union)
        else:
            mapped = Polygon()
    else:
        india = state['india_prep'].context if state['india_prep'] is not None else None
        eligible = geom.intersection(india) if india is not None else geom
        if india is None:
            warnings.append('Boundaries not loaded: India clipping and state assignment are unavailable.')
        mapped = eligible.intersection(state['mapped_union']) if state['mapped_union'] is not None else Polygon()

    mapped_area = m.geom_area_km2(mapped)
    if mapped_area <= 0:
        fail(
            'outside_dev_sample' if cfg.dev_sample else 'outside_coverage',
            'The drawing does not overlap available sample tiles.' if cfg.dev_sample else 'The drawing does not overlap mapped tiles.',
            404,
        )
    covered = min(1., mapped_area / area)
    if covered < .9999:
        warnings.append('Partial coverage: totals describe only the mapped part of this shape. Uncovered area is not zero biomass.')
    if cfg.dev_sample:
        warnings.append(f'Development sample: only {len(state["tiles_list"])} tiles are available; these are not national totals.')

    tiny = area < 1.0
    tree_area = weighted_agb = 0.0
    pixels = 0

    if use_idx and not tiny:
        src = state['cog_pool'].get() if state.get('cog_pool') is not None else state['cog']
        prep_mapped = prep(mapped)
        for win in block_windows(src, mapped, block_size=256):
            trans = src.window_transform(win)
            wx0 = trans.c
            wx1 = trans.c + win.width * trans.a
            wy1 = trans.f
            wy0 = trans.f + win.height * trans.e
            wbox = box(min(wx0, wx1), min(wy0, wy1), max(wx0, wx1), max(wy0, wy1))
            if not prep_mapped.intersects(wbox):
                continue
            arr = src.read(1, window=win)
            valid_arr = np.isfinite(arr) & (arr > 0)
            if not np.any(valid_arr):
                continue
            row_areas = m.pixel_area_km2_per_row(trans, arr.shape[0])
            if prep_mapped.contains(wbox):
                rs, cs = np.where(valid_arr)
                px_areas = row_areas[rs]
                px_vals = arr[rs, cs].astype(np.float64)
                tree_area += float(px_areas.sum())
                weighted_agb += float((px_vals * px_areas).sum())
                pixels += int(rs.size)
            else:
                rs, cs = np.where(valid_arr)
                lons = trans.c + (cs.astype(np.float64) + 0.5) * trans.a
                lats = trans.f + (rs.astype(np.float64) + 0.5) * trans.e
                inside = contains_xy(mapped, lons, lats)
                if not np.any(inside):
                    continue
                rs_in = rs[inside]
                cs_in = cs[inside]
                px_areas = row_areas[rs_in]
                px_vals = arr[rs_in, cs_in].astype(np.float64)
                tree_area += float(px_areas.sum())
                weighted_agb += float((px_vals * px_areas).sum())
                pixels += int(rs_in.size)
    else:
        src = state['cog_pool'].get() if (use_idx and state.get('cog_pool') is not None) else state['cog']
        for win in windows(src, mapped):
            trans = src.window_transform(win)
            if use_idx and state.get('cog_pool') is not None:
                arr = src.read(1, window=win)
            else:
                with state['cog_lock']:
                    arr = src.read(1, window=win)
            mask = (
                geometry_mask([mapping(mapped)], arr.shape, trans, invert=True, all_touched=True)
                if tiny
                else contains_xy(
                    mapped,
                    (trans.c + (np.arange(arr.shape[1]) + .5) * trans.a)[None, :],
                    (trans.f + (np.arange(arr.shape[0]) + .5) * trans.e)[:, None],
                )
            )
            valid = mask & np.isfinite(arr) & (arr > 0)
            if not np.any(valid):
                continue
            areas = np.broadcast_to(m.pixel_area_km2_per_row(trans, arr.shape[0])[:, None], arr.shape).copy()
            if tiny:
                for r, c in zip(*np.where(valid)):
                    x, y = trans @ (int(c), int(r))
                    cell = box(x, y + trans.e, x + trans.a, y)
                    areas[r, c] *= max(0., min(1., mapped.intersection(cell).area / cell.area))
            tree_area += float(areas[valid].sum())
            weighted_agb += float((arr[valid].astype(float) * areas[valid]).sum())
            pixels += int(valid.sum())

    if tree_area == 0:
        warnings.append('No valid tree-cover pixels were found. The mean is unavailable; missing raster cells are not assumed to have zero biomass.')
    if tiny:
        warnings.append('Small shape: partial-pixel areas are weighted, but biomass is still resolved only at nominal 250 m.')

    fo = state['features_only_union']
    no_local = m.geom_area_km2(mapped.intersection(fo)) / mapped_area if fo is not None else 0.0
    if use_idx:
        if idx.extrap_prep is not None and idx.extrap_prep.intersects(mapped):
            extrap = m.geom_area_km2(mapped.intersection(idx.extrap_union)) / mapped_area
        else:
            extrap = 0.0
    else:
        extiles = [box(t['min_lon'], t['min_lat'], t['max_lon'], t['max_lat']) for t in state['tiles_list'] if t.get('extrapolation_flag') in ('EXTRAPOLATED', 'STRONGLY_EXTRAPOLATED')]
        extrap = m.geom_area_km2(mapped.intersection(unary_union(extiles))) / mapped_area if extiles else 0.0
    if no_local > 0:
        warnings.append('Includes predictions without local GEDI training; confidence is capped at Medium or lower.')
    if extrap > 0:
        warnings.append('Includes EXTRAPOLATED tiles; confidence is capped at Lower.')

    steep_area = slope_area = 0.0
    missing_slope = False
    him_candidates = idx.intersecting_himalaya_tiles(mapped) if use_idx else [
        (t, box(t['min_lon'], t['min_lat'], t['max_lon'], t['max_lat']))
        for t in state['tiles_list'] if t['region'] == 'himalaya_west'
    ]
    for t, tbox in him_candidates:
        part = mapped.intersection(tbox)
        if part.is_empty:
            continue
        p = cfg.himalaya_features_dir / f"{t['tile_id']}_slope.tif"
        if not p.exists():
            p = cfg.himalaya_features_dir / f"{t['tile_id']}_features.tif"
        if not p.exists():
            missing_slope = True
            continue
        try:
            with rasterio.open(p) as sl:
                for win in windows(sl, part):
                    slope, tc = sl.read([1, 2] if sl.count == 2 else [18, 22], window=win)
                    tr = sl.window_transform(win)
                    mask = geometry_mask([mapping(part)], slope.shape, tr, invert=True) & (tc == 1) & np.isfinite(slope)
                    ar = np.broadcast_to(m.pixel_area_km2_per_row(tr, slope.shape[0])[:, None], slope.shape)
                    slope_area += float(ar[mask].sum())
                    steep_area += float(ar[mask & (slope > 30)].sum())
        except (rasterio.errors.RasterioError, OSError):
            missing_slope = True

    steep = steep_area / slope_area if slope_area else None
    if missing_slope:
        warnings.append('Slope data are unavailable for some Himalayan tiles; steep-slope share is incomplete.')
    if steep and steep > 0:
        warnings.append('Includes Himalayan tree-cover on slopes above 30°; confidence is capped at Lower. Slope share uses available Himalayan tree-cover area.')

    if use_idx:
        shares = {reg: m.geom_area_km2(mapped.intersection(union)) / mapped_area for reg, union in idx.intersecting_regions(mapped)}
    else:
        shares = {reg: m.geom_area_km2(mapped.intersection(union)) / mapped_area for reg, union in state['region_unions'].items()}

    dominant = max(shares, key=shares.get) if shares else 'overall'
    region = dominant if shares.get(dominant, 0) >= .75 else 'overall'
    side = math.sqrt(area)
    b = geom.bounds
    scale = 'cell_250m' if side < 1 else 'tile_1deg' if max(b[2] - b[0], b[3] - b[1]) > 1 or side >= 55.5 else 'block_1km' if side < 5.3 else 'block_0p25deg'
    pool = state['error_by_scale']['overall'] if region == 'overall' else state['error_by_scale']['by_region'].get(region, state['error_by_scale']['overall'])
    err = pool.get(scale, {})
    tiers = [m.confidence_tier_from_r2(float(state['region_meta'][r].get('loto_r2') or 0)) for r, s in shares.items() if s > 0 and r in state['region_meta']]
    confidence = 'Lower confidence' if 'Lower confidence' in tiers or extrap > 0 or (steep or 0) > 0 or missing_slope else 'Medium confidence' if 'Medium confidence' in tiers or no_local > 0 else 'Higher confidence'
    carbon = weighted_agb * .47 * 100 / 1e6
    return dict(
        data_version=cfg.data_version,
        dev_sample=cfg.dev_sample,
        geometry=mapping(geom),
        bbox=list(b),
        shape_area_km2=round(area, 4),
        mapped_area_km2=round(mapped_area, 4),
        covered_fraction=round(covered, 6),
        mapped_tile_coverage_pct=round(covered * 100, 3),
        tree_cover_area_km2=round(tree_area, 4),
        tree_cover_pixels=pixels,
        mean_agb_mg_ha=round(weighted_agb / tree_area, 4) if tree_area else None,
        total_carbon_mt_c=round(carbon, 6),
        total_co2e_mt=round(carbon * 3.67, 6),
        predicted_without_local_gedi_pct=round(no_local * 100, 3),
        extrapolated_coverage_pct=round(extrap * 100, 3),
        steep_extrapolated_share=round(steep, 5) if steep is not None else None,
        slope_share_basis='available Himalayan tree-cover area',
        confidence_tier=confidence,
        typical_error_at_this_scale=dict(
            scale_used=scale,
            region_used=region,
            rmse_mg_ha=err.get('rmse_mg_ha'),
            rmse_pct=err.get('rmse_pct'),
            basis=m.ERROR_BASIS,
            low_n=bool(err.get('low_n', False)),
        ),
        bias_not_removed_by_averaging=True,
        level_caveat=m.LEVEL_CAVEAT,
        caveats=list(m.STANDARD_CAVEATS),
        warnings=warnings,
        method='native 250 m; latitude-adjusted area; partial-pixel weights below 1 km², otherwise pixel-centre inclusion',
        estimate_label='GEDI-calibrated, upper-range estimate; not field-verified',
    )


def register(app):
    @app.post('/stats/polygon', summary='Biomass within a Polygon or MultiPolygon, including holes')
    def polygon_stats(payload: dict[str, Any] = Body(...)):
        geom, repaired = parse_geometry(payload)
        return statistics(geom, repaired)

    @app.post('/stats/circle', summary='Biomass within a circle (maximum radius 250 km)')
    def circle_stats(req: CircleRequest):
        # Spherical destination-point formula; no planar degree buffer.
        lat = math.radians(req.lat)
        lon = math.radians(req.lon)
        d = req.radius_km / 6371.0088
        coords = []
        for i in range(128):
            a = 2 * math.pi * i / 128
            la = math.asin(math.sin(lat) * math.cos(d) + math.cos(lat) * math.sin(d) * math.cos(a))
            lo = lon + math.atan2(math.sin(a) * math.sin(d) * math.cos(lat), math.cos(d) - math.sin(lat) * math.sin(la))
            coords.append([math.degrees(lo), math.degrees(la)])
        coords.append(coords[0])
        geom, repaired = parse_geometry({'type': 'Polygon', 'coordinates': [coords]})
        return {**statistics(geom, repaired), 'circle': req.model_dump()}
