"""
Batch Export Orchestrator for all 47 PENDING tiles across western_ghats, moist_deciduous, dry_deciduous.
Reuses india/shared/export_tiles.py, feature_stack.py, and gedi_filters.py unchanged.

Safety rules:
- Batches of 5 tiles at a time, polling until each batch finishes.
- Updates each region's tile_index.csv continuously.
- Retries any FAILED task once.
- Stops submitting new batches if cumulative EECU-hours (starting at 4.0) > 90.0 or if > 3 tasks permanently fail.
"""

import time
from pathlib import Path
import ee

from feature_stack import init_ee, DEFAULT_START, DEFAULT_END
from export_tiles import load_or_create_index, save_index, start_tile_exports

INDIA_ROOT = Path(__file__).resolve().parent.parent

REGION_CONFIGS = [
    {
        "name": "western_ghats",
        "bounds": [75.0, 8.0, 77.8, 13.0],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/western_ghats",
        "index_path": INDIA_ROOT / "tile_index.csv",
    },
    {
        "name": "moist_deciduous",
        "bounds": [82.0, 18.5, 86.0, 22.5],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/moist_deciduous",
        "index_path": INDIA_ROOT / "moist_deciduous" / "tile_index.csv",
    },
    {
        "name": "dry_deciduous",
        "bounds": [77.0, 20.0, 81.0, 23.5],
        "start": DEFAULT_START,
        "end": DEFAULT_END,
        "drive_folder": "canopy_india/dry_deciduous",
        "index_path": INDIA_ROOT / "dry_deciduous" / "tile_index.csv",
    },
]

PRIOR_EECU_HRS = 4.0
MAX_EECU_HRS = 90.0
MAX_FAILURES = 3
BATCH_SIZE = 5
POLL_SECONDS = 25


def get_task_eecu_hours(task, st):
    """Read EECU-hours from a completed Earth Engine task."""
    sec = st.get("batch_eecu_usage_seconds")
    if sec is None and "name" in st:
        try:
            op = ee.data.getOperation(st["name"])
            sec = op.get("metadata", {}).get("batchEecuUsageSeconds")
        except Exception:
            sec = None
    return (float(sec) / 3600.0) if sec is not None else 0.0


def main():
    init_ee()

    # Load all 3 tile_index.csv files and build global pending queue
    region_rows = {}
    pending_queue = []
    for cfg in REGION_CONFIGS:
        rows = load_or_create_index(cfg["index_path"], cfg["bounds"], cfg["name"])
        region_rows[cfg["name"]] = (cfg, rows)
        for r in rows:
            if r["features_status"] != "COMPLETED" or r["gedi_status"] != "COMPLETED":
                pending_queue.append((cfg, rows, r))

    print(f"Found {len(pending_queue)} PENDING tile(s) across 3 regions.", flush=True)
    cum_eecu_hrs = PRIOR_EECU_HRS
    perm_failures = 0
    stop_reason = None

    for b_idx in range(0, len(pending_queue), BATCH_SIZE):
        if cum_eecu_hrs >= MAX_EECU_HRS:
            stop_reason = f"EECU limit reached ({cum_eecu_hrs:.2f} >= {MAX_EECU_HRS} EECU-hrs)"
            break
        if perm_failures > MAX_FAILURES:
            stop_reason = f"Failure limit exceeded ({perm_failures} > {MAX_FAILURES} failed tasks)"
            break

        batch = pending_queue[b_idx : b_idx + BATCH_SIZE]
        batch_num = b_idx // BATCH_SIZE + 1
        print(f"\n=== Batch {batch_num} ({len(batch)} tiles) | Cum EECU: {cum_eecu_hrs:.2f}h | Fails: {perm_failures} ===", flush=True)

        # Each item: [cfg, all_rows, row, field, task, retries_done]
        active = []
        touched_regions = set()
        for cfg, all_rows, row in batch:
            started = start_tile_exports(row, cfg)
            touched_regions.add(cfg["name"])
            for r_obj, field, task in started:
                active.append([cfg, all_rows, r_obj, field, task, 0])

        for rname in touched_regions:
            c, rs = region_rows[rname]
            save_index(c["index_path"], rs)

        # Poll until batch finishes (with 1 retry on failure)
        while active:
            still_running = []
            for item in active:
                cfg, all_rows, row, field, task, retries = item
                st = task.status()
                state = st.get("state", "UNKNOWN")
                if state in ("READY", "RUNNING"):
                    still_running.append(item)
                elif state == "COMPLETED":
                    row[field] = "COMPLETED"
                    eecu = get_task_eecu_hours(task, st)
                    cum_eecu_hrs += eecu
                    print(f"  [COMPLETED] {cfg['name']}/{row['tile_id']} {field} (+{eecu:.3f}h -> {cum_eecu_hrs:.2f}h)", flush=True)
                else:
                    err = st.get("error_message", "")
                    if retries == 0:
                        print(f"  [{state}] {cfg['name']}/{row['tile_id']} {field} ({err}) -> RETRYING ONCE", flush=True)
                        row[field] = "PENDING"
                        retried = start_tile_exports(row, cfg)
                        for r_obj, f_name, new_task in retried:
                            if f_name == field:
                                still_running.append([cfg, all_rows, r_obj, f_name, new_task, 1])
                    else:
                        row[field] = "FAILED"
                        perm_failures += 1
                        print(f"  [FAILED PERMANENTLY] {cfg['name']}/{row['tile_id']} {field} ({err})", flush=True)

            for rname in touched_regions:
                c, rs = region_rows[rname]
                save_index(c["index_path"], rs)

            if not still_running:
                break
            time.sleep(POLL_SECONDS)
            active = still_running

    print("\n" + "=" * 76)
    print("FINAL BATCH EXPORT SUMMARY")
    print("=" * 76)
    if stop_reason:
        print(f"STOPPED EARLY: {stop_reason}")
    for cfg in REGION_CONFIGS:
        _, rows = region_rows[cfg["name"]]
        done_both = sum(1 for r in rows if r["features_status"] == "COMPLETED" and r["gedi_status"] == "COMPLETED")
        failed = sum(1 for r in rows if r["features_status"] == "FAILED" or r["gedi_status"] == "FAILED")
        pending = len(rows) - done_both - failed
        print(
            f"  {cfg['name']:<16s} | completed: {done_both:2d}/{len(rows):2d} | failed: {failed:2d} | "
            f"pending: {pending:2d} | Drive: {cfg['drive_folder']}"
        )
    print(f"Cumulative EECU-hours used (incl. {PRIOR_EECU_HRS:.1f}h prior): {cum_eecu_hrs:.2f} / 150.00 EECU-hrs", flush=True)


if __name__ == "__main__":
    main()
