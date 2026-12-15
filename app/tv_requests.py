"""Viewers' chat requests for the TV screen, made into scenes.

A request from the YouTube chat (``app.youtube_live``) names what to show:

* ``show``: a town, city, station or postcode: the trains, planes and buses there;
* ``train``: a headcode (1Q15): that train, followed on the map;
* ``board``: a station: its next departures;
* ``plane``: a callsign (BAW117): that flight, followed.

Each scene is the screen's own kind (trains, special, board, planes) with
``request`` set and who asked, so the screen shows it next and says so. A
request that finds nothing (a place outside Britain, a train not running)
makes no scene: the chat carries on and nothing on screen goes wrong.
"""
from __future__ import annotations

import re
from typing import Callable

from .tv import _lateness, _nearest_place, _plane_scene, _route, _train_scene

GB_BOX = (49.8, -8.7, 61.0, 2.1)         # south, west, north, east: Great Britain and its islands
HEADCODE = re.compile(r"\d[A-Z]\d\d")
CALLSIGN = re.compile(r"[A-Z0-9]{3,8}")
HELP = [("!show Leeds", "Fly to any town, city, station or postcode"),
        ("!train 1Q15", "Follow a train by its headcode"),
        ("!board York", "A station's next departures"),
        ("!plane BAW117", "Follow a flight by its callsign")]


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


def request_scene(request: dict, *, trains: list, aircraft: list, find_place: Callable[[str], list[dict]],
                  board: Callable[[str], dict | None]) -> dict | None:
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
