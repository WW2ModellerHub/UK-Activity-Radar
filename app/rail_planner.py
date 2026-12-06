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
import heapq
import json
import threading
from array import array
import os
import pickle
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


BUS_CATEGORIES = {"BR", "BS"}


@dataclass
class Trip:
    uid: str
    headcode: str
    operator: str | None
    origin: str
    destination: str
    stops: list[tuple[str, float | None, float | None, str | None]] = field(default_factory=list)  # crs, arr, dep, platform
    # A rail replacement bus (timetable category BR or BS): it is in the
    # timetable like a train, and can be used like one, but it is a bus.
    bus: bool = False


@dataclass
class Day:
    """One day's timetable as parallel compact arrays (a few MB, not hundreds)."""
    service_date: date
    trips: list[Trip]
    dep: array      # departure minute (from that day's midnight), sorted
    arr: array      # arrival minute at the next call where passengers can get off
    src: array      # station index
    dst: array
    trip: array     # index into trips
    board: array    # stop index boarded
    alight: array   # stop index alighted
    built_at: float


def _compact(day: Day) -> Day:
    """Share repeated values across a day's stops: one object per platform name and minute.

    Each stop held its own platform string and two minute floats, ~43 MB a
    day on live. There are only a few thousand distinct values, so sharing
    them cuts the trips to well under half. Station codes and the operator,
    origin and destination names are shared too.
    """
    shared: dict = {}
    for trip in day.trips:
        trip.operator = shared.setdefault(trip.operator, trip.operator)
        trip.origin = shared.setdefault(trip.origin, trip.origin)
        trip.destination = shared.setdefault(trip.destination, trip.destination)
        trip.stops = [tuple(shared.setdefault(value, value) for value in stop) for stop in trip.stops]
    return day


NEXT_DAY_FROM_MINUTES = 17 * 60
LATE_LOOKBACK_MINUTES = 60    # leaving now: late trains booked up to an hour ago may still be to come


DAY_CACHE_FORMAT = "1"


class RailPlanner:
    def __init__(self, schedules, state=None, cache_dir=None) -> None:
        self.schedules = schedules
        self.state = state
        # Built days are kept on disk: a restart (every deploy) otherwise
        # rebuilt today and tomorrow from the timetable, 40 to 90 seconds
        # each, and the first search after it waited three minutes.
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._days: dict[date, Day] = {}
        self._building: set[date] = set()
        self._built = threading.Condition(self._lock)      # told when a day finishes building
        # One day built at a time: each takes hundreds of MB while it is
        # built, and two at once (a search for Thursday needed Thursday and
        # Friday) took the 2 GB server past its memory and restarted it.
        self._build_slot = threading.Lock()
        self.stations: dict[str, dict] = {}
        self.codes: list[str] = []            # station index -> crs
        self.index: dict[str, int] = {}       # crs -> station index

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
        self.codes = sorted(out)
        self.index = {crs: i for i, crs in enumerate(self.codes)}

    def _build(self, service_date: date) -> Day:
        from .train_identity import operator_name
        self._load_stations()
        crs_of = {t: crs for crs, row in self.stations.items() for t in row["tiplocs"]}
        trips: list[Trip] = []
        connections: list[tuple] = []
        for row in self._day_rows(service_date):
            category = str(row["train_category"] or "").upper()
            if category[:1] in {"E", "J", "P"} or not category and str(row["signalling_id"] or "")[:1] in {"0", "3", "4", "5", "6", "7", "8"}:
                continue      # empty stock, freight, engineering
            try:
                locations = json.loads(row["locations_json"] or "[]")
            except ValueError:
                continue
            stops: list[tuple] = []
            day_offset, previous, last_public = 0, None, None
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
                # A train's public times never go back. A public time just past
                # midnight beside a working time just before it (00:01 against
                # 23:59½) read as the start of the day: a connection arriving
                # before it left, which let the planner go round in loops.
                if arrive is not None and last_public is not None and arrive < last_public - 60:
                    arrive += 1440
                if depart is not None and last_public is not None and depart < last_public - 60:
                    depart += 1440
                if arrive is not None and depart is not None and depart < arrive:
                    depart += 1440
                if last_public is not None:
                    arrive = max(arrive, last_public) if arrive is not None else None
                    depart = max(depart, last_public) if depart is not None else None
                last_public = depart if depart is not None else arrive
                stops.append((crs, arrive, depart, str(item.get("platform") or "").strip() or None))
            if len(stops) < 2:
                continue
            index = len(trips)
            trips.append(Trip(uid=str(row["train_uid"]), headcode=str(row["signalling_id"] or "").strip(),
                              operator=operator_name(row["atoc_code"]),
                              origin=self._name(stops[0][0]), destination=self._name(stops[-1][0]), stops=stops,
                              bus=category.strip() in BUS_CATEGORIES))
            for i in range(len(stops) - 1):
                depart = stops[i][2]
                if depart is None:
                    continue
                for j in range(i + 1, len(stops)):     # the next call where passengers can get off
                    if stops[j][1] is not None:
                        if stops[j][1] >= depart:          # never one that arrives before it leaves
                            connections.append((depart, stops[j][1], self.index[stops[i][0]], self.index[stops[j][0]], index, i, j))
                        break
        connections.sort()
        columns = list(zip(*connections)) if connections else [()] * 7
        day = Day(service_date, trips, array("f", columns[0]), array("f", columns[1]), array("H", columns[2]),
                  array("H", columns[3]), array("I", columns[4]), array("H", columns[5]), array("H", columns[6]), time.time())
        del connections, columns
        return day

    def _day_rows(self, service_date: date):
        """The schedule that applies to each train on the day, one row at a time.

        Same choice as ScheduleStore.effective_rows (cancellation, then new,
        overlay, permanent; VSTP first; latest start), but decided on the small
        columns first and the long location lists read only for the chosen
        trains, one by one, instead of every schedule's at once.
        """
        try:
            conn = self.schedules._connect()
            has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schedules'").fetchone()
        except Exception:
            has_table = None
        if not has_table:
            yield from self.schedules.effective_rows(service_date)     # simpler stores (tests)
            return
        day = service_date.isoformat()
        priorities = {"C": 0, "N": 1, "O": 2, "P": 3, "": 3}
        chosen: dict[str, tuple] = {}
        with conn:
            for sid, uid, stp, source, start, days in conn.execute(
                    """SELECT id, train_uid, stp_indicator, source, start_date, days_runs FROM schedules
                       WHERE (start_date IS NULL OR start_date='' OR start_date<=?)
                         AND (end_date IS NULL OR end_date='' OR end_date>=?)""", (day, day)):
                days = str(days or "").strip()
                if days and (len(days) != 7 or days[service_date.weekday()] != "1"):
                    continue
                rank = (priorities.get(str(stp or "").strip().upper(), 4), 0 if source == "VSTP" else 1, str(start or ""), int(sid))
                uid = str(uid or "").strip()
                held = chosen.get(uid)
                if held is None or rank[:2] < held[:2] or (rank[:2] == held[:2] and rank[2:] > held[2:]):
                    chosen[uid] = rank
            keep = [(rank[3],) for rank in chosen.values() if rank[0] != 0]     # not cancelled
            del chosen
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS planner_ids(id INTEGER PRIMARY KEY)")
            conn.execute("DELETE FROM planner_ids")
            conn.executemany("INSERT INTO planner_ids VALUES(?)", keep)
            del keep
            cursor = conn.execute(
                """SELECT s.train_uid, s.signalling_id, s.atoc_code, s.train_category, s.locations_json
                   FROM planner_ids p JOIN schedules s ON s.id=p.id""")
            columns = [c[0] for c in cursor.description]
            for values in cursor:
                yield dict(zip(columns, values))
            conn.execute("DELETE FROM planner_ids")

    MAX_DAYS = 3

    # How long a search waits for a day another thread is building (today's,
    # straight after a restart) rather than answer "being prepared".
    BUILD_WAIT_SECONDS = 40.0

    def day(self, service_date: date, wait: float = 0.0) -> Day | None:
        deadline = time.monotonic() + max(0.0, wait)
        with self._lock:
            while True:
                ready = self._days.get(service_date)
                if ready is not None:
                    return ready
                if service_date not in self._building:
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._built.wait(left)
            self._building.add(service_date)
        try:
            with self._build_slot:
                with self._lock:
                    ready = self._days.get(service_date)
                    if ready is None:
                        # Make room first, so the new day is never built
                        # beside a full set: the days furthest from today go.
                        today = datetime.now(london_tz()).date()
                        while len(self._days) >= self.MAX_DAYS:
                            far = max(self._days, key=lambda d: (abs((d - today).days), d))
                            self._days.pop(far, None)
                if ready is None:
                    ready = self._load_day(service_date)
                    ready = _compact(ready) if ready is not None else None
                if ready is None:
                    ready = _compact(self._build(service_date))
                    self._save_day(ready)
                    try:
                        from .memory import trim
                        trim()                     # the build's working memory back to the system
                    except Exception:
                        pass
        except BaseException:
            with self._lock:
                self._building.discard(service_date)
                self._built.notify_all()
            raise
        with self._lock:
            self._days[service_date] = ready
            self._building.discard(service_date)
            self._built.notify_all()
        return ready

    # ---- built days kept on disk --------------------------------------------
    def _timetable_stamp(self) -> str | None:
        path = getattr(self.schedules, "db_path", None)
        try:
            stat = os.stat(path)
        except (TypeError, OSError):
            return None
        return f"{DAY_CACHE_FORMAT}:{stat.st_mtime_ns}:{stat.st_size}"

    def _day_path(self, service_date: date):
        from pathlib import Path
        return Path(self.cache_dir) / f"{service_date.isoformat()}.pickle" if self.cache_dir else None

    def _load_day(self, service_date: date) -> Day | None:
        path, stamp = self._day_path(service_date), self._timetable_stamp()
        if path is None or stamp is None or not path.exists():
            return None
        self._load_stations()
        try:
            with open(path, "rb") as handle:
                saved_stamp, stations, day = pickle.load(handle)
        except Exception:
            return None
        if saved_stamp != stamp or stations != self.codes or not isinstance(day, Day):
            return None                    # another timetable: built again
        return day

    def _save_day(self, day: Day) -> None:
        path, stamp = self._day_path(day.service_date), self._timetable_stamp()
        if path is None or stamp is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            with open(tmp, "wb") as handle:
                pickle.dump((stamp, self.codes, day), handle, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, path)
            today = datetime.now(london_tz()).date()
            for old in path.parent.glob("*.pickle"):          # days gone by
                try:
                    if date.fromisoformat(old.stem) < today - timedelta(days=1):
                        old.unlink()
                except (ValueError, OSError):
                    continue
        except OSError:
            pass

    def has_day(self, service_date: date) -> bool:
        with self._lock:
            return service_date in self._days or service_date in self._building

    def build_ahead(self, service_date: date) -> bool:
        """Start building a day in the background (tomorrow, in the evening); False if held or under way."""
        if self.has_day(service_date):
            return False
        threading.Thread(target=lambda: self._quiet_day(service_date), name="rail-planner-ahead", daemon=True).start()
        return True

    def _quiet_day(self, service_date: date) -> None:
        try:
            self.day(service_date)
        except Exception:
            pass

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

    CITY_KM = 5.0              # a city's own stations: named after it and in it
    CITY_HOP_MINUTES = 20.0    # across town to one of them, at most

    def city_stations(self, name: str, lat: float, lon: float, names: dict[str, str] | None = None) -> dict[str, float]:
        """{crs: minutes} for "London", "Birmingham", "Glasgow": the stations named after the place and in it.

        Only the three stations nearest a city's centre were tried, so a
        journey to "London" went to Charing Cross and Waterloo in six trains
        instead of St Pancras in one.
        """
        self._load_stations()
        word = str(name or "").strip().upper()
        if len(word) < 3:
            return {}
        out: dict[str, float] = {}
        names = names or {}
        for crs, row in self.stations.items():
            # The timetable's own name, or the station directory's: the
            # timetable lists St Pancras without "London".
            called = (str(row.get("name") or "").upper(), str(names.get(crs) or "").upper())
            if row.get("lat") is None or not any(n.startswith(word + " ") for n in called):
                continue
            km = _km(lat, lon, row["lat"], row["lon"])
            if km <= self.CITY_KM:
                out[crs] = min(km * 1.25 / WALK_KM_PER_MINUTE, self.CITY_HOP_MINUTES)
        return out

    def station_by_name(self, text: str) -> str | None:
        self._load_stations()
        wanted = str(text or "").strip().upper()
        if wanted in self.stations:
            return wanted
        exact = [crs for crs, row in self.stations.items() if str(row.get("name") or "").upper() == wanted]
        return exact[0] if exact else None

    # ---- planning -------------------------------------------------------------
    @staticmethod
    def _hops(day: Day, offset: float, start: float, day_no: int):
        """(departure, arrival, from, to, (day, trip), board, alight) from `start`, in time order."""
        first = bisect.bisect_left(day.dep, start - offset)
        dep, arr, src, dst, trip, board, alight = day.dep, day.arr, day.src, day.dst, day.trip, day.board, day.alight
        for k in range(first, len(dep)):
            yield dep[k] + offset, arr[k] + offset, src[k], dst[k], (day_no, trip[k]), board[k], alight[k]

    def _scan(self, days: list[tuple[Day, float]], origins: dict[int, float], targets: dict[int, float], start: float):
        """Earliest arrival (plus walk) at any target, over consecutive days; (arrival, legs) or None.

        days: [(timetable, minutes from the first day's midnight)], so a
        search late in the evening carries on into the next morning.
        """
        earliest: dict[int, float] = {station: start + walk for station, walk in origins.items()}
        arrived_by: dict[int, tuple] = {}     # station -> ((day, trip), board stop index, alight stop index)
        boarded: dict[tuple, int] = {}        # (day, trip) -> stop index boarded
        best, best_station = float("inf"), None
        stop_at = start + SEARCH_HOURS * 60
        hops = heapq.merge(*(self._hops(day, offset, start, n) for n, (day, offset) in enumerate(days)))
        for dep, arr, src, dst, trip, i, j in hops:
            if dep > stop_at or dep >= best:
                break
            if arr < dep:
                continue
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
                    best, best_station = arr + targets[dst], dst
        if best_station is None:
            return None
        legs, station, visited = [], best_station, set()
        while station in arrived_by:
            if station in visited or len(legs) >= 12:
                return None                       # a loop is never a journey
            visited.add(station)
            trip, board, alight = arrived_by[station]
            legs.append((trip, board, alight))
            day_no, trip_index = trip
            station = self.index[days[day_no][0].trips[trip_index].stops[board][0]]
            if station in origins and (station not in arrived_by or arrived_by[station][0] == trip):
                break
        legs.reverse()
        return best, legs

    def plan(self, origins: dict[str, float], targets: dict[str, float], when: datetime | None = None,
             options: int = 4) -> dict:
        """origins/targets: {crs: minutes walking}. Journeys from `when`, best first, into the next day if need be."""
        now = datetime.now(london_tz())
        leaving_now = when is None or abs((when - now).total_seconds()) < 300
        when = (when or now).astimezone(london_tz())
        service_date = when.date()
        self._load_stations()
        start = when.hour * 60 + when.minute
        # Leaving now: a train booked a while ago but running late has not
        # left yet. Look back an hour and keep only trains still to come.
        searched_from = start
        if leaving_now and start >= LATE_LOOKBACK_MINUTES:
            start -= LATE_LOOKBACK_MINUTES
        # The day before only for small hours (trains still running from it),
        # the day after only for evening searches that can run past midnight:
        # a morning search for Thursday needs Thursday alone, not two days.
        dates = ([service_date - timedelta(days=1)] if start < 240 else []) + [service_date] + \
                ([service_date + timedelta(days=1)] if start >= NEXT_DAY_FROM_MINUTES else [])
        days = []
        for offset_days, on in [((d - service_date).days, d) for d in dates]:
            day = self.day(on, wait=self.BUILD_WAIT_SECONDS)
            if day is None:
                return {"status": "preparing", "journeys": [], "message": "The timetable is being prepared. Try again in a minute."}
            days.append((day, offset_days * 1440))
        start_points = {self.index[c]: w for c, w in origins.items() if c in self.index}
        end_points = {self.index[c]: w for c, w in targets.items() if c in self.index}
        journeys, seen = [], set()
        for _ in range(options * 4 + (8 if searched_from != start else 0)):
            if len(journeys) >= options * 3:      # enough to choose from and fold repeats into
                break
            found = self._scan(days, start_points, end_points, start)
            if not found or not found[1]:
                break
            _, legs = found
            (day_no, trip_index), board, _ = legs[0]
            day, offset = days[day_no]
            first = day.trips[trip_index].stops[board][2] + offset
            key = tuple((days[d][0].trips[t].uid, days[d][0].service_date, b, a) for (d, t), b, a in legs)
            if key not in seen:
                seen.add(key)
                journey = self._describe(days, legs, origins, targets)
                if first >= searched_from or self._still_to_leave(journey, now):
                    journeys.append(journey)
            start = first + 1
        from .journey_options import tidy
        journeys = tidy(journeys, options)
        return {"status": "ok" if journeys else "no_route", "journeys": journeys,
                "message": None if journeys else "No train journey found in the 14 hours after that time."}

    @staticmethod
    def _still_to_leave(journey: dict, now: datetime) -> bool:
        """A journey booked before now whose first train, running late, has not left yet."""
        first = next((leg for leg in journey.get("legs") or [] if leg.get("mode", "train") == "train"), None)
        late = int((first or {}).get("delay_minutes") or 0)
        if not first or late <= 0 or first.get("cancelled"):
            return False
        try:
            leaves = datetime.fromisoformat(first["departs"]) + timedelta(minutes=late)
        except (KeyError, ValueError):
            return False
        return leaves >= now

    @staticmethod
    def _clock_text(day: Day, minutes: float) -> str:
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

    def _path(self, calls) -> list[list[float]]:
        """The stations a train calls at, as points for the map."""
        out = []
        for crs, *_ in calls:
            row = self.stations.get(crs) or {}
            if row.get("lat") is not None and row.get("lon") is not None:
                out.append([round(float(row["lat"]), 5), round(float(row["lon"]), 5)])
        return out

    def _describe(self, days: list[tuple[Day, float]], legs: list[tuple], origins: dict[str, float], targets: dict[str, float]) -> dict:
        rows = []
        for (day_no, trip_index), board, alight in legs:
            day = days[day_no][0]
            trip = day.trips[trip_index]
            start, end = trip.stops[board], trip.stops[alight]
            rows.append({
                "headcode": trip.headcode, "uid": trip.uid, "operator": trip.operator,
                "origin": self._name(start[0]), "destination": self._name(end[0]),
                "from_crs": start[0], "to_crs": end[0],
                "departs": self._clock_text(day, start[2]), "arrives": self._clock_text(day, end[1]),
                "platform": start[3], "towards": trip.destination,
                "stops": alight - board, "path": self._path(trip.stops[board:alight + 1]),
                **({"replacement_bus": True} if trip.bus else self._live(trip, day)),
            })
        first, last = rows[0], rows[-1]
        departs, arrives = datetime.fromisoformat(first["departs"]), datetime.fromisoformat(last["arrives"])
        walk_in, walk_out = origins.get(first["from_crs"], 0), targets.get(last["to_crs"], 0)
        changes = len(rows) - 1
        # Door to door: leave home in time to walk to the first train, arrive
        # after the walk from the last (the train times are in each step).
        leave = departs - timedelta(minutes=round(walk_in))
        reach = arrives + timedelta(minutes=round(walk_out))
        return {
            "type": "Direct" if not changes else f"{changes} change{'s' if changes > 1 else ''}",
            "changes": changes, "departs": leave.isoformat(), "arrives": reach.isoformat(),
            "train_departs": first["departs"], "train_arrives": last["arrives"],
            "duration_minutes": round((reach - leave).total_seconds() / 60),
            "walk_to_station_minutes": round(walk_in), "walk_from_station_minutes": round(walk_out),
            "legs": rows,
        }
