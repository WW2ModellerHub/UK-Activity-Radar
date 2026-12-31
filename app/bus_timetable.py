from __future__ import annotations

import csv
import io
import json
import gzip
import os
import re
from math import cos, radians
import shutil
import sqlite3
import tempfile
import time
import threading
import zipfile
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

import struct

import requests

from .db import connect
from . import memory as _memory
from .bus_build import index_apart
from .geo import km as _distance_km
from .models import SourceStatus
from .timeutils import london_tz

USER_AGENT = "UKActivityRadar/1.4.0 BODS-GTFS"
BODS_GTFS = "https://data.bus-data.dft.gov.uk/timetable/download/gtfs-file/{region}/"
BODS_CACHE_MAX_AGE_SECONDS = 36 * 3600
# BODS makes each region's timetable once a day, dated about 05:45 London
# time: a file built before this the same morning is from the day before's.
BODS_DAILY_READY = (6, 30)
# Bus journeys looked up (with their route lines): each entry can be tens of
# KB, and it was never trimmed, so it grew all day with every bus viewed.
JOURNEY_CACHE_MAX = 3000
# A region with more dead space than this (pages freed inside the file that
# only VACUUM gives back) is downloaded and built again instead: a fresh build
# is compact and needs no room to sort or copy the old file.
REBUILD_FREE_BYTES = 300_000_000
# Stop times sorted by trip (so a trip's calls need no index of their own),
# and a stop index holding only what it searches on. With the shapes
# compressed, a region is about a third smaller than the first layout.
SLIM_STOP_TIMES_SQL = ("CREATE TABLE {name}(stop_id TEXT,trip_id TEXT NOT NULL,arrival_time TEXT,departure_time TEXT,"
                       "stop_sequence INTEGER NOT NULL,PRIMARY KEY(trip_id,stop_sequence)) WITHOUT ROWID")
SLIM_WINDOW_INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_stop_times_window ON stop_times(stop_id, departure_time)"


def is_slim(con: sqlite3.Connection) -> bool:
    row = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='stop_times'").fetchone()
    return bool(row and "WITHOUT ROWID" in str(row[0]).upper())


def _copy_into_slim_stop_times(con: sqlite3.Connection, source: str) -> None:
    """Create the slim stop_times in ``main`` from ``source`` (another table), in trip order.

    Sorted first, so the rows go in at the end of the tree rather than all
    over it. A repeated (trip, stop number) keeps the first.
    """
    con.execute(SLIM_STOP_TIMES_SQL.format(name="main.stop_times"))
    con.execute(f"""INSERT OR IGNORE INTO main.stop_times
                    SELECT stop_id, trip_id, arrival_time, departure_time, stop_sequence FROM {source}
                    WHERE trip_id IS NOT NULL ORDER BY trip_id, stop_sequence""")
    con.execute(SLIM_WINDOW_INDEX_SQL)
# A region is only fetched when the disk has room for the download and the
# new database beside any old one (West Midlands alone is 2 GB). Without
# this, every journey near an unloaded region started a download that filled
# the disk to the last few MB and then failed, over and over.
BUILD_FREE_BYTES = 2_500_000_000
# Rebuilding a region writes the new copy beside the old one, which serves
# until the swap: room for a copy of it, its download and some to spare.
# Scotland (3.4 GB) started each morning with 3.2 GB free and ended
# "database or disk is full", again on every bus looked at there.
REBUILD_MARGIN_BYTES = 700_000_000
NO_ROOM_RECHECK_SECONDS = 600
# Smallest first, so the most of the country is covered if space runs short.
FETCH_ORDER = ("wales", "north_east", "east_anglia", "east_midlands", "north_west", "yorkshire",
               "south_west", "west_midlands", "south_east", "london", "scotland")

REGION_URLS = {
    "east_anglia": BODS_GTFS.format(region="east_anglia"),
    "east_midlands": BODS_GTFS.format(region="east_midlands"),
    "london": BODS_GTFS.format(region="london"),
    "north_east": BODS_GTFS.format(region="north_east"),
    "north_west": BODS_GTFS.format(region="north_west"),
    "south_east": BODS_GTFS.format(region="south_east"),
    "south_west": BODS_GTFS.format(region="south_west"),
    "west_midlands": BODS_GTFS.format(region="west_midlands"),
    "yorkshire": BODS_GTFS.format(region="yorkshire"),
    "wales": BODS_GTFS.format(region="wales"),
    "scotland": BODS_GTFS.format(region="scotland"),
}


def region_for(lat: float, lon: float) -> str:
    """Choose the official BODS regional GTFS bundle for a UK coordinate.

    These are only coarse download selectors; exact stop matching happens inside
    the GTFS feed by stop code/coordinates, so a boundary error cannot make a
    different nearby stop look like the clicked one.
    """
    if lat >= 55.0:
        return "scotland"
    if lon <= -2.65 and lat <= 53.55:
        return "wales"
    if lat >= 54.45:
        return "north_east" if lon >= -2.1 else "north_west"
    if lat >= 53.25:
        if lon <= -2.0:
            return "north_west"
        if lon >= -0.15:
            return "east_anglia"
        return "yorkshire"
    if lat >= 52.25:
        if lon <= -1.60:
            return "west_midlands"
        if lon >= 0.25:
            return "east_anglia"
        return "east_midlands"
    if lat <= 51.15 and lon <= -1.2:
        return "south_west"
    if lat <= 51.72 and -0.65 <= lon <= 0.35:
        return "london"
    if lon <= -1.45:
        return "south_west"
    return "south_east"


_GENERIC_WORDS = {"bus", "coach", "station", "stand", "stands", "bay", "bays", "stop", "the", "adj", "opp", "o",
                  "s", "and", "road", "street", "st", "interchange", "centre", "center", "a", "b", "c", "d", "of"}


def same_place(a: str | None, b: str | None) -> bool:
    """Do two stop names from different feeds mean the same place?

    'Stansted Airport Coach Station Bays 20 - 22' and 'Stansted Airport':
    yes; 'Birmingham Coach Station' and 'Coach Station' (Bishop's Stortford):
    no. Shared distinctive words, ignoring bus/coach/station/bay numbers.
    """
    def words(text):
        return {w for w in re.findall(r"[a-z]+", str(text or "").casefold().replace("'", "")) if w not in _GENERIC_WORDS}
    left, right = words(a), words(b)
    return bool(left and right and left & right)


def next_stop_from_position(timeline: list[dict], lat: float, lon: float, guess: int, reach: int = 15) -> int | None:
    """The next stop from the bus's GPS position on its journey, or None when off the route.

    Looks at stops near the clock's guess (a route can pass the same road
    twice), takes the nearest within 1 km, and whether the bus has gone past
    it towards the following stop.
    """
    if not timeline:
        return None
    lo, hi = max(0, guess - reach), min(len(timeline), guess + reach + 1)
    def km(row):
        try:
            return _distance_km(lat, lon, float(row["lat"]), float(row["lon"]))
        except (KeyError, TypeError, ValueError):
            return 999.0
    nearest = min(range(lo, hi), key=lambda i: (km(timeline[i]), abs(i - guess)))
    if km(timeline[nearest]) > 1.0:
        return None
    if nearest + 1 >= len(timeline) or km(timeline[nearest]) < 0.06:
        return nearest                    # at the stop, or the last one
    a, b = timeline[nearest], timeline[nearest + 1]
    try:
        scale = cos(radians(lat))
        ax, ay = float(a["lon"]) * scale, float(a["lat"])
        bx, by = float(b["lon"]) * scale, float(b["lat"])
    except (KeyError, TypeError, ValueError):
        return nearest
    px, py = lon * scale, lat
    length2 = (bx - ax) ** 2 + (by - ay) ** 2
    along = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / length2 if length2 else 0.0
    return nearest + 1 if along > 0.05 else nearest


def generic_stop_name(name: str | None) -> bool:
    """'Coach Station', 'Bus Station Stand 4': names that do not say where."""
    return not any(w not in _GENERIC_WORDS for w in re.findall(r"[a-z]+", str(name or "").casefold().replace("'", "")))


def regions_near(lat: float, lon: float, reach: float = 0.3) -> list[str]:
    """The region a point is in, then any whose box is within about 15-20 km."""
    out = [region_for(lat, lon)]
    up = reach / 2   # degrees of latitude are longer than of longitude here
    for dlat, dlon in ((0, -reach), (0, reach), (-up, 0), (up, 0),
                       (-up, -reach), (-up, reach), (up, -reach), (up, reach)):
        region = region_for(lat + dlat, lon + dlon)
        if region not in out:
            out.append(region)
    return out


def clean_headsign(value: str | None) -> str | None:
    """'SN St Margaret's Bus Station' -> 'St Margaret's Bus Station' (a stand code in front)."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = re.sub(r"^(?:[A-Z]{1,3}\d{0,2})\s+(?=[A-Z][a-z'])", "", text)
    return text or None


def route_via(long_name: str | None) -> str | None:
    """'Leicester - Lutterworth via Blaby, Whetstone' -> 'Blaby'."""
    found = re.search(r"\bvia\s+([^,;/()\-–]+)", str(long_name or ""), re.I)
    via = found.group(1).strip() if found else ""
    return via[:40] or None


def stop_with_town(stop: str | None, town: str | None) -> str | None:
    """'St Margaret's Bus Station' and headsign 'Leicester' -> 'St Margaret's Bus Station, Leicester'.

    BODS stop names leave out the town; a journey's headsign is usually the
    town it is going to. Nothing is added when one already contains the other.
    """
    stop, town = str(stop or "").strip(), str(town or "").strip()
    if not stop or not town:
        return stop or town or None
    if town.casefold() in stop.casefold():
        return stop
    if stop.casefold() in town.casefold():
        return town
    return f"{stop}, {town}"


def _gtfs_minutes(value: str | None) -> int | None:
    if not value:
        return None
    try:
        hh, mm, *_ = str(value).strip().split(":")
        return int(hh) * 60 + int(mm)
    except Exception:
        return None


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(year, month, (h + l - 7 * m + 114) % 31 + 1)


def uk_bank_holidays(year: int, scotland: bool = False) -> set[date]:
    """England and Wales bank holidays (Scotland's when asked), with weekend substitutes."""
    def first_monday(month: int) -> date:
        day = date(year, month, 1)
        return day + timedelta(days=(7 - day.weekday()) % 7)

    def last_monday(month: int) -> date:
        day = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        return day - timedelta(days=day.weekday())

    days: set[date] = set()

    def add_with_substitute(day: date) -> None:
        while day.weekday() >= 5 or day in days:
            day += timedelta(days=1)
        days.add(day)
    easter = _easter(year)
    add_with_substitute(date(year, 1, 1))
    if scotland:
        add_with_substitute(date(year, 1, 2))
    days.add(easter - timedelta(days=2))                       # Good Friday
    if not scotland:
        days.add(easter + timedelta(days=1))                   # Easter Monday
    days.add(first_monday(5))
    days.add(last_monday(5))
    days.add(first_monday(8) if scotland else last_monday(8))
    if scotland:
        add_with_substitute(date(year, 11, 30))                # St Andrew's Day
    christmas, boxing = date(year, 12, 25), date(year, 12, 26)
    add_with_substitute(christmas)
    add_with_substitute(boxing)
    return days


# A date on which most of a region's usual services are marked "not running",
# though it is no bank holiday nor Christmas week, is a fault in the published
# data, not a day off: on Tuesday 1 December 2026 every Arriva 148 and 158 was
# marked off (an old St Andrew's substitute day) while six 158s ran live.
SUSPECT_REMOVAL_SHARE = 0.55
_suspect_cache: dict[tuple[str, float], set[str]] = {}


def _suspect_removal_dates(con: sqlite3.Connection) -> set[str]:
    try:
        path = next((row[2] for row in con.execute("PRAGMA database_list") if row[1] == "main"), "") or ""
        stamp = os.path.getmtime(path) if path else 0.0
    except (sqlite3.Error, OSError):
        return set()
    key = (path, stamp)
    if key in _suspect_cache:
        return _suspect_cache[key]
    scotland = Path(path).stem == "scotland"
    suspect: set[str] = set()
    weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    try:
        dates = [row[0] for row in con.execute(
            "SELECT date FROM calendar_dates WHERE exception_type=2 GROUP BY date HAVING COUNT(*) >= 20")]
        for text in dates:
            try:
                day = datetime.strptime(str(text), "%Y%m%d").date()
            except ValueError:
                continue
            if day in uk_bank_holidays(day.year, scotland) or (day.month == 12 and day.day >= 24):
                continue
            column = weekdays[day.weekday()]
            usual = con.execute(f"SELECT COUNT(*) FROM calendar WHERE {column}=1 AND start_date<=? AND end_date>=?",
                                (text, text)).fetchone()[0]
            removed = con.execute(
                f"""SELECT COUNT(*) FROM calendar_dates d JOIN calendar c ON c.service_id=d.service_id
                    WHERE d.date=? AND d.exception_type=2 AND c.{column}=1 AND c.start_date<=? AND c.end_date>=?""",
                (text, text, text)).fetchone()[0]
            if usual and removed / usual > SUSPECT_REMOVAL_SHARE:
                suspect.add(str(text))
    except sqlite3.Error:
        return set()
    _suspect_cache[key] = suspect
    return suspect


def _service_ids(con: sqlite3.Connection, service_date: date) -> set[str]:
    stamp = service_date.strftime("%Y%m%d")
    weekday = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"][service_date.weekday()]
    ids: set[str] = set()
    try:
        ids.update(str(r[0]) for r in con.execute(
            f"SELECT service_id FROM calendar WHERE start_date<=? AND end_date>=? AND {weekday}=1",
            (stamp, stamp),
        ).fetchall())
    except sqlite3.Error:
        pass
    try:
        exceptions = con.execute("SELECT service_id,exception_type FROM calendar_dates WHERE date=?", (stamp,)).fetchall()
    except sqlite3.Error:
        exceptions = []
    ignore_removals = stamp in _suspect_removal_dates(con)
    for sid, exc in exceptions:
        if int(exc or 0) == 1:
            ids.add(str(sid))
        elif int(exc or 0) == 2 and not ignore_removals:
            ids.discard(str(sid))
    return ids


def _service_ids_subset(con: sqlite3.Connection, service_date: date, candidates: set[str]) -> set[str]:
    """Resolve service-day activity without scanning every regional service."""
    if not candidates:
        return set()
    stamp = service_date.strftime("%Y%m%d")
    weekday = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"][service_date.weekday()]
    values = sorted(candidates)
    placeholders = ",".join("?" for _ in values)
    ids: set[str] = set()
    try:
        ids.update(str(row[0]) for row in con.execute(
            f"SELECT service_id FROM calendar WHERE service_id IN ({placeholders}) AND start_date<=? AND end_date>=? AND {weekday}=1",
            [*values, stamp, stamp],
        ).fetchall())
    except sqlite3.Error:
        pass
    try:
        exceptions = con.execute(
            f"SELECT service_id,exception_type FROM calendar_dates WHERE service_id IN ({placeholders}) AND date=?",
            [*values, stamp],
        ).fetchall()
    except sqlite3.Error:
        exceptions = []
    ignore_removals = stamp in _suspect_removal_dates(con)
    for service_id, exception_type in exceptions:
        if int(exception_type or 0) == 1:
            ids.add(str(service_id))
        elif int(exception_type or 0) == 2 and not ignore_removals:
            ids.discard(str(service_id))
    return ids


def _read_csv(zf: zipfile.ZipFile, name: str) -> Iterable[dict[str, str]]:
    with zf.open(name) as raw:
        with io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline="") as text:
            yield from csv.DictReader(text)


# A route's shape is kept as one row of packed points (latitude and longitude
# in 1/100,000 of a degree, about a metre), not one row per point: a region
# has ten million shape points, which as rows (and their index) took over
# 1 GB of a 10 GB disk. Packed they take under 100 MB.
SHAPE_SCALE = 100_000


# Shapes are stored as the change from one point to the next, compressed:
# about a fifth of the plain packed size. The marker as a little-endian int
# would be a latitude of 12,968 degrees, so a plain blob can never start so.
SHAPE_MAGIC = b"\xffSLM"


def _compress_flat(flat: list[int]) -> bytes:
    deltas = [flat[0], flat[1]] if len(flat) >= 2 else list(flat)
    deltas += [flat[i] - flat[i - 2] for i in range(2, len(flat))]
    return SHAPE_MAGIC + zlib.compress(struct.pack(f"<{len(deltas)}i", *deltas), 6)


def _pack_shape(points: list[tuple[int, float, float]]) -> bytes:
    """(sequence, lat, lon) points, in any order, to compressed bytes in sequence order."""
    points = sorted(points, key=lambda point: point[0])
    return _compress_flat([round(value * SHAPE_SCALE) for _, lat, lon in points for value in (lat, lon)])


def _flat_shape(blob: bytes | None) -> list[int]:
    if not blob:
        return []
    if blob[:4] == SHAPE_MAGIC:
        raw = zlib.decompress(blob[4:])
        deltas = struct.unpack(f"<{len(raw) // 4}i", raw)
        flat = list(deltas)
        for i in range(2, len(flat)):
            flat[i] += flat[i - 2]
        return flat
    return list(struct.unpack(f"<{len(blob) // 4}i", blob))        # the older plain packing


def _unpack_shape(blob: bytes | None) -> list[list[float]]:
    flat = _flat_shape(blob)
    return [[flat[i] / SHAPE_SCALE, flat[i + 1] / SHAPE_SCALE] for i in range(0, len(flat) - 1, 2)]


def _write_shapes(con: sqlite3.Connection, rows: Iterable[tuple[str, int, float, float]]) -> int:
    """Pack (shape_id, sequence, lat, lon) rows, grouped by shape, into shape_lines."""
    count, current, points = 0, None, []

    def flush() -> None:
        if current is None or not points:
            return
        old = con.execute("SELECT points FROM shape_lines WHERE shape_id=?", (current,)).fetchone()
        if old:              # a shape listed in two parts: the second follows the first
            blob = old[0] + _pack_shape(points)
        else:
            blob = _pack_shape(points)
        con.execute("INSERT OR REPLACE INTO shape_lines VALUES(?,?)", (current, blob))

    for shape_id, sequence, lat, lon in rows:
        if shape_id != current:
            flush()
            current, points = shape_id, []
        points.append((sequence, lat, lon))
        count += 1
    flush()
    return count


# The journey planner's own copy of the stop times: integers (minutes after
# midnight, numbered stops and trips), grouped by a ~2 km map square and then
# by time. A search reads each square's window as one run of neighbouring
# rows, instead of one look-up per bus stop (11,000 of them between Hinckley
# and Birmingham), which on the server's disk took 10 s and more.
PLAN_CELL_LAT = 0.02
PLAN_CELL_LON = 0.03


def plan_cell(lat: float, lon: float) -> int:
    return int((lat - 49) / PLAN_CELL_LAT) * 1000 + int((lon + 9) / PLAN_CELL_LON)


def plan_cells(south: float, north: float, west: float, east: float) -> list[int]:
    rows = range(int((south - 49) / PLAN_CELL_LAT), int((north - 49) / PLAN_CELL_LAT) + 1)
    cols = range(int((west + 9) / PLAN_CELL_LON), int((east + 9) / PLAN_CELL_LON) + 1)
    return [r * 1000 + c for r in rows for c in cols]


def _gtfs_sql_minutes(column: str) -> str:
    return (f"CAST(substr({column},1,instr({column},':')-1) AS INTEGER)*60"
            f" + CAST(substr({column},instr({column},':')+1,2) AS INTEGER)")


def build_plan_tables(con: sqlite3.Connection) -> None:
    """Write the planner's tables (plan_stop_ids, plan_trip_ids, plan_calls) from stops, trips and stop_times."""
    con.executescript(f"""
        DROP TABLE IF EXISTS plan_calls;
        DROP TABLE IF EXISTS plan_stop_ids;
        DROP TABLE IF EXISTS plan_trip_ids;
        CREATE TABLE plan_stop_ids(stop INTEGER PRIMARY KEY, stop_id TEXT UNIQUE, cell INTEGER);
        INSERT INTO plan_stop_ids(stop_id, cell)
            SELECT stop_id, CAST((lat-49)/{PLAN_CELL_LAT} AS INTEGER)*1000 + CAST((lon+9)/{PLAN_CELL_LON} AS INTEGER)
            FROM stops WHERE lat IS NOT NULL AND lon IS NOT NULL;
        CREATE TABLE plan_trip_ids(trip INTEGER PRIMARY KEY, trip_id TEXT UNIQUE, service_id TEXT, route_id TEXT, headsign TEXT);
        INSERT INTO plan_trip_ids(trip_id, service_id, route_id, headsign) SELECT trip_id, service_id, route_id, headsign FROM trips;
        CREATE INDEX plan_trip_service ON plan_trip_ids(service_id, trip);
        CREATE TABLE plan_calls(cell INTEGER, at INTEGER, trip INTEGER, seq INTEGER, stop INTEGER, arr INTEGER,
                                PRIMARY KEY(cell, at, trip, seq)) WITHOUT ROWID;
        INSERT OR IGNORE INTO plan_calls
            SELECT cell, at, trip, seq, stop, COALESCE(arr, at) FROM (
                SELECT s.cell AS cell,
                       CASE WHEN st.departure_time > '' THEN {_gtfs_sql_minutes('st.departure_time')}
                            WHEN st.arrival_time > '' THEN {_gtfs_sql_minutes('st.arrival_time')} END AS at,
                       CASE WHEN st.arrival_time > '' THEN {_gtfs_sql_minutes('st.arrival_time')} END AS arr,
                       t.trip AS trip, st.stop_sequence AS seq, s.stop AS stop
                FROM stop_times st JOIN plan_stop_ids s ON s.stop_id=st.stop_id JOIN plan_trip_ids t ON t.trip_id=st.trip_id)
            WHERE at IS NOT NULL ORDER BY cell, at, trip, seq;
    """)
    con.commit()


def _letters(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").casefold())


def _build_stop_letters(con: sqlite3.Connection) -> None:
    """Stops by name in letters and digits only, for BusTimetableService._stops_named."""
    con.execute("CREATE TABLE IF NOT EXISTS stop_letters(letters TEXT, stop_id TEXT, lat REAL, lon REAL, PRIMARY KEY(letters, stop_id)) WITHOUT ROWID")
    con.executemany("INSERT OR IGNORE INTO stop_letters VALUES(?,?,?,?)", (
        (letters, stop_id, lat, lon)
        for stop_id, name, lat, lon in con.execute("SELECT stop_id, name, lat, lon FROM stops WHERE lat IS NOT NULL").fetchall()
        if (letters := _letters(name))))


def _thin_shape(points: list[list[float]], limit: int = 1200) -> list[list[float]]:
    """Bound GTFS shape payloads while retaining endpoints and road bends."""
    if len(points) <= limit:
        return points
    stride = max(1, (len(points) - 2 + limit - 3) // (limit - 2))
    thinned = [points[0], *points[1:-1:stride], points[-1]]
    return thinned[:limit - 1] + [points[-1]] if len(thinned) > limit else thinned


class BusTimetableService:
    """Lazy regional BODS GTFS cache used by clicked bus stops.

    The live BODS feed is excellent for GPS but many operators do not publish a
    stop-specific ETA in SIRI-VM. BODS also publishes official timetable GTFS.
    The first click in a region starts a background download/index; after that,
    stop cards show the published times and match live GTFS-RT vehicles by trip_id.
    """

    def __init__(self, data_dir: Path, state, fetch_all: bool = False, background: bool = True) -> None:
        self.data_dir = data_dir / "bus_timetables"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # A download or build cut short by a restart never reaches its
        # clean-up: half a GB of South East sat on a full disk for days.
        # (Not from a build's own process: its download is one of these.)
        for pattern in ("*.download.zip", "*.building.sqlite", "*.building.sqlite-journal", "*.installing.sqlite",
                        ".sqlite-tmp/*.load.sqlite") if background else ():
            for leftover in self.data_dir.glob(pattern):
                leftover.unlink(missing_ok=True)
        self.state = state
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": USER_AGENT})
        self._lock = threading.RLock()
        self._building: set[str] = set()
        # Downloads may run side by side; indexing one takes hundreds of MB,
        # and two or three at once restarted the server. One at a time.
        self._index_slot = threading.Lock()
        self._no_room: dict[str, float] = {}
        self._indexing: set[str] = set()
        self._progress: dict[str, str] = {}
        self._journey_cache: dict[tuple[str, str, str, str], tuple[float, dict]] = {}
        self._labels: dict[tuple, dict | None] = {}
        self._ready_cache: dict[str, tuple[float, bool]] = {}
        self._matched_refs: dict[tuple, str] = {}
        # Upgrade previously downloaded regional databases without making the
        # first user click pay the CREATE INDEX cost. Fresh downloads already
        # receive these indexes inside _index_zip.
        # One region after another: building an index over millions of stop
        # times is heavy, and the server has one core for everything else too.
        # Every regional timetable already here, due a refresh or not: a
        # stale one is still what journeys are planned on until it is
        # replaced. A minute after start-up, so the live feeds settle first.
        self._index_errors: dict[str, str] = {}
        # Smallest first: converting a region to the slim layout frees room,
        # which the larger ones after it can use.
        regions = [database.stem for database in sorted(self.data_dir.glob("*.sqlite"), key=lambda path: path.stat().st_size)
                   if database.stem in REGION_URLS]
        if background and (regions or fetch_all):
            def build_all():
                time.sleep(60)
                for region in regions:
                    self._ensure_query_indexes(region)
                if fetch_all:
                    self.fetch_missing_regions()
            threading.Thread(target=build_all, name="bods-index", daemon=True).start()

    def _db(self, region: str) -> Path:
        return self.data_dir / f"{region}.sqlite"

    def index_status(self) -> dict[str, object]:
        """Which regional timetables have the journey planner's covering index yet (or why not)."""
        out: dict[str, object] = {}
        for database in sorted(self.data_dir.glob("*.sqlite")):
            if database.stem not in REGION_URLS:
                continue
            try:
                with connect(f"file:{database}?mode=ro", uri=True, timeout=2) as con:
                    names = {row[0] for row in con.execute("SELECT name FROM sqlite_master")}
                    out[database.stem] = "idx_stop_times_window" in names and "plan_calls" in names
            except sqlite3.Error:
                out[database.stem] = False
            if out[database.stem] is False:
                if database.stem in self._indexing:
                    out[database.stem] = "building"
                elif getattr(self, "_index_errors", {}).get(database.stem):
                    out[database.stem] = self._index_errors[database.stem]
        return out

    def _ensure_query_indexes(self, region: str) -> None:
        with self._lock:
            if region in self._indexing:
                return
            self._indexing.add(region)
        try:
            if self._needs_rebuild(region):
                self._rebuild(region)
                return
            with connect(self._db(region), timeout=120) as con:
                self._use_scratch(con)
                if not is_slim(con):
                    self._progress[region] = f"Making the {region.replace('_', ' ')} timetable smaller…"
                    with self._index_slot:
                        self._slim_region(con, region)
                indexes = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
                # The journey planner's covering index starts with stop_id, so
                # it serves every "calls at this stop" look-up too: the old
                # single-column index is only taking space (the data disk is
                # 10 GB and was full). Dropped first, so its pages are reused.
                compact = "idx_stop_times_stop" in indexes or "idx_stop_times_stop_dep" in indexes
                con.executescript("""
                    DROP INDEX IF EXISTS idx_stop_times_stop;
                    DROP INDEX IF EXISTS idx_stop_times_stop_dep;
                    CREATE INDEX IF NOT EXISTS idx_trips_route ON trips(route_id);
                    CREATE INDEX IF NOT EXISTS idx_routes_short_name ON routes(short_name);
                """)
                try:
                    con.execute(SLIM_WINDOW_INDEX_SQL)
                    con.execute("CREATE INDEX IF NOT EXISTS idx_trips_plan ON trips(trip_id, service_id, route_id, headsign)")
                except sqlite3.OperationalError:
                    # No room for it: never leave the region with no stop
                    # index at all; the old one fits in the space just freed.
                    con.execute("CREATE INDEX IF NOT EXISTS idx_stop_times_stop ON stop_times(stop_id)")
                    con.commit()
                    raise
                con.commit()
                if not con.execute("SELECT 1 FROM sqlite_master WHERE name='plan_calls'").fetchone():
                    self._progress[region] = f"Building {region.replace('_', ' ')} journey planner table…"
                    build_plan_tables(con)
                if compact:
                    # Give the dropped indexes' space back to the disk. VACUUM
                    # builds its copy in the temp directory (not the data
                    # disk); without a journal it needs no extra room here.
                    # The file is a cache of a download: if this is cut off,
                    # the region is simply downloaded again.
                    self._progress[region] = f"Compacting {region.replace('_', ' ')} timetable…"
                    con.execute("PRAGMA journal_mode=OFF")
                    con.execute("VACUUM")
        except sqlite3.Error as exc:
            # A stale/incomplete cache will be replaced by the normal atomic
            # regional refresh; it must not make the web process fail startup.
            self._index_errors[region] = f"{type(exc).__name__}: {exc}"
        finally:
            with self._lock:
                self._indexing.discard(region)

    def _slim_region(self, con: sqlite3.Connection, region: str) -> None:
        """Rewrite a first-layout region in the slim layout, in place.

        The stop times are copied out to a scratch file on the temp disk, the
        old table and its two indexes dropped, and the rows copied back in
        trip order into the space that freed: the data disk never needs room
        for a second copy, which matters with it nearly full. Shapes are
        compressed a few hundred at a time. VACUUM then hands the freed space
        back (it builds its copy in the temp folder). Without a journal: the
        file is a cache of a download, and one cut off part-way is fetched again.
        """
        scratch = self.scratch_dir() / f"{region}.slim.sqlite"
        scratch.unlink(missing_ok=True)
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("ATTACH DATABASE ? AS conv", (str(scratch),))
        try:
            con.execute("PRAGMA conv.journal_mode=OFF")
            con.execute("CREATE TABLE conv.stop_times AS SELECT stop_id, trip_id, arrival_time, departure_time, stop_sequence FROM main.stop_times")
            con.commit()
            con.executescript("""
                DROP INDEX IF EXISTS main.idx_stop_times_window;
                DROP INDEX IF EXISTS main.idx_stop_times_trip;
                DROP INDEX IF EXISTS main.idx_stop_times_stop;
                DROP INDEX IF EXISTS main.idx_stop_times_stop_dep;
                DROP TABLE main.stop_times;
            """)
            _copy_into_slim_stop_times(con, "conv.stop_times")
            con.commit()
        finally:
            con.execute("DETACH DATABASE conv")
            scratch.unlink(missing_ok=True)
        tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "shape_lines" in tables:
            last = ""
            while True:
                rows = con.execute("SELECT shape_id, points FROM shape_lines WHERE shape_id > ? ORDER BY shape_id LIMIT 200", (last,)).fetchall()
                if not rows:
                    break
                con.executemany("UPDATE shape_lines SET points=? WHERE shape_id=?",
                                [(_compress_flat(_flat_shape(points)), shape_id) for shape_id, points in rows
                                 if points and points[:4] != SHAPE_MAGIC and len(_flat_shape(points)) >= 2])
                con.commit()
                last = rows[-1][0]
        con.execute("VACUUM")

    def scratch_dir(self) -> Path:
        """Where SQLite sorts (building an index) and copies (VACUUM): the folder with the most room.

        Both need about as much space as the index or file, and the system
        temp folder on the server is small; the data disk often has more.
        """
        best, room = Path(tempfile.gettempdir()), -1
        for folder in (Path(tempfile.gettempdir()), self.data_dir / ".sqlite-tmp"):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(folder).free
            except OSError:
                continue
            if free > room:
                best, room = folder, free
        return best

    def _use_scratch(self, con: sqlite3.Connection) -> None:
        try:
            con.execute("PRAGMA temp_store=FILE")
            folder = str(self.scratch_dir()).replace("'", "''")
            con.execute(f"PRAGMA temp_store_directory='{folder}'")
        except sqlite3.Error:
            pass                    # a build without the (old) pragma keeps the default folder

    def _needs_rebuild(self, region: str) -> bool:
        """An old-format region (route shapes a row per point), or one with a lot of dead space."""
        try:
            with connect(self._db(region)) as con:
                tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "shapes" in tables:
                    return True
                free = con.execute("PRAGMA freelist_count").fetchone()[0] * con.execute("PRAGMA page_size").fetchone()[0]
                return free > REBUILD_FREE_BYTES
        except sqlite3.Error:
            return False

    def _rebuild(self, region: str) -> None:
        """Download and build a region again, the old file deleted first so the new one has room.

        Its buses are missing from journeys for the few minutes this takes
        (the planner says the area is still loading).
        """
        with self._lock:
            if region in self._building:
                return
            self._building.add(region)
        self._progress[region] = f"Rebuilding {region.replace('_', ' ')} timetable to save space…"
        db = self._db(region)
        for path in (db, db.with_name(db.name + "-journal"), db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
            path.unlink(missing_ok=True)
        self._ready_cache.pop(region, None)
        self._build_region(region)
        if not db.exists():
            self._index_errors[region] = f"Rebuild failed: {self._progress.get(region, 'download did not finish')}"

    ROUTE_NAMES_REFRESH_SECONDS = 3600
    road_shape = None          # set by the app: [[lat, lon] stops] -> road line (RoadShapes.shape)
    # Set by the app when Render Workflows is configured (remote_builds.RemoteBusBuilds):
    # region, status -> True once the region was built elsewhere and installed here.
    remote_build = None
    # Set by the app: index new timetables in a process of their own (bus_build.py).
    build_apart = False
    _route_names: tuple[float, dict[str, str]] | None = None

    def install_built(self, region: str, built: Path) -> None:
        """Put a region file built elsewhere (bus_workflow.py) in place of the old one.

        The old file goes first: the data disk has no room for both London
        files at once (3.5 GB each). Its buses are missing from journeys only
        for the few seconds of the copy.
        """
        if region not in REGION_URLS:
            raise ValueError(f"unknown region {region!r}")
        db = self._db(region)
        with self._lock:
            for path in (db, db.with_name(db.name + "-journal"), db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
                path.unlink(missing_ok=True)
            self._ready_cache.pop(region, None)
            staging = db.with_name(f"{region}.installing.sqlite")
            shutil.move(str(built), staging)       # across disks this is a copy
            os.replace(staging, db)
            self._ready_cache.pop(region, None)
            self._index_errors.pop(region, None)
            self._no_room.pop(region, None)
        self._forget(region)
        self._status(region, f"BODS timetable ready • {region.replace('_', ' ')} • built off-server", mode="ready", connected=True)

    def _forget(self, region: str) -> None:
        """Let go of answers read from the timetable just replaced."""
        self._ready_cache.pop(region, None)
        self._labels.clear()
        self._route_names = None

    def route_name(self, route_id) -> str | None:
        """The route number people know ("X6") for a GTFS route id ("46243"), from every region held.

        The live API gives only the route id; looking each bus's trip up
        filled names in slowly after a restart, so buses showed as "46243".
        """
        held = self._route_names
        if held is None or time.monotonic() - held[0] > self.ROUTE_NAMES_REFRESH_SECONDS:
            names: dict[str, str] = {}
            for region in FETCH_ORDER:
                db = self._db(region)
                if not db.exists():
                    continue
                try:
                    with connect(f"file:{db}?mode=ro", uri=True, timeout=5) as con:
                        for route_id, short in con.execute("SELECT route_id, short_name FROM routes"):
                            if route_id and short:
                                names[str(route_id)] = str(short).strip()
                except sqlite3.Error:
                    continue
            held = (time.monotonic(), names)
            self._route_names = held
        return held[1].get(str(route_id or "").strip()) or None

    def ready(self, region: str) -> bool:
        db = self._db(region)
        if not db.exists():
            return False
        # One row is enough to know the timetable is there. COUNT(*) read
        # every one of millions of rows, several times per bus opened.
        try:
            stamp = db.stat().st_mtime
        except OSError:
            return False
        known = self._ready_cache.get(region)
        if known and known[0] == stamp:
            return known[1]
        try:
            with connect(db) as con:
                ready = con.execute("SELECT 1 FROM stop_times LIMIT 1").fetchone() is not None
        except sqlite3.Error:
            return False
        self._ready_cache[region] = (stamp, ready)
        return ready

    def ages_hours(self) -> dict[str, float]:
        """How old each region's timetable is on this server, in hours."""
        out: dict[str, float] = {}
        for region in REGION_URLS:
            try:
                out[region] = round((time.time() - self._db(region).stat().st_mtime) / 3600, 1)
            except OSError:
                continue
        return out

    def build_status(self) -> dict[str, str]:
        """What each region being fetched or built is doing, and why the last attempt failed."""
        out = {region: str(error) for region, error in self._index_errors.items()}
        for region in sorted(self._building):
            out[region] = self._progress.get(region) or "building"
        return out

    def needs_refresh(self, region: str) -> bool:
        db = self._db(region)
        if not db.exists():
            return True
        try:
            with connect(db) as con:
                tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "trips" in tables:
                    trip_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(trips)")}
                    if "shape_id" not in trip_columns:
                        return True
            built = db.stat().st_mtime
            if max(0.0, datetime.now().timestamp() - built) >= BODS_CACHE_MAX_AGE_SECONDS:
                return True
            # Built from an earlier day's files than this morning's: refreshed
            # once a day, not every day and a half. Arriva Midlands' Hinckley
            # routes changed overnight on 19 December 2026 and the server kept
            # matching buses against the day before's timetable until evening.
            now = datetime.now(tz=london_tz())
            published = now.replace(hour=BODS_DAILY_READY[0], minute=BODS_DAILY_READY[1], second=0, microsecond=0)
            return now >= published and built < published.timestamp()
        except (OSError, sqlite3.Error):
            return True

    def fetch_missing_regions(self) -> list[str]:
        """Fetch every region not on the server yet, one after another.

        Until now a region was fetched only when someone first used a stop
        there, so most of the country had no bus times. Smaller regions
        first, so the most of it is covered if the disk runs short; each
        still needs BUILD_FREE_BYTES free, as ever.
        """
        fetched = []
        for region in FETCH_ORDER:
            if self.ready(region):
                continue
            try:
                free = shutil.disk_usage(self.data_dir).free
            except OSError:
                break
            if free < BUILD_FREE_BYTES:
                self._no_room[region] = time.monotonic()
                self._progress[region] = (f"Bus times for {region.replace('_', ' ')} are not on this server: "
                                          f"not enough disk space to fetch them ({free / 1e9:.1f} GB free).")
                continue
            with self._lock:
                if region in self._building:
                    continue
                self._building.add(region)
            self._build_region(region)          # clears _building when done
            if self.ready(region):
                self._ensure_query_indexes(region)
                fetched.append(region)
        return fetched

    def no_room(self, region: str) -> bool:
        """True when the region was not fetched lately for want of disk space."""
        since = self._no_room.get(region)
        return since is not None and time.monotonic() - since < NO_ROOM_RECHECK_SECONDS

    def ensure_region(self, region: str) -> None:
        if region not in REGION_URLS or (self.ready(region) and not self.needs_refresh(region)):
            return
        with self._lock:
            # Being converted or indexed: its table is briefly away, which
            # must not look like a missing region and start a download.
            if region in self._building or region in self._indexing:
                return
            # A refresh waits while another region builds: every region comes
            # due at the same time each morning, and the old file serves meanwhile.
            if self._building and self.ready(region):
                return
            if self.no_room(region):
                return
            try:
                free = shutil.disk_usage(self.data_dir).free
            except OSError:
                free = BUILD_FREE_BYTES
            old = self._db(region).stat().st_size if self.ready(region) and self._db(region).exists() else 0
            need = max(BUILD_FREE_BYTES, int(old * 1.05) + REBUILD_MARGIN_BYTES if old else 0)
            if free < need:
                self._no_room[region] = time.monotonic()
                name = region.replace('_', ' ')
                if old:
                    note = (f"Bus times for {name} cannot be refreshed on this server: a new copy needs about "
                            f"{need / 1e9:.1f} GB and {free / 1e9:.1f} GB is free. The current copy is used meanwhile.")
                    self._index_errors[region] = note[:200]
                else:
                    note = (f"Bus times for {name} are not on this server: "
                            f"not enough disk space to fetch them ({free / 1e9:.1f} GB free).")
                self._progress[region] = note
                return
            self._no_room.pop(region, None)
            self._building.add(region)
        threading.Thread(target=self._build_region, args=(region,), name=f"bods-gtfs-{region}", daemon=True).start()

    def _status(self, region: str, message: str, *, mode: str = "sync", connected: bool = False) -> None:
        self._progress[region] = message
        self.state.set_source(SourceStatus(
            name="bods_timetable", enabled=True, connected=connected, mode=mode,
            message=message, last_message_at=datetime.now(tz=london_tz()),
        ))

    def _build_region(self, region: str) -> None:
        # Nobody waits on a rebuild (the old file serves until it is swapped),
        # yet its CSV parsing and compression took a fifth of the one core
        # while it ran. Always on a background thread (bods-index, bods-gtfs-*).
        from .cpu_profile import lower_this_thread
        lower_this_thread()
        tmp_zip = self.data_dir / f"{region}.download.zip"
        tmp_db = self.data_dir / f"{region}.building.sqlite"
        try:
            if self.remote_build is not None:
                try:
                    if self.remote_build(region, lambda message: self._status(region, message)):
                        return
                except Exception as exc:          # never worse than building here
                    self._index_errors[region] = f"Off-server build failed: {type(exc).__name__}"
            self._status(region, f"BODS timetable • downloading {region.replace('_',' ')} GTFS…")
            with self._session.get(REGION_URLS[region], stream=True, timeout=(20, 300)) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                got = 0
                with tmp_zip.open("wb") as f:
                    for chunk in r.iter_content(1024*1024):
                        if not chunk:
                            continue
                        f.write(chunk)
                        got += len(chunk)
                        if got and got % (10*1024*1024) < len(chunk):
                            if total:
                                self._status(region, f"BODS timetable • {region.replace('_',' ')} {got/1048576:.0f}/{total/1048576:.0f} MB")
                            else:
                                self._status(region, f"BODS timetable • {region.replace('_',' ')} {got/1048576:.0f} MB")
            with self._index_slot:
                if self.build_apart:
                    finished = index_apart(region, tmp_zip, tmp_db, lambda message: self._status(region, message))
                    self._status(region, finished, mode="ready", connected=True)
                else:
                    self._index_zip(region, tmp_zip, tmp_db)
            self._index_errors.pop(region, None)
            self._forget(region)
        except Exception as exc:
            self._status(region, f"BODS timetable error ({region.replace('_',' ')}): {type(exc).__name__}: {exc}", mode="error", connected=False)
            self._index_errors[region] = f"Build failed: {type(exc).__name__}: {exc}"[:200]
        finally:
            with self._lock:
                self._building.discard(region)
            tmp_db.unlink(missing_ok=True)
            tmp_zip.unlink(missing_ok=True)

    def _index_zip(self, region: str, zip_path: Path, tmp_db: Path | None = None) -> int:
        tmp_db = tmp_db or self.data_dir / f"{region}.building.sqlite"
        self._status(region, f"BODS timetable • indexing {region.replace('_',' ')}…")
        tmp_db.unlink(missing_ok=True)
        con = connect(tmp_db)
        load_path = self.scratch_dir() / f"{region}.load.sqlite"
        try:
            # Indexes over millions of stop times are sorted on disk (in the
            # folder with most room), not in memory.
            self._use_scratch(con)
            con.executescript("""
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
                CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
                CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
                CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT,shape_id TEXT);
                CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
                CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
                CREATE TABLE shape_lines(shape_id TEXT PRIMARY KEY,points BLOB) WITHOUT ROWID;
                CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
            """)
            with zipfile.ZipFile(zip_path) as zf:
                names = set(zf.namelist())
                required = {"stops.txt","routes.txt","trips.txt","stop_times.txt"}
                if not required.issubset(names):
                    raise RuntimeError(f"GTFS bundle is missing {sorted(required-names)}")
                con.executemany("INSERT OR REPLACE INTO stops VALUES(?,?,?,?,?)", (
                    (r.get("stop_id"), r.get("stop_code"), r.get("stop_name"), float(r.get("stop_lat") or 0), float(r.get("stop_lon") or 0))
                    for r in _read_csv(zf,"stops.txt") if r.get("stop_id")
                ))
                if "agency.txt" in names:
                    con.executemany("INSERT OR REPLACE INTO agencies VALUES(?,?)", (
                        (r.get("agency_id"),r.get("agency_name")) for r in _read_csv(zf,"agency.txt") if r.get("agency_id")
                    ))
                con.executemany("INSERT OR REPLACE INTO routes VALUES(?,?,?,?)", (
                    (r.get("route_id"),r.get("agency_id"),r.get("route_short_name"),r.get("route_long_name"))
                    for r in _read_csv(zf,"routes.txt") if r.get("route_id")
                ))
                con.executemany("INSERT OR REPLACE INTO trips VALUES(?,?,?,?,?,?)", (
                    (r.get("trip_id"),r.get("route_id"),r.get("service_id"),r.get("trip_headsign"),r.get("direction_id"),r.get("shape_id"))
                    for r in _read_csv(zf,"trips.txt") if r.get("trip_id")
                ))
                if "shapes.txt" in names:
                    def shape_rows():
                        for r in _read_csv(zf,"shapes.txt"):
                            if not r.get("shape_id"):
                                continue
                            try:
                                yield (r.get("shape_id"),int(r.get("shape_pt_sequence") or 0),float(r.get("shape_pt_lat") or 0),float(r.get("shape_pt_lon") or 0))
                            except (TypeError, ValueError):
                                continue
                    _write_shapes(con, shape_rows())
                if "calendar.txt" in names:
                    con.executemany("INSERT OR REPLACE INTO calendar VALUES(?,?,?,?,?,?,?,?,?,?)", (
                        (r.get("service_id"),int(r.get("monday") or 0),int(r.get("tuesday") or 0),int(r.get("wednesday") or 0),int(r.get("thursday") or 0),int(r.get("friday") or 0),int(r.get("saturday") or 0),int(r.get("sunday") or 0),r.get("start_date"),r.get("end_date"))
                        for r in _read_csv(zf,"calendar.txt") if r.get("service_id")
                    ))
                if "calendar_dates.txt" in names:
                    con.executemany("INSERT INTO calendar_dates VALUES(?,?,?)", (
                        (r.get("service_id"),r.get("date"),int(r.get("exception_type") or 0))
                        for r in _read_csv(zf,"calendar_dates.txt") if r.get("service_id")
                    ))
                # Stop calls arrive in file order; they are gathered in a
                # scratch file (temp disk) and copied in by trip below.
                load_path.unlink(missing_ok=True)
                con.execute("ATTACH DATABASE ? AS load", (str(load_path),))
                con.execute("PRAGMA load.journal_mode=OFF")
                con.execute("CREATE TABLE load.stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER)")
                batch=[]
                count=0
                for r in _read_csv(zf,"stop_times.txt"):
                    if not r.get("stop_id") or not r.get("trip_id"):
                        continue
                    batch.append((r.get("stop_id"),r.get("trip_id"),r.get("arrival_time"),r.get("departure_time"),int(r.get("stop_sequence") or 0)))
                    count += 1
                    if len(batch)>=20000:
                        con.executemany("INSERT INTO load.stop_times VALUES(?,?,?,?,?)",batch)
                        batch.clear()
                        if count % 200000 < 20000:
                            self._status(region, f"BODS timetable • indexing {region.replace('_',' ')} • {count:,} stop calls")
                if batch:
                    con.executemany("INSERT INTO load.stop_times VALUES(?,?,?,?,?)",batch)
                con.commit()
                _copy_into_slim_stop_times(con, "load.stop_times")
                con.commit()
                con.execute("DETACH DATABASE load")
                load_path.unlink(missing_ok=True)
            con.executescript("""
                CREATE INDEX idx_stops_code ON stops(stop_code);
                CREATE INDEX idx_stops_latlon ON stops(lat,lon);
                CREATE INDEX idx_trips_plan ON trips(trip_id, service_id, route_id, headsign);
                CREATE INDEX idx_trips_service ON trips(service_id);
                CREATE INDEX idx_trips_route ON trips(route_id);
                CREATE INDEX idx_trips_shape ON trips(shape_id);
                CREATE INDEX idx_routes_short_name ON routes(short_name);
                CREATE INDEX idx_calendar_dates ON calendar_dates(date,service_id);
            """)
            build_plan_tables(con)
            _build_stop_letters(con)
            con.execute("INSERT OR REPLACE INTO meta VALUES('built_at',?)",(datetime.now(tz=london_tz()).isoformat(),))
            con.commit()
            con.execute("VACUUM")          # pack the pages left by building: its copy goes in the temp folder
        finally:
            con.close()
            load_path.unlink(missing_ok=True)
        os.replace(tmp_db,self._db(region))
        self._status(region, f"BODS timetable ready • {region.replace('_',' ')} • {count:,} stop calls", mode="ready", connected=True)
        return count

    def live_progress(self, region: str, trip_id: str, stop_sequence: int, lat: float, lon: float,
                      due_at: datetime, now: datetime | None = None) -> dict | None:
        """Where a live bus is on its trip, and so when it will reach the stop at ``stop_sequence``.

        The trip's stop nearest the bus, up to this one, is where it is now;
        the timetable time there against the clock says how late it runs, and
        that lateness carried on gives the minutes until it reaches this stop.
        None when it cannot be told (no position, a stop far off the route).
        """
        if not trip_id or lat is None or lon is None or not self.ready(region):
            return None
        now = now or datetime.now(tz=london_tz())
        try:
            with connect(self._db(region)) as con:
                rows = con.execute(
                    """SELECT st.stop_sequence, st.departure_time, st.arrival_time, s.name, s.lat, s.lon
                       FROM stop_times st CROSS JOIN stops s ON s.stop_id=st.stop_id
                       WHERE st.trip_id=? AND st.stop_sequence<=? ORDER BY st.stop_sequence""",
                    (trip_id, stop_sequence)).fetchall()
        except sqlite3.Error:
            return None
        if not rows or rows[-1][0] != stop_sequence:
            return None
        here_minutes = _gtfs_minutes(rows[-1][1] or rows[-1][2])
        best = min(rows, key=lambda r: _distance_km(float(lat), float(lon), float(r[4] or 0), float(r[5] or 0)))
        km = _distance_km(float(lat), float(lon), float(best[4] or 0), float(best[5] or 0))
        at_minutes = _gtfs_minutes(best[1] or best[2])
        if km > 1.5 or here_minutes is None or at_minutes is None:
            return None
        scheduled_there = due_at - timedelta(minutes=here_minutes - at_minutes)
        late = round((now - scheduled_there).total_seconds() / 60)
        late = max(-10, min(90, late))
        expected = due_at + timedelta(minutes=max(0, late))
        minutes = max(0, round((expected - now).total_seconds() / 60))
        at_this_stop = best[0] == stop_sequence and km <= 0.15
        return {"now_at": None if at_this_stop else (best[3] or None), "at_stop": at_this_stop,
                "late_minutes": late, "live_minutes": 0 if at_this_stop else minutes}

    def _find_stop_ids(self, con: sqlite3.Connection, place: dict) -> list[str]:
        refs=[str(place.get(k) or "").strip() for k in ("atco_code","naptan_code")]
        refs=[x for x in refs if x]
        out=[]
        for ref in refs:
            rows=con.execute("SELECT stop_id FROM stops WHERE stop_id=? OR stop_code=? LIMIT 8",(ref,ref)).fetchall()
            out.extend(str(r[0]) for r in rows)
        if out:
            return list(dict.fromkeys(out))
        try:
            lat,lon=float(place["lat"]),float(place["lon"])
        except Exception:
            return []
        candidates=con.execute(
            "SELECT stop_id,lat,lon FROM stops WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? LIMIT 200",
            (lat-.01,lat+.01,lon-.015,lon+.015),
        ).fetchall()
        ranked=sorted(((_distance_km(lat,lon,float(r[1]),float(r[2])), str(r[0])) for r in candidates), key=lambda x:x[0])
        return [sid for km,sid in ranked[:4] if km<=0.35]

    def board_for_stop(self, place: dict, limit: int = 12) -> dict:
        lat,lon=float(place["lat"]),float(place["lon"])
        region=region_for(lat,lon)
        if not self.ready(region):
            self.ensure_region(region)
            progress=self._progress.get(region) or f"BODS timetable for {region.replace('_',' ')} is preparing."
            return {"mode":"timetable_sync","source":"DfT BODS GTFS timetable","rows":[],"region":region,"note":progress,"retry_seconds":5}
        refreshing = self.needs_refresh(region)
        if refreshing:
            # Keep the last complete timetable serving while its atomic
            # replacement downloads and indexes in the background.
            self.ensure_region(region)
        db=self._db(region)
        now=datetime.now(tz=london_tz())
        rows=[]
        clock0=time.monotonic(); parts={}
        def lap(name):
            nonlocal clock0
            parts[name]=round((time.monotonic()-clock0)*1000); clock0=time.monotonic()
        with connect(db) as con:
            con.row_factory=sqlite3.Row
            stop_ids=self._find_stop_ids(con,place)
            lap("stop_ms")
            if not stop_ids:
                return {"mode":"no_timetable_stop","source":"DfT BODS GTFS timetable","rows":[],"region":region,"note":"This stop isn't in the published bus timetable, so only buses that say they are heading here can be shown."}
            # Only what the stop index holds (stop, time, trip, stop number):
            # reading the table for each of a city stop's ~4,000 calls was a
            # random disk read each, 20 seconds. Trips are looked up only for
            # the few departures in the next four hours.
            q_stop=','.join('?' for _ in stop_ids)
            calls=con.execute(f"""SELECT stop_id,trip_id,departure_time,stop_sequence FROM stop_times
                                  WHERE stop_id IN ({q_stop})""", stop_ids).fetchall()
            lap("calls_ms"); parts["calls"]=len(calls)
            candidates=[]
            for service_date in (now.date()-timedelta(days=1), now.date()):
                midnight=datetime.combine(service_date, datetime.min.time(), tzinfo=london_tz())
                for r in calls:
                    mins=_gtfs_minutes(r['departure_time'])
                    if mins is None:
                        continue
                    due=midnight+timedelta(minutes=mins)
                    delta=(due-now).total_seconds()/60
                    if -2 <= delta <= 240:
                        candidates.append((service_date, due, delta, r))
            trips={}
            wanted=sorted({c[3]['trip_id'] for c in candidates})
            for start_at in range(0,len(wanted),500):
                chunk=wanted[start_at:start_at+500]
                for t in con.execute(f"SELECT trip_id,service_id,route_id,headsign FROM trips WHERE trip_id IN ({','.join('?' for _ in chunk)})",chunk):
                    trips[t['trip_id']]=t
            lap("trips_ms"); parts["candidates"]=len(candidates)
            active_by_day={}
            route_info={}
            for service_date, due, delta, r in candidates:
                trip=trips.get(r['trip_id'])
                if trip is None:
                    continue
                if service_date not in active_by_day:
                    active_by_day[service_date]=_service_ids(con,service_date)
                    lap(f"services_{service_date.day}_ms")
                if trip['service_id'] not in active_by_day[service_date]:
                    continue
                last_seq=con.execute("SELECT MAX(stop_sequence) FROM stop_times WHERE trip_id=?",(r['trip_id'],)).fetchone()[0]
                if last_seq is not None and r['stop_sequence']==last_seq:
                    continue        # it ends here: nothing to catch
                if trip['route_id'] not in route_info:
                    route_info[trip['route_id']]=con.execute(
                        """SELECT r.short_name,r.long_name,a.name AS agency_name FROM routes r
                           LEFT JOIN agencies a ON a.agency_id=r.agency_id WHERE r.route_id=?""",(trip['route_id'],)).fetchone()
                info=route_info[trip['route_id']]
                short_name,long_name,agency=(info['short_name'],info['long_name'],info['agency_name']) if info else (None,None,None)
                rows.append({
                    "scheduled":due.isoformat(),"clock":due.strftime("%H:%M"),"minutes":max(0,int(delta)),
                    "route":short_name or trip['route_id'],"route_long_name":long_name,
                    "destination":clean_headsign(trip['headsign']),"via":route_via(long_name),
                    "operator":agency,"trip_id":r['trip_id'],
                    "stop_id":r['stop_id'],"status":"Scheduled",
                    "stop_sequence":r['stop_sequence'],"region":region,
                })
        lap("window_ms")
        rows.sort(key=lambda x:x['scheduled'])
        # Where each bus finishes, with its position for the town: the
        # headsign when it says where (not this stop), else the last stop.
        here = str(place.get("name") or "").casefold()
        with connect(db) as con:
            for row in rows[: limit * 3]:
                last = con.execute(
                    """SELECT s.name, s.lat, s.lon FROM stop_times x JOIN stops s ON s.stop_id=x.stop_id
                       WHERE x.trip_id=? ORDER BY x.stop_sequence DESC LIMIT 1""", (row["trip_id"],)).fetchone()
                if last:
                    if not row["destination"] or row["destination"].casefold() == here:
                        row["destination"] = clean_headsign(last[0])
                    row["end_lat"], row["end_lon"] = last[1], last[2]
        lap("ends_ms")
        dedup=[]
        seen=set()
        for row in rows:
            key=(row['trip_id'],row['stop_id'],row['scheduled'])
            if key in seen:
                continue
            seen.add(key)
            dedup.append(row)
        return {
            "mode":"published_timetable","source":"DfT BODS GTFS timetable","rows":dedup[:limit],"region":region,"parts":parts,
            # Shown under the board: only something the rider can use.
            "note":"Newer times for this area are loading." if refreshing else None,
        }

    def trip_label(self, vehicle) -> dict | None:
        """Route number, destination and "via" for a live bus from its exact timetable trip.

        GTFS-RT buses carry only ids (route "17345", trip "VJ..."): this gives
        the map "4 · Leicester via Blaby". Cached per trip, including misses;
        only regions already downloaded are read.
        """
        trip_id = str(getattr(vehicle, "journey_ref", None) or "").strip()
        try:
            region = region_for(float(vehicle.lat), float(vehicle.lon))
        except (TypeError, ValueError, AttributeError):
            return None
        if not trip_id:
            return None
        key = ("label", region, trip_id)
        cached = self._labels.get(key, False)
        if cached is not False:
            return cached
        regions = [r for r in regions_near(float(vehicle.lat), float(vehicle.lon)) if self.ready(r)]
        if not regions:
            return None
        label = None
        for where in regions:
            label = self._trip_label_in(where, trip_id)
            if label:
                break
        if len(self._labels) > 60000:
            self._labels.clear()
        self._labels[key] = label
        return label

    def _trip_label_in(self, region: str, trip_id: str) -> dict | None:
        label = None
        try:
            with connect(self._db(region), timeout=5) as con:
                row = con.execute(
                    """SELECT r.short_name, r.long_name, t.headsign, a.name FROM trips t
                       LEFT JOIN routes r ON r.route_id=t.route_id LEFT JOIN agencies a ON a.agency_id=r.agency_id
                       WHERE t.trip_id=? LIMIT 1""", (trip_id,)).fetchone()
                if row is not None:
                    last = con.execute(
                        """SELECT s.name FROM stop_times st JOIN stops s ON s.stop_id=st.stop_id
                           WHERE st.trip_id=? ORDER BY st.stop_sequence DESC LIMIT 1""", (trip_id,)).fetchone()
                    label = {"route": (row[0] or "").strip() or None,
                             "destination": (row[2] or "").strip() or (last[0] if last else None),
                             "via": route_via(row[1]), "operator": (row[3] or "").strip() or None}
        except sqlite3.Error:
            return None
        return label

    def _stops_named(self, region: str, letters: str) -> list[tuple[float, float, str]]:
        """The region's stops of this name (letters and digits only), or, with
        none and a name long enough to go by, those whose names begin with it."""
        read = "SELECT lat, lon, stop_id FROM stop_letters WHERE letters"
        db = self._db(region)
        try:
            with connect(db, timeout=5) as con:
                if not con.execute("SELECT 1 FROM sqlite_master WHERE name='stop_letters'").fetchone():
                    # A file built before this table was. Its date is how old
                    # the timetable is taken to be, so it is put back.
                    stamp = db.stat()
                    con.execute("BEGIN IMMEDIATE")
                    _build_stop_letters(con)
                    con.commit()
                    os.utime(db, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                found = con.execute(f"{read}=?", (letters,)).fetchall()
                if not found and len(letters) >= 6:
                    found = con.execute(f"{read}>=? AND letters<? LIMIT 40", (letters, letters + "\x7f")).fetchall()
                return found
        except (OSError, sqlite3.Error):
            return []

    def stop_position(self, vehicle, stop_name: str | None) -> tuple[float, float] | None:
        """Where a stop named in a live feed is, on that bus's route ("Bus Station" on route 7).

        Feeds name the destination without coordinates; this finds the stop of
        that name served by the route in the bus's own region. Cached, misses too.
        """
        name, route = str(stop_name or "").strip(), str(getattr(vehicle, "route", "") or "").strip()
        try:
            region = region_for(float(vehicle.lat), float(vehicle.lon))
        except (TypeError, ValueError, AttributeError):
            return None
        if not name or not route:
            return None
        key = ("stop", region, route.upper(), name.casefold())
        cached = self._labels.get(key, False)
        if cached is not False:
            return cached
        # The bus's own region first; one near a boundary (Nuneaton) may be
        # timetabled in the next region, so the other downloaded ones after.
        regions = [region] + [r for r in REGION_URLS if r != region and self._db(r).exists()]
        regions = [r for r in regions if self.ready(r)]
        if not regions:
            return None
        # Feeds and timetables spell stops differently ("Co operative Store" and
        # "Co-operative Store"): compare letters and digits only (the
        # timetable's stop_letters table), nearest the bus within 40 km.
        wanted = _letters(name)
        bus_lat, bus_lon = float(vehicle.lat), float(vehicle.lon)
        found = None
        for where in regions:
            near = sorted((p for p in self._stops_named(where, wanted) if _distance_km(bus_lat, bus_lon, p[0], p[1]) <= 40),
                          key=lambda p: _distance_km(bus_lat, bus_lon, p[0], p[1]))[:6]
            if not near:
                continue
            # The nearest one this route actually calls at (many towns have a "Bus Station").
            try:
                with connect(self._db(where), timeout=5) as con:
                    for lat, lon, stop_id in near:
                        if con.execute(
                                """SELECT 1 FROM stop_times st JOIN trips t ON t.trip_id=st.trip_id
                                   JOIN routes r ON r.route_id=t.route_id
                                   WHERE st.stop_id=? AND r.short_name IN (?, ?) LIMIT 1""",
                                (stop_id, route, route.upper())).fetchone():
                            found = (lat, lon)
                            break
            except sqlite3.Error:
                continue
            if found:
                break
        self._labels[key] = found
        return found

    def trip_ends(self, vehicle) -> dict | None:
        """Where a live bus's journey starts and finishes, from its exact timetable trip.

        Cheap (two indexed look-ups, cached): used to label search results.
        Never downloads a region.
        """
        trip_id = str(getattr(vehicle, "journey_ref", None) or "").strip()
        try:
            region = region_for(float(vehicle.lat), float(vehicle.lon))
        except (TypeError, ValueError, AttributeError):
            return None
        if not trip_id or not self.ready(region):
            return None
        key = ("ends", region, trip_id)
        with self._lock:
            cached = self._journey_cache.get(key)
            if cached and datetime.now().timestamp() - cached[0] < 3600:
                return cached[1]
        ends = None
        try:
            with connect(self._db(region)) as con:
                trip = con.execute("SELECT headsign FROM trips WHERE trip_id=? LIMIT 1", (trip_id,)).fetchone()
                if trip is not None:
                    rows = con.execute(
                        """SELECT s.name, s.lat, s.lon FROM stop_times st LEFT JOIN stops s ON s.stop_id=st.stop_id
                           WHERE st.trip_id=? AND st.stop_sequence IN (
                             (SELECT MIN(stop_sequence) FROM stop_times WHERE trip_id=?),
                             (SELECT MAX(stop_sequence) FROM stop_times WHERE trip_id=?))
                           ORDER BY st.stop_sequence""", (trip_id, trip_id, trip_id)).fetchall()
                    if rows:
                        ends = {"origin": rows[0][0], "destination": stop_with_town(rows[-1][0], trip[0]),
                                "first": {"name": rows[0][0], "lat": rows[0][1], "lon": rows[0][2], "town": None},
                                "last": {"name": rows[-1][0], "lat": rows[-1][1], "lon": rows[-1][2], "town": trip[0]}}
        except sqlite3.Error:
            return None
        with self._lock:
            now = datetime.now().timestamp()
            _memory.bound_cache(self._journey_cache, JOURNEY_CACHE_MAX, 3600, now)
            self._journey_cache[key] = (now, ends)
        return ends

    def journey_for_vehicle(self, vehicle, limit: int = 12) -> dict:
        """The bus's journey from its own region's timetable, else a neighbouring one.

        Regions are coarse boxes: a bus near a boundary (Stagecoach's 56 at
        Nuneaton is in the West Midlands bundle, Nuneaton in the East Midlands
        box) is looked for in the regions around it before giving up.
        """
        try:
            lat, lon = float(vehicle.lat), float(vehicle.lon)
        except (TypeError, ValueError, AttributeError):
            return self._journey_in_region(vehicle, limit, None)
        first, fetched = None, False
        for region in regions_near(lat, lon):
            if first is not None and not self.ready(region):
                if not fetched:
                    self.ensure_region(region)   # the nearest other one, fetched for next time
                    fetched = True
                continue
            result = self._journey_in_region(vehicle, limit, region)
            if result.get("mode") == "matched_timetable":
                return result
            first = first or result
            if result.get("mode") == "timetable_sync":
                return result
        return first or self._journey_in_region(vehicle, limit, None)

    def _journey_in_region(self, vehicle, limit: int = 12, region: str | None = None) -> dict:
        """Return an honest timetable spine for one live BODS vehicle.

        BODS AVL identifies a GTFS trip on many vehicles but does not guarantee
        an ETA at every stop.  This method joins that trip to the official BODS
        timetable and marks the next reported stop; it never turns scheduled
        times into invented live predictions.
        """
        trip_id = str(getattr(vehicle, "journey_ref", None) or "").strip()
        if not trip_id:
            return {
                "mode": "identity_unavailable", "source": "DfT BODS",
                "stops": [], "note": "The bus operator has not linked this live vehicle to a published journey, so its next stop cannot be identified reliably.",
            }
        try:
            lat, lon = float(vehicle.lat), float(vehicle.lon)
        except (TypeError, ValueError, AttributeError):
            return {"mode": "location_unavailable", "source": "DfT BODS", "stops": []}
        region = region or region_for(lat, lon)
        cache_key = (
            region, trip_id, str(getattr(vehicle, "route", None) or "").strip(),
            str(getattr(vehicle, "destination", None) or "").strip(),
        )
        with self._lock:
            cached = self._journey_cache.get(cache_key)
            if cached and datetime.now().timestamp() - cached[0] < 30:
                return dict(cached[1])
        if not self.ready(region):
            self.ensure_region(region)
            return {
                "mode": "timetable_sync", "source": "DfT BODS GTFS timetable", "region": region,
                "stops": [], "retry_seconds": 5,
                "note": self._progress.get(region) or f"BODS timetable for {region.replace('_', ' ')} is preparing.",
            }
        if self.needs_refresh(region):
            self.ensure_region(region)

        now = datetime.now(tz=london_tz())
        match_method = "exact_trip"
        route_shape: list[list[float]] = []
        with connect(self._db(region)) as con:
            con.row_factory = sqlite3.Row
            trip_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(trips)")}
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            shape_select = "t.shape_id" if "shape_id" in trip_columns else "NULL AS shape_id"
            trip = con.execute(
                f"""SELECT t.trip_id,t.service_id,t.headsign,t.direction_id,t.route_id,{shape_select},
                          r.short_name,r.long_name,a.name AS agency_name
                   FROM trips t LEFT JOIN routes r ON r.route_id=t.route_id
                   LEFT JOIN agencies a ON a.agency_id=r.agency_id
                   WHERE t.trip_id=? LIMIT 1""",
                (trip_id,),
            ).fetchone()
            ref_key = (region, str(getattr(vehicle, "operator", "") or ""), str(getattr(vehicle, "route", "") or ""),
                       trip_id, now.date().isoformat())
            if trip is None and ref_key in self._matched_refs:
                # Matched before: the same live journey keeps the same timetable trip.
                trip = con.execute(
                    f"""SELECT t.trip_id,t.service_id,t.headsign,t.direction_id,t.route_id,{shape_select},
                              r.short_name,r.long_name,a.name AS agency_name
                       FROM trips t LEFT JOIN routes r ON r.route_id=t.route_id
                       LEFT JOIN agencies a ON a.agency_id=r.agency_id
                       WHERE t.trip_id=? LIMIT 1""",
                    (self._matched_refs[ref_key],),
                ).fetchone()
                match_method = "route_time_position"
            if trip is None:
                # SIRI publishers often use an operational journey reference
                # that is different from the BODS GTFS trip_id. Match within
                # the same official timetable by route, service day, time and
                # proximity instead of giving up or pretending the nearest bus
                # stop is necessarily next.
                route = str(getattr(vehicle, "route", None) or "").strip()
                destination = str(getattr(vehicle, "destination", None) or "").strip().casefold()
                live_origin = str(getattr(vehicle, "origin", None) or "").strip()
                # Only trips of this route that call within ~1.5 km of the bus:
                # stops by position (indexed), then their trips (indexed by stop).
                near_ids = [str(row[0]) for row in con.execute(
                    "SELECT stop_id FROM stops WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? LIMIT 400",
                    (lat - 0.0135, lat + 0.0135, lon - 0.022, lon + 0.022))] if route else []
                route_ids = [str(row[0]) for row in con.execute(
                    "SELECT route_id FROM routes WHERE short_name=? UNION SELECT route_id FROM routes WHERE route_id=?",
                    (route, route))] if route and near_ids else []
                # Which of the route's services run today or yesterday, before
                # any trips are read: a busy route has hundreds of journeys
                # near one place across its weekday, Saturday, Sunday and
                # school timetables, and a cap on them before this filter
                # could leave out every one running now.
                route_services = {str(row[0]) for row in con.execute(
                    f"SELECT DISTINCT service_id FROM trips WHERE route_id IN ({','.join('?' for _ in route_ids)})",
                    route_ids)} if route_ids else set()
                active_by_date = {
                    now.date() - timedelta(days=1): _service_ids_subset(con, now.date() - timedelta(days=1), route_services),
                    now.date(): _service_ids_subset(con, now.date(), route_services),
                }
                running = sorted(set().union(*active_by_date.values()))
                near_sql = f"""FROM stop_times st JOIN trips t ON t.trip_id=st.trip_id
                               JOIN routes r ON r.route_id=t.route_id
                               LEFT JOIN agencies a ON a.agency_id=r.agency_id
                               WHERE st.stop_id IN ({",".join("?" for _ in near_ids)})
                                 AND t.route_id IN ({",".join("?" for _ in route_ids)})"""
                candidates = con.execute(
                    f"""SELECT DISTINCT t.trip_id,t.service_id,t.headsign,t.direction_id,t.route_id,{shape_select},
                              r.short_name,r.long_name,a.name AS agency_name {near_sql}
                         AND t.service_id IN ({",".join("?" for _ in running)}) LIMIT 240""",
                    (*near_ids, *route_ids, *running),
                ).fetchall() if route_ids and running else []
                # The route's journeys here on any day: none today but some
                # on other days is a gap in the operator's published times.
                on_route = candidates or (con.execute(
                    f"SELECT DISTINCT a.name AS agency_name {near_sql} LIMIT 1",
                    (*near_ids, *route_ids),
                ).fetchall() if route_ids else [])
                stop_rows: dict[str, list[sqlite3.Row]] = {}
                if candidates:
                    ids = [str(row["trip_id"]) for row in candidates]
                    placeholders = ",".join("?" for _ in ids)
                    for row in con.execute(
                        f"""SELECT st.trip_id,st.arrival_time,st.departure_time,st.stop_sequence,
                                   s.stop_id,s.stop_code,s.name,s.lat,s.lon
                            FROM stop_times st LEFT JOIN stops s ON s.stop_id=st.stop_id
                            WHERE st.trip_id IN ({placeholders}) ORDER BY st.trip_id,st.stop_sequence""",
                        ids,
                    ).fetchall():
                        stop_rows.setdefault(str(row["trip_id"]), []).append(row)
                best: tuple[float, sqlite3.Row] | None = None
                for row in candidates:
                    raw = stop_rows.get(str(row["trip_id"]), [])
                    if not raw:
                        continue
                    spatial = min((_distance_km(lat, lon, float(s["lat"]), float(s["lon"])) for s in raw if s["lat"] is not None and s["lon"] is not None), default=999.0)
                    temporal = 999.0
                    for service_date, active in active_by_date.items():
                        if str(row["service_id"]) not in active:
                            continue
                        for stop in raw:
                            minutes = _gtfs_minutes(stop["departure_time"] or stop["arrival_time"])
                            if minutes is None:
                                continue
                            due = datetime.combine(service_date, datetime.min.time(), tzinfo=london_tz()) + timedelta(minutes=minutes)
                            temporal = min(temporal, abs((due-now).total_seconds())/60)
                    headsign = str(row["headsign"] or "").casefold()
                    # Which way the trip runs must agree with the feed: a coach
                    # from Stansted to Birmingham is not the Birmingham-Stansted
                    # trip passing the same road at a similar time.
                    first_name, last_name = str(raw[0]["name"] or ""), str(raw[-1]["name"] or "")
                    # The stops decide first; a headsign such as "Digbeth,
                    # Birmingham - Stansted Airport" names both ends.
                    to_last, to_first = same_place(destination, last_name), same_place(destination, first_name)
                    from_last = bool(live_origin) and same_place(live_origin, last_name)
                    from_first = bool(live_origin) and same_place(live_origin, first_name)
                    if (to_first and not to_last) or (from_last and not from_first):
                        continue
                    heading = to_last or (same_place(destination, headsign) and not to_first)
                    destination_penalty = 0 if not destination or heading else 12
                    score = spatial + temporal/12 + destination_penalty
                    # On the route: within 1.5 km of one of its stops (a Coventry
                    # "7" is not Hinckley's route 7 16 km away).
                    if spatial <= 1.5 and temporal <= 180 and (best is None or score < best[0]):
                        best = (score, row)
                if best is not None:
                    trip = best[1]
                    match_method = "route_time_position"
                    if len(self._matched_refs) > 50000:
                        self._matched_refs.clear()
                    self._matched_refs[ref_key] = str(trip["trip_id"])
                elif on_route and not any(str(row["service_id"]) in active_by_date[now.date()] for row in candidates):
                    # The route is in the timetable here, but with no journeys
                    # today (yesterday's count only past midnight, and did not
                    # match): the operator's published times have a gap. Arriva
                    # Midlands' Hinckley routes had none on Saturday 19 December
                    # 2026, between one timetable and the next. Say so, not
                    # "not linked to a timetabled journey yet".
                    operator = next((str(row["agency_name"]) for row in on_route if row["agency_name"]), "") or None
                    payload = {
                        "mode": "no_timetable_today", "source": "DfT BODS GTFS timetable", "region": region,
                        "stops": [], "route": route, "operator": operator,
                        "note": f"{operator or 'The operator'} has not published times for route {route} today, so its stops cannot be shown.",
                    }
                    with self._lock:
                        stamp = datetime.now().timestamp()
                        _memory.bound_cache(self._journey_cache, JOURNEY_CACHE_MAX, 3600, stamp)
                        self._journey_cache[cache_key] = (stamp, payload)
                    return payload
                else:
                    payload = {
                        "mode": "trip_not_in_cache", "source": "DfT BODS GTFS timetable", "region": region,
                        "stops": [], "note": "The operator has not supplied a journey identifier that matches the current regional timetable, so a next stop cannot be stated safely.",
                        # What the search found, for working out why from outside:
                        # stops near the bus, the route's ids, its journeys there, those running today.
                        "searched": {"stops_near": len(near_ids), "route_ids": len(route_ids),
                                     "journeys_near": bool(on_route), "running_today": len(candidates)},
                    }
                    with self._lock:
                        now = datetime.now().timestamp()
                        _memory.bound_cache(self._journey_cache, JOURNEY_CACHE_MAX, 3600, now)
                        self._journey_cache[cache_key] = (now, payload)
                    return payload
            raw_stops = con.execute(
                """SELECT st.stop_id,st.arrival_time,st.departure_time,st.stop_sequence,
                          s.stop_code,s.name,s.lat,s.lon
                   FROM stop_times st LEFT JOIN stops s ON s.stop_id=st.stop_id
                   WHERE st.trip_id=? ORDER BY st.stop_sequence""",
                (str(trip["trip_id"]),),
            ).fetchall()
            shape_id = str(trip["shape_id"] or "").strip()
            if shape_id and "shape_lines" in tables:
                row = con.execute("SELECT points FROM shape_lines WHERE shape_id=?", (shape_id,)).fetchone()
                route_shape = _thin_shape(_unpack_shape(row[0] if row else None))
            elif shape_id and "shapes" in tables:
                route_shape = _thin_shape([
                    [float(row[0]), float(row[1])]
                    for row in con.execute(
                        "SELECT lat,lon FROM shapes WHERE shape_id=? ORDER BY sequence",
                        (shape_id,),
                    ).fetchall()
                    if row[0] is not None and row[1] is not None
                ])

            candidates: list[tuple[float, date, list[dict]]] = []
            for service_date in (now.date() - timedelta(days=1), now.date()):
                if str(trip["service_id"]) not in _service_ids(con, service_date):
                    continue
                timeline: list[dict] = []
                for row in raw_stops:
                    minutes = _gtfs_minutes(row["departure_time"] or row["arrival_time"])
                    if minutes is None:
                        continue
                    due = datetime.combine(service_date, datetime.min.time(), tzinfo=london_tz()) + timedelta(minutes=minutes)
                    timeline.append({
                        "stop_id": row["stop_id"], "stop_code": row["stop_code"],
                        "name": row["name"] or row["stop_id"], "sequence": row["stop_sequence"],
                        "scheduled": due.isoformat(), "clock": due.strftime("%H:%M"),
                        "lat": row["lat"], "lon": row["lon"],
                    })
                if timeline:
                    distance = min(abs((datetime.fromisoformat(row["scheduled"]) - now).total_seconds()) for row in timeline)
                    candidates.append((distance, service_date, timeline))

        if not candidates:
            return {
                "mode": "service_not_running", "source": "DfT BODS GTFS timetable", "region": region,
                "stops": [], "note": "The matched timetable trip is not scheduled on the current service day.",
            }
        _, service_date, timeline = min(candidates, key=lambda item: item[0])
        reported_stop = str(getattr(vehicle, "next_location", None) or "").strip().casefold()
        next_index = None
        next_from_report = False
        if reported_stop:
            next_index = next((index for index, row in enumerate(timeline) if reported_stop in {
                str(row.get("stop_id") or "").casefold(), str(row.get("stop_code") or "").casefold()
            }), None)
            next_from_report = next_index is not None
        next_from_position = False
        if next_index is None:
            next_index = next((index for index, row in enumerate(timeline)
                               if datetime.fromisoformat(row["scheduled"]) >= now - timedelta(minutes=3)), len(timeline) - 1)
            # Where the bus actually is beats the clock: a late bus is still
            # short of the stop the timetable says it should be at.
            placed = next_stop_from_position(timeline, lat, lon, next_index)
            if placed is not None:
                next_index, next_from_position = placed, True
        # The whole journey: the app opens it at the stop before the bus and
        # keeps earlier stops behind a button. Very long trips are trimmed to
        # 20 stops before the bus and enough after it.
        start = max(0, next_index - 20)
        shown = timeline[start:next_index + max(12, min(60, int(limit)))]
        for index, row in enumerate(shown, start=start):
            row["state"] = "next" if index == next_index else ("passed" if index < next_index else "upcoming")
        first, last = timeline[0], timeline[-1]
        shape_source = "BODS GTFS shapes.txt"
        if not route_shape and self.road_shape is not None:
            # No published drawing: along the roads between its stops, not straight across fields.
            try:
                route_shape = _thin_shape(self.road_shape([[row["lat"], row["lon"]] for row in timeline]) or [])
            except Exception:
                route_shape = []
            shape_source = "Roads between its stops (OpenStreetMap)"
        # A few operator feeds publish a shape in the opposite direction to
        # the trip's stop sequence.  Keep the geometry aligned with the
        # matched journey; otherwise the live bus can appear to travel the
        # long way round or towards the wrong terminus.
        if (len(route_shape) >= 2 and len(timeline) >= 2 and
                all(timeline[i].get("lat") is not None and timeline[i].get("lon") is not None for i in (0, -1))):
            first_point = (float(timeline[0]["lat"]), float(timeline[0]["lon"]))
            last_point = (float(timeline[-1]["lat"]), float(timeline[-1]["lon"]))
            forward = _distance_km(route_shape[0][0], route_shape[0][1], first_point[0], first_point[1]) + _distance_km(route_shape[-1][0], route_shape[-1][1], last_point[0], last_point[1])
            reverse = _distance_km(route_shape[0][0], route_shape[0][1], last_point[0], last_point[1]) + _distance_km(route_shape[-1][0], route_shape[-1][1], first_point[0], first_point[1])
            if reverse + 0.05 < forward:
                route_shape.reverse()
        if shown and shown[-1] is not last:
            # Long routes are trimmed: the end of the journey is always shown.
            shown.append({**last, "state": "upcoming", "after_gap": True})
        payload = {
            "mode": "matched_timetable", "source": "DfT BODS GTFS timetable + live BODS GPS",
            "origin": first["name"], "final_stop": stop_with_town(last["name"], trip["headsign"]),
            "final_clock": last["clock"],
            "ends": {"first": {"name": first["name"], "lat": first["lat"], "lon": first["lon"], "town": None},
                     "last": {"name": last["name"], "lat": last["lat"], "lon": last["lon"], "town": trip["headsign"]}},
            "region": region, "service_date": service_date.isoformat(),
            "route": trip["short_name"] or trip["route_id"], "route_long_name": trip["long_name"],
            "destination": trip["headsign"], "operator": trip["agency_name"],
            "trip_id": trip["trip_id"], "next_stop_id": timeline[next_index]["stop_id"], "stops": shown,
            "shape": route_shape,
            "shape_source": shape_source if route_shape else None,
            "match_method": match_method,
            # True when the operator's GPS feed named the next stop, so the
            # timetable time there says how late the bus is.
            "next_from_report": next_from_report,
            # True when the next stop was found from where the bus is on the route.
            "next_from_position": next_from_position,
            "note": ("Stop order and times are the official timetable. The live feed's journey reference matched this trip exactly."
                     if match_method == "exact_trip" else
                     "The operator uses a different live journey reference. This official timetable trip is the best route/time/position match; times remain scheduled, not live predictions."),
        }
        with self._lock:
            now = datetime.now().timestamp()
            _memory.bound_cache(self._journey_cache, JOURNEY_CACHE_MAX, 3600, now)
            self._journey_cache[cache_key] = (now, payload)
        return payload


# ---- Route pages ---------------------------------------------------------
# Built only from regions already downloaded for live use: a route page never
# triggers a regional download.
_ROUTE_INDEX: dict[str, tuple[float, list[dict]]] = {}
_ROUTE_INDEX_LOCKS: dict[str, threading.Lock] = {}
_ROUTE_INDEX_GUARD = threading.Lock()
_ROUTE_INDEX_ALL: tuple[tuple, list[dict]] | None = None


def _route_index_file(service: "BusTimetableService", region: str) -> Path:
    return service._db(region).with_suffix(".routes.json.gz")


def _build_route_index(service: "BusTimetableService", region: str) -> list[dict] | None:
    """One region's routes: from the saved copy when it matches the timetable file, else from the database.

    Building it reads every trip in the region (tens of seconds of CPU). It
    was rebuilt after every restart, by every request that arrived before
    the first build finished: after a deploy, crawlers on /bus pages had all
    40 request threads building the same index, and the site stalled.
    """
    db = service._db(region)
    try:
        stamp = db.stat().st_mtime
    except OSError:
        return None
    saved = _route_index_file(service, region)
    try:
        with gzip.open(saved, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("db_mtime") == stamp:
            return data["routes"]
    except (OSError, ValueError, KeyError):
        pass
    rows: dict[tuple[str, str], dict] = {}
    try:
        with connect(db, timeout=30) as con:
            for agency, short, headsign in con.execute(
                    """SELECT COALESCE(a.name, r.agency_id), r.short_name, t.headsign
                       FROM routes r LEFT JOIN agencies a ON a.agency_id=r.agency_id
                       JOIN trips t ON t.route_id=r.route_id
                       WHERE r.short_name IS NOT NULL AND r.short_name<>''
                       GROUP BY a.name, r.short_name, t.headsign"""):
                key = (str(agency or "").strip(), str(short).strip())
                if not key[0] or not key[1]:
                    continue
                row = rows.setdefault(key, {"region": region, "operator": key[0], "route": key[1], "destinations": []})
                if headsign and headsign not in row["destinations"]:
                    row["destinations"].append(headsign)
    except sqlite3.Error:
        return None
    built = sorted(rows.values(), key=lambda r: (r["operator"].lower(), _route_sort(r["route"])))
    try:
        tmp = saved.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as handle:
            json.dump({"db_mtime": stamp, "routes": built}, handle)
        os.replace(tmp, saved)
    except OSError:
        pass
    return built


def route_index(service: "BusTimetableService") -> list[dict]:
    """Every (operator, route number) in the ready regions, with destinations.

    The same list object is returned until a region changes, so callers can
    key their own look-ups on it.
    """
    global _ROUTE_INDEX_ALL
    now = datetime.now().timestamp()
    stamps = []
    for region in REGION_URLS:
        if not service._db(region).exists() or not service.ready(region):
            continue
        cached = _ROUTE_INDEX.get(region)
        if not cached or now - cached[0] >= 6 * 3600:
            with _ROUTE_INDEX_GUARD:
                lock = _ROUTE_INDEX_LOCKS.setdefault(region, threading.Lock())
            with lock:              # one build per region; the others wait for it
                cached = _ROUTE_INDEX.get(region)
                if not cached or now - cached[0] >= 6 * 3600:
                    built = _build_route_index(service, region)
                    if built is None:
                        continue
                    cached = (now, built)
                    _ROUTE_INDEX[region] = cached
        stamps.append((region, cached[0]))
    key = tuple(stamps)
    current = _ROUTE_INDEX_ALL
    if current is not None and current[0] == key:
        return current[1]
    out: list[dict] = []
    for region, _ in stamps:
        out.extend(_ROUTE_INDEX[region][1])
    _ROUTE_INDEX_ALL = (key, out)
    return out


_SERVING: dict[tuple, tuple[float, list[dict]]] = {}


def routes_serving(service: "BusTimetableService", route: str, place: str,
                   near: tuple[float, float] | None = None, limit: int = 6) -> list[dict]:
    """Timetabled routes numbered `route` that call at `place` ("8", "Lutterworth").

    A route serves the place when one of its stops or its destination is named
    after it, or (when the place was found on the map) a stop is within about
    3 km of it. Each result says where the route runs, end to end:
    {"operator", "route", "region", "ends": "Lutterworth Bus Station → St Margaret's Bus Station, Leicester"}.
    Only regions already downloaded are searched; nothing is fetched.
    """
    route, place = str(route or "").strip(), str(place or "").strip()
    if not route or len(place) < 3:
        return []
    key = (route.upper(), place.casefold(), tuple(round(x, 2) for x in near) if near else None)
    cached = _SERVING.get(key)
    if cached and time.time() - cached[0] < 3600:
        return cached[1]
    regions = [r for r in REGION_URLS if service._db(r).exists() and service.ready(r)]
    if near and region_for(*near) in regions:
        regions = [region_for(*near)]   # the place's own region only; else every ready one, by name
    like = f"%{place.casefold()}%"
    out: list[dict] = []
    for region in regions:
        try:
            with connect(service._db(region), timeout=30) as con:
                groups: dict[str, list[str]] = {}
                for route_id, operator in con.execute(
                        """SELECT r.route_id, COALESCE(a.name, r.agency_id) FROM routes r
                           LEFT JOIN agencies a ON a.agency_id=r.agency_id
                           WHERE r.short_name IN (?, ?, ?)""", (route, route.upper(), route.lower())):
                    groups.setdefault(str(operator or "").strip(), []).append(route_id)
                for operator, route_ids in groups.items():
                    marks = ",".join("?" for _ in route_ids)
                    area = ""
                    params: list = [*route_ids, like, like]
                    if near:
                        area = " OR (s.lat BETWEEN ? AND ? AND s.lon BETWEEN ? AND ?)"
                        params += [near[0] - 0.027, near[0] + 0.027, near[1] - 0.045, near[1] + 0.045]
                    hit = con.execute(
                        f"""SELECT 1 FROM trips t JOIN stop_times st ON st.trip_id=t.trip_id
                            JOIN stops s ON s.stop_id=st.stop_id
                            WHERE t.route_id IN ({marks}) AND (LOWER(s.name) LIKE ? OR LOWER(t.headsign) LIKE ?{area})
                            LIMIT 1""", params).fetchone()
                    if not hit:
                        continue
                    # The longest trip each way gives the route's two ends and their towns.
                    ends: dict[str, tuple[int, str, str, str]] = {}
                    for trip_id, headsign, direction in con.execute(
                            f"SELECT trip_id, headsign, direction_id FROM trips WHERE route_id IN ({marks}) LIMIT 80", route_ids):
                        stops = con.execute(
                            """SELECT s.name, s.lat, s.lon FROM stop_times st JOIN stops s ON s.stop_id=st.stop_id
                               WHERE st.trip_id=? ORDER BY st.stop_sequence""", (trip_id,)).fetchall()
                        way = str(direction or "0")
                        if stops and len(stops) > ends.get(way, (0,))[0]:
                            ends[way] = (len(stops), tuple(stops[0]), tuple(stops[-1]), str(headsign or ""))
                    if not ends:
                        continue
                    ways = sorted(ends.values(), key=lambda w: w[0], reverse=True)
                    _, first, last, towards = ways[0]
                    back = next((w[3] for w in ways[1:] if w[3] and w[3] != towards), None)
                    out.append({"operator": operator, "route": route.upper(), "region": region,
                                "first": {"name": first[0], "lat": first[1], "lon": first[2], "town": back},
                                "last": {"name": last[0], "lat": last[1], "lon": last[2], "town": towards},
                                "ends": f"{stop_with_town(first[0], back)} → {stop_with_town(last[0], towards)}"})
        except sqlite3.Error:
            continue
    out = out[:limit]
    _SERVING[key] = (time.time(), out)
    return out


def _route_sort(value: str) -> tuple:
    import re
    m = re.match(r"([A-Za-z]*)(\d*)(.*)", value)
    return (m.group(1).upper(), int(m.group(2)) if m.group(2) else 0, m.group(3)) if m else (value, 0, "")


def route_profile(service: "BusTimetableService", region: str, operator: str, route: str) -> dict | None:
    """Stops in order each way, today's buses, first and last, journey time."""
    if not service.ready(region):
        return None
    today = datetime.now(tz=london_tz()).date()
    with connect(service._db(region), timeout=30) as con:
        con.row_factory = sqlite3.Row
        route_ids = [r[0] for r in con.execute(
            """SELECT r.route_id FROM routes r LEFT JOIN agencies a ON a.agency_id=r.agency_id
               WHERE r.short_name=? AND COALESCE(a.name, r.agency_id)=?""", (route, operator))]
        if not route_ids:
            return None
        marks = ",".join("?" for _ in route_ids)
        trips = con.execute(f"SELECT trip_id, service_id, headsign, direction_id FROM trips WHERE route_id IN ({marks})",
                            route_ids).fetchall()
        active = _service_ids_subset(con, today, {t["service_id"] for t in trips})
        directions: dict[str, dict] = {}
        for trip in trips:
            key = str(trip["direction_id"] or "0")
            d = directions.setdefault(key, {"trips": [], "today": []})
            d["trips"].append(trip)
            if trip["service_id"] in active:
                d["today"].append(trip)
        result = []
        for key, d in sorted(directions.items()):
            sample = d["today"] or d["trips"]
            # The longest pattern is the full route; shorter ones are part-routes.
            best, best_stops = None, []
            for trip in sample[:60]:
                stops = con.execute(
                    """SELECT s.name, s.lat, s.lon, st.departure_time, st.arrival_time FROM stop_times st
                       JOIN stops s ON s.stop_id=st.stop_id WHERE st.trip_id=? ORDER BY st.stop_sequence""",
                    (trip["trip_id"],)).fetchall()
                if len(stops) > len(best_stops):
                    best, best_stops = trip, stops
            if not best_stops:
                continue
            starts = []
            for trip in d["today"]:
                first = con.execute(
                    "SELECT departure_time FROM stop_times WHERE trip_id=? ORDER BY stop_sequence LIMIT 1",
                    (trip["trip_id"],)).fetchone()
                minutes = _gtfs_minutes(first[0]) if first else None
                if minutes is not None:
                    starts.append(minutes)
            starts.sort()
            begin, end = _gtfs_minutes(best_stops[0]["departure_time"]), _gtfs_minutes(best_stops[-1]["arrival_time"] or best_stops[-1]["departure_time"])
            midday = [b - a for a, b in zip(starts, starts[1:]) if 10 * 60 <= a <= 15 * 60]
            result.append({
                "towards": best["headsign"] or best_stops[-1]["name"],
                "stops": [{"name": s["name"], "lat": s["lat"], "lon": s["lon"]} for s in best_stops],
                "today": len(d["today"]),
                "first": _clock(starts[0]) if starts else None,
                "last": _clock(starts[-1]) if starts else None,
                "every": round(sorted(midday)[len(midday) // 2]) if midday else None,
                "journey_minutes": (end - begin) if begin is not None and end is not None and end >= begin else None,
            })
    return {"region": region, "operator": operator, "route": route, "directions": result} if result else None


def _clock(minutes: int) -> str:
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"
