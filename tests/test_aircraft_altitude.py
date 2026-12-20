"""Plane heights near the ground are true heights, not raw pressure altitude.

Pressure altitude assumes standard air (1013 hPa). On a low-pressure day it
reads high: an A380 rolling down Heathrow's runway at 990 hPa showed 700 ft.
"""
from datetime import datetime, timezone

from app.collectors.adsb_lol import (
    _sea_level_ft,
    parse_adsb_response,
    parse_interesting_aircraft_response,
    parse_nearby_aircraft_response,
)

NOW = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
LHR = (51.47, -0.45)
LOW_DAY = 620          # 990 hPa: pressure altitude reads 620 ft above the true height


def plane(hex_id, true_ft, *, lat=LHR[0], lon=LHR[1], offset=LOW_DAY, gps=True, **extra):
    """A plane at a true height, as the feed sends it on a day with this offset."""
    row = {"hex": hex_id, "lat": lat, "lon": lon, "gs": 140, "flight": hex_id.upper(), "seen_pos": 0,
           "alt_baro": true_ft + offset}
    if gps:
        row["alt_geom"] = round(true_ft + _sea_level_ft(lat, lon))
    return {**row, **extra}


def heights(rows, parse=parse_nearby_aircraft_response):
    planes, _ = parse({"ac": rows}, now=NOW)
    return {p.source_id: p.altitude_ft for p in planes}


def test_sea_level_above_the_gps_ellipsoid_matches_the_geoid():
    assert round(_sea_level_ft(51.47, -0.45)) == 152     # Heathrow, 46.3 m
    assert round(_sea_level_ft(55.95, -3.36)) == 173     # Edinburgh, 52.9 m
    assert round(_sea_level_ft(54.66, -6.22)) == 184     # Belfast, 56.2 m
    # Off the grid it holds the edge value rather than failing.
    assert _sea_level_ft(48.0, -13.5) == _sea_level_ft(49.0, -11.0)


def test_a_plane_on_heathrows_runway_on_a_low_pressure_day_reads_its_true_height():
    rows = [plane("app1", 1500), plane("app2", 2600), plane("app3", 3900),
            # Still sending "airborne" as it slows on the runway, 83 ft above the sea.
            plane("ua7", 83)]
    got = heights(rows)
    assert got["ua7"] == 83
    assert got["app1"] == 1500 and got["app3"] == 3900


def test_planes_with_only_pressure_altitude_are_corrected_from_the_planes_around_them():
    # Multilateration gives no GPS height: the air's offset comes from nearby planes.
    rows = [plane("a1", 1200), plane("a2", 2400), plane("a3", 3300),
            plane("mlat", 83, gps=False)]
    assert heights(rows)["mlat"] == 83


def test_one_bad_gps_height_does_not_skew_the_planes_around_it():
    rows = [plane("a1", 1200), plane("a2", 2400), plane("a3", 3300),
            # GPS height 1,200 ft low: an average of the four would be 300 ft out.
            {**plane("bad", 2000), "alt_geom": round(2000 + _sea_level_ft(*LHR)) - 1200},
            plane("mlat", 83, gps=False)]
    got = heights(rows)
    assert got["mlat"] == 83
    # The bad plane itself still gets the area's correction, not its own.
    assert got["bad"] == 2000


def test_the_air_is_read_locally_not_across_the_country():
    rows = [plane("s1", 1200), plane("s2", 2000), plane("s3", 3000), plane("lhr", 83, gps=False),
            # Glasgow, 5 degrees north, on a high-pressure day.
            *[plane(f"n{i}", 1500 + i * 500, lat=55.87, lon=-4.43, offset=-300) for i in range(3)],
            plane("gla", 26, lat=55.87, lon=-4.43, offset=-300, gps=False)]
    got = heights(rows)
    assert got["lhr"] == 83 and got["gla"] == 26


def test_flight_levels_stay_standard_pressure_and_the_band_between_blends():
    rows = [plane("a1", 1200), plane("a2", 2400), plane("a3", 3300),
            plane("cruise", 35000 - LOW_DAY), plane("climb", 6500 - LOW_DAY)]
    got = heights(rows)
    assert got["cruise"] == 35000                      # FL350 as every tracker shows it
    pressure = 6500
    share = (8000 - pressure) / 3000
    assert got["climb"] == round(pressure - share * LOW_DAY)


def test_a_lone_plane_uses_its_own_gps_height_and_none_leaves_pressure_altitude():
    assert heights([plane("solo", 900)])["solo"] == 900
    assert heights([plane("blind", 900, gps=False)])["blind"] == 900 + LOW_DAY


def test_every_plane_feed_is_corrected():
    sar = {**plane("sar1", 400), "flight": "RESCUE123"}
    voyager = {**plane("ryr1", 400), "flight": "RRR4401", "t": "A332"}
    helpers = [plane("a1", 1200), plane("a2", 2400)]
    assert heights([sar, *helpers], parse_adsb_response)["sar1"] == 400
    assert heights([voyager, *helpers], parse_interesting_aircraft_response)["ryr1"] == 400
