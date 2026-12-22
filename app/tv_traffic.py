"""Traffic scenes for the TV screen: closures and crashes, live London
cameras, city traffic and the roads league.

The map under these scenes shows the trouble as rings, red for closures and
crashes, amber for lanes shut and works, each tagged with its road, over
the live buses on those roads (``layers`` "b"): never an empty map. No live speed colours: TomTom's free terms
are for internal evaluation only.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .road_impact import describe

# Cities whose roads the screen visits in turn, at a zoom where the speed
# colours on the main roads read from across a room.
TRAFFIC_CITIES = [
    {"place": "London", "lat": 51.505, "lon": -0.11, "zoom": 11.4},
    {"place": "Manchester", "lat": 53.475, "lon": -2.25, "zoom": 11.4},
    {"place": "Birmingham", "lat": 52.48, "lon": -1.89, "zoom": 11.4},
    {"place": "Leeds", "lat": 53.80, "lon": -1.55, "zoom": 11.6},
    {"place": "Glasgow", "lat": 55.86, "lon": -4.26, "zoom": 11.6},
    {"place": "Bristol", "lat": 51.455, "lon": -2.59, "zoom": 11.8},
    {"place": "Newcastle", "lat": 54.975, "lon": -1.61, "zoom": 11.8},
    {"place": "Liverpool", "lat": 53.41, "lon": -2.97, "zoom": 11.8},
    {"place": "Edinburgh", "lat": 55.95, "lon": -3.19, "zoom": 11.8},
    {"place": "Cardiff", "lat": 51.48, "lon": -3.18, "zoom": 12.0},
    {"place": "Nottingham", "lat": 52.95, "lon": -1.15, "zoom": 12.0},
    {"place": "Sheffield", "lat": 53.38, "lon": -1.47, "zoom": 12.0},
]

# London landmarks people know on sight. Only the landmark itself counts:
# "Vauxhall Brd Rd/Stanford St" is a side street, not Vauxhall Cross.
FAMOUS = re.compile(r"hyde park c|marble arch|trafalgar|elephant ?(&|and) ?castle|vauxhall cross|tower br|"
                    r"blackwall tun|hammersmith (gyratory|flyover|bdy|broadway)|piccadilly c|park lane|"
                    r"westminster br|london br|kings? cross|old st(reet)? r(ound)?b|aldgate|parliament sq|"
                    r"blackfriars br", re.I)

TFL_CREDIT = "Powered by TfL Open Data"


def _km(lat1, lon1, lat2, lon2) -> float:
    from .tv import _km as km
    return km(lat1, lon1, lat2, lon2)


def _place(lat, lon) -> str:
    from .tv import _nearest_place
    return _nearest_place(lat, lon).removeprefix("over ")


def rush_hour(now: datetime) -> bool:
    minutes = now.hour * 60 + now.minute
    return now.weekday() < 5 and (7 * 60 <= minutes <= 9 * 60 + 30 or 16 * 60 <= minutes <= 18 * 60 + 30)


def road_problems(events: list, now: datetime) -> list[tuple]:
    """(event, plain description) for road trouble happening now, worst first."""
    found = []
    for event in events:
        if event.type not in {"road", "incident"} or (event.details or {}).get("bus_disruption"):
            continue
        if "VMS" in (event.source or "") or "Speed" in (event.source or "") or "Features" in (event.source or ""):
            continue
        try:
            plain = describe(event, now)
        except Exception:
            continue
        if plain["active"] and plain["worth_showing"]:
            found.append((event, plain))
    motorway = lambda e: bool(re.match(r"^(M\d|A\d+\(M\))", e.road or ""))
    found.sort(key=lambda r: (-r[1]["rank"], not motorway(r[0]), r[0].id))
    return found


def _where(plain: dict) -> str:
    where = plain.get("where") or ""
    return "" if where.lower() in plain["title"].lower() else where


def _tone(plain: dict) -> str:
    return "bad" if plain["level"] == "severe" else "late"


def newsworthy(event, plain: dict) -> bool:
    """Something happening that a viewer would care about: a crash or other
    unplanned incident, or a long delay or queue. Planned works and overnight
    closures ("until Mon 21 Dec") are what the road network always looks like."""
    details = event.details or {}
    if (details.get("delay_minutes") or 0) >= 20 or (details.get("queue_metres") or 0) >= 2000:
        return True
    if event.type != "incident" or plain["what"] == "Roadworks":
        return False
    ends = plain.get("ends_at")          # booked to last into tomorrow and beyond: planned, not news
    started = plain.get("starts_at")
    if ends and started:
        try:
            return datetime.fromisoformat(ends) - datetime.fromisoformat(started) <= timedelta(hours=12)
        except ValueError:
            return True
    return True


def _camera_near(cameras: list, lat: float, lon: float, km: float, look=None) -> dict | None:
    """The nearest camera within ``km``. With ``look`` (camera_check.CameraLooks),
    the nearest whose latest picture has been looked at and is fine: a smeared
    one, TfL's grey card or a lens of raindrops is no picture."""
    near = sorted(((_km(lat, lon, c["lat"], c["lon"]), c) for c in cameras if c.get("available", True) and c.get("image_url")),
                  key=lambda r: r[0])
    return next((c for d, c in near if d <= km and (look is None or look(c))), None)


def _camera(camera: dict) -> dict:
    return {"url": camera["image_url"], "name": camera.get("name") or "", "credit": TFL_CREDIT}


def _headline(event, plain: dict) -> str:
    """Where it is, said once: "M6 northbound J3 to J3A", not "Road closed · M6: M6 ..."."""
    where = plain.get("where") or ""
    road = event.road or ""
    if where and road and where.lower().startswith(road.lower()) and where.lower() != road.lower():
        return where
    if where and where.lower() != road.lower():
        return f"{road}: {where}" if road and road.lower() not in where.lower() else where
    return f"{plain['what']} on the {road}" if road else plain["what"]


# Shorter than this, a stretch drawn as a glowing line is a squiggle a few
# pixels long: it gets a circle like any other problem instead.
DRAWN_KM = 2.0


def _stretch(line) -> list[list[float]] | None:
    """The feed's affected stretch as [[lat, lon], ...], or None if it is not usable."""
    if not isinstance(line, list):
        return None
    points = [[float(p[0]), float(p[1])] for p in line
              if isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p)
              and 49 <= p[0] <= 61 and -9 <= p[1] <= 2.5]
    return points if len(points) >= 2 else None


def _drawn(stretch: list | None) -> list | None:
    """The stretch, if it is long enough to draw as a line."""
    return stretch if stretch and _length_km(stretch) >= DRAWN_KM else None


def _length_km(points: list) -> float:
    return sum(_km(a[0], a[1], b[0], b[1]) for a, b in zip(points, points[1:]))


def _km_text(km: float) -> str:
    return f"{km:.1f} km" if km < 10 else f"{round(km)} km"


def _colour(plain: dict) -> str:
    return "#d7372f" if _tone(plain) == "bad" else "#d98a00"


def _highlights(pairs: list) -> tuple[list, list]:
    """Each problem as its own stretch of road, coloured by how bad it is,
    when the feed says which stretch; a circle where it does not."""
    marks, lines = [], []
    for event, plain in pairs:
        stretch = _drawn(_stretch((event.details or {}).get("line")))
        if stretch:
            lines.append({"points": stretch, "colour": _colour(plain), "label": event.road or ""})
        else:
            marks.append({"lat": event.lat, "lon": event.lon, "label": event.road or "", "tone": _tone(plain)})
    return marks, lines


def _incident_scene(event, plain: dict, problems: list, cameras: list, look=None) -> dict:
    details = event.details or {}
    nearby = [(e, p) for e, p in problems if e is not event and _km(e.lat, e.lon, event.lat, event.lon) <= 25]
    impact = (f"{details['delay_minutes']} min" if details.get("delay_minutes")
              else f"{details['queue_metres'] / 1000:.1f} km" if details.get("queue_metres")
              else f"{details['lanes_closed']} lane{'s' if details['lanes_closed'] != 1 else ''}"
              if isinstance(details.get("lanes_closed"), int) and details["lanes_closed"] > 0 else "Closed"
              if plain["what"] == "Road closed" else "–")
    label = ("delay" if details.get("delay_minutes") else "queue" if details.get("queue_metres")
             else "closed" if impact != "–" else "")
    stretch = _stretch(details.get("line"))
    stretch_km = _length_km(stretch) if stretch else 0
    if impact == "–" and stretch_km >= 0.3:      # no delay given, but the feed says how much road is affected
        impact, label = _km_text(stretch_km), "of road affected"
    if impact == "–":                            # the feed gave no delay: say what else is going on round here
        impact, label = str(len(nearby)), "more problems within 25 km"
    # What the feed knows about this one first, then trouble nearby.
    rows = []
    if plain.get("impact"):
        rows.append({"main": plain["impact"], "sub": "Impact", "value": "", "tone": _tone(plain)})
    how = " · ".join(dict.fromkeys(x for x in (details.get("management"), details.get("constriction"))
                                   if x and str(x).lower() not in plain["what"].lower()))
    if how or stretch_km >= 0.3:
        rows.append({"main": how or "Affected stretch", "sub": "Traffic management" if how else "",
                     "value": _km_text(stretch_km) if stretch_km >= 0.3 else "", "tone": ""})
    if plain.get("why"):
        rows.append({"main": plain["why"], "sub": "Cause", "value": "", "tone": ""})
    if plain.get("note"):
        rows.append({"main": str(plain["note"])[:120], "sub": event.source or "", "value": "", "tone": ""})
    rows += [{"main": p["title"], "sub": _where(p), "value": p["when"] if len(p["when"]) <= 12 else "",
              "tone": _tone(p)} for _, p in nearby[:3]]
    camera = _camera_near(cameras, event.lat, event.lon, 1.0, look)
    scene = {
        "key": f"roads:{event.id}", "kind": "roads", "place": _place(event.lat, event.lon),
        "lat": event.lat, "lon": event.lon, "zoom": 11.4, "layers": "b", "road": True,
        "kicker": plain["what"], "why": _headline(event, plain),
        "stats": [{"value": event.road or "–", "label": (details.get("direction") or event.direction or "road").lower()},
                  {"value": impact, "label": label, "tone": _tone(plain) if label != "more problems within 25 km" else ""},
                  {"value": plain["when"], "label": "status", "tone": ""}],
        "list_title": "What we know", "list": rows[:4],
        "source": event.source or "", "score": min(72, 30 + plain["rank"] * 9),
        "until": plain.get("ends_at"),          # the screen drops it after this, even when the feed is stale
    }
    # A motorway shut by an incident (not planned works): breaking news.
    if event.type == "incident" and plain["what"] == "Road closed" and re.match(r"^(M\d|A\d+\(M\))", event.road or ""):
        scene["breaking"] = f"{event.road} closed"
        scene["score"] = 80
    # This one always gets its circle, and its stretch of road when the feed
    # has one; the trouble round about is highlighted the same way.
    marks, lines = _highlights(nearby[:20])
    # Only this one's own stretch decides the framing ("own"): framing the
    # trouble nearby too put the subject under the widgets.
    drawn = _drawn(stretch)
    scene["marks"] = [{"lat": event.lat, "lon": event.lon, "label": "" if drawn else event.road or "", "tone": _tone(plain)}] + marks
    scene["lines"] = ([{"points": drawn, "colour": _colour(plain), "label": event.road or "", "own": True}] if drawn else []) + lines
    if camera:
        scene["camera"] = _camera(camera)
    return scene


def _city_scene(city: dict, problems: list, now: datetime) -> dict:
    near = [(e, p) for e, p in problems if _km(e.lat, e.lon, city["lat"], city["lon"]) <= 20]
    closed = sum(1 for _, p in near if p["what"] in {"Road closed", "Slip road closed"})
    rush = rush_hour(now)
    return {
        "key": f"jams:{city['place']}", "kind": "jams", "place": city["place"], "lat": city["lat"], "lon": city["lon"],
        "zoom": city["zoom"], "layers": "b", "road": True,
        "kicker": "Rush hour" if rush else "On the roads",
        "why": f"{'Rush hour' if rush else 'Traffic'} in {city['place']} right now",
        "stats": [{"value": str(len(near)), "label": "problems within 20 km", "tone": "late" if near else "good"},
                  {"value": str(closed), "label": "roads closed", "tone": "bad" if closed else "good"}],
        "list_title": "Worst on the roads nearby" if near else "",
        "list": [{"main": p["title"], "sub": _where(p), "value": "", "tone": _tone(p)} for _, p in near[:3]],
        **dict(zip(("marks", "lines"), _highlights(near[:20]))),
        "score": 30 if rush else 18,
    }


def _camera_scene(cameras: list, problems: list, turn: int, now: datetime | None = None, look=None) -> dict | None:
    usable = [c for c in cameras if c.get("available", True) and c.get("image_url") and c.get("lat") and c.get("lon")]
    if not usable:
        return None
    # Near the worst trouble in London first, else a junction people know,
    # a different one as the day goes on.
    london = [(e, p) for e, p in problems if _km(e.lat, e.lon, 51.505, -0.11) <= 25]
    camera = next((c for e, _ in london if (c := _camera_near(usable, e.lat, e.lon, 0.8, look))), None)
    trouble = None
    if camera:
        trouble = next(p for e, p in london if _km(e.lat, e.lon, camera["lat"], camera["lon"]) <= 0.8)
    else:
        # Nothing happening by any camera: a landmark by day is still worth a
        # look, but a quiet street in the dark is only a black picture.
        from .tv import is_night
        famous = sorted((c for c in usable if FAMOUS.search(c.get("name") or "")), key=lambda c: c.get("id", ""))
        if not famous or (now is not None and is_night(now, 51.505, -0.11)):
            return None
        start = turn % len(famous)
        camera = next((c for c in famous[start:] + famous[:start] if look is None or look(c)), None)
        if camera is None:
            return None
    near = [(e, p) for e, p in london if _km(e.lat, e.lon, camera["lat"], camera["lon"]) <= 3]
    return {
        "key": f"camera:{camera.get('id')}", "kind": "camera", "place": "London", "lat": camera["lat"], "lon": camera["lon"],
        "zoom": 15.2, "layers": "b", "road": True, "camera": _camera(camera),
        "kicker": "Live camera", "why": f"London traffic camera: {camera.get('name') or 'a London junction'}",
        "stats": [{"value": str(len(near)), "label": "problems within 3 km", "tone": "late" if near else "good"},
                  {"value": trouble["what"] if trouble else "Clear", "label": "nearest trouble" if trouble else "no reported trouble",
                   "tone": _tone(trouble) if trouble else "good"}],
        "list_title": "Nearby" if near else "",
        "list": [{"main": p["title"], "sub": _where(p), "value": "", "tone": _tone(p)} for _, p in near[:2]],
        "score": 40 if trouble else 24,
    }


def _league(problems: list) -> dict | None:
    from .tv import GB
    by_road: dict[str, list] = {}
    for event, plain in problems:
        if event.road and re.match(r"^[AM]\d", event.road):
            by_road.setdefault(event.road, []).append((event, plain))
    ranked = sorted(by_road.items(), key=lambda r: (-len(r[1]), r[0]))[:8]
    # A league needs a leader: four roads at least, one with two problems or more.
    if len(ranked) < 4 or len(ranked[0][1]) < 2:
        return None
    top = len(ranked[0][1])
    closed = lambda rows: any(p["what"] in {"Road closed", "Slip road closed", "Crash"} for _, p in rows)   # noqa: E731
    return {**GB, "key": "data:roads", "kind": "data", "layers": "x", "stay": True, "card": True, "road": True,
            "kicker": "Roads league", "why": f"Most trouble on the roads right now: the {ranked[0][0]}, {top} problems reported",
            "stats": [], "list_title": "Crashes, closures and works on each road", "list": [],
            "bars": [{"label": road, "value": round(100 * len(rows) / top), "text": str(len(rows)),
                      "tone": "bad" if closed(rows) else "late"} for road, rows in ranked],
            # Each problem on the map, with its road's number: the league named
            # the A282 over a map of Britain with nothing on it.
            "marks": [{"lat": event.lat, "lon": event.lon, "label": road, "tone": _tone(plain)}
                      for road, rows in ranked for event, plain in rows if event.lat and event.lon],
            "source": "National Highways and local councils", "score": 22}


def traffic_scenes(events: list, cameras: list, now: datetime, look=None) -> list[dict]:
    """Every traffic scene worth a turn: the worst incidents, two cities'
    traffic (taking turns through the day), a London camera, the league.
    ``look(camera)`` says whether its picture is fine to show (camera_check)."""
    problems = road_problems(events, now)
    found = []
    for event, plain in problems:
        if plain["rank"] < 2 or len(found) >= 3 or not newsworthy(event, plain):
            continue
        if any(_km(event.lat, event.lon, s["lat"], s["lon"]) < 5 for s in found):
            continue
        found.append(_incident_scene(event, plain, problems, cameras, look))
    turn = now.hour * 6 + now.minute // 10
    # Two cities in turn, the ones with trouble to show: with no speed colours
    # a quiet city is only an empty map.
    # A city earns a turn with real trouble: something unplanned going on, or
    # several problems at once in rush hour. One planned closure is not news.
    def busy_city(c):
        near = [(e, p) for e, p in problems if _km(e.lat, e.lon, c["lat"], c["lon"]) <= 20]
        return any(newsworthy(e, p) for e, p in near) or (rush_hour(now) and len(near) >= 3)
    busy = [c for c in TRAFFIC_CITIES if busy_city(c)]
    for n in range(min(2, len(busy))):
        found.append(_city_scene(busy[(turn * 2 + n) % len(busy)], problems, now))
    if (camera := _camera_scene(cameras, problems, turn, now, look)):
        found.append(camera)
    if (league := _league([(e, p) for e, p in problems if newsworthy(e, p)])):
        found.append(league)
    return found
