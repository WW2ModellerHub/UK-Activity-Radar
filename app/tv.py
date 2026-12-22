"""The live TV screen (/tv): a full-screen map made to be streamed 24/7.

The screen goes where something is happening and says why: a cluster of late
trains, a military jet, a flood warning, heavy rain. On a quiet day it tours
the big cities. Each stop is a *scene*:

    {"key", "kind", "place", "lat", "lon", "zoom", "layers", "kicker", "why",
     "stats": [{"value", "label", "tone"}], "list_title", "list": [{"main", "sub", "value", "tone"}],
     "rain": bool, "marks": [{"lat", "lon", "label", "tone"}], "score"}

``scenes`` ranks them; ``positions`` feeds the map the vehicles in view.
Everything is worked out from data already held in memory, at most once a
minute (cached in main.py).
"""
from __future__ import annotations

import copy
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from .tv_facts import LINES, MARKS, PHOTOS, TYPE_FACTS, place_fact

MAX_POSITIONS = 6000
LATE = 5                  # minutes: "late" everywhere on the site
NEWS = 50                 # a scene scoring this or more is news, not the tour
SHOWN = 12                # scenes in each list sent to the screen (plus one of each kind)

# Places the screen can visit: the big stations' cities. crs: the main station
# whose next departures a train scene shows.
PLACES = [
    {"place": "London", "lat": 51.515, "lon": -0.12, "zoom": 10.2, "km": 22, "crs": "WAT", "station": "London Waterloo"},
    {"place": "Birmingham", "lat": 52.478, "lon": -1.90, "zoom": 10.6, "km": 16, "crs": "BHM"},
    {"place": "Manchester", "lat": 53.477, "lon": -2.235, "zoom": 10.6, "km": 16, "crs": "MAN"},
    {"place": "Leeds", "lat": 53.795, "lon": -1.548, "zoom": 10.6, "km": 16, "crs": "LDS"},
    {"place": "Glasgow", "lat": 55.86, "lon": -4.25, "zoom": 10.6, "km": 16, "crs": "GLC"},
    {"place": "Edinburgh", "lat": 55.952, "lon": -3.19, "zoom": 10.8, "km": 14, "crs": "EDB"},
    {"place": "Liverpool", "lat": 53.407, "lon": -2.978, "zoom": 10.8, "km": 14, "crs": "LIV"},
    {"place": "Newcastle", "lat": 54.968, "lon": -1.617, "zoom": 10.8, "km": 14, "crs": "NCL"},
    {"place": "Bristol", "lat": 51.449, "lon": -2.581, "zoom": 10.8, "km": 14, "crs": "BRI"},
    {"place": "Cardiff", "lat": 51.476, "lon": -3.179, "zoom": 10.8, "km": 14, "crs": "CDF"},
    {"place": "Sheffield", "lat": 53.378, "lon": -1.462, "zoom": 10.8, "km": 14, "crs": "SHF"},
    {"place": "Nottingham", "lat": 52.947, "lon": -1.146, "zoom": 10.8, "km": 14, "crs": "NOT"},
    {"place": "Reading", "lat": 51.459, "lon": -0.972, "zoom": 10.8, "km": 14, "crs": "RDG"},
    {"place": "York", "lat": 53.958, "lon": -1.093, "zoom": 10.8, "km": 14, "crs": "YRK"},
    {"place": "Southampton", "lat": 50.907, "lon": -1.414, "zoom": 10.8, "km": 14, "crs": "SOU"},
    {"place": "Brighton", "lat": 50.829, "lon": -0.141, "zoom": 10.8, "km": 14, "crs": "BTN"},
    {"place": "Leicester", "lat": 52.632, "lon": -1.125, "zoom": 10.8, "km": 14, "crs": "LEI"},
    {"place": "Exeter", "lat": 50.729, "lon": -3.543, "zoom": 10.8, "km": 14, "crs": "EXD"},
    {"place": "Norwich", "lat": 52.627, "lon": 1.307, "zoom": 10.8, "km": 14, "crs": "NRW"},
    {"place": "Aberdeen", "lat": 57.144, "lon": -2.099, "zoom": 10.8, "km": 14, "crs": "ABD"},
]
AIRPORTS = [
    # "feet": the airfield's height above the sea, which a plane's altitude
    # counts from: a plane on Stansted's runway reads about 350 ft.
    {"place": "Heathrow", "lat": 51.470, "lon": -0.454, "zoom": 10.4, "km": 30, "feet": 83},
    {"place": "Gatwick", "lat": 51.153, "lon": -0.182, "zoom": 10.4, "km": 28, "feet": 202},
    {"place": "Manchester Airport", "lat": 53.354, "lon": -2.275, "zoom": 10.4, "km": 28, "feet": 257},
    {"place": "Stansted", "lat": 51.885, "lon": 0.235, "zoom": 10.4, "km": 26, "feet": 348},
    {"place": "Edinburgh Airport", "lat": 55.950, "lon": -3.372, "zoom": 10.4, "km": 26, "feet": 135},
    {"place": "Birmingham Airport", "lat": 52.454, "lon": -1.748, "zoom": 10.4, "km": 26, "feet": 341},
]
ON_RUNWAY_FEET = 200        # this close above the airfield, and on it: taking off or touching down
_MILITARY = ("military", "combat-aircraft", "bomber", "airborne-surveillance", "intelligence-aircraft", "maritime-patrol")


def _n(value) -> str:
    return f"{int(value):,}"


def _km(lat1, lon1, lat2, lon2) -> float:
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return 6371 * math.hypot(x, math.radians(lat2 - lat1))


def _near(items, lat, lon, km):
    # A cheap box test first: most of 20,000 vehicles are nowhere near.
    dlat, dlon = km / 111, km / (111 * math.cos(math.radians(lat)))
    return [i for i in items if abs(i.lat - lat) <= dlat and abs(i.lon - lon) <= dlon and _km(i.lat, i.lon, lat, lon) <= km]


def passenger(headcode) -> bool:
    """Class 1, 2 and 9 headcodes carry passengers; 5 is an empty train, most
    others freight or engineering, which viewers are not waiting for."""
    return str(headcode or "")[:1] in {"1", "2", "9"}


def _plural(n: int, word: str) -> str:
    if word == "aircraft":
        return f"{n:,} aircraft"
    return f"{n:,} {word}{'' if n == 1 else 'es' if word.endswith('s') else 's'}"


def _nearest_place(lat, lon) -> str:
    """'over Leeds' or '40 km east of Nottingham'."""
    best = min(PLACES, key=lambda p: _km(lat, lon, p["lat"], p["lon"]))
    distance = _km(lat, lon, best["lat"], best["lon"])
    if distance < 20:
        return f"over {best['place']}"
    angle = math.degrees(math.atan2((lon - best["lon"]) * math.cos(math.radians(lat)), lat - best["lat"])) % 360
    way = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][round(angle / 45) % 8]
    return f"{round(distance / 5) * 5:.0f} km {way} of {best['place']}"


def _anchor(lat, lon) -> dict | None:
    """The nearest city when it is more than 25 km away: the map widens to
    show it too, so a plane over the sea still has land beside it."""
    best = min(PLACES, key=lambda p: _km(lat, lon, p["lat"], p["lon"]))
    return {"lat": best["lat"], "lon": best["lon"], "place": best["place"]} if _km(lat, lon, best["lat"], best["lon"]) > 25 else None


def _worth_a_scene(item) -> bool:
    """Flying, with a height, a speed and a name people know. A glider parked
    at an airfield (2 knots, no height) or a bare hex code is no story."""
    from .collectors.adsb_lol import _type_name
    altitude, speed = getattr(item, "altitude_ft", None), getattr(item, "speed", None)
    if str(getattr(item, "emergency", "") or "").lower() not in {"", "none"}:
        return bool(altitude)
    named = item.aircraft_model or _type_name(item.aircraft_type_code)
    callsign = str(item.name or "")
    return (bool(altitude) and altitude > 300 and bool(speed) and speed >= 60 and bool(named)
            and not callsign.lower().startswith(("special aircraft", "aircraft ")))


def _flag(item) -> str:
    """"e" emergency squawk, "m" military, "s" special, "" otherwise."""
    if str(getattr(item, "emergency", "") or "").lower() not in {"", "none"}:
        return "e"
    subtype = str(getattr(item, "cool_subtype", "") or "")
    if subtype.startswith(_MILITARY):
        return "m"
    return "s" if (getattr(item, "cool_score", 0) or 0) >= 60 else ""


def _plane_name(item) -> str:
    """A name people know, never a bare type code: 'F2TH' means nothing on screen."""
    from .collectors.adsb_lol import _type_name
    named = item.aircraft_model or _type_name(item.aircraft_type_code)
    if named:
        return named
    return f"aircraft ({item.aircraft_type_code})" if item.aircraft_type_code else "aircraft"


def _feet(item) -> str:
    alt = getattr(item, "altitude_ft", None)
    return f"{_n(round(alt, -2))} ft" if alt else ""


# --- positions ------------------------------------------------------------

# What the feed's reader calls an aircraft with no callsign and no registration.
_NO_NAME = re.compile(r"^(?:special aircraft|aircraft) ~?[0-9a-f]{6}$", re.I)


def unidentified(item) -> bool:
    """A blip that says it is military and nothing else: no callsign,
    registration, type, height or speed.

    Its place is a guess. When a plane does not share its position, the feed
    can put it at the rough middle of what the ground receiver that heard it
    covers (readsb's "mode_s" type, "no position transmitted"), so it stands
    still, then turns up somewhere else: 31 places in 110 minutes on 16
    December. Drawn as a plane it said something untrue; the TV shows a "?"."""
    if not _NO_NAME.match(str(item.name or "")) or item.aircraft_model or item.aircraft_type_code:
        return False
    if getattr(item, "position_source", None) == "Mode S":
        return True
    return (str(item.name).lower().startswith("special") and getattr(item, "altitude_ft", None) is None
            and getattr(item, "speed", None) is None and getattr(item, "status", None) != "On ground")


def _label(name) -> str:
    """A plane's map label, whole words only: 'HM Coastguard G-MCGY' is
    'Coastguard', never 'HM Coastgu'. One with no name has no label: 'Aircraft
    4259D2' tells nobody anything."""
    text = re.sub(r"^HM\s+", "", str(name or "").strip())
    if _NO_NAME.match(text):
        return ""
    if len(text) <= 16:
        return text
    words, out = text.split(), ""
    for word in words:
        if len(f"{out} {word}".strip()) > 16:
            break
        out = f"{out} {word}".strip()
    return out or text[:16]


# The plane feed reads the UK in four regions, one after another, so a plane's
# last report can be a few minutes old. Up to this age it is carried on along
# its track at its speed to where it is now, rather than dropped from the sky.
PLANE_CARRY_SECONDS = 300

# A plane coming down low is about to land, and the feed loses it on the
# ground: it is carried on only until it would be down, its height coming down
# with it, then it has landed. Carried on at its speed, a Ryanair last read
# 400 ft up a mile out of Stansted flew on over the runway and out the far
# side, and the approach drew it back out on its way in.
# From 4,000 ft: with readings minutes old, one last read at 2,100 ft was flown
# on past Heathrow to Windsor, still at 2,100 ft and "next to land".
LANDING_FT = 4000
STEEPEST_FPM = 1000        # a steeper reading is a moment's dip: the time down is worked out at no more than this


def _sink_fpm(item) -> float | None:
    """How fast a plane low and coming down is sinking (ft a minute), or None."""
    alt, rate = getattr(item, "altitude_ft", None), getattr(item, "vertical_rate_fpm", None)
    if not isinstance(alt, (int, float)) or not isinstance(rate, (int, float)) or not 0 < alt <= LANDING_FT or rate > -300:
        return None
    return min(-rate, STEEPEST_FPM)


def down_after(item) -> float | None:
    """Seconds after its last report that a plane coming down low reaches the ground, or None."""
    sink = _sink_fpm(item)
    return item.altitude_ft / sink * 60 if sink else None


def _age(item, now: datetime) -> float | None:
    updated = getattr(item, "last_updated", None)
    return None if updated is None else (now - updated).total_seconds()


def landed_by(item, now: datetime) -> bool:
    """Coming down low when last read, and down on the ground by now."""
    age, down = _age(item, now), down_after(item)
    return age is not None and down is not None and age > down


def height_now(item, now: datetime):
    """Its height now: one coming down low still coming down, others as last read."""
    alt, age, sink = getattr(item, "altitude_ft", None), _age(item, now), _sink_fpm(item)
    if sink is None or not age or age <= 0:
        return alt
    return max(0.0, alt - sink * age / 60)


def as_now(item, now: datetime):
    """The plane moved on to where it is now, or None when it is down or too long
    unheard of. One read just now is returned as it is."""
    age = _age(item, now)
    if age is None or age <= 0:
        return item
    at = plane_now(item, now)
    if at is None:
        return None
    moved = copy.copy(item)
    moved.altitude_ft = height_now(item, now)
    moved.lat, moved.lon = at
    moved.last_updated = now
    return moved


def plane_now(item, now: datetime) -> tuple[float, float] | None:
    """Where a plane is now, from its last report; None when too old to show,
    or when it came down to land and is on the ground by now."""
    age = _age(item, now)
    if age is None:
        return item.lat, item.lon
    if age > PLANE_CARRY_SECONDS or landed_by(item, now):
        return None
    speed = getattr(item, "speed", None)
    track = item.bearing if getattr(item, "bearing", None) is not None else getattr(item, "heading", None)
    if age <= 0 or not speed or speed < 60 or track is None or getattr(item, "speed_unit", "kt") not in (None, "kt"):
        return item.lat, item.lon
    km = speed * 1.852 * age / 3600
    lat = item.lat + km / 111.2 * math.cos(math.radians(track))
    lon = item.lon + km / (111.2 * max(0.2, math.cos(math.radians(item.lat)))) * math.sin(math.radians(track))
    return lat, lon


def positions(items, bbox: tuple[float, float, float, float], kinds: str = "ta", now: datetime | None = None,
              trails=None) -> list[list]:
    """Vehicles inside ``bbox`` (west, south, east, north), compact rows:

    * train ``["t", lat, lon, delay or None, headcode]``
    * aircraft ``["a", lat, lon, heading, flag, callsign, altitude ft or None,
      ground speed kt or None, 1 climbing / -1 descending / 0 level]``; the flag is
      ``_flag``'s, or "u" for an ``unidentified`` one, whose place is a guess
    * bus ``["b", lat, lon, delay or None, route]``

    With ``trails`` (a tv_trails.TrailBook), each train and aircraft row ends
    with where it has been: a flat [lat, lon, ...] list, oldest first.
    """
    west, south, east, north = bbox
    out: list[list] = []
    for item in items:
        if not (south <= item.lat <= north and west <= item.lon <= east):
            continue
        if item.type == "train" and "t" in kinds:
            if getattr(item, "cancelled_at", None):
                continue
            out.append(["t", round(item.lat, 4), round(item.lon, 4), item.delay_minutes, item.headcode or item.name or ""])
            if trails is not None:
                out[-1].append(trails.trail(item.id))
        elif item.type in {"aircraft", "sar"} and "a" in kinds:
            at = plane_now(item, now or datetime.now(timezone.utc))
            if at is None:
                continue
            alt = height_now(item, now or datetime.now(timezone.utc))
            speed, rate = getattr(item, "speed", None), getattr(item, "vertical_rate_fpm", None) or 0
            out.append(["a", round(at[0], 4), round(at[1], 4), round(item.heading or item.bearing or 0),
                        "u" if unidentified(item) and _flag(item) != "e" else _flag(item),
                        _label(item.name), round(alt) if alt else None,
                        round(speed) if speed is not None and getattr(item, "speed_unit", "kt") in (None, "kt") else None,
                        1 if rate >= 400 else -1 if rate <= -400 else 0])
            if trails is not None:
                out[-1].append(trails.trail(item.id))
        elif item.type == "bus" and "b" in kinds:
            out.append(["b", round(item.lat, 4), round(item.lon, 4), item.delay_minutes, (item.route or "")[:6]])
        if len(out) >= MAX_POSITIONS:
            break
    return _one_each(out)


def _one_each(rows: list[list]) -> list[list]:
    """One row per aircraft. The same aircraft can come from two feeds under
    two names (a rescue helicopter as "HLE85" and as "Coastguard"): two
    flying in the same spot at the same height and speed are one, and the
    one with a flag or a name, not a bare callsign, is kept."""
    planes = [r for r in rows if r[0] == "a"]
    if len(planes) < 2:
        return rows
    drop = set()
    for i, a in enumerate(planes):
        if id(a) in drop or a[6] is None or not a[7] or a[7] < 30:      # parked planes sit side by side
            continue
        for b in planes[i + 1:]:
            if (id(b) not in drop and b[6] is not None and b[7] and abs(a[6] - b[6]) <= 100 and abs(a[7] - b[7]) <= 3
                    and _km(a[1], a[2], b[1], b[2]) <= 0.5):
                named = lambda r: (bool(r[4]), " " in r[5] or not any(ch.isdigit() for ch in r[5]))
                drop.add(id(a) if named(b) > named(a) else id(b))
    return [r for r in rows if id(r) not in drop]


# --- scenes ---------------------------------------------------------------

def _local_trains(trains: list, lat: float, lon: float, km: float) -> dict:
    """On time and late among the trains near a place, and the worst few."""
    from .rail_league import place as tidy
    near = [t for t in _near(trains, lat, lon, km) if not getattr(t, "cancelled_at", None)]
    known = [t for t in near if isinstance(t.delay_minutes, (int, float))]
    late = sorted((t for t in known if t.delay_minutes >= LATE and passenger(t.headcode)), key=lambda t: -t.delay_minutes)
    on_time = round(100 * (len(known) - sum(1 for t in known if t.delay_minutes >= LATE)) / len(known)) if known else None
    return {"count": len(near), "on_time": on_time, "late": len(late), "rows": [
        {"main": f"{t.headcode or ''} to {tidy(t.destination) or 'unknown'}".strip(), "sub": t.operator or "",
         "value": f"+{round(t.delay_minutes)} min", "tone": "bad" if t.delay_minutes >= 15 else "late"} for t in late[:3]]}


def _on_time_stat(local: dict) -> dict:
    value = local["on_time"]
    return {"value": f"{value}%" if value is not None else "–", "label": f"of {local['count']} trains on time",
            "tone": "good" if (value or 0) >= 85 else "late" if (value or 0) >= 70 else "bad"}


TRAINS_MIN = 3          # fewer trains than this in view: no train scene there


def _train_scene(place: dict, trains: list) -> dict:
    near = [t for t in _near(trains, place["lat"], place["lon"], place["km"]) if not getattr(t, "cancelled_at", None)]
    known = [t for t in near if isinstance(t.delay_minutes, (int, float))]
    late = [t for t in known if t.delay_minutes >= LATE and passenger(t.headcode)]
    very = [t for t in late if t.delay_minutes >= 15]
    on_time = round(100 * (len(known) - sum(1 for t in known if t.delay_minutes >= LATE)) / len(known)) if known else None
    from .rail_league import place as tidy
    worst = sorted(late, key=lambda t: -t.delay_minutes)[:4]
    if len(very) >= 3:
        why = f"{len(very)} trains running 15+ minutes late around {place['place']}"
    elif len(late) >= 5:
        why = f"{len(late)} trains running late around {place['place']}"
    elif on_time is not None and on_time >= 95 and len(known) >= 15:
        why = f"Trains around {place['place']} are running well: {on_time}% on time"
    else:
        why = f"Checking in on the trains around {place['place']}"
    rows = [{"main": f"{t.headcode or ''} to {tidy(t.destination) or 'unknown'}".strip(), "sub": t.operator or "",
             "value": f"+{round(t.delay_minutes)} min", "tone": "bad" if t.delay_minutes >= 15 else "late"} for t in worst]
    list_title = "Most delayed nearby"
    score = len(very) * 12 + len(late) * 3 + (20 if on_time is not None and on_time < 70 and len(known) >= 10 else 0)
    return {
        "key": f"trains:{place['place']}", "kind": "trains", "place": place["place"], "lat": place["lat"], "lon": place["lon"],
        "zoom": place["zoom"], "layers": "t", "kicker": f"Trains · {place['place']}", "why": why,
        "stats": [{"value": _n(len(near)), "label": "trains in view"},
                  {"value": f"{on_time}%" if on_time is not None else "–", "label": "on time",
                   "tone": "good" if (on_time or 0) >= 85 else "late" if (on_time or 0) >= 70 else "bad"},
                  {"value": _n(len(late)), "label": "late", "tone": "late" if late else "good"}],
        "list_title": list_title, "list": rows, "crs": place.get("crs"), "count": len(near),
        "station": place.get("station") or place["place"], "score": score,
        # The most delayed ones ringed where they are, with how late.
        "marks": [{"lat": t.lat, "lon": t.lon, "label": f"{t.headcode or ''} +{round(t.delay_minutes)}".strip(),
                   "tone": "bad" if t.delay_minutes >= 15 else "late"} for t in worst],
    }


# The bus feed (the Bus Open Data Service) is England's: Scotland's and
# Wales's city buses are not in it. "5 buses on the road in Edinburgh" was a
# few from England that had crossed the border. A city's bus story needs its
# buses in the feed, and enough of them to be a picture of the city.
NO_BUS_FEED = {"Glasgow", "Edinburgh", "Cardiff", "Aberdeen"}
CITY_BUSES = 20


def _worth_showing(scene: dict) -> bool:
    """A city's buses or an airport with too little in view is an empty map."""
    if scene["kind"] == "buses" and scene["key"] != "national:buses":
        return scene["place"] not in NO_BUS_FEED and scene.get("count", 0) >= CITY_BUSES
    return scene["kind"] != "airport" or scene.get("count", 1) >= 5


def _bus_scene(place: dict, buses: list) -> dict:
    near = _near(buses, place["lat"], place["lon"], place["km"])
    operators = Counter(b.operator for b in near if b.operator and b.operator.lower() not in {"other", "unknown"}).most_common(4)
    routes = Counter(b.route for b in near if b.route)
    busiest = routes.most_common(1)[0] if routes else None
    # Who runs them, when the feed says; otherwise the busiest routes.
    if len(operators) >= 2:
        title, rows = "Who runs them", [{"main": name, "sub": "", "value": _plural(count, "bus"), "tone": ""} for name, count in operators]
    else:
        title, rows = "Busiest routes", [{"main": f"Route {route}", "sub": "", "value": _plural(count, "bus"), "tone": ""}
                                         for route, count in routes.most_common(4) if count >= 2]
    return {
        "key": f"buses:{place['place']}", "kind": "buses", "place": place["place"], "lat": place["lat"], "lon": place["lon"],
        "zoom": place["zoom"] + 0.4, "layers": "b", "kicker": f"Buses · {place['place']}",
        "why": f"{_plural(len(near), 'bus')} on the road in {place['place']} right now",
        "stats": [{"value": _n(len(near)), "label": "buses"}, {"value": _n(len(routes)), "label": "routes running"},
                  {"value": f"Route {busiest[0]}" if busiest else "–",
                   "label": f"busiest, {_plural(busiest[1], 'bus')}" if busiest else "busiest route"}],
        "list_title": title if rows else "", "list": rows,
        "score": 0, "count": len(near),
    }


def bus_national_scene(buses: list) -> dict | None:
    """Every bus on the road in England (the feed's country), and the cities with the most."""
    if len(buses) < 200:
        return None
    cities = sorted(((len(_near(buses, p["lat"], p["lon"], p["km"])), p["place"]) for p in PLACES
                     if p["place"] not in NO_BUS_FEED), reverse=True)
    routes = len({(b.operator, b.route) for b in buses if b.route})
    return {**GB, "key": "national:buses", "kind": "buses", "zoom": 6.0, "layers": "b", "kicker": "Buses across England",
            "why": f"{_n(len(buses))} buses on the road across England right now",
            "stats": [{"value": _n(len(buses)), "label": "buses tracked"}, {"value": _n(routes), "label": "routes running"}],
            "list_title": "Most buses on the road", "list": [{"main": place, "sub": "", "value": _plural(n, "bus"), "tone": ""}
                                                            for n, place in cities[:5] if n],
            "score": 22, "count": len(buses)}


_NOT_AN_OPERATOR = re.compile(r"special[- ]interest|^military\b|unknown|private owner|^rail operator$|^operator [A-Z0-9]{2}$", re.I)


def _operator(name) -> str:
    """Who runs it, or "" when the feed only has a stand-in ("Rail operator")."""
    name = str(name or "").strip()
    return "" if not name or _NOT_AN_OPERATOR.search(name) else name


def _same_subject(a: str, b: str) -> bool:
    """Two lines about the same thing: they share two of their names and
    numbers ("Boeing", "747")."""
    def names(text: str) -> set:
        return {w.lower() for w in re.findall(r"\b(?:[A-Za-z]*\d+[A-Za-z]*|[A-Z][a-z]{3,})\b", text or "")}
    return len(names(a) & names(b)) >= 2


def _plane_scene(item) -> dict:
    flag = _flag(item)
    name = _plane_name(item)
    where = _nearest_place(item.lat, item.lon)
    # The feed fills a missing operator with a category ("Military /
    # special-interest aircraft"): not who flies it, so not shown as if it were.
    who = item.operator if item.operator and not _NOT_AN_OPERATOR.search(item.operator) else ""
    if flag == "e":
        why = f"Emergency squawk {item.emergency}: {name} {where}"
    elif item.type == "sar" or "coastguard" in f"{item.name} {item.operator}".lower():
        why = f"Search and rescue: {name} {where}"
    elif flag == "m":
        why = f"Military {name} {where}" if name.startswith("aircraft") else f"Military: {name} {where}"
    else:
        why = f"Look up: {name} {where}"
    explanation = (getattr(item, "cool_explanation", None) or "").strip()
    fact = TYPE_FACTS.get(str(item.aircraft_type_code or "").upper(), "")
    return {
        "key": f"plane:{item.id}", "kind": "planes", "place": where.removeprefix("over "), "lat": item.lat, "lon": item.lon, "zoom": 9.4,
        "anchor": _anchor(item.lat, item.lon), "photo": item.id,
        "layers": "a", "kicker": "In the sky", "why": why, "follow": item.id,
        "stats": [{"value": _feet(item) or "–", "label": "altitude"},
                  {"value": f"{round(item.speed)} kt" if getattr(item, "speed", None) else "–", "label": "speed"},
                  {"value": item.name or "–", "label": "callsign"}],
        # Each line says something new: the title already names the type, so
        # the list starts with who flies it; and a description of the type
        # under a "Did you know?" about it ("Boeing 747 jumbo jet, now rare"
        # over "The Boeing 747 first flew in 1969 ... the Jumbo Jet") is left out.
        "list_title": "About this aircraft",
        "list": [r for r in ({"main": who, "sub": "", "value": "", "tone": ""} if who else None,
                             {"main": explanation[:110], "sub": "", "value": "", "tone": ""}
                             if explanation and not _same_subject(explanation, fact) else None,
                             {"main": f"From {item.origin}" if item.origin else "", "sub": f"To {item.destination}" if item.destination else "",
                              "value": "", "tone": ""} if item.origin or item.destination else None) if r],
        "fact": fact,
        "score": {"e": 90, "m": 60, "s": 45}.get(flag, 30) + min(20, (item.cool_score or 0) // 5),
        # Military aircraft are up most evenings: in the tour, not breaking news.
        **({"breaking": "Emergency squawk", "urgent": True} if flag == "e" else {}),
        "link": f"/live/{item.id}",
    }


def _above_airport(a, airport: dict) -> str:
    """A plane's height as people mean it near an airport: above the ground
    there, not above the sea. On the airfield and barely above it, it is on
    the runway."""
    above = a.altitude_ft - airport.get("feet", 0)
    if above <= ON_RUNWAY_FEET and _km(a.lat, a.lon, airport["lat"], airport["lon"]) <= 4:
        return "On the runway"
    return f"{_n(max(100, round(above, -2)))} ft up"


def _airport_scene(airport: dict, aircraft: list) -> dict:
    near = _near(aircraft, airport["lat"], airport["lon"], airport["km"])
    low = sorted([a for a in near if a.altitude_ft and a.altitude_ft <= 8000], key=lambda a: a.altitude_ft)
    rows = [{"main": f"{a.name or ''}  {_plane_name(a).removeprefix('aircraft ')}".strip(), "sub": a.operator or "",
             "value": _above_airport(a, airport), "tone": ""} for a in low[:4]]
    runway = sum(1 for a in low if _above_airport(a, airport) == "On the runway")
    return {
        "key": f"airport:{airport['place']}", "kind": "airport", "place": airport["place"], "lat": airport["lat"],
        "lon": airport["lon"], "zoom": airport["zoom"], "layers": "a", "kicker": f"Airport · {airport['place']}",
        "why": f"{_plural(len(low), 'aircraft')} arriving and leaving {airport['place']}",
        "stats": [{"value": _n(len(low)), "label": "below 8,000 ft"}, {"value": _n(len(near)), "label": "aircraft in view"},
                  {"value": _n(runway), "label": "on the runway now"} if runway else
                  {"value": _above_airport(low[0], airport).removesuffix(" up") if low else "–", "label": "lowest, above the airport"}],
        "list_title": "Lowest right now", "list": rows, "score": 10 + len(low), "count": len(low),
    }


def _flood_scene(floods: list, trains: list = ()) -> dict | None:
    """The worst flood warning and the others round it. A flood alert ("be
    prepared") is not news on its own: without a warning there is no scene.
    Only flood areas are listed: a late train nearby is not about the flood."""
    from .uk_now import _FLOOD_LEVELS
    ranked = sorted((f for f in floods if str(f.severity) in _FLOOD_LEVELS), key=lambda f: int(f.severity))
    warnings = [f for f in ranked if str(f.severity) in {"1", "2"}]
    if not warnings:
        return None
    worst = warnings[0]
    near = [f for f in ranked if _km(f.lat, f.lon, worst.lat, worst.lon) <= 40]
    near_warnings = [f for f in near if str(f.severity) in {"1", "2"}]
    near_alerts = len(near) - len(near_warnings)
    details = worst.details or {}
    tone = lambda f: "bad" if str(f.severity) != "3" else "late"
    label = details.get("river") or worst.name
    return {
        "key": f"flood:{worst.id}", "kind": "floods", "place": details.get("county") or _nearest_place(worst.lat, worst.lon).removeprefix("over "),
        "lat": worst.lat, "lon": worst.lon, "zoom": 10.4, "layers": "t", "kicker": "Floods",
        "why": f"{_FLOOD_LEVELS[str(worst.severity)]}: {worst.name}",
        "stats": [{"value": _n(len(near_warnings)), "label": "flood warning within 40 km" if len(near_warnings) == 1
                   else "flood warnings within 40 km", "tone": "bad"},
                  {"value": _n(near_alerts), "label": "flood alert nearby" if near_alerts == 1 else "flood alerts nearby"},
                  {"value": _n(len(warnings)), "label": "warning in force in England" if len(warnings) == 1
                   else "warnings in force in England"}],
        "list_title": "Nearby", "list": [{"main": f.name, "sub": _FLOOD_LEVELS[str(f.severity)], "value": "", "tone": tone(f)}
                                         for f in near[:4]],
        "marks": [{"lat": f.lat, "lon": f.lon, "label": label[:32] if f is worst else "", "tone": tone(f)} for f in near[:30]],
        "score": {"1": 95, "2": 55}[str(worst.severity)] + min(15, len(near_warnings)),
        **({"breaking": "Severe flood warning"} if str(worst.severity) == "1" else {}),
    }


def _weather_scene(warnings: list) -> dict | None:
    from .uk_now import _COLOURS, _weather_kind
    rank = {c: n for n, c in enumerate(_COLOURS)}
    ranked = sorted((w for w in warnings if str(w.severity).title() in rank), key=lambda w: rank[str(w.severity).title()])
    if not ranked:
        return None
    worst = ranked[0]
    colour = str(worst.severity).title()
    return {
        "key": f"weather:{worst.id}", "kind": "weather", "place": _nearest_place(worst.lat, worst.lon).removeprefix("over "),
        "lat": worst.lat, "lon": worst.lon, "zoom": RAIN_ZOOM, "layers": "x", "rain": True, "kicker": "Weather warning",
        "why": f"{colour} warning for {_weather_kind(worst)}", "stats": [
            {"value": _n(len(ranked)), "label": "Met Office warnings", "tone": "bad" if colour != "Yellow" else "late"},
            {"value": colour, "label": "most serious", "tone": "bad" if colour != "Yellow" else "late"}],
        "list_title": "What the Met Office says", "list": [{"main": (worst.subtitle or "")[:160], "sub": "", "value": "", "tone": ""}],
        "score": {"Red": 100, "Amber": 70, "Yellow": 35}[colour],
        **({"breaking": f"{colour} weather warning"} if colour in {"Red", "Amber"} else {}),
    }


def _rain_scene(rain_near, trains: list = ()) -> dict | None:
    """The place with the heaviest rain right now, from the radar."""
    if rain_near is None:
        return None
    found = []
    for place in PLACES:
        rain = rain_near(place["lat"], place["lon"], 20)
        if rain and rain["max_mm_h"] >= 2:
            found.append((rain["max_mm_h"], rain["share"], place))
    if not found:
        return None
    found.sort(key=lambda f: (-f[0], -f[1]))
    rate, share, place = found[0]
    words = "Heavy rain" if rate >= 8 else "Rain"
    local = _local_trains(list(trains), place["lat"], place["lon"], 40)
    return {
        "key": f"rain:{place['place']}", "kind": "rain", "place": place["place"], "lat": place["lat"], "lon": place["lon"],
        "zoom": RAIN_ZOOM, "layers": "t", "rain": True, "kicker": f"Weather · {place['place']}",
        "why": f"{words} over {place['place']}: up to {rate:g} mm an hour",
        "stats": [{"value": f"{rate:g}", "label": "mm/h at its heaviest", "tone": "bad" if rate >= 8 else "late"},
                  _on_time_stat(local), {"value": _n(local["late"]), "label": "trains late", "tone": "late" if local["late"] else "good"}],
        "list_title": "Late trains in the rain" if local["rows"] else "Also wet now",
        "list": local["rows"] or [{"main": p["place"], "sub": "", "value": f"{r:g} mm/h", "tone": ""} for r, _, p in found[1:5]],
        "score": 30 + min(40, int(rate * 3)),
    }


# --- the whole of Britain: zoomed out, no single place --------------------

# The rain radar is one picture of about a kilometre a pixel: closer than
# this, its squares show. tv.js softens what is left.
RAIN_ZOOM = 6.9

GB = {"place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0}


def national_scenes(trains: list, aircraft: list, rain_near, operators: list) -> list[dict]:
    """Zoomed-out scenes: the latest trains, the interesting aircraft and the
    rain across the country, and two data cards (train companies, the day's
    punctuality graph). Each only when it has something to show."""
    found = []
    late = delays_widget(trains, limit=5, where=True)
    if late:
        found.append({**GB, "key": "national:late", "kind": "late", "layers": "t", "kicker": "Across Britain",
                      "why": f"The latest trains in Britain right now: {late[0]['train']}, {late[0]['minutes']} minutes late",
                      "stats": [], "list_title": "Latest trains now",
                      "list": [{"main": d["train"], "sub": d["operator"], "value": f"+{d['minutes']} min",
                                "tone": "bad"} for d in late],
                      # Each train on the list is marked where it is, with how late it is.
                      "marks": [{"lat": d["lat"], "lon": d["lon"], "label": f"{d['train'].split(' ')[0]} +{d['minutes']}", "tone": "bad"}
                                for d in late if isinstance(d.get("lat"), (int, float)) and isinstance(d.get("lon"), (int, float))],
                      "score": 22})
    cool = sorted((a for a in aircraft if _flag(a) and _worth_a_scene(a)),
                  key=lambda a: ("emsx".index(_flag(a) or "x"), -(a.cool_score or 0)))
    if len(cool) >= 2:
        label = {"e": "Emergency", "m": "Military", "s": "Rare or special"}
        found.append({**GB, "key": "national:sky", "kind": "sky", "layers": "a", "kicker": "In the sky now",
                      "why": f"{len(cool)} interesting aircraft over the UK right now",
                      "stats": [], "list_title": "Worth a look",
                      "list": [{"main": _plane_name(a)[:1].upper() + _plane_name(a)[1:], "sub": f"{label[_flag(a)]} · {_nearest_place(a.lat, a.lon)}",
                                "value": _feet(a), "tone": "bad" if _flag(a) == "e" else ""} for a in cool[:5]],
                      # Each one on the list ringed where it is, with a short name ("Chinook").
                      "marks": [{"lat": a.lat, "lon": a.lon, "label": _plane_name(a).split()[-1].strip("()"),
                                 "tone": {"e": "bad", "m": "mil"}.get(_flag(a), "late")} for a in cool[:5]],
                      "score": 24})
    if rain_near is not None:
        wet = sorted(((r["max_mm_h"], p["place"]) for p in PLACES if (r := rain_near(p["lat"], p["lon"], 15)) and r["max_mm_h"] >= 0.5),
                     reverse=True)
        if wet:
            found.append({**GB, "zoom": 5.8, "key": "national:rain", "kind": "rain", "layers": "x", "rain": True,
                          "kicker": "Weather across Britain",
                          "why": f"Raining in {len(wet)} of {len(PLACES)} big cities right now",
                          "stats": [], "list_title": "Wettest now",
                          "list": [{"main": place, "sub": "", "value": f"{mm:.1f} mm/h",
                                    "tone": "bad" if mm >= 4 else "late" if mm >= 1 else ""} for mm, place in wet[:5]],
                          "score": 22})
    if operators:
        worst, best = operators[0], max(operators, key=lambda o: o["on_time"])
        found.append({**GB, "key": "data:operators", "kind": "data", "layers": "t", "stay": True, "kicker": "The numbers",
                      "why": f"Train companies right now: {best['operator']} leads with {best['on_time']}% on time",
                      "stats": [], "list_title": "Trains on time, by company", "list": [],
                      "bars": [{"label": o["operator"], "value": o["on_time"], "text": f"{o['on_time']}%", "tone": _tone(o["on_time"])}
                               for o in sorted(operators, key=lambda o: -o["on_time"])[:8]],
                      "score": 20 if worst is not best else 0})
    found.append({**GB, "key": "data:today", "kind": "data", "layers": "t", "stay": True, "kicker": "The numbers",
                  "why": "How Britain's trains have run today", "chart": "punctuality",
                  "stats": [], "list_title": "", "list": [], "score": 20})
    for scene in found:
        scene["card"] = True
    return found


def _tone(on_time) -> str:
    return "good" if on_time >= 85 else "late" if on_time >= 70 else "bad"


def chart_scenes(trains: list, rail: dict, operators: list, airports: dict | None) -> list[dict]:
    """Graph cards: a ring of on time, late and cancelled; the cities ranked;
    the busiest airports; Britain's numbers with their trend through the day
    (drawn from the day's history on the screen); the sky through the day."""
    found = []
    running, late, cancelled = int(rail.get("running") or 0), int(rail.get("late") or 0), int(rail.get("cancelled") or 0)
    if running >= 50:
        on_time = max(0, running - late - cancelled)
        found.append({**GB, "key": "data:ring", "kind": "data", "layers": "t", "stay": True, "kicker": "The numbers",
                      "why": f"{round(100 * on_time / running)}% of Britain's trains are on time right now", "chart": "ring",
                      "ring": {"on_time": on_time, "late": late, "cancelled": cancelled},
                      "stats": [{"value": _n(on_time), "label": "on time", "tone": "good"},
                                {"value": _n(late), "label": "late", "tone": "late"},
                                {"value": _n(cancelled), "label": "cancelled", "tone": "bad"}],
                      "list_title": "", "list": [], "score": 20})
    cities = []
    for place in PLACES:
        local = _local_trains(trains, place["lat"], place["lon"], place["km"])
        if local["on_time"] is not None and local["count"] >= 10:
            cities.append((local["on_time"], place["place"], local["count"]))
    if len(cities) >= 6:
        cities.sort(key=lambda c: (-c[0], c[1]))
        found.append({**GB, "key": "data:cities", "kind": "data", "layers": "t", "stay": True, "kicker": "City league",
                      "why": f"Best city for trains right now: {cities[0][1]}, {cities[0][0]}% on time",
                      "stats": [], "list_title": "Trains on time around each city", "list": [],
                      "bars": [{"label": name, "value": pct, "text": f"{pct}%", "tone": _tone(pct)} for pct, name, _ in cities[:10]],
                      "score": 22})
    rows = [r for r in (airports or {}).get("rows") or [] if r["arr"] + r["dep"]]
    if sum(r["arr"] + r["dep"] for r in rows) >= 10:
        since = (airports or {}).get("since")
        top = max(r["arr"] + r["dep"] for r in rows)
        found.append({**GB, "key": "data:airports", "kind": "data", "layers": "a", "stay": True, "kicker": "Airports",
                      "why": f"Busiest airport {'since ' + since if since else 'in the last hour'}: {rows[0]['airport']}",
                      "stats": [], "list_title": "Arrivals and departures seen" + (f" since {since}" if since else " in the last hour"),
                      "list": [], "bars": [{"label": r["airport"], "value": round(100 * (r["arr"] + r["dep"]) / top),
                                            "text": f"{r['arr']} in · {r['dep']} out", "tone": "plane"} for r in rows],
                      "score": 20})
    found.append({**GB, "key": "data:now", "kind": "data", "layers": "t", "stay": True, "kicker": "Britain right now",
                  "why": "Britain right now, and how today has gone", "chart": "sparks",
                  "stats": [], "list_title": "", "list": [], "score": 21})
    found.append({**GB, "key": "data:sky-today", "kind": "data", "layers": "a", "stay": True, "kicker": "The numbers",
                  "why": "Aircraft over the UK through the day", "chart": "aircraft",
                  "stats": [], "list_title": "", "list": [], "score": 20})
    for scene in found:
        scene["card"] = True
    return found


def _overview(rail: dict, sky: dict) -> dict:
    return {
        "key": "overview", "kind": "overview", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
        "layers": "t", "card": True, "kicker": "Right now", "why": "Every train running across Great Britain",
        "stats": [{"value": _n(rail.get("running") or 0), "label": "trains running"},
                  {"value": f"{rail.get('percent_on_time') or 0}%", "label": "on time"},
                  {"value": _n(sky.get("up") or 0), "label": "aircraft up"}],
        "list_title": "", "list": [], "score": 20,
    }


def scenes(*, trains: list, aircraft: list, buses: list, events: list, rail: dict, sky: dict,
           rain_near=None, board=None, now: datetime, specials: list = (), facts: list = (),
           operators: list = (), airports: dict | None = None, cameras: list = (), races: list = (),
           boards: list = (), camera_look=None) -> list[dict]:
    """Every scene worth showing, news first. ``board(crs)`` gives a station's
    departures for the quiet train scenes; it is called at most four times."""
    found = [_overview(rail, sky)]
    found += national_scenes(trains, aircraft, rain_near, operators)
    found += chart_scenes(trains, rail, operators, airports)
    for place in PLACES:
        found.append(_train_scene(place, trains))
    # Out at sea the map would show nothing but water: only aircraft near a city.
    special = sorted((a for a in aircraft if _flag(a) and _worth_a_scene(a)
                      and min(_km(a.lat, a.lon, p["lat"], p["lon"]) for p in PLACES) <= 100), key=lambda a: ("emsx".index(_flag(a) or "x"), -(a.cool_score or 0)))
    found += [_plane_scene(a) for a in special[:4]]
    found += [_airport_scene(a, aircraft) for a in AIRPORTS]
    found += [_bus_scene(p, buses) for p in PLACES[:8]]
    found += [s for s in (bus_national_scene(buses),) if s]
    found += special_train_scenes(trains, specials, now)
    found += rare_scenes(trains)
    found += fact_scenes(facts, now)
    from .tv_traffic import traffic_scenes
    found += traffic_scenes(events, list(cameras), now, camera_look)
    from .tv_london import london_scene
    found += [s for s in (london_scene(list(cameras), now, camera_look),) if s]
    from .tv_landings import landing_scenes
    found += landing_scenes(aircraft, now)
    found += [s for s in (_flood_scene([e for e in events if e.type == "flood"], trains),
                          _weather_scene([e for e in events if e.type == "weather"]), _rain_scene(rain_near, trains)) if s]
    found += list(races)
    found += list(boards)
    for scene in found:
        scene.setdefault("link", scene_link(scene))
    # The tour: quiet places rotate with the clock so each hour looks different.
    turn = now.hour * 7 + now.minute // 10
    for n, scene in enumerate(found):
        scene["news"] = scene["score"] >= NEWS
        if not scene["news"]:                              # a fair shuffle, the same for every viewer
            scene["score"] = min(NEWS - 1, scene["score"] + (n * 13 + turn * 17) % 37)
    found = [s for s in found if _worth_showing(s)]
    for scene in found:
        scene.setdefault("sun", sun_line(scene["lat"], scene["lon"], now))
    found.sort(key=lambda s: -s["score"])
    # Keep the screen varied: the best of every kind makes the list even on a
    # busy day, after the news.
    best_of_kind = {}
    for scene in found:
        best_of_kind.setdefault(scene["kind"], scene)
    top = found[:SHOWN]
    for scene in best_of_kind.values():
        if scene not in top:
            top.append(scene)
    # Cards (graphs, numbers, facts) are what the screen shows between zooms:
    # keep every one, not only the best of their kind.
    # Traffic is always in the mix, so every road scene stays too.
    top += [s for s in found if (s.get("card") or s.get("road")) and s not in top]
    found = top
    if board is not None:
        for scene in [s for s in found if s["kind"] in {"trains", "fact"} and s.get("crs") and not s["list"]][:4]:
            _with_board(scene, board(scene["crs"]))
    # A zoom onto rails with hardly a train on them and none due is an empty map.
    found = [s for s in found if s["kind"] != "trains" or s.get("count", TRAINS_MIN) >= TRAINS_MIN
             or s["list_title"].startswith("Next trains")]
    # A station with no trains due is not worth flying down to: tell the fact
    # over the map as it is.
    for scene in found:
        if scene["kind"] == "fact" and scene.get("crs") and not scene["list"]:
            scene["stay"] = True
    return found


# Which map layer the site opens with, for the link a scene's QR code gives.
_LINK_LAYERS = {"trains": "train", "late": "train", "special": "train", "rain": "weather", "weather": "weather",
                "floods": "flood", "planes": "aircraft", "sky": "aircraft", "airport": "aircraft", "landings": "aircraft", "board": "train", "buses": "bus",
                "roads": "road", "jams": "road", "camera": "road", "london": "road"}


def scene_link(scene: dict) -> str:
    """Where a phone goes from the QR code on screen: the same place on the
    live map with the same layer on; a card about the whole country, the map."""
    layer = _LINK_LAYERS.get(scene.get("kind", ""))
    if not layer or scene.get("card") or scene.get("stay"):
        return "/"
    zoom = max(6, min(14, round(float(scene.get("zoom") or 10))))
    return f"/?lat={float(scene['lat']):.3f}&lon={float(scene['lon']):.3f}&zoom={zoom}&layer={layer}"


# --- special trains: steam, railtours and charters -------------------------

SPECIAL_KINDS = {"steam": ("Steam train", 90), "railtour-special": ("Railtour", 75), "heritage-move": ("Heritage train", 60),
                 "special-passenger": ("Special train", 55), "locomotive-move": ("Locomotive on the move", 52)}


def _special_kind(item) -> str | None:
    subtype = getattr(item, "cool_subtype", None)
    if subtype not in SPECIAL_KINDS:
        return None
    # A timetable operator's 1Z extra (scored low by the classifier) is no find.
    if subtype in {"special-passenger", "locomotive-move"} and (getattr(item, "cool_score", 0) or 0) < 60:
        return None
    return subtype


def _lateness(minutes) -> tuple[str, str]:
    if not isinstance(minutes, (int, float)):
        return "–", ""
    if minutes < 1:
        return "On time", "good"
    return f"{round(minutes)} min late", "bad" if minutes >= 15 else "late" if minutes >= LATE else "good"


def _special_train_scene(item, booked: dict | None, now: datetime) -> dict:
    from .rail_league import place as tidy
    from .rail_specials import describe
    subtype = _special_kind(item)
    kicker, score = SPECIAL_KINDS[subtype]
    # The timetable's names first: a live report can carry raw codes ("BRSTLTM").
    origin = (booked or {}).get("origin") or tidy(item.origin or "")
    destination = (booked or {}).get("destination") or tidy(item.destination or "")
    route = f"{origin} to {destination}" if origin and destination else destination or origin or "on the main line"
    operator = _operator((booked or {}).get("operator") or item.operator)
    late, tone = _lateness(item.delay_minutes)
    research = []
    explanation = (getattr(item, "cool_explanation", None) or "").strip()
    if explanation:
        research.append({"main": explanation[:110], "sub": "", "value": "", "tone": ""})
    if booked:
        research.append({"main": describe(booked, steam_live=subtype == "steam"),
                         "sub": f"Booked {booked['departs']} from {booked['origin']}, due {booked['destination']} {booked['arrives']}",
                         "value": "", "tone": ""})
        clock = now.strftime("%H:%M")
        for stop in [s for s in booked.get("stops") or [] if s["time"] >= clock][:3]:
            research.append({"main": stop["name"], "sub": "Booked to call", "value": stop["time"], "tone": ""})
    return {
        "key": f"special:{item.id}", "kind": "special", "place": _nearest_place(item.lat, item.lon).removeprefix("over "),
        "lat": item.lat, "lon": item.lon, "zoom": 11.2, "layers": "t", "follow": item.id,
        "kicker": kicker, "why": f"{kicker}: {item.headcode or ''} {route}".replace("  ", " "),
        "stats": [{"value": item.headcode or "–", "label": "headcode"},
                  {"value": late, "label": "running", "tone": tone},
                  {"value": tidy(item.next_location or "") or "–", "label": "next"}],
        "list_title": f"About this train{' · ' + operator if operator else ''}", "list": research[:4],
        "fact": "A 1Z headcode marks a special passenger train, such as a railtour or charter, outside the normal timetable."
                if str(item.headcode or "").upper().startswith("1Z") else "",
        "score": score,
        **({"breaking": {"steam": "Steam train on the move", "railtour-special": "Railtour on the move"}[subtype]}
           if subtype in {"steam", "railtour-special"} else {}),
        "link": f"/live/{item.id}",
    }


def special_train_scenes(trains: list, specials: list, now: datetime) -> list[dict]:
    """Specials on the move now, rarest first; on a day with none moving, the
    ones booked later, so the screen can still say what is coming."""
    booked = {s["uid"]: s for s in specials or []}
    def worth(t) -> bool:
        # A 1Z or light engine not in today's list of charters has nothing to
        # research it from, and often only raw timetable codes for a route.
        booked_here = str(t.train_uid or "").strip() in booked
        return (booked_here or _special_kind(t) in {"steam", "railtour-special", "heritage-move"}) and bool(
            booked_here or (t.origin and t.destination))
    live = sorted((t for t in trains if _special_kind(t) and not getattr(t, "cancelled_at", None) and worth(t)),
                  key=lambda t: -SPECIAL_KINDS[_special_kind(t)][1])
    found = [_special_train_scene(t, booked.get(str(t.train_uid or "").strip()), now) for t in live[:3]]
    if found or not specials:
        return found
    clock = now.strftime("%H:%M")
    coming = [s for s in specials if s["departs"] >= clock and s["kind"] in {"railtour", "special"}]
    if not coming:
        return []
    first = coming[0]
    start = next((c for c in first.get("calls") or [] if isinstance(c.get("lat"), (int, float))), None)
    if start is None:
        return []
    from .rail_specials import describe
    return [{
        "key": "specials:today", "kind": "special", "place": first["origin"], "lat": start["lat"], "lon": start["lon"],
        "zoom": 10.0, "layers": "t", "kicker": "Specials today",
        "why": (f"{len(coming)} railtours and specials still to run today" if len(coming) > 1
                else f"A {first['kind']} still to run today: {first['origin']} to {first['destination']}"),
        "stats": [{"value": first["departs"], "label": "next leaves"}, {"value": first["headcode"], "label": "headcode"},
                  {"value": _n(len(coming)), "label": "still to run"}],
        "list_title": "Coming up", "list": [{"main": f"{s['departs']}  {s['origin']} to {s['destination']}", "sub": describe(s),
                                             "value": s["headcode"], "tone": ""} for s in coming[:4]],
        "score": 30,
    }]


# --- rare workings: test trains, railhead treatment, light engines, freight --
# What rail fans look for on a live map, read from the headcode: Q in the
# second place is a test train (1Q/2Q/3Q, the yellow New Measurement Train
# among them), 3S and 3J railhead treatment trains clearing leaves in the
# autumn, a 0 a locomotive on its own, and 4, 6 and 7 freight.

RARE_WORKINGS = {"test": ("Test train", "test trains", 4), "rhtt": ("Railhead treatment train", "railhead treatment trains", 3),
                 "light": ("Light engine", "light engines", 2), "engineering": ("Engineering train", "engineering trains", 2),
                 "freight": ("Freight train", "freight trains", 1)}
_HEADCODE = re.compile(r"\d[A-Z]\d\d")


def rare_working(item) -> str | None:
    """Which rare working a train is, from its headcode (and the classifier's
    word for test and engineering trains), or None for an everyday train."""
    subtype = getattr(item, "cool_subtype", None)
    code = str(getattr(item, "headcode", None) or "").upper().strip()
    if subtype == "test-measurement" or (_HEADCODE.fullmatch(code) and code[1] == "Q" and code[0] in "123"):
        return "test"
    if not _HEADCODE.fullmatch(code):
        return None
    if code[:2] in {"3S", "3J"}:
        return "rhtt"
    if code[0] == "0":
        return "light"
    if subtype == "engineering":
        return "engineering"
    if code[0] in "467":
        return "freight"
    return None


def _route(item) -> str:
    from .rail_league import place as tidy
    origin, destination = tidy(item.origin or ""), tidy(item.destination or "")
    if origin and origin == destination:
        return f"round trip from {origin}"            # test trains often run out and back
    return f"{origin} to {destination}" if origin and destination else destination or origin or ""


TEST_TRAIN_FACT = ("Headcodes with a Q in them, like 1Q23, are Network Rail test trains. The best known is the yellow "
                   "New Measurement Train, which films and measures the track at up to 125 mph.")


def _once_each(moving: list[tuple]) -> list[tuple]:
    """A rare working reported twice (an old report left beside the new one)
    is one train: a test train's headcode within 60 km of itself is the same
    train, so the latest report of it is kept and the card counts it once."""
    def when(t):
        seen = getattr(t, "last_updated", None)
        return seen.timestamp() if seen else 0
    kept: list[tuple] = []
    for t, kind in sorted(moving, key=lambda tk: -when(tk[0])):
        if t.headcode and any(o.headcode == t.headcode and _km(o.lat, o.lon, t.lat, t.lon) <= 60 for o, _ in kept):
            continue
        kept.append((t, kind))
    return kept


def rare_scenes(trains: list) -> list[dict]:
    """A test train on the move, followed; and the rare workings across Britain
    on one card, each tagged with its headcode on the map."""
    from .rail_league import place as tidy
    moving = _once_each([(t, kind) for t in trains if not getattr(t, "cancelled_at", None) and (kind := rare_working(t))])
    found = []
    tests = sorted((t for t, kind in moving if kind == "test" and _route(t)), key=lambda t: -(getattr(t, "cool_score", 0) or 0))
    for item in tests[:1]:
        late, tone = _lateness(item.delay_minutes)
        about = [{"main": (getattr(item, "cool_explanation", None) or "Test or track-recording train.").strip()[:110],
                  "sub": _operator(item.operator), "value": "", "tone": ""}]
        about += [{"main": f"{t.headcode} {_route(t)}", "sub": "Also testing now", "value": "", "tone": ""} for t in tests[1:4]]
        found.append({
            "key": f"rare:{item.id}", "kind": "rare", "place": _nearest_place(item.lat, item.lon).removeprefix("over "),
            "lat": item.lat, "lon": item.lon, "zoom": 11.2, "layers": "t", "follow": item.id,
            "kicker": "Test train", "why": f"Test train {item.headcode or ''} on the move: {_route(item)}".replace("  ", " "),
            "stats": [{"value": item.headcode or "–", "label": "headcode"}, {"value": late, "label": "running", "tone": tone},
                      {"value": tidy(item.next_location or "") or "–", "label": "next"}],
            "list_title": "About this train", "list": about, "fact": TEST_TRAIN_FACT, "score": 70,
            "link": f"/live/{item.id}",
        })
    counts = Counter(kind for _, kind in moving)
    rare = [(t, kind) for t, kind in moving if kind != "freight"]
    if len(rare) < 3:
        return found
    rare.sort(key=lambda tk: (-RARE_WORKINGS[tk[1]][2], -(getattr(tk[0], "cool_score", 0) or 0)))
    named = [f"{_n(counts[k])} {RARE_WORKINGS[k][1] if counts[k] != 1 else RARE_WORKINGS[k][0].lower()}"
             for k in ("test", "rhtt", "light", "engineering") if counts[k]]
    why = " and ".join(named[:2])                 # the two rarest kinds: the card's heading fits
    found.append({
        **GB, "key": "rare:now", "kind": "rare", "layers": "t", "kicker": "Rare moves",
        "why": f"{why[:1].upper()}{why[1:]} on the move now",
        "stats": [{"value": _n(counts["test"]), "label": "test trains"},
                  {"value": _n(counts["light"] + counts["rhtt"] + counts["engineering"]), "label": "light engines and works"},
                  {"value": _n(counts["freight"]), "label": "freight trains"}],
        "list_title": "On the move", "list": [{"main": f"{t.headcode} {_route(t)}".strip(), "sub": RARE_WORKINGS[kind][0],
                                               "value": "", "tone": ""} for t, kind in rare[:5]],
        "marks": [{"lat": t.lat, "lon": t.lon, "label": t.headcode or "", "tone": "rare"} for t, _ in rare[:8]],
        "fact": TEST_TRAIN_FACT if counts["test"] else "",
        "score": 55 if counts["test"] else 42,
    })
    return found


# --- did you know -----------------------------------------------------------

def fact_scenes(live: list, now: datetime) -> list[dict]:
    """One hand-checked place fact (a different one each ten minutes) and one
    fact from today's live numbers."""
    turn = now.hour * 6 + now.minute // 10
    fact = place_fact(turn + now.timetuple().tm_yday * 7)
    found = [{
        "key": f"fact:{fact['key']}", "kind": "fact", "place": fact["place"], "lat": fact["lat"], "lon": fact["lon"],
        "zoom": fact["zoom"], "layers": "ta", "kicker": "Did you know?", "why": fact["text"], "stats": [],
        "list_title": "", "list": [], "source": fact["source"], "score": 25,
    }]
    # A fact about one spot rings it on the map; one about a region or the
    # whole country does not.
    if fact["zoom"] >= 11 and LINES.get(fact["key"], {}).get("zoom", 99) >= 11:   # a line drawn whole needs no ring on one end
        found[0]["marks"] = [{"lat": fact["lat"], "lon": fact["lon"], "label": MARKS.get(fact["key"], fact["place"]),
                              "tone": "place"}]
    if fact["key"] in LINES:
        line = LINES[fact["key"]]
        found[0].update(lat=line["lat"], lon=line["lon"], zoom=line["zoom"], lines=[
            {"points": [list(p) for p in route], "colour": line["colour"], "tone": "place", "label": line["label"] if i == 0 else ""}
            for i, route in enumerate(line["routes"])])
    if fact["key"] in PHOTOS:
        found[0]["place_photo"] = fact["key"]
    # A fact about a station goes to the station and shows its next trains;
    # one about the whole country leaves the map where it is: not every card
    # needs a zoom.
    at_station = [f for f in live if f.get("lat") is not None]
    national = [f for f in live if f.get("lat") is None]
    picks = at_station[turn % max(1, len(at_station)):] + at_station[:turn % max(1, len(at_station))]
    for pick in picks[:3] + ([national[turn % len(national)]] if national else []):
        at = pick.get("lat") is not None
        found.append({
            "key": f"fact:{pick['key']}", "kind": "fact", "place": pick.get("station") or "Great Britain",
            "lat": pick["lat"] if at else 54.3, "lon": pick["lon"] if at else -2.6, "zoom": 13.4 if at else 6.0,
            "layers": "t", "stay": not at, "crs": pick.get("crs"), "station": pick.get("station"),
            "kicker": "Did you know?", "why": pick.get("lede") or pick.get("big_label") or "",
            "stats": [{"value": pick.get("big") or "", "label": pick.get("big_label") or ""}] if pick.get("big") else [],
            "list_title": "", "list": [], "source": pick.get("source") or "", "score": 25,
            # The station the fact is about is ringed and named: without a
            # ring the screen pulls back to the whole region round it.
            **({"marks": [{"lat": pick["lat"], "lon": pick["lon"], "label": pick.get("station") or "", "tone": "place"}]} if at else {}),
        })
    for fact in found:
        fact["card"] = True
    return [f for f in found if f["why"]]


def sun_line(lat: float, lon: float, now: datetime) -> str:
    """'Sunset 15:51' while it is light, 'Sunrise 07:56' while it is dark."""
    from .city_weather import sun_times
    times = sun_times(lat, lon, now.date())
    if times is None or now.tzinfo is None:
        return ""
    rise, sets = (t.astimezone(now.tzinfo) for t in times)
    if now < rise:
        return f"Sunrise {rise:%H:%M}"
    if now < sets:
        return f"Sunset {sets:%H:%M}"
    following = sun_times(lat, lon, (now + timedelta(days=1)).date())
    return f"Sunrise {following[0].astimezone(now.tzinfo):%H:%M}" if following else ""


def is_night(now: datetime, lat: float = 52.48, lon: float = -1.90) -> bool:
    """Whether the sun is down in the middle of Britain (Birmingham), for the
    screen's night look. A time with no zone counts as day."""
    from .city_weather import sun_times
    times = sun_times(lat, lon, now.date())
    if times is None or now.tzinfo is None:
        return False
    rise, sets = times
    return now < rise or now >= sets


def _with_board(scene: dict, board, at: float | None = None) -> None:
    if not board:
        return
    import time
    from .seo_pages import _clock, _status, tidy_name
    rows = []
    from .tv_boards import _due_in, leaves_at
    at = board.get("read_at") or time.time() if at is None else at
    for row in [r for r in board.get("departures") or [] if _due_in(r) >= 0][:4]:
        # The time is the point of a board: the right-hand column is always a
        # clock, expected when the train is live, booked otherwise.
        status, tone = _status(row)
        booked = _clock(row.get("scheduled"))
        expected = _clock(row.get("expected")) if row.get("expected") else ""
        delay = row.get("delay_minutes")
        if status == "Cancelled":
            value, note = booked, "Cancelled"
        elif isinstance(delay, (int, float)) and delay >= 1:
            value, note = expected or booked, f"{round(delay)} min late"
        elif isinstance(delay, (int, float)):
            value, note = booked, "On time"
        else:
            value, note, tone = booked, "", ""
        sub = " · ".join(x for x in (f"Platform {row['platform']}" if row.get("platform") else "", note,
                                      row.get("operator_name") or "") if x)
        rows.append({"main": tidy_name(row.get("destination") or ""), "sub": sub, "value": value, "tone": tone,
                     "leaves": leaves_at(row, at)})
    if rows:
        scene["list"], scene["list_title"] = rows, f"Next trains from {scene.get('station') or scene['place']}"


def headlines(rail: dict, sky: dict, uk: dict) -> list[str]:
    """Short national lines for the bar along the bottom."""
    lines = []
    if rail.get("running"):
        lines.append(f"{rail.get('percent_on_time')}% of {_n(rail['running'])} trains on time across Great Britain")
    worst = rail.get("worst_operator")
    if worst:
        lines.append(f"Hardest going on the rails right now: {worst['operator']}, {worst['percent_late']}% of trains late")
    best = rail.get("best_operator")
    if best and best.get("running"):
        lines.append(f"Most punctual right now: {best['operator']}, {100 - best['percent_late']}% on time")
    stretch = rail.get("worst_stretch")
    if stretch and stretch.get("from") and stretch.get("to"):
        lines.append(f"Slowest stretch of line: {stretch['from']} to {stretch['to']}")
    if sky.get("up"):
        lines.append(f"{_n(sky['up'])} aircraft over the UK" + (f", {sky['military']} of them military" if sky.get("military") else ""))
    for row in uk.get("rows") or []:
        if row.get("label") in {"ROADS", "FLOODS", "WEATHER"} and row.get("headline"):
            lines.append(row["headline"][:1].upper() + row["headline"][1:])
    return lines or ["Live trains, planes and buses across the UK"]


NEWS_RAIL_MOST = 8
# What makes a rail incident a "breaking" alert on the TV, not just a line in the bar.
_ALERT_STATUS = ("major", "severe", "suspend", "closed")
_ALERT_WORDS = re.compile(r"\b(?:lines? (?:are |is )?(?:blocked|closed)|suspended|no trains|major disruption|"
                          r"person (?:hit|struck)|hit by a train|emergency services|fire|derail\w*|landslip|"
                          r"flooding|power (?:supply )?(?:problem|failure)|overhead (?:line|wire)s?)\b", re.I)


def rail_news(indicators, incident) -> list[dict]:
    """National Rail's live incident notices for the news bar: what is wrong
    and for which train companies, unplanned problems before engineering work.

    ``indicators`` are the service indicators (one row per company);
    ``incident(id)`` gives an incident described (``rail_incidents.describe``) or None.
    """
    from .line_status import _TOC_NAMES
    from .train_identity import ATOC_OPERATOR_NAMES
    found: dict[str, dict] = {}
    for row in indicators or []:
        if not isinstance(row, dict) or str(row.get("tocStatus") or "").strip().casefold() in {"good service", ""}:
            continue
        code = str(row.get("tocCode") or "").strip().upper()
        company = _TOC_NAMES.get(code) or ATOC_OPERATOR_NAMES.get(code) or str(row.get("tocName") or "").strip()
        for group in row.get("tocServiceGroup") or []:
            ident = str((group or {}).get("currentDisruption") or "").strip()
            if not ident:
                continue
            try:
                about = incident(ident)
            except Exception:
                about = None
            summary = " ".join(str((about or {}).get("summary") or "").split()).rstrip(".")
            if not summary:
                continue
            key = summary.casefold()
            entry = found.setdefault(key, {"summary": summary, "companies": [], "planned": bool(about.get("planned")), "major": False})
            entry["major"] |= any(w in str(row.get("tocStatus") or "").casefold() for w in _ALERT_STATUS)
            if company and company not in entry["companies"]:
                entry["companies"].append(company)
    items = []
    for entry in sorted(found.values(), key=lambda e: (e["planned"], -len(e["companies"]))):
        names = entry["companies"]
        who = names[0] if len(names) == 1 else f"{', '.join(names[:2])}{' and others' if len(names) > 2 else ''}"
        named = any(n.casefold() in entry["summary"].casefold() for n in names)
        text = entry["summary"] if named or not who else f"{who}: {entry['summary']}"
        item = {"tag": "ENGINEERING" if entry["planned"] else "RAIL", "text": text[:180]}
        if not entry["planned"] and (entry["major"] or _ALERT_WORDS.search(entry["summary"])):
            item["alert"] = True
        items.append(item)
    return items[:NEWS_RAIL_MOST]


def news(rail: dict, sky: dict, uk: dict, rail_items: list[dict] | None = None) -> list[dict]:
    """The news bar along the bottom: the rail incidents first, then roads,
    floods and weather, then how the country is running."""
    tags = {"ROADS": "ROADS", "FLOODS": "FLOODS", "WEATHER": "WEATHER"}
    items = [i for i in rail_items or [] if i["tag"] == "RAIL"]
    for row in uk.get("rows") or []:
        if row.get("label") in tags and row.get("headline"):
            items.append({"tag": tags[row["label"]], "text": row["headline"][:1].upper() + row["headline"][1:]})
    items += [i for i in rail_items or [] if i["tag"] != "RAIL"]
    for line in headlines(rail, sky, {}):
        items.append({"tag": "SKY" if "aircraft" in line else "TRAINS", "text": line})
    return items


def sky_news(sky: dict, longest: dict | None = None, live: bool = False) -> list[dict]:
    """The news bar's lines about the sky, each with its own tag: the highest,
    the fastest, the longest flight over Britain (a journey from tv_journey),
    and while the stream is live, how to steer the map from the chat."""
    from .sky_league import describe
    items = []
    # A name for what it is, never a bare type code ("a GA6C" means nothing): none rather than that.
    high, fast = ({**p, "model": p.get("model_name")} if p else None for p in (sky.get("highest"), sky.get("fastest")))
    if high:
        items.append({"tag": "HIGHEST", "text": f"{describe(high)}, at {_n(high['altitude_ft'])} ft over {high['region']}"})
    if fast:
        items.append({"tag": "FASTEST", "text": f"{describe(fast)}, at {fast['speed_kt']} knots over the ground "
                                                f"(about {_n(round(fast['speed_kt'] * 1.15078))} mph)"})
    if longest:
        total = longest["flown_mi"] + longest["to_go_mi"]
        items.append({"tag": "LONG-HAUL", "text": f"{longest['callsign']}, {longest['from']['name']} to {longest['to']['name']}: "
                                                  f"{_n(total)} miles, {_n(longest['to_go_mi'])} still to go"})
    if live:
        items.append({"tag": "CHAT", "text": "Steer the map from the live chat: !show Leeds, !plane BAW117, "
                                             "!london for a tour of London's airports, !steam, !weather"})
    return items


# --- widgets: always on screen, down the left ------------------------------

def operator_bars(rows: list[dict], limit: int = 6) -> list[dict]:
    """Train companies with enough trains to judge, worst first."""
    found = []
    for row in rows:
        running = int(row.get("running") or 0)
        if running < 10:
            continue
        late, cancelled = int(row.get("late") or 0), int(row.get("cancelled") or 0)
        found.append({"operator": row["operator"], "running": running,
                      "on_time": round(100 * max(0, running - late - cancelled) / running)})
    return sorted(found, key=lambda r: (r["on_time"], -r["running"]))[:limit]


def operator_share(rows: list[dict], limit: int = 8) -> dict:
    """Who is running Britain's passenger trains right now: each company's
    share of the passenger trains moving (cancelled ones are not moving), the
    biggest first, the rest together as "Others". Each part also says how
    many of its trains are on time, so one card shows both."""
    moving = []
    for row in rows:
        trains = int(row.get("running") or 0) - int(row.get("cancelled") or 0)
        if trains <= 0:
            continue
        late = int(row.get("late") or 0)
        moving.append({"operator": row["operator"], "trains": trains,
                       "on_time": round(100 * max(0, trains - late) / trains) if trains >= 10 else None})
    moving.sort(key=lambda r: (-r["trains"], r["operator"]))
    total = sum(r["trains"] for r in moving)
    parts = moving[:limit]
    rest = sum(r["trains"] for r in moving[limit:])
    if rest:
        parts.append({"operator": "Others", "trains": rest, "on_time": None, "companies": len(moving) - limit})
    for part in parts:
        part["share"] = round(100 * part["trains"] / total) if total else 0
    return {"total": total, "parts": parts}


def sky_widget(sky: dict, national: dict | None = None) -> dict:
    """The "In the sky" panel. With ``national`` (tv_national: the next
    touchdown, landings today, people on board), those come first: the
    highest and fastest are in the news bar too."""
    def model(plane):
        return (plane or {}).get("model_name") or (plane or {}).get("model") or ""
    from .tv_national import about
    highest, fastest, airline = sky.get("highest"), sky.get("fastest"), sky.get("busiest_airline")
    national = national or {}
    landing = national.get("next")
    rows = [r for r in (
        {"label": "Next touchdown", "value": landing["in"], "detail": f"{landing['callsign']} at {landing['airport']}",
         "at": landing["at"]} if landing else None,
        {"label": "Landed today", "value": _n(national["landed"]), "detail": "at six big airports, since midnight"}
        if national.get("landed") else None,
        {"label": "People on board", "value": about(national["people"]), "detail": "estimated from each airliner's seats"}
        if national.get("people") else None,
        {"label": "Highest", "value": f"{_n(highest['altitude_ft'])} ft", "detail": model(highest)} if highest else None,
        {"label": "Fastest", "value": f"{_n(fastest['speed_kt'])} kt", "detail": model(fastest)} if fastest else None,
        {"label": "Busiest airline", "value": _n(airline["count"]), "detail": airline["operator"]} if airline else None,
    ) if r]
    return {"up": sky.get("up") or 0, "military": sky.get("military") or 0, "rescue": sky.get("rescue") or 0,
            "rows": rows[:5]}          # the screen keeps as many as its panel has room for


def weather_widget(events: list, rain_near=None, temperature=None) -> dict:
    """Floods, warnings and rain for the panel, with where it is raining
    hardest (``wet``, up to six cities) and the warmest and coldest of the big
    cities (``temperature(place)`` gives {"temp_c"}, or None)."""
    from .uk_now import _COLOURS
    floods = Counter(str(e.severity) for e in events if e.type == "flood")
    colours = Counter(str(e.severity).title() for e in events if e.type == "weather" and str(e.severity).title() in _COLOURS)
    wet = []
    if rain_near is not None:
        for place in PLACES:
            rain = rain_near(place["lat"], place["lon"], 15)
            if rain and rain["max_mm_h"] >= 0.5:
                wet.append((rain["max_mm_h"], place["place"]))
    wet.sort(reverse=True)
    temps = []
    if temperature is not None:
        for place in PLACES:
            try:
                found = temperature(place["place"])
            except Exception:                    # one city's lookup failing leaves the rest
                found = None
            if found and isinstance(found.get("temp_c"), (int, float)):
                temps.append((found["temp_c"], place["place"]))
    temps.sort()
    return {
        "flood_warnings": floods["1"] + floods["2"], "flood_alerts": floods["3"],
        "weather_warnings": sum(colours.values()),
        "worst_colour": next((c for c in _COLOURS if colours[c]), None),
        "raining": len(wet), "cities": len(PLACES), "wettest": {"place": wet[0][1], "mm_h": wet[0][0]} if wet else None,
        "wet": [{"place": place, "mm_h": mm} for mm, place in wet[:6]],
        **({"coldest": {"place": temps[0][1], "temp_c": round(temps[0][0])},
            "warmest": {"place": temps[-1][1], "temp_c": round(temps[-1][0])}} if len(temps) >= 2 else {}),
    }


class DayHistory:
    """GB punctuality through the day: a sample every five minutes for 24
    hours, kept in a small file so a restart does not blank the chart."""

    EVERY_SECONDS = 300
    KEEP = 24 * 12

    def __init__(self, path=None) -> None:
        self.path = path
        self.samples: list[dict] = []
        if path is not None:
            try:
                import json
                self.samples = json.loads(path.read_text(encoding="utf-8"))[-self.KEEP:]
            except (OSError, ValueError):
                self.samples = []

    def add(self, now: datetime, on_time, trains: int, aircraft: int, landed: int | None = None) -> None:
        if on_time is None or not trains:
            return
        if self.samples:
            last = datetime.fromisoformat(self.samples[-1]["t"])
            if (now - last).total_seconds() < self.EVERY_SECONDS:
                return
        sample = {"t": now.isoformat(timespec="minutes"), "on_time": on_time, "trains": trains, "aircraft": aircraft}
        if landed is not None:
            sample["landed"] = landed
        self.samples = [*self.samples, sample][-self.KEEP:]
        if self.path is not None:
            try:
                import json
                self.path.write_text(json.dumps(self.samples), encoding="utf-8")
            except OSError:
                pass

    def recent(self, now: datetime, hours: int = 24) -> list[dict]:
        return [s for s in self.samples if (now - datetime.fromisoformat(s["t"])).total_seconds() <= hours * 3600]

    DAY_STARTS = 5          # the railway's day, from five in the morning

    def today(self, now: datetime) -> list[dict]:
        """Today's samples, from five in the morning (London time). The whole
        24 hours made "how the trains have run today" start yesterday, and
        its best and worst were a handful of trains at two in the morning."""
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Europe/London")
        local = now.astimezone(zone) if now.tzinfo else now
        start = local.replace(hour=self.DAY_STARTS, minute=0, second=0, microsecond=0)
        if local < start:
            start -= timedelta(days=1)

        def at(sample: dict) -> datetime:
            t = datetime.fromisoformat(sample["t"])
            if start.tzinfo is None:
                return t.replace(tzinfo=None)
            return t if t.tzinfo else t.replace(tzinfo=zone)
        return [s for s in self.samples if at(s) >= start]

    def landed_today(self, now: datetime) -> int:
        """The last count of landings today, kept through a restart; 0 for a new day."""
        today = now.date().isoformat()
        return next((s["landed"] for s in reversed(self.samples) if s["t"][:10] == today and "landed" in s), 0)


def delays_widget(trains: list, limit: int = 3, where: bool = False) -> list[dict]:
    """The latest passenger trains in Britain right now (``where``: and where each is)."""
    from .rail_league import place as tidy
    late = sorted((t for t in trains if isinstance(t.delay_minutes, (int, float)) and t.delay_minutes >= 15
                   and passenger(t.headcode) and not getattr(t, "cancelled_at", None)), key=lambda t: -t.delay_minutes)
    return [{"minutes": round(t.delay_minutes), "train": f"{t.headcode or ''} to {tidy(t.destination) or 'unknown'}".strip(),
             "operator": t.operator or "", **({"lat": t.lat, "lon": t.lon} if where else {})} for t in late[:limit]]


def stations_widget(trains: list, limit: int = 5) -> list[dict]:
    """Stations with the most passenger trains heading for them right now."""
    from .rail_league import place as tidy
    heading = Counter(tidy(t.next_location) for t in trains if t.next_location and passenger(t.headcode)
                      and not getattr(t, "cancelled_at", None))
    return [{"station": name, "trains": n} for name, n in heading.most_common(limit) if name]


class AirportTraffic:
    """Arrivals and departures seen at the big airports in the last hour:
    aircraft low (under 4,000 ft) within 12 km, climbing or descending. The
    count starts when the screen does, so it says since when."""

    WINDOW = 3600

    def __init__(self, landed: int = 0, day=None) -> None:
        self.seen: dict[str, tuple[float, str, str]] = {}
        self.started: datetime | None = None
        self.begun: float | None = None          # the same moment on the monotonic clock
        # Landings at these airports since midnight (London), carried through a restart.
        self.landed, self.day = landed, day

    def observe(self, aircraft: list, now: datetime, clock: float) -> None:
        self.started = self.started or now
        self.begun = clock if self.begun is None else self.begun
        if self.day != now.date():
            self.landed, self.day = (self.landed if self.day is None else 0), now.date()
        for a in aircraft:
            alt, rate = getattr(a, "altitude_ft", None), getattr(a, "vertical_rate_fpm", None)
            if not alt or alt > 4000 or not isinstance(rate, (int, float)) or abs(rate) < 300:
                continue
            airport = next((p["place"] for p in AIRPORTS if _km(a.lat, a.lon, p["lat"], p["lon"]) <= 12), None)
            if airport and a.id not in self.seen:
                self.seen[a.id] = (clock, airport, "dep" if rate > 0 else "arr")
                self.landed += rate < 0
        self.seen = {k: v for k, v in self.seen.items() if clock - v[0] <= self.WINDOW}

    def widget(self, now: datetime) -> dict:
        counts = {p["place"]: {"airport": p["place"].removesuffix(" Airport"), "arr": 0, "dep": 0} for p in AIRPORTS}
        for _, airport, way in self.seen.values():
            counts[airport][way] += 1
        rows = sorted(counts.values(), key=lambda r: -(r["arr"] + r["dep"]))      # the screen shows as many as fit
        full = self.started is not None and (now - self.started).total_seconds() >= self.WINDOW
        return {"rows": rows, "since": "" if full or self.started is None else self.started.strftime("%H:%M")}
