"""Every passenger train booked to finish at a set of stations in a time window.

Built for timetable time-lapse videos ("how many trains end in London"): each
train comes with its timetabled times at the timing points it passes near the
end of its run and the path along the track between them, so a video can move
it smoothly from one point to the next. It is the published timetable, not
live positions: on the day trains run late, are cancelled or replaced.

Working this out reads thousands of schedules and routes hundreds of legs over
the track graph, so it runs once in a background thread per request and the
answer is kept for the day.
"""
from __future__ import annotations

import math
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from .railway_graph import distance_km
from .track_graph import simplify_path
from .timeutils import london_tz

# London's terminals, by station code.
LONDON_TERMINALS = ("PAD", "MYB", "EUS", "STP", "KGX", "LST", "FST", "CST", "LBG", "CHX", "WAT", "VIC", "BFR")

MAX_STATIONS = 20
MAX_WINDOW_MINUTES = 240
MAX_TRAINS = 1500
LEAD_KM = 45.0                 # how far back along each run the path starts
_KEEP_SECONDS = 6 * 3600

_lock = threading.Lock()
_results: dict[tuple, dict] = {}
_running: set[tuple] = set()


def _when(location: dict) -> datetime | None:
    return (location.get("_public_arrival_at") or location.get("_arrival_at") or location.get("_pass_at")
            or location.get("_working_pass_at") or location.get("_departure_at") or location.get("_working_arrival_at")
            or location.get("_working_departure_at"))


def _times(location: dict) -> list[datetime]:
    """The moments a train is at one timing point: arrive and leave, or pass."""
    arrive = location.get("_arrival_at") or location.get("_working_arrival_at")
    leave = location.get("_departure_at") or location.get("_working_departure_at")
    passing = location.get("_pass_at") or location.get("_working_pass_at")
    found = [moment for moment in (arrive, passing, leave) if isinstance(moment, datetime)]
    return sorted(set(found))


def _is_passenger(row, locations: list[dict]) -> bool:
    if str(row["signalling_id"] or "")[:1] in {"0", "3", "4", "5", "6", "7", "8"}:
        return False
    return any(loc.get("public_arrival") or loc.get("public_departure") for loc in locations)


def build(store, stations: list[str], service_date: date, start: datetime, end: datetime) -> dict:
    """Trains booked to end at ``stations`` between ``start`` and ``end``.

    Each train: headcode, operator, where from, which station it ends at, the
    timed points [[lat, lon, epoch seconds], ...] over roughly its last
    ``LEAD_KM`` km, and ``path`` [[lat, lon], ...] along the track through them.
    """
    stations = [code.strip().upper() for code in stations if code.strip()][:MAX_STATIONS]
    if not store.ready() or not store.call_index_ready():
        return {"ready": False, "note": "The timetable is still loading."}
    with sqlite3.connect(store.db_path) as con:
        rows = con.execute(
            f"SELECT tiploc,crs,description FROM tiplocs WHERE crs IN ({','.join('?' for _ in stations)})", stations,
        ).fetchall()
        terminal = {str(tip).upper(): str(crs).upper() for tip, crs, _ in rows}
        names: dict[str, str] = {}
        for _tip, crs, name in rows:
            names.setdefault(str(crs).upper(), str(name or crs))
        if not terminal:
            return {"ready": True, "trains": [], "stations": {}}
        tips = sorted(terminal)
        day = service_date.isoformat()
        uids = {str(r[0]).strip() for r in con.execute(
            """SELECT DISTINCT s.train_uid FROM schedule_calls c JOIN schedules s ON s.id=c.schedule_id
                WHERE c.tiploc IN ({marks}) AND s.destination_tiploc IN ({marks})
                  AND (s.start_date IS NULL OR s.start_date='' OR s.start_date<=?)
                  AND (s.end_date IS NULL OR s.end_date='' OR s.end_date>=?)""".format(marks=','.join('?' for _ in tips)),
            (*tips, *tips, day, day)) if r[0]}
    picked: list[tuple[Any, list[dict], int]] = []
    # Read in batches: the server runs close to its memory limit, and each
    # schedule carries its whole calling pattern.
    ordered = sorted(uids)
    for row in (row for chunk in range(0, len(ordered), 400)
                for row in store.effective_rows(service_date, train_uids=ordered[chunk:chunk + 400])):
        locations = store.timed_locations(row, service_date)
        if len(locations) < 2 or not _is_passenger(row, locations):
            continue
        last = locations[-1]
        code = str(last.get("tiploc_code") or "").strip().upper()
        arrive = last.get("_public_arrival_at") or last.get("_arrival_at")
        if code not in terminal or not isinstance(arrive, datetime) or not (start <= arrive <= end):
            continue
        picked.append((row, locations, len(picked)))
        if len(picked) >= MAX_TRAINS:
            break

    codes = {str(loc.get("tiploc_code") or "").strip().upper() for _, locs, _ in picked for loc in locs} - {""}
    geo = store.location_geography(codes)
    graph = getattr(store, "_physical_routing_graph", None)
    use_track = bool(graph is not None and graph.available)
    legs: dict[tuple[str, str], list[list[float]]] = {}

    trains = []
    for row, locations, _ in picked:
        mapped = []   # (code, [lat, lon], [moments])
        for loc in locations:
            code = str(loc.get("tiploc_code") or "").strip().upper()
            point = geo.get(code)
            moments = _times(loc)
            if not point or point.get("lat") is None or point.get("lon") is None or not moments:
                continue
            mapped.append((code, [float(point["lat"]), float(point["lon"])], moments))
        if len(mapped) < 2:
            continue
        # Keep the last LEAD_KM km of the run, measured back from the end.
        kept = [mapped[-1]]
        travelled = 0.0
        for item in reversed(mapped[:-1]):
            travelled += distance_km(tuple(item[1]), tuple(kept[0][1]))
            kept.insert(0, item)
            if travelled >= LEAD_KM:
                break
        path: list[list[float]] = []
        for (first_code, first, _), (second_code, second, _) in zip(kept, kept[1:]):
            key = (first_code, second_code)
            if key not in legs:
                routed = graph.route([first, second], max_points=64) if use_track else []
                straight = distance_km(tuple(first), tuple(second))
                # A route much longer than the gap is a wrong turn: go straight.
                legs[key] = routed if len(routed) >= 2 and _length(routed) <= straight * 1.8 + 0.5 else [first, second]
            for point in legs[key]:
                if not path or point != path[-1]:
                    path.append(point)
        last_code = kept[-1][0]
        trains.append({
            "uid": row["train_uid"],
            "headcode": row["signalling_id"],
            "operator": row["atoc_code"],
            "from": row["origin_name"],
            "to": terminal[last_code],
            "points": [[round(p[0], 5), round(p[1], 5), int(m.timestamp())] for _, p, moments in kept for m in moments],
            "path": [[round(p[0], 5), round(p[1], 5)] for p in simplify_path(path, max_points=120)],
        })
    trains.sort(key=lambda train: train["points"][-1][2])
    counts: dict[str, int] = {}
    for train in trains:
        counts[train["to"]] = counts.get(train["to"], 0) + 1
    return {
        "ready": True,
        "source": "Network Rail published timetable",
        "date": service_date.isoformat(),
        "start": int(start.timestamp()), "end": int(end.timestamp()),
        "stations": {crs: {"name": names.get(crs, crs), "trains": counts.get(crs, 0), **_station_point(geo, terminal, crs)}
                     for crs in stations if crs in names},
        "trains": trains,
    }


def _station_point(geo: dict, terminal: dict, crs: str) -> dict:
    for tip, code in terminal.items():
        point = geo.get(tip)
        if code == crs and point and point.get("lat") is not None:
            return {"lat": round(float(point["lat"]), 5), "lon": round(float(point["lon"]), 5)}
    return {}


def _length(points: list[list[float]]) -> float:
    return sum(distance_km(tuple(a), tuple(b)) for a, b in zip(points, points[1:]))


def window(store, stations: list[str], day: str | None, start_clock: str, end_clock: str) -> dict:
    """The answer for one request, worked out in the background the first time."""
    tz = london_tz()
    today = datetime.now(tz).date()
    service_date = date.fromisoformat(day) if day else today
    if abs((service_date - today).days) > 1:
        raise ValueError("Only yesterday, today or tomorrow")
    def at(clock: str) -> datetime:
        hour, minute = (int(part) for part in clock.split(":", 1))
        return datetime(service_date.year, service_date.month, service_date.day, hour, minute, tzinfo=tz)
    start, end = at(start_clock), at(end_clock)
    if end <= start:
        end += timedelta(days=1)
    if (end - start) > timedelta(minutes=MAX_WINDOW_MINUTES):
        raise ValueError(f"The window can be at most {MAX_WINDOW_MINUTES} minutes")
    key = (tuple(sorted(s.upper() for s in stations)), service_date.isoformat(), start_clock, end_clock)
    now = time.monotonic()
    with _lock:
        for old in [k for k, v in _results.items() if v["_at"] < now - _KEEP_SECONDS]:
            _results.pop(old, None)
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
            result = build(store, list(stations), service_date, start, end)
        except Exception as error:  # noqa: BLE001 - reported to the caller
            result = {"ready": True, "error": f"{type(error).__name__}", "trains": []}
        with _lock:
            _running.discard(key)
            if result.get("ready"):
                result["_at"] = time.monotonic()
                _results[key] = result
    threading.Thread(target=work, name="timetable-window", daemon=True).start()
    return {"ready": False, "note": "Working it out: ask again in a few seconds."}
