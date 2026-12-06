"""Playwright verification for v12 honesty displays in the merged Canopy frontend."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = PROJECT_ROOT / "india" / "outputs" / "app_checks_v12"
OUT_DIR.mkdir(parents=True, exist_ok=True)

API_URL = "http://127.0.0.1:8001"
APP_URL = "http://127.0.0.1:5173/#analysis"


def find_forest_point(cog, min_lon, min_lat, max_lon, max_lat):
    lons = np.linspace(min_lon + 0.05, max_lon - 0.05, 16)
    lats = np.linspace(min_lat + 0.05, max_lat - 0.05, 16)
    for lat in lats:
        for lon in lons:
            v = float(next(cog.sample([(lon, lat)], indexes=[1]))[0])
            if np.isfinite(v) and v > 20.0:
                return round(float(lat), 5), round(float(lon), 5)
    raise RuntimeError("No forest pixel found")


def find_steep_himalaya_point(cog):
    fdir = PROJECT_ROOT / "india" / "himalaya_west" / "tiles" / "features"
    for fp in sorted(fdir.glob("*_features.tif")):
        with rasterio.open(fp) as src:
            slope = src.read(18)
            forest = src.read(22)
            ys, xs = np.where((forest == 1) & np.isfinite(slope) & (slope > 32.0))
            for y_i, x_i in zip(ys[::25], xs[::25]):
                lon, lat = src.xy(int(y_i), int(x_i))
                v = float(next(cog.sample([(lon, lat)], indexes=[1]))[0])
                if np.isfinite(v) and v > 20.0:
                    return round(float(lat), 5), round(float(lon), 5)
    raise RuntimeError("No steep Himalayan point found")


def main():
    cog_path = PROJECT_ROOT / "india" / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"
    with rasterio.open(cog_path) as cog:
        pts = {
            "south_india": find_forest_point(cog, 75.2, 13.1, 75.8, 13.6),
            "western_ghats": find_forest_point(cog, 76.1, 11.0, 76.6, 11.5),
            "north_east": find_forest_point(cog, 94.0, 25.5, 94.8, 26.3),
            "himalaya_steep": find_steep_himalaya_point(cog),
        }

    console_errors = []
    failed_requests = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: console_errors.append(str(err)))
        page.on(
            "response",
            lambda r: failed_requests.append(f"{r.status} {r.url}")
            if (API_URL in r.url and r.status >= 400)
            else None,
        )

        page.goto(APP_URL, wait_until="networkidle", timeout=30000)
        page.wait_for_selector(".leaflet-container", timeout=15000)
        page.wait_for_timeout(1000)

        header_txt = page.locator("header").inner_text()
        assert "GEDI-calibrated, upper-range estimate; not field-verified" in header_txt

        def inspect(name: str, lat: float, lon: float, shot: str | None = None, steep: bool = False):
            page.get_by_label("Latitude").fill(str(lat))
            page.get_by_label("Longitude").fill(str(lon))
            page.get_by_role("button", name="Inspect coordinates").click()
            page.wait_for_timeout(900)
            panel_txt = page.locator("#inspector-panel").inner_text()
            assert "Levels are GEDI-calibrated" in panel_txt, f"{name}: missing level_note"
            assert "Averaged over about 1 km:" in panel_txt, f"{name}: missing multi-scale line"
            if steep:
                assert "Lower confidence" in panel_txt, f"{name}: missing Lower confidence"
                assert "extrapolated and likely unreliable" in panel_txt, f"{name}: missing steep warning"
            if shot:
                page.screenshot(path=str(OUT_DIR / shot))
                print(f"[SHOT] {shot}")
            print(f"[OK] {name} ({lat}, {lon})")

        inspect("south_india", *pts["south_india"], shot="01_point_south_india.png")
        inspect("western_ghats", *pts["western_ghats"])
        inspect("north_east", *pts["north_east"])
        inspect("himalaya_steep", *pts["himalaya_steep"], shot="02_point_himalaya_steep.png", steep=True)

        # Methods tab
        page.get_by_role("tab", name="Methods").click()
        page.wait_for_timeout(500)
        methods_txt = page.locator("#inspector-panel").inner_text()
        assert "Canopy is calibrated to GEDI L4A" in methods_txt
        assert "Known biases" in methods_txt
        assert "How our map compares with independent data" in methods_txt
        assert "r = 0.88" in methods_txt
        assert "Pattern agrees; absolute level is GEDI-calibrated and likely upper-range." in methods_txt
        assert "How error shrinks with area" in methods_txt
        page.screenshot(path=str(OUT_DIR / "03_methods_honesty.png"))
        print("[SHOT] 03_methods_honesty.png")

        # States tab
        page.get_by_role("tab", name="States").click()
        page.wait_for_timeout(500)
        states_txt = page.locator("#inspector-panel").inner_text()
        assert "GEDI-calibrated, upper-range estimate; not field-verified" in states_txt
        assert "Tamil Nadu" in states_txt and "Andhra Pradesh" in states_txt
        page.screenshot(path=str(OUT_DIR / "04_states_honesty.png"))
        print("[SHOT] 04_states_honesty.png")

        browser.close()

    summary = {
        "console_errors": console_errors,
        "failed_requests": failed_requests,
        "points_tested": pts,
        "screenshots": sorted([f.name for f in OUT_DIR.glob("*.png")]),
    }
    (OUT_DIR / "verify_v12_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    assert not console_errors, f"Console errors: {console_errors}"
    assert not failed_requests, f"Failed requests: {failed_requests}"


if __name__ == "__main__":
    main()
