"""Bus routes drawn along the roads when the operator publishes no route drawing.

Without a published shape a bus route was drawn stop to stop in straight
lines: an express like the X6 crossed fields between Coventry and Hinckley.
Our own road router (app/road_router.py) finds the roads between each pair
of stops; the line is kept on disk, so one drawing serves every journey of
that pattern.

The router knows the roads a car may use. A bus gate or bus-only lane it
cannot see would send the line on a detour, so a leg much longer than the
gap between its stops is drawn straight instead.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
from pathlib import Path

from .db import connect

MAX_STOPS = 400                # a longer trip is thinned, keeping both ends
DETOUR = 3.0                   # a leg this many times the straight gap (+1 km) is drawn straight


def _km(a, b) -> float:
    dy = (b[0] - a[0]) * 110.57
    dx = (b[1] - a[1]) * 111.32 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


class RoadShapes:
    def __init__(self, db_path: Path, router) -> None:
        self.db_path = Path(db_path)
        self.router = router            # RoadRouter: .configured and .route(origin, destination)
        self._lock = threading.Lock()
        self.stats = {"cached": 0, "drawn": 0, "failed": 0, "straight_legs": 0}

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = connect(self.db_path, timeout=5)
        con.execute("DROP TABLE IF EXISTS road_shapes")          # drawn by TomTom before: not ours to keep
        con.execute("CREATE TABLE IF NOT EXISTS osm_shapes(key TEXT PRIMARY KEY, points TEXT)")
        return con

    @staticmethod
    def _key(stops: list) -> str:
        text = ";".join(f"{float(lat):.4f},{float(lon):.4f}" for lat, lon in stops)
        return hashlib.sha1(text.encode()).hexdigest()

    def shape(self, stops: list) -> list[list[float]] | None:
        """[[lat, lon], …] along the roads through ``stops`` ([[lat, lon], …]); None when it cannot be had."""
        stops = [(float(lat), float(lon)) for lat, lon in stops if lat is not None and lon is not None]
        if len(stops) < 2:
            return None
        key = self._key(stops)
        try:
            with self._connect() as con:
                row = con.execute("SELECT points FROM osm_shapes WHERE key=?", (key,)).fetchone()
            if row:
                self.stats["cached"] += 1
                return json.loads(row[0]) or None
        except (sqlite3.Error, ValueError):
            pass
        if not getattr(self.router, "configured", False):
            return None                         # the road map is still loading: not kept, tried again later
        step = max(1, -(-len(stops) // MAX_STOPS))
        waypoints = stops[::step]
        if waypoints[-1] != stops[-1]:
            waypoints.append(stops[-1])
        points: list[list[float]] = []
        try:
            for a, b in zip(waypoints, waypoints[1:]):
                leg = None
                if _km(a, b) > 0.02:
                    found = self.router.route(a, b)
                    if found and found["metres"] / 1000 <= DETOUR * _km(a, b) + 1.0:
                        leg = found["points"]
                if leg is None:
                    leg = [a, b]
                    self.stats["straight_legs"] += 1
                for lat, lon in leg:
                    p = [round(float(lat), 5), round(float(lon), 5)]
                    if not points or points[-1] != p:
                        points.append(p)
        except Exception:
            self.stats["failed"] += 1
            return None                         # not kept: tried again another time
        self.stats["drawn"] += 1
        try:
            with self._connect() as con:
                con.execute("INSERT OR REPLACE INTO osm_shapes VALUES(?,?)", (key, json.dumps(points)))
        except sqlite3.Error:
            pass
        return points or None
