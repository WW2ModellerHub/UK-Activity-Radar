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

import math
from collections import Counter
from datetime import datetime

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
    {"place": "Heathrow", "lat": 51.470, "lon": -0.454, "zoom": 10.4, "km": 30},
    {"place": "Gatwick", "lat": 51.153, "lon": -0.182, "zoom": 10.4, "km": 28},
    {"place": "Manchester Airport", "lat": 53.354, "lon": -2.275, "zoom": 10.4, "km": 28},
    {"place": "Stansted", "lat": 51.885, "lon": 0.235, "zoom": 10.4, "km": 26},
    {"place": "Edinburgh Airport", "lat": 55.950, "lon": -3.372, "zoom": 10.4, "km": 26},
    {"place": "Birmingham Airport", "lat": 52.454, "lon": -1.748, "zoom": 10.4, "km": 26},
]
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

def positions(items, bbox: tuple[float, float, float, float], kinds: str = "ta") -> list[list]:
    """Vehicles inside ``bbox`` (west, south, east, north), compact rows:

    * train ``["t", lat, lon, delay or None, headcode]``
    * aircraft ``["a", lat, lon, heading, flag, callsign, altitude ft or None]``
    * bus ``["b", lat, lon, delay or None, route]``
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
        elif item.type in {"aircraft", "sar"} and "a" in kinds:
            alt = getattr(item, "altitude_ft", None)
            out.append(["a", round(item.lat, 4), round(item.lon, 4), round(item.heading or item.bearing or 0), _flag(item),
                        (item.name or "")[:10], round(alt) if alt else None])
        elif item.type == "bus" and "b" in kinds:
            out.append(["b", round(item.lat, 4), round(item.lon, 4), item.delay_minutes, (item.route or "")[:6]])
        if len(out) >= MAX_POSITIONS:
            break
    return out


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
        "list_title": list_title, "list": rows, "crs": place.get("crs"),
        "station": place.get("station") or place["place"], "score": score,
    }


def _bus_scene(place: dict, buses: list) -> dict:
    near = _near(buses, place["lat"], place["lon"], place["km"])
    operators = Counter((b.operator or "Other") for b in near).most_common(4)
    routes = Counter(b.route for b in near if b.route)
    busiest = routes.most_common(1)[0] if routes else None
    return {
        "key": f"buses:{place['place']}", "kind": "buses", "place": place["place"], "lat": place["lat"], "lon": place["lon"],
        "zoom": place["zoom"] + 0.4, "layers": "b", "kicker": f"Buses · {place['place']}",
        "why": f"{_plural(len(near), 'bus')} on the road in {place['place']} right now",
        "stats": [{"value": _n(len(near)), "label": "buses"}, {"value": _n(len(routes)), "label": "routes running"},
                  {"value": busiest[0] if busiest else "–", "label": f"busiest route ({busiest[1]} buses)" if busiest else "busiest route"}],
        "list_title": "Who runs them", "list": [{"main": name, "sub": "", "value": _n(count), "tone": ""} for name, count in operators],
        "score": 0, "count": len(near),
    }


def _plane_scene(item) -> dict:
    flag = _flag(item)
    name = _plane_name(item)
    where = _nearest_place(item.lat, item.lon)
    who = item.operator if item.operator and "unknown" not in item.operator.lower() else ""
    if flag == "e":
        why = f"Emergency squawk {item.emergency}: {name} {where}"
    elif item.type == "sar" or "coastguard" in f"{item.name} {item.operator}".lower():
        why = f"Search and rescue: {name} {where}"
    elif flag == "m":
        why = f"Military {name} {where}" if name.startswith("aircraft") else f"Military: {name} {where}"
    else:
        why = f"Look up: {name} {where}"
    explanation = (getattr(item, "cool_explanation", None) or "").strip()
    return {
        "key": f"plane:{item.id}", "kind": "planes", "place": where.removeprefix("over "), "lat": item.lat, "lon": item.lon, "zoom": 9.4,
        "anchor": _anchor(item.lat, item.lon), "photo": item.id,
        "layers": "a", "kicker": "In the sky", "why": why, "follow": item.id,
        "stats": [{"value": _feet(item) or "–", "label": "altitude"},
                  {"value": f"{round(item.speed)} kt" if getattr(item, "speed", None) else "–", "label": "speed"},
                  {"value": item.name or "–", "label": "callsign"}],
        "list_title": "About this aircraft",
        "list": [r for r in ({"main": name[:1].upper() + name[1:], "sub": who, "value": "", "tone": ""},
                             {"main": explanation[:110], "sub": "", "value": "", "tone": ""} if explanation else None,
                             {"main": f"From {item.origin}" if item.origin else "", "sub": f"To {item.destination}" if item.destination else "",
                              "value": "", "tone": ""} if item.origin or item.destination else None) if r],
        "score": {"e": 90, "m": 60, "s": 45}[flag] + min(20, (item.cool_score or 0) // 5),
    }


def _airport_scene(airport: dict, aircraft: list) -> dict:
    near = _near(aircraft, airport["lat"], airport["lon"], airport["km"])
    low = sorted([a for a in near if a.altitude_ft and a.altitude_ft <= 8000], key=lambda a: a.altitude_ft)
    rows = [{"main": f"{a.name or ''}  {_plane_name(a).removeprefix('aircraft ')}".strip(), "sub": a.operator or "",
             "value": _feet(a), "tone": ""} for a in low[:4]]
    return {
        "key": f"airport:{airport['place']}", "kind": "airport", "place": airport["place"], "lat": airport["lat"],
        "lon": airport["lon"], "zoom": airport["zoom"], "layers": "a", "kicker": f"Airport · {airport['place']}",
        "why": f"{_plural(len(low), 'aircraft')} arriving and leaving {airport['place']}",
        "stats": [{"value": _n(len(low)), "label": "below 8,000 ft"}, {"value": _n(len(near)), "label": "aircraft in view"},
                  {"value": _feet(low[0]) if low else "–", "label": "lowest"}],
        "list_title": "Lowest right now", "list": rows, "score": 10 + len(low), "count": len(low),
    }


def _flood_scene(floods: list, trains: list = ()) -> dict | None:
    from .uk_now import _FLOOD_LEVELS
    ranked = sorted((f for f in floods if str(f.severity) in _FLOOD_LEVELS), key=lambda f: int(f.severity))
    if not ranked:
        return None
    worst = ranked[0]
    near = [f for f in ranked if _km(f.lat, f.lon, worst.lat, worst.lon) <= 40]
    level = _FLOOD_LEVELS[str(worst.severity)]
    details = worst.details or {}
    local = _local_trains(list(trains), worst.lat, worst.lon, 30)
    return {
        "key": f"flood:{worst.id}", "kind": "floods", "place": details.get("county") or _nearest_place(worst.lat, worst.lon).removeprefix("over "),
        "lat": worst.lat, "lon": worst.lon, "zoom": 10.4, "layers": "t", "kicker": "Floods",
        "why": f"{level}: {worst.name}",
        "stats": [{"value": _n(len(near)), "label": "warnings within 40 km", "tone": "bad" if str(worst.severity) != "3" else "late"},
                  {"value": _n(len(ranked)), "label": "in force in England"},
                  _on_time_stat(local) if local["count"] else {"value": details.get("river") or "–", "label": "river"}],
        "list_title": "Nearby", "list": [{"main": f.name, "sub": _FLOOD_LEVELS[str(f.severity)], "value": "",
                                          "tone": "bad" if str(f.severity) != "3" else "late"} for f in near[:3]] + local["rows"][:2],
        "marks": [{"lat": f.lat, "lon": f.lon, "label": "", "tone": "bad" if str(f.severity) != "3" else "late"} for f in near[:30]],
        "score": {"1": 95, "2": 55, "3": 25}[str(worst.severity)] + min(15, len(near)),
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
        "lat": worst.lat, "lon": worst.lon, "zoom": 7.2, "layers": "a", "rain": True, "kicker": "Weather warning",
        "why": f"{colour} warning for {_weather_kind(worst)}", "stats": [
            {"value": _n(len(ranked)), "label": "Met Office warnings", "tone": "bad" if colour != "Yellow" else "late"},
            {"value": colour, "label": "most serious", "tone": "bad" if colour != "Yellow" else "late"}],
        "list_title": "What the Met Office says", "list": [{"main": (worst.subtitle or "")[:160], "sub": "", "value": "", "tone": ""}],
        "score": {"Red": 100, "Amber": 70, "Yellow": 35}[colour],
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
        "zoom": 8.6, "layers": "t", "rain": True, "kicker": f"Weather · {place['place']}",
        "why": f"{words} over {place['place']}: up to {rate:g} mm an hour",
        "stats": [{"value": f"{rate:g}", "label": "mm/h at its heaviest", "tone": "bad" if rate >= 8 else "late"},
                  _on_time_stat(local), {"value": _n(local["late"]), "label": "trains late", "tone": "late" if local["late"] else "good"}],
        "list_title": "Late trains in the rain" if local["rows"] else "Also wet now",
        "list": local["rows"] or [{"main": p["place"], "sub": "", "value": f"{r:g} mm/h", "tone": ""} for r, _, p in found[1:5]],
        "score": 30 + min(40, int(rate * 3)),
    }


def _overview(rail: dict, sky: dict) -> dict:
    return {
        "key": "overview", "kind": "overview", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
        "layers": "ta", "rain": True, "kicker": "Right now", "why": "Every train and plane across Great Britain",
        "stats": [{"value": _n(rail.get("running") or 0), "label": "trains running"},
                  {"value": f"{rail.get('percent_on_time') or 0}%", "label": "on time"},
                  {"value": _n(sky.get("up") or 0), "label": "aircraft up"}],
        "list_title": "", "list": [], "score": 20,
    }


def scenes(*, trains: list, aircraft: list, buses: list, events: list, rail: dict, sky: dict,
           rain_near=None, board=None, now: datetime) -> list[dict]:
    """Every scene worth showing, news first. ``board(crs)`` gives a station's
    departures for the quiet train scenes; it is called at most four times."""
    found = [_overview(rail, sky)]
    for place in PLACES:
        found.append(_train_scene(place, trains))
    # Out at sea the map would show nothing but water: only aircraft near a city.
    special = sorted((a for a in aircraft if _flag(a) and _worth_a_scene(a)
                      and min(_km(a.lat, a.lon, p["lat"], p["lon"]) for p in PLACES) <= 100), key=lambda a: ("emsx".index(_flag(a) or "x"), -(a.cool_score or 0)))
    found += [_plane_scene(a) for a in special[:4]]
    found += [_airport_scene(a, aircraft) for a in AIRPORTS]
    found += [_bus_scene(p, buses) for p in PLACES[:8]]
    found += [s for s in (_flood_scene([e for e in events if e.type == "flood"], trains),
                          _weather_scene([e for e in events if e.type == "weather"]), _rain_scene(rain_near, trains)) if s]
    # The tour: quiet places rotate with the clock so each hour looks different.
    turn = now.hour * 7 + now.minute // 10
    for n, scene in enumerate(found):
        scene["news"] = scene["score"] >= NEWS
        if not scene["news"]:                              # a fair shuffle, the same for every viewer
            scene["score"] = min(NEWS - 1, scene["score"] + (n * 13 + turn * 17) % 37)
    found = [s for s in found if s["kind"] not in {"buses", "airport"} or s.get("count", 1) >= 5]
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
    found = top
    if board is not None:
        for scene in [s for s in found if s["kind"] == "trains" and not s["list"]][:4]:
            _with_board(scene, board(scene["crs"]))
    return found


def _with_board(scene: dict, board) -> None:
    if not board:
        return
    from .seo_pages import _clock, _status, tidy_name
    rows = []
    for row in [r for r in board.get("departures") or [] if int(r.get("minutes") or 0) >= 0][:4]:
        status, tone = _status(row)
        rows.append({"main": f"{_clock(row.get('scheduled'))}  {tidy_name(row.get('destination') or '')}",
                     "sub": row.get("operator_name") or "", "value": status, "tone": tone})
    if rows:
        scene["list"], scene["list_title"] = rows, f"Next trains from {scene.get('station') or scene['place']}"


def headlines(rail: dict, sky: dict, uk: dict) -> list[str]:
    """Short national lines for the bar along the bottom."""
    lines = []
    if rail.get("running"):
        lines.append(f"{rail.get('percent_on_time')}% of {_n(rail['running'])} trains on time across Great Britain")
    worst = rail.get("worst_operator")
    if worst:
        lines.append(f"Hardest day on the rails: {worst['operator']}, {worst['percent_late']}% of trains late")
    best = rail.get("best_operator")
    if best and best.get("running"):
        lines.append(f"Most punctual right now: {best['operator']}, {100 - best['percent_late']}% on time")
    stretch = rail.get("worst_stretch")
    if stretch:
        lines.append(f"Slowest stretch of line: {stretch['from']} to {stretch['to']}")
    if sky.get("up"):
        lines.append(f"{_n(sky['up'])} aircraft over the UK" + (f", {sky['military']} of them military" if sky.get("military") else ""))
    for row in uk.get("rows") or []:
        if row.get("label") in {"ROADS", "FLOODS", "WEATHER"} and row.get("headline"):
            lines.append(row["headline"][:1].upper() + row["headline"][1:])
    return lines or ["Live trains, planes and buses across the UK"]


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


def sky_widget(sky: dict) -> dict:
    def model(plane):
        return (plane or {}).get("model_name") or (plane or {}).get("model") or ""
    highest, fastest, airline = sky.get("highest"), sky.get("fastest"), sky.get("busiest_airline")
    return {
        "up": sky.get("up") or 0, "military": sky.get("military") or 0, "rescue": sky.get("rescue") or 0,
        "rows": [r for r in (
            {"label": "Highest", "value": f"{_n(highest['altitude_ft'])} ft", "detail": model(highest)} if highest else None,
            {"label": "Fastest", "value": f"{_n(fastest['speed_kt'])} kt", "detail": model(fastest)} if fastest else None,
            {"label": "Busiest airline", "value": _n(airline["count"]), "detail": airline["operator"]} if airline else None,
        ) if r],
    }


def weather_widget(events: list, rain_near=None) -> dict:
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
    return {
        "flood_warnings": floods["1"] + floods["2"], "flood_alerts": floods["3"],
        "weather_warnings": sum(colours.values()),
        "worst_colour": next((c for c in _COLOURS if colours[c]), None),
        "raining": len(wet), "cities": len(PLACES), "wettest": {"place": wet[0][1], "mm_h": wet[0][0]} if wet else None,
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

    def add(self, now: datetime, on_time, trains: int, aircraft: int) -> None:
        if on_time is None or not trains:
            return
        if self.samples:
            last = datetime.fromisoformat(self.samples[-1]["t"])
            if (now - last).total_seconds() < self.EVERY_SECONDS:
                return
        self.samples = [*self.samples, {"t": now.isoformat(timespec="minutes"), "on_time": on_time,
                                        "trains": trains, "aircraft": aircraft}][-self.KEEP:]
        if self.path is not None:
            try:
                import json
                self.path.write_text(json.dumps(self.samples), encoding="utf-8")
            except OSError:
                pass

    def recent(self, now: datetime, hours: int = 24) -> list[dict]:
        return [s for s in self.samples if (now - datetime.fromisoformat(s["t"])).total_seconds() <= hours * 3600]
