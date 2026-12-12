"""The live TV screen (/tv): a 1920x1080 page made to be streamed 24/7.

Two feeds, both cheap and cached in main.py:

* ``snapshot``: the headline numbers, the rotating panels and the news line
  along the bottom, from facts the site already works out (rail league,
  sky league, the UK overview) plus the per-operator status rows;
* ``positions``: trains and aircraft inside the map's current view, as
  compact rows, so one browser can draw them without the full live socket.
"""
from __future__ import annotations

from datetime import datetime

# The areas the map moves between, about 40 seconds each: name, centre, zoom.
AREAS = [
    {"name": "London", "lat": 51.51, "lon": -0.12, "zoom": 9.6},
    {"name": "Birmingham and the West Midlands", "lat": 52.48, "lon": -1.90, "zoom": 9.3},
    {"name": "Manchester and Liverpool", "lat": 53.44, "lon": -2.60, "zoom": 9.0},
    {"name": "Leeds, Sheffield and York", "lat": 53.70, "lon": -1.40, "zoom": 8.9},
    {"name": "Glasgow and Edinburgh", "lat": 55.90, "lon": -3.70, "zoom": 8.8},
    {"name": "Newcastle and the North East", "lat": 54.90, "lon": -1.60, "zoom": 9.2},
    {"name": "Bristol and South Wales", "lat": 51.50, "lon": -3.00, "zoom": 8.9},
    {"name": "The East Midlands", "lat": 52.80, "lon": -1.30, "zoom": 9.2},
    {"name": "Heathrow and Gatwick skies", "lat": 51.33, "lon": -0.30, "zoom": 9.0},
    {"name": "All of Great Britain", "lat": 54.40, "lon": -3.20, "zoom": 5.6},
]

MAX_POSITIONS = 6000


def _n(value) -> str:
    return f"{int(value):,}"


def _late(delay) -> bool:
    return isinstance(delay, (int, float)) and delay >= 5


def positions(items, bbox: tuple[float, float, float, float]) -> list[list]:
    """Trains and aircraft inside ``bbox`` (west, south, east, north).

    Rows: ``["t", lat, lon, delay or None, headcode]`` for a train and
    ``["a", lat, lon, heading, flag]`` for an aircraft, where flag is
    "m" (military), "e" (emergency), "s" (special) or "".
    """
    west, south, east, north = bbox
    out: list[list] = []
    for item in items:
        if not (south <= item.lat <= north and west <= item.lon <= east):
            continue
        if item.type == "train":
            if getattr(item, "cancelled_at", None):
                continue
            out.append(["t", round(item.lat, 4), round(item.lon, 4), item.delay_minutes, item.headcode or item.name or ""])
        elif item.type == "aircraft":
            subtype = str(getattr(item, "cool_subtype", "") or "")
            flag = ("e" if getattr(item, "emergency", None) and str(item.emergency).lower() not in {"none", ""}
                    else "m" if subtype.startswith("military") or subtype in {"combat-aircraft", "bomber"}
                    else "s" if (getattr(item, "cool_score", 0) or 0) >= 60 else "")
            out.append(["a", round(item.lat, 4), round(item.lon, 4), round(item.heading or item.bearing or 0), flag])
        if len(out) >= MAX_POSITIONS:
            break
    return out


def _operators(rows: list[dict]) -> list[dict]:
    """Operators with enough trains reporting, worst first, for the bar panel."""
    found = []
    for row in rows:
        running = int(row.get("running") or 0)
        if running < 8:
            continue
        late, cancelled = int(row.get("late") or 0), int(row.get("cancelled") or 0)
        found.append({"operator": row["operator"], "running": running,
                      "on_time": round(100 * max(0, running - late - cancelled) / running),
                      "average_delay": row.get("average_delay") or 0})
    return sorted(found, key=lambda r: (r["on_time"], -r["running"]))[:9]


def passenger(headcode) -> bool:
    """Class 1, 2 and 9 headcodes carry passengers; 5 is an empty train, most
    others freight or engineering, which viewers are not waiting for."""
    return str(headcode or "")[:1] in {"1", "2", "9"}


def _delayed(rows: list[dict]) -> list[dict]:
    """The most delayed passenger trains running now, across every operator."""
    from .rail_league import MAX_BELIEVABLE_DELAY, place
    trains = []
    for row in rows:
        for train in row.get("worst") or []:
            if train.get("cancelled") or not train.get("delay_minutes") or not passenger(train.get("name")):
                continue
            if train["delay_minutes"] > MAX_BELIEVABLE_DELAY:
                continue
            trains.append({"train": train.get("name") or "", "operator": row["operator"],
                           "destination": place(train.get("destination")), "minutes": int(train["delay_minutes"])})
    return sorted(trains, key=lambda t: -t["minutes"])[:7]


def _sky_rows(sky: dict) -> list[dict]:
    rows = []
    star = sky.get("star")
    if star:
        rows.append({"label": "Star of the sky", "text": f"{star.get('model_name') or star.get('model') or star.get('name')}",
                     "detail": star.get("region") or ""})
    highest = sky.get("highest")
    if highest and highest.get("altitude_ft"):
        rows.append({"label": "Highest", "text": f"{_n(highest['altitude_ft'])} ft",
                     "detail": highest.get("model_name") or highest.get("model") or highest.get("name") or ""})
    fastest = sky.get("fastest")
    if fastest and fastest.get("speed_kt"):
        rows.append({"label": "Fastest", "text": f"{_n(fastest['speed_kt'])} knots",
                     "detail": fastest.get("model_name") or fastest.get("model") or fastest.get("name") or ""})
    airline = sky.get("busiest_airline")
    if airline:
        rows.append({"label": "Busiest airline", "text": airline["operator"], "detail": f"{airline['count']} aircraft up"})
    if sky.get("military"):
        rows.append({"label": "Military", "text": f"{sky['military']} aircraft", "detail": "tankers, transports and fast jets"})
    return rows


def ticker(rail: dict, sky: dict, uk: dict, delayed: list[dict]) -> list[str]:
    """Plain sentences for the line along the bottom, most telling first."""
    lines = []
    if rail.get("running"):
        lines.append(f"{rail.get('percent_on_time')}% of {_n(rail['running'])} trains are on time or under 5 minutes late.")
    worst = rail.get("worst_operator")
    if worst:
        lines.append(f"{worst['operator']} is having the hardest time: {worst['percent_late']}% of its trains late, "
                     f"{worst['average_delay']} minutes on average.")
    biggest = delayed[0] if delayed else None
    if biggest:
        to = f" to {biggest['destination']}" if biggest.get("destination") else ""
        lines.append(f"Biggest delay: {biggest['operator']} {biggest['train']}{to}, {biggest['minutes']} minutes late.")
    stretch = rail.get("worst_stretch")
    if stretch:
        lines.append(f"Slowest stretch of line: {stretch['from']} to {stretch['to']}, trains {stretch['average_delay']} minutes late on average.")
    best = rail.get("best_operator")
    if best and best.get("running"):
        lines.append(f"Best on the rails: {best['operator']}, {100 - best['percent_late']}% on time.")
    if rail.get("cancelled"):
        lines.append(f"{rail['cancelled']} train{'s' if rail['cancelled'] != 1 else ''} cancelled right now.")
    if sky.get("up"):
        lines.append(f"{_n(sky['up'])} aircraft in the sky over the UK.")
    star = sky.get("star")
    if star:
        from .sky_league import _article
        model = star.get("model_name") or star.get("model") or "special aircraft"
        lines.append(f"Look up: {_article(model)} {model} over {star.get('region') or 'the UK'}.")
    for row in uk.get("rows") or []:
        if row.get("label") in {"ROADS", "FLOODS", "WEATHER"} and row.get("headline"):
            lines.append(row["headline"][:1].upper() + row["headline"][1:] + ".")
    return lines or ["Live trains, aircraft and disruption across the UK."]


def snapshot(rail: dict, sky: dict, uk: dict, operator_rows: list[dict], now: datetime) -> dict:
    delayed = _delayed(operator_rows)
    roads = next((r for r in uk.get("rows") or [] if r.get("label") == "ROADS"), None)
    floods = next((r for r in uk.get("rows") or [] if r.get("label") == "FLOODS"), None)
    return {
        "at": now.isoformat(timespec="seconds"),
        "tiles": {
            "trains": {"big": _n(rail.get("running") or 0), "label": "trains running",
                       "detail": f"{rail.get('percent_on_time')}% on time · {rail.get('cancelled') or 0} cancelled"
                       if rail.get("running") else "Waiting for the railway feeds"},
            "sky": {"big": _n(sky.get("up") or 0), "label": "aircraft in the sky",
                    "detail": f"{sky.get('military') or 0} military · {sky.get('rare') or 0} rare or unusual"},
            "on_time": {"big": f"{rail.get('percent_on_time') or 0}", "unit": "%", "label": "on time",
                        "detail": f"{_n(rail.get('late') or 0)} trains 5+ minutes late"},
        },
        "operators": _operators(operator_rows),
        "delayed": delayed,
        "sky_rows": _sky_rows(sky),
        "disruption": [r for r in (roads, floods) if r],
        "ticker": ticker(rail, sky, uk, delayed),
        "areas": AREAS,
    }
