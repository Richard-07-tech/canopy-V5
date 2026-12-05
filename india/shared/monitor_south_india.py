"""
Background monitor for south_india Earth Engine tasks.
- Polls every 5 minutes.
- Updates india/south_india/tile_index.csv as tasks finish.
- Cancels remaining queued/ready south_india tasks if completed south_india EECU-hours > 35.0.
- Retries a failed task once ONLY if error is a timeout and total failures <= 3.
"""
import csv
import sys
import time
from pathlib import Path
import ee

SHARED_DIR = Path(r"c:\Users\estha\Downloads\skill\india\shared")
sys.path.insert(0, str(SHARED_DIR))

from feature_stack import build_feature_stack, init_ee, SCALE_M
from gedi_filters import build_gedi_samples
from region_config import get_region

INDEX_PATH = Path(r"c:\Users\estha\Downloads\skill\india\south_india\tile_index.csv")
EECU_CAP_HRS = 35.0
MAX_FAILURES = 3
POLL_SEC = 300

def load_rows():
    with open(INDEX_PATH, "r", newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return list(r), r.fieldnames

def save_rows(rows, fieldnames):
    with open(INDEX_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

def main():
    init_ee()
    cfg = get_region("south_india")
    retried = set()

    while True:
        rows, fieldnames = load_rows()
        ops = ee.data.listOperations()
        op_by_desc = {}
        # Keep latest op per description
        for op in ops:
            meta = op.get("metadata", {})
            desc = meta.get("description", "")
            if not desc.startswith("south_india_"):
                continue
            ct = meta.get("createTime", "")
            if desc not in op_by_desc or ct > op_by_desc[desc]["metadata"].get("createTime", ""):
                op_by_desc[desc] = op

        completed_eecu_sec = 0.0
        n_done = n_run = n_fail = n_cancel = 0
        failed_list = []

        for row in rows:
            tid = row["tile_id"]
            for kind, st_col, id_col in [
                ("features", "features_status", "features_task_id"),
                ("gedi", "gedi_status", "gedi_task_id"),
            ]:
                if row[st_col] == "NOT_REQUESTED":
                    continue
                desc = f"south_india_{tid}_{kind}"
                op = op_by_desc.get(desc)
                if not op:
                    continue
                meta = op.get("metadata", {})
                raw = meta.get("state", "")
                if raw in ("SUCCEEDED", "COMPLETED"):
                    row[st_col] = "COMPLETED"
                    n_done += 1
                    completed_eecu_sec += float(meta.get("batchEecuUsageSeconds", 0.0) or 0.0)
                elif raw in ("RUNNING", "PENDING", "READY"):
                    row[st_col] = raw
                    n_run += 1
                elif raw == "FAILED":
                    row[st_col] = "FAILED"
                    n_fail += 1
                    err = op.get("error", {}).get("message", "") if op.get("error") else meta.get("errorMessage", "")
                    failed_list.append((row, tid, kind, st_col, id_col, err))
                elif raw in ("CANCELLED", "CANCEL_REQUESTED"):
                    row[st_col] = "CANCELLED"
                    n_cancel += 1

        eecu_hrs = completed_eecu_sec / 3600.0
        print(f"[{time.strftime('%H:%M:%S')}] south_india: done={n_done}, active={n_run}, failed={n_fail}, cancelled={n_cancel} | EECU={eecu_hrs:.2f}/{EECU_CAP_HRS:.0f}h", flush=True)

        # Safety cap: cancel remaining queued/ready tasks if > 35 EECU-hrs
        if eecu_hrs > EECU_CAP_HRS:
            print(f"CAP EXCEEDED ({eecu_hrs:.2f}h > {EECU_CAP_HRS}h)! Cancelling remaining queued/ready south_india tasks...", flush=True)
            for desc, op in op_by_desc.items():
                st = op.get("metadata", {}).get("state", "")
                if st in ("PENDING", "READY"):
                    try:
                        ee.data.cancelOperation(op["name"])
                        print(f"  Cancelled {desc}", flush=True)
                    except Exception as e:
                        print(f"  Failed to cancel {desc}: {e}", flush=True)
            save_rows(rows, fieldnames)
            break

        # Retry timeout failures once if total failures <= 3
        if n_fail <= MAX_FAILURES:
            for row, tid, kind, st_col, id_col, err in failed_list:
                key = (tid, kind)
                if key not in retried and "timed out" in err.lower():
                    b = [float(row["min_lon"]), float(row["min_lat"]), float(row["max_lon"]), float(row["max_lat"])]
                    tile_geom = ee.Geometry.Rectangle(b)
                    if kind == "features":
                        t = ee.batch.Export.image.toDrive(
                            image=build_feature_stack(region=tile_geom, start=cfg["start"], end=cfg["end"]),
                            description=f"south_india_{tid}_features",
                            folder=cfg["drive_folder"],
                            fileNamePrefix=f"{tid}_features",
                            region=tile_geom,
                            scale=SCALE_M,
                            crs="EPSG:4326",
                            maxPixels=1e9,
                            fileFormat="GeoTIFF",
                        )
                    else:
                        t = ee.batch.Export.table.toDrive(
                            collection=build_gedi_samples(tile_geom, start=cfg["start"], end=cfg["end"]),
                            description=f"south_india_{tid}_gedi",
                            folder=cfg["drive_folder"],
                            fileNamePrefix=f"{tid}_gedi",
                            fileFormat="CSV",
                        )
                    t.start()
                    retried.add(key)
                    row[st_col] = "QUEUED"
                    row[id_col] = t.id
                    n_run += 1
                    print(f"  Retried timeout task {tid}_{kind} -> {t.id}", flush=True)

        save_rows(rows, fieldnames)
        if n_run == 0:
            print(f"All south_india tasks finished! Done={n_done}, Failed={n_fail}, Cancelled={n_cancel}, EECU={eecu_hrs:.2f}h", flush=True)
            break
        time.sleep(POLL_SEC)

if __name__ == "__main__":
    main()
