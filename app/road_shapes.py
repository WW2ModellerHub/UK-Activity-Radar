"""Bus routes drawn along the roads when the operator publishes no route drawing.

Without a published shape a bus route was drawn stop to stop in straight
lines: an express like the X6 crossed fields between Coventry and Hinckley.
TomTom routes a bus through the trip's stops once; the line is kept on disk
(one drawing serves every journey of that pattern) and TomTom is asked at most
``DAILY_LIMIT`` times a day.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

MAX_WAYPOINTS = 150          # TomTom's limit per route
DAILY_LIMIT = 400


class RoadShapes:
    def __init__(self, db_path: Path, api_key: str, base_url: str = "https://api.tomtom.com", session=None) -> None:
        self.db_path = Path(db_path)
        self.api_key = str(api_key or "").strip()
        self.base_url = (base_url or "https://api.tomtom.com").rstrip("/")
        self._session = session
        self._lock = threading.Lock()
        self._day, self._used = "", 0
        self.stats = {"cached": 0, "asked": 0, "failed": 0, "over_limit": 0}

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=5)
        con.execute("CREATE TABLE IF NOT EXISTS road_shapes(key TEXT PRIMARY KEY, points TEXT)")
        return con

    @staticmethod
    def _key(stops: list) -> str:
        text = ";".join(f"{float(lat):.4f},{float(lon):.4f}" for lat, lon in stops)
        return hashlib.sha1(text.encode()).hexdigest()

    def _allowed(self) -> bool:
        today = time.strftime("%Y-%m-%d")
        with self._lock:
            if today != self._day:
                self._day, self._used = today, 0
            if self._used >= DAILY_LIMIT:
                self.stats["over_limit"] += 1
                return False
            self._used += 1
        return True

    def shape(self, stops: list) -> list[list[float]] | None:
        """[[lat, lon], …] along the roads through ``stops`` ([[lat, lon], …]); None when it cannot be had."""
        stops = [(float(lat), float(lon)) for lat, lon in stops if lat is not None and lon is not None]
        if len(stops) < 2 or not self.api_key:
            return None
        key = self._key(stops)
        try:
            with self._connect() as con:
                row = con.execute("SELECT points FROM road_shapes WHERE key=?", (key,)).fetchone()
            if row:
                self.stats["cached"] += 1
                points = json.loads(row[0])
                return points or None
        except (sqlite3.Error, ValueError):
            pass
        if not self._allowed():
            return None
        self.stats["asked"] += 1
        # Thin a very long trip to TomTom's waypoint limit, keeping both ends.
        step = max(1, -(-len(stops) // MAX_WAYPOINTS))
        waypoints = stops[::step]
        if waypoints[-1] != stops[-1]:
            waypoints.append(stops[-1])
        waypoints = waypoints[:MAX_WAYPOINTS]
        try:
            import requests
            session = self._session or requests
            response = session.get(
                f"{self.base_url}/routing/1/calculateRoute/" + ":".join(f"{lat:.6f},{lon:.6f}" for lat, lon in waypoints) + "/json",
                params={"key": self.api_key, "travelMode": "bus", "traffic": "false", "routeType": "fastest",
                        "routeRepresentation": "polyline", "computeTravelTimeFor": "none"},
                timeout=(3, 12))
            response.raise_for_status()
            routes = response.json().get("routes") or []
            points = [[round(p["latitude"], 5), round(p["longitude"], 5)]
                      for leg in (routes[0].get("legs") or [] if routes else []) for p in leg.get("points") or []]
        except Exception:
            self.stats["failed"] += 1
            return None                      # not kept: tried again another time
        try:
            with self._connect() as con:
                con.execute("INSERT OR REPLACE INTO road_shapes VALUES(?,?)", (key, json.dumps(points)))
        except sqlite3.Error:
            pass
        return points or None
