"""Shapely 2 STRtree spatial index and thread-local COG handle pool.

All operations are mathematically exact equivalents of the legacy linear scans
and global-lock reads. Set CANOPY_SPATIAL_INDEX=0 to force the legacy path.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import rasterio
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree


class ThreadLocalCOGPool:
    """Thread-local read-only rasterio dataset handles to avoid global lock contention."""

    def __init__(self, cog_path: Path) -> None:
        self._path = cog_path
        self._local = threading.local()
        self._lock = threading.Lock()
        self._handles: list[rasterio.DatasetReader] = []

    def get(self) -> rasterio.DatasetReader:
        ds = getattr(self._local, "ds", None)
        if ds is None or ds.closed:
            ds = rasterio.open(self._path)
            self._local.ds = ds
            with self._lock:
                self._handles.append(ds)
        return ds

    def close_all(self) -> None:
        with self._lock:
            for ds in self._handles:
                try:
                    if not ds.closed:
                        ds.close()
                except Exception:
                    pass
            self._handles.clear()


class SpatialIndex:
    """Startup-built STRtree + prepared-geometry index over tiles, states, and regions."""

    def __init__(
        self,
        tiles_list: list[dict[str, Any]],
        states_geoms: list[tuple[str, Any, Any]],
        region_unions: dict[str, Any],
        india_geom: Any | None,
    ) -> None:
        # 1. Tile footprints (148 tiles in prod, 14 in sample)
        self.tiles_list = list(tiles_list)
        self.tile_boxes = [
            box(t["min_lon"], t["min_lat"], t["max_lon"], t["max_lat"])
            for t in self.tiles_list
        ]
        self.tile_tree = STRtree(self.tile_boxes) if self.tile_boxes else None

        # Pre-indexed extrapolated & himalaya_west subsets
        ext_boxes = [
            b for t, b in zip(self.tiles_list, self.tile_boxes)
            if t.get("extrapolation_flag") in ("EXTRAPOLATED", "STRONGLY_EXTRAPOLATED")
        ]
        self.extrap_union = unary_union(ext_boxes) if ext_boxes else None
        self.extrap_prep = prep(self.extrap_union) if self.extrap_union is not None else None

        self.himalaya_tiles = [
            (t, b) for t, b in zip(self.tiles_list, self.tile_boxes)
            if t.get("region") == "himalaya_west"
        ]
        self.himalaya_tree = (
            STRtree([b for _, b in self.himalaya_tiles]) if self.himalaya_tiles else None
        )

        # 2. State / UT boundaries (36 Admin-1 geometries)
        self.state_names = [name for name, _, _ in states_geoms]
        self.state_geoms = [geom for _, geom, _ in states_geoms]
        self.state_preps = [pgeom for _, _, pgeom in states_geoms]
        self.state_tree = STRtree(self.state_geoms) if self.state_geoms else None

        # 3. Region unions (7 regions)
        self.region_names = list(region_unions.keys())
        self.region_geoms = [region_unions[r] for r in self.region_names]
        self.region_preps = [prep(g) for g in self.region_geoms]
        self.region_tree = STRtree(self.region_geoms) if self.region_geoms else None

        # 4. India national boundary
        self.india_geom = india_geom
        self.india_prep = prep(india_geom) if india_geom is not None else None

    def find_state_for_point(self, lon: float, lat: float) -> str | None:
        if self.state_tree is None:
            return None
        pt = Point(lon, lat)
        for idx in sorted(int(i) for i in self.state_tree.query(pt)):
            if self.state_preps[idx].contains(pt):
                return self.state_names[idx]
        return None

    def find_tile_for_point(self, lon: float, lat: float) -> dict[str, Any] | None:
        if self.tile_tree is None:
            return None
        pt = Point(lon, lat)
        # Preserve exact inclusive [min, max] and first-index tie-breaking of legacy _find_tile
        for idx in sorted(int(i) for i in self.tile_tree.query(pt)):
            t = self.tiles_list[idx]
            if t["min_lon"] <= lon <= t["max_lon"] and t["min_lat"] <= lat <= t["max_lat"]:
                return t
        return None

    def clip_to_india(self, geom: Any) -> Any:
        if self.india_prep is None or self.india_geom is None:
            return geom
        if self.india_prep.contains(geom):
            return geom
        if not self.india_prep.intersects(geom):
            return Polygon()
        return geom.intersection(self.india_geom)

    def intersecting_tiles(self, geom: Any) -> list[tuple[dict[str, Any], Any]]:
        if self.tile_tree is None:
            return []
        idxs = self.tile_tree.query(geom, predicate="intersects")
        return [(self.tiles_list[int(i)], self.tile_boxes[int(i)]) for i in sorted(int(x) for x in idxs)]

    def intersecting_himalaya_tiles(self, geom: Any) -> list[tuple[dict[str, Any], Any]]:
        if self.himalaya_tree is None:
            return []
        idxs = self.himalaya_tree.query(geom, predicate="intersects")
        return [self.himalaya_tiles[int(i)] for i in sorted(int(x) for x in idxs)]

    def intersecting_regions(self, geom: Any) -> list[tuple[str, Any]]:
        if self.region_tree is None:
            return []
        idxs = self.region_tree.query(geom, predicate="intersects")
        return [(self.region_names[int(i)], self.region_geoms[int(i)]) for i in sorted(int(x) for x in idxs)]
