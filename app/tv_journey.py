"""How far along its journey a plane on the TV is: where from, where to, the
miles flown and still to go, and its height over the last few minutes.

Pure: given the plane's position and its published route (from
flight_routes), nothing is fetched here. A route that does not fit where the
plane is (a callsign reused for another leg) gives no journey at all, rather
than a wrong one.
"""
from __future__ import annotations

from .flight_routes import _km, backwards

KM_PER_MILE = 1.609344


def _end(airport: dict | None) -> dict | None:
    if not isinstance(airport, dict) or airport.get("lat") is None or airport.get("lon") is None:
        return None
    code = airport.get("iata") or airport.get("icao") or ""
    name = str(airport.get("name") or code).strip()
    if not code and not name:
        return None
    return {"code": code, "name": name, "lat": float(airport["lat"]), "lon": float(airport["lon"])}


def _detour(a: dict, b: dict, lat: float, lon: float) -> float:
    """How much further than direct it is from a to b by way of the plane."""
    return _km(a["lat"], a["lon"], lat, lon) + _km(lat, lon, b["lat"], b["lon"]) - _km(a["lat"], a["lon"], b["lat"], b["lon"])


def journey(lat: float, lon: float, route: dict | None, callsign: str = "", heights: list | None = None,
            track=None, rate=None) -> dict | None:
    """The leg the plane is flying now, with the distances along it, or None.

    A route with a stop on the way is two legs: the one the plane is on is
    the one it is closest to the line of. With the plane's ``track`` (and
    climb ``rate``), a leg it is clearly flying the other way is turned round.
    """
    if not route or lat is None or lon is None:
        return None
    stops = [_end(route.get("origin")), *[_end(v) for v in route.get("via") or []], _end(route.get("destination"))]
    if any(s is None for s in stops) or len(stops) < 2:
        return None
    legs = list(zip(stops, stops[1:]))
    a, b = min(legs, key=lambda leg: _detour(*leg, lat, lon))
    if track is not None and backwards(a, b, lat, lon, track, rate):
        a, b = b, a
    direct = _km(a["lat"], a["lon"], b["lat"], b["lon"])
    flown, to_go = _km(a["lat"], a["lon"], lat, lon), _km(lat, lon, b["lat"], b["lon"])
    if direct < 20 or flown + to_go > direct * 1.3 + 100:
        return None                                   # not on its way between them: a reused callsign, or no route at all
    out = {"callsign": str(callsign or "").strip(), "from": a, "to": b,
           "flown_mi": round(flown / KM_PER_MILE), "to_go_mi": round(to_go / KM_PER_MILE),
           "share": round(flown / (flown + to_go), 3) if flown + to_go else 0.0}
    # Its height these last minutes, when it is climbing or coming down: a level
    # cruise is a flat line, and the altitude tile already says it.
    feet = [h for h in (heights or []) if isinstance(h, (int, float))]
    if len(feet) >= 3 and max(feet) - min(feet) >= 500:
        out["heights"] = [round(h) for h in feet]
    return out
