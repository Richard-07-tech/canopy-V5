"""End-to-end Playwright verification of the merged Canopy v6 frontend + backend."""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import numpy as np
import rasterio
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = PROJECT_ROOT / "india" / "outputs" / "app_checks_merge"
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
    raise RuntimeError(f"No forest pixel found in ({min_lon},{min_lat},{max_lon},{max_lat})")


def main():
    # 1. Verify /health directly
    with urllib.request.urlopen(f"{API_URL}/health", timeout=10) as resp:
        health = json.loads(resp.read().decode("utf-8"))
    assert health["status"] == "healthy" and health["data_version"] == "v6", health
    print(f"[OK] /health: version={health['data_version']}, tiles={health['tile_count']}, states={health['states_loaded']}")

    # Pre-find guaranteed forest pixels inside India for each test location
    cog_path = PROJECT_ROOT / "india" / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"
    with rasterio.open(cog_path) as cog:
        pts = {
            "Kerala (Western Ghats)": find_forest_point_in_box(cog, 76.1, 11.0, 76.6, 11.5),
            "Odisha": find_forest_point_in_box(cog, 83.2, 20.2, 84.2, 21.0),
            "Uttarakhand": find_forest_point_in_box(cog, 78.2, 29.5, 79.2, 30.3),
            "Nagaland": find_forest_point_in_box(cog, 94.0, 25.5, 94.8, 26.3),
            "South India GEDI (Malnad)": find_forest_point_in_box(cog, 75.2, 13.1, 75.8, 13.6),
            "Extrapolated (N13_E80)": find_forest_point_in_box(cog, 80.0, 13.0, 80.4, 13.9),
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

        def on_request(req):
            if f"{API_URL}/tiles/5/" in req.url:
                tile_req_starts.append(time.perf_counter())

        def on_response(resp):
            url = resp.url
            if f"{API_URL}/tiles/5/" in url and resp.status == 200:
                tile_resp_ends.append(time.perf_counter())
            elif resp.status >= 500 or (API_URL in url and resp.status >= 400 and "/agb?" not in url):
                failed_requests.append(f"{resp.status} {url}")

        page.on("request", on_request)
        page.on("response", on_response)

        page.goto(APP_URL, wait_until="networkidle", timeout=30000)
        page.wait_for_selector(".leaflet-container", timeout=15000)
        page.wait_for_timeout(1200)
        tile_load_s = (max(tile_resp_ends) - min(tile_req_starts)) if (tile_req_starts and tile_resp_ends) else 0.0
        n_z5_tiles = len(tile_resp_ends)
        print(f"[BENCHMARK] India-zoom z=5 tile load in browser: {tile_load_s:.3f}s ({n_z5_tiles} tiles)")

        # Screenshot 1: India view
        page.screenshot(path=str(OUT_DIR / "01_india_view.png"))
        print("[SHOT] 01_india_view.png")

        def inspect_coord(label: str, lat: float, lon: float, expect_ok: bool = True):
            page.get_by_label("Latitude").fill(str(lat))
            page.get_by_label("Longitude").fill(str(lon))
            page.get_by_role("button", name="Inspect coordinates").click()
            page.wait_for_timeout(900)
            panel_text = page.locator("#inspector-panel").inner_text()
            if expect_ok:
                assert "Typical error about" in panel_text, f"{label}: missing typical error"
                assert "R²" in panel_text, f"{label}: missing R²"
                assert "Training data" in panel_text, f"{label}: missing training data note"
                assert "Caveats" in panel_text, f"{label}: missing caveats"
                print(f"[OK] {label} ({lat}, {lon}): popup & inspector verified")
            else:
                print(f"[OK] {label} ({lat}, {lon}): error handled cleanly")
            return panel_text

        # Test all 6 forest points
        for name, (lat, lon) in pts.items():
            txt = inspect_coord(name, lat, lon, expect_ok=True)
            if name == "South India GEDI (Malnad)":
                page.screenshot(path=str(OUT_DIR / "02_popup_south_india_gedi.png"))
                print("[SHOT] 02_popup_south_india_gedi.png")
            elif name == "Extrapolated (N13_E80)":
                assert "EXTRAPOLATED" in txt, "Missing EXTRAPOLATED flag in panel"
                assert "No local GEDI training data" in txt, "Missing features-only warning"
                assert "outside most of the training data" in txt, "Missing extrapolated warning"
                page.screenshot(path=str(OUT_DIR / "03_popup_extrapolated.png"))
                print("[SHOT] 03_popup_extrapolated.png")

        # Outside India (400)
        txt_out = inspect_coord("Outside India", 5.0, 70.0, expect_ok=False)
        assert "Outside India" in txt_out, f"Unexpected outside-India message: {txt_out}"

        # Uncovered state (404, Rajasthan)
        txt_uncov = inspect_coord("Uncovered State (Rajasthan)", 26.9124, 75.7873, expect_ok=False)
        assert "Outside covered tiles" in txt_uncov and "Rajasthan" in txt_uncov, f"Unexpected uncovered message: {txt_uncov}"

        # States panel
        page.get_by_role("tab", name="States").click()
        page.wait_for_timeout(500)
        states_text = page.locator("#inspector-panel").inner_text()
        assert "Tamil Nadu" in states_text and "Andhra Pradesh" in states_text, "Missing normalised Tamil Nadu / Andhra Pradesh"
        assert "Tree-cover area (km²)" in states_text, "Missing Tree-cover area header"
        assert "plantations" in states_text.lower(), "Missing plantation note"
        page.screenshot(path=str(OUT_DIR / "04_states_panel.png"))
        print("[SHOT] 04_states_panel.png")

        # Methods panel (from /meta)
        page.get_by_role("tab", name="Methods").click()
        page.wait_for_timeout(400)
        methods_text = page.locator("#inspector-panel").inner_text()
        assert "Limitations" in methods_text and "Regional Models (7)" in methods_text, "Methods tab missing /meta content"
        print("[OK] Methods tab populated from /meta")

        # Phone-width view (390x844)
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("tab", name="Inspector").click()
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT_DIR / "05_phone_view.png"))
        print("[SHOT] 05_phone_view.png")

        browser.close()

    # Filter out expected browser 400/404 network console logs from intentional outside-India/uncovered clicks
    unexpected_console = [
        e for e in console_errors
        if "400 (Bad Request)" not in e and "404 (Not Found)" not in e
    ]
    summary = {
        "tile_load_seconds": round(tile_load_s, 3),
        "tiles_loaded": n_z5_tiles,
        "unexpected_console_errors": unexpected_console,
        "failed_requests": failed_requests,
        "points_verified": list(pts.keys()) + ["Outside India", "Uncovered State (Rajasthan)"],
        "screenshots": sorted([f.name for f in OUT_DIR.glob("*.png")]),
    }
    (OUT_DIR / "verify_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("=== PLAYWRIGHT SUMMARY ===")
    print(json.dumps(summary, indent=2))
    assert not unexpected_console, f"Unexpected console errors: {unexpected_console}"
    assert not failed_requests, f"Failed API requests: {failed_requests}"
    assert tile_load_s < 3.0, f"Tile load too slow: {tile_load_s:.2f}s"


if __name__ == "__main__":
    main()
