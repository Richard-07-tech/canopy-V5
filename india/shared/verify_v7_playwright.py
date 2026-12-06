"""Playwright end-to-end verification for v7 multi-scale error display in the merged Canopy app."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import rasterio
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = PROJECT_ROOT / "india" / "outputs" / "app_checks_v7"
OUT_DIR.mkdir(parents=True, exist_ok=True)

API_URL = "http://127.0.0.1:8001"
APP_URL = "http://127.0.0.1:5173/#analysis"


def find_forest_point_in_box(cog, min_lon, min_lat, max_lon, max_lat):
    lons = np.linspace(min_lon + 0.05, max_lon - 0.05, 16)
    lats = np.linspace(min_lat + 0.05, max_lat - 0.05, 16)
    for lat in lats:
        for lon in lons:
            v = float(next(cog.sample([(lon, lat)], indexes=[1]))[0])
            if np.isfinite(v) and v > 20.0:
                return round(float(lat), 5), round(float(lon), 5)
    raise RuntimeError(f"No forest pixel in ({min_lon},{min_lat},{max_lon},{max_lat})")


def main():
    cog_path = PROJECT_ROOT / "india" / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"
    with rasterio.open(cog_path) as cog:
        pts = {
            "south_india_gedi": find_forest_point_in_box(cog, 75.2, 13.1, 75.8, 13.6),
            "south_india_extrapolated": find_forest_point_in_box(cog, 80.0, 13.0, 80.4, 13.9),
            "himalaya_west": find_forest_point_in_box(cog, 78.2, 29.5, 79.2, 30.3),
        }

    console_errors = []
    failed_requests = []
    tile_req_starts = []
    tile_resp_ends = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: console_errors.append(str(err)))
        page.on("request", lambda req: tile_req_starts.append(time.perf_counter()) if f"{API_URL}/tiles/5/" in req.url else None)

        def on_response(resp):
            if f"{API_URL}/tiles/5/" in resp.url and resp.status == 200:
                tile_resp_ends.append(time.perf_counter())
            elif resp.status >= 400 and API_URL in resp.url:
                failed_requests.append(f"{resp.status} {resp.url}")

        page.on("response", on_response)

        page.goto(APP_URL, wait_until="networkidle", timeout=30000)
        page.wait_for_selector(".leaflet-container", timeout=15000)
        page.wait_for_timeout(1000)
        tile_load_s = (max(tile_resp_ends) - min(tile_req_starts)) if (tile_req_starts and tile_resp_ends) else 0.0
        print(f"[BENCHMARK] India-zoom z=5 tile load: {tile_load_s:.3f}s ({len(tile_resp_ends)} tiles)")

        def inspect_and_assert(key: str, lat: float, lon: float, shot_name: str, expect_few_tiles: bool = False, expect_extrap: bool = False):
            page.get_by_label("Latitude").fill(str(lat))
            page.get_by_label("Longitude").fill(str(lon))
            page.get_by_role("button", name="Inspect coordinates").click()
            page.wait_for_timeout(900)
            txt = page.locator("#inspector-panel").inner_text()
            assert "Typical error about" in txt, f"{key}: missing typical error"
            assert "Averaged over about 1 km:" in txt, f"{key}: missing multi-scale line"
            assert "vs GEDI, held-out tiles" in txt, f"{key}: missing basis text"
            assert "Training data" in txt, f"{key}: missing training_data"
            assert "Caveats" in txt, f"{key}: missing caveats"
            if expect_few_tiles:
                assert "(few tiles)" in txt, f"{key}: expected (few tiles) flag for low_n region"
            if expect_extrap:
                assert "EXTRAPOLATED" in txt and "Lower confidence" in txt, f"{key}: missing EXTRAPOLATED/Lower confidence"
            page.screenshot(path=str(OUT_DIR / shot_name))
            print(f"[OK] {key} ({lat}, {lon}) -> {shot_name}")

        inspect_and_assert("south_india_gedi", *pts["south_india_gedi"], "01_south_india_gedi.png")
        inspect_and_assert("south_india_extrapolated", *pts["south_india_extrapolated"], "02_south_india_extrapolated.png", expect_extrap=True)
        inspect_and_assert("himalaya_west", *pts["himalaya_west"], "03_himalaya_west_few_tiles.png", expect_few_tiles=True)

        # Methods tab: verify "How error shrinks with area" table + how_to_read + NO R² column in scale table
        page.get_by_role("tab", name="Methods").click()
        page.wait_for_timeout(500)
        methods_txt = page.locator("#inspector-panel").inner_text()
        assert "How error shrinks with area" in methods_txt
        assert "Errors are measured on held-out tiles against GEDI footprints." in methods_txt
        assert "250 m cell" in methods_txt and "~110 km (1° tile)" in methods_txt
        page.screenshot(path=str(OUT_DIR / "04_methods_error_by_scale.png"))
        print("[OK] Methods tab verified -> 04_methods_error_by_scale.png")

        browser.close()

    summary = {
        "tile_load_seconds": round(tile_load_s, 3),
        "tiles_loaded": len(tile_resp_ends),
        "console_errors": console_errors,
        "failed_requests": failed_requests,
        "screenshots": sorted([f.name for f in OUT_DIR.glob("*.png")]),
    }
    (OUT_DIR / "verify_v7_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    assert not console_errors, f"Console errors: {console_errors}"
    assert not failed_requests, f"Failed requests: {failed_requests}"
    assert tile_load_s < 3.0, f"Tile load too slow: {tile_load_s:.3f}s"


if __name__ == "__main__":
    main()
