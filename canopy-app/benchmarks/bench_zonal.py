"""Benchmark suite for Canopy point & zonal APIs (B0 baseline / B4 indexed).

Runs a fixed 12-case workload against a live uvicorn server on port 8011:
- Cold latency + warm p50 / p95 over 30 runs per case
- Concurrency scaling at 1, 8, and 32 concurrent clients
- Peak uvicorn RSS memory
- Phase-level profile of one large 250 km circle request
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from shapely.geometry import Polygon, box, mapping

APP = Path(__file__).resolve().parents[1]
VPY = APP / "backend" / ".venv" / "Scripts" / "python.exe"
BASE = "http://127.0.0.1:8011"


def build_12_cases() -> list[dict]:
    ring_2000 = [
        [76.45 + 0.15 * math.cos(2 * math.pi * i / 1999), 11.45 + 0.15 * math.sin(2 * math.pi * i / 1999)]
        for i in range(1999)
    ]
    ring_2000.append(ring_2000[0])

    hole_poly = Polygon(
        shell=[(76.20, 11.20), (76.65, 11.22), (76.72, 11.55), (76.50, 11.72), (76.18, 11.60), (76.20, 11.20)],
        holes=[[(76.35, 11.35), (76.52, 11.35), (76.52, 11.50), (76.35, 11.50), (76.35, 11.35)]],
    )
    return [
        {"name": "01_point_lookup_wg", "method": "GET", "path": "/agb?lat=11.45&lon=76.45", "body": None},
        {"name": "02_circle_small_5km", "method": "POST", "path": "/stats/circle", "body": {"lat": 11.45, "lon": 76.45, "radius_km": 5.0}},
        {"name": "03_circle_medium_30km", "method": "POST", "path": "/stats/circle", "body": {"lat": 11.6, "lon": 76.5, "radius_km": 30.0}},
        {"name": "04_circle_large_120km", "method": "POST", "path": "/stats/circle", "body": {"lat": 11.8, "lon": 76.3, "radius_km": 120.0}},
        {"name": "05_circle_max_250km", "method": "POST", "path": "/stats/circle", "body": {"lat": 11.8, "lon": 76.3, "radius_km": 250.0}},
        {"name": "06_polygon_small", "method": "POST", "path": "/stats/polygon", "body": mapping(box(76.40, 11.40, 76.50, 11.50))},
        {"name": "07_polygon_medium", "method": "POST", "path": "/stats/polygon", "body": mapping(box(75.35, 12.20, 75.75, 12.55))},
        {"name": "08_polygon_largest_24p9deg2", "method": "POST", "path": "/stats/polygon", "body": mapping(box(75.0, 10.0, 79.99, 14.99))},
        {"name": "09_polygon_with_hole", "method": "POST", "path": "/stats/polygon", "body": mapping(hole_poly)},
        {"name": "10_polygon_cross_tile_region", "method": "POST", "path": "/stats/polygon", "body": mapping(box(76.6, 12.6, 77.4, 13.4))},
        {"name": "11_polygon_partly_outside", "method": "POST", "path": "/stats/polygon", "body": mapping(box(74.5, 16.2, 75.5, 16.8))},
        {"name": "12_polygon_2000_vertices", "method": "POST", "path": "/stats/polygon", "body": {"type": "Polygon", "coordinates": [ring_2000]}},
    ]


def call_one(case: dict, timeout: float = 60.0) -> tuple[int, float]:
    data = json.dumps(case["body"]).encode("utf-8") if case["body"] is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(BASE + case["path"], data=data, headers=headers, method=case["method"])
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            return r.status, (time.perf_counter() - t0) * 1000.0
    except urllib.error.HTTPError as e:
        e.read()
        return e.code, (time.perf_counter() - t0) * 1000.0


def percentile(vals: list[float], p: float) -> float:
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(p / 100.0 * len(s))) - 1))
    return round(s[idx], 2)


def get_uvicorn_rss_mb() -> float:
    try:
        ps = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn*8011*' } | Measure-Object -Property WorkingSetSize -Maximum | Select-Object -ExpandProperty Maximum"
        out = subprocess.check_output(["pwsh", "-NoProfile", "-Command", ps], text=True).strip()
        return round(int(out) / (1024 * 1024), 1)
    except Exception:
        return -1.0


def profile_large_request_inproc(india_dir: str, spatial_index: str) -> dict:
    """Profile phase breakdown for the 250 km circle inside the backend process."""
    code = f"""
import json, math, os, time
os.environ['CANOPY_DEV_SAMPLE'] = '0'
os.environ['CANOPY_INDIA_DIR'] = r'{india_dir}'
os.environ['CANOPY_SPATIAL_INDEX'] = '{spatial_index}'
import numpy as np
from shapely import contains_xy
from shapely.geometry import Polygon, box, mapping
from shapely.ops import unary_union
from fastapi.testclient import TestClient
from api import main as m, zonal as z

with TestClient(m.app):
    lat, lon, d = math.radians(11.8), math.radians(76.3), 250.0 / 6371.0088
    coords = []
    for i in range(128):
        a = 2 * math.pi * i / 128
        la = math.asin(math.sin(lat)*math.cos(d) + math.cos(lat)*math.sin(d)*math.cos(a))
        lo = lon + math.atan2(math.sin(a)*math.sin(d)*math.cos(lat), math.cos(d) - math.sin(lat)*math.sin(la))
        coords.append([math.degrees(lo), math.degrees(la)])
    coords.append(coords[0])
    geom = Polygon(coords)
    state = m.STATE
    t0 = time.perf_counter()
    india = state['india_prep'].context if state['india_prep'] is not None else None
    eligible = geom.intersection(india) if india is not None else geom
    mapped = eligible.intersection(state['mapped_union'])
    t_geom = (time.perf_counter() - t0) * 1000.0

    src = state['cog']
    t_read = t_mask = t_area = t_lock = 0.0
    n_win = 0
    for win in z.windows(src, mapped):
        n_win += 1
        trans = src.window_transform(win)
        tl0 = time.perf_counter()
        with state['cog_lock']:
            tl1 = time.perf_counter()
            arr = src.read(1, window=win)
            tl2 = time.perf_counter()
        t_lock += (tl1 - tl0) * 1000.0
        t_read += (tl2 - tl1) * 1000.0
        tm0 = time.perf_counter()
        mask = contains_xy(mapped, (trans.c+(np.arange(arr.shape[1])+.5)*trans.a)[None,:], (trans.f+(np.arange(arr.shape[0])+.5)*trans.e)[:,None])
        valid = mask & np.isfinite(arr) & (arr > 0)
        tm1 = time.perf_counter()
        t_mask += (tm1 - tm0) * 1000.0
        if np.any(valid):
            ta0 = time.perf_counter()
            areas = np.broadcast_to(m.pixel_area_km2_per_row(trans, arr.shape[0])[:,None], arr.shape)
            _ = float(areas[valid].sum()); _ = float((arr[valid].astype(float)*areas[valid]).sum())
            t_area += (time.perf_counter() - ta0) * 1000.0
    print(json.dumps({{
        'windows_read': n_win,
        'geom_clip_ms': round(t_geom, 2),
        'lock_wait_ms': round(t_lock, 3),
        'cog_read_ms': round(t_read, 2),
        'pixel_mask_ms': round(t_mask, 2),
        'area_agg_ms': round(t_area, 2),
        'total_profiled_ms': round(t_geom + t_lock + t_read + t_mask + t_area, 2),
    }}))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(APP / "backend")
    out = subprocess.check_output([str(VPY), "-c", code], env=env, text=True).strip().splitlines()[-1]
    return json.loads(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--india-dir", default=r"c:\Users\estha\Downloads\canopy V5\india")
    ap.add_argument("--spatial-index", default="0")
    ap.add_argument("--runs", type=int, default=30)
    args = ap.parse_args()

    env = os.environ.copy()
    env["CANOPY_DEV_SAMPLE"] = "0"
    env["CANOPY_INDIA_DIR"] = args.india_dir
    env["CANOPY_SPATIAL_INDEX"] = args.spatial_index

    proc = subprocess.Popen(
        [str(VPY), "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "8011"],
        cwd=str(APP / "backend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            time.sleep(0.3)
            try:
                st, _ = call_one({"method": "GET", "path": "/health", "body": None}, timeout=3)
                if st == 200:
                    break
            except Exception:
                pass
        else:
            raise RuntimeError("Uvicorn did not start on :8011")

        cases = build_12_cases()
        per_case = {}
        peak_rss = get_uvicorn_rss_mb()

        for c in cases:
            st_cold, cold_ms = call_one(c)
            assert st_cold == 200, f"{c['name']} returned {st_cold}"
            # For the two huge shapes (250km circle & 24.9 deg2), still run full args.runs (30) for p50/p95!
            warm = []
            for _ in range(args.runs):
                st, ms = call_one(c)
                assert st == 200
                warm.append(ms)
            per_case[c["name"]] = {
                "cold_ms": round(cold_ms, 2),
                "p50_ms": round(statistics.median(warm), 2),
                "p95_ms": percentile(warm, 95),
                "min_ms": round(min(warm), 2),
                "max_ms": round(max(warm), 2),
                "runs": args.runs,
            }
            peak_rss = max(peak_rss, get_uvicorn_rss_mb())
            print(f"  {c['name']:30s} cold={cold_ms:6.1f}ms  p50={per_case[c['name']]['p50_ms']:6.1f}ms  p95={per_case[c['name']]['p95_ms']:6.1f}ms", flush=True)

        # Concurrency tests: 1, 8, 32 concurrent requests on medium polygon & large 120 km circle & point lookup
        conc = {}
        for label, case in [
            ("point_wg", cases[0]),
            ("polygon_medium", cases[6]),
            ("circle_large_120km", cases[3]),
        ]:
            conc[label] = {}
            for n_conc in (1, 8, 32):
                t0 = time.perf_counter()
                with concurrent.futures.ThreadPoolExecutor(max_workers=n_conc) as ex:
                    res = list(ex.map(lambda _: call_one(case), range(n_conc)))
                wall = (time.perf_counter() - t0) * 1000.0
                lats = [r[1] for r in res]
                errs = sum(1 for r in res if r[0] != 200)
                conc[label][str(n_conc)] = {
                    "wall_ms": round(wall, 1),
                    "p50_ms": round(statistics.median(lats), 1),
                    "p95_ms": percentile(lats, 95),
                    "errors": errs,
                }
                peak_rss = max(peak_rss, get_uvicorn_rss_mb())
                print(f"  [conc {label} x{n_conc:2d}] wall={wall:6.1f}ms p50={conc[label][str(n_conc)]['p50_ms']:6.1f}ms p95={conc[label][str(n_conc)]['p95_ms']:6.1f}ms errs={errs}", flush=True)

        profile = profile_large_request_inproc(args.india_dir, args.spatial_index)
        print("  [profile 250km circle]", profile, flush=True)

        out = {
            "spatial_index": args.spatial_index,
            "peak_rss_mb": peak_rss,
            "cases": per_case,
            "concurrency": conc,
            "profile_250km_circle": profile,
        }
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"[OK] Saved benchmark -> {args.out}", flush=True)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
