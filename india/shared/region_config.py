"""
Shared region configuration for Canopy India upscaling.

Each region defines:
- bounds: [West, South, East, North] in EPSG:4326
- start / end: date range
- drive_folder: Google Drive export folder
- test_tile: one 1x1 degree tile used for Phase 1 & Phase 2 sanity checks
"""

from pathlib import Path

EE_PROJECT = "project-c7612198-0a88-4823-8cc"
DEFAULT_START = "2019-01-01"
DEFAULT_END = "2023-12-31"
SCALE_M = 250

INDIA_ROOT = Path(__file__).resolve().parent.parent

REGIONS = {
    "moist_deciduous": {
        "name": "moist_deciduous",
        "label": "Moist Deciduous (Odisha / Chhattisgarh)",
        "bounds": [82.0, 18.5, 86.0, 22.5],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/moist_deciduous",
        "test_tile_id": "N20_E83",
        "test_tile_bounds": [83.0, 20.0, 84.0, 21.0],
        "root_dir": INDIA_ROOT / "moist_deciduous",
    },
    "dry_deciduous": {
        "name": "dry_deciduous",
        "label": "Dry Deciduous (Central India: MP / Maharashtra)",
        "bounds": [77.0, 20.0, 81.0, 23.5],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/dry_deciduous",
        "test_tile_id": "N21_E78",
        "test_tile_bounds": [78.0, 21.0, 79.0, 22.0],
        "root_dir": INDIA_ROOT / "dry_deciduous",
    },
    "northern_western_ghats": {
        "name": "northern_western_ghats",
        "label": "Northern Western Ghats (Goa / Maharashtra / Karnataka)",
        "bounds": [73.0, 13.0, 75.0, 21.0],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/northern_western_ghats",
        "test_tile_id": "N15_E74",
        "test_tile_bounds": [74.0, 15.0, 75.0, 16.0],
        "root_dir": INDIA_ROOT / "northern_western_ghats",
    },
    "north_east": {
        "name": "north_east",
        "label": "North-East India (Assam / Meghalaya / Arunachal / Mizoram)",
        "bounds": [90.0, 22.0, 97.0, 28.0],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/north_east",
        "test_tile_id": "N25_E92",
        "test_tile_bounds": [92.0, 25.0, 93.0, 26.0],
        "root_dir": INDIA_ROOT / "north_east",
    },
    "himalaya_west": {
        "name": "himalaya_west",
        "label": "Western Himalaya (Uttarakhand / Himachal)",
        "bounds": [77.0, 29.0, 81.0, 32.0],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/himalaya_west",
        "test_tile_id": "N30_E78",
        "test_tile_bounds": [78.0, 30.0, 79.0, 31.0],
        "root_dir": INDIA_ROOT / "himalaya_west",
    },
    "south_india": {
        "name": "south_india",
        "label": "South India Interior & Eastern Ghats (TN / KA / AP / TS / PY)",
        "bounds": [74.0, 8.0, 84.0, 20.0],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/south_india",
        "test_tile_id": "N13_E75",
        "test_tile_bounds": [75.0, 13.0, 76.0, 14.0],
        "root_dir": INDIA_ROOT / "south_india",
    },
}


def get_region(name: str) -> dict:
    """Return config dict for a named region."""
    if name not in REGIONS:
        raise ValueError(f"Unknown region '{name}'. Choose from: {list(REGIONS.keys())}")
    return REGIONS[name]
