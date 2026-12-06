"""FastAPI Prediction Service for Canopy India v6 Aboveground Biomass (AGB) Estimation.

Serves India-wide v6 4-band COG predictions across 7 regions (148 tiles):
- GET  /health
- GET  /agb?lat={lat}&lon={lon}
- POST /agb/batch
- GET  /agb/region?bbox=min_lon,min_lat,max_lon,max_lat
- GET  /stats?bbox=min_lon,min_lat,max_lon,max_lat
- GET  /tiles/{z}/{x}/{y}.png
- GET  /states
- GET  /states/geojson
- GET  /coverage
- GET  /meta
- GET  /regions
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import csv
from functools import lru_cache
import io
import json
import logging
import math
import os
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field
import rasterio
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.transform import from_bounds as transform_from_bounds
from rasterio.warp import reproject
from rasterio.windows import from_bounds as window_from_bounds
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import unary_union
from shapely.prepared import prep

from api.config import ALL_REGIONS, REGION_LABELS, CanopyConfig, load_config
from api.spatial_index import SpatialIndex, ThreadLocalCOGPool

logger = logging.getLogger("biomass_api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

CFG: CanopyConfig = load_config()

STANDARD_CAVEATS: list[str] = [
    "Accurate for regional patterns; individual 250 m cells can be off by tens of Mg/ha.",
    "Counts all tree cover (ESA WorldCover), which can include plantations and orchards.",
    "Above-ground biomass only; roots and soil organic carbon are not included.",
]

ERROR_BASIS = "vs_gedi_heldout"
ERROR_HOW_TO_READ = (
    "Errors are measured on held-out tiles against GEDI footprints. They do not include GEDI's own "
    "uncertainty. Averaging reduces random error but not systematic bias (such as compression of "
    "very high and very low values or the tree-cover definition)."
)

LEVEL_CAVEAT = (
    "Canopy is calibrated to GEDI L4A. Pattern across India agrees with the independent ESA CCI "
    "biomass map (r about 0.88 at 100 km), but absolute levels are about 2x ESA's. GEDI itself "
    "reads about 1.8x ESA CCI. Forest Survey of India inventory figures are also lower than "
    "GEDI-based estimates, so treat absolute biomass and carbon totals as upper-range, "
    "GEDI-calibrated values, not field-verified."
)

LEVEL_NOTE_SHORT = (
    "Levels are GEDI-calibrated; independent global maps (ESA CCI) and field inventories read lower."
)

KNOWN_BIASES: list[dict[str, str]] = [
    {
        "id": "low_biomass_filter_truncation",
        "summary": "Training filter removes low-biomass shots (relative error > 50%), inflating sparse-forest means by roughly 1.3-1.5x in moist deciduous, dry deciduous, and South India (measured).",
    },
    {
        "id": "compression_of_extremes",
        "summary": "Compression: sparse cells (<50 Mg/ha) are systematically over-predicted and dense cells (>120 Mg/ha) are under-predicted.",
    },
    {
        "id": "tree_cover_includes_plantations",
        "summary": "Tree cover (ESA WorldCover class 10) includes plantations, orchards, and tree crops, not only natural forest.",
    },
    {
        "id": "himalaya_steep_slope_extrapolation",
        "summary": "Steep Himalayan slopes over 30 degrees have no GEDI training data and predictions there are extrapolated.",
    },
]

SCALE_KEY_MAP = {
    "250m_cell": "cell_250m",
    "1km_block_min8": "block_1km",
    "0.25deg_block_min20": "block_0p25deg",
    "1deg_tile_mean": "tile_1deg",
}

DATA_SOURCES: list[dict[str, str]] = [
    {"name": "GEDI L4A", "role": "Spaceborne LiDAR footprint above-ground biomass training labels (2019–2023)"},
    {"name": "Sentinel-1", "role": "C-band SAR backscatter (VV, VH) structural predictors"},
    {"name": "Sentinel-2", "role": "Dry-season and monsoon optical reflectance bands and NDVI"},
    {"name": "NASADEM", "role": "Elevation, slope, and aspect terrain predictors"},
    {"name": "ESA WorldCover", "role": "10 m tree-cover mask aggregated to 250 m"},
    {"name": "CHIRPS", "role": "Annual precipitation climatology"},
    {"name": "ERA5-Land", "role": "Mean annual air temperature (°C)"},
    {"name": "GADM 4.1", "role": "India national (Admin-0) and state/UT (Admin-1) boundaries"},
]

LIMITATIONS_LIST: list[str] = [
    "Above-ground biomass only: below-ground roots, litter, and soil organic carbon are excluded.",
    "Tree cover, not legal forest: ESA WorldCover tree cover includes plantations, agroforestry, and orchards.",
    "Partial national coverage: 7 regions (148 one-degree tiles) are mapped; remaining states/tiles are uncovered or partial.",
    "Modelled from satellite remote sensing (GEDI + Sentinel + terrain/climate), not direct ground plot measurements.",
    "Compression of extremes: tree-based models tend to over-predict very low biomass (<50 Mg/ha) and under-predict very high biomass (>120 Mg/ha).",
]

METHODS_TEXT = (
    "Canopy estimates 250 m above-ground biomass density (AGB, Mg/ha) across 7 ecological regions of India. "
    "A shared 22-band Earth Engine feature stack (Sentinel-2 dry/monsoon bands & NDVI, Sentinel-1 VV/VH, NASADEM "
    "elevation/slope/aspect, CHIRPS rainfall, ERA5-Land temperature, and ESA WorldCover tree-cover mask) is paired "
    "with quality-filtered GEDI L4A footprints. Regional Random Forest or Histogram Gradient Boosting models are "
    "validated with leave-one-tile-out (LOTO) and 1-degree spatial block cross-validation. Carbon stock is computed "
    "as AGB * 0.47 (t C/ha) and CO2 equivalent as carbon * 3.67 (t CO2e/ha). In South India, 15 tiles have local "
    "GEDI training data and 22 features-only tiles are predicted by a combined South India + Western Ghats HistGBR "
    "model and flagged for feature-space extrapolation."
)

CONFIDENCE_RULES: dict[str, Any] = {
    "base_r2_cutoffs": {
        "Higher confidence": "Held-out LOTO R² >= 0.40",
        "Medium confidence": "0.30 <= Held-out LOTO R² < 0.40",
        "Lower confidence": "Held-out LOTO R² < 0.30",
    },
    "caps": {
        "features_only_tile": "Capped at 'Medium confidence' when no local GEDI training data exists in the tile.",
        "extrapolated_tile": "Capped at 'Lower confidence' when tile extrapolation_flag is EXTRAPOLATED or STRONGLY_EXTRAPOLATED.",
    },
}

UNITS_META: dict[str, str] = {
    "agb_mg_ha": "Mg/ha (megagrams of dry above-ground biomass per hectare)",
    "carbon_t_ha": "t C/ha (tonnes of above-ground carbon per hectare, AGB * 0.47)",
    "co2e_t_ha": "t CO2e/ha (tonnes of CO2 equivalent per hectare, carbon * 3.67)",
    "typical_error_mg_ha": "Mg/ha (held-out spatial cross-validation RMSE)",
    "model_spread_mg_ha": "Mg/ha (per-tree RF standard deviation; null for HistGBR models)",
    "tree_cover_area_km2": "km² (true geodesic pixel area at latitude)",
    "total_carbon_mt_c": "Mt C (million tonnes of above-ground carbon)",
    "total_co2e_mt": "Mt CO2e (million tonnes of CO2 equivalent)",
    "grid_resolution_m": "metres (250 m nominal grid cell)",
}

STATE: dict[str, Any] = {
    "mode": "uninitialized",
    "cog": None,
    "cog_path": None,
    "cog_lock": Lock(),
    "cog_bounds": None,
    "india_prep": None,
    "boundaries_loaded": False,
    "sample_tiles": [],
    "states_spatial": [],          # list of (name, prep_geom, bbox)
    "states_geoms_raw": [],        # list of (name, geom, prep_geom) for STRtree
    "spatial_index": None,
    "cog_pool": None,
    "states_table": [],            # list of dicts for /states
    "states_by_name": {},          # name -> dict
    "states_geojson": None,        # simplified FeatureCollection
    "tiles_list": [],              # list of dicts with bounds, region, export_type, extrapolation_flag
    "mapped_union": None,          # shapely union of all mapped tile boxes
    "features_only_union": None,   # shapely union of features_only tile boxes
    "region_unions": {},           # region -> shapely union of its tile boxes
    "error_by_scale": {"overall": {}, "by_region": {}},
    "reference_comparison": {},
    "coverage_geojson": None,
    "region_meta": {},             # region -> dict
    "regions_table": [],           # ordered list of region dicts for /regions and /meta
    "v6_summary": {},
    "loaded_files": [],
}

# Pre-encoded 256x256 transparent PNG for out-of-bounds map tiles
_EMPTY_PNG_BUF = io.BytesIO()
Image.new("RGBA", (256, 256), (0, 0, 0, 0)).save(_EMPTY_PNG_BUF, format="PNG")
EMPTY_TILE_PNG = _EMPTY_PNG_BUF.getvalue()

_PALETTE_STOPS = np.array([
    [45, 88, 104],
    [59, 130, 125],
    [110, 163, 123],
    [185, 186, 101],
    [217, 130, 59],
], dtype=np.float32)


def _build_lut() -> np.ndarray:
    lut = np.zeros((256, 4), dtype=np.uint8)
    for i in range(256):
        t = i / 255.0
        pos = t * (len(_PALETTE_STOPS) - 1)
        idx = min(len(_PALETTE_STOPS) - 2, int(pos))
        mix = pos - idx
        rgb = _PALETTE_STOPS[idx] * (1.0 - mix) + _PALETTE_STOPS[idx + 1] * mix
        lut[i, 0] = int(round(rgb[0]))
        lut[i, 1] = int(round(rgb[1]))
        lut[i, 2] = int(round(rgb[2]))
        lut[i, 3] = 220
    return lut


COLOR_LUT = _build_lut()


def _error_detail(
    error_code: str,
    message: str,
    warnings: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "error": error_code,
        "message": message,
        "warnings": warnings if warnings is not None else [message],
    }
    if extra:
        payload.update(extra)
    return payload


def _raise_api_error(
    status_code: int,
    error_code: str,
    message: str,
    warnings: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    raise HTTPException(
        status_code=status_code,
        detail=_error_detail(error_code, message, warnings, extra),
    )


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000.0
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlam = np.radians(lon2 - lon1)
    a = np.sin(dphi / 2.0) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlam / 2.0) ** 2
    return float(2.0 * R * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a)))


def pixel_area_km2_per_row(transform: Any, height: int) -> np.ndarray:
    dlon = abs(transform.a)
    dlat = abs(transform.e)
    rows = np.arange(height, dtype=np.float64)
    lats = transform.f + (rows + 0.5) * transform.e
    lat_rad = np.deg2rad(lats)
    return (dlat * 111.132) * (dlon * 111.320 * np.cos(lat_rad))


def geom_area_km2(geom: Any) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    lat = geom.centroid.y
    return float(geom.area * 111.132 * (111.320 * np.cos(np.deg2rad(lat))))


def confidence_tier_from_r2(r2: float) -> str:
    if r2 >= 0.40:
        return "Higher confidence"
    if r2 >= 0.30:
        return "Medium confidence"
    return "Lower confidence"


def apply_confidence_caps(
    base_tier: str,
    training_data: str,
    extrapolation_flag: str | None,
) -> str:
    rank = {"Lower confidence": 0, "Medium confidence": 1, "Higher confidence": 2}
    inv = {0: "Lower confidence", 1: "Medium confidence", 2: "Higher confidence"}
    cur = rank.get(base_tier, 1)
    if training_data == "predicted_without_local_gedi":
        cur = min(cur, 1)  # Cap at Medium
    if extrapolation_flag in ("EXTRAPOLATED", "STRONGLY_EXTRAPOLATED"):
        cur = min(cur, 0)  # Cap at Lower
    return inv[cur]


def confidence_explanation_from_r2(r2: float) -> str:
    pct = max(0, int(round(r2 * 100)))
    return f"Explains about {pct}% of the cell-to-cell variation in tiles the model hadn't seen."


def normalize_state_name(raw: str) -> str:
    """Normalize GADM 4.1 state names consistently across boundaries, CSV, and API."""
    if not raw:
        return "Unknown"
    key = raw.strip().replace(" ", "").replace("&", "and").lower()
    canonical = {
        "arunachalpradesh": "Arunachal Pradesh",
        "madhyapradesh": "Madhya Pradesh",
        "tamilnadu": "Tamil Nadu",
        "himachalpradesh": "Himachal Pradesh",
        "uttarpradesh": "Uttar Pradesh",
        "andhrapradesh": "Andhra Pradesh",
        "westbengal": "West Bengal",
        "jammuandkashmir": "Jammu & Kashmir",
        "andamanandnicobar": "Andaman & Nicobar",
        "dadraandnagarhaveli": "Dadra & Nagar Haveli",
        "damananddiu": "Daman & Diu",
        "nctofdelhi": "NCT of Delhi",
    }
    return canonical.get(key, raw.strip())


def _load_india_v6(cfg: CanopyConfig) -> None:
    # Startup check: verify all required files exist
    missing: list[str] = []
    loaded: list[str] = []
    for label, path in cfg.required_files().items():
        if not path.exists():
            missing.append(f"{label}={path}")
        else:
            loaded.append(f"{label}={path}")
            logger.info("Verified data file [%s]: %s", label, path)

    if missing:
        if any(m.startswith(("adm0_path=", "adm1_path=")) for m in missing):
            msg = (
                "Missing GADM 4.1 boundary file(s): " + "; ".join(missing)
                + ". Run: python scripts/fetch_boundaries.py (or set CANOPY_ALLOW_NO_BOUNDARIES=1 for offline dev)."
            )
        else:
            msg = "Missing required Canopy v6 data file(s): " + "; ".join(missing)
        logger.error(msg)
        if cfg.strict_startup:
            raise RuntimeError(msg)
        return

    STATE["loaded_files"] = loaded

    # 1. Open 4-band v6 COG once per worker
    cog = rasterio.open(cfg.cog_path)
    STATE["cog"] = cog
    STATE["cog_path"] = str(cfg.cog_path)
    b = cog.bounds
    STATE["cog_bounds"] = {"min_lon": b.left, "min_lat": b.bottom, "max_lon": b.right, "max_lat": b.top}
    logger.info(
        "Opened v6 COG (%dx%d, %d bands, overviews=%s): %s",
        cog.width,
        cog.height,
        cog.count,
        cog.overviews(1),
        cfg.cog_path,
    )

    # 2. Load v5 validation report (6 regions) + v6 pipeline report (south_india + combined summary)
    v5_data = json.loads(cfg.v5_validation_report_path.read_text(encoding="utf-8"))
    v6_data = json.loads(cfg.v6_report_path.read_text(encoding="utf-8"))

    STATE["v6_summary"] = v6_data.get("step5_mosaic_and_states", {}).get("combined_v6_stats", {})
    STATE["region_meta"] = {}

    cv_data = v5_data.get("step3_stricter_cv", {})
    for reg, info in cv_data.items():
        loto = info.get("cv_loto", {})
        b1 = info.get("cv_1deg", {})
        loto_r2 = float(loto.get("r2", 0.0))
        loto_rmse = float(loto.get("rmse", 0.0))
        cv_1deg_rmse = float(b1.get("rmse", loto_rmse))
        STATE["region_meta"][reg] = {
            "region": reg,
            "label": REGION_LABELS.get(reg, reg),
            "model_type": info.get("model_type", "rf"),
            "loto_r2": round(loto_r2, 4),
            "loto_rmse": round(loto_rmse, 2),
            "cv_1deg_r2": round(float(b1.get("r2", 0.0)), 4),
            "cv_1deg_rmse": round(cv_1deg_rmse, 2),
            "typical_error_mg_ha": round(cv_1deg_rmse, 2),
            "confidence_tier": confidence_tier_from_r2(loto_r2),
            "confidence_explanation": confidence_explanation_from_r2(loto_r2),
            "has_model_spread": info.get("model_type", "rf") in ("rf", "rf_calibrated", "rf_log_duan"),
        }

    # South India metadata from v6 combined (South India + Western Ghats) model
    si_comb = (
        v6_data.get("step3_neighbour_comparison", {})
        .get("comparison", {})
        .get("south_india_plus_western_ghats", {})
    )
    si_loto_r2 = float(si_comb.get("r2", 0.4716))
    si_loto_rmse = float(si_comb.get("rmse", 38.10))
    si_1deg = (
        v6_data.get("step2_model", {})
        .get("variants", {})
        .get("hist_gbr", {})
    )
    STATE["region_meta"]["south_india"] = {
        "region": "south_india",
        "label": REGION_LABELS["south_india"],
        "model_type": "hist_gbr (South India + Western Ghats)",
        "loto_r2": round(si_loto_r2, 4),
        "loto_rmse": round(si_loto_rmse, 2),
        "cv_1deg_r2": round(float(si_1deg.get("deg1_gkf_r2", 0.4041)), 4),
        "cv_1deg_rmse": round(float(si_1deg.get("deg1_gkf_rmse", 40.46)), 2),
        "typical_error_mg_ha": round(si_loto_rmse, 2),
        "confidence_tier": confidence_tier_from_r2(si_loto_r2),
        "confidence_explanation": confidence_explanation_from_r2(si_loto_r2),
        "has_model_spread": False,
    }

    # 3. Load India Admin-0 boundary (optional when CANOPY_ALLOW_NO_BOUNDARIES=1)
    if cfg.adm0_path.exists():
        adm0 = json.loads(cfg.adm0_path.read_text(encoding="utf-8"))
        geoms = [shape(f["geometry"]).buffer(0) for f in adm0["features"]]
        STATE["india_prep"] = prep(unary_union(geoms))
        STATE["boundaries_loaded"] = True
    else:
        STATE["india_prep"] = None
        STATE["boundaries_loaded"] = False
        logger.warning("GADM Admin-0 boundary not loaded (CANOPY_ALLOW_NO_BOUNDARIES=1).")

    # 4. Load per-state v6 CSV with normalised state names (aggregating split GADM polygons)
    agg: dict[str, dict[str, Any]] = {}
    with open(cfg.state_csv_path, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = normalize_state_name(row["state"])
            st_area = float(row["state_area_km2"])
            cov_pct = float(row["tile_coverage_pct"])
            cov_area = st_area * cov_pct / 100.0
            tc_area = float(row["forest_area_km2"])
            agb = float(row["mean_agb_mg_ha"])
            carb = float(row["total_carbon_mt_c"])
            if name not in agg:
                agg[name] = {
                    "state": name,
                    "state_area_km2": st_area,
                    "covered_area_km2": cov_area,
                    "tree_cover_area_km2": tc_area,
                    "agb_area_sum": agb * tc_area,
                    "total_carbon_mt_c": carb,
                }
            else:
                a = agg[name]
                a["state_area_km2"] += st_area
                a["covered_area_km2"] += cov_area
                a["tree_cover_area_km2"] += tc_area
                a["agb_area_sum"] += agb * tc_area
                a["total_carbon_mt_c"] += carb

    states_table = []
    STATE["states_by_name"] = {}
    for name, a in agg.items():
        cov_pct = (a["covered_area_km2"] / a["state_area_km2"] * 100.0) if a["state_area_km2"] > 0 else 0.0
        tc_area = a["tree_cover_area_km2"]
        mean_agb = (a["agb_area_sum"] / tc_area) if tc_area > 0 else 0.0
        status = "COMPLETE" if cov_pct >= 80.0 else ("PARTIAL" if cov_pct > 0.5 else "UNCOVERED")
        rec = {
            "state": name,
            "state_area_km2": round(a["state_area_km2"], 1),
            "tree_cover_area_km2": round(tc_area, 1),
            "forest_area_km2": round(tc_area, 1),  # backwards-compat alias
            "mean_agb_mg_ha": round(mean_agb, 2),
            "total_carbon_mt_c": round(a["total_carbon_mt_c"], 2),
            "total_co2e_mt": round(a["total_carbon_mt_c"] * 3.67, 2),
            "coverage_pct": round(cov_pct, 1),
            "status": status,
            "partial": status != "COMPLETE",
        }
        states_table.append(rec)
        STATE["states_by_name"][name] = rec
    states_table.sort(key=lambda r: r["tree_cover_area_km2"], reverse=True)
    STATE["states_table"] = states_table

    # 5. Load Admin-1 state geometries with same normalised state names (optional when boundaries not loaded)
    STATE["states_spatial"] = []
    STATE["states_geoms_raw"] = []
    if cfg.adm1_path.exists():
        adm1 = json.loads(cfg.adm1_path.read_text(encoding="utf-8"))
        simp_features = []
        for feat in adm1["features"]:
            raw_name = feat["properties"].get("NAME_1", "Unknown")
            name = normalize_state_name(raw_name)
            g = shape(feat["geometry"])
            if not g.is_valid:
                g = g.buffer(0)
            pg = prep(g)
            STATE["states_spatial"].append((name, pg, g.bounds))
            STATE["states_geoms_raw"].append((name, g, pg))
            st_info = STATE["states_by_name"].get(name, {})
            simp = g.simplify(0.02, preserve_topology=True)
            simp_features.append({
                "type": "Feature",
                "properties": {
                    "state": name,
                    "status": st_info.get("status", "UNCOVERED"),
                    "coverage_pct": st_info.get("coverage_pct", 0.0),
                    "tree_cover_area_km2": st_info.get("tree_cover_area_km2", 0.0),
                },
                "geometry": mapping(simp),
            })
        STATE["states_geojson"] = {
            "type": "FeatureCollection",
            "data_version": cfg.data_version,
            "features": simp_features,
        }
    else:
        STATE["boundaries_loaded"] = False
        STATE["states_geojson"] = {
            "type": "FeatureCollection",
            "data_version": cfg.data_version,
            "warnings": ["boundaries not loaded"],
            "features": [],
        }

    # 6. Load south_india extrapolation flags from tile_flags_v6.csv
    tile_flags: dict[str, dict[str, Any]] = {}
    with open(cfg.south_tile_flags_path, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            tile_flags[row["tile_id"]] = {
                "flag": row["flag"],
                "oor_pct": float(row.get("oor_pct", 0.0)),
                "mean_nn_dist": float(row.get("mean_nn_dist", 0.0)),
            }

    # 7. Load covered tile footprints from all 7 tile_index.csv files (filtered to sample tiles if CANOPY_DEV_SAMPLE=1)
    sample_set: set[str] | None = None
    if cfg.dev_sample and cfg.sample_tiles_path.exists():
        st_data = json.loads(cfg.sample_tiles_path.read_text(encoding="utf-8"))
        sample_list = list(st_data.get("sample_tiles", []))
        sample_set = set(sample_list)
        STATE["sample_tiles"] = sample_list
    else:
        STATE["sample_tiles"] = []

    STATE["tiles_list"] = []
    cov_features = []
    all_boxes = []
    feat_only_boxes = []
    region_tile_counts: dict[str, dict[str, int]] = {}

    for reg in ALL_REGIONS:
        idx_path = cfg.region_tile_index_paths[reg]
        rmeta = STATE["region_meta"].get(reg, {})
        n_total = 0
        n_gedi = 0
        n_feat_only = 0
        with open(idx_path, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("features_status") in ("SKIPPED_LOW_FOREST", "SKIPPED_BUDGET_CAP", "MISSING"):
                    continue
                tid = r["tile_id"]
                if sample_set is not None and tid not in sample_set:
                    continue
                min_lon, min_lat = float(r["min_lon"]), float(r["min_lat"])
                max_lon, max_lat = float(r["max_lon"]), float(r["max_lat"])

                raw_export_type = r.get("export_type", "").strip()
                if raw_export_type in ("features_gedi", "features_only"):
                    export_type = raw_export_type
                else:
                    export_type = "features_gedi"

                if export_type == "features_only":
                    flag_info = tile_flags.get(tid, {})
                    extrap_flag = flag_info.get("flag", "WITHIN_TRAINING_RANGE")
                    training_data = "predicted_without_local_gedi"
                    n_feat_only += 1
                    feat_only_boxes.append(box(min_lon, min_lat, max_lon, max_lat))
                else:
                    extrap_flag = None
                    training_data = "local_gedi"
                    n_gedi += 1

                n_total += 1
                t_box = box(min_lon, min_lat, max_lon, max_lat)
                all_boxes.append(t_box)

                eff_conf = apply_confidence_caps(
                    rmeta.get("confidence_tier", "Medium confidence"),
                    training_data,
                    extrap_flag,
                )

                tile_rec = {
                    "tile_id": tid,
                    "region": reg,
                    "min_lon": min_lon,
                    "min_lat": min_lat,
                    "max_lon": max_lon,
                    "max_lat": max_lat,
                    "export_type": export_type,
                    "extrapolation_flag": extrap_flag,
                }
                STATE["tiles_list"].append(tile_rec)
                cov_features.append({
                    "type": "Feature",
                    "properties": {
                        "tile_id": tid,
                        "region": reg,
                        "region_label": REGION_LABELS.get(reg, reg),
                        "confidence_tier": eff_conf,
                        "export_type": export_type,
                        "extrapolation_flag": extrap_flag,
                    },
                    "geometry": mapping(t_box),
                })

        region_tile_counts[reg] = {
            "tiles": n_total,
            "gedi_tiles": n_gedi,
            "features_only_tiles": n_feat_only,
        }

    STATE["mapped_union"] = unary_union(all_boxes) if all_boxes else None
    STATE["features_only_union"] = unary_union(feat_only_boxes) if feat_only_boxes else None
    STATE["region_unions"] = {}
    for reg in ALL_REGIONS:
        r_boxes = [
            box(t["min_lon"], t["min_lat"], t["max_lon"], t["max_lat"])
            for t in STATE["tiles_list"]
            if t["region"] == reg
        ]
        if r_boxes:
            STATE["region_unions"][reg] = unary_union(r_boxes)

    # 8. Load v7 multi-scale error metrics (strictly omitting R² at coarse scales)
    ebs_raw = json.loads(cfg.error_by_scale_path.read_text(encoding="utf-8"))

    def _sanitize_scales(scales_dict: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for raw_k, api_k in SCALE_KEY_MAP.items():
            rec = scales_dict.get(raw_k)
            if not rec:
                continue
            n_u = int(rec.get("n_units", 0))
            low_n = (n_u < 15) or ("LOW_N" in str(rec.get("reliability_note", "")))
            out[api_k] = {
                "rmse_mg_ha": rec.get("rmse"),
                "rmse_pct": rec.get("rmse_pct_of_mean"),
                "bias_mg_ha": rec.get("bias"),
                "n_units": n_u,
                "low_n": low_n,
            }
        return out

    STATE["error_by_scale"] = {
        "overall": _sanitize_scales(ebs_raw.get("overall", {})),
        "by_region": {
            reg: _sanitize_scales(info.get("scales", {}))
            for reg, info in ebs_raw.get("by_region", {}).items()
        },
    }

    # 9. Load reference comparison (ESA CCI 2020 v6 + unfiltered GEDI-basic diagnosis)
    v9_raw = json.loads(cfg.esa_cci_crosscheck_path.read_text(encoding="utf-8"))
    v10_raw = json.loads(cfg.gap_diagnosis_path.read_text(encoding="utf-8"))

    def _build_ref_entry(v10_entry: dict[str, Any], v9_entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "n_tiles": int(v10_entry.get("n_tiles", v9_entry.get("n_tiles", 0))),
            "our_mean_agb_mg_ha": v10_entry.get("our_mean_agb"),
            "gedi_unfiltered_mean_agb_mg_ha": v10_entry.get("gedi_basic_mean"),
            "esa_cci_2020_mean_agb_mg_ha": v10_entry.get("esa_mean_agb"),
            "ratio_our_to_gedi_unfiltered": v10_entry.get("ratio_ours_div_gedi_basic"),
            "ratio_gedi_unfiltered_to_esa": v10_entry.get("ratio_gedi_basic_div_esa"),
            "ratio_our_to_esa": v10_entry.get("ratio_ours_div_esa"),
            "pearson_r_vs_esa": v9_entry.get("pearson_r"),
        }

    STATE["reference_comparison"] = {
        "data_version": cfg.data_version,
        "reference_product": "ESA CCI Biomass 2020 (v6.0, 100 m aggregated to 1000 m over ESA WorldCover class 10)",
        "overall": _build_ref_entry(v10_raw.get("overall", {}), v9_raw.get("overall", {})),
        "by_region": {
            reg: _build_ref_entry(
                v10_raw.get("by_region", {}).get(reg, {}),
                v9_raw.get("by_region", {}).get(reg, {}),
            )
            for reg in ALL_REGIONS
            if reg in v10_raw.get("by_region", {})
        },
    }
    STATE["coverage_geojson"] = {
        "type": "FeatureCollection",
        "data_version": cfg.data_version,
        "features": cov_features,
    }

    # Build regions table for /regions and /meta
    regions_table = []
    for reg in ALL_REGIONS:
        rm = STATE["region_meta"].get(reg, {})
        tc = region_tile_counts.get(reg, {"tiles": 0, "gedi_tiles": 0, "features_only_tiles": 0})
        has_local_gedi = (
            "all_tiles"
            if tc["features_only_tiles"] == 0
            else f"partial ({tc['gedi_tiles']}/{tc['tiles']} tiles)"
        )
        regions_table.append({
            "name": reg,
            "label": REGION_LABELS.get(reg, reg),
            "model_type": rm.get("model_type"),
            "loto_r2": rm.get("loto_r2"),
            "loto_rmse": rm.get("loto_rmse"),
            "cv_1deg_rmse": rm.get("cv_1deg_rmse"),
            "confidence_label": rm.get("confidence_tier"),
            "tiles": tc["tiles"],
            "gedi_tiles": tc["gedi_tiles"],
            "features_only_tiles": tc["features_only_tiles"],
            "has_local_gedi": tc["gedi_tiles"] > 0,
            "local_gedi_coverage": has_local_gedi,
        })
    STATE["regions_table"] = regions_table
    if cfg.spatial_index:
        india_geom = STATE["india_prep"].context if STATE["india_prep"] is not None else None
        STATE["spatial_index"] = SpatialIndex(
            tiles_list=STATE["tiles_list"],
            states_geoms=STATE["states_geoms_raw"],
            region_unions=STATE["region_unions"],
            india_geom=india_geom,
        )
        STATE["cog_pool"] = ThreadLocalCOGPool(cfg.cog_path)
    else:
        STATE["spatial_index"] = None
        STATE["cog_pool"] = None
    STATE["mode"] = "india_v6"
    logger.info(
        "India v6 API ready: %d tiles across %d regions, %d states, COG=%s, spatial_index=%s",
        len(STATE["tiles_list"]),
        len(ALL_REGIONS),
        len(STATE["states_table"]),
        cfg.cog_path.name,
        cfg.spatial_index,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_india_v6(CFG)
    yield
    if STATE["cog_pool"] is not None:
        STATE["cog_pool"].close_all()
        STATE["cog_pool"] = None
    if STATE["cog"] is not None:
        STATE["cog"].close()
        STATE["cog"] = None
    _render_tile_png.cache_clear()
    logger.info("Shutting down Canopy v6 Biomass API.")


app = FastAPI(
    title="Canopy India v6 Biomass & Carbon Stock API",
    description=(
        "FastAPI service serving India-wide v6 250 m Aboveground Biomass (AGB) COG across "
        "7 regions (148 tiles), slippy-map raster tiles, per-state tree-cover summaries, "
        "zonal statistics, batch point queries, and held-out spatial validation metadata."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CFG.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


MAX_REQUEST_BYTES = int(os.environ.get("CANOPY_MAX_REQUEST_BYTES", str(1024 * 1024)))


class RequestSizeLimitMiddleware:
    """Pure ASGI middleware enforcing a POST/PUT/PATCH body-size cap without consuming BaseHTTPMiddleware streams."""

    def __init__(self, app_inner, max_bytes: int = MAX_REQUEST_BYTES):
        self.app_inner = app_inner
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH"):
            return await self.app_inner(scope, receive, send)
        for k, v in scope.get("headers", []):
            if k.lower() == b"content-length":
                try:
                    if int(v.decode("ascii")) > self.max_bytes:
                        resp = JSONResponse(
                            status_code=413,
                            content={
                                "data_version": CFG.data_version,
                                "detail": {
                                    "error": "payload_too_large",
                                    "message": f"Request body exceeds the {self.max_bytes:,}-byte limit.",
                                    "warnings": ["Reduce payload size or simplify the GeoJSON geometry."],
                                },
                            },
                            headers={"X-Canopy-Data-Version": CFG.data_version},
                        )
                        return await resp(scope, receive, send)
                except ValueError:
                    pass
        return await self.app_inner(scope, receive, send)


app.add_middleware(RequestSizeLimitMiddleware, max_bytes=MAX_REQUEST_BYTES)


@app.middleware("http")
async def add_version_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Canopy-Data-Version"] = CFG.data_version
    return response


@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "error" in exc.detail and "message" in exc.detail:
        detail = dict(exc.detail)
        detail.setdefault("warnings", [detail["message"]])
    else:
        msg = str(exc.detail)
        detail = _error_detail(f"http_{exc.status_code}", msg, [msg])
    return JSONResponse(
        status_code=exc.status_code,
        content={"data_version": CFG.data_version, "detail": detail},
        headers={"X-Canopy-Data-Version": CFG.data_version},
    )


@app.exception_handler(RequestValidationError)
async def custom_validation_exception_handler(request: Request, exc: RequestValidationError):
    msgs = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", []))
        msgs.append(f"{loc}: {err.get('msg', 'invalid value')}")
    msg_text = "; ".join(msgs) or "Invalid request parameters."
    return JSONResponse(
        status_code=422,
        content={
            "data_version": CFG.data_version,
            "detail": _error_detail("validation_error", msg_text, [msg_text]),
        },
        headers={"X-Canopy-Data-Version": CFG.data_version},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error processing %s %s", request.method, request.url.path)
    msg = "An internal server error occurred. Please check your request and try again."
    return JSONResponse(
        status_code=500,
        content={
            "data_version": CFG.data_version,
            "detail": _error_detail("internal_error", msg, [msg]),
        },
        headers={"X-Canopy-Data-Version": CFG.data_version},
    )


def _find_state(lon: float, lat: float) -> str | None:
    if CFG.spatial_index and STATE["spatial_index"] is not None:
        return STATE["spatial_index"].find_state_for_point(lon, lat)
    pt = Point(lon, lat)
    for name, pgeom, (bx0, by0, bx1, by1) in STATE["states_spatial"]:
        if bx0 <= lon <= bx1 and by0 <= lat <= by1 and pgeom.contains(pt):
            return name
    return None


def _find_tile(lon: float, lat: float) -> dict[str, Any] | None:
    if CFG.spatial_index and STATE["spatial_index"] is not None:
        return STATE["spatial_index"].find_tile_for_point(lon, lat)
    for t in STATE["tiles_list"]:
        if t["min_lon"] <= lon <= t["max_lon"] and t["min_lat"] <= lat <= t["max_lat"]:
            return t
    return None


def _sample_himalaya_slope(tile_id: str, lon: float, lat: float) -> float | None:
    # Support both compact 2-band dev slope raster (*_slope.tif) and full 22-band (*_features.tif)
    slope_path = CFG.himalaya_features_dir / f"{tile_id}_slope.tif"
    if slope_path.exists():
        try:
            with rasterio.open(slope_path) as src:
                val = next(src.sample([(lon, lat)], indexes=[1]))[0]
                return float(val) if np.isfinite(val) else None
        except Exception:
            return None
    feat_path = CFG.himalaya_features_dir / f"{tile_id}_features.tif"
    if not feat_path.exists():
        return None
    try:
        with rasterio.open(feat_path) as src:
            val = next(src.sample([(lon, lat)], indexes=[18]))[0]
            return float(val) if np.isfinite(val) else None
    except Exception:
        return None


def _query_agb_point(lat: float, lon: float) -> dict[str, Any]:
    """Core single-point AGB lookup used by both GET /agb and POST /agb/batch."""
    if STATE["mode"] != "india_v6" or STATE["cog"] is None:
        _raise_api_error(503, "service_unavailable", "India v6 COG is not loaded.")

    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
        _raise_api_error(
            422,
            "invalid_coordinates",
            f"Coordinates ({lat}, {lon}) out of valid range (lat in [-90, 90], lon in [-180, 180]).",
        )

    # 1. National India boundary check (400 if outside India)
    pt = Point(lon, lat)
    if STATE["india_prep"] is not None and not STATE["india_prep"].contains(pt):
        _raise_api_error(
            400,
            "outside_india",
            f"Point ({lat:.4f}, {lon:.4f}) is outside India's national boundary (GADM 4.1).",
            ["Outside India national boundary."],
        )

    state_name = _find_state(lon, lat) or "Unknown"
    state_rec = STATE["states_by_name"].get(state_name, {})
    state_status = state_rec.get("status", "UNCOVERED")

    # 2. Covered tile footprint check (404 if inside India but uncovered / outside dev sample)
    tile_hit = _find_tile(lon, lat)
    if tile_hit is None:
        if CFG.dev_sample:
            _raise_api_error(
                404,
                "outside_dev_sample",
                f"Point ({lat:.4f}, {lon:.4f}) is outside the {len(STATE['tiles_list'])} dev-sample tiles.",
                [f"Outside dev sample tiles (only {len(STATE['tiles_list'])} sample tiles are populated in dev mode)."],
                extra={"state": state_name, "state_status": state_status, "sample_tiles": STATE["sample_tiles"]},
            )
        _raise_api_error(
            404,
            "outside_coverage",
            f"Point ({lat:.4f}, {lon:.4f}) is in {state_name}, outside the {len(STATE['tiles_list'])} covered v6 tiles.",
            [f"Outside covered tiles ({state_name} is not covered at this location)."],
            extra={"state": state_name, "state_status": state_status},
        )

    tile_id = tile_hit["tile_id"]
    region = tile_hit["region"]
    export_type = tile_hit["export_type"]
    extrapolation_flag = tile_hit["extrapolation_flag"]
    training_data = (
        "local_gedi" if export_type == "features_gedi" else "predicted_without_local_gedi"
    )
    rmeta = STATE["region_meta"].get(region, {})

    # 3. Sample the 4-band COG (thread-safe single-pixel read)
    cog = STATE["cog"]
    with STATE["cog_lock"]:
        row_idx, col_idx = cog.index(lon, lat)
        if not (0 <= row_idx < cog.height and 0 <= col_idx < cog.width):
            _raise_api_error(
                404,
                "outside_coverage",
                f"Point ({lat:.4f}, {lon:.4f}) is outside raster bounds.",
                ["Outside covered raster bounds."],
                extra={"state": state_name},
            )
        vals = next(cog.sample([(lon, lat)], indexes=[1, 2, 3, 4]))
        cell_lon, cell_lat = cog.xy(row_idx, col_idx)

    agb_val, carbon_val, co2e_val, std_val = [float(v) for v in vals]
    dist_m = round(haversine_m(lat, lon, cell_lat, cell_lon), 1)

    # 4. Non-forest check (422 if NaN or <= 0)
    if not np.isfinite(agb_val) or agb_val <= 0:
        _raise_api_error(
            422,
            "non_forest",
            (
                f"No tree cover at ({lat:.4f}, {lon:.4f}) in {state_name} "
                f"({REGION_LABELS.get(region, region)}). Predictions are only computed for ESA WorldCover tree-cover cells."
            ),
            ["Non-tree-cover cell (no biomass prediction)."],
            extra={
                "grid_cell_lat": round(cell_lat, 5),
                "grid_cell_lon": round(cell_lon, 5),
                "distance_to_cell_m": dist_m,
                "region": region,
                "region_label": REGION_LABELS.get(region, region),
                "state": state_name,
            },
        )

    # 5. Typical error, model spread, confidence label with caps, and warnings
    typical_error = round(
        float(rmeta.get("typical_error_mg_ha", rmeta.get("loto_rmse", 0.0))), 2
    )
    if rmeta.get("has_model_spread", True) and np.isfinite(std_val) and std_val > 0:
        model_spread: float | None = round(std_val, 2)
    else:
        model_spread = None

    base_conf = rmeta.get("confidence_tier", "Medium confidence")
    effective_conf = apply_confidence_caps(base_conf, training_data, extrapolation_flag)

    warnings: list[str] = []
    if training_data == "predicted_without_local_gedi":
        warnings.append(
            "No local GEDI training data in this tile; estimate comes from a model trained on nearby regions."
        )
    if extrapolation_flag in ("EXTRAPOLATED", "STRONGLY_EXTRAPOLATED"):
        warnings.append(
            "Input conditions here are outside most of the training data; treat as less reliable."
        )

    slope_deg: float | None = None
    if region == "himalaya_west":
        slope_deg = _sample_himalaya_slope(tile_id, lon, lat)
        if slope_deg is not None and slope_deg > 30.0:
            effective_conf = "Lower confidence"
            warnings.append(
                f"Steep Himalayan slope ({slope_deg:.1f}° > 30°): no GEDI training shots exist above 30°, so this prediction is extrapolated and likely unreliable."
            )
    if state_status == "PARTIAL":
        warnings.append(
            f"State '{state_name}' has partial tile coverage ({state_rec.get('coverage_pct', 0)}%): state-level totals reflect covered area only."
        )
    if not STATE["boundaries_loaded"]:
        warnings.append("boundaries not loaded")

    reg_ebs = STATE["error_by_scale"]["by_region"].get(region, {})
    agb_error_by_scale = {
        k: {
            "rmse": v["rmse_mg_ha"],
            "pct": v["rmse_pct"],
            "n": v["n_units"],
            "low_n": v["low_n"],
        }
        for k, v in reg_ebs.items()
    }

    return {
        "data_version": CFG.data_version,
        "agb_mg_ha": round(agb_val, 2),
        "carbon_t_ha": round(carbon_val, 2),
        "co2e_t_ha": round(co2e_val, 2),
        # Backwards-compatible aliases
        "carbon_tons_per_ha": round(carbon_val, 2),
        "co2_equivalent_tons_per_ha": round(co2e_val, 2),
        "typical_error_mg_ha": typical_error,
        "error_by_scale": agb_error_by_scale,
        "model_spread_mg_ha": model_spread,
        "region": region,
        "region_label": REGION_LABELS.get(region, region),
        "tile_id": tile_id,
        "model_type": rmeta.get("model_type", "rf"),
        "state": state_name,
        "state_status": state_status,
        "confidence_tier": effective_conf,
        "confidence_explanation": rmeta.get("confidence_explanation", ""),
        "loto_r2": rmeta.get("loto_r2"),
        "loto_rmse": rmeta.get("loto_rmse"),
        "cv_1deg_rmse": rmeta.get("cv_1deg_rmse"),
        "training_data": training_data,
        "extrapolation_flag": extrapolation_flag,
        "slope_deg": round(slope_deg, 1) if slope_deg is not None else None,
        "level_note": LEVEL_NOTE_SHORT,
        "warnings": warnings,
        "caveats": list(STANDARD_CAVEATS),
        "grid_cell_lat": round(cell_lat, 5),
        "grid_cell_lon": round(cell_lon, 5),
        "distance_to_cell_m": dist_m,
    }


@app.get("/health", summary="Health and status check")
async def health_check():
    if STATE["mode"] != "india_v6" or STATE["cog"] is None:
        _raise_api_error(503, "service_unavailable", "Biomass data not loaded.")

    s = STATE["v6_summary"]
    tc_km2 = s.get("forest_area_km2", 546934.2)
    health_resp: dict[str, Any] = {
        "status": "healthy",
        "data_version": CFG.data_version,
        "mode": "india_v6",
        "model_version": "india_v6_regional_cog",
        "cog_path": Path(STATE["cog_path"]).name if STATE["cog_path"] else None,
        "cog_found": STATE["cog"] is not None,
        "tile_count": len(STATE["tiles_list"]),
        "covered_tiles": len(STATE["tiles_list"]),
        "states_loaded": len(STATE["states_table"]),
        "dev_sample": CFG.dev_sample,
        "boundaries_loaded": STATE["boundaries_loaded"],
        "study_region": {"min_lat": 6.5, "max_lat": 35.5, "min_lon": 68.0, "max_lon": 97.5},
        "cog_bounds": STATE["cog_bounds"],
        "grid_resolution_m": 250,
        "tree_cover_area_km2": tc_km2,
        "forest_area_km2": tc_km2,
        "total_carbon_mt_c": s.get("total_carbon_mt_c", 2822.06),
        "total_co2e_mt": s.get("total_co2e_mt", 10356.96),
        "mean_tree_cover_agb_mg_ha": s.get("agb_mean", 109.78),
        "mean_forest_agb_mg_ha": s.get("agb_mean", 109.78),
        "regions": STATE["region_meta"],
        "total_cells": len(STATE["tiles_list"]),
        "forest_cells": int(tc_km2 * 16),
        "mean_forest_canopy_density_pct": None,
        "mean_forest_ndvi_canopy_proxy": None,
    }
    if CFG.dev_sample:
        health_resp["dev_sample"] = True
        health_resp["sample_tiles"] = STATE["sample_tiles"]
    if not STATE["boundaries_loaded"]:
        health_resp["warnings"] = ["boundaries not loaded"]
    return health_resp


@app.get("/agb", summary="Sample India v6 AGB at a coordinate")
async def get_agb(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Latitude (WGS84, -90 to 90)"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Longitude (WGS84, -180 to 180)"),
):
    return _query_agb_point(lat, lon)


class BatchPoint(BaseModel):
    lat: float = Field(..., description="Latitude (WGS84)")
    lon: float = Field(..., description="Longitude (WGS84)")


class BatchRequest(BaseModel):
    points: list[BatchPoint] = Field(..., description="List of coordinates (1 to 100 points)")


@app.post("/agb/batch", summary="Sample India v6 AGB for up to 100 coordinates")
async def post_agb_batch(payload: BatchRequest):
    if not payload.points:
        _raise_api_error(400, "empty_batch", "Provide at least 1 point in 'points'.")
    if len(payload.points) > CFG.batch_max_points:
        _raise_api_error(
            400,
            "batch_too_large",
            f"Batch size {len(payload.points)} exceeds maximum of {CFG.batch_max_points} points per request.",
        )

    results = []
    succeeded = 0
    failed = 0
    for idx, pt in enumerate(payload.points):
        try:
            res = _query_agb_point(pt.lat, pt.lon)
            results.append({
                "index": idx,
                "lat": pt.lat,
                "lon": pt.lon,
                "ok": True,
                "data": res,
            })
            succeeded += 1
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else _error_detail(
                f"http_{exc.status_code}", str(exc.detail)
            )
            results.append({
                "index": idx,
                "lat": pt.lat,
                "lon": pt.lon,
                "ok": False,
                "status_code": exc.status_code,
                "error": detail,
            })
            failed += 1

    return {
        "data_version": CFG.data_version,
        "count": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def _parse_bbox(
    bbox: str | None,
    min_lat: float | None = None,
    min_lon: float | None = None,
    max_lat: float | None = None,
    max_lon: float | None = None,
) -> tuple[float, float, float, float]:
    if bbox is not None:
        try:
            parts = [float(p.strip()) for p in bbox.split(",")]
            if len(parts) != 4:
                raise ValueError
            min_lon, min_lat, max_lon, max_lat = parts
        except ValueError:
            _raise_api_error(400, "invalid_bbox", "bbox must be 'minLon,minLat,maxLon,maxLat' with 4 numbers.")
    elif None in (min_lat, min_lon, max_lat, max_lon):
        _raise_api_error(400, "missing_bbox", "Provide either bbox or min_lat, min_lon, max_lat, max_lon.")

    assert min_lon is not None and min_lat is not None and max_lon is not None and max_lat is not None
    if not (-180.0 <= min_lon <= 180.0 and -180.0 <= max_lon <= 180.0 and -90.0 <= min_lat <= 90.0 and -90.0 <= max_lat <= 90.0):
        _raise_api_error(400, "invalid_bbox", "bbox coordinates must be valid WGS84 lon [-180, 180] and lat [-90, 90].")
    if min_lat >= max_lat or min_lon >= max_lon:
        _raise_api_error(400, "invalid_bbox", "Invalid bounding box: min must be strictly less than max.")
    return min_lon, min_lat, max_lon, max_lat


@app.get("/agb/region", summary="Downsampled AGB grid for a bounding box")
async def get_agb_region(
    bbox: str | None = Query(None, description="min_lon,min_lat,max_lon,max_lat"),
    min_lat: float | None = Query(None),
    min_lon: float | None = Query(None),
    max_lat: float | None = Query(None),
    max_lon: float | None = Query(None),
    max_dim: int = Query(80, ge=10, le=120, description="Max grid width/height (hard-capped at 120)"),
):
    if STATE["mode"] != "india_v6" or STATE["cog"] is None:
        _raise_api_error(503, "service_unavailable", "India v6 COG is not loaded.")

    min_lon, min_lat, max_lon, max_lat = _parse_bbox(bbox, min_lat, min_lon, max_lat, max_lon)

    cog = STATE["cog"]
    cb = cog.bounds
    q_min_lon = max(min_lon, cb.left)
    q_min_lat = max(min_lat, cb.bottom)
    q_max_lon = min(max_lon, cb.right)
    q_max_lat = min(max_lat, cb.top)

    if q_min_lon >= q_max_lon or q_min_lat >= q_max_lat:
        return {
            "data_version": CFG.data_version,
            "count": 0,
            "capped": False,
            "bounds": {"min_lat": min_lat, "min_lon": min_lon, "max_lat": max_lat, "max_lon": max_lon},
            "cells": [],
        }

    with STATE["cog_lock"]:
        win = window_from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, transform=cog.transform)
        aspect = max(1e-6, win.width / max(1e-6, win.height))
        if aspect >= 1.0:
            out_w = min(max_dim, max(1, int(round(win.width))))
            out_h = max(1, int(round(out_w / aspect)))
        else:
            out_h = min(max_dim, max(1, int(round(win.height))))
            out_w = max(1, int(round(out_h * aspect)))
        arr = cog.read(1, window=win, out_shape=(out_h, out_w), resampling=Resampling.average)

    ys, xs = np.where(np.isfinite(arr) & (arr > 0))
    dlon = (q_max_lon - q_min_lon) / out_w
    dlat = (q_max_lat - q_min_lat) / out_h

    max_cells = 5000
    capped = len(ys) > max_cells
    if capped:
        step = max(1, len(ys) // max_cells)
        ys = ys[::step][:max_cells]
        xs = xs[::step][:max_cells]

    cells = []
    for y_i, x_i in zip(ys, xs):
        agb_v = float(arr[y_i, x_i])
        carb_v = agb_v * 0.47
        cells.append({
            "lat": round(q_max_lat - (y_i + 0.5) * dlat, 5),
            "lon": round(q_min_lon + (x_i + 0.5) * dlon, 5),
            "agb_mg_ha": round(agb_v, 2),
            "carbon_t_ha": round(carb_v, 2),
            "co2e_t_ha": round(carb_v * 3.67, 2),
            "is_tree_cover": True,
            "is_forest": True,
        })

    return {
        "data_version": CFG.data_version,
        "count": len(cells),
        "grid_shape": [out_h, out_w],
        "capped": capped,
        "bounds": {"min_lat": q_min_lat, "min_lon": q_min_lon, "max_lat": q_max_lat, "max_lon": q_max_lon},
        "cells": cells,
    }


@app.get("/stats", summary="Zonal biomass and carbon statistics over a bounding box")
async def get_stats(
    bbox: str = Query(..., description="minLon,minLat,maxLon,maxLat (max area 25 sq deg)"),
):
    if STATE["mode"] != "india_v6" or STATE["cog"] is None:
        _raise_api_error(503, "service_unavailable", "India v6 COG is not loaded.")

    min_lon, min_lat, max_lon, max_lat = _parse_bbox(bbox)
    deg_area = (max_lon - min_lon) * (max_lat - min_lat)
    if deg_area > CFG.stats_max_bbox_deg_area:
        _raise_api_error(
            400,
            "bbox_too_large",
            (
                f"Bounding box area ({deg_area:.2f} sq deg) exceeds the maximum allowed "
                f"{CFG.stats_max_bbox_deg_area:.1f} sq deg. Please zoom in or query a smaller box."
            ),
        )

    q_box = box(min_lon, min_lat, max_lon, max_lat)
    bbox_area_km2 = geom_area_km2(q_box)

    mapped_union = STATE["mapped_union"]
    mapped_inter = q_box.intersection(mapped_union) if mapped_union is not None else None
    mapped_area_km2 = geom_area_km2(mapped_inter)
    if CFG.dev_sample and mapped_area_km2 <= 0:
        _raise_api_error(
            404,
            "outside_dev_sample",
            f"Bounding box {bbox} does not intersect any of the {len(STATE['tiles_list'])} dev-sample tiles.",
            ["Bounding box is outside the dev-sample tiles."],
            extra={"sample_tiles": STATE["sample_tiles"]},
        )
    mapped_cov_pct = (mapped_area_km2 / bbox_area_km2 * 100.0) if bbox_area_km2 > 0 else 0.0

    fo_union = STATE["features_only_union"]
    fo_inter = q_box.intersection(fo_union) if fo_union is not None else None
    fo_area_km2 = geom_area_km2(fo_inter)
    no_local_gedi_pct = (fo_area_km2 / mapped_area_km2 * 100.0) if mapped_area_km2 > 0 else 0.0

    cog = STATE["cog"]
    cb = cog.bounds
    q_min_lon = max(min_lon, cb.left)
    q_min_lat = max(min_lat, cb.bottom)
    q_max_lon = min(max_lon, cb.right)
    q_max_lat = min(max_lat, cb.top)

    tree_cover_km2 = 0.0
    mean_agb = 0.0
    total_carbon_mt = 0.0

    if q_min_lon < q_max_lon and q_min_lat < q_max_lat:
        with STATE["cog_lock"]:
            win = window_from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, transform=cog.transform)
            max_dim = 512
            scale = max(1.0, max(win.width, win.height) / max_dim)
            out_w = max(1, int(round(win.width / scale)))
            out_h = max(1, int(round(win.height / scale)))
            arr = cog.read(1, window=win, out_shape=(out_h, out_w), resampling=Resampling.average)

        valid = np.isfinite(arr) & (arr > 0)
        if np.any(valid):
            out_trans = transform_from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, out_w, out_h)
            ra = pixel_area_km2_per_row(out_trans, out_h)[:, None]
            area_grid = np.broadcast_to(ra, arr.shape)
            v_agb = arr[valid].astype(np.float64)
            v_area = area_grid[valid]
            tree_cover_km2 = float(v_area.sum())
            mean_agb = float((v_agb * v_area).sum() / tree_cover_km2) if tree_cover_km2 > 0 else 0.0
            total_carbon_mt = float((v_agb * 0.47 * v_area * 100.0).sum() / 1e6)

    # Determine nearest spatial scale for bbox size and dominant region (or pooled overall)
    side_km = math.sqrt(max(0.0, bbox_area_km2))
    max_deg = max(max_lon - min_lon, max_lat - min_lat)
    if side_km < 1.0:
        scale_used = "cell_250m"
    elif max_deg > 1.0 or side_km >= 55.5:
        scale_used = "tile_1deg"
    elif side_km < 5.3:
        scale_used = "block_1km"
    else:
        scale_used = "block_0p25deg"

    region_used = "overall"
    if mapped_area_km2 > 0:
        best_reg = None
        best_share = 0.0
        for reg, r_union in STATE["region_unions"].items():
            inter_a = geom_area_km2(q_box.intersection(r_union))
            share = inter_a / mapped_area_km2
            if share > best_share:
                best_share = share
                best_reg = reg
        if best_reg is not None and best_share >= 0.75:
            region_used = best_reg

    ebs_pool = (
        STATE["error_by_scale"]["overall"]
        if region_used == "overall"
        else STATE["error_by_scale"]["by_region"].get(region_used, STATE["error_by_scale"]["overall"])
    )
    sc_rec = ebs_pool.get(scale_used, {})
    typical_error_at_scale = {
        "scale_used": scale_used,
        "region_used": region_used,
        "rmse_mg_ha": sc_rec.get("rmse_mg_ha"),
        "rmse_pct": sc_rec.get("rmse_pct"),
        "basis": ERROR_BASIS,
        "low_n": bool(sc_rec.get("low_n", False)),
    }

    stats_resp: dict[str, Any] = {
        "data_version": CFG.data_version,
        "bbox": [round(min_lon, 5), round(min_lat, 5), round(max_lon, 5), round(max_lat, 5)],
        "bbox_area_km2": round(bbox_area_km2, 1),
        "tree_cover_area_km2": round(tree_cover_km2, 2),
        "mean_agb_mg_ha": round(mean_agb, 2),
        "total_carbon_mt_c": round(total_carbon_mt, 4),
        "total_co2e_mt": round(total_carbon_mt * 3.67, 4),
        "mapped_tile_coverage_pct": round(min(100.0, mapped_cov_pct), 1),
        "predicted_without_local_gedi_pct": round(min(100.0, no_local_gedi_pct), 1),
        "typical_error_at_this_scale": typical_error_at_scale,
        "bias_not_removed_by_averaging": True,
        "level_caveat": LEVEL_CAVEAT,
        "caveats": list(STANDARD_CAVEATS),
    }

    # If bbox overlaps himalaya_west, compute share of tree-cover pixels with slope > 30 deg
    him_union = STATE["region_unions"].get("himalaya_west")
    if him_union is not None and q_box.intersects(him_union):
        steep_px = 0
        total_tc_px = 0
        for t in STATE["tiles_list"]:
            if t["region"] != "himalaya_west":
                continue
            t_box = box(t["min_lon"], t["min_lat"], t["max_lon"], t["max_lat"])
            if not q_box.intersects(t_box):
                continue
            spath = CFG.himalaya_features_dir / f"{t['tile_id']}_slope.tif"
            fpath = spath if spath.exists() else (CFG.himalaya_features_dir / f"{t['tile_id']}_features.tif")
            if not fpath.exists():
                continue
            try:
                with rasterio.open(fpath) as fsrc:
                    fb = fsrc.bounds
                    ix0, iy0 = max(min_lon, fb.left), max(min_lat, fb.bottom)
                    ix1, iy1 = min(max_lon, fb.right), min(max_lat, fb.top)
                    if ix0 >= ix1 or iy0 >= iy1:
                        continue
                    fwin = window_from_bounds(ix0, iy0, ix1, iy1, transform=fsrc.transform)
                    if fsrc.count == 2:
                        slope_arr = fsrc.read(1, window=fwin)
                        forest_arr = fsrc.read(2, window=fwin)
                    else:
                        slope_arr = fsrc.read(18, window=fwin)
                        forest_arr = fsrc.read(22, window=fwin)
                    tc_mask = (forest_arr == 1) & np.isfinite(slope_arr)
                    total_tc_px += int(np.sum(tc_mask))
                    steep_px += int(np.sum(tc_mask & (slope_arr > 30.0)))
            except Exception:
                continue
        if total_tc_px > 0:
            stats_resp["steep_extrapolated_share"] = round(steep_px / total_tc_px, 4)

    if not STATE["boundaries_loaded"]:
        stats_resp["warnings"] = ["boundaries not loaded"]

    return stats_resp


def _tile_bounds_3857(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    origin = 20037508.342789244
    tile_span = (2.0 * origin) / (2 ** z)
    minx = -origin + x * tile_span
    maxx = minx + tile_span
    maxy = origin - y * tile_span
    miny = maxy - tile_span
    return minx, miny, maxx, maxy


def _tile_bounds_4326(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    n = 2.0 ** z
    lon_min = x / n * 360.0 - 180.0
    lon_max = (x + 1) / n * 360.0 - 180.0
    lat_max = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    lat_min = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return lon_min, lat_min, lon_max, lat_max


@lru_cache(maxsize=512)
def _render_tile_png(z: int, x: int, y: int) -> bytes:
    cog = STATE["cog"]
    if cog is None:
        return EMPTY_TILE_PNG

    lon_min, lat_min, lon_max, lat_max = _tile_bounds_4326(z, x, y)
    cb = cog.bounds
    if lon_max < cb.left or lon_min > cb.right or lat_max < cb.bottom or lat_min > cb.top:
        return EMPTY_TILE_PNG

    minx, miny, maxx, maxy = _tile_bounds_3857(z, x, y)
    dst_transform = transform_from_bounds(minx, miny, maxx, maxy, 256, 256)
    dst_arr = np.full((256, 256), np.nan, dtype=np.float32)

    q_min_lon = max(lon_min, cb.left)
    q_min_lat = max(lat_min, cb.bottom)
    q_max_lon = min(lon_max, cb.right)
    q_max_lat = min(lat_max, cb.top)

    with STATE["cog_lock"]:
        win = window_from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, transform=cog.transform)
        out_w = min(256, max(1, int(math.ceil(win.width))))
        out_h = min(256, max(1, int(math.ceil(win.height))))
        src_small = cog.read(1, window=win, out_shape=(out_h, out_w), resampling=Resampling.bilinear)
        src_transform = transform_from_bounds(q_min_lon, q_min_lat, q_max_lon, q_max_lat, out_w, out_h)

    if not np.any(np.isfinite(src_small) & (src_small > 0)):
        return EMPTY_TILE_PNG

    reproject(
        source=src_small,
        destination=dst_arr,
        src_transform=src_transform,
        src_crs=cog.crs,
        dst_crs=CRS.from_epsg(3857),
        dst_transform=dst_transform,
        resampling=Resampling.bilinear,
        src_nodata=np.nan,
        dst_nodata=np.nan,
    )

    valid = np.isfinite(dst_arr) & (dst_arr > 0)
    if not np.any(valid):
        return EMPTY_TILE_PNG

    rgba = np.zeros((256, 256, 4), dtype=np.uint8)
    scaled = np.clip((dst_arr[valid] / 250.0) * 255.0, 0, 255).astype(np.uint8)
    rgba[valid] = COLOR_LUT[scaled]

    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


@app.get("/tiles/{z}/{x}/{y}.png", summary="Slippy-map PNG tiles for India v6 biomass heatmap")
async def get_tile(z: int, x: int, y: int):
    if z < 0 or z > 14 or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
        return Response(content=EMPTY_TILE_PNG, media_type="image/png")
    png_bytes = _render_tile_png(z, x, y)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/states", summary="Per-state India v6 tree-cover area, biomass, and carbon table")
async def get_states(response: Response):
    response.headers["Cache-Control"] = "public, max-age=3600"
    resp: dict[str, Any] = {
        "data_version": CFG.data_version,
        "boundary_source": "GADM 4.1",
        "total_states": len(STATE["states_table"]),
        "summary": STATE["v6_summary"],
        "states": STATE["states_table"],
    }
    if CFG.dev_sample:
        resp["dev_sample_note"] = "State totals describe the full 7-region v6 project, not the 14-tile dev sample."
    return resp


@app.get("/states/geojson", summary="Simplified GADM 4.1 India state boundaries GeoJSON")
async def get_states_geojson(response: Response):
    if STATE["states_geojson"] is None:
        _raise_api_error(503, "service_unavailable", "State boundaries not loaded.")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return STATE["states_geojson"]


@app.get("/coverage", summary="GeoJSON of covered 1x1 degree tile footprints (7 regions, 148 tiles)")
async def get_coverage(response: Response):
    if STATE["coverage_geojson"] is None:
        _raise_api_error(503, "service_unavailable", "Coverage footprints not loaded.")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return STATE["coverage_geojson"]


@app.get("/regions", summary="Validation metrics and metadata for all 7 mapped regions")
async def get_regions(response: Response):
    response.headers["Cache-Control"] = "public, max-age=3600"
    return {
        "data_version": CFG.data_version,
        "total_regions": len(STATE["regions_table"]),
        "regions": STATE["regions_table"],
    }


@app.get("/meta", summary="Dataset provenance, methods, limitations, regions, and confidence rules")
async def get_meta(response: Response):
    response.headers["Cache-Control"] = "public, max-age=3600"
    resp: dict[str, Any] = {
        "data_version": CFG.data_version,
        "sources": DATA_SOURCES,
        "methods": METHODS_TEXT,
        "limitations": LIMITATIONS_LIST,
        "regions": STATE["regions_table"],
        "confidence_rules": CONFIDENCE_RULES,
        "units": UNITS_META,
        "caveats": list(STANDARD_CAVEATS),
        "error_basis": ERROR_BASIS,
        "how_to_read": ERROR_HOW_TO_READ,
        "error_by_scale": STATE["error_by_scale"],
        "reference_comparison": STATE["reference_comparison"],
        "level_caveat": LEVEL_CAVEAT,
        "known_biases": KNOWN_BIASES,
        "dev_sample": CFG.dev_sample,
    }
    if CFG.dev_sample:
        resp["sample_tiles"] = STATE["sample_tiles"]
    return resp

# Additive drawing API: existing point, bbox and metadata endpoints remain intact.
from api.zonal import register as register_zonal_routes
register_zonal_routes(app)
