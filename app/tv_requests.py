"""Viewers' chat requests for the TV screen, made into scenes.

A request from the YouTube chat (``app.youtube_live``) names what to show:

* ``show``: a town, city, station or postcode: the trains, planes and buses there;
* ``train``: a headcode (1Q15): that train, followed on the map;
* ``board``: a station: its next departures;
* ``plane``: a callsign (BAW117): that flight, followed;
* ``delay``: a place: the trains running late around it, and why, from
  National Rail's own incident notices for its stations;
* ``steam``: a steam train on the main line now, or the specials booked later;
* ``rare``: the rarest thing moving now: steam, a railtour, a test train, a
  military or unusual aircraft;
* ``weather``: the weather at a place (or across Britain): rain from the radar,
  the temperature, the Met Office's warnings;
* ``race``: train against car, from a place if one is named;
* ``london``: a tour of London's five airports, one after another: what is
  arriving and leaving each, lowest first.

Each scene is the screen's own kind (trains, special, board, planes) with
``request`` set and who asked, so the screen shows it next and says so. A
request that finds nothing (a place outside Britain, a train not running)
makes no scene: ``missed_note`` says why in a few words, for the screen.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from .tv import (GB, LATE, PLACES, RAIN_ZOOM, _airport_scene, _flag, _km, _lateness, _n, _near, _nearest_place, _plane_scene, _route,
                 _train_scene, _worth_a_scene, passenger, rare_scenes, special_train_scenes, sun_line)

GB_BOX = (49.8, -8.7, 61.0, 2.1)         # south, west, north, east: Great Britain and its islands
HEADCODE = re.compile(r"\d[A-Z]\d\d")
CALLSIGN = re.compile(r"[A-Z0-9]{3,8}")
HELP = [("!show Leeds", "Fly to any town, city, station or postcode"),
        ("!train 1Q15", "Follow a train by its headcode"),
        ("!board York", "A station's next departures"),
        ("!plane BAW117", "Follow a flight by its callsign"),
        ("!delay Glasgow", "The late trains there, and why")]
# The ones with nothing to type after them, on one line of the card.
HELP_MORE = ("!steam  !rare  !weather  !race  !london",
             "Steam on the main line, the rarest thing moving, the rain, train v car, London's five airports")
DELAY_KM = 15            # the trains counted as "around" a place


def _in_gb(lat, lon) -> bool:
    south, west, north, east = GB_BOX
    return isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and south <= lat <= north and west <= lon <= east


def _show(value: str, trains: list, find_place: Callable[[str], list[dict]]) -> dict | None:
    found = next((p for p in find_place(value) or [] if _in_gb(p.get("lat"), p.get("lon"))), None)
    if not found:
        return None
    station = found.get("kind") == "station"
    place = {"place": found["name"], "lat": float(found["lat"]), "lon": float(found["lon"]),
             "zoom": 12.4 if station else 11.2, "km": 6 if station else 12, "crs": found.get("crs")}
    scene = _train_scene(place, trains)
    # The trains and the planes over it: it is their place they asked for.
    return {**scene, "layers": "ta", "kicker": f"You asked · {found['name']}"}


def _train(value: str, trains: list) -> dict | None:
    code = value.upper().replace(" ", "")
    if not HEADCODE.fullmatch(code):
        return None
    running = [t for t in trains if str(t.headcode or "").upper() == code and not getattr(t, "cancelled_at", None)
               and _in_gb(t.lat, t.lon)]
    if not running:
        return None
    from .rail_league import place as tidy
    item = max(running, key=lambda t: (bool(_route(t)), str(getattr(t, "last_updated", "") or "")))
    late, tone = _lateness(item.delay_minutes)
    route = _route(item)
    return {
        "key": f"train:{item.id}", "kind": "special", "place": _nearest_place(item.lat, item.lon).removeprefix("over "),
        "lat": item.lat, "lon": item.lon, "zoom": 11.4, "layers": "t", "follow": item.id,
        "kicker": f"You asked · {code}", "why": f"{code} {route}".strip() if route else f"Following {code}",
        "stats": [{"value": code, "label": "headcode"}, {"value": late, "label": "running", "tone": tone},
                  {"value": tidy(item.next_location or "") or "–", "label": "next"}],
        "list_title": "About this train",
        "list": [r for r in ({"main": item.operator or "", "sub": _nearest_place(item.lat, item.lon), "value": "", "tone": ""}
                             if item.operator else None,) if r],
        "score": 60, "link": f"/live/{item.id}",
    }


def _board(value: str, find_place: Callable[[str], list[dict]], board: Callable[[str], dict | None]) -> dict | None:
    from .tv_boards import board_scene
    station = next((p for p in find_place(value) or [] if p.get("kind") == "station" and p.get("crs")), None)
    if not station:
        return None
    scene = board_scene((station["crs"], station["name"], float(station["lat"]), float(station["lon"])), board(station["crs"]))
    return {**scene, "kicker": f"You asked · {station['name']}"} if scene else None


def _plane(value: str, aircraft: list) -> dict | None:
    sign = value.upper().replace(" ", "")
    if not CALLSIGN.fullmatch(sign):
        return None
    item = next((a for a in aircraft if str(a.name or "").upper().replace(" ", "") == sign and _in_gb(a.lat, a.lon)), None)
    if item is None:
        return None
    return {**_plane_scene(item), "kicker": f"You asked · {sign}"}


def _steam(trains: list, specials: list, now: datetime) -> dict | None:
    """A steam train on the main line now; with none moving, the specials
    booked later today (often steam), said plainly as that."""
    from .tv import _special_kind
    found = special_train_scenes([t for t in trains if _special_kind(t) == "steam"], [], now)
    if found:
        return {**found[0], "kicker": "You asked · Steam"}
    later = special_train_scenes([], specials, now)
    return {**later[0], "kicker": "You asked · No steam moving now · Specials today"} if later else None


def _rare(trains: list, aircraft: list, specials: list, now: datetime) -> dict | None:
    """The rarest thing on the move: steam and railtours, a test train, the
    rare workings across Britain, a military or unusual aircraft."""
    found = [s for s in special_train_scenes(trains, specials, now) if s["key"] != "specials:today"]
    found += rare_scenes(trains)
    planes = sorted((a for a in aircraft if _flag(a) in {"m", "s"} and _worth_a_scene(a) and _in_gb(a.lat, a.lon)),
                    key=lambda a: -(a.cool_score or 0))
    found += [_plane_scene(a) for a in planes[:1]]
    if not found:
        return None
    best = max(found, key=lambda s: s["score"])
    return {**best, "kicker": f"You asked · Rare · {best['kicker']}"}


def _rain_words(rate: float | None, where: str) -> str:
    if rate is None:
        return f"The weather around {where}"
    if rate >= 8:
        return f"Heavy rain over {where}: up to {rate:g} mm an hour"
    if rate >= 0.5:
        return f"Rain around {where}: up to {rate:g} mm an hour"
    return f"Dry over {where} right now"


def _warning_rows(warnings: list, lat: float | None = None, lon: float | None = None, km: float = 150) -> list[dict]:
    from .uk_now import _COLOURS, _weather_kind
    rank = {c: n for n, c in enumerate(_COLOURS)}
    near = [w for w in warnings if str(w.severity).title() in rank
            and (lat is None or _km(w.lat, w.lon, lat, lon) <= km)]
    near.sort(key=lambda w: rank[str(w.severity).title()])
    return [{"main": f"{str(w.severity).title()} warning: {_weather_kind(w)}", "sub": _short(w.subtitle or "", 110),
             "value": "", "tone": "bad" if str(w.severity).title() != "Yellow" else "late"} for w in near[:3]]


def _weather(value: str, find_place: Callable[[str], list[dict]], rain_near, warnings: list,
             temperature: Callable[[float, float], dict | None] | None, now: datetime | None) -> dict | None:
    """The weather where they asked, or across Britain: the radar's rain, the
    nearest big city's temperature, and any Met Office warning near."""
    if not value:
        wet = sorted(((r["max_mm_h"], p["place"]) for p in PLACES
                      if rain_near and (r := rain_near(p["lat"], p["lon"], 15)) and r["max_mm_h"] >= 0.5), reverse=True)
        temps = [(t["temp_c"], p["place"]) for p in PLACES if temperature and (t := temperature(p["lat"], p["lon"]))
                 and t.get("place") == p["place"]]
        rows = _warning_rows(warnings) + [{"main": place, "sub": "Raining now", "value": f"{mm:g} mm/h",
                                           "tone": "bad" if mm >= 4 else "late" if mm >= 1 else ""} for mm, place in wet[:4]]
        why = (f"Raining in {len(wet)} of {len(PLACES)} big cities right now" if wet
               else "Dry in every big city in Britain right now" if rain_near else "The weather across Britain")
        stats = [{"value": _n(len(wet)), "label": "big cities in the rain", "tone": "late" if wet else "good"},
                 {"value": _n(len(warnings)), "label": "Met Office warnings", "tone": "late" if warnings else "good"}]
        if temps:
            warm, cold = max(temps), min(temps)
            stats.append({"value": f"{warm[0]}°C / {cold[0]}°C", "label": f"{warm[1]} / {cold[1]}"})
        return {**GB, "zoom": 5.8, "key": "weather:britain", "kind": "rain", "layers": "t", "rain": True,
                "kicker": "You asked · Weather across Britain", "why": why, "stats": stats,
                "list_title": "Warnings and rain" if rows else "", "list": rows[:5], "score": 60}
    found = next((p for p in find_place(value) or [] if _in_gb(p.get("lat"), p.get("lon"))), None)
    if not found:
        return None
    name, lat, lon = found["name"], float(found["lat"]), float(found["lon"])
    rain = rain_near(lat, lon, 20) if rain_near else None
    rate = rain["max_mm_h"] if rain else None
    temp = temperature(lat, lon) if temperature else None
    why = _rain_words(rate, name) + (f", {temp['temp_c']}°C" if temp else "")
    stats = [{"value": f"{temp['temp_c']}°C", "label": f"at {temp['place']}" if temp.get("place") else "now"} if temp else None,
             {"value": f"{rate:g} mm/h", "label": "heaviest rain within 20 km",
              "tone": "bad" if rate >= 8 else "late" if rate >= 0.5 else "good"} if rate is not None else None,
             {"value": f"{round(100 * rain['share'])}%", "label": "of the area wet"} if rain else None,
             {"value": sun_line(lat, lon, now).split(" ", 1)[-1], "label": sun_line(lat, lon, now).split(" ", 1)[0].lower()}
             if now and sun_line(lat, lon, now) else None]
    rows = _warning_rows(warnings, lat, lon)
    return {"key": f"weather:{name}", "kind": "rain", "place": name, "lat": lat, "lon": lon, "zoom": RAIN_ZOOM,
            "layers": "t", "rain": True, "kicker": f"You asked · Weather in {name}", "why": why,
            "stats": [x for x in stats if x][:3], "list_title": "Met Office warnings near" if rows else "", "list": rows,
            "source": "Rain from the Met Office radar" if rain else "", "score": 60}


def _race(value: str, races: list, find_place: Callable[[str], list[dict]]) -> dict | None:
    """Train against car: one from (or to) the place they named, else the best race on now."""
    if not races:
        return None
    if not value:
        pick = max(races, key=lambda r: r.get("score", 0))
    else:
        want = value.casefold()
        named = [r for r in races if want in str(r.get("place") or "").casefold()
                 or want in str((r.get("anchor") or {}).get("place") or "").casefold()]
        if not named:                          # "!race Wakefield": the race nearest to it
            spot = next((p for p in find_place(value) or [] if _in_gb(p.get("lat"), p.get("lon"))), None)
            named = [r for r in races if spot and _km(r["lat"], r["lon"], float(spot["lat"]), float(spot["lon"])) <= 40]
        if not named:
            return None
        pick = named[0]
    return {**pick, "kicker": f"You asked · {pick['kicker']}"}


# !london: the five airports, each "feet" above the sea as in tv.AIRPORTS, and
# "km" the circle counted (London City's small, to keep Heathrow's out).
LONDON_AIRPORTS = [
    {"place": "Heathrow", "lat": 51.470, "lon": -0.454, "zoom": 10.4, "km": 30, "feet": 83},
    {"place": "Gatwick", "lat": 51.153, "lon": -0.182, "zoom": 10.4, "km": 28, "feet": 202},
    {"place": "London City", "lat": 51.505, "lon": 0.055, "zoom": 11.2, "km": 10, "feet": 19},
    {"place": "Stansted", "lat": 51.885, "lon": 0.235, "zoom": 10.4, "km": 26, "feet": 348},
    {"place": "Luton", "lat": 51.875, "lon": -0.368, "zoom": 10.6, "km": 20, "feet": 526},
]


def _london(aircraft: list) -> list[dict]:
    """A stop at each of London's airports, in turn, with what is coming and
    going. None at all with no aircraft (the feed is down)."""
    if not aircraft:
        return []
    stops = []
    for n, airport in enumerate(LONDON_AIRPORTS, 1):
        scene = _airport_scene(airport, aircraft)
        stops.append({**scene, "kicker": f"London's airports · {n} of {len(LONDON_AIRPORTS)} · {airport['place']}"})
    return stops


def missed_note(request: dict) -> str:
    """What the screen says when a request found nothing, in a few words."""
    what, value = request.get("what"), str(request.get("value") or "")[:30]
    return {"show": f"couldn't find {value} in Britain",
            "train": f"{value.upper()} isn't running right now",
            "board": f"no station called {value}",
            "plane": f"{value.upper()} isn't flying over Britain right now",
            "delay": f"couldn't find {value} in Britain",
            "steam": "no steam or specials on the move right now",
            "rare": "nothing rare on the move right now",
            "weather": f"couldn't find {value} in Britain",
            "race": f"no train v car race from {value} right now" if value else "no train v car race ready right now",
            "london": "the aircraft feed is down right now",
            }.get(what, "couldn't do that one")


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _delay(value: str, trains: list, find_place: Callable[[str], list[dict]],
           stations_near: Callable[[float, float], list[tuple[str, str]]] | None,
           notices: Callable[[str], list[dict]] | None) -> dict | None:
    """The late trains around a place, and what National Rail says is wrong there."""
    found = next((p for p in find_place(value) or [] if _in_gb(p.get("lat"), p.get("lon"))), None)
    if not found:
        return None
    from .rail_league import place as tidy
    name, lat, lon = found["name"], float(found["lat"]), float(found["lon"])
    near = [t for t in _near(trains, lat, lon, DELAY_KM) if not getattr(t, "cancelled_at", None)]
    known = [t for t in near if isinstance(t.delay_minutes, (int, float))]
    late = sorted((t for t in known if t.delay_minutes >= LATE and passenger(t.headcode)), key=lambda t: -t.delay_minutes)
    on_time = round(100 * (len(known) - sum(1 for t in known if t.delay_minutes >= LATE)) / len(known)) if known else None
    # National Rail's notices for the place's own stations (or its nearest),
    # train service problems only, each said once.
    crs = [found["crs"]] if found.get("crs") else []
    if stations_near:
        crs += [code for code, _ in stations_near(lat, lon) if code not in crs]
    said, seen = [], set()
    for code in crs[:3]:
        try:
            rows = (notices(code) if notices else None) or []
        except Exception:
            rows = []
        for row in rows:
            text = str(row.get("text") or "")
            if row.get("category") == "Train service" and text and text not in seen:
                seen.add(text)
                said.append(text)
    if said:
        why = _short(said[0], 150)
    elif late:
        why = f"{len(late)} {'train' if len(late) == 1 else 'trains'} running late, and no incident reported by National Rail"
    else:
        why = f"No delays around {name} right now: the trains are running to time"
    rows = [{"main": f"{t.headcode or ''} to {tidy(t.destination) or 'unknown'}".strip(),
             "sub": " · ".join(x for x in (t.operator, f"next {tidy(t.next_location)}" if t.next_location else "") if x),
             "value": f"+{round(t.delay_minutes)} min", "tone": "bad" if t.delay_minutes >= 15 else "late"} for t in late[:5]]
    return {
        "key": f"delay:{name}", "kind": "late", "place": name, "lat": lat, "lon": lon,
        "zoom": 11.0, "layers": "t", "card": True, "kicker": f"You asked · Delays around {name}", "why": why,
        "fact": " ".join(_short(t, 220) for t in said[1:2]) if len(said) > 1 else "",
        "source": "Reasons from National Rail's incident notices" if said else "",
        "stats": [{"value": f"{len(late)}", "label": "trains late", "tone": "late" if late else "good"},
                  {"value": f"+{round(late[0].delay_minutes)} min" if late else "–", "label": "worst",
                   "tone": "bad" if late and late[0].delay_minutes >= 15 else "late" if late else "good"},
                  {"value": f"{on_time}%" if on_time is not None else "–", "label": f"of {len(near)} on time",
                   "tone": "good" if (on_time or 0) >= 85 else "late" if (on_time or 0) >= 70 else "bad"}],
        "list_title": "Running late nearby" if rows else "", "list": rows, "count": len(near),
        "marks": [{"lat": t.lat, "lon": t.lon, "label": f"{t.headcode or ''} +{round(t.delay_minutes)}".strip(),
                   "tone": "bad" if t.delay_minutes >= 15 else "late"} for t in late[:5]],
        "score": 60,
    }


def request_scene(request: dict, *, trains: list, aircraft: list, find_place: Callable[[str], list[dict]],
                  board: Callable[[str], dict | None],
                  stations_near: Callable[[float, float], list[tuple[str, str]]] | None = None,
                  notices: Callable[[str], list[dict]] | None = None,
                  specials: list = (), races: list = (), rain_near=None, warnings: list = (),
                  temperature: Callable[[float, float], dict | None] | None = None,
                  now: datetime | None = None) -> dict | list[dict] | None:
    """The scene for one chat request (a list of them for a tour), or None
    when it finds nothing.
    ``temperature(lat, lon)`` gives {"place", "temp_c"} for the big city near
    there, or None."""
    what, value = request.get("what"), str(request.get("value") or "")
    if what == "show":
        scene = _show(value, trains, find_place)
    elif what == "train":
        scene = _train(value, trains)
    elif what == "board":
        scene = _board(value, find_place, board)
    elif what == "plane":
        scene = _plane(value, aircraft)
    elif what == "delay":
        scene = _delay(value, trains, find_place, stations_near, notices)
    elif what == "steam" and now is not None:
        scene = _steam(trains, list(specials), now)
    elif what == "rare" and now is not None:
        scene = _rare(trains, aircraft, list(specials), now)
    elif what == "weather":
        scene = _weather(value, find_place, rain_near, list(warnings), temperature, now)
    elif what == "race":
        scene = _race(value, list(races), find_place)
    elif what == "london":
        scene = _london(aircraft)
    else:
        scene = None
    if not scene:
        return None
    asked = {"request": True, "asked_by": str(request.get("name") or "")[:40], "news": True, "score": 99}
    if request.get("own"):          # the channel's own pick, from its line in the chat: not "You asked"
        asked["spotted"] = True
        spot = lambda s: {**s, "kicker": re.sub(r"^You asked", "Spotted", str(s.get("kicker") or ""))}   # noqa: E731
        scene = [spot(stop) for stop in scene] if isinstance(scene, list) else spot(scene)
    if isinstance(scene, list):     # a tour: its stops one after another, each shown once
        return [{**stop, **asked, "key": f"request:{request['id']}" + (f":{n}" if n > 1 else "")} for n, stop in enumerate(scene, 1)]
    return {**scene, **asked, "key": f"request:{request['id']}"}


def help_scene() -> dict:
    """How to steer the screen from the chat: a card in the tour while the stream is live."""
    return {
        "key": "chat:help", "kind": "chat", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0, "stay": True,
        "card": True, "layers": "ta", "kicker": "Steer the map", "why": "Type in the live chat and the map goes there",
        "stats": [], "list_title": "Try typing",
        "list": [{"main": cmd, "sub": what, "value": "", "tone": ""} for cmd, what in (*HELP, HELP_MORE)]
        + [{"main": "One request each, every few minutes", "sub": "It comes on screen within about two minutes", "value": "", "tone": ""}],
        "fact": "",
        "score": 40, "news": False, "link": "/",
    }
