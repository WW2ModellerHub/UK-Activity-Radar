"""The live TV screen (/tv): a full-screen map that goes where something is happening."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from app import main, rain_radar, tv_server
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
                cool_explanation=None, next_location=None, train_uid=None, vertical_rate_fpm=None, last_updated=None)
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
    squawk = _vehicle(id="sq", type="aircraft", lat=51.4, lon=-0.3, emergency="7700", aircraft_model="Boeing 737", name="EZY12",
                      altitude_ft=9000, speed=250)
    found = _build(aircraft=[jet, squawk])
    assert [s["key"] for s in found[:2]] == ["plane:sq", "plane:jet"]
    assert found[0]["why"] == "Emergency squawk 7700: Boeing 737 over London"
    assert found[1]["why"] == "Military: Airbus Voyager 45 km east of Nottingham"
    # The type is already in the title, so the first row is who flies it.
    assert found[1]["list"][0] == {"main": "Royal Air Force", "sub": "", "value": "", "tone": ""}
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
    assert found[0]["marks"][0]["label"] == "River Severn" and found[0]["marks"][1]["label"] == ""
    assert [x["label"] for x in found[0]["stats"]] == ["flood warning within 40 km", "flood alert nearby", "warning in force in England"]
    weather = next(s for s in found if s["kind"] == "weather")
    assert weather["why"] == "Amber warning for wind" and weather["rain"] and weather["news"]


def test_a_flood_alert_on_its_own_is_no_scene_and_late_trains_are_not_flood_news():
    alert = SimpleNamespace(id="f3", type="flood", severity="3", name="The tidal Rivers Bure, Ant and Thurne", lat=52.7,
                            lon=1.6, details={})
    norwich = {"place": "Norwich", "lat": 52.63, "lon": 1.31}
    assert not [s for s in _build(events=[alert], trains=_late_trains_at(norwich, 3)) if s["kind"] == "floods"]
    warning = SimpleNamespace(id="f4", type="flood", severity="2", name="River Wensum at Norwich", lat=52.64, lon=1.29,
                              details={"river": "River Wensum"})
    flood = next(s for s in _build(events=[alert, warning], trains=_late_trains_at(norwich, 3)) if s["kind"] == "floods")
    assert [row["main"] for row in flood["list"]] == ["River Wensum at Norwich", "The tidal Rivers Bure, Ant and Thurne"]
    assert flood["stats"][0] == {"value": "1", "label": "flood warning within 40 km", "tone": "bad"}


def test_heavy_rain_from_the_radar_is_a_reason_to_go():
    def rain_near(lat, lon, km):
        return {"max_mm_h": 9.0, "share": 0.4} if abs(lat - 55.86) < 0.01 else {"max_mm_h": 0.0, "share": 0.0}
    glasgow = next(p for p in PLACES if p["place"] == "Glasgow")
    rain = next(s for s in _build(rain_near=rain_near, trains=_late_trains_at(glasgow, 2)) if s["kind"] == "rain")
    assert rain["why"] == "Heavy rain over Glasgow: up to 9 mm an hour" and rain["news"]
    # The trains there: how late they are in the rain.
    assert rain["stats"][1] == {"value": "0%", "label": "of 2 trains on time", "tone": "bad"} and rain["stats"][2]["value"] == "2"
    assert rain["list_title"] == "Late trains in the rain" and rain["list"][0]["value"] == "+25 min"
    # The radar is a kilometre a pixel: never so close that its squares show.
    assert all(s["zoom"] <= 7 for s in _build(rain_near=rain_near, trains=_late_trains_at(glasgow, 2)) if s.get("rain"))


def test_quiet_days_tour_the_cities_with_buses_airports_and_departures():
    buses = [_vehicle(id=f"b{i}", type="bus", lat=53.48, lon=-2.24, operator="Stagecoach", route="86") for i in range(24)]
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
    assert bus["why"] == "24 buses on the road in Manchester right now" and bus["stats"][2]["value"] == "Route 86"
    airport = next(s for s in found if s["kind"] == "airport")
    assert airport["place"] == "Heathrow" and airport["list"][0]["value"] == "1,900 ft up"          # 2,000 ft above the sea, Heathrow is 83 ft up
    # At most four boards are asked for, and a quiet train scene shows its next departures.
    assert 1 <= len(boards) <= 4
    quiet = next(s for s in found if s["kind"] == "trains" and s["list"])
    assert quiet["list_title"].startswith("Next trains from") and "York" in quiet["list"][0]["main"]
    # Different hours tour in a different order; the same moment always gives the same order.
    later = [s["key"] for s in _build(buses=buses, aircraft=planes, board=board, now=datetime(2026, 12, 12, 21, 40))]
    assert later != [s["key"] for s in found] and [s["key"] for s in _build(buses=buses, aircraft=planes, board=board)] == [s["key"] for s in found]


def test_a_busy_day_still_shows_every_kind_and_names_not_codes():
    trains = [t for place in PLACES for t in _late_trains_at(place, 4)]
    buses = [_vehicle(id=f"b{i}", type="bus", lat=53.48, lon=-2.24, operator="Stagecoach", route="86") for i in range(24)]
    jet = _vehicle(id="jet", type="aircraft", lat=50.3, lon=-3.5, cool_subtype="military-transport", aircraft_model="Airbus A400M",
                   altitude_ft=20000, speed=300)
    at_sea = _vehicle(id="sea", type="aircraft", lat=48.9, lon=-6.5, cool_subtype="military-transport", aircraft_model="C-17",
                      altitude_ft=30000, speed=400)
    # Parked, unnamed or without data: no story.
    glider = _vehicle(id="glider", type="aircraft", lat=54.2, lon=-1.4, cool_subtype="military-trainer", aircraft_type_code="ZZZ9",
                      name="TOPCLFE2", speed=2)
    blank = _vehicle(id="blank", type="aircraft", lat=50.7, lon=-1.6, cool_subtype="military-transport", name="Special aircraft 445566")
    found = _build(trains=trains, buses=buses, aircraft=[jet, at_sea, glider, blank])
    assert {s["key"] for s in found if s["kind"] == "planes"} == {"plane:jet"}
    assert {"trains", "buses", "planes", "overview"} <= {s["kind"] for s in found}


def test_a_coastguard_helicopter_is_search_and_rescue():
    heli = _vehicle(id="sar1", type="sar", lat=53.0, lon=-3.4, cool_score=80, aircraft_model="Sikorsky S-92",
                    name="HM Coastguard G-MCGY", operator="HM Coastguard", altitude_ft=6200, speed=81)
    scene = next(s for s in _build(aircraft=[heli]) if s["kind"] == "planes")
    assert scene["why"].startswith("Search and rescue: Sikorsky S-92 ")


def test_passenger_trains_only():
    assert passenger("1A23") and passenger("2B11") and passenger("9S41")
    assert not passenger("5C65") and not passenger("6M12") and not passenger(None)


def test_positions_are_compact_and_stay_in_the_box():
    items = [
        _vehicle(delay_minutes=7, headcode="1A23"),
        _vehicle(cancelled_at=datetime.now(timezone.utc)),
        _vehicle(lat=57.0),
        _vehicle(type="aircraft", heading=271.6, cool_subtype="military-tanker", name="TARTN51", altitude_ft=24012.4,
                 speed=412.6, speed_unit="kt", vertical_rate_fpm=-1200),
        _vehicle(type="aircraft", bearing=10, emergency="7700"),
        _vehicle(type="bus", route="86", delay_minutes=3),
    ]
    box = (-2.0, 52.0, -1.0, 53.0)
    assert positions(items, box) == [["t", 52.5, -1.5, 7, "1A23"], ["a", 52.5, -1.5, 272, "m", "TARTN51", 24012, 413, -1],
                                     ["a", 52.5, -1.5, 10, "e", "", None, None, 0]]
    assert positions(items, box, "b") == [["b", 52.5, -1.5, 3, "86"]]


def test_a_blip_with_no_name_height_or_speed_is_unidentified_not_a_plane():
    box = (-2.0, 52.0, -1.0, 53.0)
    def flag(**kw):
        row = positions([_vehicle(type="aircraft", cool_subtype="military-unresolved", **kw)], box)[0]
        return row[4], row[5]
    assert flag(name="Special aircraft 43C1A2") == ("u", "")
    # Its place is the receiver's that heard it, whatever else it says.
    assert flag(name="Aircraft 43C1A2", position_source="Mode S", altitude_ft=24000) == ("u", "")
    # A name, a type, a height and speed of its own, on the ground, or an emergency: as before.
    assert flag(name="ASCOT12") == ("m", "ASCOT12")
    assert flag(name="Special aircraft 43C1A2", aircraft_type_code="A400") == ("m", "")
    assert flag(name="Special aircraft 43C1A2", altitude_ft=9000, speed=300, speed_unit="kt") == ("m", "")
    assert flag(name="Special aircraft 43C1A2", status="On ground") == ("m", "")
    assert flag(name="Special aircraft 43C1A2", emergency="7700") == ("e", "")
    # A parked one with a bare code is no mystery, and its code is no label.
    assert positions([_vehicle(type="aircraft", name="Aircraft 4259D2")], box)[0][4:6] == ["", ""]


def test_a_blank_callsign_is_no_callsign():
    from app.collectors.adsb_lol import parse_interesting_aircraft_response, parse_nearby_aircraft_response
    row = {"hex": "43c1a2", "flight": "@@@@@@@@", "lat": 52.5, "lon": -1.5, "dbFlags": 1, "type": "mode_s", "seen_pos": 1}
    for parse in (parse_interesting_aircraft_response, parse_nearby_aircraft_response):
        found = parse({"ac": [row, {**row, "hex": "43c1a3", "r": "ZM400"}, {**row, "hex": "43c1a4", "flight": "RRR12  "}]})[0]
        assert [v.name.split()[-1] for v in found] == ["43C1A2", "ZM400", "RRR12"]
        assert found[0].position_source == "Mode S" and positions(found[:1], (-2.0, 52.0, -1.0, 53.0))[0][4:6] == ["u", ""]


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
    monkeypatch.setattr(tv_server, "_tv_cache", (-1e9, {}))
    from app.city_weather import CityWeather
    from app.tv import AirportTraffic, DayHistory
    monkeypatch.setattr(tv_server, "_tv_history", DayHistory(None))
    monkeypatch.setattr(tv_server, "_tv_airports", AirportTraffic())
    from app.tv_counters import DayCounters
    monkeypatch.setattr(tv_server, "_tv_counters", DayCounters(None))
    weather = CityWeather(PLACES, fetch=lambda lat, lon: {})
    weather._at = 1e18                                                        # never fetches in a test
    weather.temps = {"Leeds": {"temp_c": 6, "km": 4}}
    monkeypatch.setattr(tv_server, "_tv_weather", weather)
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_did_you_know", lambda: [])
    monkeypatch.setattr(main.traffic_cameras, "for_bounds", lambda **_: {"cameras": []})
    monkeypatch.setattr(main.rain_radar, "rain_near", lambda *a, **k: None)   # CI can reach the real radar
    monkeypatch.setattr(main.state, "all", lambda **kw: [])
    monkeypatch.setattr(main.state, "all_events", lambda **kw: [])
    page = client.get("/tv")
    assert page.status_code == 200 and 'src="/static/tv.js' in page.text and "<script>" not in page.text
    assert "noindex" in page.headers["x-robots-tag"]
    data = client.get("/api/tv").json()
    assert data["scenes"][0]["key"] == "trains:Leeds" and data["national"]["trains"] == 2400 and data["headlines"] and data["news"]
    assert set(data["widgets"]) == {"punctuality", "operators", "sky", "weather", "delays", "stations", "airports",
                                    "share", "freight", "counters"}
    assert data["widgets"]["freight"] == {"moving": 0, "rows": []} and data["widgets"]["counters"]["rows"][0]["key"] == "miles"
    assert data["scenes"][0]["weather"] == {"place": "Leeds", "temp_c": 6}
    assert data["scenes"][0]["temp"] == "Leeds 6°C" and data["scenes"][0]["sun"].startswith(("Sunrise", "Sunset"))
    found = client.get("/api/tv/positions", params={"w": -0.6, "s": 51.3, "e": 0.3, "n": 51.7, "kinds": "tbx"})
    assert found.status_code == 200 and found.json() == {"box": [-1.0, 51.0, 0.5, 52.0], "rows": []}
    assert client.get("/api/tv/positions", params={"w": 20, "s": 51, "e": 21, "n": 52}).status_code == 400


def test_the_screen_can_be_captured_but_not_framed(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "settings", replace(main.settings, public_deployment=True))
    assert "frame-ancestors 'none'" in client.get("/tv").headers["content-security-policy"]


def test_widgets_for_the_left_of_the_screen(tmp_path):
    from app.tv import DayHistory, operator_bars, sky_widget, weather_widget
    bars = operator_bars([{"operator": "Northern", "running": 300, "late": 80, "cancelled": 4},
                          {"operator": "c2c", "running": 50, "late": 1, "cancelled": 0},
                          {"operator": "Tiny", "running": 3, "late": 3}])
    assert bars == [{"operator": "Northern", "running": 300, "on_time": 72}, {"operator": "c2c", "running": 50, "on_time": 98}]
    sky = sky_widget({"up": 500, "military": 4, "highest": {"model_name": "Gulfstream G650", "altitude_ft": 49000},
                      "busiest_airline": {"operator": "easyJet", "count": 61}})
    assert sky["rows"] == [{"label": "Highest", "value": "49,000 ft", "detail": "Gulfstream G650"},
                           {"label": "Busiest airline", "value": "61", "detail": "easyJet"}]
    events = [SimpleNamespace(type="flood", severity="2"), SimpleNamespace(type="flood", severity="3"),
              SimpleNamespace(type="weather", severity="Amber")]
    wx = weather_widget(events, lambda lat, lon, km: {"max_mm_h": 3.0 if lat > 55.8 else 0.0, "share": 0.1})
    assert (wx["flood_warnings"], wx["flood_alerts"], wx["weather_warnings"], wx["worst_colour"]) == (1, 1, 1, "Amber")
    assert wx["raining"] == 3 and wx["wettest"]["mm_h"] == 3.0          # Glasgow, Edinburgh, Aberdeen
    # Punctuality through the day: one sample per five minutes, kept on disk.
    path = tmp_path / "tv-history.json"
    history = DayHistory(path)
    history.add(datetime(2026, 12, 12, 9, 0), 88, 1200, 400)
    history.add(datetime(2026, 12, 12, 9, 2), 70, 1200, 400)           # too soon: skipped
    history.add(datetime(2026, 12, 12, 9, 5), 85, 1250, 410)
    history.add(datetime(2026, 12, 12, 9, 10), None, 0, 0)             # no feed: skipped
    assert [s["on_time"] for s in DayHistory(path).recent(datetime(2026, 12, 12, 10, 0))] == [88, 85]
    assert DayHistory(path).recent(datetime(2026, 12, 13, 9, 3)) == [{"t": "2026-12-12T09:05", "on_time": 85, "trains": 1250, "aircraft": 410}]


def test_a_plane_at_sea_keeps_land_in_view_and_asks_for_its_photo():
    near = _vehicle(id="aircraft:abc", type="aircraft", lat=52.48, lon=-1.95, cool_subtype="military-transport", aircraft_model="C-17",
                    altitude_ft=20000, speed=300)
    off = _vehicle(id="aircraft:def", type="aircraft", lat=50.2, lon=-4.3, cool_subtype="military-transport", aircraft_model="C-17",
                   altitude_ft=20000, speed=300)
    found = {s["key"]: s for s in _build(aircraft=[near, off])}
    assert found["plane:aircraft:abc"]["anchor"] is None and found["plane:aircraft:abc"]["photo"] == "aircraft:abc"
    assert found["plane:aircraft:def"]["anchor"]["place"] == "Exeter"


def test_the_photo_is_an_openly_licensed_commons_picture(monkeypatch):
    client = _client(monkeypatch)
    plane = _vehicle(id="aircraft:abc", type="aircraft")
    monkeypatch.setattr(main.state, "get", lambda key: plane if key == "aircraft:abc" else None)
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: {
        "ok": True, "thumbnail_url": "https://upload.wikimedia.org/x.jpg", "artist": "Jane  Smith", "license": "CC BY-SA 4.0",
        "match_kind": "type_reference"})
    assert client.get("/api/tv/photo/aircraft:abc").json() == {
        "ok": True, "url": "https://upload.wikimedia.org/x.jpg", "type_photo": True,
        "credit": "Photo: Jane Smith · CC BY-SA 4.0 · Wikimedia Commons"}
    assert client.get("/api/tv/photo/aircraft:zzz").json() == {"ok": False}


def test_a_place_fact_rings_the_spot_and_shows_a_photo_of_the_landmark(monkeypatch):
    from app import tv
    from app.tv_facts import PHOTOS, PLACE_FACTS
    ribblehead = next(f for f in PLACE_FACTS if f["key"] == "ribblehead")
    monkeypatch.setattr(tv, "place_fact", lambda n: ribblehead)
    fact = next(s for s in _build() if s["key"] == "fact:ribblehead")
    assert fact["marks"] == [{"lat": 54.2104, "lon": -2.3701, "label": "Ribblehead Viaduct", "tone": "place"}]
    assert fact["place_photo"] == "ribblehead"
    # A whole-country fact rings nothing; a city fact rings the spot it means.
    country = next(f for f in PLACE_FACTS if f["key"] == "rail-network-size")
    monkeypatch.setattr(tv, "place_fact", lambda n: country)
    fact = next(s for s in _build() if s["key"] == "fact:rail-network-size")
    assert "marks" not in fact and "place_photo" not in fact
    first = next(f for f in PLACE_FACTS if f["key"] == "underground-1863")
    monkeypatch.setattr(tv, "place_fact", lambda n: first)
    assert next(s for s in _build() if s["key"] == "fact:underground-1863")["marks"][0]["label"] == "Farringdon"
    assert set(PHOTOS) <= {f["key"] for f in PLACE_FACTS}


def test_a_fact_about_a_line_draws_the_line_through_its_stations(monkeypatch):
    from app import tv
    from app.tv_facts import LINES, PLACE_FACTS
    assert set(LINES) <= {f["key"] for f in PLACE_FACTS}
    lizzie = next(f for f in PLACE_FACTS if f["key"] == "elizabeth-line")
    monkeypatch.setattr(tv, "place_fact", lambda n: lizzie)
    fact = next(s for s in _build() if s["key"] == "fact:elizabeth-line")
    lines = fact["lines"]
    assert [l["label"] for l in lines] == ["Elizabeth line", "", ""] and {l["colour"] for l in lines} == {"#6950a1"}
    assert lines[0]["points"][0] == [51.4588, -0.9718] and lines[0]["points"][-1] == [51.6309, 0.3299]   # Reading to Shenfield
    assert fact["zoom"] < 10 and "marks" not in fact                       # the whole line in view, not one end ringed
    first = next(f for f in PLACE_FACTS if f["key"] == "underground-1863")
    monkeypatch.setattr(tv, "place_fact", lambda n: first)
    fact = next(s for s in _build() if s["key"] == "fact:underground-1863")
    assert fact["lines"][0]["label"].startswith("Metropolitan") and fact["marks"][0]["label"] == "Farringdon"
    for line in LINES.values():                                            # every station is in Britain, in order along the line
        for route in line["routes"]:
            assert len(route) >= 2 and all(49.8 < lat < 61 and -8 < lon < 2 for lat, lon in route)


def test_the_landmark_photo_is_an_openly_licensed_commons_picture(monkeypatch):
    client = _client(monkeypatch)
    asked = []
    monkeypatch.setattr(main.media_lookup, "place", lambda query, require, article=None: asked.append(article) or {
        "ok": True, "thumbnail_url": "https://upload.wikimedia.org/r.jpg", "artist": "A  Walker", "license": "CC BY 2.0"})
    assert client.get("/api/tv/place-photo/ribblehead").json() == {
        "ok": True, "url": "https://upload.wikimedia.org/r.jpg", "credit": "Photo: A Walker · CC BY 2.0 · Wikimedia Commons"}
    assert asked == ["Ribblehead Viaduct"]
    assert client.get("/api/tv/place-photo/nowhere").json() == {"ok": False}
    # A miss says why, so the live screen can be checked.
    monkeypatch.setattr(main.media_lookup, "place", lambda *a: {"ok": False, "reason": "no_confident_match"})
    assert client.get("/api/tv/place-photo/corrour").json() == {"ok": False, "reason": "no_confident_match"}


def _commons_page(pageid, title, description="", licence="CC BY-SA 2.0", categories="Ribblehead Viaduct|Settle-Carlisle Railway"):
    return {"pageid": pageid, "title": f"File:{title}", "imageinfo": [{
        "thumburl": f"https://upload.wikimedia.org/{pageid}.jpg", "url": f"https://upload.wikimedia.org/{pageid}.jpg",
        "width": 800, "height": 600, "extmetadata": {
            "LicenseShortName": {"value": licence}, "Artist": {"value": "A Walker"},
            "ImageDescription": {"value": description}, "Categories": {"value": categories}}}]}


class _Session:
    """Answers the Wikipedia and Commons API calls a place photo makes."""
    def __init__(self, lead=None, files=None, found=None):
        self.lead, self.files, self.found, self.asked = lead, files or {}, found or [], []

    def get(self, url, params=None, timeout=None):
        self.asked.append((url, dict(params or {})))
        if "wikipedia" in url:
            body = {"query": {"pages": [{"title": params["titles"], **({"pageimage": self.lead} if self.lead else {})}]}}
        elif params.get("generator") == "search":
            body = {"query": {"pages": self.found}}
        else:
            page = self.files.get(params["titles"])
            body = {"query": {"pages": [page or {"title": params["titles"], "missing": True}]}}
        return SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None, json=lambda: body)


def test_a_landmark_photo_is_the_lead_photo_of_its_wikipedia_article():
    from app.media import WikimediaLookup
    look = WikimediaLookup("https://commons.wikimedia.org/w/api.php")
    look._session = _Session(lead="Ribblehead_Viaduct_2019.jpg",
                             files={"File:Ribblehead_Viaduct_2019.jpg": _commons_page(7, "Ribblehead Viaduct 2019.jpg")})
    found = look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")
    assert found["ok"] and found["thumbnail_url"] == "https://upload.wikimedia.org/7.jpg" and found["license"] == "CC BY-SA 2.0"
    assert look._session.asked[0][1]["titles"] == "Ribblehead Viaduct"
    asked = len(look._session.asked)
    look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")
    assert len(look._session.asked) == asked                        # kept for a day, not asked again


def test_a_landmark_photo_falls_back_to_a_search_that_suits_places():
    from app.media import WikimediaLookup
    look = WikimediaLookup("https://commons.wikimedia.org/w/api.php")
    # The article's photo is a non-free one kept on Wikipedia: search Commons instead.
    look._session = _Session(lead="Fair_use.jpg", found=[
        _commons_page(1, "Ribblehead viaduct map.png", "A map of the line"),
        _commons_page(2, "Settle station.jpg", "The station building", categories="Settle railway station"),
        _commons_page(3, "Ribblehead Viaduct from the road.jpg",
                      "The viaduct seen through a window, by the sign at the road. Engine 60103 crossing."),
        _commons_page(4, "Ribblehead Viaduct at dusk.jpg", licence="CC BY-NC 2.0")])
    found = look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")
    # The vehicle filters threw away a viaduct photo that mentioned a sign or a window; places keep it.
    assert found["ok"] and found["thumbnail_url"] == "https://upload.wikimedia.org/3.jpg"
    look2 = WikimediaLookup("https://commons.wikimedia.org/w/api.php")
    look2._session = _Session(found=[_commons_page(2, "Settle station.jpg", categories="Settle railway station")])
    assert look2.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct") == {
        "ok": False, "reason": "no_article_photo / no_confident_match", "error": False}


def test_wikipedia_refusing_still_leaves_the_commons_search_and_says_why():
    import requests
    from app.media import WikimediaLookup

    class Refusing(_Session):
        def get(self, url, params=None, timeout=None):
            if "wikipedia" in url:
                self.asked.append((url, params))
                raise requests.HTTPError("Too many", response=SimpleNamespace(status_code=429))
            return super().get(url, params, timeout)

    look = WikimediaLookup("https://commons.wikimedia.org/w/api.php")
    look._session = Refusing(found=[_commons_page(3, "Ribblehead Viaduct.jpg")])
    assert look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")["thumbnail_url"].endswith("/3.jpg")
    look = WikimediaLookup("https://commons.wikimedia.org/w/api.php")
    look._session = Refusing(found=[])
    missed = look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")
    assert missed["reason"] == "error: HTTPError 429 / no_confident_match"
    look._session.asked.clear()
    look.place("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct")
    assert look._session.asked == []                                 # not asked again straight away


def test_a_steam_train_on_the_move_is_researched_from_the_timetable():
    steam = _vehicle(id="st", lat=54.0, lon=-2.8, headcode="1Z86", train_uid="C12345", cool_subtype="steam", cool_score=100,
                     cool_explanation="Steam locomotive.", origin="CRNFRTH", destination="CARLILE", delay_minutes=7,
                     next_location="LANCASTER", operator="West Coast Railways")
    booked = {"uid": "C12345", "headcode": "1Z86", "operator": "West Coast Railways", "kind": "railtour", "origin": "Carnforth",
              "destination": "Carlisle", "departs": "17:30", "arrives": "21:10",
              "stops": [{"name": "Carnforth", "time": "17:30"}, {"name": "Lancaster", "time": "18:20"}, {"name": "Carlisle", "time": "21:10"}]}
    extra = _vehicle(id="ex", headcode="1Z10", cool_subtype="special-passenger", cool_score=30)     # a timetable operator's extra
    unbooked = _vehicle(id="ub", headcode="1Z50", cool_subtype="special-passenger", cool_score=72,  # nothing to research it from
                        origin="BRSTLTM", destination="PLYMTH")
    found = [s for s in _build(trains=[steam, extra, unbooked], specials=[booked]) if s["kind"] == "special"]
    assert len(found) == 1
    top = found[0]
    assert top["news"] and top["why"] == "Steam train: 1Z86 Carnforth to Carlisle" and top["follow"] == "st"
    assert [x["value"] for x in top["stats"]] == ["1Z86", "7 min late", "Lancaster"]
    assert top["list"][0]["main"] == "Steam locomotive." and top["list"][1]["main"] == "Steam railtour by West Coast Railways"
    assert [r["main"] for r in top["list"][2:]] == ["Lancaster", "Carlisle"]            # only stops still to come
    assert "1Z headcode" in top["fact"]


def test_with_no_special_moving_the_screen_says_what_is_coming():
    booked = {"uid": "C1", "headcode": "1Z40", "operator": "Locomotive Services", "kind": "railtour", "origin": "Crewe",
              "destination": "Holyhead", "departs": "19:00", "arrives": "23:00", "stops": [],
              "calls": [{"name": "Crewe", "lat": 53.09, "lon": -2.43, "time": "19:00"}]}
    early = {**booked, "uid": "C0", "departs": "08:00"}
    found = [s for s in _build(specials=[early, booked]) if s["kind"] == "special"]
    assert len(found) == 1 and found[0]["key"] == "specials:today"
    assert found[0]["why"] == "A railtour still to run today: Crewe to Holyhead" and found[0]["lat"] == 53.09


def test_did_you_know_cards_from_the_list_and_from_live_numbers():
    from app.tv_facts import PLACE_FACTS, TYPE_FACTS
    assert len({f["key"] for f in PLACE_FACTS}) == len(PLACE_FACTS) >= 25
    assert all(f["source"] and 49.8 <= f["lat"] <= 60.9 and -8.7 <= f["lon"] <= 1.9 and f["text"].endswith(".") for f in PLACE_FACTS)
    assert all(code.isupper() and text.endswith(".") for code, text in TYPE_FACTS.items())
    live = {"key": "trains-now", "big": "2,400", "big_label": "trains running right now", "source": "Network Rail",
            "lede": "There are 2,400 trains running right now."}
    facts = [s for s in _build(facts=[live]) if s["kind"] == "fact"]
    assert {s["source"] for s in facts} >= {"Network Rail"} and len(facts) == 2
    mine = next(s for s in facts if s["key"] == "fact:trains-now")
    assert mine["why"] == "There are 2,400 trains running right now." and mine["stats"][0]["value"] == "2,400"
    a380 = _vehicle(id="big", type="aircraft", lat=51.5, lon=-0.4, aircraft_type_code="A388", aircraft_model="Airbus A380",
                    cool_score=70, name="BAW12", altitude_ft=5000, speed=200)
    plane = next(s for s in _build(aircraft=[a380]) if s["kind"] == "planes")
    assert "largest passenger airliner" in plane["fact"]


def test_sunrise_and_sunset_where_the_map_is():
    from zoneinfo import ZoneInfo

    from app.tv import sun_line
    uk = ZoneInfo("Europe/London")
    assert sun_line(51.5, -0.12, datetime(2026, 12, 12, 12, 0, tzinfo=uk)) == "Sunset 15:51"
    assert sun_line(51.5, -0.12, datetime(2026, 12, 12, 6, 0, tzinfo=uk)) == "Sunrise 07:56"
    assert sun_line(51.5, -0.12, datetime(2026, 12, 12, 20, 0, tzinfo=uk)) == "Sunrise 07:57"
    assert sun_line(51.5, -0.12, NOW) == ""                                    # no time zone, no guess


def test_temperatures_from_the_nearest_reporting_station():
    from app.city_weather import CityWeather, nearest_temperature

    def cov(x, y, temps):
        return {"domain": {"axes": {"x": {"values": [x]}, "y": {"values": [y]}}},
                "ranges": {"air_temperature:2.0:point:PT0S": {"values": temps}}}
    body = {"type": "CoverageCollection", "coverages": [cov(-0.45, 51.48, [7.4, 8.2]), cov(-0.12, 51.5, [-32766.0]),
                                                         cov(0.2, 51.6, [5.0])]}
    assert nearest_temperature(body, 51.5, -0.12) == {"temp_c": 8, "km": 23}   # the missing reading is skipped
    assert nearest_temperature({"detail": "Requested data not found."}, 51.5, -0.12) is None
    weather = CityWeather([{"place": "London", "lat": 51.5, "lon": -0.12}, {"place": "Nowhere", "lat": 55, "lon": -4}],
                          fetch=lambda lat, lon: body if lat < 52 else {})
    weather.refresh()
    assert weather.temps == {"London": {"temp_c": 8, "km": 23}}


def test_the_latest_trains_card_marks_each_train_on_the_map():
    from app.tv import national_scenes
    trains = _late_trains_at(LEEDS, 2, minutes=40)
    late = next(s for s in national_scenes(trains, [], None, []) if s["key"] == "national:late")
    assert len(late["list"]) == 2 and len(late["marks"]) == 2
    assert late["marks"][0]["label"] == "1A00 +40" and late["marks"][0]["tone"] == "bad"
    assert (late["marks"][0]["lat"], late["marks"][0]["lon"]) == (trains[0].lat, trains[0].lon)


def test_widgets_for_delays_stations_and_airports():
    from app.tv import AirportTraffic, delays_widget, stations_widget
    trains = [*_late_trains_at(LEEDS, 2, minutes=40), _vehicle(id="f", headcode="6M12", delay_minutes=90),
              *[_vehicle(id=f"n{i}", headcode="2B10", next_location="LEEDS") for i in range(3)],
              _vehicle(id="y", headcode="1Y10", next_location="YORK")]
    assert delays_widget(trains) == [{"minutes": 40, "train": "1A00 to London Kings Cross", "operator": "LNER"},
                                     {"minutes": 40, "train": "1A01 to London Kings Cross", "operator": "LNER"}]
    assert stations_widget(trains) == [{"station": "Leeds", "trains": 3}, {"station": "York", "trains": 1}]
    traffic = AirportTraffic()
    landing = _vehicle(id="a1", type="aircraft", lat=51.47, lon=-0.40, altitude_ft=1500, vertical_rate_fpm=-700)
    leaving = _vehicle(id="a2", type="aircraft", lat=51.46, lon=-0.50, altitude_ft=2500, vertical_rate_fpm=1800)
    cruising = _vehicle(id="a3", type="aircraft", lat=51.47, lon=-0.45, altitude_ft=30000, vertical_rate_fpm=0)
    traffic.observe([landing, leaving, cruising], NOW, 0)
    traffic.observe([landing], NOW, 30)                                        # the same plane is counted once
    first = traffic.widget(NOW)
    assert first["rows"][0] == {"airport": "Heathrow", "arr": 1, "dep": 1} and first["since"] == "18:05"
    traffic.observe([], NOW, 4000)
    assert traffic.widget(NOW)["rows"][0] == {"airport": "Heathrow", "arr": 0, "dep": 0}


def test_the_map_leaves_out_planes_whose_last_report_is_old(monkeypatch):
    from datetime import timedelta
    client = _client(monkeypatch)
    now = datetime.now(timezone.utc)
    fresh = _vehicle(id="f", type="aircraft", lat=51.5, lon=-0.3, name="FRESH1", last_updated=now)
    stale = _vehicle(id="s", type="aircraft", lat=51.5, lon=-0.2, name="STALE1", last_updated=now - timedelta(minutes=10))
    monkeypatch.setattr(main.state, "all", lambda **kw: [fresh, stale])
    monkeypatch.setattr(tv_server, "_tv_positions", {})
    rows = client.get("/api/tv/positions", params={"w": -0.6, "s": 51.3, "e": 0.3, "n": 51.7, "kinds": "a"}).json()["rows"]
    assert [r[5] for r in rows] == ["FRESH1"]


def test_plane_labels_are_whole_words():
    from app.tv import _label
    assert _label("HM Coastguard G-MCGY") == "Coastguard"
    assert _label("BAW123") == "BAW123" and _label("") == ""
    assert _label("Royal Air Force Voyager") == "Royal Air Force"


def test_a_station_fact_goes_to_the_station_and_a_national_one_stays_put():
    busiest = {"key": "busiest-station", "big": "94.8 million", "big_label": "entries and exits a year", "source": "ORR",
               "lede": "London Waterloo is Britain's busiest station.", "crs": "WAT", "lat": 51.503, "lon": -0.113,
               "station": "London Waterloo"}
    trains_now = {"key": "trains-now", "big": "2,400", "big_label": "trains running right now", "source": "Network Rail",
                  "lede": "There are 2,400 trains running right now."}
    boards = []
    board = lambda crs: boards.append(crs) or {"departures": [{"scheduled": "18:10", "destination": "Woking", "minutes": 5,
                                                              "operator_name": "South Western Railway"}]}
    found = {s["key"]: s for s in _build(facts=[busiest, trains_now], board=board) if s["kind"] == "fact"}
    station, country = found["fact:busiest-station"], found["fact:trains-now"]
    assert (station["lat"], station["zoom"], station["layers"], station["stay"]) == (51.503, 13.4, "t", False)
    assert station["list_title"] == "Next trains from London Waterloo" and "WAT" in boards
    assert country["stay"] and country["list"] == []
    # The station is ringed and named on the map; the whole country rings nothing.
    assert station["marks"] == [{"lat": 51.503, "lon": -0.113, "label": "London Waterloo", "tone": "place"}] and "marks" not in country


def test_zoomed_out_scenes_for_the_whole_of_britain():
    jets = [_vehicle(id=f"j{i}", type="aircraft", lat=53.0, lon=-1.0, cool_subtype="combat-aircraft", cool_score=90,
                     aircraft_model="Eurofighter Typhoon", name=f"RAF{i}", altitude_ft=20000, speed=400) for i in range(2)]
    operators = [{"operator": "Northern", "running": 300, "on_time": 72}, {"operator": "c2c", "running": 50, "on_time": 98}]
    found = {s["key"]: s for s in _build(trains=_late_trains_at(LEEDS, 3, minutes=40), aircraft=jets, operators=operators,
                                         rain_near=lambda lat, lon, km: {"max_mm_h": 3.2 if lat > 55 else 0.0, "share": 0.4})}
    late, sky, rain = found["national:late"], found["national:sky"], found["national:rain"]
    assert late["zoom"] == 6.0 and late["list"][0] == {"main": "1A00 to London Kings Cross", "sub": "LNER", "value": "+40 min", "tone": "bad"}
    assert sky["why"] == "2 interesting aircraft over the UK right now" and sky["list"][0]["main"] == "Eurofighter Typhoon"
    assert rain["rain"] and rain["list"][0]["value"] == "3.2 mm/h" and rain["why"].startswith("Raining in ")
    from app.tv import national_scenes
    found |= {s["key"]: s for s in national_scenes([], [], None, operators)}     # the busy list keeps one of each kind
    data = found["data:operators"]
    assert data["stay"] and data["why"] == "Train companies right now: c2c leads with 98% on time"
    assert [(b["label"], b["text"], b["tone"]) for b in data["bars"]] == [("c2c", "98%", "good"), ("Northern", "72%", "late")]
    assert found["data:today"]["chart"] == "punctuality" and found["data:today"]["stay"]
    quiet = {s["key"] for s in _build()}
    assert not quiet & {"national:late", "national:sky", "national:rain", "data:operators"}     # nothing to show, no scene


def test_graph_cards_ring_city_league_airports_and_trends():
    from app.tv import chart_scenes
    trains = [t for place in PLACES[:7] for t in _late_trains_at(place, 12, minutes=0)]
    trains += _late_trains_at(LEEDS, 6, minutes=20)                         # Leeds has a bad day
    airports = {"rows": [{"airport": "Heathrow", "arr": 9, "dep": 7}, {"airport": "Gatwick", "arr": 4, "dep": 4},
                         {"airport": "Stansted", "arr": 0, "dep": 0}], "since": "13:24"}
    found = {s["key"]: s for s in chart_scenes(trains, RAIL, [], airports)}
    ring = found["data:ring"]
    assert ring["ring"] == {"on_time": 2088, "late": 300, "cancelled": 12} and ring["why"].startswith("87% of Britain")
    cities = found["data:cities"]["bars"]
    assert cities[-1]["label"] == "Leeds" and cities[-1]["text"] == "67%" and cities[0]["text"] == "100%"
    air = found["data:airports"]
    assert [b["label"] for b in air["bars"]] == ["Heathrow", "Gatwick"] and air["bars"][0]["value"] == 100
    assert air["why"] == "Busiest airport since 13:24: Heathrow"
    assert found["data:now"]["chart"] == "sparks" and found["data:sky-today"]["chart"] == "aircraft"
    assert all(s["card"] and s["stay"] for s in found.values())
    assert {s["key"] for s in chart_scenes([], {}, [], None)} == {"data:now", "data:sky-today"}


def test_every_card_reaches_the_screen_between_the_zooms():
    found = _build(trains=_late_trains_at(LEEDS, 30), facts=[{"key": "trains-now", "big": "1", "big_label": "x",
                                                               "lede": "A fact.", "source": "Network Rail"}])
    keys = {s["key"] for s in found}
    assert {"data:now", "data:sky-today", "data:ring", "fact:trains-now"} <= keys


def test_station_board_always_shows_a_time():
    from app.tv import _with_board
    scene = {"place": "London", "station": "London Liverpool Street", "list": []}
    board = {"departures": [
        {"scheduled": "2026-12-12T16:43:00+00:00", "destination": "Cheshunt", "operator_name": "London Overground",
         "platform": "3", "minutes": 4},
        {"scheduled": "2026-12-12T16:45:00+00:00", "expected": "2026-12-12T16:52:00+00:00", "delay_minutes": 7,
         "destination": "Shoeburyness", "operator_name": "c2c", "minutes": 6},
        {"scheduled": "2026-12-12T16:46:00+00:00", "delay_minutes": 0, "destination": "Chingford", "minutes": 7},
        {"scheduled": "2026-12-12T16:50:00+00:00", "cancelled": True, "destination": "Ely", "minutes": 11}]}
    _with_board(scene, board)
    rows = scene["list"]
    assert [r["value"] for r in rows] == ["16:43", "16:52", "16:46", "16:50"]
    assert "Scheduled" not in str(rows)
    assert rows[0]["sub"] == "Platform 3 · London Overground"
    assert rows[1]["sub"].startswith("7 min late") and rows[1]["tone"] == "late"
    assert rows[2]["sub"] == "On time" and rows[3]["sub"] == "Cancelled" and rows[3]["tone"] == "bad"


def _road(id_, lat, lon, road, **details):
    from app.models import Event
    return Event(id=id_, type="incident", name=f"{road} incident", lat=lat, lon=lon, road=road,
                 source="National Highways", details=details or None)


def test_traffic_scenes_cover_incidents_cities_cameras_and_the_league():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.tv_traffic import traffic_scenes
    now = datetime(2026, 12, 14, 8, 10, tzinfo=ZoneInfo("Europe/London"))      # a Monday, rush hour
    events = [_road("a", 52.40, -1.70, "M6", road_closed=True, cause="Collision", delay_minutes=40),
              _road("b", 52.41, -1.71, "M6", lanes_closed=2),
              _road("c", 53.50, -2.30, "M60", lanes_closed=1),
              _road("d", 51.51, -0.14, "A4", lanes_closed=1),
              _road("e", 54.00, -1.50, "A1(M)", lanes_closed=1),
              _road("f", 51.00, -1.00, "M3", lanes_closed=1)]
    cameras = [{"id": "tfl:1", "name": "Hyde Park Corner", "lat": 51.5027, "lon": -0.1527, "available": True,
                "image_url": "https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/1.jpg"}]
    found = {s["key"]: s for s in traffic_scenes(events, cameras, now)}
    closed = found["roads:a"]
    assert closed["road"] and "traffic" not in closed and closed["layers"] == "b"   # the live buses under the trouble
    assert closed["kicker"] == "Road closed" and closed["stats"][0]["value"] == "M6"
    assert closed["stats"][1] == {"value": "40 min", "label": "delay", "tone": "bad"}
    assert "roads:b" not in found                                   # the same jam, under 5 km away
    jams = [s for s in found.values() if s["kind"] == "jams"]
    assert len(jams) == 2 and all(s["kicker"] == "Rush hour" for s in jams)
    camera = found["camera:tfl:1"]
    assert camera["camera"]["credit"] == "Powered by TfL Open Data" and camera["camera"]["url"].startswith("https://")
    league = found["data:roads"]
    assert league["card"] and league["bars"][0]["label"] == "M6" and league["bars"][0]["text"] == "2" and "the M6, 2 problems" in league["why"]


def test_planned_closures_are_not_tv_news_but_crashes_and_long_queues_are():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.models import Event
    from app.tv_traffic import traffic_scenes
    now = datetime(2026, 12, 14, 20, 40, tzinfo=ZoneInfo("Europe/London"))
    planned = Event(id="works", type="road", name="A45 closed", lat=52.24, lon=-0.90, road="A45",
                    source="Northamptonshire", start_time=now - timedelta(days=2), end_time=now + timedelta(days=7),
                    details={"road_closed": True})
    overnight = Event(id="night", type="incident", name="M54 closed", lat=52.68, lon=-2.40, road="M54",
                      source="National Highways", start_time=now - timedelta(hours=1), end_time=now + timedelta(days=3),
                      details={"road_closed": True, "lanes_closed": 3})
    keys = lambda events: [s["key"] for s in traffic_scenes(events, [], now)]
    assert keys([planned, overnight]) == []                       # what the road network always looks like
    crash = _road("crash", 52.40, -1.70, "M6", cause="Collision", lanes_closed=2)
    queue = Event(id="queue", type="road", name="A1 queue", lat=54.0, lon=-1.5, road="A1(M)", source="National Highways",
                  details={"queue_metres": 4000, "lanes_closed": 1})
    shown = keys([planned, overnight, crash, queue])
    assert "roads:crash" in shown and "roads:queue" in shown and "roads:works" not in shown and "roads:night" not in shown


def test_cameras_show_trouble_or_a_landmark_by_day_never_a_dark_side_street():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.tv_traffic import traffic_scenes
    cam = lambda id_, name, lat, lon: {"id": id_, "name": name, "lat": lat, "lon": lon, "available": True,
                                       "image_url": f"https://example.test/{id_}.jpg"}
    side = cam("tfl:side", "Vauxhall Brd Rd/Stanford St", 51.4925, -0.1355)
    landmark = cam("tfl:hpc", "Hyde Park Corner", 51.5027, -0.1527)
    day = datetime(2026, 12, 14, 13, 0, tzinfo=ZoneInfo("Europe/London"))
    night = datetime(2026, 12, 14, 20, 12, tzinfo=ZoneInfo("Europe/London"))
    keys = lambda events, cameras, now: [s["key"] for s in traffic_scenes(events, cameras, now) if s["kind"] == "camera"]
    assert keys([], [side], day) == []                       # a side street with nothing on: not worth a turn
    assert keys([], [side, landmark], day) == ["camera:tfl:hpc"]
    assert keys([], [side, landmark], night) == []           # a quiet camera after dark is only a black picture
    trouble = [_road("t", 51.4930, -0.1350, "A202", lanes_closed=1)]
    shown = [s for s in traffic_scenes(trouble, [side, landmark], night) if s["kind"] == "camera"]
    assert [s["key"] for s in shown] == ["camera:tfl:side"]  # trouble right by it: show it, day or night
    assert shown[0]["stats"][1]["value"] != "Clear"


def test_quiet_cities_are_not_shown_without_trouble():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.tv_traffic import traffic_scenes
    assert traffic_scenes([], [], datetime(2026, 12, 13, 13, 0, tzinfo=ZoneInfo("Europe/London"))) == []
    quiet = traffic_scenes([_road("x", 53.48, -2.24, "A57", lanes_closed=1)], [],
                           datetime(2026, 12, 13, 13, 0, tzinfo=ZoneInfo("Europe/London")))
    assert [s["key"] for s in quiet if s["kind"] == "jams"] == ["jams:Manchester"]
    assert quiet[-1]["kicker"] == "On the roads"


def test_road_scenes_are_always_kept_in_the_list():
    from app.tv import scenes
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 13, 13, 0, tzinfo=ZoneInfo("Europe/London"))
    found = scenes(trains=[], aircraft=[], buses=[], events=[], rail={}, sky={}, now=now)
    found = scenes(trains=[], aircraft=[], buses=[], events=[_road("x", 53.48, -2.24, "A57", lanes_closed=1)],
                   rail={}, sky={}, now=now)
    assert sum(1 for s in found if s.get("road")) == 2                 # the lane closure and Manchester



def test_a_station_with_no_trains_due_is_told_without_flying_down():
    busiest = {"key": "busiest-station", "big": "94.8 million", "big_label": "entries and exits a year", "source": "ORR",
               "lede": "London Waterloo is Britain's busiest station.", "crs": "WAT", "lat": 51.503, "lon": -0.113,
               "station": "London Waterloo"}
    found = {s["key"]: s for s in _build(facts=[busiest], board=lambda crs: {"departures": []}) if s["kind"] == "fact"}
    assert found["fact:busiest-station"]["stay"] is True


def test_no_train_scene_over_an_empty_stretch_of_line():
    keys = {s["key"] for s in _build(trains=_late_trains_at(LEEDS, 2), board=lambda crs: {"departures": []})}
    assert "trains:Leeds" not in keys
    assert "trains:Leeds" in {s["key"] for s in _build(trains=_late_trains_at(LEEDS, 6))}


def test_the_whole_country_shows_trains_not_trains_and_planes():
    found = _build()
    assert all(s["layers"] != "ta" for s in found if s.get("zoom", 99) <= 6.5 or s["key"] in {"overview", "data:now"})


def test_a_military_airliner_gets_no_photo_of_a_civil_one(monkeypatch):
    client = _client(monkeypatch)
    voyager = _vehicle(id="aircraft:raf", type="aircraft", cool_subtype="military-tanker", aircraft_model="Airbus A330")
    monkeypatch.setattr(main.state, "get", lambda key: voyager)
    found = {"ok": True, "thumbnail_url": "https://upload.wikimedia.org/x.jpg", "artist": "A", "license": "CC BY",
             "match_kind": "type_reference"}
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: found)
    assert client.get("/api/tv/photo/aircraft:raf").json() == {"ok": False}
    found["match_kind"] = "exact_airframe"                       # a photo of this very aircraft is fine
    assert client.get("/api/tv/photo/aircraft:raf").json()["ok"] is True


def test_the_interesting_aircraft_card_rings_each_one_on_the_map():
    from app.tv import national_scenes
    chinook = _vehicle(id="c1", type="aircraft", lat=50.6, lon=-1.6, altitude_ft=400, aircraft_model="Boeing CH-47 Chinook",
                       cool_subtype="military-helicopter", cool_score=80, speed=120, name="RCH123")
    atlas = _vehicle(id="c2", type="aircraft", lat=51.8, lon=-1.6, altitude_ft=900, aircraft_model="Airbus A400M Atlas",
                     cool_subtype="military-transport", cool_score=70, speed=230, name="RRR456")
    sky = next((s for s in national_scenes([], [chinook, atlas], None, []) if s["key"] == "national:sky"), None)
    assert sky, "two military aircraft make a scene"
    assert {(m["label"], m["tone"]) for m in sky["marks"]} == {("Chinook", "mil"), ("Atlas", "mil")}
    assert (sky["marks"][0]["lat"], sky["marks"][0]["lon"]) in {(50.6, -1.6), (51.8, -1.6)}


def test_operator_names_on_the_tv_are_ones_people_know():
    from app.tv_boards import _short
    assert _short("London Overground") == "London Overground"     # never a bare "Overground"
    assert _short("London North Eastern Railway") == "LNER"


def test_a_city_train_scene_rings_its_most_delayed_trains():
    from app.tv import PLACES, _train_scene
    leeds = next(p for p in PLACES if p["place"] == "Leeds")
    trains = _late_trains_at(LEEDS, 3, minutes=28)
    scene = _train_scene(leeds, trains)
    assert len(scene["marks"]) == len(scene["list"]) == 3
    assert scene["marks"][0]["label"] == "1A00 +28" and scene["marks"][0]["tone"] == "bad"


# --- rare workings: what rail fans look for ----------------------------------

def test_rare_workings_are_read_from_the_headcode():
    from app.tv import rare_working
    kind = lambda hc, **kw: rare_working(_vehicle(headcode=hc, **kw))
    assert [kind(h) for h in ("1Q15", "3Q52", "2Q01", "3S77", "3J10", "0Z79", "0A21", "6M45", "4L58", "7Y12")] == [
        "test", "test", "test", "rhtt", "rhtt", "light", "light", "freight", "freight", "freight"]
    assert [kind(h) for h in ("1A23", "2C10", "9Q99", "5Z01", "1Z86", "", None, "BAW117")] == [None] * 8
    assert kind("6Y10", cool_subtype="engineering") == "engineering"
    assert kind(None, cool_subtype="test-measurement") == "test"     # named by the classifier, no headcode


def test_a_test_train_on_the_move_is_followed_and_explained():
    trains = [_vehicle(id="nmt", headcode="1Q15", origin="DERBY RTC", destination="HEATON", lat=53.5, lon=-1.1,
                       delay_minutes=0, next_location="DONCASTER", cool_subtype="test-measurement", cool_score=82),
              _vehicle(id="other", headcode="1A01", origin="LEEDS", destination="YORK")]
    scene = next(s for s in _build(trains=trains) if s["key"] == "rare:nmt")
    assert scene["kind"] == "rare" and scene["follow"] == "nmt" and scene["news"]
    assert "1Q15" in scene["why"] and scene["stats"][0] == {"value": "1Q15", "label": "headcode"}
    assert "Q in them" in scene["fact"]


def test_a_test_train_out_and_back_reads_as_a_round_trip_with_no_stand_in_operator():
    trains = [_vehicle(id="t1", headcode="1Q42", origin="CREWE C.S. (L&NWR SITE)", destination="CREWE C.S. (L&NWR SITE)", lat=53.2, lon=-2.8,
                       delay_minutes=0, next_location="MICKLE TRAFFORD", cool_subtype="test-measurement", cool_score=82, operator="Rail operator"),
              _vehicle(id="t2", headcode="1Q52", origin="EASTLEIGH EAST YARD", destination="EASTLEIGH EAST YARD", lat=50.97, lon=-1.35,
                       cool_subtype="test-measurement", cool_score=60)]
    scene = next(s for s in _build(trains=trains) if s["key"] == "rare:t1")
    assert scene["why"] == "Test train 1Q42 on the move: round trip from Crewe CS (L&NWR Site)"
    assert scene["list"][0]["sub"] == ""                                  # not "Rail operator"
    assert scene["list"][1]["main"] == "1Q52 round trip from Eastleigh East Yard"


def test_rare_moves_card_counts_and_tags_them_on_the_map():
    trains = [_vehicle(id=f"f{i}", headcode=f"6M{i:02d}", lat=52 + i * 0.1) for i in range(5)]
    trains += [_vehicle(id="l1", headcode="0Z79", origin="TOTON", destination="CREWE"),
               _vehicle(id="l2", headcode="0A21", origin="DERBY", destination="TOTON"),
               _vehicle(id="r1", headcode="3S77", origin="TONBRIDGE", destination="TONBRIDGE"),
               _vehicle(id="x", headcode="0A05", cancelled_at="2026-12-12T17:00:00Z")]
    card = next(s for s in _build(trains=trains) if s["key"] == "rare:now")
    assert card["why"] == "1 railhead treatment train and 2 light engines on the move now"
    assert [st["value"] for st in card["stats"]] == ["0", "3", "5"]
    assert card["list"][0]["main"].startswith("3S77") and card["list"][0]["sub"] == "Railhead treatment train"
    assert {m["label"] for m in card["marks"]} == {"3S77", "0Z79", "0A21"} and all(m["tone"] == "rare" for m in card["marks"])
    # Freight alone is everyday: no card for a quiet night of freight.
    assert not [s for s in _build(trains=trains[:5]) if s["key"] == "rare:now"]


def test_a_test_train_reported_twice_is_tagged_and_counted_once():
    from datetime import timedelta
    now = datetime(2026, 12, 15, 21, 50, tzinfo=timezone.utc)
    old, new = now - timedelta(minutes=20), now
    trains = [_vehicle(id="old", headcode="1Q42", lat=53.09, lon=-2.43, last_updated=old, origin="CREWE", destination="CREWE"),
              _vehicle(id="new", headcode="1Q42", lat=53.30, lon=-2.63, last_updated=new, origin="CREWE", destination="CREWE"),
              _vehicle(id="far", headcode="2Q35", lat=55.87, lon=-3.95, last_updated=new),
              _vehicle(id="dup", headcode="2Q35", lat=55.86, lon=-3.90, last_updated=old),
              _vehicle(id="l1", headcode="0Z79", lat=52.9, lon=-1.3, last_updated=new),
              _vehicle(id="else", headcode="1Q42", lat=51.0, lon=0.5, last_updated=new)]    # 300 km away: another train
    card = next(s for s in _build(trains=trains) if s["key"] == "rare:now")
    assert sorted((m["label"], m["lat"]) for m in card["marks"]) == [("0Z79", 52.9), ("1Q42", 51.0), ("1Q42", 53.30), ("2Q35", 55.87)]
    assert card["stats"][0]["value"] == "3"


def test_news_bar_leads_with_national_rails_incidents_then_roads_then_the_numbers():
    from app.tv import news, rail_news
    indicators = [
        {"tocCode": "NT", "tocName": "Northern", "tocStatus": "Major delays",
         "tocServiceGroup": [{"currentDisruption": "INC1"}, {"currentDisruption": "ENG1"}]},
        {"tocCode": "TP", "tocName": "TransPennine Express", "tocStatus": "Minor delays",
         "tocServiceGroup": [{"currentDisruption": "INC1"}]},
        {"tocCode": "GW", "tocName": "Great Western Railway", "tocStatus": "Good service",
         "tocServiceGroup": [{"currentDisruption": "OLD"}]},                  # good service: not news
        {"tocCode": "SR", "tocName": "ScotRail", "tocStatus": "Minor delays",
         "tocServiceGroup": [{"currentDisruption": "BROKEN"}, {"currentDisruption": ""}]},
    ]
    incidents = {"INC1": {"summary": "Disruption between Leeds and York.", "planned": False},
                 "ENG1": {"summary": "Engineering works between Hebden Bridge and Halifax", "planned": True},
                 "OLD": {"summary": "Should not show", "planned": False}}

    def incident(ident):
        if ident == "BROKEN":
            raise RuntimeError("down")
        return incidents.get(ident)
    rail = rail_news(indicators, incident)
    assert rail == [{"tag": "RAIL", "text": "Northern, TransPennine Express: Disruption between Leeds and York", "alert": True},
                    {"tag": "ENGINEERING", "text": "Northern: Engineering works between Hebden Bridge and Halifax"}]
    items = news(RAIL, SKY, UK, rail)
    assert [i["tag"] for i in items[:3]] == ["RAIL", "ROADS", "ENGINEERING"]
    assert items[1]["text"] == "41 closures and incidents"
    assert {"TRAINS", "SKY"} <= {i["tag"] for i in items[3:]}
    assert news({}, {}, {}, []) == [{"tag": "TRAINS", "text": "Live trains, planes and buses across the UK"}]


def test_a_serious_unplanned_rail_incident_is_a_breaking_alert_but_minor_and_planned_ones_are_not():
    from app.tv import rail_news
    rows = [
        {"tocCode": "VT", "tocName": "Avanti West Coast", "tocStatus": "Major delays on some routes",
         "tocServiceGroup": [{"currentDisruption": "A"}]},
        {"tocCode": "SR", "tocName": "ScotRail", "tocStatus": "Minor delays on some routes",
         "tocServiceGroup": [{"currentDisruption": "B"}, {"currentDisruption": "C"}, {"currentDisruption": "D"}]},
    ]
    told = {"A": {"summary": "Disruption between Crewe and Stafford", "planned": False},
            "B": {"summary": "Trains delayed at Paisley", "planned": False},
            "C": {"summary": "A person hit by a train between Perth and Dundee means lines are closed", "planned": False},
            "D": {"summary": "Lines closed for engineering work at Polmont", "planned": True}}
    alerts = {i["text"]: i.get("alert", False) for i in rail_news(rows, told.get)}
    assert alerts == {"Avanti West Coast: Disruption between Crewe and Stafford": True,   # major status
                      "ScotRail: Trains delayed at Paisley": False,                       # minor, nothing serious said
                      "ScotRail: A person hit by a train between Perth and Dundee means lines are closed": True,
                      "ScotRail: Lines closed for engineering work at Polmont": False}    # planned: never breaking


def test_an_airliner_with_no_operator_is_not_labelled_military():
    """The feed fills a missing operator with "Military / special-interest
    aircraft": an Emirates A380 was shown on the TV as if it were military."""
    a380 = _vehicle(id="aircraft:896477", type="aircraft", name="UAE20", lat=53.4, lon=-2.3, aircraft_model="Airbus A380",
                    operator="Military / special-interest aircraft", altitude_ft=6400, speed=302, cool_score=70)
    raf = _vehicle(id="aircraft:43c39d", type="aircraft", name="RRR7299", lat=53.2, lon=-0.5, aircraft_model="RC-135",
                   operator="Royal Air Force", cool_subtype="intelligence-aircraft", altitude_ft=2800, speed=240)
    found = {s["key"]: s for s in _build(aircraft=[a380, raf])}
    rows = lambda key: [part for r in found[key]["list"] for part in (r["main"], r["sub"])]
    assert not any("Military" in part for part in rows("plane:aircraft:896477"))
    assert "Royal Air Force" in rows("plane:aircraft:43c39d")


def test_an_airport_card_gives_heights_above_the_airport_and_says_when_a_plane_is_on_the_runway():
    from app.tv import AIRPORTS, _airport_scene
    stansted = next(a for a in AIRPORTS if a["place"] == "Stansted")
    plane = lambda name, alt, lat=51.885, lon=0.235: _vehicle(id=name, type="aircraft", name=name, altitude_ft=alt, lat=lat, lon=lon,
                                                              operator="Ryanair", aircraft_model="Boeing 737-800")
    # Two read "300 ft" on the screen: both were on Stansted's runway, 348 ft above the sea.
    scene = _airport_scene(stansted, [plane("RYR38TG", 325), plane("RYR1T", 350, lon=0.25), plane("RYR98KP", 1350, lat=51.95),
                                      plane("FAR", 400, lat=52.05)])                       # low, but 18 km out: not on our runway
    assert [r["value"] for r in scene["list"]] == ["On the runway", "On the runway", "100 ft up", "1,000 ft up"]
    assert scene["stats"][2] == {"value": "2", "label": "on the runway now"}
    airborne = _airport_scene(stansted, [plane("RYR98KP", 1350, lat=51.95)])
    assert airborne["stats"][2] == {"value": "1,000 ft", "label": "lowest, above the airport"}


def test_one_aircraft_from_two_feeds_is_one_data_block_not_two():
    from app.tv import positions
    heli = dict(type="aircraft", lat=52.66, lon=1.30, altitude_ft=1100, speed=71, heading=40)
    items = [_vehicle(id="adsb", name="HLE85", **heli),
             _vehicle(id="sar", **(heli | {"type": "sar", "lat": 52.6612}), name="HM Coastguard G-MCGY"),
             _vehicle(id="other", name="EZY12", **(heli | {"altitude_ft": 9000, "speed": 300})),          # another plane overhead
             _vehicle(id="p1", name="RYR1", type="aircraft", lat=51.88, lon=0.23, altitude_ft=350, speed=0),   # parked side by side:
             _vehicle(id="p2", name="RYR2", type="aircraft", lat=51.8801, lon=0.2301, altitude_ft=350, speed=0)]   # both kept
    rows = positions(items, (-8, 49, 2, 61), "a")
    assert sorted(r[5] for r in rows) == ["Coastguard", "EZY12", "RYR1", "RYR2"]


def test_a_plane_read_a_few_minutes_ago_is_carried_on_to_where_it_is_now(monkeypatch):
    # The feed reads the UK in four regions in turn: a plane last read three
    # minutes ago is still flying, so it stays on the map, moved on along its
    # track at its speed; one silent for ten minutes has gone.
    from datetime import timedelta
    from app.tv import plane_now
    client = _client(monkeypatch)
    now = datetime.now(timezone.utc)
    east = _vehicle(id="e", type="aircraft", lat=51.5, lon=-0.5, name="EAST1", bearing=90, speed=420, speed_unit="kt",
                    last_updated=now - timedelta(minutes=3))
    parked = _vehicle(id="p", type="aircraft", lat=51.47, lon=-0.45, name="PARK1", bearing=90, speed=5, speed_unit="kt",
                      last_updated=now - timedelta(minutes=4))
    gone = _vehicle(id="g", type="aircraft", lat=51.5, lon=-0.2, name="GONE1", last_updated=now - timedelta(minutes=10))
    monkeypatch.setattr(main.state, "all", lambda **kw: [east, parked, gone])
    monkeypatch.setattr(tv_server, "_tv_positions", {})
    rows = client.get("/api/tv/positions", params={"w": -0.6, "s": 51.3, "e": 0.3, "n": 51.7, "kinds": "a"}).json()["rows"]
    assert sorted(r[5] for r in rows) == ["EAST1", "PARK1"]
    moved = next(r for r in rows if r[5] == "EAST1")
    assert moved[1] == 51.5 and abs(moved[2] - 0.06) < 0.01   # 420 kt for 3 minutes: about 39 km east
    assert next(r for r in rows if r[5] == "PARK1")[1:3] == [51.47, -0.45]   # taxiing: left where it was
    assert plane_now(gone, now) is None


def test_a_start_up_build_adds_no_sample_to_the_days_graph(monkeypatch):
    """At 06:45, a minute after a restart, 22 trains at 100% on time went into the day's graph."""
    _client(monkeypatch)
    monkeypatch.setattr(main, "_rail_now", lambda: RAIL)
    monkeypatch.setattr(main, "_sky_now", lambda: SKY)
    monkeypatch.setattr(main, "_now", lambda topic: UK)
    monkeypatch.setattr(main, "_live_trains", lambda: _late_trains_at(LEEDS, 4))
    from app.city_weather import CityWeather
    from app.tv import AirportTraffic, DayHistory
    history = DayHistory(None)
    monkeypatch.setattr(tv_server, "_tv_history", history)
    monkeypatch.setattr(tv_server, "_tv_airports", AirportTraffic())
    from app.tv_counters import DayCounters
    monkeypatch.setattr(tv_server, "_tv_counters", DayCounters(None))
    weather = CityWeather(PLACES, fetch=lambda lat, lon: {})
    weather._at = 1e18
    monkeypatch.setattr(tv_server, "_tv_weather", weather)
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_did_you_know", lambda: [])
    monkeypatch.setattr(main.traffic_cameras, "for_bounds", lambda **_: {"cameras": []})
    monkeypatch.setattr(main.rain_radar, "rain_near", lambda *a, **k: None)
    monkeypatch.setattr(main.state, "all", lambda **kw: [])
    monkeypatch.setattr(main.state, "all_events", lambda **kw: [])
    import time as _time
    with tv_server._tv_building:              # not beside a build an earlier test's request left running
        monkeypatch.setattr(tv_server, "_tv_started", _time.monotonic())               # just restarted
        tv_server._tv_build(quick=False)
        tv_server._tv_build(quick=True)
        assert history.samples == []
        monkeypatch.setattr(tv_server, "_tv_started", _time.monotonic() - tv_server.TV_HISTORY_AFTER_SECONDS - 1)
        tv_server._tv_build(quick=True)
        assert history.samples == []                                               # a quick build never
        tv_server._tv_build(quick=False)
    assert len(history.samples) == 1 and history.samples[0]["trains"] == 2400
