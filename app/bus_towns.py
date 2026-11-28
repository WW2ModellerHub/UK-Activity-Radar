"""Which town a bus stop is in, so "Bus Station" reads "Hinckley Bus Station".

Bus feeds and BODS timetables name stops without their town ("Bus Station",
"Co-operative"). The town is taken from the nearest railway station within
1.5 km ("Hinckley (Leics)" -> "Hinckley"), which costs nothing, else from
TomTom's reverse geocoder within a daily allowance. Answers are kept on disk.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from math import cos, radians, sqrt
from pathlib import Path

STATION_KM = 1.5
# Station names that are a town plus a part of it: keep the town.
_STATION_PARTS = re.compile(
    r"\s+(?:\(.*\)|New Street|Moor Street|Snow Hill|Central|Piccadilly|Victoria|Oxford Road|Lime Street|Parkway|"
    r"International|Midland|Interchange|Junction|Town|City|North|South|East|West|Road|Temple Meads|Waverley|"
    r"Queen Street|Low Level|High Level|Bus Station|Station)$", re.I)


def town_from_station(name: str | None) -> str | None:
    text = str(name or "").strip()
    if text.isupper():   # "HINCKLEY (LEICS)" in some timetable extracts
        text = " ".join(w.capitalize() if "-" not in w else "-".join(p.capitalize() if p not in {"on", "upon", "in", "le", "under"} else p for p in w.split("-")) for w in text.lower().split())
    for _ in range(3):
        stripped = _STATION_PARTS.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    return text or None


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dx = (lon2 - lon1) * 111.32 * cos(radians(lat1))
    dy = (lat2 - lat1) * 110.57
    return sqrt(dx * dx + dy * dy)


def with_town(stop: str | None, town: str | None) -> str | None:
    """'Bus Station' + 'Hinckley' -> 'Hinckley Bus Station'; 'Co-operative' -> 'Co-operative, Hinckley'."""
    stop, town = str(stop or "").strip(), str(town or "").strip()
    if not stop or not town or town.casefold() in stop.casefold():
        return stop or None
    if re.fullmatch(r"(?i)(?:the\s+)?(?:bus|coach)\s+station|interchange|town\s+centre|city\s+centre|market\s+place|"
                    r"high\s+street|railway\s+station|hospital", stop):
        return f"{town} {re.sub(r'(?i)^the\\s+', '', stop)}"
    return f"{stop}, {town}"


class BusTowns:
    def __init__(self, path: Path | None, stations_near, reverse=None, daily_budget: int = 800) -> None:
        self._path = path
        self._stations_near = stations_near      # (lat, lon) -> [{"name", "lat", "lon"}]
        self._reverse = reverse                  # (lat, lon) -> town or None (paid look-up)
        self._daily_budget = daily_budget
        self._spent, self._day = 0, time.strftime("%Y-%m-%d")
        self._lock = threading.Lock()
        self._towns: dict[str, str | None] = {}
        self._station_cells: dict[tuple, list] = {}
        self._dirty, self._saved_at = False, time.monotonic()
        try:
            if path and path.exists():
                self._towns = {str(k): (str(v) if v else None) for k, v in json.loads(path.read_text()).items()}
        except (OSError, ValueError, AttributeError):
            self._towns = {}

    def town(self, lat, lon) -> str | None:
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            return None
        key = f"{lat:.3f},{lon:.3f}"
        with self._lock:
            if key in self._towns:
                return self._towns[key]
        town = None
        cell = (round(lat, 2), round(lon, 2))
        try:
            nearby = self._station_cells.get(cell)
            if nearby is None:
                nearby = self._station_cells[cell] = list(self._stations_near(lat, lon) or [])
                if len(self._station_cells) > 20000:
                    self._station_cells.clear()
            stations = [s for s in nearby
                        if _km(lat, lon, float(s["lat"]), float(s["lon"])) <= STATION_KM]
        except Exception:
            stations = []
        if stations:
            nearest = min(stations, key=lambda s: _km(lat, lon, float(s["lat"]), float(s["lon"])))
            town = town_from_station(nearest.get("name"))
        elif self._reverse is not None:
            with self._lock:
                today = time.strftime("%Y-%m-%d")
                if today != self._day:
                    self._spent, self._day = 0, today
                if self._spent >= self._daily_budget:
                    return None                  # not remembered: asked again tomorrow
                self._spent += 1
            try:
                town = self._reverse(lat, lon)
            except Exception:
                return None
        with self._lock:
            self._towns[key] = town
            self._dirty = True
        self.save()
        return town

    def save(self, force: bool = False) -> None:
        if not self._path or not self._dirty or (not force and time.monotonic() - self._saved_at < 120):
            return
        with self._lock:
            snapshot, self._dirty, self._saved_at = dict(self._towns), False, time.monotonic()
        try:
            temporary = f"{self._path}.tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, separators=(",", ":"))
            os.replace(temporary, self._path)
        except OSError:
            self._dirty = True
