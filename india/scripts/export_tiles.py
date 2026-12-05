"""
Phase 3: Tiling and Google Drive export for Southern Western Ghats (export_tiles.py).

- Splits [75.0, 8.0, 77.8, 13.0] into 1x1 degree tiles and builds/updates india/tile_index.csv.
- Exports per tile to Google Drive folder "canopy_india":
    (a) 250 m feature stack GeoTIFF  -> canopy_india/<tile_id>_features.tif
    (b) 250 m GEDI training table    -> canopy_india/<tile_id>_gedi.csv
- Submits tasks in small batches (default 5 at a time), polls status, updates tile_index.csv,
  and skips any tile already marked COMPLETED (fully resumable).

Usage:
  py india/scripts/export_tiles.py --limit 2    # checkpoint: export first 2 tiles only
  py india/scripts/export_tiles.py              # export all remaining tiles in batches of 5
"""

import argparse
import csv
import math
import time
from pathlib import Path
import ee

from features import (
    DEFAULT_BOUNDS,
    DEFAULT_START,
    DEFAULT_END,
    SCALE_M,
    build_feature_stack,
    init_ee,
)
from gedi_samples import build_gedi_samples

ROOT_DIR = Path(__file__).resolve().parent.parent
TILE_INDEX_PATH = ROOT_DIR / "tile_index.csv"
DRIVE_FOLDER = "canopy_india"
REGION_NAME = "western_ghats"
CSV_FIELDS = [
    "tile_id",
    "region",
    "min_lon",
    "min_lat",
    "max_lon",
    "max_lat",
    "features_status",
    "gedi_status",
]


def generate_tile_rows(bounds=DEFAULT_BOUNDS, region=REGION_NAME):
    """Split a bounding box [W, S, E, N] into 1x1 degree tiles."""
    w, s, e, n = bounds
    rows = []
    lat = math.floor(s)
    while lat < n:
        lon = math.floor(w)
        while lon < e:
            min_lon = max(w, float(lon))
            max_lon = min(e, float(lon + 1))
            min_lat = max(s, float(lat))
            max_lat = min(n, float(lat + 1))
            tile_id = f"N{int(lat):02d}_E{int(lon):02d}"
            rows.append(
                {
                    "tile_id": tile_id,
                    "region": region,
                    "min_lon": f"{min_lon:.4f}",
                    "min_lat": f"{min_lat:.4f}",
                    "max_lon": f"{max_lon:.4f}",
                    "max_lat": f"{max_lat:.4f}",
                    "features_status": "PENDING",
                    "gedi_status": "PENDING",
                }
            )
            lon += 1
        lat += 1
    return rows


def load_or_create_index():
    """Load existing tile_index.csv or create it if missing."""
    if TILE_INDEX_PATH.exists():
        with open(TILE_INDEX_PATH, "r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    rows = generate_tile_rows()
    save_index(rows)
    print(f"Created {TILE_INDEX_PATH} with {len(rows)} tiles.")
    return rows


def save_index(rows):
    """Write tile_index.csv atomically."""
    TILE_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(TILE_INDEX_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def start_tile_exports(row, start=DEFAULT_START, end=DEFAULT_END):
    """Submit feature GeoTIFF and GEDI CSV exports to Google Drive for one tile."""
    tile_id = row["tile_id"]
    bounds = [
        float(row["min_lon"]),
        float(row["min_lat"]),
        float(row["max_lon"]),
        float(row["max_lat"]),
    ]
    tile_geom = ee.Geometry.Rectangle(bounds)
    started = []

    if row["features_status"] != "COMPLETED":
        stack = build_feature_stack(region=tile_geom, start=start, end=end)
        task_img = ee.batch.Export.image.toDrive(
            image=stack,
            description=f"{tile_id}_features",
            folder=DRIVE_FOLDER,
            fileNamePrefix=f"{tile_id}_features",
            region=tile_geom,
            scale=SCALE_M,
            crs="EPSG:4326",
            maxPixels=1e9,
            fileFormat="GeoTIFF",
        )
        task_img.start()
        row["features_status"] = "RUNNING"
        started.append((row, "features_status", task_img))
        print(f"  Started GeoTIFF export: {tile_id}_features -> Drive/{DRIVE_FOLDER}")

    if row["gedi_status"] != "COMPLETED":
        fc = build_gedi_samples(tile_geom, start=start, end=end)
        task_tbl = ee.batch.Export.table.toDrive(
            collection=fc,
            description=f"{tile_id}_gedi",
            folder=DRIVE_FOLDER,
            fileNamePrefix=f"{tile_id}_gedi",
            fileFormat="CSV",
        )
        task_tbl.start()
        row["gedi_status"] = "RUNNING"
        started.append((row, "gedi_status", task_tbl))
        print(f"  Started GEDI CSV export: {tile_id}_gedi -> Drive/{DRIVE_FOLDER}")

    return started


def poll_tasks(active_tasks, all_rows, poll_interval=20):
    """Poll active Earth Engine tasks until all finish, updating tile_index.csv."""
    while active_tasks:
        still_running = []
        for row, field, task in active_tasks:
            st = task.status()
            state = st.get("state", "UNKNOWN")
            if state in ("READY", "RUNNING"):
                still_running.append((row, field, task))
            else:
                row[field] = state
                msg = st.get("error_message", "")
                extra = f" ({msg})" if msg else ""
                print(f"  [{state}] {row['tile_id']} {field}{extra}")
        save_index(all_rows)
        if not still_running:
            break
        print(f"  Waiting on {len(still_running)} task(s)...")
        time.sleep(poll_interval)
        active_tasks = still_running


def main():
    parser = argparse.ArgumentParser(description="Export Canopy tiles to Google Drive.")
    parser.add_argument("--batch-size", type=int, default=5, help="Tiles per batch (default 5)")
    parser.add_argument("--limit", type=int, default=0, help="Max tiles to process (0 = all)")
    parser.add_argument("--tile-ids", nargs="*", help="Optional specific tile IDs (e.g. N11_E76 N11_E75)")
    parser.add_argument("--poll-seconds", type=int, default=20, help="Seconds between status checks")
    args = parser.parse_args()

    init_ee()
    rows = load_or_create_index()

    # Select tiles that are not yet fully completed
    pending = [
        r for r in rows
        if (r["features_status"] != "COMPLETED" or r["gedi_status"] != "COMPLETED")
        and (not args.tile_ids or r["tile_id"] in args.tile_ids)
    ]

    if args.limit > 0:
        pending = pending[: args.limit]

    if not pending:
        print("All requested tiles are already COMPLETED in tile_index.csv.")
        return

    print(f"Processing {len(pending)} tile(s) in batches of {args.batch_size}...")
    for i in range(0, len(pending), args.batch_size):
        batch = pending[i : i + args.batch_size]
        print(f"\n--- Batch {i // args.batch_size + 1} ({len(batch)} tile(s)) ---")
        active = []
        for row in batch:
            active.extend(start_tile_exports(row))
        save_index(rows)
        poll_tasks(active, rows, poll_interval=args.poll_seconds)

    done_feat = sum(1 for r in rows if r["features_status"] == "COMPLETED")
    done_gedi = sum(1 for r in rows if r["gedi_status"] == "COMPLETED")
    print(f"\nSummary: {done_feat}/{len(rows)} feature tiles COMPLETED, {done_gedi}/{len(rows)} GEDI tiles COMPLETED.")


if __name__ == "__main__":
    main()
