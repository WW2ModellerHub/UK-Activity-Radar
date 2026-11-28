"""Our own train journey planner, from the Network Rail timetable the radar keeps.

Every passenger train's public calls for the day become "connections" (this
train leaves A at 10:02 and next calls at B at 10:15), sorted by time. A
connection scan (Dibbelt et al., "Connection Scan Algorithm") then finds the
earliest arrival from one or more starting stations, changing trains as often
as needed, with time to change at a station. Running it again from just after
each answer's departure gives the next options.

No outside service is used: the same timetable already drives the map. Fares
and ticket validity are not known here.
"""
from __future__ import annotations

import bisect
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import asin, cos, radians, sin, sqrt

from .timeutils import london_tz

CHANGE_MINUTES = 5          # time allowed to change trains at a station
WALK_KM_PER_MINUTE = 0.075  # 4.5 km/h, to and from a station
MAX_WALK_KM = 3.0
SEARCH_HOURS = 14           # how far ahead a journey may arrive


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(min(1.0, a)))


def _clock(value) -> float | None:
    raw = str(value or "").strip().upper().replace(":", "")
    half = raw.endswith("H")
    raw = raw[:-1] if half else raw
    if len(raw) == 3:
        raw = "0" + raw
    if len(raw) != 4 or not raw.isdigit() or int(raw[:2]) > 23 or int(raw[2:]) > 59:
        return None
    return int(raw[:2]) * 60 + int(raw[2:]) + (0.5 if half else 0)


@dataclass
class Trip:
    uid: str
    headcode: str
    operator: str | None
    origin: str
    destination: str
    stops: list[tuple[str, float | None, float | None, str | None]] = field(default_factory=list)  # crs, arr, dep, platform


@dataclass
class Day:
    service_date: date
    trips: list[Trip]
    # (departure minute, arrival minute, from crs, to crs, trip index, from stop index, to stop index)
    connections: list[tuple[float, float, str, str, int, int, int]]
    departures: list[float]
    built_at: float


class RailPlanner:
    def __init__(self, schedules, state=None) -> None:
        self.schedules = schedules
        self.state = state
        self._lock = threading.Lock()
        self._days: dict[date, Day] = {}
        self._building: set[date] = set()
        self.stations: dict[str, dict] = {}

    # ---- the timetable for one day --------------------------------------
    def _load_stations(self) -> None:
        if self.stations:
            return
        out: dict[str, dict] = {}
        with self.schedules._connect() as conn:
            for tiploc, crs, name, lat, lon in conn.execute(
                    "SELECT tiploc, crs, description, lat, lon FROM tiplocs WHERE crs IS NOT NULL AND crs<>''"):
                crs = str(crs).strip().upper()
                row = out.setdefault(crs, {"crs": crs, "name": None, "lat": None, "lon": None, "tiplocs": set()})
                row["tiplocs"].add(str(tiploc).strip().upper())
                if name and not row["name"]:
                    row["name"] = str(name).strip()
                if lat is not None and lon is not None and row["lat"] is None:
                    row["lat"], row["lon"] = float(lat), float(lon)
        self.stations = out

    def _build(self, service_date: date) -> Day:
        from .train_identity import operator_name
        self._load_stations()
        crs_of = {t: crs for crs, row in self.stations.items() for t in row["tiplocs"]}
        trips: list[Trip] = []
        connections: list[tuple] = []
        for row in self.schedules.effective_rows(service_date):
            category = str(row["train_category"] or "").upper()
            if category[:1] in {"E", "J", "P"} or not category and str(row["signalling_id"] or "")[:1] in {"0", "3", "4", "5", "6", "7", "8"}:
                continue      # empty stock, freight, engineering
            try:
                locations = json.loads(row["locations_json"] or "[]")
            except ValueError:
                continue
            stops: list[tuple] = []
            day_offset, previous = 0, None
            for item in locations if isinstance(locations, list) else []:
                if not isinstance(item, dict):
                    continue
                crs = crs_of.get(str(item.get("tiploc_code") or "").strip().upper())
                arrive = _clock(item.get("public_arrival"))
                depart = _clock(item.get("public_departure"))
                working = _clock(item.get("scheduled_departure") or item.get("scheduled_arrival") or item.get("scheduled_pass"))
                if working is not None:
                    if previous is not None and working < previous - 60:
                        day_offset += 1440      # past midnight
                    previous = working
                if not crs or (arrive is None and depart is None):
                    continue
                arrive = arrive + day_offset if arrive is not None else None
                depart = depart + day_offset if depart is not None else None
                if arrive is not None and depart is not None and depart < arrive:
                    depart += 1440
                stops.append((crs, arrive, depart, str(item.get("platform") or "").strip() or None))
            if len(stops) < 2:
                continue
            index = len(trips)
            trips.append(Trip(uid=str(row["train_uid"]), headcode=str(row["signalling_id"] or "").strip(),
                              operator=operator_name(row["atoc_code"]),
                              origin=self._name(stops[0][0]), destination=self._name(stops[-1][0]), stops=stops))
            for i in range(len(stops) - 1):
                depart = stops[i][2]
                if depart is None:
                    continue
                for j in range(i + 1, len(stops)):     # the next call where passengers can get off
                    if stops[j][1] is not None:
                        connections.append((depart, stops[j][1], stops[i][0], stops[j][0], index, i, j))
                        break
        connections.sort()
        return Day(service_date, trips, connections, [c[0] for c in connections], time.time())

    def day(self, service_date: date) -> Day | None:
        with self._lock:
            ready = self._days.get(service_date)
            if ready is not None:
                return ready
            if service_date in self._building:
                return None
            self._building.add(service_date)
        try:
            built = self._build(service_date)
        finally:
            with self._lock:
                self._building.discard(service_date)
        with self._lock:
            self._days[service_date] = built
            for old in sorted(self._days)[:-3]:
                self._days.pop(old, None)
        return built

    def warm(self, delay_seconds: float = 0) -> None:
        """Build today's timetable in the background so the first journey is quick."""
        def run():
            time.sleep(delay_seconds)
            try:
                self.day(datetime.now(london_tz()).date())
            except Exception:
                pass
        threading.Thread(target=run, name="rail-planner", daemon=True).start()

    def _name(self, crs: str) -> str:
        row = self.stations.get(crs) or {}
        name = str(row.get("name") or crs)
        return name.title() if name.isupper() else name

    # ---- finding stations ---------------------------------------------------
    def stations_near(self, lat: float, lon: float, limit: int = 3) -> list[tuple[str, float]]:
        """[(crs, km)] within walking distance, nearest first."""
        self._load_stations()
        rows = [(crs, _km(lat, lon, row["lat"], row["lon"])) for crs, row in self.stations.items()
                if row.get("lat") is not None]
        rows = sorted((r for r in rows if r[1] <= MAX_WALK_KM), key=lambda r: r[1])
        if not rows:
            nearest = min(((crs, _km(lat, lon, row["lat"], row["lon"])) for crs, row in self.stations.items()
                           if row.get("lat") is not None), key=lambda r: r[1], default=None)
            rows = [nearest] if nearest and nearest[1] <= 15 else []
        return rows[:limit]

    def station_by_name(self, text: str) -> str | None:
        self._load_stations()
        wanted = str(text or "").strip().upper()
        if wanted in self.stations:
            return wanted
        exact = [crs for crs, row in self.stations.items() if str(row.get("name") or "").upper() == wanted]
        return exact[0] if exact else None

    # ---- planning -------------------------------------------------------------
    def _scan(self, day: Day, origins: dict[str, float], targets: dict[str, float], start: float):
        """Earliest arrival (plus walk) at any target; returns (arrival, legs) or None."""
        earliest: dict[str, float] = {crs: start + walk for crs, walk in origins.items()}
        arrived_by: dict[str, tuple] = {}     # crs -> (trip, board stop index, alight stop index)
        boarded: dict[int, int] = {}          # trip -> stop index boarded
        best, best_crs = float("inf"), None
        stop_at = start + SEARCH_HOURS * 60
        first = bisect.bisect_left(day.departures, start)
        for dep, arr, src, dst, trip, i, j in day.connections[first:]:
            if dep > stop_at or dep >= best:
                break
            if trip not in boarded:
                reached = earliest.get(src)
                if reached is None:
                    continue
                needed = reached if src in origins and src not in arrived_by else reached + CHANGE_MINUTES
                if dep < needed:
                    continue
                boarded[trip] = i
            if arr < earliest.get(dst, float("inf")):
                earliest[dst] = arr
                arrived_by[dst] = (trip, boarded[trip], j)
                if dst in targets and arr + targets[dst] < best:
                    best, best_crs = arr + targets[dst], dst
        if best_crs is None:
            return None
        legs, crs, guard = [], best_crs, 0
        while crs in arrived_by and guard < 12:
            trip, board, alight = arrived_by[crs]
            legs.append((trip, board, alight))
            crs = day.trips[trip].stops[board][0]
            guard += 1
            if crs in origins and (crs not in arrived_by or arrived_by[crs][0] == trip):
                break
        legs.reverse()
        return best, legs

    def plan(self, origins: dict[str, float], targets: dict[str, float], when: datetime | None = None,
             options: int = 4) -> dict:
        """origins/targets: {crs: minutes walking}. Returns journeys, best first."""
        when = (when or datetime.now(london_tz())).astimezone(london_tz())
        service_date = when.date()
        day = self.day(service_date)
        if day is None:
            return {"status": "preparing", "journeys": [], "message": "The timetable is being prepared. Try again in a minute."}
        start = when.hour * 60 + when.minute
        journeys, seen = [], set()
        for _ in range(options * 3):
            if len(journeys) >= options:
                break
            found = self._scan(day, origins, targets, start)
            if not found:
                break
            arrival, legs = found
            if not legs:
                break
            first = day.trips[legs[0][0]].stops[legs[0][1]][2]
            key = tuple((day.trips[t].uid, b, a) for t, b, a in legs)
            if key not in seen:
                seen.add(key)
                journeys.append(self._describe(day, legs, origins, targets))
            start = (first or start) + 1
        return {"status": "ok" if journeys else "no_route", "journeys": journeys,
                "message": None if journeys else "No train journey found in the next 14 hours."}

    def _clock_text(self, day: Day, minutes: float) -> str:
        at = datetime.combine(day.service_date, datetime.min.time(), tzinfo=london_tz()) + timedelta(minutes=minutes)
        return at.isoformat()

    def _live(self, trip: Trip, day: Day) -> dict:
        if self.state is None:
            return {}
        try:
            train = self.state.find_train_by_uid(trip.uid, day.service_date.isoformat())
        except Exception:
            train = None
        if train is None:
            return {}
        out = {"running": True}
        if train.cancelled_at:
            out["cancelled"] = True
        if train.delay_minutes is not None:
            out["delay_minutes"] = int(train.delay_minutes)
        return out

    def _describe(self, day: Day, legs: list[tuple], origins: dict[str, float], targets: dict[str, float]) -> dict:
        rows = []
        for trip_index, board, alight in legs:
            trip = day.trips[trip_index]
            start, end = trip.stops[board], trip.stops[alight]
            rows.append({
                "headcode": trip.headcode, "uid": trip.uid, "operator": trip.operator,
                "origin": self._name(start[0]), "destination": self._name(end[0]),
                "from_crs": start[0], "to_crs": end[0],
                "departs": self._clock_text(day, start[2]), "arrives": self._clock_text(day, end[1]),
                "platform": start[3], "towards": trip.destination,
                "stops": alight - board, **self._live(trip, day),
            })
        first, last = rows[0], rows[-1]
        departs, arrives = datetime.fromisoformat(first["departs"]), datetime.fromisoformat(last["arrives"])
        walk_in, walk_out = origins.get(first["from_crs"], 0), targets.get(last["to_crs"], 0)
        changes = len(rows) - 1
        return {
            "type": "Direct" if not changes else f"{changes} change{'s' if changes > 1 else ''}",
            "changes": changes, "departs": first["departs"], "arrives": last["arrives"],
            "duration_minutes": round((arrives - departs).total_seconds() / 60),
            "walk_to_station_minutes": round(walk_in), "walk_from_station_minutes": round(walk_out),
            "legs": rows,
        }
