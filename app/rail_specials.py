"""Steam and specials today: the railtours and charters booked on the main
line, read from the day's timetable, and where they pass near a place.

The timetable rarely says "steam": a railtour's schedule names the diesel on
the back, or nothing useful. So a booked special is "a railtour by West Coast
Railways, often steam", and only a live sighting the classifier is sure of
makes it "steam".
"""
from __future__ import annotations

from datetime import date, datetime
from math import asin, cos, radians, sin, sqrt
from typing import Any

from .cool_classifier import _everyday_operator
from .train_identity import ATOC_OPERATOR_NAMES

# Timetable codes of the charter firms behind most main-line steam.
CHARTER_OPERATORS = {"LS": "Locomotive Services", "WR": "West Coast Railways", "TY": "Vintage Trains"}
# Headcodes: 1Z a special passenger train, 5Z its empty coaches; a charter
# firm's 0-class train is a loco on its own, often the steam engine going to
# or from the tour.
MAX_RADIUS_MILES = 50


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    value = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 3958.8 * asin(sqrt(value))


def _operator_name(code: str | None) -> str | None:
    code = str(code or "").strip().upper()
    return CHARTER_OPERATORS.get(code) or ATOC_OPERATOR_NAMES.get(code)


def _candidate_uids(store, day: str) -> list[str]:
    with store._connect() as conn:
        return [row[0] for row in conn.execute(
            """SELECT DISTINCT train_uid FROM schedules
               WHERE (start_date IS NULL OR start_date='' OR start_date<=?)
                 AND (end_date IS NULL OR end_date='' OR end_date>=?)
                 AND (UPPER(SUBSTR(TRIM(signalling_id),1,2)) IN ('1Z','5Z')
                      OR UPPER(TRIM(atoc_code)) IN ('LS','WR','TY'))""",
            (day, day),
        )]


def _kind(headcode: str, charter: bool) -> str | None:
    """What a booked special is, or None when it is not one worth listing."""
    if headcode.startswith("1"):
        return "railtour" if charter else "special"
    if headcode.startswith("5") and charter:
        return "empty coaches"
    if headcode.startswith("0") and charter:
        return "locomotive move"
    return None


def specials_on(store, running_date: date) -> list[dict]:
    """Every special booked to run on ``running_date``, earliest first."""
    rows = store.effective_rows(running_date, train_uids=_candidate_uids(store, running_date.isoformat()))
    found = []
    codes: set[str] = set()
    timed = []
    for row in rows:
        headcode = str(row["signalling_id"] or "").strip().upper()
        operator = _operator_name(row["atoc_code"])
        charter = str(row["atoc_code"] or "").strip().upper() in CHARTER_OPERATORS
        # A 1Z by Northern or Avanti is an extra on its own route, not a tour.
        if not charter and _everyday_operator(operator):
            continue
        kind = _kind(headcode, charter)
        if kind is None:
            continue
        locations = [loc for loc in store.timed_locations(row, running_date) if _when(loc)]
        if len(locations) < 2:
            continue
        timed.append((row, headcode, operator, kind, locations))
        codes.update(str(loc.get("tiploc_code") or "").strip().upper() for loc in locations)
    # One tour sometimes stands in the timetable twice under two ids (a short-
    # notice VSTP copy beside the original): keep the newer one.
    chosen: dict[tuple, tuple] = {}
    for entry in timed:
        row, headcode, _, _, locations = entry
        key = (headcode, locations[0].get("tiploc_code"), locations[-1].get("tiploc_code"))
        rank = (row["source"] == "VSTP", str(row["start_date"] or ""), int(row["id"]))
        if key not in chosen or rank > chosen[key][0]:
            chosen[key] = (rank, entry)
    timed = [entry for _, entry in chosen.values()]
    places = store.location_geography(codes)
    for row, headcode, operator, kind, locations in timed:
        calls = []
        for loc in locations:
            code = str(loc.get("tiploc_code") or "").strip().upper()
            place = places.get(code) or {}
            at, passes = _when(loc)
            calls.append({
                "tiploc": code, "name": _tidy(place.get("name") or code),
                "lat": place.get("lat"), "lon": place.get("lon"), "at": at.isoformat(),
                "time": at.strftime("%H:%M"), "passes": passes,
            })
        found.append({
            "uid": str(row["train_uid"]).strip(), "headcode": headcode, "operator": operator, "kind": kind,
            "origin": calls[0]["name"], "destination": calls[-1]["name"],
            "departs": calls[0]["time"], "arrives": calls[-1]["time"], "starts_at": calls[0]["at"], "ends_at": calls[-1]["at"],
            "calls": calls,
        })
    found.sort(key=lambda s: s["starts_at"])
    return found


def _when(loc: dict) -> tuple[datetime, bool] | None:
    """When the train is booked at a location, and whether it only passes.
    Specials often carry working times only (no public ones)."""
    for kind in ("departure", "pass", "arrival"):
        at = loc.get(f"_{kind}_at") or loc.get(f"_working_{kind}_at")
        if at:
            return at, kind == "pass"
    return None


def _tidy(name: str) -> str:
    """'CREWE' -> 'Crewe', 'HELLIFIELD' -> 'Hellifield'; mixed case is left alone."""
    from .rail_league import place
    return place(name)


def describe(special: dict, steam_live: bool = False) -> str:
    """'Railtour by West Coast Railways, often steam' (or 'Steam railtour' when seen live)."""
    if steam_live:
        return f"Steam {special['kind']}" + (f" by {special['operator']}" if special.get("operator") else "")
    what = special["kind"].capitalize()
    by = f" by {special['operator']}" if special.get("operator") else ""
    often = ", often steam" if special["kind"] in {"railtour", "locomotive move"} and special.get("operator") in CHARTER_OPERATORS.values() else ""
    return f"{what}{by}{often}"


def passing_near(specials: list[dict], lat: float, lon: float, radius_miles: float, *,
                 after: datetime | None = None) -> list[dict]:
    """Each special's closest booked point within ``radius_miles``, soonest first.
    Points already passed (before ``after``) are left out."""
    radius = max(1.0, min(float(radius_miles), MAX_RADIUS_MILES))
    near = []
    for special in specials:
        best = None
        for call in special["calls"]:
            if not isinstance(call.get("lat"), (int, float)) or not isinstance(call.get("lon"), (int, float)):
                continue
            if after is not None and datetime.fromisoformat(call["at"]) < after:
                continue
            miles = _miles(lat, lon, call["lat"], call["lon"])
            if miles <= radius and (best is None or miles < best[0]):
                best = (miles, call)
        if best:
            miles, call = best
            near.append({**{k: v for k, v in special.items() if k != "calls"},
                         "near": {"name": call["name"], "time": call["time"], "at": call["at"], "passes": call["passes"],
                                  "miles": round(miles, 1), "lat": call["lat"], "lon": call["lon"]}})
    near.sort(key=lambda s: s["near"]["at"])
    return near


def public(special: dict) -> dict[str, Any]:
    """What the app needs: no long list of every junction."""
    stops = [c for c in special["calls"] if not c["passes"]]
    return {**{k: v for k, v in special.items() if k != "calls"}, "describe": describe(special),
            "stops": [{"name": c["name"], "time": c["time"]} for c in stops][:30]}
