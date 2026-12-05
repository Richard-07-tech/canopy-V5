"""
Phase 3: Tiling and Google Drive export for any Canopy India region (export_tiles.py).

Usage:
  py india/shared/export_tiles.py --region moist_deciduous --limit 1
  py india/shared/export_tiles.py --region dry_deciduous --limit 1
"""

import argparse
import csv
import math
import time
import ee

from feature_stack import build_feature_stack, init_ee, SCALE_M
from gedi_filters import build_gedi_samples
from region_config import get_region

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


def generate_tile_rows(bounds, region_name):
    w, s, e, n = bounds
    rows = []
    lat = math.floor(s)
    while lat < n - 1e-6:
        lon = math.floor(w)
        while lon < e - 1e-6:
            min_lon = max(w, float(lon))
            max_lon = min(e, float(lon + 1))
            min_lat = max(s, float(lat))
            max_lat = min(n, float(lat + 1))
            tile_id = f"N{int(lat):02d}_E{int(lon):02d}"
            rows.append(
                {
                    "tile_id": tile_id,
                    "region": region_name,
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


def load_or_create_index(index_path, bounds, region_name):
    if index_path.exists():
        with open(index_path, "r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    rows = generate_tile_rows(bounds, region_name)
    save_index(index_path, rows)
    print(f"Created {index_path} with {len(rows)} tiles.")
    return rows


def save_index(index_path, rows):
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def start_tile_exports(row, cfg):
    tile_id = row["tile_id"]
    bounds = [
        float(row["min_lon"]),
        float(row["min_lat"]),
        float(row["max_lon"]),
        float(row["max_lat"]),
    ]
    tile_geom = ee.Geometry.Rectangle(bounds)
    folder = cfg["drive_folder"]
    started = []

    if row["features_status"] != "COMPLETED":
        stack = build_feature_stack(region=tile_geom, start=cfg["start"], end=cfg["end"])
        task_img = ee.batch.Export.image.toDrive(
            image=stack,
            description=f"{cfg['name']}_{tile_id}_features",
            folder=folder,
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
        print(f"  Started GeoTIFF: {tile_id}_features -> Drive/{folder}", flush=True)

    if row["gedi_status"] != "COMPLETED":
        fc = build_gedi_samples(tile_geom, start=cfg["start"], end=cfg["end"])
        task_tbl = ee.batch.Export.table.toDrive(
            collection=fc,
            description=f"{cfg['name']}_{tile_id}_gedi",
            folder=folder,
            fileNamePrefix=f"{tile_id}_gedi",
            fileFormat="CSV",
        )
        task_tbl.start()
        row["gedi_status"] = "RUNNING"
        started.append((row, "gedi_status", task_tbl))
        print(f"  Started GEDI CSV: {tile_id}_gedi -> Drive/{folder}", flush=True)

    return started


def poll_tasks(active_tasks, index_path, all_rows, poll_interval=20):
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
                print(f"  [{state}] {row['tile_id']} {field}{extra}", flush=True)
        save_index(index_path, all_rows)
        if not still_running:
            break
        time.sleep(poll_interval)
        active_tasks = still_running


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True, choices=["moist_deciduous", "dry_deciduous"])
    parser.add_argument("--batch-size", type=int, default=2, help="Tiles per batch (default 2 = 4 tasks)")
    parser.add_argument("--limit", type=int, default=0, help="Max tiles to export (0 = all)")
    parser.add_argument("--tile-ids", nargs="*", help="Specific tile IDs")
    parser.add_argument("--index-only", action="store_true", help="Only build tile_index.csv without exporting")
    parser.add_argument("--no-poll", action="store_true", help="Submit tasks and exit without polling")
    parser.add_argument("--poll-seconds", type=int, default=20)
    args = parser.parse_args()

    cfg = get_region(args.region)
    index_path = cfg["root_dir"] / "tile_index.csv"
    rows = load_or_create_index(index_path, cfg["bounds"], cfg["name"])

    if args.index_only:
        print(f"Index ready for {cfg['name']}: {len(rows)} tiles.")
        return

    init_ee()
    pending = [
        r for r in rows
        if (r["features_status"] != "COMPLETED" or r["gedi_status"] != "COMPLETED")
        and (not args.tile_ids or r["tile_id"] in args.tile_ids)
    ]
    if args.limit > 0:
        pending = pending[: args.limit]

    if not pending:
        print(f"All requested tiles for {cfg['name']} are already COMPLETED.")
        return

    for i in range(0, len(pending), args.batch_size):
        batch = pending[i : i + args.batch_size]
        active = []
        for row in batch:
            active.extend(start_tile_exports(row, cfg))
        save_index(index_path, rows)
        if not args.no_poll:
            poll_tasks(active, index_path, rows, poll_interval=args.poll_seconds)


if __name__ == "__main__":
    main()
