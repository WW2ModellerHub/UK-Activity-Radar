"""Viewers' chat requests for the TV screen, made into scenes.

A request from the YouTube chat (``app.youtube_live``) names what to show:

* ``show``: a town, city, station or postcode: the trains, planes and buses there;
* ``train``: a headcode (1Q15): that train, followed on the map;
* ``board``: a station: its next departures;
* ``plane``: a callsign (BAW117): that flight, followed;
* ``delay``: a place: the trains running late around it, and why, from
  National Rail's own incident notices for its stations.

Each scene is the screen's own kind (trains, special, board, planes) with
``request`` set and who asked, so the screen shows it next and says so. A
request that finds nothing (a place outside Britain, a train not running)
makes no scene: the chat carries on and nothing on screen goes wrong.
"""
from __future__ import annotations

import re
from typing import Callable

from .tv import LATE, _lateness, _near, _nearest_place, _plane_scene, _route, _train_scene, passenger

GB_BOX = (49.8, -8.7, 61.0, 2.1)         # south, west, north, east: Great Britain and its islands
HEADCODE = re.compile(r"\d[A-Z]\d\d")
CALLSIGN = re.compile(r"[A-Z0-9]{3,8}")
HELP = [("!show Leeds", "Fly to any town, city, station or postcode"),
        ("!train 1Q15", "Follow a train by its headcode"),
        ("!board York", "A station's next departures"),
        ("!plane BAW117", "Follow a flight by its callsign"),
        ("!delay Glasgow", "The late trains there, and why")]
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
                  notices: Callable[[str], list[dict]] | None = None) -> dict | None:
    """The scene for one chat request, or None when it finds nothing."""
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
    else:
        scene = None
    if not scene:
        return None
    return {**scene, "key": f"request:{request['id']}", "request": True, "asked_by": str(request.get("name") or "")[:40],
            "news": True, "score": 99}


def help_scene() -> dict:
    """How to steer the screen from the chat: a card in the tour while the stream is live."""
    return {
        "key": "chat:help", "kind": "chat", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0, "stay": True,
        "card": True, "layers": "ta", "kicker": "Steer the map", "why": "Type in the live chat and the map goes there",
        "stats": [], "list_title": "Try typing",
        "list": [{"main": cmd, "sub": what, "value": "", "tone": ""} for cmd, what in HELP]
        + [{"main": "One request each, every few minutes", "sub": "It comes on screen within about two minutes", "value": "", "tone": ""}],
        "fact": "",
        "score": 40, "news": False, "link": "/",
    }
