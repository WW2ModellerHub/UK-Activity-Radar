"""Air temperature now in the TV screen's cities, and sunrise and sunset.

Temperatures come from the nearest weather station reporting to EUMETNET's
surface observations (MeteoGate, CC BY 4.0, no key). Not every city has a
station reporting there: those show no temperature rather than a guess.
Fetched in the background, at most once every 15 minutes, so a screen never
waits for it.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime, timedelta, timezone

import requests

API = "https://api.meteogate.eu/eu-eumetnet-surface-observations/collections/observations/radius"
EVERY_SECONDS = 900
WITHIN_KM = 30
MISSING = -32000           # the service's missing-value markers are about -32766


def _km(lat1, lon1, lat2, lon2) -> float:
    dlat, dlon = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def nearest_temperature(body: dict, lat: float, lon: float) -> dict | None:
    """The newest real 2 m air temperature at the station nearest ``lat, lon``."""
    best = None
    coverages = body.get("coverages") if body.get("type") == "CoverageCollection" else [body]
    for cov in coverages or []:
        try:
            axes = cov["domain"]["axes"]
            x, y = axes["x"]["values"][0], axes["y"]["values"][0]
        except (KeyError, IndexError, TypeError):
            continue
        for name, values in (cov.get("ranges") or {}).items():
            if not name.startswith("air_temperature:2"):
                continue
            real = [v for v in values.get("values") or [] if isinstance(v, (int, float)) and v > MISSING]
            if not real:
                continue
            km = _km(lat, lon, y, x)
            if best is None or km < best["km"]:
                best = {"temp_c": round(real[-1]), "km": round(km)}
    return best


class CityWeather:
    def __init__(self, places: list[dict], fetch=None) -> None:
        self.places = places
        self.temps: dict[str, dict] = {}
        self._at = -1e9
        self._busy = threading.Lock()
        self._fetch = fetch or self._get

    @staticmethod
    def _get(lat: float, lon: float) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(minutes=70)).strftime("%Y-%m-%dT%H:%M:00Z")
        r = requests.get(API, params={"coords": f"POINT({lon} {lat})", "within": WITHIN_KM, "within-units": "Kilometers",
                                      "standard_names": "air_temperature", "datetime": f"{since}/.."}, timeout=20)
        return r.json() if r.status_code == 200 else {}

    def refresh(self) -> None:
        found = {}
        for place in self.places:
            try:
                hit = nearest_temperature(self._fetch(place["lat"], place["lon"]), place["lat"], place["lon"])
            except (requests.RequestException, ValueError):
                hit = None
            if hit:
                found[place["place"]] = hit
        if found:
            self.temps = found

    def get(self, place: str) -> dict | None:
        """The last temperature known for ``place``; starts a refresh in the
        background when it is time, without waiting for it."""
        if time.monotonic() - self._at > EVERY_SECONDS and self._busy.acquire(blocking=False):
            self._at = time.monotonic()

            def run():
                try:
                    self.refresh()
                finally:
                    self._busy.release()
            threading.Thread(target=run, name="city-weather", daemon=True).start()
        return self.temps.get(place)


def sun_times(lat: float, lon: float, day: date) -> tuple[datetime, datetime] | None:
    """Sunrise and sunset (UTC) by the NOAA sunrise equation, to about a
    minute. None in polar day or night (never in the UK)."""
    n = day.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                       - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    decl = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma) - 0.006758 * math.cos(2 * gamma)
            + 0.000907 * math.sin(2 * gamma) - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    phi = math.radians(lat)
    cos_ha = math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl)) - math.tan(phi) * math.tan(decl)
    if not -1 <= cos_ha <= 1:
        return None
    ha = math.degrees(math.acos(cos_ha))
    midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    rise = midnight + timedelta(minutes=720 - 4 * (lon + ha) - eqtime)
    sets = midnight + timedelta(minutes=720 - 4 * (lon - ha) - eqtime)
    return rise, sets
