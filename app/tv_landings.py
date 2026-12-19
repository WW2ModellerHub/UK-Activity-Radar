"""The TV's landing sequence: the next aircraft coming in to land at a big
airport, each with a countdown to touchdown.

Worked out from the live aircraft alone. An aircraft is on its way in when it
is near the airport, low, not climbing, and either pointing at the airport
or bound for it by its flight plan. Time to touchdown is distance over
ground speed, padded for an aircraft still being turned onto the approach.
"""
from __future__ import annotations

import math
from datetime import datetime

# Each airport's runway names, by which way the aircraft land.
AIRPORTS = [
    {"place": "Heathrow", "lat": 51.4700, "lon": -0.4543, "names": ("heathrow", "egll", "lhr"),
     "west": "27L and 27R", "east": "09L and 09R"},
    {"place": "Gatwick", "lat": 51.1537, "lon": -0.1821, "names": ("gatwick", "egkk", "lgw"),
     "west": "26L", "east": "08R"},
]
WITHIN_KM = 60            # the approach and the turns onto it
TOP_FT = 9000             # above this an aircraft is still in a holding stack or cruising
LEAST = 3                 # fewer than this on the way in is not a sequence
SHOW = 5
PROFILE_KM = 30           # the side view of the approach: its last 30 km
FINAL_KM = 4              # ... of those lined up with the runway: this far either side of its line at most


def _bearing(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


def _turn(a, b) -> float:
    return abs((a - b + 180) % 360 - 180)


def _bound_for(item, airport: dict) -> bool:
    text = str(getattr(item, "destination", None) or "").lower()
    return any(name in text for name in airport["names"])


def arrivals(airport: dict, aircraft: list) -> list[tuple[float, object, float]]:
    """(minutes to touchdown, aircraft, km out) for each aircraft on its way in, soonest first."""
    from .tv import _km, _near
    found = []
    for a in _near(aircraft, airport["lat"], airport["lon"], WITHIN_KM):
        alt, speed, rate = a.altitude_ft, a.speed, a.vertical_rate_fpm
        if not alt or alt < 150 or alt > TOP_FT or not speed or speed < 100:
            continue                                   # on the ground, or not part of the approach
        if isinstance(rate, (int, float)) and rate > 300:
            continue                                   # climbing away: a departure
        km = _km(a.lat, a.lon, airport["lat"], airport["lon"])
        heading = a.heading if isinstance(a.heading, (int, float)) else None
        pointing = heading is not None and _turn(heading, _bearing(a.lat, a.lon, airport["lat"], airport["lon"])) <= 35
        descending = isinstance(rate, (int, float)) and rate <= -300
        if not (_bound_for(a, airport) or (pointing and (descending or alt <= 4000))):
            continue
        # Pointing straight in: the distance is the way. Otherwise the turns onto
        # the approach add about half again.
        minutes = km * (1.0 if pointing else 1.6) / (speed * 1.852 / 60)
        found.append((minutes, a, km))
    return sorted(found, key=lambda f: f[0])


def runway_way(lined_up: list) -> str | None:
    """'west' or 'east': which way the aircraft on final approach are landing."""
    headings = [a.heading for _, a, km in lined_up if km <= 30 and isinstance(a.heading, (int, float))]
    if not headings:
        return None
    x = sum(math.sin(math.radians(h)) for h in headings)
    return "west" if x < 0 else "east"


def on_final(airport: dict, way: str | None, a, km: float) -> bool:
    """Lined up with the runway, out on the side the aircraft come in from.
    The side view draws these alone: one in a holding stack beside the
    airport is as close, but it is not on the way down to the runway."""
    if not way:
        return False
    side = 90.0 if way == "west" else 270.0      # landing westbound, they come in from the east
    off = math.radians(_turn(_bearing(airport["lat"], airport["lon"], a.lat, a.lon), side))
    return math.cos(off) > 0 and km * math.sin(off) <= FINAL_KM


def landing_scene(airport: dict, aircraft: list, now: datetime) -> dict | None:
    from .tv import _feet, _plane_name
    coming = arrivals(airport, aircraft)
    if len(coming) < LEAST:
        return None
    at = now.timestamp()
    first_minutes, first, _ = coming[0]
    way = runway_way(coming)
    furthest = max(coming[:SHOW], key=lambda f: f[2])[1]

    def row(minutes, a, km):
        name = _plane_name(a).removeprefix("aircraft ")
        origin = getattr(a, "origin", None)
        return {"main": f"{a.name or ''}  {name}".strip(), "sub": f"From {origin}" if origin else (a.operator or f"{round(km)} km out"),
                "value": f"{max(1, round(minutes))} min", "at": round(at + minutes * 60), "tone": ""}
    # The approach seen from the side: each plane in the last few miles at its
    # distance out and its height, on the glide path down to the runway.
    profile = [{"name": (a.name or "").strip(), "km": round(km, 2), "ft": round(a.altitude_ft), "at": round(at + m * 60)}
               for m, a, km in coming[:SHOW] if km <= PROFILE_KM and (a.name or "").strip() and on_final(airport, way, a, km)]
    return {
        "key": f"landings:{airport['place']}", "kind": "landings", "place": airport["place"],
        "lat": airport["lat"], "lon": airport["lon"], "zoom": 10.6,
        "anchor": {"lat": furthest.lat, "lon": furthest.lon}, "layers": "a",
        "kicker": f"Landing at {airport['place']}",
        "why": f"{len(coming)} aircraft lining up to land at {airport['place']}",
        "stats": [{"value": f"{max(1, round(first_minutes))} min", "label": "next touchdown", "at": round(at + first_minutes * 60)},
                  {"value": str(len(coming)), "label": "on the way in"},
                  {"value": airport[way] if way else _feet(first) or "–", "label": "runway in use" if way else "lowest"}],
        "list_title": "Next to land", "list": [row(*c) for c in coming[:SHOW]],
        "source": "Times to touchdown are estimates from each aircraft's speed and distance",
        "score": 44 + min(6, len(coming)), "count": len(coming),
        # The arrivals view: each of the next to land tagged on the map with its
        # flight and minutes to touchdown, and the final approach drawn in.
        "marks": [{"lat": a.lat, "lon": a.lon, "label": " · ".join(x for x in ((a.name or "").strip(), f"{max(1, round(m))} min") if x),
                   "tone": "air"} for m, a, _ in coming[:SHOW]],
        "lines": [approach(airport, way)] if way else [],
        **({"chart": "approach", "profile": {"runway": airport[way] if way else "", "planes": profile}} if profile else {}),
    }


def approach(airport: dict, way: str, km: float = 22.0) -> dict:
    """The final approach as a line: from the runway out along the way the
    aircraft come in (from the east when they land westbound)."""
    bearing = 90.0 if way == "west" else 270.0
    lat, lon = airport["lat"], airport["lon"]
    far = (lat, lon + math.sin(math.radians(bearing)) * km / (111.32 * math.cos(math.radians(lat))))
    return {"points": [[lat, lon], [round(far[0], 5), round(far[1], 5)]], "colour": "#1a56db", "tone": "air",
            "label": f"Landing on runway {airport[way]}"}


def landing_scenes(aircraft: list, now: datetime) -> list[dict]:
    return [s for s in (landing_scene(a, aircraft, now) for a in AIRPORTS) if s]
