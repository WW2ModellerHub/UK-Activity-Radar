"""Every bus booked to run through an area in a time window, from the timetable.

Built for timetable time-lapse videos ("a city's buses like ants"): each bus
comes with its booked times at the stops it calls at in and around the area,
and its route line (shared between buses on the same line), so a video can
move it smoothly from stop to stop. It is the published BODS timetable, not
live positions: on the day buses run late or are cancelled.

The planner's table (``plan_calls``: calls by ~2 km map square, then by
minute) holds just what is needed, so an area is a few range reads. It still
reads tens of thousands of calls, so it runs once in a background thread per
request and the answer is kept for a few hours.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from .db import connect
from .bus_timetable import _service_ids, _unpack_shape, plan_cells, region_for
from .track_graph import simplify_path
from .timeutils import london_tz

MAX_WINDOW_MINUTES = 240
MAX_LAT_SPAN = 0.30          # about 33 km north to south
MAX_LON_SPAN = 0.45          # about 31 km east to west in England
MARGIN = 0.03                # calls this far outside the area too, so buses drive in rather than appear
MAX_BUSES = 8000
# Some regional bundles carry more than buses: London's has the Underground,
# DLR, trams and river boats. Left out by operator and by line name.
NOT_BUS_OPERATOR = re.compile(r"underground|\bdlr\b|docklands|tram|overground|elizabeth line|river|cable car|clipper|\brail", re.I)
NOT_BUS_LINE = {"bakerloo", "central", "circle", "district", "hammersmith & city", "jubilee", "metropolitan", "northern",
                "piccadilly", "victoria", "waterloo & city", "dlr", "tram", "elizabeth", "london overground", "liberty",
                "lioness", "mildmay", "suffragette", "weaver", "windrush", "ifs cloud cable car", "emirates air line"}


class TooManyBuses(ValueError):
    pass
SHAPE_POINTS = 150
_KEEP_SECONDS = 3 * 3600
_KEEP_RESULTS = 3

_lock = threading.Lock()
_running: set[tuple] = set()
_results: dict[tuple, dict] = {}
_errors: dict[tuple, dict] = {}


def _epoch(service_date: date, minutes: int) -> int:
    """GTFS minutes after midnight (past 24 h for after midnight) as epoch seconds."""
    day = datetime(service_date.year, service_date.month, service_date.day, tzinfo=london_tz())
    # Noon minus 12 h, as GTFS defines it, so the clocks changing is handled.
    noon = day + timedelta(hours=12)
    return int((noon - timedelta(hours=12)).timestamp()) + minutes * 60


def build(con: sqlite3.Connection, bbox: tuple[float, float, float, float], service_date: date,
          start_min: int, end_min: int) -> dict[str, Any]:
    """Buses calling in ``bbox`` (south, west, north, east) between two GTFS minutes."""
    south, west, north, east = bbox
    services = _service_ids(con, service_date)
    cells = plan_cells(south - MARGIN, north + MARGIN, west - MARGIN * 1.5, east + MARGIN * 1.5)
    calls: dict[int, list[tuple]] = {}
    marks = ",".join("?" * len(cells))
    rows = con.execute(
        f"""SELECT p.trip, p.seq, p.arr, p.at, s.lat, s.lon, t.service_id
            FROM plan_calls p JOIN plan_stop_ids i ON i.stop=p.stop JOIN stops s ON s.stop_id=i.stop_id
            JOIN plan_trip_ids t ON t.trip=p.trip
            WHERE p.cell IN ({marks}) AND p.at BETWEEN ? AND ?""",
        (*cells, start_min - 90, end_min + 30),
    )
    for trip, seq, arr, at, lat, lon, service in rows:
        if str(service) not in services or lat is None or lon is None:
            continue
        calls.setdefault(int(trip), []).append((int(seq), int(arr), int(at), float(lat), float(lon)))
    inside = lambda lat, lon: south <= lat <= north and west <= lon <= east  # noqa: E731
    # Only buses that are in the area at some point of the window.
    keep = {trip: sorted(found) for trip, found in calls.items()
            if any(inside(c[3], c[4]) for c in found) and found and min(c[1] for c in found) <= end_min
            and max(c[2] for c in found) >= start_min}
    trips = sorted(keep, key=lambda trip: min(c[1] for c in keep[trip]))
    in_london = 51.2 <= (south + north) / 2 <= 51.8 and -0.6 <= (west + east) / 2 <= 0.4
    has_agencies = bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='agencies'").fetchone())
    info: dict[int, tuple] = {}
    for chunk in range(0, len(trips), 400):
        part = trips[chunk:chunk + 400]
        operator = "a.name" if has_agencies else "NULL"
        join = "LEFT JOIN agencies a ON a.agency_id=r.agency_id" if has_agencies else ""
        for trip, shape, short, agency in con.execute(
                f"""SELECT p.trip, tr.shape_id, r.short_name, {operator} FROM plan_trip_ids p
                    LEFT JOIN trips tr ON tr.trip_id=p.trip_id LEFT JOIN routes r ON r.route_id=p.route_id {join}
                    WHERE p.trip IN ({','.join('?' * len(part))})""", part):
            short = str(short or "").strip()
            # (The line names only in London: a bus elsewhere may be called "Central".)
            if NOT_BUS_OPERATOR.search(str(agency or "")) or (in_london and short.lower() in NOT_BUS_LINE):
                continue
            info[int(trip)] = (str(shape or ""), short)
    trips = [trip for trip in trips if trip in info]
    # Never quietly cut: a film missing half its buses would tell a false story.
    if len(trips) > MAX_BUSES:
        raise TooManyBuses(f"{len(trips)} buses: choose a smaller area or a shorter window (at most {MAX_BUSES})")
    shapes: dict[str, list] = {}
    buses = []
    for trip in trips:
        points: list[list[float]] = []
        for _seq, arr, at, lat, lon in keep[trip]:
            for minute in sorted({arr, at}):
                points.append([round(lat, 5), round(lon, 5), _epoch(service_date, minute)])
        if len(points) < 2:
            continue
        shape_id, route = info[trip]
        if shape_id and shape_id not in shapes:
            row = con.execute("SELECT points FROM shape_lines WHERE shape_id=?", (shape_id,)).fetchone()
            line = _unpack_shape(row[0]) if row else []
            shapes[shape_id] = [[round(a, 5), round(b, 5)] for a, b in simplify_path(line, max_points=SHAPE_POINTS)] if len(line) >= 2 else []
        buses.append({"route": route, "shape": shape_id if shapes.get(shape_id) else "", "points": points})
    routes: dict[str, int] = {}
    for bus in buses:
        if bus["route"]:
            routes[bus["route"]] = routes.get(bus["route"], 0) + 1
    return {
        "ready": True,
        "date": service_date.isoformat(),
        "bbox": [south, west, north, east],
        "start": _epoch(service_date, start_min),
        "end": _epoch(service_date, end_min),
        "buses": buses,
        "shapes": {k: v for k, v in shapes.items() if v},
        "routes": routes,
        "source": "BODS timetable (GTFS)",
    }


def window(store, bbox: tuple[float, float, float, float], day: str | None, start_clock: str, end_clock: str) -> dict:
    """The answer for one request, worked out in the background the first time."""
    south, west, north, east = bbox
    if not (49 <= south < north <= 61 and -9 <= west < east <= 2.5):
        raise ValueError("The area must be in Great Britain, south,west,north,east")
    if north - south > MAX_LAT_SPAN or east - west > MAX_LON_SPAN:
        raise ValueError(f"The area can be at most {MAX_LAT_SPAN} by {MAX_LON_SPAN} degrees")
    today = datetime.now(london_tz()).date()
    service_date = date.fromisoformat(day) if day else today
    if not -1 <= (service_date - today).days <= 7:
        raise ValueError("From yesterday to a week ahead")
    def minutes(clock: str) -> int:
        hour, minute = (int(part) for part in clock.split(":", 1))
        return hour * 60 + minute
    start_min, end_min = minutes(start_clock), minutes(end_clock)
    if end_min <= start_min:
        end_min += 24 * 60
    if end_min - start_min > MAX_WINDOW_MINUTES:
        raise ValueError(f"The window can be at most {MAX_WINDOW_MINUTES} minutes")
    region = region_for((south + north) / 2, (west + east) / 2)
    if not store.ready(region):
        return {"ready": False, "note": f"The {region.replace('_', ' ')} bus timetable is still loading."}
    key = (tuple(round(v, 4) for v in bbox), service_date.isoformat(), start_min, end_min)
    now = time.monotonic()
    with _lock:
        for old in [k for k, v in _results.items() if v["_at"] < now - _KEEP_SECONDS]:
            _results.pop(old, None)
        failed = _errors.pop(key, None)
        if failed is not None:
            return failed
        held = _results.get(key)
        if held is not None:
            return {k: v for k, v in held.items() if k != "_at"}
        if key in _running:
            return {"ready": False, "note": "Working it out: ask again in a few seconds."}
        if _running:
            return {"ready": False, "note": "Busy with another window: ask again shortly."}
        _running.add(key)

    def work() -> None:
        try:
            with connect(f"file:{store._db(region)}?mode=ro", uri=True, timeout=30) as con:
                result = build(con, (south, west, north, east), service_date, start_min, end_min)
        except TooManyBuses as error:
            result = {"ready": True, "error": str(error), "buses": [], "shapes": {}}
        except Exception as error:  # noqa: BLE001 - reported to the caller
            result = {"ready": True, "error": f"{type(error).__name__}", "buses": [], "shapes": {}}
        with _lock:
            _running.discard(key)
            if result.get("error"):
                _errors[key] = result        # told once, then tried afresh next time
                return
            result["_at"] = time.monotonic()
            # Only a few answers kept: each can be several MB.
            while len(_results) >= _KEEP_RESULTS:
                _results.pop(min(_results, key=lambda k: _results[k]["_at"]))
            _results[key] = result
    threading.Thread(target=work, name="bus-timetable-window", daemon=True).start()
    return {"ready": False, "note": "Working it out: ask again in a few seconds."}
