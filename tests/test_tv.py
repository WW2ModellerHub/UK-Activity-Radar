"""The live TV screen (/tv): a full-screen map that goes where something is happening."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from app import main, rain_radar
from app.tv import NEWS, PLACES, headlines, passenger, positions, scenes
from tests.test_seo_pages import _client

RAIL = {
    "running": 2400, "late": 300, "cancelled": 12, "percent_on_time": 87,
    "worst_operator": {"operator": "Northern", "late": 80, "running": 300, "percent_late": 27, "average_delay": 9},
    "best_operator": {"operator": "Merseyrail", "late": 1, "running": 60, "percent_late": 2, "average_delay": 1},
    "worst_stretch": {"from": "Leeds", "to": "York", "late": 9, "average_delay": 12},
}
SKY = {"up": 640, "military": 7}
UK = {"rows": [{"label": "ROADS", "headline": "41 closures and incidents"}]}
NOW = datetime(2026, 12, 12, 18, 5)
LEEDS = next(p for p in PLACES if p["place"] == "Leeds")


def _vehicle(**kw):
    base = dict(id="v", type="train", lat=52.5, lon=-1.5, delay_minutes=None, headcode=None, name=None, cancelled_at=None,
                heading=None, bearing=None, cool_subtype=None, cool_score=0, emergency=None, altitude_ft=None, speed=None,
                operator=None, route=None, destination=None, origin=None, aircraft_model=None, aircraft_type_code=None,
                cool_explanation=None)
    return SimpleNamespace(**(base | kw))


def _late_trains_at(place, n, minutes=25):
    return [_vehicle(id=f"t{i}", lat=place["lat"] + i * 0.001, lon=place["lon"], delay_minutes=minutes,
                     headcode=f"1A{i:02d}", destination="LONDON KINGS CROSS", operator="LNER") for i in range(n)]


def _build(**kw):
    args = dict(trains=[], aircraft=[], buses=[], events=[], rail=RAIL, sky=SKY, now=NOW)
    return scenes(**(args | kw))


def test_a_cluster_of_late_trains_is_news_and_says_why():
    found = _build(trains=_late_trains_at(LEEDS, 6))
    top = found[0]
    assert top["key"] == "trains:Leeds" and top["news"] and top["score"] >= NEWS
    assert top["why"] == "6 trains running 15+ minutes late around Leeds"
    assert top["list"][0] == {"main": "1A00 to London Kings Cross", "sub": "LNER", "value": "+25 min", "tone": "bad"}
    assert top["layers"] == "t" and top["stats"][1]["value"] == "0%"


def test_a_military_jet_and_an_emergency_get_their_own_scene():
    jet = _vehicle(id="jet", type="aircraft", lat=53.0, lon=-0.5, cool_subtype="military-tanker", cool_score=70,
                   aircraft_model="Airbus Voyager", operator="Royal Air Force", name="TARTN51", altitude_ft=24000, speed=420)
    squawk = _vehicle(id="sq", type="aircraft", lat=51.4, lon=-0.3, emergency="7700", aircraft_model="Boeing 737", name="EZY12")
    found = _build(aircraft=[jet, squawk])
    assert [s["key"] for s in found[:2]] == ["plane:sq", "plane:jet"]
    assert found[0]["why"] == "Emergency squawk 7700: Boeing 737 over London"
    assert found[1]["why"] == "Military: Airbus Voyager 45 km east of Nottingham"
    assert found[1]["list"][0] == {"main": "Airbus Voyager", "sub": "Royal Air Force", "value": "", "tone": ""}
    assert found[1]["stats"][0]["value"] == "24,000 ft" and found[1]["layers"] == "a"


def test_floods_and_weather_warnings_bring_the_map_to_them():
    flood = SimpleNamespace(id="f1", type="flood", severity="1", name="River Severn at Shrewsbury", lat=52.71, lon=-2.75,
                            details={"county": "Shropshire", "river": "River Severn"})
    nearby = SimpleNamespace(id="f2", type="flood", severity="3", name="Upper Severn", lat=52.6, lon=-2.9, details={})
    storm = SimpleNamespace(id="w1", type="weather", severity="Amber", name="Amber • Wind", subtitle="Gusts of 70 mph",
                            lat=55.0, lon=-4.0)
    found = _build(events=[flood, nearby, storm])
    assert found[0]["key"] == "flood:f1" and found[0]["why"] == "Severe flood warning: River Severn at Shrewsbury"
    assert len(found[0]["marks"]) == 2 and found[0]["place"] == "Shropshire"
    weather = next(s for s in found if s["kind"] == "weather")
    assert weather["why"] == "Amber warning for wind" and weather["rain"] and weather["news"]


def test_heavy_rain_from_the_radar_is_a_reason_to_go():
    def rain_near(lat, lon, km):
        return {"max_mm_h": 9.0, "share": 0.4} if abs(lat - 55.86) < 0.01 else {"max_mm_h": 0.0, "share": 0.0}
    rain = next(s for s in _build(rain_near=rain_near) if s["kind"] == "rain")
    assert rain["why"] == "Heavy rain over Glasgow: up to 9 mm an hour" and rain["news"]


def test_quiet_days_tour_the_cities_with_buses_airports_and_departures():
    buses = [_vehicle(id=f"b{i}", type="bus", lat=53.48, lon=-2.24, operator="Stagecoach", route="86") for i in range(12)]
    planes = [_vehicle(id=f"p{i}", type="aircraft", lat=51.47, lon=-0.45, altitude_ft=2000 + i * 500, name=f"BAW{i}",
                       aircraft_model="Airbus A320") for i in range(6)]
    boards = []

    def board(crs):
        boards.append(crs)
        return {"departures": [{"scheduled": "2026-12-12T18:10:00+00:00", "destination": "YORK", "minutes": 5,
                                "operator_name": "Northern", "status": "On time"}]}
    found = _build(buses=buses, aircraft=planes, board=board)
    kinds = {s["kind"] for s in found}
    assert {"trains", "buses", "airport", "overview"} <= kinds and not any(s["news"] for s in found)
    bus = next(s for s in found if s["kind"] == "buses")
    assert bus["why"] == "12 buses on the road in Manchester right now" and bus["stats"][2]["value"] == "86"
    airport = next(s for s in found if s["kind"] == "airport")
    assert airport["place"] == "Heathrow" and airport["list"][0]["value"] == "2,000 ft"
    # At most four boards are asked for, and a quiet train scene shows its next departures.
    assert 1 <= len(boards) <= 4
    quiet = next(s for s in found if s["kind"] == "trains" and s["list"])
    assert quiet["list_title"].startswith("Next trains from") and "York" in quiet["list"][0]["main"]
    # Different hours tour in a different order; the same moment always gives the same order.
    later = [s["key"] for s in _build(buses=buses, aircraft=planes, now=datetime(2026, 12, 12, 21, 40))]
    assert later != [s["key"] for s in found] and [s["key"] for s in _build(buses=buses, aircraft=planes)] == [s["key"] for s in found]


def test_a_busy_day_still_shows_every_kind_and_names_not_codes():
    trains = [t for place in PLACES for t in _late_trains_at(place, 4)]
    buses = [_vehicle(id=f"b{i}", type="bus", lat=53.48, lon=-2.24, operator="Stagecoach", route="86") for i in range(12)]
    jet = _vehicle(id="jet", type="aircraft", lat=50.3, lon=-3.5, cool_subtype="military-transport", aircraft_type_code="ZZZ9")
    at_sea = _vehicle(id="sea", type="aircraft", lat=48.9, lon=-6.5, cool_subtype="military-transport", aircraft_model="C-17")
    found = _build(trains=trains, buses=buses, aircraft=[jet, at_sea])
    assert "plane:sea" not in {s["key"] for s in found}
    assert {"trains", "buses", "planes", "overview"} <= {s["kind"] for s in found}
    plane = next(s for s in found if s["kind"] == "planes")
    assert plane["why"].startswith("Military aircraft (ZZZ9) ") and plane["list"][0]["main"] == "Aircraft (ZZZ9)"


def test_passenger_trains_only():
    assert passenger("1A23") and passenger("2B11") and passenger("9S41")
    assert not passenger("5C65") and not passenger("6M12") and not passenger(None)


def test_positions_are_compact_and_stay_in_the_box():
    items = [
        _vehicle(delay_minutes=7, headcode="1A23"),
        _vehicle(cancelled_at=datetime.now(timezone.utc)),
        _vehicle(lat=57.0),
        _vehicle(type="aircraft", heading=271.6, cool_subtype="military-tanker", name="TARTN51", altitude_ft=24012.4),
        _vehicle(type="aircraft", bearing=10, emergency="7700"),
        _vehicle(type="bus", route="86", delay_minutes=3),
    ]
    box = (-2.0, 52.0, -1.0, 53.0)
    assert positions(items, box) == [["t", 52.5, -1.5, 7, "1A23"], ["a", 52.5, -1.5, 272, "m", "TARTN51", 24012],
                                     ["a", 52.5, -1.5, 10, "e", "", None]]
    assert positions(items, box, "b") == [["b", 52.5, -1.5, 3, "86"]]


def test_the_radar_answers_is_it_raining_here():
    lons, lats = rain_radar.output_grid()
    grid = np.full(lons.shape, np.nan)
    grid[(abs(lats - 55.86) < 0.1) & (abs(lons + 4.25) < 0.15)] = 9.0
    coarse = rain_radar.pool(grid)
    assert rain_radar.rain_in(coarse, 55.86, -4.25, 15)["max_mm_h"] == 9.0
    assert rain_radar.rain_in(coarse, 51.5, -0.12, 15) == {"max_mm_h": 0.0, "share": 0.0}
    radar = rain_radar.RainRadar()
    assert radar.rain_near(55.86, -4.25) is None
    radar.coarse = ("20261212T1100", coarse)
    assert radar.rain_near(55.86, -4.25)["frame"] == "20261212T1100"


def test_headlines():
    lines = headlines(RAIL, SKY, UK)
    assert lines[0] == "87% of 2,400 trains on time across Great Britain"
    assert "640 aircraft over the UK, 7 of them military" in lines and "41 closures and incidents" in lines
    assert headlines({}, {}, {}) == ["Live trains, planes and buses across the UK"]


def test_the_routes(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "_rail_now", lambda: RAIL)
    monkeypatch.setattr(main, "_sky_now", lambda: SKY)
    monkeypatch.setattr(main, "_now", lambda topic: UK)
    monkeypatch.setattr(main, "_live_trains", lambda: _late_trains_at(LEEDS, 4))
    monkeypatch.setattr(main, "_tv_cache", (-1e9, {}))
    monkeypatch.setattr(main.rain_radar, "rain_near", lambda *a, **k: None)   # CI can reach the real radar
    monkeypatch.setattr(main.state, "all", lambda **kw: [])
    monkeypatch.setattr(main.state, "all_events", lambda **kw: [])
    page = client.get("/tv")
    assert page.status_code == 200 and 'src="/static/tv.js' in page.text and "<script>" not in page.text
    assert "noindex" in page.headers["x-robots-tag"]
    data = client.get("/api/tv").json()
    assert data["scenes"][0]["key"] == "trains:Leeds" and data["national"]["trains"] == 2400 and data["headlines"]
    found = client.get("/api/tv/positions", params={"w": -0.6, "s": 51.3, "e": 0.3, "n": 51.7, "kinds": "tbx"})
    assert found.status_code == 200 and found.json() == {"box": [-1.0, 51.0, 0.5, 52.0], "rows": []}
    assert client.get("/api/tv/positions", params={"w": 20, "s": 51, "e": 21, "n": 52}).status_code == 400


def test_the_screen_can_be_captured_but_not_framed(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "settings", replace(main.settings, public_deployment=True))
    assert "frame-ancestors 'none'" in client.get("/tv").headers["content-security-policy"]
