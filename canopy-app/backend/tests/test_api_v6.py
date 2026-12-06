"""Comprehensive pytest suite & benchmarks for Canopy India v6 API."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from api.main import CFG, STATE, _render_tile_png, app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _find_valid_point_in_tile(tile_rec: dict, want_forest: bool = True) -> tuple[float, float] | None:
    """Find a deterministic pixel inside a tile (forest or non-forest) inside India."""
    cog = STATE["cog"]
    india_prep = STATE["india_prep"]
    from shapely.geometry import Point

    x0, y0, x1, y1 = tile_rec["min_lon"], tile_rec["min_lat"], tile_rec["max_lon"], tile_rec["max_lat"]
    lons = np.linspace(x0 + 0.08, x1 - 0.08, 15)
    lats = np.linspace(y0 + 0.08, y1 - 0.08, 15)
    for lat in lats:
        for lon in lons:
            if india_prep is not None and not india_prep.contains(Point(lon, lat)):
                continue
            vals = next(cog.sample([(lon, lat)], indexes=[1]))
            v = float(vals[0])
            is_f = np.isfinite(v) and v > 0
            if is_f == want_forest:
                return float(lat), float(lon)
    return None


def _find_valid_point_in_region(region: str, export_type: str = "features_gedi", want_forest: bool = True) -> tuple[float, float]:
    for t in STATE["tiles_list"]:
        if t["region"] == region and t["export_type"] == export_type:
            pt = _find_valid_point_in_tile(t, want_forest=want_forest)
            if pt is not None:
                return pt
    raise AssertionError(f"Could not find point in {region} ({export_type})")


def _find_steep_himalaya_point() -> tuple[float, float]:
    """Find a forest pixel in himalaya_west with slope > 30 deg."""
    cog = STATE["cog"]
    india_prep = STATE["india_prep"]
    from shapely.geometry import Point

    for t in STATE["tiles_list"]:
        if t["region"] != "himalaya_west":
            continue
        spath = CFG.himalaya_features_dir / f"{t['tile_id']}_slope.tif"
        feat_path = spath if spath.exists() else (CFG.himalaya_features_dir / f"{t['tile_id']}_features.tif")
        if not feat_path.exists():
            continue
        with rasterio.open(feat_path) as src:
            if src.count == 2:
                slope = src.read(1)
                forest = src.read(2)
            else:
                slope = src.read(18)
                forest = src.read(22)
            ys, xs = np.where((forest == 1) & np.isfinite(slope) & (slope > 32.0))
            for y_i, x_i in zip(ys[::20], xs[::20]):
                lon, lat = src.xy(int(y_i), int(x_i))
                if not (t["min_lon"] < lon < t["max_lon"] and t["min_lat"] < lat < t["max_lat"]):
                    continue
                if india_prep is not None and not india_prep.contains(Point(lon, lat)):
                    continue
                val = float(next(cog.sample([(lon, lat)], indexes=[1]))[0])
                if np.isfinite(val) and val > 0:
                    return float(lat), float(lon)
    raise AssertionError("Could not find steep Himalayan forest point (>30 deg)")


# ---------------------------------------------------------------------
# 1. Health & Versioning & CORS
# ---------------------------------------------------------------------
def test_health_and_version_header(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.headers.get("x-canopy-data-version") == "v6"
    d = r.json()
    assert d["status"] == "healthy"
    assert d["data_version"] == "v6"
    assert d["cog_found"] is True
    if CFG.dev_sample:
        assert d["dev_sample"] is True
        assert d["tile_count"] == len(d["sample_tiles"]) == 14
    else:
        assert d["cog_path"].endswith("india_combined_biomass_mosaic_v6_cog.tif")
        assert d["tile_count"] == 148
    assert d["states_loaded"] >= 30


def test_cors_localhost_allowed(client: TestClient):
    r = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


# ---------------------------------------------------------------------
# 2. Point in each of the 7 regions
# ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "region",
    [
        "western_ghats",
        "moist_deciduous",
        "dry_deciduous",
        "northern_western_ghats",
        "north_east",
        "himalaya_west",
        "south_india",
    ],
)
def test_agb_all_7_regions(client: TestClient, region: str):
    if CFG.dev_sample and not any(
        t["region"] == region and t["export_type"] == "features_gedi" for t in STATE["tiles_list"]
    ):
        pytest.skip(f"No GEDI-trained {region} tile in 14-tile dev sample")
    lat, lon = _find_valid_point_in_region(region, export_type="features_gedi", want_forest=True)
    r = client.get("/agb", params={"lat": lat, "lon": lon})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["region"] == region
    assert d["agb_mg_ha"] > 0
    assert d["training_data"] == "local_gedi"
    assert d["extrapolation_flag"] is None
    assert isinstance(d["caveats"], list) and len(d["caveats"]) >= 3
    assert isinstance(d["level_note"], str) and "GEDI-calibrated" in d["level_note"]
    ebs = d["error_by_scale"]
    for sk in ("cell_250m", "block_1km", "block_0p25deg", "tile_1deg"):
        assert sk in ebs
        assert ebs[sk]["rmse"] > 0 and ebs[sk]["pct"] > 0
        assert "r2" not in ebs[sk]

    if region == "south_india":
        assert d["model_type"] == "hist_gbr (South India + Western Ghats)"
        assert d["typical_error_mg_ha"] == 38.1
        assert d["loto_r2"] == 0.4716
        assert d["model_spread_mg_ha"] is None


# ---------------------------------------------------------------------
# 3. Features-only WITHIN_TRAINING_RANGE tile & EXTRAPOLATED tile
# ---------------------------------------------------------------------
def test_agb_features_only_within_training_range(client: TestClient):
    if CFG.dev_sample and not any(
        t["region"] == "south_india" and t["export_type"] == "features_only" and t["extrapolation_flag"] == "WITHIN_TRAINING_RANGE"
        for t in STATE["tiles_list"]
    ):
        pytest.skip("Dev sample includes EXTRAPOLATED South India tile (N13_E80), not WITHIN_TRAINING_RANGE")
    tile_rec = next(
        t for t in STATE["tiles_list"]
        if t["region"] == "south_india"
        and t["export_type"] == "features_only"
        and t["extrapolation_flag"] == "WITHIN_TRAINING_RANGE"
    )
    lat, lon = _find_valid_point_in_tile(tile_rec, want_forest=True)
    r = client.get("/agb", params={"lat": lat, "lon": lon})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["training_data"] == "predicted_without_local_gedi"
    assert d["extrapolation_flag"] == "WITHIN_TRAINING_RANGE"
    # South India base tier is Higher (R2=0.4716), capped at Medium for features-only
    assert d["confidence_tier"] == "Medium confidence"
    assert any("No local GEDI training data" in w for w in d["warnings"])


def test_agb_extrapolated_tile(client: TestClient):
    tile_rec = next(
        t for t in STATE["tiles_list"]
        if t["tile_id"] in ("N13_E80", "N10_E79")
    )
    lat, lon = _find_valid_point_in_tile(tile_rec, want_forest=True)
    r = client.get("/agb", params={"lat": lat, "lon": lon})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["training_data"] == "predicted_without_local_gedi"
    assert d["extrapolation_flag"] == "EXTRAPOLATED"
    assert d["confidence_tier"] == "Lower confidence"
    assert any("No local GEDI training data" in w for w in d["warnings"])
    assert any("outside most of the training data" in w for w in d["warnings"])


# ---------------------------------------------------------------------
# 4. Non-forest, Outside India, Uncovered state, Steep Himalaya, Invalid input
# ---------------------------------------------------------------------
def test_agb_non_forest_422(client: TestClient):
    tile_rec = next(t for t in STATE["tiles_list"] if t["region"] == "south_india")
    lat, lon = _find_valid_point_in_tile(tile_rec, want_forest=False)
    r = client.get("/agb", params={"lat": lat, "lon": lon})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "non_forest"
    assert "message" in detail and isinstance(detail["warnings"], list)


def test_agb_outside_india_400(client: TestClient):
    if not STATE["boundaries_loaded"]:
        pytest.skip("Boundaries not loaded (CANOPY_ALLOW_NO_BOUNDARIES=1)")
    r = client.get("/agb", params={"lat": 5.0, "lon": 70.0})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["error"] == "outside_india"
    assert isinstance(detail["warnings"], list)


def test_agb_uncovered_state_404(client: TestClient):
    # Jaipur, Rajasthan (inside India, uncovered / outside dev sample)
    r = client.get("/agb", params={"lat": 26.9124, "lon": 75.7873})
    assert r.status_code == 404
    detail = r.json()["detail"]
    if CFG.dev_sample:
        assert detail["error"] == "outside_dev_sample"
    else:
        assert detail["error"] == "outside_coverage"
        assert detail["state"] == "Rajasthan"


def test_agb_steep_himalaya_warning(client: TestClient):
    lat, lon = _find_steep_himalaya_point()
    r = client.get("/agb", params={"lat": lat, "lon": lon})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["region"] == "himalaya_west"
    assert d["slope_deg"] is not None and d["slope_deg"] > 30.0
    assert d["confidence_tier"] == "Lower confidence"
    assert any("extrapolated and likely unreliable" in w for w in d["warnings"])


def test_agb_invalid_query_params_422(client: TestClient):
    r = client.get("/agb", params={"lat": 120.0, "lon": 78.0})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "validation_error"
    assert "warnings" in detail


# ---------------------------------------------------------------------
# 5. /states, /coverage, /meta, /regions
# ---------------------------------------------------------------------
def test_states_normalised_and_nonzero_south(client: TestClient):
    r = client.get("/states")
    assert r.status_code == 200
    d = r.json()
    assert d["data_version"] == "v6"
    by_name = {s["state"]: s for s in d["states"]}
    assert "Tamil Nadu" in by_name
    assert "Andhra Pradesh" in by_name
    assert "TamilNadu" not in by_name
    assert "AndhraPradesh" not in by_name
    assert by_name["Tamil Nadu"]["tree_cover_area_km2"] > 30000
    assert by_name["Tamil Nadu"]["coverage_pct"] > 80.0
    assert by_name["Andhra Pradesh"]["tree_cover_area_km2"] > 30000
    assert by_name["Andhra Pradesh"]["coverage_pct"] > 70.0
    assert by_name["Telangana"]["tree_cover_area_km2"] > 15000


def test_coverage_fields(client: TestClient):
    r = client.get("/coverage")
    assert r.status_code == 200
    d = r.json()
    assert d["data_version"] == "v6"
    feats = d["features"]
    if CFG.dev_sample:
        assert len(feats) == 14
    else:
        assert len(feats) == 148
        si_feats = [f for f in feats if f["properties"]["region"] == "south_india"]
        assert len(si_feats) == 37
    for f in feats:
        p = f["properties"]
        assert p["export_type"] in ("features_gedi", "features_only")
        assert "extrapolation_flag" in p
        if p["export_type"] == "features_gedi":
            assert p["extrapolation_flag"] is None
        else:
            assert p["extrapolation_flag"] in ("WITHIN_TRAINING_RANGE", "EXTRAPOLATED", "STRONGLY_EXTRAPOLATED")


def test_meta_and_regions(client: TestClient):
    r_meta = client.get("/meta")
    assert r_meta.status_code == 200
    m = r_meta.json()
    assert m["data_version"] == "v6"
    assert len(m["sources"]) >= 8
    assert isinstance(m["methods"], str) and len(m["methods"]) > 50
    assert len(m["limitations"]) >= 5
    assert len(m["regions"]) == 7
    assert "base_r2_cutoffs" in m["confidence_rules"]
    assert "agb_mg_ha" in m["units"]
    assert m["error_basis"] == "vs_gedi_heldout"
    assert "held-out tiles against GEDI" in m["how_to_read"]
    assert "reference_comparison" in m and m["reference_comparison"]["data_version"] == "v6"
    assert m["reference_comparison"]["overall"]["pearson_r_vs_esa"] > 0.8
    assert len(m["reference_comparison"]["by_region"]) == 7
    assert "Canopy is calibrated to GEDI L4A" in m["level_caveat"]
    assert len(m["known_biases"]) == 4
    # Ensure no unverified FSI per-ha numbers are exposed
    assert "38.25" not in json.dumps(m) and "16.11" not in json.dumps(m)
    assert "overall" in m["error_by_scale"] and len(m["error_by_scale"]["by_region"]) == 7
    for scope in [m["error_by_scale"]["overall"], *m["error_by_scale"]["by_region"].values()]:
        for sk in ("cell_250m", "block_1km", "block_0p25deg", "tile_1deg"):
            assert sk in scope
            assert "r2" not in scope[sk]
            assert "rmse_mg_ha" in scope[sk] and "rmse_pct" in scope[sk]

    r_reg = client.get("/regions")
    assert r_reg.status_code == 200
    rg = r_reg.json()
    assert rg["data_version"] == "v6"
    assert rg["total_regions"] == 7
    assert rg["regions"] == m["regions"]


# ---------------------------------------------------------------------
# 6. POST /agb/batch & GET /stats
# ---------------------------------------------------------------------
def test_agb_batch_with_bad_point(client: TestClient):
    lat, lon = _find_valid_point_in_region("western_ghats", want_forest=True)
    r = client.post(
        "/agb/batch",
        json={
            "points": [
                {"lat": lat, "lon": lon},          # valid forest point
                {"lat": 5.0, "lon": 70.0},         # outside India (400) or outside dev sample (404)
                {"lat": 999.0, "lon": 78.0},       # invalid lat (422)
            ]
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["count"] == 3
    assert d["succeeded"] == 1
    assert d["failed"] == 2
    assert d["results"][0]["ok"] is True
    assert d["results"][0]["data"]["agb_mg_ha"] > 0
    assert d["results"][1]["ok"] is False and d["results"][1]["status_code"] in (400, 404)
    assert d["results"][2]["ok"] is False and d["results"][2]["status_code"] == 422


def test_stats_small_and_oversized_bbox(client: TestClient):
    # Small bbox inside Western Ghats 3x3 sample block (N11_E76)
    r = client.get("/stats", params={"bbox": "76.1,11.1,76.6,11.6"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["mean_agb_mg_ha"] > 50.0
    assert d["tree_cover_area_km2"] > 100.0
    assert d["total_carbon_mt_c"] > 0.1
    assert d["mapped_tile_coverage_pct"] > 90.0
    assert 0.0 <= d["predicted_without_local_gedi_pct"] <= 100.0
    assert isinstance(d["caveats"], list) and len(d["caveats"]) >= 3
    assert "typical_error_at_this_scale" in d
    assert d["bias_not_removed_by_averaging"] is True
    assert "Canopy is calibrated to GEDI L4A" in d["level_caveat"]
    assert "steep_extrapolated_share" not in d
    assert "r2" not in d["typical_error_at_this_scale"]

    # Himalaya bbox overlapping N29_E79 should include steep_extrapolated_share
    r_him = client.get("/stats", params={"bbox": "79.1,29.1,79.8,29.8"})
    assert r_him.status_code == 200, r_him.text
    d_him = r_him.json()
    assert "steep_extrapolated_share" in d_him
    assert 0.0 <= d_him["steep_extrapolated_share"] <= 1.0
    assert "Canopy is calibrated to GEDI L4A" in d_him["level_caveat"]

    # Oversized bbox (10x10 = 100 sq deg > 25 sq deg cap)
    r_big = client.get("/stats", params={"bbox": "70.0,10.0,80.0,20.0"})
    assert r_big.status_code == 400
    assert r_big.json()["detail"]["error"] == "bbox_too_large"


def test_stats_picks_right_scale_at_three_bbox_sizes(client: TestClient):
    # 1. Tiny bbox (~0.5 km -> cell_250m) inside N11_E76
    r_tiny = client.get("/stats", params={"bbox": "76.40,11.30,76.404,11.304"})
    assert r_tiny.status_code == 200
    d_tiny = r_tiny.json()
    assert d_tiny["typical_error_at_this_scale"]["scale_used"] == "cell_250m"
    assert d_tiny["typical_error_at_this_scale"]["basis"] == "vs_gedi_heldout"
    assert d_tiny["bias_not_removed_by_averaging"] is True
    assert "r2" not in d_tiny["typical_error_at_this_scale"]

    # 2. Medium bbox (~22 km -> block_0p25deg) inside N11_E76
    r_med = client.get("/stats", params={"bbox": "76.20,11.10,76.40,11.30"})
    assert r_med.status_code == 200
    d_med = r_med.json()
    assert d_med["typical_error_at_this_scale"]["scale_used"] == "block_0p25deg"
    assert "r2" not in d_med["typical_error_at_this_scale"]

    # 3. Large bbox (~1.5 deg -> tile_1deg) inside 3x3 Western Ghats block
    r_large = client.get("/stats", params={"bbox": "75.5,10.5,77.0,12.0"})
    assert r_large.status_code == 200
    d_large = r_large.json()
    assert d_large["typical_error_at_this_scale"]["scale_used"] == "tile_1deg"
    assert "r2" not in d_large["typical_error_at_this_scale"]


# ---------------------------------------------------------------------
# 7. REGRESSION: 10 points across the 6 v5 regions match v5 COG within 0.01
# ---------------------------------------------------------------------
def test_regression_v6_matches_v5_cog():
    if CFG.dev_sample:
        pytest.skip("v5-vs-v6 full-COG regression requires the full production v5 and v6 COGs")
    v5_cog_path = CFG.india_dir / "outputs" / "india_combined_biomass_mosaic_v5_cog.tif"
    assert v5_cog_path.exists(), f"Missing v5 COG at {v5_cog_path}"

    v5_regions = [
        "western_ghats",
        "moist_deciduous",
        "dry_deciduous",
        "northern_western_ghats",
        "north_east",
        "himalaya_west",
    ]
    pts: list[tuple[str, float, float]] = []
    # Collect 10 forest points across the 6 v5 regions
    for reg in v5_regions:
        reg_tiles = [t for t in STATE["tiles_list"] if t["region"] == reg]
        found_in_reg = 0
        for t in reg_tiles:
            pt = _find_valid_point_in_tile(t, want_forest=True)
            if pt is not None:
                pts.append((reg, pt[0], pt[1]))
                found_in_reg += 1
                if found_in_reg >= 2 or len(pts) >= 10:
                    break
        if len(pts) >= 10:
            break
    assert len(pts) == 10

    v6_cog = STATE["cog"]
    with rasterio.open(v5_cog_path) as v5_cog:
        for reg, lat, lon in pts:
            v5_val = float(next(v5_cog.sample([(lon, lat)], indexes=[1]))[0])
            v6_val = float(next(v6_cog.sample([(lon, lat)], indexes=[1]))[0])
            assert np.isfinite(v5_val) and np.isfinite(v6_val)
            assert abs(v6_val - v5_val) <= 0.01, (
                f"Regression mismatch in {reg} at ({lat:.4f}, {lon:.4f}): v5={v5_val}, v6={v6_val}"
            )


# ---------------------------------------------------------------------
# 8. BENCHMARKS: Cold India-zoom tile load (z=5, 16 tiles) & single /agb
# ---------------------------------------------------------------------
def test_benchmarks_tiles_and_agb(client: TestClient):
    _render_tile_png.cache_clear()

    # 16 tiles covering India at z=5 (x=21..24, y=12..15)
    t0 = time.perf_counter()
    for x in range(21, 25):
        for y in range(12, 16):
            r = client.get(f"/tiles/5/{x}/{y}.png")
            assert r.status_code == 200
            assert r.headers["content-type"] == "image/png"
    tiles_elapsed = time.perf_counter() - t0

    # Single /agb call
    tile_rec = next(t for t in STATE["tiles_list"] if t["region"] == "south_india")
    lat, lon = _find_valid_point_in_tile(tile_rec, want_forest=True)
    t1 = time.perf_counter()
    r_agb = client.get("/agb", params={"lat": lat, "lon": lon})
    agb_elapsed_ms = (time.perf_counter() - t1) * 1000.0
    assert r_agb.status_code == 200

    print(
        f"\n[BENCHMARK] Cold z=5 (16 India tiles): {tiles_elapsed:.3f}s | "
        f"Single /agb call: {agb_elapsed_ms:.1f}ms"
    )
    assert tiles_elapsed < 3.0, f"Cold z=5 16-tile load too slow: {tiles_elapsed:.3f}s"
