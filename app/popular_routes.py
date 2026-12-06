"""The busiest direct train routes, for search engines to find.

Every station's route pages ("Coventry to Birmingham New Street trains")
exist, but a crawler only finds the ones it is told about. From a day's
timetable this counts the direct trains between every pair of stations a
train calls at, and keeps each station's busiest few destinations: the
journeys people actually search for. Worked out once a day, kept on disk so
a restart does not need the timetable first.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path

PER_STATION = 6       # busiest destinations kept for each station
MIN_TRAINS = 4        # a pair with fewer direct trains a day is not worth a page in the sitemap


def busiest_pairs(trips, per_station: int = PER_STATION, min_trains: int = MIN_TRAINS) -> list[tuple[str, str, int]]:
    """[(from crs, to crs, direct trains)] for each station's busiest destinations."""
    index: dict[str, int] = {}
    codes: list[str] = []
    counts: dict[int, int] = {}
    for trip in trips:
        calls = []
        for stop in getattr(trip, "stops", None) or []:
            crs = stop[0]
            if not crs:
                continue
            number = index.get(crs)
            if number is None:
                number = index[crs] = len(codes)
                codes.append(crs)
            if not calls or calls[-1] != number:
                calls.append(number)
        for i, a in enumerate(calls):
            for b in calls[i + 1:]:
                if a != b:
                    key = (a << 16) | b
                    counts[key] = counts.get(key, 0) + 1
    by_station: dict[int, list[tuple[int, int]]] = {}
    for key, count in counts.items():
        if count >= min_trains:
            by_station.setdefault(key >> 16, []).append((count, key & 0xFFFF))
    out = []
    for a, rows in by_station.items():
        rows.sort(key=lambda row: (-row[0], codes[row[1]]))
        out.extend((codes[a], codes[b], count) for count, b in rows[:per_station])
    out.sort()
    return out


def longest_trips(trips, keep: int = 8) -> list[dict]:
    """The day's longest passenger trains, by time from first departure to
    last arrival: the longest journeys you can make without changing."""
    found = []
    for trip in trips:
        stops = getattr(trip, "stops", None) or []
        start = next((s[2] for s in stops if s[2] is not None), None)
        end = next((s[1] for s in reversed(stops) if s[1] is not None), None)
        if start is None or end is None or end <= start:
            continue
        found.append({"headcode": trip.headcode, "operator": trip.operator, "origin": trip.origin, "destination": trip.destination,
                      "minutes": round(end - start), "depart": _hhmm(start), "arrive": _hhmm(end), "stops": len(stops)})
    found.sort(key=lambda t: -t["minutes"])
    out, seen = [], set()
    for trip in found:                       # one per route: not every sleeper twice
        route = (trip["origin"], trip["destination"])
        if route not in seen:
            seen.add(route)
            out.append(trip)
        if len(out) >= keep:
            break
    return out


def _hhmm(minutes: float) -> str:
    m = int(round(minutes)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


class PopularRoutes:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._pairs: list[tuple[str, str, int]] = []
        self._longest: list[dict] = []
        self._built = ""
        self._lock = threading.Lock()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._pairs = [tuple(row) for row in data.get("pairs") or []]
            self._longest = list(data.get("longest") or [])
            self._built = str(data.get("built") or "")
        except (OSError, ValueError):
            pass

    def pairs(self) -> list[tuple[str, str, int]]:
        with self._lock:
            return list(self._pairs)

    def longest(self) -> list[dict]:
        with self._lock:
            return list(self._longest)

    def from_station(self, crs: str) -> list[tuple[str, int]]:
        with self._lock:
            return [(b, n) for a, b, n in self._pairs if a == crs]

    def refresh(self, trips, built: str) -> None:
        trips = [trip for trip in trips if not getattr(trip, "bus", False)]   # replacement buses are not trains
        pairs = busiest_pairs(trips)
        if not pairs:
            return
        longest = longest_trips(trips)
        with self._lock:
            self._pairs, self._longest, self._built = pairs, longest, built
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"built": built, "pairs": pairs, "longest": longest}), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def keep_fresh(self, rail_planner, today, delay_seconds: float = 600) -> None:
        """Once a day, from the train planner's timetable (built for journeys anyway)."""
        def run():
            time.sleep(delay_seconds)
            while True:
                day = today()
                if self._built != day.isoformat() or not self._longest:
                    try:
                        timetable = rail_planner.day(day)
                        if timetable is not None:
                            self.refresh(timetable.trips, day.isoformat())
                    except Exception:
                        pass
                time.sleep(3600)
        threading.Thread(target=run, name="popular-routes", daemon=True).start()
