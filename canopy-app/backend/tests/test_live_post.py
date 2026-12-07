"""Live uvicorn HTTP POST regression tests (guards against middleware stream bugs)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_server_url():
    port = _free_port()
    env = os.environ.copy()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError(f"Live uvicorn exited early with code {proc.returncode}")
            try:
                r = httpx.get(f"{base}/health", timeout=2.0)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("Live uvicorn did not become ready within 15 seconds")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_live_post_valid_small_polygon(live_server_url: str):
    poly = {
        "type": "Polygon",
        "coordinates": [[[76.40, 11.40], [76.50, 11.40], [76.50, 11.50], [76.40, 11.50], [76.40, 11.40]]],
    }
    r = httpx.post(f"{live_server_url}/stats/polygon", json=poly, timeout=10.0)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["tree_cover_pixels"] > 0
    assert d["mean_agb_mg_ha"] > 0


def test_live_post_valid_circle(live_server_url: str):
    r = httpx.post(
        f"{live_server_url}/stats/circle",
        json={"lat": 11.45, "lon": 76.45, "radius_km": 5.0},
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["tree_cover_pixels"] > 0
    assert d["circle"]["radius_km"] == 5.0


def test_live_post_oversized_body_413(live_server_url: str):
    huge = json.dumps({
        "type": "Polygon",
        "coordinates": [[[76.40, 11.40], [76.50, 11.40], [76.50, 11.50], [76.40, 11.40]]],
        "pad": "A" * (1200 * 1024),
    }).encode("utf-8")
    r = httpx.post(
        f"{live_server_url}/stats/polygon",
        content=huge,
        headers={"Content-Type": "application/json"},
        timeout=10.0,
    )
    assert r.status_code == 413, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert d["detail"]["error"] == "payload_too_large"


def test_live_post_invalid_json_4xx(live_server_url: str):
    r = httpx.post(
        f"{live_server_url}/stats/polygon",
        content=b'{"type": "Polygon", broken',
        headers={"Content-Type": "application/json"},
        timeout=10.0,
    )
    assert 400 <= r.status_code < 500, r.text
    d = r.json()
    assert d["data_version"] == "v6"
    assert "detail" in d and "error" in d["detail"]
