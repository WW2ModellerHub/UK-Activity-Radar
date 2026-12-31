"""British National Grid positions, as Street Manager sends them, to latitude and longitude."""
from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping


def bng_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """Convert EPSG:27700 British National Grid to WGS84 latitude/longitude.

    This compact implementation performs
    the inverse OSGB projection followed by the published seven-parameter
    OSGB36-to-WGS84 Helmert transform, avoiding a heavyweight GIS dependency
    for a single point conversion.
    """

    easting = float(easting)
    northing = float(northing)
    if not (0 <= easting <= 700_000 and 0 <= northing <= 1_300_000):
        raise ValueError("coordinate is outside the British National Grid")

    # Inverse Transverse Mercator on the Airy 1830 ellipsoid.
    a = 6_377_563.396
    b = 6_356_256.909
    f0 = 0.999_601_271_7
    lat0 = math.radians(49)
    lon0 = math.radians(-2)
    n0 = -100_000.0
    e0 = 400_000.0
    e2 = 1 - (b * b) / (a * a)
    n = (a - b) / (a + b)

    lat = lat0
    meridional = 0.0
    while True:
        lat = (northing - n0 - meridional) / (a * f0) + lat
        dlat = lat - lat0
        slat = lat + lat0
        meridional = b * f0 * (
            (1 + n + 1.25 * n**2 + 1.25 * n**3) * dlat
            - (3 * n + 3 * n**2 + 2.625 * n**3) * math.sin(dlat) * math.cos(slat)
            + (1.875 * n**2 + 1.875 * n**3) * math.sin(2 * dlat) * math.cos(2 * slat)
            - (35 / 24) * n**3 * math.sin(3 * dlat) * math.cos(3 * slat)
        )
        if abs(northing - n0 - meridional) < 0.00001:
            break

    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    tan_lat = math.tan(lat)
    nu = a * f0 / math.sqrt(1 - e2 * sin_lat**2)
    rho = a * f0 * (1 - e2) / (1 - e2 * sin_lat**2) ** 1.5
    eta2 = nu / rho - 1
    de = easting - e0

    vii = tan_lat / (2 * rho * nu)
    viii = tan_lat / (24 * rho * nu**3) * (5 + 3 * tan_lat**2 + eta2 - 9 * tan_lat**2 * eta2)
    ix = tan_lat / (720 * rho * nu**5) * (61 + 90 * tan_lat**2 + 45 * tan_lat**4)
    x = 1 / (cos_lat * nu)
    xi = 1 / (cos_lat * 6 * nu**3) * (nu / rho + 2 * tan_lat**2)
    xii = 1 / (cos_lat * 120 * nu**5) * (5 + 28 * tan_lat**2 + 24 * tan_lat**4)
    xiia = 1 / (cos_lat * 5040 * nu**7) * (
        61 + 662 * tan_lat**2 + 1320 * tan_lat**4 + 720 * tan_lat**6
    )

    airy_lat = lat - vii * de**2 + viii * de**4 - ix * de**6
    airy_lon = lon0 + x * de - xi * de**3 + xii * de**5 - xiia * de**7

    # Airy/OSGB36 geodetic -> Cartesian.
    airy_nu = a / math.sqrt(1 - e2 * math.sin(airy_lat) ** 2)
    x1 = airy_nu * math.cos(airy_lat) * math.cos(airy_lon)
    y1 = airy_nu * math.cos(airy_lat) * math.sin(airy_lon)
    z1 = airy_nu * (1 - e2) * math.sin(airy_lat)

    # OSGB36 -> WGS84 Helmert transform (translations in metres, rotations in
    # arc-seconds and scale in parts per million).
    tx, ty, tz = 446.448, -125.157, 542.060
    rx = math.radians(0.1502 / 3600)
    ry = math.radians(0.2470 / 3600)
    rz = math.radians(0.8421 / 3600)
    scale = 1 - 20.4894e-6
    x2 = tx + scale * x1 - rz * y1 + ry * z1
    y2 = ty + rz * x1 + scale * y1 - rx * z1
    z2 = tz - ry * x1 + rx * y1 + scale * z1

    # Cartesian -> WGS84 geodetic.
    wa = 6_378_137.0
    wb = 6_356_752.314_245
    we2 = 1 - (wb * wb) / (wa * wa)
    lon = math.atan2(y2, x2)
    p = math.hypot(x2, y2)
    wlat = math.atan2(z2, p * (1 - we2))
    for _ in range(12):
        wnu = wa / math.sqrt(1 - we2 * math.sin(wlat) ** 2)
        next_lat = math.atan2(z2 + we2 * wnu * math.sin(wlat), p)
        if abs(next_lat - wlat) < 1e-12:
            wlat = next_lat
            break
        wlat = next_lat
    return math.degrees(wlat), math.degrees(lon)


def _flatten_pairs(value: Any) -> list[tuple[float, float]]:
    if isinstance(value, Mapping):
        lower = {str(key).lower(): item for key, item in value.items()}
        if "easting" in lower and "northing" in lower:
            return [(float(lower["easting"]), float(lower["northing"]))]
        if "latitude" in lower and "longitude" in lower:
            return [(float(lower["latitude"]), float(lower["longitude"]))]
        if "coordinates" in lower:
            return _flatten_pairs(lower["coordinates"])
        pairs: list[tuple[float, float]] = []
        for item in value.values():
            pairs.extend(_flatten_pairs(item))
        return pairs
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and all(isinstance(item, (int, float, str)) for item in value[:2]):
            try:
                return [(float(value[0]), float(value[1]))]
            except (TypeError, ValueError):
                return []
        pairs = []
        for item in value:
            pairs.extend(_flatten_pairs(item))
        return pairs
    return []


def street_manager_position(geometry: Any) -> tuple[float, float] | None:
    """Return a representative WGS84 point for a Street Manager geometry.

    The Reporting API leaves the coordinate schema open; live responses have
    historically used BNG WKT while additive releases may expose a GeoJSON-like
    object.  Both are accepted.  A line/polygon is represented by the mean of
    its vertices, which is adequate for a map marker without pretending that it
    is the full work extent.
    """

    if geometry in (None, ""):
        return None
    pairs: list[tuple[float, float]] = []
    if isinstance(geometry, str):
        text = geometry.strip()
        if ";" in text and text.upper().startswith("SRID="):
            text = text.split(";", 1)[1]
        if text.startswith(("{", "[")):
            try:
                pairs = _flatten_pairs(json.loads(text))
            except (json.JSONDecodeError, TypeError, ValueError):
                pairs = []
        if not pairs:
            numbers = [float(item) for item in re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text)]
            pairs = list(zip(numbers[0::2], numbers[1::2]))
    else:
        pairs = _flatten_pairs(geometry)
    if not pairs:
        return None

    a = sum(item[0] for item in pairs) / len(pairs)
    b = sum(item[1] for item in pairs) / len(pairs)
    # Accept already-normalised UK coordinates in either lat/lon or GeoJSON
    # lon/lat order, useful for future additive response formats.
    if 49 <= a <= 61.5 and -9.5 <= b <= 3.5:
        return a, b
    if -9.5 <= a <= 3.5 and 49 <= b <= 61.5:
        return b, a
    try:
        return bng_to_wgs84(a, b)
    except (TypeError, ValueError):
        return None
