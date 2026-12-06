"""Permanent correctness invariants and fuzz tests for Canopy zonal & point APIs (Part C2)."""
from __future__ import annotations

import concurrent.futures
import csv
import json
import math
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import unary_union

from api.main import CFG, STATE, app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# (a) Additivity: split a polygon along a line placed BETWEEN pixel centres
def test_invariant_additivity_split_between_centres(client: TestClient):
    src = STATE["cog"]
    tr = src.transform
    # Pick exact pixel column edge (between pixel centres) near lon=76.5
    col_edge = round((76.5 - tr.c) / tr.a)
    split_lon = tr.c + col_edge * tr.a
    west = box(76.25, 11.25, split_lon, 11.65)
    east = box(split_lon, 11.25, 76.75, 11.65)
    whole = box(76.25, 11.25, 76.75, 11.65)

    rw = client.post("/stats/polygon", json=mapping(west)).json()
    re_ = client.post("/stats/polygon", json=mapping(east)).json()
    rall = client.post("/stats/polygon", json=mapping(whole)).json()

    assert rw["tree_cover_pixels"] + re_["tree_cover_pixels"] == rall["tree_cover_pixels"]
    assert rw["tree_cover_area_km2"] + re_["tree_cover_area_km2"] == pytest.approx(rall["tree_cover_area_km2"], abs=0.0005)
    assert rw["total_carbon_mt_c"] + re_["total_carbon_mt_c"] == pytest.approx(rall["total_carbon_mt_c"], abs=0.000005)


# (b) Holes: outer minus hole equals the shape with the hole
def test_invariant_hole_subtraction(client: TestClient):
    shell = [(76.20, 11.20), (76.65, 11.22), (76.72, 11.55), (76.50, 11.72), (76.18, 11.60), (76.20, 11.20)]
    hole = [(76.35, 11.35), (76.52, 11.35), (76.52, 11.50), (76.35, 11.50), (76.35, 11.35)]
    r_outer = client.post("/stats/polygon", json=mapping(Polygon(shell))).json()
    r_hole = client.post("/stats/polygon", json=mapping(Polygon(hole))).json()
    r_with = client.post("/stats/polygon", json=mapping(Polygon(shell, [hole]))).json()

    assert r_outer["tree_cover_pixels"] - r_hole["tree_cover_pixels"] == r_with["tree_cover_pixels"]
    assert r_outer["total_carbon_mt_c"] - r_hole["total_carbon_mt_c"] == pytest.approx(r_with["total_carbon_mt_c"], abs=0.000005)


# (c) Circle vs 128-gon and 1,024-gon of the same spherical circle converge
def test_invariant_circle_convergence(client: TestClient):
    def sph_poly(lat_deg: float, lon_deg: float, r_km: float, n: int) -> dict:
        lat, lon, d = math.radians(lat_deg), math.radians(lon_deg), r_km / 6371.0088
        pts = []
        for i in range(n):
            a = 2 * math.pi * i / n
            la = math.asin(math.sin(lat) * math.cos(d) + math.cos(lat) * math.sin(d) * math.cos(a))
            lo = lon + math.atan2(math.sin(a) * math.sin(d) * math.cos(lat), math.cos(d) - math.sin(lat) * math.sin(la))
            pts.append([math.degrees(lo), math.degrees(la)])
        pts.append(pts[0])
        return {"type": "Polygon", "coordinates": [pts]}

    rc = client.post("/stats/circle", json={"lat": 11.45, "lon": 76.45, "radius_km": 15.0}).json()
    r128 = client.post("/stats/polygon", json=sph_poly(11.45, 76.45, 15.0, 128)).json()
    r1024 = client.post("/stats/polygon", json=sph_poly(11.45, 76.45, 15.0, 1024)).json()

    assert rc["tree_cover_pixels"] == r128["tree_cover_pixels"]
    assert rc["total_carbon_mt_c"] == pytest.approx(r128["total_carbon_mt_c"], abs=1e-6)
    assert abs(r1024["tree_cover_area_km2"] - rc["tree_cover_area_km2"]) / rc["tree_cover_area_km2"] < 0.002
    assert abs(r1024["total_carbon_mt_c"] - rc["total_carbon_mt_c"]) / rc["total_carbon_mt_c"] < 0.002


# (d) Polygon vertex starting order and ring orientation (CW vs CCW) don't change results
def test_invariant_orientation_and_vertex_rotation(client: TestClient):
    ring = [(76.25, 11.25), (76.60, 11.27), (76.65, 11.58), (76.30, 11.62), (76.25, 11.25)]
    reversed_ring = list(reversed(ring))
    rotated_ring = ring[2:-1] + ring[:2] + [ring[2]]

    r1 = client.post("/stats/polygon", json={"type": "Polygon", "coordinates": [ring]}).json()
    r2 = client.post("/stats/polygon", json={"type": "Polygon", "coordinates": [reversed_ring]}).json()
    r3 = client.post("/stats/polygon", json={"type": "Polygon", "coordinates": [rotated_ring]}).json()

    for other in (r2, r3):
        assert other["tree_cover_pixels"] == r1["tree_cover_pixels"]
        assert other["tree_cover_area_km2"] == r1["tree_cover_area_km2"]
        assert other["total_carbon_mt_c"] == r1["total_carbon_mt_c"]


# (e) Deterministic across repeated calls and across 8 threads
def test_invariant_deterministic_multithreaded(client: TestClient):
    poly = mapping(box(76.25, 11.25, 76.70, 11.65))
    ref = client.post("/stats/polygon", json=poly).json()

    def worker(_):
        return client.post("/stats/polygon", json=poly).json()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(worker, range(8)))
    for d in results:
        assert d["tree_cover_pixels"] == ref["tree_cover_pixels"]
        assert d["tree_cover_area_km2"] == ref["tree_cover_area_km2"]
        assert d["total_carbon_mt_c"] == ref["total_carbon_mt_c"]


# (f) Mapped fraction in [0, 1] and equals tile-footprint overlap
def test_invariant_mapped_fraction(client: TestClient):
    poly = box(76.3, 11.3, 76.7, 11.7)
    r = client.post("/stats/polygon", json=mapping(poly)).json()
    assert 0.0 <= r["covered_fraction"] <= 1.0
    assert r["covered_fraction"] == pytest.approx(1.0, abs=1e-4)


# (g) Shape fully outside coverage returns 404, never zeros
def test_invariant_outside_coverage_404(client: TestClient):
    r = client.post("/stats/polygon", json=mapping(box(71.2, 26.8, 71.5, 27.1)))
    assert r.status_code == 404
    err = r.json()["detail"]["error"]
    assert err in ("outside_coverage", "outside_dev_sample")


# (h) State polygons vs india_state_biomass_v6.csv (Kerala, Assam, Uttarakhand, Mizoram)
def test_invariant_state_polygons_match_csv(client: TestClient):
    if CFG.dev_sample or not STATE["boundaries_loaded"]:
        pytest.skip("Full production state consistency requires CANOPY_DEV_SAMPLE=0 and GADM boundaries")

    csv_states: dict[str, dict[str, float]] = {}
    with open(CFG.state_csv_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            nm = row["state"].strip()
            a = float(row.get("forest_area_km2") or row.get("tree_cover_area_km2") or 0)
            c = float(row.get("total_carbon_mt_c") or 0)
            if nm not in csv_states:
                csv_states[nm] = {"area": 0.0, "carbon": 0.0}
            csv_states[nm]["area"] += a
            csv_states[nm]["carbon"] += c

    adm1 = json.loads(CFG.adm1_path.read_text(encoding="utf-8"))

    def count_v(g):
        if g.geom_type == "Polygon":
            return len(g.exterior.coords) + sum(len(r.coords) for r in g.interiors)
        return sum(count_v(p) for p in g.geoms) if g.geom_type == "MultiPolygon" else 0

    def split_bbox(g, cap=20.0):
        x0, y0, x1, y1 = g.bounds
        if (x1 - x0) * (y1 - y0) <= cap:
            return [g]
        if (x1 - x0) >= (y1 - y0):
            xm = (x0 + x1) / 2
            ps = [g.intersection(box(x0, y0, xm, y1)), g.intersection(box(xm, y0, x1, y1))]
        else:
            ym = (y0 + y1) / 2
            ps = [g.intersection(box(x0, y0, x1, ym)), g.intersection(box(x0, ym, x1, y1))]
        out = []
        for p in ps:
            if p.is_empty:
                continue
            if p.geom_type == "GeometryCollection":
                p = unary_union([q for q in p.geoms if q.geom_type in ("Polygon", "MultiPolygon")])
            if not p.is_empty and p.geom_type in ("Polygon", "MultiPolygon"):
                out.extend(split_bbox(p, cap))
        return out

    for st_name in ("Kerala", "Assam", "Uttarakhand", "Mizoram"):
        feats = [f for f in adm1["features"] if f["properties"].get("NAME_1") == st_name]
        raw = unary_union([shape(f["geometry"]).buffer(0) for f in feats])
        tot_a = tot_c = 0.0
        for part in split_bbox(raw):
            cur = part
            tol = 0.0
            while count_v(cur) > 1950:
                tol = 0.0005 if tol == 0.0 else tol * 2.0
                cur = part.simplify(tol, preserve_topology=True).buffer(0)
            resp = client.post("/stats/polygon", json=mapping(cur))
            assert resp.status_code == 200
            d = resp.json()
            tot_a += d["tree_cover_area_km2"]
            tot_c += d["total_carbon_mt_c"]
        assert abs(tot_a - csv_states[st_name]["area"]) / csv_states[st_name]["area"] < 0.02
        assert abs(tot_c - csv_states[st_name]["carbon"]) / csv_states[st_name]["carbon"] < 0.02


# (i) Fuzz the API with 500 seeded random/malformed bodies: only 4xx, never 500 or hang
def test_invariant_fuzz_500_malformed_bodies(client: TestClient):
    rng = random.Random(424242)
    malformed_templates = [
        lambda: {},
        lambda: {"type": rng.choice(["Point", "LineString", "GeometryCollection", "Bogus", None, 123])},
        lambda: {"type": "Polygon", "coordinates": []},
        lambda: {"type": "Polygon", "coordinates": [[[]]]},
        lambda: {"type": "Polygon", "coordinates": [[[rng.uniform(-400, 400), rng.uniform(-200, 200)] for _ in range(rng.randint(1, 5))]]},
        lambda: {"type": "Polygon", "coordinates": [[[76.3, 11.3, 50.0], [76.4, 11.3, 50.0], [76.4, 11.4, 50.0], [76.3, 11.3, 50.0]]]},
        lambda: {"type": "Polygon", "coordinates": "not-a-list"},
        lambda: {"type": "Polygon", "coordinates": [[["76.3", "11.3"], [76.4, 11.3], [76.4, 11.4], [76.3, 11.3]]]},
        lambda: {"type": "Polygon", "coordinates": [[[True, False], [76.4, 11.3], [76.4, 11.4], [76.3, 11.3]]]},
        lambda: {"type": "MultiPolygon", "coordinates": [[[[[76.3, 11.3]]]]]},
        lambda: {"lat": rng.uniform(-200, 200), "lon": rng.uniform(-400, 400), "radius_km": rng.choice([-5, 0, 251, 9999, "abc"])},
    ]
    for i in range(500):
        endpoint = "/stats/circle" if i % 4 == 0 else "/stats/polygon"
        if i % 10 == 0:
            r = client.post(endpoint, content=b"{bad json" + str(i).encode(), headers={"Content-Type": "application/json"})
        else:
            body = malformed_templates[rng.randrange(len(malformed_templates))]()
            r = client.post(endpoint, json=body)
        assert r.status_code != 500, f"Fuzz #{i} caused 500: {r.text}"
        assert r.status_code in (200, 400, 404, 413, 422), f"Unexpected status {r.status_code}"
