"""
Submit Plan (c) Earth Engine exports for South India (37 tiles = 52 tasks: 15 features+GEDI, 22 features-only).
Reuses EXACT unchanged build_feature_stack and build_gedi_samples.
"""
import csv
import json
import sys
from pathlib import Path
import ee

SHARED_DIR = Path(r"c:\Users\estha\Downloads\skill\india\shared")
sys.path.insert(0, str(SHARED_DIR))

from feature_stack import build_feature_stack, init_ee, SCALE_M
from gedi_filters import build_gedi_samples
from region_config import get_region

PLAN_JSON = Path(r"C:\Users\estha\.gemini\antigravity\brain\222dfe4d-a967-4a46-ae46-971e8f945faf\scratch\south_india_plan.json")

FEATURES_GEDI_TILES = [
    "N13_E75", "N18_E80", "N17_E81", "N13_E79", "N11_E78",
    "N15_E78", "N12_E79", "N16_E80", "N18_E79", "N09_E78",
    "N14_E78", "N19_E77", "N16_E82", "N13_E77", "N08_E78",
]

FEATURES_ONLY_TILES = [
    "N18_E81", "N17_E82", "N17_E80", "N19_E79", "N12_E78",
    "N19_E78", "N14_E79", "N10_E78", "N14_E75", "N13_E76",
    "N16_E81", "N17_E83", "N11_E79", "N12_E74", "N10_E79",
    "N15_E79", "N18_E78", "N16_E78", "N13_E78", "N12_E80",
    "N16_E79", "N13_E80",
]

CSV_FIELDS = [
    "tile_id", "region", "min_lon", "min_lat", "max_lon", "max_lat",
    "states", "tree_cover_fraction", "export_type",
    "features_status", "gedi_status", "features_task_id", "gedi_task_id",
]

def parse_bounds(tid: str):
    # N13_E75 -> [75.0, 13.0, 76.0, 14.0]
    lat = int(tid[1:3])
    lon = int(tid[5:7])
    return [float(lon), float(lat), float(lon + 1), float(lat + 1)]

def main():
    cfg = get_region("south_india")
    root = cfg["root_dir"]
    for sub in ["models", "outputs", "scripts", "tiles"]:
        (root / sub).mkdir(parents=True, exist_ok=True)

    # Load metadata (states, tree_cover_pct) from plan json
    meta_by_tid = {}
    if PLAN_JSON.exists():
        plan = json.loads(PLAN_JSON.read_text(encoding="utf-8"))
        for row in plan.get("candidates_table", []):
            meta_by_tid[row["tile_id"]] = row

    print("=== SOUTH INDIA PLAN (c) SUBMISSION ===")
    print(f"Features + GEDI ({len(FEATURES_GEDI_TILES)}): {', '.join(FEATURES_GEDI_TILES)}")
    print(f"Features only   ({len(FEATURES_ONLY_TILES)}): {', '.join(FEATURES_ONLY_TILES)}")
    print(f"Total: 37 tiles | 52 Earth Engine tasks -> Drive/{cfg['drive_folder']}")
    print("Projected cost: Expected ~19.5 EECU-hours | High ~26.8 EECU-hours\n", flush=True)

    init_ee()

    rows = []
    submitted_descs = set()
    all_specs = [(t, "features_gedi") for t in FEATURES_GEDI_TILES] + [(t, "features_only") for t in FEATURES_ONLY_TILES]

    for tid, etype in all_specs:
        b = parse_bounds(tid)
        tile_geom = ee.Geometry.Rectangle(b)
        m = meta_by_tid.get(tid, {})
        tc_frac = round(float(m.get("tree_cover_pct", 0.0)) / 100.0, 4)
        states_str = m.get("states", "")

        # Features task
        desc_f = f"south_india_{tid}_features"
        stack = build_feature_stack(region=tile_geom, start=cfg["start"], end=cfg["end"])
        task_img = ee.batch.Export.image.toDrive(
            image=stack,
            description=desc_f,
            folder=cfg["drive_folder"],
            fileNamePrefix=f"{tid}_features",
            region=tile_geom,
            scale=SCALE_M,
            crs="EPSG:4326",
            maxPixels=1e9,
            fileFormat="GeoTIFF",
        )
        task_img.start()
        submitted_descs.add(desc_f)

        # GEDI task (only for features_gedi)
        if etype == "features_gedi":
            desc_g = f"south_india_{tid}_gedi"
            fc = build_gedi_samples(tile_geom, start=cfg["start"], end=cfg["end"])
            task_tbl = ee.batch.Export.table.toDrive(
                collection=fc,
                description=desc_g,
                folder=cfg["drive_folder"],
                fileNamePrefix=f"{tid}_gedi",
                fileFormat="CSV",
            )
            task_tbl.start()
            submitted_descs.add(desc_g)
            g_status = "QUEUED"
            g_id = task_tbl.id
        else:
            g_status = "NOT_REQUESTED"
            g_id = ""

        rows.append({
            "tile_id": tid,
            "region": "south_india",
            "min_lon": f"{b[0]:.4f}",
            "min_lat": f"{b[1]:.4f}",
            "max_lon": f"{b[2]:.4f}",
            "max_lat": f"{b[3]:.4f}",
            "states": states_str,
            "tree_cover_fraction": f"{tc_frac:.4f}",
            "export_type": etype,
            "features_status": "QUEUED",
            "gedi_status": g_status,
            "features_task_id": task_img.id,
            "gedi_task_id": g_id,
        })
        print(f"  Queued {tid} ({etype}) -> img={task_img.id}" + (f", gedi={g_id}" if g_id else ""), flush=True)

    index_path = root / "tile_index.csv"
    with open(index_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nSaved {index_path} ({len(rows)} rows)", flush=True)

    # Verify via ee.data.listOperations()
    ops = ee.data.listOperations()
    active_states = {"PENDING", "READY", "RUNNING"}
    queued_running = 0
    completed = 0
    for op in ops:
        meta = op.get("metadata", {})
        desc = meta.get("description", "")
        st = meta.get("state", "")
        if desc in submitted_descs:
            if st in active_states:
                queued_running += 1
            elif st in ("SUCCEEDED", "COMPLETED"):
                completed += 1

    print(f"\n=== VERIFICATION ===")
    print(f"Submitted: {len(submitted_descs)} | Confirmed QUEUED/RUNNING: {queued_running} | COMPLETED: {completed}")
    if queued_running + completed == len(submitted_descs):
        print("VERIFICATION PASSED: All 52 south_india tasks confirmed in Earth Engine cloud queue!")
    else:
        print("WARNING: Count mismatch — inspect EE tasks console.")

if __name__ == "__main__":
    main()
