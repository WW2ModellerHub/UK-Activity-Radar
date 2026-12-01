"""What is happening now on a planned journey.

* The bus that will run a bus leg, found on the road: the same route number,
  on the trip's own stops, not yet past the stop you get on at, and about
  where the timetable says it should be now. Its lateness is how far behind
  the timetable it is at the stop it is nearest.
* Official disruption notices that touch a leg: BODS bus disruptions and
  cancellations for its route near its stops, and National Rail notices for
  the stations a train leg uses.

Nothing here is invented: a leg with no matching bus or notice is left as it is.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt
from typing import Callable, Iterable

from .bus_timetable import same_place

ON_ROUTE_KM = 0.35         # a bus this close to the line through its stops is on it
LIVE_WITHIN_MINUTES = 90   # only buses leaving this soon are looked for
MAX_OFF_MINUTES = 40       # further from its timetable than this, it is another trip
NOTICE_NEAR_KM = 0.4       # a bus notice this close to the leg's stops concerns it


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(min(1.0, a)))


def _to_line_km(lat: float, lon: float, path: list) -> float:
    """Distance from a point to a line through the leg's stops (flat-earth, fine over a few km)."""
    if not path:
        return 99.0
    scale = cos(radians(lat))
    x, y = lon * scale, lat
    best = _km(lat, lon, path[0][0], path[0][1])
    for (lat1, lon1), (lat2, lon2) in zip(path, path[1:]):
        x1, y1, x2, y2 = lon1 * scale, lat1, lon2 * scale, lat2
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, _km(lat, lon, y1 + t * dy, (x1 + t * dx) / scale))
    return best


def _same_route(a, b) -> bool:
    return bool(a) and bool(b) and str(a).strip().casefold() == str(b).strip().casefold()


def _along(lat: float, lon: float, calls: list[tuple]) -> tuple[float, float, datetime]:
    """(km off the trip's line, position in stops e.g. 1.4, when the timetable has it there)."""
    scale = cos(radians(lat))
    x, y = lon * scale, lat
    if len(calls) == 1:
        return _km(lat, lon, calls[0][0], calls[0][1]), 0.0, calls[0][2]
    best = None
    for k, (a, b) in enumerate(zip(calls, calls[1:])):
        x1, y1, x2, y2 = a[1] * scale, a[0], b[1] * scale, b[0]
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        off = _km(lat, lon, y1 + t * dy, (x1 + t * dx) / scale)
        if best is None or off < best[0] - 1e-9:
            best = (off, k + t, a[2] + (b[2] - a[2]) * t)
    return best


def match_bus(calls: list[tuple], board: int, route: str | None, vehicles: Iterable, now: datetime) -> dict | None:
    """The live bus for a trip, or None.

    calls: [(lat, lon, scheduled datetime, stop name)] for the whole trip;
    board: index of the stop you get on at.
    """
    if not calls or not route:
        return None
    first_name, last_name = calls[0][3], calls[-1][3]
    best = None
    for vehicle in vehicles:
        if not _same_route(getattr(vehicle, "route", None), route):
            continue
        try:
            lat, lon = float(vehicle.lat), float(vehicle.lon)
        except (TypeError, ValueError, AttributeError):
            continue
        destination = getattr(vehicle, "destination", None)
        # Heading the other way: its destination is where this trip starts.
        if destination and same_place(destination, first_name) and not same_place(destination, last_name):
            continue
        off, position, due = _along(lat, lon, calls)
        if off > ON_ROUTE_KM or position > board + 0.05:
            continue                                   # not on this road, or already past your stop
        late = (now - due).total_seconds() / 60
        if abs(late) > MAX_OFF_MINUTES:
            continue
        score = abs(late) + off * 4
        if best is None or score < best[0]:
            best = (score, vehicle, position, late)
    if best is None:
        return None
    _, vehicle, position, late = best
    return {"live": True, "vehicle_id": getattr(vehicle, "id", None),
            "delay_minutes": max(0, round(late)), "early_minutes": max(0, round(-late)),
            "stops_away": max(0, board - int(position + 1e-6))}


def add_live_buses(journeys: list[dict], vehicles_near: Callable[[tuple], list], now: datetime) -> None:
    """Mark each soon-leaving bus leg with its bus on the road, when found."""
    for journey in journeys:
        for leg in journey.get("legs") or []:
            calls = leg.get("_calls")
            if leg.get("mode") != "bus" or not calls:
                continue
            try:
                leaves = datetime.fromisoformat(leg["departs"])
            except (KeyError, ValueError):
                continue
            if leaves - now > timedelta(minutes=LIVE_WITHIN_MINUTES) or leaves < now - timedelta(minutes=5):
                continue
            board = int(leg.get("_board") or 0)
            lats = [c[0] for c in calls[: board + 1]]
            lons = [c[1] for c in calls[: board + 1]]
            box = (min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01)
            try:
                found = match_bus(calls, board, leg.get("route"), vehicles_near(box), now)
            except Exception:
                found = None
            if found:
                leg.update(found)


def _notice(text: str | None, kind: str, cancelled: bool = False) -> dict | None:
    text = " ".join(str(text or "").split())
    if not text:
        return None
    return {"text": text[:220], "kind": kind, **({"cancellation": True} if cancelled else {})}


def add_bus_notices(journeys: list[dict], events: Iterable) -> None:
    """BODS disruptions and cancellations for a bus leg's route near its stops."""
    rows = []
    for event in events:
        details = getattr(event, "details", None) or {}
        # A cancellation is one journey, matched exactly (bus_cancellations), not every bus on the route.
        if not details.get("bus_disruption") or details.get("cancellation"):
            continue
        rows.append((event, details))
    if not rows:
        return
    for journey in journeys:
        for leg in journey.get("legs") or []:
            if leg.get("mode") != "bus":
                continue
            path = leg.get("path") or []
            notes = leg.setdefault("alerts", [])
            for event, details in rows:
                line = details.get("line")
                if line and not _same_route(line, leg.get("route")):
                    continue
                near = _to_line_km(event.lat, event.lon, path)
                # A notice for this route anywhere along it, or one with no route at a stop used.
                if near > (NOTICE_NEAR_KM if line else 0.15):
                    continue
                note = _notice(event.name if line else (details.get("stop") and f"{details['stop']}: {event.name}") or event.name,
                               "bus", bool(details.get("cancellation")))
                if note and note not in notes:
                    notes.append(note)
            if not notes:
                leg.pop("alerts")
    _mark(journeys)


# Brand names National Rail uses for a company the timetable names otherwise.
_BRANDS = {"london northwestern railway": "West Midlands Trains", "west midlands railway": "West Midlands Trains",
           "stansted express": "Greater Anglia", "gwr": "Great Western Railway", "tfw rail": "Transport for Wales",
           "tpe": "TransPennine Express", "emr": "East Midlands Railway", "swr": "South Western Railway"}


def _canonical(name) -> str:
    from .line_status import PASSENGER_OPERATORS
    key = str(name or "").strip().casefold()
    return _BRANDS.get(key) or PASSENGER_OPERATORS.get(key) or str(name or "").strip()


def _named_operator(text: str) -> str | None:
    """The train company a notice is about, when it starts with or names one ("A reduced CrossCountry service...")."""
    from .line_status import PASSENGER_OPERATORS
    lowered = str(text or "").casefold()
    names = {name.casefold(): name for name in set(PASSENGER_OPERATORS.values())} | _BRANDS
    hits = [(match.start(), -len(key), canonical) for key, canonical in names.items()
            for match in [re.search(r"\b" + re.escape(key) + r"\b", lowered)] if match]
    return _canonical(min(hits)[2]) if hits else None          # the first named


def _names_company(text: str, operator: str | None) -> bool:
    """Does the text name this company (under any of its names)?"""
    from .line_status import PASSENGER_OPERATORS
    wanted = _canonical(operator).casefold()
    lowered = str(text or "").casefold()
    names = {name.casefold(): name for name in set(PASSENGER_OPERATORS.values())} | _BRANDS
    return any(_canonical(canonical).casefold() == wanted and re.search(r"\b" + re.escape(key) + r"\b", lowered)
               for key, canonical in names.items())


def _same_operator(a: str | None, b: str | None) -> bool:
    return bool(a and b) and _canonical(a).casefold() == _canonical(b).casefold()


def _incident_note(incident: dict, operator: str | None = None) -> dict:
    from .rail_incidents import routes_for
    note = {"text": incident["summary"][:220], "kind": "rail", "incident": incident.get("id")}
    fields = {"why": incident.get("cause"), "where": routes_for(incident, operator), "ticket": incident.get("ticket")}
    for key, value in fields.items():
        if value:
            note[key] = value[:800]
    if incident.get("link"):
        note["link"] = incident["link"]
    if incident.get("planned"):
        note["planned"] = True
    return note


def add_rail_notices(journeys: list[dict], station_notices: Callable[[str], list[dict]], limit: int = 6,
                     incidents=None, max_incidents: int = 10, today=None) -> None:
    """National Rail notices for each train leg: what is wrong, why and where.

    Station notices for the stations a leg uses, and the train company's own
    incidents whose routes name a station on the leg, when they are in force
    at that time. A notice naming another company is left off; each is shown
    once per journey. With National Rail's incident records (`incidents`, an
    IncidentIndex), a notice says why ("a shortage of train crew") and where.
    """
    from .rail_incidents import active_at, mentions, routes_for
    wanted: list[str] = []
    operators: list[str] = []
    for journey in journeys:
        for leg in journey.get("legs") or []:
            if leg.get("mode", "train") == "train":
                for crs in (leg.get("from_crs"), leg.get("to_crs")):
                    if crs and crs not in wanted and len(wanted) < limit:
                        wanted.append(crs)
                if leg.get("operator") and leg["operator"] not in operators:
                    operators.append(leg["operator"])

    def ask(crs: str) -> list[dict]:
        try:
            return [row for row in station_notices(crs) or [] if row.get("category") == "Train service"]
        except Exception:
            return []

    ids: list[str] = []
    if incidents is not None:
        for operator in operators:
            ids.extend(i for i in incidents.for_operator(_canonical_operator(operator)) if i not in ids)
        ids = ids[:max_incidents]
    asked: dict[str, list[dict]] = {}
    jobs = len(wanted) + len(ids)
    if jobs:
        with ThreadPoolExecutor(max_workers=min(12, jobs)) as pool:     # one slow call must not hold up the rest
            asked = dict(zip(wanted, pool.map(ask, wanted)))
            list(pool.map(incidents.get, ids)) if ids else None
    for journey in journeys:
        shown: set[str] = set()
        for leg in journey.get("legs") or []:
            if leg.get("mode", "train") != "train":
                continue
            when = _parse(leg.get("departs"))
            # A journey on a later day: a problem in force now (with no end
            # date) may be over by then, so it says so; planned works show
            # only when they are on that day.
            later_day = bool(when and when.date() > (today or _today()))

            def timed(note: dict, incident: dict | None) -> dict | None:
                if not later_day:
                    return note
                if incident is not None and incident.get("planned"):
                    return note if active_at(incident, when) else None
                if incident is not None and incident.get("ends"):
                    return note if active_at(incident, when) else None
                note["now_only"] = True
                return note
            notes = [{"text": "This train is cancelled.", "kind": "rail", "cancellation": True}] if leg.get("cancelled") else []
            for crs in (leg.get("from_crs"), leg.get("to_crs")):
                for row in asked.get(crs) or []:
                    text = row.get("text")
                    if leg.get("operator") and _named_operator(text) and not _names_company(text, leg["operator"]):
                        continue                                   # another company's problem
                    incident = incidents.for_link(row.get("link")) if incidents is not None and row.get("link") else None
                    if incident is not None and not later_day and not active_at(incident, when):
                        continue
                    note = _incident_note(incident, leg.get("operator")) if incident else _notice(text, "rail")
                    note = timed(note, incident) if note else None
                    key = (note or {}).get("incident") or (note or {}).get("text")
                    if note is None or key in shown:
                        continue
                    if row.get("link") and not note.get("link"):
                        note["link"] = row["link"]
                    shown.add(key)
                    shown.add(note["text"])
                    notes.append(note)
            # The company's own incidents on this part of the line, in force then.
            if incidents is not None and leg.get("operator"):
                names = [leg.get(k) for k in ("from", "to", "origin", "destination", "towards") if leg.get(k)]
                for ident in incidents.for_operator(_canonical_operator(leg["operator"])):
                    if ident not in ids:
                        continue
                    incident = incidents.get(ident)
                    if not incident or ident in shown or not active_at(incident, when):
                        continue
                    if not mentions(routes_for(incident, leg["operator"]), names):
                        continue                               # not this company's part of the line
                    note = timed(_incident_note(incident, leg["operator"]), incident)
                    if note is None:
                        continue
                    shown.add(ident)
                    notes.append(note)
            if notes:
                leg["alerts"] = notes[:3]
    _mark(journeys)


def _today():
    from .timeutils import london_tz
    return datetime.now(london_tz()).date()


def _parse(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _canonical_operator(name: str | None) -> str:
    return _canonical(name)


def _mark(journeys: list[dict]) -> None:
    for journey in journeys:
        count = sum(len(leg.get("alerts") or []) for leg in journey.get("legs") or [])
        if count:
            journey["alerts"] = count


def strip_private(journeys: list[dict]) -> None:
    for journey in journeys:
        for leg in journey.get("legs") or []:
            for key in [k for k in leg if k.startswith("_")]:
                leg.pop(key)
