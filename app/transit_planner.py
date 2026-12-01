"""Journeys by bus, or by bus, train and walking together.

The same connection scan as the train planner (rail_planner), over:

* buses: each request reads the BODS timetables (already downloaded for live
  buses) for the area it needs, only the stops there and only the buses in
  the next few hours, so nothing large stays in memory;
* trains: the national timetable the train planner already keeps;
* walking: from the start to nearby stops and stations, between stops close
  to each other (across the road, round the corner, bus station to railway
  station), and from the last stop to the destination.

For a long journey by bus and train, buses are only looked up around the two
ends (getting to and from the railway); the train does the long part.
"""
from __future__ import annotations

import bisect
import heapq
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from math import asin, cos, radians, sin, sqrt

from .journey_options import tidy
from .bus_timetable import REGION_URLS, _service_ids, clean_headsign, plan_cells, region_for, regions_near
from .rail_planner import CHANGE_MINUTES as RAIL_CHANGE_MINUTES
from .timeutils import london_tz

WALK_KM_PER_MINUTE = 0.075     # 4.5 km/h
WALK_TO_STOP_KM = 1.8          # walking to a first or from a last stop (a town's buses may stop short of its centre)
STOP_TRANSFER_KM = 0.3         # walking between two bus stops to change
STATION_TRANSFER_KM = 0.5      # bus stop to railway station
BUS_CHANGE_MINUTES = 1
# Changing between bus and train is where people miss connections: buses run
# late and a station takes time to cross. On top of the walk, allow
# this long to catch a train after a bus, and a bus after a train.
BUS_TO_TRAIN_MINUTES = 5
TRAIN_TO_BUS_MINUTES = 3
WINDOW_HOURS = 5               # buses read for this long after leaving
CORRIDOR_KM = 60               # bus-only journeys up to about this far
CORRIDOR_MARGIN = 0.3          # buses read this far either side of the line, as a share of the distance
END_AREA_KM = 8                # around each end, to reach the railway
NETWORK_KEEP_SECONDS = 300     # a bus network read is reused this long
NETWORKS_KEPT = 4
_NETWORKS: dict[tuple, tuple[float, tuple]] = {}
_NETWORK_LOCK = threading.Lock()


def bus_window_hours(distance_km: float) -> float:
    """Hours of buses to read: enough for the slow, changing way round on a longer journey."""
    return WINDOW_HOURS if distance_km <= 25 else min(WINDOW_HOURS, 1.5 + distance_km / 15)


def _walked(journey: dict) -> int:
    return sum(int(leg.get("minutes") or 0) for leg in journey.get("legs", []) if leg.get("mode") == "walk")


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(min(1.0, a)))


def _box(lat: float, lon: float, km: float) -> tuple[float, float, float, float]:
    dlat, dlon = km / 110.57, km / (111.32 * max(0.2, cos(radians(lat))))
    return lat - dlat, lat + dlat, lon - dlon, lon + dlon


def _clock(minutes: float) -> str:
    minutes = int(round(minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def _gtfs_minutes(value) -> float | None:
    try:
        hh, mm, *_ = str(value).split(":")
        return int(hh) * 60 + int(mm)
    except (TypeError, ValueError):
        return None


class TransitPlanner:
    def __init__(self, rail=None, buses=None) -> None:
        self.blocked_stops = None        # when -> stop codes to avoid (BODS disruptions), set by the app
        self.rail = rail
        self.buses = buses

    # ---- buses for the area of one journey --------------------------------
    def _bus_regions(self, boxes) -> tuple[list[str], list[str]]:
        """(ready regions covering the boxes, regions still downloading)."""
        # The regional boxes are rough (Coventry falls in the East Midlands box
        # but its city buses are in the West Midlands bundle): the regions
        # near each point are read too.
        wanted = []
        for south, north, west, east in boxes:
            for lat in (south, (south + north) / 2, north):
                for lon in (west, (west + east) / 2, east):
                    for region in regions_near(lat, lon, 0.12):
                        if region not in wanted:
                            wanted.append(region)
        ready, missing = [], []
        for region in wanted:
            if self.buses is not None and self.buses.ready(region):
                ready.append(region)
            else:
                if self.buses is not None:
                    try:
                        self.buses.ensure_region(region)
                    except Exception:
                        pass
                    # No room on the server to fetch it: plan without those
                    # buses rather than say "still loading" for ever.
                    no_room = getattr(self.buses, "no_room", None)
                    if callable(no_room) and no_room(region) is True:
                        continue
                missing.append(region)
        return ready, missing

    def _bus_network(self, boxes, service_date: date, start: float, hours: float = WINDOW_HOURS):
        """Stops, and bus hops sorted by time, in the boxes from `start` (minutes after midnight of service_date).

        Kept for a few minutes: a search again (another railcard, the bus-only
        run of a journey page, the next person going the same way) reuses it.
        The window starts at a whole 10 minutes before `start`, so searches a
        few minutes apart share it.
        """
        begin = int(start) // 10 * 10
        key = (str(getattr(self.buses, "data_dir", id(self.buses))), tuple(tuple(round(v, 3) for v in box) for box in boxes),
               service_date, begin, hours)
        now = time.monotonic()
        with _NETWORK_LOCK:
            for old_key in [k for k, (at, _) in _NETWORKS.items() if now - at > NETWORK_KEEP_SECONDS]:
                _NETWORKS.pop(old_key, None)
            hit = _NETWORKS.get(key)
        if hit is not None:
            return hit[1]                       # trips gain names and calls as used: shared on purpose
        result = self._read_bus_network(boxes, service_date, begin, hours + 10 / 60)
        if not result[3]:                      # only complete reads are kept
            with _NETWORK_LOCK:
                _NETWORKS[key] = (now, result)
                while len(_NETWORKS) > NETWORKS_KEPT:
                    _NETWORKS.pop(min(_NETWORKS, key=lambda k: _NETWORKS[k][0]))
        return result

    def _read_bus_network(self, boxes, service_date: date, start: float, hours: float = WINDOW_HOURS):
        stops: dict[str, tuple[str, float, float]] = {}
        hops: list[tuple] = []
        trips: dict[tuple, dict] = {}
        ready, missing = self._bus_regions(boxes)
        seen_trips: set[tuple] = set()
        end = start + hours * 60
        # Yesterday's buses after midnight, today's, and tomorrow's when the window runs past midnight.
        days = [(-1, start + 1440, end + 1440)] if start < 240 else []
        days.append((0, start, end))
        if end > 1440:
            days.append((1, 0, end - 1440))
        for region in ready:
            try:
                con = sqlite3.connect(self.buses._db(region), timeout=10)
            except (sqlite3.Error, AttributeError):
                continue
            with con:
                if con.execute("SELECT 1 FROM sqlite_master WHERE name='plan_calls'").fetchone():
                    self._read_plan_calls(con, region, boxes, service_date, days, stops, hops, trips, seen_trips)
                    continue
                con.execute("CREATE TEMP TABLE IF NOT EXISTS plan_stops(stop_id TEXT PRIMARY KEY)")
                con.execute("CREATE TEMP TABLE IF NOT EXISTS plan_services(service_id TEXT PRIMARY KEY)")
                con.execute("DELETE FROM plan_stops")
                for south, north, west, east in boxes:
                    for stop_id, name, lat, lon in con.execute(
                            "SELECT stop_id, name, lat, lon FROM stops WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                            (south, north, west, east)):
                        if lat is None or lon is None:
                            continue
                        stops[str(stop_id)] = (str(name or stop_id), float(lat), float(lon))
                        con.execute("INSERT OR IGNORE INTO plan_stops VALUES(?)", (str(stop_id),))
                for day_offset, low, high in days:
                    con.execute("DELETE FROM plan_services")
                    con.executemany("INSERT OR IGNORE INTO plan_services VALUES(?)",
                                    [(sid,) for sid in _service_ids(con, service_date + timedelta(days=day_offset))])
                    # Only the window's calls at each stop, read from the
                    # covering (stop, departure, arrival, trip, sequence) index
                    # alone, so no stop time row is fetched from disk; a last stop with only an
                    # arrival time is read by that instead. CROSS JOIN fixes
                    # the order: from the area's stops outwards. Left to
                    # itself SQLite scanned every stop time in the region
                    # (millions of rows from disk) for each day read.
                    window = (_clock(low - 1), _clock(high))
                    rows = con.execute(
                        """SELECT st.trip_id, st.stop_sequence, st.stop_id, st.arrival_time, st.departure_time,
                                  t.route_id, t.headsign
                           FROM plan_stops b CROSS JOIN stop_times st ON st.stop_id=b.stop_id AND st.departure_time BETWEEN ? AND ?
                           CROSS JOIN trips t ON t.trip_id=st.trip_id CROSS JOIN plan_services s ON s.service_id=t.service_id
                           UNION ALL
                           SELECT st.trip_id, st.stop_sequence, st.stop_id, st.arrival_time, st.departure_time,
                                  t.route_id, t.headsign
                           FROM plan_stops b CROSS JOIN stop_times st ON st.stop_id=b.stop_id
                                AND st.departure_time <= '' AND st.arrival_time BETWEEN ? AND ?
                           CROSS JOIN trips t ON t.trip_id=st.trip_id CROSS JOIN plan_services s ON s.service_id=t.service_id""",
                        (*window, *window)).fetchall()
                    by_trip: dict[str, list] = {}
                    for trip_id, sequence, stop_id, arrival, departure, route_id, headsign in rows:
                        by_trip.setdefault(str(trip_id), []).append((int(sequence), str(stop_id), arrival, departure, route_id, headsign))
                    shift = day_offset * 1440
                    for trip_id, calls in by_trip.items():
                        key = ("B", trip_id, day_offset)
                        if key in seen_trips:            # the same trip in two regional bundles
                            continue
                        seen_trips.add(key)
                        calls.sort()
                        trips[key] = {"region": region, "route_id": calls[0][4], "headsign": calls[0][5]}
                        for (seq_a, stop_a, _, dep_a, *_), (seq_b, stop_b, arr_b, dep_b, *_) in zip(calls, calls[1:]):
                            dep = _gtfs_minutes(dep_a)
                            arr = _gtfs_minutes(arr_b or dep_b)
                            if dep is None or arr is None or arr < dep:
                                continue
                            hops.append((dep + shift, arr + shift, "B:" + stop_a, "B:" + stop_b, key, seq_a, seq_b))
                con.execute("DELETE FROM plan_stops")
        hops.sort()
        return stops, hops, trips, missing

    @staticmethod
    def _read_plan_calls(con, region, boxes, service_date, days, stops, hops, trips, seen_trips) -> None:
        """The area's bus calls from the planner table: each map square's window is one run of rows."""
        numbered: dict[int, str] = {}
        for south, north, west, east in boxes:
            for number, stop_id, name, lat, lon in con.execute(
                    """SELECT p.stop, s.stop_id, s.name, s.lat, s.lon FROM stops s JOIN plan_stop_ids p ON p.stop_id=s.stop_id
                       WHERE s.lat BETWEEN ? AND ? AND s.lon BETWEEN ? AND ?""", (south, north, west, east)):
                numbered[int(number)] = str(stop_id)
                stops[str(stop_id)] = (str(name or stop_id), float(lat), float(lon))
        cells = sorted({cell for box in boxes for cell in plan_cells(*box)})
        con.execute("CREATE TEMP TABLE IF NOT EXISTS plan_cell_list(cell INTEGER PRIMARY KEY)")
        con.execute("CREATE TEMP TABLE IF NOT EXISTS plan_day_services(service_id TEXT PRIMARY KEY)")
        con.execute("CREATE TEMP TABLE IF NOT EXISTS plan_day_trips(trip INTEGER PRIMARY KEY)")
        con.execute("DELETE FROM plan_cell_list")
        con.executemany("INSERT INTO plan_cell_list VALUES(?)", [(cell,) for cell in cells])
        for day_offset, low, high in days:
            con.execute("DELETE FROM plan_day_services")
            con.execute("DELETE FROM plan_day_trips")
            con.executemany("INSERT OR IGNORE INTO plan_day_services VALUES(?)",
                            [(sid,) for sid in _service_ids(con, service_date + timedelta(days=day_offset))])
            names = {}
            for trip, trip_id, route_id, headsign in con.execute(
                    "SELECT p.trip, p.trip_id, p.route_id, p.headsign FROM plan_day_services d "
                    "JOIN plan_trip_ids p ON p.service_id=d.service_id"):
                names[trip] = (str(trip_id), route_id, headsign)
            con.executemany("INSERT OR IGNORE INTO plan_day_trips VALUES(?)", [(trip,) for trip in names])
            rows = con.execute(
                """SELECT c.trip, c.seq, c.stop, c.at, c.arr FROM plan_cell_list l
                   CROSS JOIN plan_calls c ON c.cell=l.cell AND c.at BETWEEN ? AND ?
                   WHERE c.trip IN plan_day_trips""", (low - 1, high)).fetchall()
            by_trip: dict[int, list] = {}
            for trip, seq, stop, at, arr in rows:
                stop_id = numbered.get(stop)
                if stop_id is not None:             # the squares reach a little past the area
                    by_trip.setdefault(trip, []).append((seq, stop_id, at, arr))
            shift = day_offset * 1440
            for trip, calls in by_trip.items():
                trip_id, route_id, headsign = names[trip]
                key = ("B", trip_id, day_offset)
                if key in seen_trips:            # the same trip in two regional bundles
                    continue
                seen_trips.add(key)
                calls.sort()
                trips[key] = {"region": region, "route_id": route_id, "headsign": headsign}
                for (seq_a, stop_a, dep, _), (seq_b, stop_b, _, arr) in zip(calls, calls[1:]):
                    if arr >= dep:
                        hops.append((dep + shift, arr + shift, "B:" + stop_a, "B:" + stop_b, key, seq_a, seq_b))

    def _bus_names(self, trips: dict[tuple, dict], keys: set[tuple]) -> None:
        """Route number and operator for the bus trips used, from their timetables."""
        by_region: dict[str, set] = {}
        for key in keys:
            info = trips.get(key)
            if info and "route" not in info:
                by_region.setdefault(info["region"], set()).add(info["route_id"])
        for region, route_ids in by_region.items():
            try:
                with sqlite3.connect(self.buses._db(region), timeout=10) as con:
                    marks = ",".join("?" for _ in route_ids)
                    names = {str(r[0]): (r[1], r[2]) for r in con.execute(
                        f"""SELECT r.route_id, r.short_name, a.name FROM routes r LEFT JOIN agencies a ON a.agency_id=r.agency_id
                            WHERE r.route_id IN ({marks})""", list(route_ids))}
            except sqlite3.Error:
                names = {}
            for key in keys:
                info = trips.get(key)
                if info and info["region"] == region and "route" not in info:
                    short, agency = names.get(str(info["route_id"]), (None, None))
                    info["route"], info["operator"] = short, agency

    # ---- trains ---------------------------------------------------------------
    def _rail_days(self, service_date: date, start: float):
        if self.rail is None:
            return []
        self.rail._load_stations()
        from .rail_planner import NEXT_DAY_FROM_MINUTES
        # As the train planner: the next day only for evening searches.
        dates = ([service_date - timedelta(days=1)] if start < 240 else []) + [service_date] + \
                ([service_date + timedelta(days=1)] if start >= NEXT_DAY_FROM_MINUTES else [])
        out = []
        for on in dates:
            day = self.rail.day(on, wait=getattr(self.rail, "BUILD_WAIT_SECONDS", 0.0))
            if day is None:
                return None
            out.append((day, (on - service_date).days * 1440))
        return out

    def _rail_hops(self, days, start: float):
        codes = self.rail.codes
        for n, (day, offset) in enumerate(days):
            yield from (
                (dep, arr, "R:" + codes[src], "R:" + codes[dst], ("R", n, trip), i, j)
                for dep, arr, src, dst, (_, trip), i, j in self.rail._hops(day, offset, start, n)
            )

    # ---- planning ---------------------------------------------------------------
    def plan(self, origin: tuple[float, float], destination: tuple[float, float], when: datetime | None = None,
             modes: frozenset[str] = frozenset({"bus", "train"}), options: int = 4) -> dict:
        when = (when or datetime.now(london_tz())).astimezone(london_tz())
        service_date, start = when.date(), when.hour * 60 + when.minute
        olat, olon = origin
        dlat, dlon = destination
        distance = _km(olat, olon, dlat, dlon)
        use_bus, use_train = "bus" in modes, "train" in modes
        if use_bus and not use_train and distance > CORRIDOR_KM:
            return {"status": "no_route", "journeys": [],
                    "message": f"That is {round(distance)} km: too far to plan by bus alone. Try Bus + train."}
        # Where buses are read: the whole way for a shorter journey, else just around both ends.
        if use_bus and (distance <= CORRIDOR_KM * (0.6 if use_train else 1)):
            south, north = min(olat, dlat), max(olat, dlat)
            west, east = min(olon, dlon), max(olon, dlon)
            # A bus route rarely runs straight: the margin grows with the
            # distance so the town it goes round by is in (Hinckley to
            # Birmingham changes in Coventry, well south of the line).
            margin = _box((south + north) / 2, (west + east) / 2, max(4.0, distance * CORRIDOR_MARGIN))
            boxes = [(south - (margin[1] - margin[0]) / 2, north + (margin[1] - margin[0]) / 2,
                      west - (margin[3] - margin[2]) / 2, east + (margin[3] - margin[2]) / 2)]
        elif use_bus:
            boxes = [_box(olat, olon, END_AREA_KM), _box(dlat, dlon, END_AREA_KM)]
        else:
            boxes = []
        started = time.perf_counter()
        # A longer area holds far more buses: read fewer hours of it.
        hours = bus_window_hours(distance)
        stops, bus_hops, bus_trips, missing = self._bus_network(boxes, service_date, start, hours) if boxes else ({}, [], {}, [])
        read_ms = round((time.perf_counter() - started) * 1000)
        rail_days = self._rail_days(service_date, start) if use_train else []
        if rail_days is None:
            return {"status": "preparing", "journeys": [], "message": "The train timetable is being prepared. Try again in a minute."}

        # Places: every bus stop read, and the railway stations near anything.
        # Stops a disruption tells journey planners to avoid: not boarded or
        # left at, and not walked to (buses still pass through them).
        blocked = {"B:" + str(ref) for ref in (self.blocked_stops(when) if self.blocked_stops else ())}
        places: dict[str, tuple[str, float, float]] = {"B:" + k: v for k, v in stops.items() if "B:" + k not in blocked}
        if use_train:
            for crs, row in self.rail.stations.items():
                if row.get("lat") is not None:
                    places["R:" + crs] = (self.rail._name(crs), row["lat"], row["lon"])
        origins = self._walks_from(olat, olon, places, use_train)
        targets = self._walks_from(dlat, dlon, places, use_train)
        footpaths = self._footpaths(places, boxes)
        bus_departures = [hop[0] for hop in bus_hops]

        journeys, seen = [], set()
        scan_ms, scans = 0.0, 0
        if distance <= 2.0:
            minutes = round(distance * 1.25 / WALK_KM_PER_MINUTE)
            leave = datetime.combine(service_date, datetime.min.time(), tzinfo=london_tz()) + timedelta(minutes=start)
            journeys.append({"type": "Walk", "changes": 0, "departs": leave.isoformat(),
                             "arrives": (leave + timedelta(minutes=minutes)).isoformat(), "duration_minutes": minutes,
                             "legs": [{"mode": "walk", "minutes": minutes, "to": "your destination",
                                       "path": [[round(olat, 5), round(olon, 5)], [round(dlat, 5), round(dlon, 5)]]}]})
        if origins and targets:
            search_from = start
            scans = 0
            for _ in range(options * 3):
                if len(journeys) >= options * 2:      # enough to choose from and fold repeats into
                    break
                scans += 1
                hops = []
                if bus_hops:
                    first = bisect.bisect_left(bus_departures, search_from)
                    hops.append(bus_hops[k] for k in range(first, len(bus_hops)))
                if rail_days:
                    hops.append(self._rail_hops(rail_days, search_from))
                scan_started = time.perf_counter()
                steps = self._scan(heapq.merge(*hops), origins, targets, footpaths, search_from, blocked)
                scan_ms += (time.perf_counter() - scan_started) * 1000
                rides = [step for step in steps or [] if step[0] == "ride"]
                if not rides:
                    break
                key = tuple((step[1], step[2], step[3]) for step in rides)
                if key not in seen:
                    seen.add(key)
                    journeys.append(self._describe(steps, places, bus_trips, rail_days, service_date, origin, destination))
                walk_in = steps[0][2] if steps[0][0] == "walk_in" else 0
                search_from = rides[0][5] - walk_in + 1          # the next way, leaving a minute later
        # Keep only journeys worth offering: one that leaves earlier without
        # arriving sooner (or walks further for the same times) is dropped.
        def better(a, b):
            return (a["arrives"] <= b["arrives"] and a["departs"] >= b["departs"]
                    and (a["arrives"], a["departs"], -_walked(a)) != (b["arrives"], b["departs"], -_walked(b))
                    and (a["arrives"] < b["arrives"] or a["departs"] > b["departs"] or _walked(a) < _walked(b)))
        journeys = [j for j in journeys if j["type"] == "Walk" or not any(better(o, j) for o in journeys if o is not j and o["type"] != "Walk")]
        journeys.sort(key=lambda j: (j["type"] != "Walk", j["departs"], j["arrives"]))
        walks = [j for j in journeys if j["type"] == "Walk"]
        journeys = walks + tidy([j for j in journeys if j["type"] != "Walk"], options)
        message, note = None, None
        if missing and use_bus:
            areas = " and ".join(region.replace("_", " ").title() for region in missing)
            note = f"Bus times for the {areas} are still loading, so some buses there may be missing. Try again in a few minutes."
        if not journeys:
            message = note or "No journey found in the next few hours."
            note = None if note == message else note
        return {"status": "ok" if journeys else "no_route", "journeys": journeys[: options + 1], "message": message, "note": note,
                "took_ms": {"bus_timetables": read_ms, "scans": scans if origins and targets else 0,
                            "scanning": round(scan_ms), "total": round((time.perf_counter() - started) * 1000)},
                "bus_hops": len(bus_hops)}

    def _walks_from(self, lat: float, lon: float, places: dict, use_train: bool) -> dict[str, float]:
        """{place: minutes walking} for the stops and stations near a point."""
        out = {}
        for key, (_, plat, plon) in places.items():
            reach = 3.0 if key.startswith("R:") else WALK_TO_STOP_KM
            if abs(plat - lat) > reach / 100 or abs(plon - lon) > reach / 60:
                continue
            km = _km(lat, lon, plat, plon) * 1.25           # streets are not straight
            if km <= reach * 1.25:
                out[key] = km / WALK_KM_PER_MINUTE
        if not any(k.startswith("B:") for k in out):          # nothing within a kilometre: the nearest few stops
            nearest = sorted(((_km(lat, lon, p[1], p[2]) * 1.25, k) for k, p in places.items() if k.startswith("B:")))[:3]
            out.update({k: km / WALK_KM_PER_MINUTE for km, k in nearest if km <= 2.5})
        return out

    @staticmethod
    def _footpaths(places: dict, boxes) -> dict[str, list[tuple[str, float]]]:
        """Short walks between stops (and stops and stations) to change."""
        cell = 0.005
        grid: dict[tuple, list] = {}
        for key, (_, lat, lon) in places.items():
            if key.startswith("R:") and boxes and not any(s <= lat <= n and w <= lon <= e for s, n, w, e in boxes):
                continue
            grid.setdefault((int(lat / cell), int(lon / cell)), []).append((key, lat, lon))
        out: dict[str, list] = {}
        for (gy, gx), members in grid.items():
            near = [m for dy in (-1, 0, 1) for dx in (-1, 0, 1) for m in grid.get((gy + dy, gx + dx), ())]
            for key, lat, lon in members:
                for other, olat, olon in near:
                    if other == key or (key.startswith("R:") and other.startswith("R:")):
                        continue
                    limit = STATION_TRANSFER_KM if "R:" in (key[:2], other[:2]) else STOP_TRANSFER_KM
                    km = _km(lat, lon, olat, olon)
                    if km <= limit:
                        out.setdefault(key, []).append((other, 1 + km * 1.25 / WALK_KM_PER_MINUTE))
        return out

    @staticmethod
    def _change_slack(how: dict, src: str) -> float:
        """Minutes needed at `src`, beyond getting there, before boarding."""
        step = how[src]
        if step[0] == "walk_in":
            return 0
        if step[0] == "ride":                       # staying put: same stop or station
            came_by_train = step[1][0] == "R"
            if src.startswith("R:"):
                return RAIL_CHANGE_MINUTES
            return TRAIN_TO_BUS_MINUTES if came_by_train else BUS_CHANGE_MINUTES
        came_from = step[1]                         # walked from another stop or station
        if src.startswith("R:") and not came_from.startswith("R:"):
            return BUS_TO_TRAIN_MINUTES
        if not src.startswith("R:") and came_from.startswith("R:"):
            return TRAIN_TO_BUS_MINUTES
        return 0

    @staticmethod
    def _scan(hops, origins: dict, targets: dict, footpaths: dict, start: float, blocked=frozenset()):
        """Connection scan with walking; the steps of the earliest arrival, or None."""
        earliest = {place: start + walk for place, walk in origins.items()}
        how: dict[str, tuple] = {place: ("walk_in", place, walk) for place, walk in origins.items()}
        boarded: dict[tuple, tuple] = {}
        best, best_place = float("inf"), None
        limit = start + 14 * 60
        for dep, arr, src, dst, trip, i, j in hops:
            if dep > limit or dep >= best:
                break
            if arr < dep:
                continue
            if trip not in boarded:
                reached = earliest.get(src)
                if reached is None or src in blocked:
                    continue
                slack = TransitPlanner._change_slack(how, src)
                if dep < reached + slack:
                    continue
                boarded[trip] = (i, src, dep)
            if dst in blocked:
                continue                          # rides on through it, but nobody gets off
            if arr < earliest.get(dst, float("inf")):
                board_i, board_place, board_dep = boarded[trip]
                earliest[dst] = arr
                how[dst] = ("ride", trip, board_i, j, board_place, board_dep, arr, dst)
                if dst in targets and arr + targets[dst] < best:
                    best, best_place = arr + targets[dst], dst
                for other, minutes in footpaths.get(dst, ()):
                    at = arr + minutes
                    if at < earliest.get(other, float("inf")):
                        earliest[other] = at
                        how[other] = ("walk", dst, minutes, at, other)
                        if other in targets and at + targets[other] < best:
                            best, best_place = at + targets[other], other
        if best_place is None:
            return None
        steps, place, visited = [], best_place, set()
        while True:
            if place in visited or len(steps) >= 30:
                return None                       # a loop is never a journey
            visited.add(place)
            step = how.get(place)
            if step is None:
                return None
            steps.append(step)
            if step[0] == "walk_in":
                break
            place = step[4] if step[0] == "ride" else step[1]
        steps.reverse()
        steps.append(("walk_out", best_place, targets[best_place]))
        return steps

    def _bus_stops(self, trips: dict[tuple, dict], keys: set[tuple]) -> None:
        """Every call of the bus trips used (position and time), for the map and live matching."""
        by_region: dict[str, list[tuple]] = {}
        for key in keys:
            info = trips.get(key)
            if info is not None and "calls" not in info:
                by_region.setdefault(info["region"], []).append(key)
        for region, region_keys in by_region.items():
            try:
                with sqlite3.connect(self.buses._db(region), timeout=10) as con:
                    for key in region_keys:
                        calls = []
                        for sequence, name, lat, lon, arrival, departure in con.execute(
                                """SELECT st.stop_sequence, s.name, s.lat, s.lon, st.arrival_time, st.departure_time
                                   FROM stop_times st JOIN stops s ON s.stop_id=st.stop_id
                                   WHERE st.trip_id=? ORDER BY st.stop_sequence""", (key[1],)):
                            minutes = _gtfs_minutes(departure or arrival)
                            if lat is None or lon is None or minutes is None:
                                continue
                            calls.append((int(sequence), str(name or ""), float(lat), float(lon), minutes + key[2] * 1440))
                        trips[key]["calls"] = calls
            except (sqlite3.Error, AttributeError):
                for key in region_keys:
                    trips[key]["calls"] = []

    def _describe(self, steps, places, bus_trips, rail_days, service_date: date,
                  origin: tuple[float, float] | None = None, destination: tuple[float, float] | None = None) -> dict:
        midnight = datetime.combine(service_date, datetime.min.time(), tzinfo=london_tz())

        def at(minutes: float) -> str:
            return (midnight + timedelta(minutes=round(minutes))).isoformat()

        def point(place: str) -> list[float]:
            return [round(places[place][1], 5), round(places[place][2], 5)]

        bus_keys = {step[1] for step in steps if step[0] == "ride" and step[1][0] == "B"}
        self._bus_names(bus_trips, bus_keys)
        self._bus_stops(bus_trips, bus_keys)
        legs, kinds = [], []
        for step in steps:
            kind = step[0]
            if kind == "walk_in":
                if round(step[2]) >= 2:
                    legs.append({"mode": "walk", "minutes": round(step[2]), "to": places[step[1]][0],
                                 "path": ([[round(origin[0], 5), round(origin[1], 5)]] if origin else []) + [point(step[1])]})
            elif kind == "walk":
                _, start_place, minutes, _, end_place = step
                legs.append({"mode": "walk", "minutes": max(1, round(minutes)),
                             "from": places[start_place][0], "to": places[end_place][0],
                             "path": [point(start_place), point(end_place)]})
            elif kind == "walk_out":
                if round(step[2]) >= 2:
                    legs.append({"mode": "walk", "minutes": round(step[2]), "from": places[step[1]][0], "to": "your destination",
                                 "path": [point(step[1])] + ([[round(destination[0], 5), round(destination[1], 5)]] if destination else [])})
            else:
                _, trip, board_i, alight_j, board_place, board_dep, arrive, alight_place = step
                leg = {"departs": at(board_dep), "arrives": at(arrive),
                       "from": places[board_place][0], "to": places[alight_place][0]}
                if trip[0] == "R":
                    day, _ = rail_days[trip[1]]
                    train = day.trips[trip[2]]
                    path = []
                    for crs, *_ in train.stops[board_i:alight_j + 1]:
                        row = self.rail.stations.get(crs) or {}
                        if row.get("lat") is not None:
                            path.append([round(row["lat"], 5), round(row["lon"], 5)])
                    leg.update({"mode": "train", "headcode": train.headcode, "operator": train.operator,
                                "towards": train.destination, "platform": train.stops[board_i][3],
                                "from_crs": board_place[2:], "to_crs": alight_place[2:],
                                "stops": alight_j - board_i, "path": path or [point(board_place), point(alight_place)],
                                **self.rail._live(train, day)})
                else:
                    info = bus_trips.get(trip, {})
                    calls = info.get("calls") or []
                    ride = [c for c in calls if board_i <= c[0] <= alight_j]
                    leg.update({"mode": "bus", "route": info.get("route"), "operator": info.get("operator"),
                                "towards": clean_headsign(info.get("headsign")),
                                "stops": max(1, len(ride) - 1) if ride else None,
                                "path": [[round(c[2], 5), round(c[3], 5)] for c in ride] or [point(board_place), point(alight_place)]})
                    leg["_board_stop"] = board_place[2:]          # its stop code: cancellations are matched by it
                    if calls:
                        # Not sent to browsers: the whole trip, to find its bus on the road.
                        leg["_calls"] = [(c[2], c[3], midnight + timedelta(minutes=c[4]), c[1]) for c in calls]
                        leg["_board"] = next((n for n, c in enumerate(calls) if c[0] == board_i), 0)
                if leg.get("stops") is None:
                    leg.pop("stops", None)
                kinds.append(leg["mode"])
                legs.append(leg)
        rides = [step for step in steps if step[0] == "ride"]
        walk_in = steps[0][2] if steps[0][0] == "walk_in" else 0
        walk_out = steps[-1][2] if steps[-1][0] == "walk_out" else 0
        leaves, arrives = rides[0][5] - walk_in, rides[-1][6] + walk_out
        names = [kind.title() for kind in ("bus", "train") if kind in kinds]
        return {
            "type": " + ".join(names), "changes": max(0, len(rides) - 1),
            "departs": at(leaves), "arrives": at(arrives), "duration_minutes": round(arrives - leaves),
            "legs": legs,
        }
