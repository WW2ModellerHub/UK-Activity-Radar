"""Distances between places given as latitude and longitude."""
from __future__ import annotations

from math import asin, cos, hypot, radians, sin, sqrt

EARTH_KM = 6371.0


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance."""
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_KM * asin(sqrt(min(1.0, a)))


def box_around(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    """West, south, east, north of a box holding everything within the distance."""
    dlat, dlon = radius_km / 111.0, radius_km / (111.0 * max(0.2, cos(radians(lat))))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def flat_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """As ``km`` to well under 1% within Britain, in half the time: for the busiest loops."""
    return EARTH_KM * hypot(radians(lon2 - lon1) * cos(radians((lat1 + lat2) / 2)), radians(lat2 - lat1))
