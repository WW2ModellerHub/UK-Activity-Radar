"""Where a flight is going: departure and arrival airports by callsign.

The aircraft positions come from adsb.lol, which also publishes a route
database keyed by airline callsign (``POST /api/0/routeset``). A route is
only shown when adsb.lol marks it plausible for the aircraft's position, and
when it fits how the aircraft is flying (``fits``): airlines move callsigns
between flights, so a published route can be some other day's.
"""
from __future__ import annotations

import re
import threading
import time

import requests

from .geo import km as _km

AIRLINE_CALLSIGN = re.compile(r"^[A-Z]{3}[0-9][A-Z0-9]{0,4}$")
FOUND_SECONDS = 30 * 60
MISSING_SECONDS = 10 * 60
REFUSED_SECONDS = 3 * 60 * 60     # longer than any flight is over Britain


def airline_callsign(value: str | None) -> str | None:
    text = re.sub(r"\s+", "", str(value or "")).upper()
    return text if AIRLINE_CALLSIGN.match(text) else None


def _airport_name(airport: dict) -> str | None:
    name = str(airport.get("name") or "").strip()
    for suffix in (" International Airport", " Airport", " Airfield"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name or str(airport.get("location") or "").strip() or None


def _airport(raw: dict | None, code: str | None = None) -> dict | None:
    raw = raw if isinstance(raw, dict) else {}
    iata = str(raw.get("iata") or "").strip().upper() or None
    icao = str(raw.get("icao") or "").strip().upper() or None
    name = _airport_name(raw)
    code = str(code or "").strip().upper() or None
    if not (name or iata or icao or code):
        return None
    out = {"name": name or code or iata or icao, "iata": iata, "icao": icao or (code if code and len(code) == 4 else None)}
    # Where it is, when the route service says: the route can then be drawn.
    try:
        lat = float(raw.get("lat", raw.get("latitude")))
        lon = float(raw.get("lon", raw.get("longitude")))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            out["lat"], out["lon"] = round(lat, 5), round(lon, 5)
    except (TypeError, ValueError):
        pass
    return out


def parse_route(item: dict | None) -> dict | None:
    """One adsb.lol routeset entry -> {origin, destination, via}, or None."""
    if not isinstance(item, dict):
        return None
    if str(item.get("plausible", True)).strip().lower() in {"false", "0", "no"}:
        return None
    airports = item.get("_airports")
    stops: list[dict] = []
    if isinstance(airports, list) and len(airports) >= 2:
        stops = [stop for stop in (_airport(row) for row in airports) if stop]
    else:
        codes = str(item.get("_airport_codes_iata") or item.get("airport_codes") or "").strip()
        if not codes or codes.lower() == "unknown":
            return None
        stops = [stop for stop in (_airport(None, code) for code in codes.split("-")) if stop]
    if len(stops) < 2:
        return None
    return {"origin": stops[0], "destination": stops[-1], "via": stops[1:-1]}


def _bearing(a_lat, a_lon, b_lat, b_lon) -> float:
    import math
    p1, p2, dl = math.radians(a_lat), math.radians(b_lat), math.radians(b_lon - a_lon)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


def _turn(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


NEAR_KM = 40       # by an airport a plane can point any way while it turns


def backwards(a: dict, b: dict, lat: float, lon: float, track, rate=None) -> bool:
    """A plane flying from a to b is pointing at a, away from b: the route
    services hold some legs the wrong way round (Stansted to Luxembourg for a
    plane coming back from Luxembourg), and where the plane is fits both ways.
    Near a only one coming down to land there counts, and near b only one
    climbing away: one turning onto its way or circling to land points
    anywhere."""
    try:
        track = float(track)
        a_lat, a_lon, b_lat, b_lon = float(a["lat"]), float(a["lon"]), float(b["lat"]), float(b["lon"])
    except (KeyError, TypeError, ValueError):
        return False
    if not (_turn(track, _bearing(lat, lon, a_lat, a_lon)) <= 60 and _turn(track, _bearing(lat, lon, b_lat, b_lon)) >= 120):
        return False
    rate = rate if isinstance(rate, (int, float)) else 0
    if _km(lat, lon, a_lat, a_lon) < NEAR_KM and rate > -300:
        return False
    if _km(lat, lon, b_lat, b_lon) < NEAR_KM and rate < 300:
        return False
    return True


def facing(route: dict | None, lat: float, lon: float, track, rate=None) -> dict | None:
    """The route the way the plane is flying it: turned round when it is
    clearly flying it backwards."""
    if not route or lat is None or lon is None or not backwards(route.get("origin") or {}, route.get("destination") or {}, lat, lon, track, rate):
        return route
    return {**route, "origin": route.get("destination"), "destination": route.get("origin"),
            "via": list(reversed(route.get("via") or []))}


def track_of(item):
    """The way a plane is going: its track over the ground, else its heading."""
    track = getattr(item, "bearing", None)
    return track if track is not None else getattr(item, "heading", None)


TOO_STEEP = 350          # feet up per km from an airport: airliners climb and come down at 150 to 250
OUT_OF_THE_WAY_KM = 30   # further from one end than the whole route is long


def _number(value):
    return value if isinstance(value, (int, float)) else None


def _leg_fits(a: dict, b: dict, lat: float, lon: float, altitude: float, track, rate: float) -> bool:
    """Could a plane this high, going this way, be on its way from a to b?"""
    from_a, to_b = _km(lat, lon, a["lat"], a["lon"]), _km(lat, lon, b["lat"], b["lon"])
    if altitude < 15000:        # low down it may point anywhere, turning onto its way or circling to land
        landing_at_a = from_a < NEAR_KM and altitude < 10000 and rate <= -500
        leaving_b = to_b < NEAR_KM and altitude > 5000 and rate >= 500     # lower, it may be going round for another try
        return not (landing_at_a or leaving_b)
    if altitude > TOO_STEEP * from_a or (altitude >= 20000 and altitude > TOO_STEEP * to_b):
        return False            # it cannot have got this high since a, or get down in time for b
    if track is None:
        return True
    direct = _km(a["lat"], a["lon"], b["lat"], b["lon"])
    if to_b > direct + OUT_OF_THE_WAY_KM and not 60 < _turn(track, _bearing(lat, lon, b["lat"], b["lon"])) < 120:
        return False            # heading for b without having got as far as a yet, or leaving them both behind
    return not (from_a > direct + OUT_OF_THE_WAY_KM and _turn(track, _bearing(lat, lon, a["lat"], a["lon"])) >= 120)   # gone past b


def fits(route: dict, plane) -> bool:
    """Whether a plane can be flying this route, from its height and the way it
    is going as well as where it is. A Gatwick to Fuerteventura was shown for a
    plane over Warwick that was still climbing, heading south: on a route that
    long, 90 miles the wrong side of Gatwick is hardly a detour."""
    stops = [route.get("origin"), *(route.get("via") or []), route.get("destination")]
    lat, lon = _number(getattr(plane, "lat", None)), _number(getattr(plane, "lon", None))
    if lat is None or lon is None or any(not stop or stop.get("lat") is None or stop.get("lon") is None for stop in stops):
        return True
    nearest = min(_km(lat, lon, stop["lat"], stop["lon"]) for stop in stops)
    if getattr(plane, "status", None) == "On ground":
        return nearest <= 15
    altitude = _number(getattr(plane, "altitude_ft", None))
    if altitude is None:
        return True
    if nearest > (60 if altitude < 4000 else 130 if altitude < 10000 else 1e9):
        return False            # coming down to, or just up from, some other airport
    track, rate = _number(track_of(plane)), _number(getattr(plane, "vertical_rate_fpm", None)) or 0
    return any(_leg_fits(a, b, lat, lon, altitude, track, rate) for a, b in zip(stops, stops[1:]))


def parse_adsbdb(payload, lat: float, lon: float) -> dict | None:
    """adsbdb.com ``/v0/callsign/{cs}`` -> route, if it fits the aircraft.

    Plausible means the aircraft is not far off the line between the two
    airports: the detour via its position is at most 30% plus 100 km.
    """
    route = ((payload or {}).get("response") or {}) if isinstance(payload, dict) else {}
    route = route.get("flightroute") if isinstance(route, dict) else None
    if not isinstance(route, dict):
        return None
    def airport(raw):
        if not isinstance(raw, dict):
            return None
        return _airport({"name": raw.get("name"), "iata": raw.get("iata_code"), "icao": raw.get("icao_code"),
                         "location": raw.get("municipality"), "lat": raw.get("latitude"), "lon": raw.get("longitude")})
    origin, destination = airport(route.get("origin")), airport(route.get("destination"))
    if not origin or not destination:
        return None
    try:
        a = (float(route["origin"]["latitude"]), float(route["origin"]["longitude"]))
        b = (float(route["destination"]["latitude"]), float(route["destination"]["longitude"]))
        direct = _km(*a, *b)
        if _km(*a, lat, lon) + _km(lat, lon, *b) > direct * 1.3 + 100:
            return None
    except (KeyError, TypeError, ValueError):
        pass
    via = route.get("midpoint")
    return {"origin": origin, "destination": destination, "via": [x for x in [airport(via)] if x]}


class FlightRouteLookup:
    """adsb.lol route set first; adsbdb.com when that is unavailable or unknown."""

    def __init__(self, base_url: str, session: requests.Session | None = None,
                 fallback_url: str = "https://api.adsbdb.com") -> None:
        self.base_url = base_url.rstrip("/")
        self.fallback_url = fallback_url.rstrip("/") if fallback_url else ""
        self._session = session or requests.Session()
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict | None]] = {}
        self._refused: dict[tuple, float] = {}
        self.last_error: str | None = None
        self.last_reason: str | None = None

    def _adsb_lol(self, code: str, lat: float, lon: float) -> dict | None:
        response = self._session.post(
            f"{self.base_url}/api/0/routeset",
            json={"planes": [{"callsign": code, "lat": float(lat), "lng": float(lon)}]},
            timeout=(4, 8),
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload if isinstance(payload, list) else []
        row = next((item for item in rows if str((item or {}).get("callsign") or "").upper() == code), rows[0] if rows else None)
        return parse_route(row)

    def _adsbdb(self, code: str, lat: float, lon: float) -> dict | None:
        response = self._session.get(f"{self.fallback_url}/v0/callsign/{code}", timeout=(4, 8))
        if getattr(response, "status_code", 200) == 404:
            return None
        response.raise_for_status()
        return parse_adsbdb(response.json(), lat, lon)

    def _refuse(self, code: str, route: dict | None, plane) -> bool:
        """Whether a route is wrong for this flight. Once it has been, it stays
        so: further along, the same wrong route can fit where the plane is."""
        if not route:
            return False
        ends = frozenset(str((route.get(end) or {}).get("icao") or (route.get(end) or {}).get("name")) for end in ("origin", "destination"))
        now = time.monotonic()
        with self._lock:
            if self._refused.get((code, ends), 0) > now:
                return True
        if plane is None or fits(facing(route, plane.lat, plane.lon, track_of(plane), getattr(plane, "vertical_rate_fpm", None)), plane):
            return False
        with self._lock:
            if len(self._refused) > 5000:
                self._refused.clear()
            self._refused[(code, ends)] = now + REFUSED_SECONDS
        return True

    def peek(self, callsign: str | None, plane=None) -> tuple[bool, dict | None]:
        """(known, route) from what was looked up lately: never fetches. Not an
        airline callsign is known: there is no route to find. A route that does
        not fit the plane is not known, so that it is looked up again."""
        code = airline_callsign(callsign)
        if code is None:
            return True, None
        with self._lock:
            cached = self._cache.get(code)
        if cached and cached[0] > time.monotonic() and not self._refuse(code, cached[1], plane):
            return True, cached[1]
        return False, None

    def lookup(self, callsign: str | None, lat: float, lon: float, plane=None) -> dict | None:
        """The flight's route, or None. With the ``plane`` itself, one that
        does not fit how it is flying is passed over for the next source's."""
        code = airline_callsign(callsign)
        if code is None:
            self.last_reason = "not_an_airline_callsign"
            return None
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(code)
        if cached and cached[0] > now and not self._refuse(code, cached[1], plane):
            self.last_reason = "cached"
            return cached[1]
        route, errors, refused = None, [], False
        sources = [("adsb.lol", self._adsb_lol)]
        if self.fallback_url:
            sources.append(("adsbdb", self._adsbdb))
        for name, fetch in sources:
            try:
                route = fetch(code, lat, lon)
            except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
                errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:120]}")
                continue
            if self._refuse(code, route, plane):
                route, refused = None, True
            if route:
                break
        failed = route is None and len(errors) == len(sources)
        self.last_error = "; ".join(errors) or None
        self.last_reason = "found" if route else "lookup_failed" if failed else "route_does_not_fit" if refused else "no_published_route"
        with self._lock:
            if len(self._cache) > 5000:
                self._cache.clear()
            ttl = 60 if failed else (FOUND_SECONDS if route else MISSING_SECONDS)
            self._cache[code] = (now + ttl, route)
        return route
