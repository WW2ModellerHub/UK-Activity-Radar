"""Place search results a person can read.

* One row per place: a station found in two sources ("LEICESTER" and
  "Leicester Rail Station", both rail-station:LEI) is shown once, as "Leicester".
* Bus stops say where they are in words: "Bus stop · Hinckley · opposite",
  not NaPTAN shorthand ("opp", "adj", "E-bound").
* Stops near where the map is looking come first: "Leicester Road" in
  Hinckley before one in Essex.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from math import cos, radians
from typing import Callable

_INDICATORS = {
    "opp": "opposite", "adj": "next to", "o/s": "outside", "os": "outside", "nr": "near", "near": "near",
    "after": "after", "before": "before", "by": "by", "at": "at", "in": "in", "on": "on", "corner": "on the corner",
    "inside": "inside", "outside": "outside", "opposite": "opposite",
}
_BOUND = {"n": "northbound", "s": "southbound", "e": "eastbound", "w": "westbound",
          "ne": "north-eastbound", "nw": "north-westbound", "se": "south-eastbound", "sw": "south-westbound"}


def indicator_words(indicator: str | None) -> str | None:
    """'opp' -> 'opposite', 'E-bound' -> 'eastbound', 'Stop A' -> 'Stop A'; codes are dropped."""
    text = str(indicator or "").strip()
    if not text:
        return None
    low = text.casefold().rstrip(".")
    if low in _INDICATORS:
        return _INDICATORS[low]
    bound = re.fullmatch(r"([nsew]{1,2})[- ]?bound", low)
    if bound and bound.group(1) in _BOUND:
        return _BOUND[bound.group(1)]
    if re.fullmatch(r"[0-9]{5,}|[0-9a-z]{8,}", low):          # a stop code, not words
        return None
    return text


def _km2(lat1, lon1, lat2, lon2) -> float:
    dx = (float(lon2) - float(lon1)) * cos(radians(float(lat1))) * 111.32
    dy = (float(lat2) - float(lat1)) * 110.57
    return dx * dx + dy * dy


def tidy_places(rows: list[dict], *, near: tuple[float, float] | None = None,
                town: Callable[[float, float], str | None] | None = None, towns_for: int = 6) -> list[dict]:
    from .seo_pages import tidy_name
    seen: set[str] = set()
    out: list[dict] = []
    for row in rows:
        key = str(row.get("id") or "")
        if key and key in seen:
            continue
        seen.add(key)
        row = dict(row)
        if row.get("place_type") == "rail_station" and row.get("name"):
            row["name"] = tidy_name(row["name"])
        out.append(row)
    stops = [r for r in out if r.get("place_type") == "bus_stop"]
    others = [r for r in out if r.get("place_type") != "bus_stop"]
    if near is not None:
        stops.sort(key=lambda r: _km2(near[0], near[1], r.get("lat", 0), r.get("lon", 0))
                   if r.get("lat") is not None else 1e9)
    towns: list[str | None] = [None] * len(stops)
    if town is not None and stops:
        wanted = stops[:towns_for]
        with ThreadPoolExecutor(max_workers=min(6, len(wanted))) as pool:
            def look(r):
                try:
                    return town(r["lat"], r["lon"]) if r.get("lat") is not None else None
                except Exception:
                    return None
            towns[:len(wanted)] = list(pool.map(look, wanted))
    for row, place in zip(stops, towns):
        raw = str(row.get("subtitle") or "")
        indicator = raw.split("•", 1)[1].strip() if "•" in raw else None
        words = indicator_words(indicator)
        row["subtitle"] = " · ".join(p for p in ("Bus stop", place, words) if p)
        if place:
            row["town"] = place
    return others + stops
