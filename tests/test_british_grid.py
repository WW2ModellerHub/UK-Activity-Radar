from __future__ import annotations

import pytest

from app.british_grid import (
    bng_to_wgs84,
    street_manager_position,
)


def test_bng_to_wgs84_matches_known_central_london_point():
    lat, lon = bng_to_wgs84(530028.746, 180380.094)
    assert lat == pytest.approx(51.50740, abs=0.00015)
    assert lon == pytest.approx(-0.12780, abs=0.00015)


def test_geometry_accepts_bng_wkt_and_geojson_lon_lat():
    assert street_manager_position("SRID=27700;POINT (530028.746 180380.094)") == pytest.approx(
        (51.50740, -0.12780), abs=0.00015
    )
    assert street_manager_position({"type": "Point", "coordinates": [-2.58, 51.45]}) == (-2.58, 51.45)[::-1]


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _Session:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        offset = kwargs["params"]["offset"]
        if offset == 0:
            return _Response({"pagination": {"has_next_page": True, "total_rows": 2}, "rows": [_permit("AAA-01")]})
        return _Response({"pagination": {"has_next_page": False, "total_rows": 2}, "rows": [_permit("BBB-01")]})
