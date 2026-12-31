"""The TV screen's gaps, filled: landings at the other big airports, no bus
story a city's feed can't back, the roads league on the map, and the data
behind the fuller weather and airport panels."""
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from app.tv import AirportTraffic, weather_widget
from app.tv_landings import AIRPORTS, landing_scenes
from tests.test_tv import _build, _road, _vehicle

NOW = datetime(2026, 12, 21, 19, 30, tzinfo=ZoneInfo("Europe/London"))
BY_PLACE = {a["place"]: a for a in AIRPORTS}


def _out(airport: dict, bearing: float, km: float) -> tuple[float, float]:
    """A point ``km`` out from the airport along ``bearing``."""
    b = math.radians(bearing)
    lat = airport["lat"] + math.cos(b) * km / 111.32
    lon = airport["lon"] + math.sin(b) * km / (111.32 * math.cos(math.radians(airport["lat"])))
    return lat, lon


def _arriving(airport: dict, come_from: float, kms, prefix="EZY", **kw):
    """Aircraft on final: out along ``come_from``, pointing back in, on a 3 degree glide."""
    heading = (come_from + 180) % 360
    planes = []
    for i, km in enumerate(kms):
        lat, lon = _out(airport, come_from, km)
        planes.append(_vehicle(**({"id": f"{prefix}{i}", "type": "aircraft", "name": f"{prefix}{i}", "lat": lat, "lon": lon,
                                   "heading": heading, "altitude_ft": round(km * 172) + 300, "speed": 150,
                                   "vertical_rate_fpm": -700, "aircraft_model": "Airbus A320"} | kw)))
    return planes


def _scene(found: list, place: str) -> dict | None:
    return next((s for s in found if s["key"] == f"landings:{place}"), None)


def test_manchester_gets_a_landing_sequence_along_its_own_runway():
    manchester = BY_PLACE["Manchester Airport"]
    # Landing on 23: heading south-west, in from the north-east.
    found = landing_scenes(_arriving(manchester, 51, [4, 9, 14, 20]), NOW)
    scene = _scene(found, "Manchester Airport")
    assert scene and scene["kicker"] == "Landing at Manchester Airport"
    assert scene["stats"][2] == {"value": "23L and 23R", "label": "runway in use"}
    # The side view has every one of them: they are lined up with the runway,
    # which runs north-east to south-west, not east to west.
    assert [p["name"] for p in scene["profile"]["planes"]] == ["EZY0", "EZY1", "EZY2", "EZY3"]
    # The approach is drawn out to the north-east.
    (lat0, lon0), (lat1, lon1) = scene["lines"][0]["points"]
    assert lat1 > lat0 + 0.05 and lon1 > lon0 + 0.1


def test_birmingham_lands_on_33_from_the_south_east():
    birmingham = BY_PLACE["Birmingham Airport"]
    scene = _scene(landing_scenes(_arriving(birmingham, 150, [5, 10, 16]), NOW), "Birmingham Airport")
    assert scene and scene["stats"][2]["value"] == "33" and len(scene["profile"]["planes"]) == 3
    (lat0, lon0), (lat1, lon1) = scene["lines"][0]["points"]
    assert lat1 < lat0 and lon1 > lon0                      # out to the south-east


def test_heathrows_arrivals_over_east_london_are_not_london_citys():
    heathrow, city = BY_PLACE["Heathrow"], BY_PLACE["London City Airport"]
    # Heathrow's queue, still high over east London, pointing west.
    high = []
    for i, km in enumerate([10, 14, 18, 22]):
        lat, lon = _out(city, 90, km)
        high.append(_vehicle(id=f"BAW{i}", type="aircraft", name=f"BAW{i}", lat=lat, lon=lon, heading=270,
                             altitude_ft=6500 + i * 300, speed=200, vertical_rate_fpm=-800, aircraft_model="Airbus A320"))
    # City's own, low and close in, on the same line.
    low = _arriving(city, 90, [3, 5, 7], prefix="CFE")
    found = landing_scenes(high + low, NOW)
    at_city, at_heathrow = _scene(found, "London City Airport"), _scene(found, "Heathrow")
    assert at_city and {r["main"].split()[0] for r in at_city["list"]} == {"CFE0", "CFE1", "CFE2"}
    assert at_heathrow and {r["main"].split()[0] for r in at_heathrow["list"]} == {"BAW0", "BAW1", "BAW2", "BAW3"}
    assert heathrow["place"] == "Heathrow"


def test_a_flight_plan_names_an_airport_in_whole_words_only():
    from app.tv_landings import _bound_for
    glasgow, heathrow = BY_PLACE["Glasgow Airport"], BY_PLACE["Heathrow"]
    plane = _vehicle(destination="London Heathrow, England")
    assert _bound_for(plane, heathrow) and not _bound_for(plane, glasgow)      # "gla" is in "England"
    assert _bound_for(_vehicle(destination="Glasgow (GLA)"), glasgow)


def test_no_bus_story_where_the_feed_has_no_buses_to_show():
    edinburgh = [_vehicle(id=f"e{i}", type="bus", lat=55.952, lon=-3.19, route="X95") for i in range(30)]
    few = [_vehicle(id=f"m{i}", type="bus", lat=53.48, lon=-2.24, route="86") for i in range(10)]
    keys = {s["key"] for s in _build(buses=edinburgh + few)}
    # Scotland's city buses are not in the (English) bus feed: a handful seen
    # there are from over the border, not Edinburgh's buses.
    assert "buses:Edinburgh" not in keys
    assert "buses:Manchester" not in keys                    # ten buses is not a city's buses
    more = [_vehicle(id=f"n{i}", type="bus", lat=53.48, lon=-2.24, route="86") for i in range(24)]
    assert "buses:Manchester" in {s["key"] for s in _build(buses=more)}


def test_the_roads_league_marks_each_problem_on_the_map_with_its_road():
    from app.tv_traffic import traffic_scenes
    now = datetime(2026, 12, 21, 19, 30, tzinfo=ZoneInfo("Europe/London"))
    events = [_road("a", 51.46, 0.26, "A282", lanes_closed=1), _road("b", 51.47, 0.25, "A282", lanes_closed=2),
              _road("c", 52.40, -1.30, "M1", lanes_closed=1), _road("d", 51.30, -0.40, "M25", lanes_closed=1),
              _road("e", 52.70, -2.10, "M6", road_closed=True, cause="Collision")]
    league = next(s for s in traffic_scenes(events, [], now) if s["key"] == "data:roads")
    assert league["why"].startswith("Most trouble on the roads right now: the A282")
    assert sorted(m["label"] for m in league["marks"]) == ["A282", "A282", "M1", "M25", "M6"]
    assert {(m["lat"], m["lon"]) for m in league["marks"]} >= {(51.46, 0.26), (52.70, -2.10)}
    assert next(m for m in league["marks"] if m["label"] == "M6")["tone"] == "bad"


def test_the_weather_panel_has_where_it_rains_hardest_and_the_warmest_and_coldest():
    from app.tv import PLACES
    rain = {"Aberdeen": 3.5, "Glasgow": 1.2, "Leeds": 0.6, "London": 0.2}
    temps = {p["place"]: 5.0 for p in PLACES} | {"Plymouth": 11.0, "Exeter": 9.4, "Aberdeen": 1.6}
    by_lat = {round(p["lat"], 3): p["place"] for p in PLACES}
    wx = weather_widget([], lambda lat, lon, km: {"max_mm_h": rain.get(by_lat[round(lat, 3)], 0.0), "share": 0.2},
                        lambda place: {"temp_c": temps[place]} if place in temps else None)
    assert wx["raining"] == 3 and wx["wettest"] == {"place": "Aberdeen", "mm_h": 3.5}
    assert [w["place"] for w in wx["wet"]] == ["Aberdeen", "Glasgow", "Leeds"]
    assert wx["warmest"] == {"place": "Exeter", "temp_c": 9} and wx["coldest"] == {"place": "Aberdeen", "temp_c": 2}
    # No temperatures (the lookup not ready, or failing): no warmest or coldest, and nothing breaks.
    def broken(place):
        raise TimeoutError
    assert "warmest" not in weather_widget([], None, broken) and "warmest" not in weather_widget([], None, None)


def test_the_airports_panel_has_every_big_airport_for_the_screen_to_fit():
    traffic = AirportTraffic()
    traffic.observe([], NOW, 0.0)
    assert len(traffic.widget(NOW)["rows"]) == 6


def test_the_days_graph_waits_for_the_trains_feed_to_fill():
    from app.tv_server import _tv_history_ready
    assert not _tv_history_ready(22, 400)          # 06:45 after a restart: 22 trains "100% on time"
    assert _tv_history_ready(1500, 400)
    assert _tv_history_ready(150, 2000)            # a quiet night, long after a restart
    assert not _tv_history_ready(1500, 120)


def test_a_planes_card_says_each_thing_once():
    from app.tv import _plane_scene
    jumbo = _vehicle(id="tay", type="aircraft", name="TAY538", lat=55.5, lon=-4.9, altitude_ft=39000, speed=517,
                     aircraft_model="Boeing 747-400", aircraft_type_code="B744", operator="ASL Airlines Belgium",
                     cool_explanation="Boeing 747 jumbo jet, now rare in UK skies.", cool_subtype="rare")
    scene = _plane_scene(jumbo)
    assert "Boeing 747-400" in scene["why"] and scene["fact"].startswith("The Boeing 747 first flew in 1969")
    # The type is in the title and the "Did you know?" is about it: the list
    # has who flies it, not the type again or a description of the same jet.
    assert [r["main"] for r in scene["list"]] == ["ASL Airlines Belgium"]
    # A description about something else stays.
    tanker = _plane_scene(_vehicle(**(vars(jumbo) | {"cool_explanation": "Flies from RAF Brize Norton, refuelling fighters in the air."})))
    assert [r["main"] for r in tanker["list"]] == ["ASL Airlines Belgium", "Flies from RAF Brize Norton, refuelling fighters in the air."]
    # No operator known: nothing to say the title does not.
    assert _plane_scene(_vehicle(**(vars(jumbo) | {"operator": None})))["list"] == []


def test_the_national_bus_card_says_england_and_lists_no_city_without_a_feed():
    """The bus feed is England's: "across Britain", with Edinburgh on the list, was wrong."""
    from types import SimpleNamespace

    from app.tv import PLACES, bus_national_scene
    edinburgh = next(p for p in PLACES if p["place"] == "Edinburgh")
    leeds = next(p for p in PLACES if p["place"] == "Leeds")
    buses = ([SimpleNamespace(lat=edinburgh["lat"], lon=edinburgh["lon"], operator="Lothian", route="22")] * 150
             + [SimpleNamespace(lat=leeds["lat"], lon=leeds["lon"], operator="First", route="1")] * 100)
    country = bus_national_scene(buses)
    assert country["kicker"] == "Buses across England" and country["why"] == "250 buses on the road across England right now"
    assert [r["main"] for r in country["list"]] == ["Leeds"]


def test_the_screen_is_stamped_with_its_version_and_never_cached_without_asking(monkeypatch, tmp_path):
    """After a deploy the screen reloads itself when /api/tv's build is not the
    one in its page; with "max-age=300" a reload could get the old page back."""
    import re
    import shutil

    from app import main, tv_server
    from tests.test_seo_pages import _client
    client = _client(monkeypatch)
    monkeypatch.setattr(tv_server, "_tv_build", lambda quick=False: {"scenes": [], "widgets": {}})
    monkeypatch.setattr(tv_server, "_tv_cache", (-1e9, {}))
    page = client.get("/tv")
    build = re.search(r'<meta name="tv-build" content="([0-9a-f]{12})">', page.text).group(1)
    assert page.headers["cache-control"] == "no-cache" and "noindex" in page.headers["x-robots-tag"]
    assert client.get("/api/tv").json()["build"] == build
    # A new tv.js is a new version; the same files are the same one.
    for name in tv_server.TV_PAGE_FILES:
        shutil.copy(main.STATIC_DIR / name, tmp_path / name)
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    assert tv_server._tv_page_build() == build
    (tmp_path / "tv.js").write_text((tmp_path / "tv.js").read_text() + "\n// changed\n")
    assert tv_server._tv_page_build() != build
    assert re.search(r'content="([0-9a-f]{12})"', client.get("/tv").text).group(1) == tv_server._tv_page_build()
