"""Planes the TV had flying on after they landed, and routes the wrong way round.

Seen at Stansted: the feed loses arrivals on the ground, its last reading a
mile out and 400 ft up. Carried on along their track, they flew over the
runway and out the far side, and the approach drew them back on their way
in. And a plane coming back from Luxembourg was billed Stansted to Luxembourg.
"""
import math
from datetime import datetime, timedelta, timezone

from app.flight_routes import _km, facing
from app.tv import height_now, plane_now, positions
from app.tv_landings import AIRPORTS, arrivals, landing_scene
from app.tv_journey import journey
from tests.test_tv import _vehicle

NOW = datetime(2026, 12, 22, 10, 6, tzinfo=timezone.utc)
STANSTED = next(a for a in AIRPORTS if a["place"] == "Stansted")
LUXEMBOURG = {"name": "Luxembourg", "iata": "LUX", "icao": "ELLX", "lat": 49.6233, "lon": 6.2044}
STN = {"name": "London Stansted", "iata": "STN", "icao": "EGSS", "lat": 51.885, "lon": 0.235}


def _out(km: float, bearing: float = 42) -> tuple[float, float]:
    b = math.radians(bearing)
    return (STANSTED["lat"] + math.cos(b) * km / 111.32,
            STANSTED["lon"] + math.sin(b) * km / (111.32 * math.cos(math.radians(STANSTED["lat"]))))


def _ryanair(name: str, km: float, ft: float, seconds_ago: float, **kw):
    lat, lon = _out(km)
    return _vehicle(**({"id": name, "type": "aircraft", "name": name, "lat": lat, "lon": lon, "heading": 222, "bearing": 222,
                        "altitude_ft": ft, "speed": 148, "speed_unit": "kt", "vertical_rate_fpm": -700,
                        "aircraft_model": "Boeing 737-800", "last_updated": NOW - timedelta(seconds=seconds_ago)} | kw))


def test_a_plane_last_read_low_coming_down_is_on_the_ground_by_now_not_flying_on():
    landed = _ryanair("RYR50JV", 1.85, 419, 200)        # 419 ft at 700 ft a minute: down in 36 seconds
    coming = _ryanair("RYR16EW", 7.0, 1346, 20)
    assert plane_now(landed, NOW) is None
    rows = positions([landed, coming], (-1, 51, 1.5, 53), "a", now=NOW)
    assert [r[5] for r in rows] == ["RYR16EW"]
    # Still coming in: carried on 20 seconds, and 233 ft lower.
    assert rows[0][6] == round(1346 - 700 * 20 / 60)
    assert 1.3 < _km(*rows[0][1:3], coming.lat, coming.lon) < 1.7      # 148 knots for 20 seconds: 1.5 km


def test_only_a_plane_low_and_coming_down_has_its_height_brought_down():
    cruising = _ryanair("EZY1", 50, 9000, 60, vertical_rate_fpm=-1500)
    climbing = _ryanair("EZY2", 5, 1200, 60, vertical_rate_fpm=2000)
    level = _ryanair("EZY3", 12, 2000, 60, vertical_rate_fpm=0)
    assert [height_now(p, NOW) for p in (cruising, climbing, level)] == [9000, 1200, 2000]
    for plane in (cruising, climbing, level):
        assert plane_now(plane, NOW) is not None
    # A steep dip is taken at no more than 1,000 ft a minute: not on the ground after a minute from 1,800 ft.
    dip = _ryanair("EZY4", 9, 1800, 60, vertical_rate_fpm=-2500)
    assert height_now(dip, NOW) == 800 and plane_now(dip, NOW) is not None


def test_the_landing_list_leaves_out_planes_already_down():
    planes = [_ryanair("RYR50JV", 1.85, 419, 200), _ryanair("RYR9EX", 1.95, 446, 90),
              _ryanair("RYR16EW", 7.0, 1346, 10), _ryanair("RYR1297", 12, 2371, 10, vertical_rate_fpm=-800),
              _ryanair("RYR775", 18, 3500, 10, vertical_rate_fpm=-800)]
    assert [a.name for _, a, _ in arrivals(STANSTED, planes, NOW)] == ["RYR16EW", "RYR1297", "RYR775"]
    scene = landing_scene(STANSTED, planes, NOW)
    assert [p["name"] for p in scene["profile"]["planes"]] == ["RYR16EW", "RYR1297", "RYR775"]
    # Without the time (as before), the feed's last reading is all there is.
    assert len(arrivals(STANSTED, planes)) == 5


def _between(share: float) -> tuple[float, float]:
    return STN["lat"] + (LUXEMBOURG["lat"] - STN["lat"]) * share, STN["lon"] + (LUXEMBOURG["lon"] - STN["lon"]) * share


def test_a_route_flown_the_other_way_is_turned_round():
    route = {"origin": STN, "destination": LUXEMBOURG, "via": []}
    lat, lon = _between(0.5)                              # over the Channel, half way
    back = journey(lat, lon, route, "RYR1234", track=300, rate=0)          # pointing at Stansted
    assert (back["from"]["code"], back["to"]["code"]) == ("LUX", "STN")
    on = journey(lat, lon, route, "RYR1234", track=120, rate=0)            # pointing at Luxembourg
    assert (on["from"]["code"], on["to"]["code"]) == ("STN", "LUX")
    assert journey(lat, lon, route, "RYR1234")["from"]["code"] == "STN"     # no track: as published
    assert facing(route, lat, lon, 300)["origin"]["iata"] == "LUX"


def test_by_an_airport_a_plane_pointing_back_at_it_is_only_turned_round_when_it_fits():
    route = {"origin": STN, "destination": LUXEMBOURG, "via": []}
    lat, lon = _between(0.05)                             # about 25 km out of Stansted
    # Just off the runway and turning onto its way: climbing, pointing back. As published.
    assert facing(route, lat, lon, 300, 1800)["origin"]["iata"] == "STN"
    # Coming down to land at Stansted: it came from Luxembourg.
    assert facing(route, lat, lon, 300, -900)["origin"]["iata"] == "LUX"
    # Circling to land at Luxembourg, pointing away from it: as published.
    lat, lon = _between(0.95)
    assert facing(route, lat, lon, 300, -600)["origin"]["iata"] == "STN"


HEATHROW = next(a for a in AIRPORTS if a["place"] == "Heathrow")


def _heathrow(name: str, km_east: float, ft: float, seconds_ago: float, **kw):
    """Coming in to land westbound on 27, ``km_east`` out."""
    return _ryanair(name, 0, ft, seconds_ago, **({"lat": 51.47, "lon": -0.4543 + km_east / 69.35, "heading": 270, "bearing": 270,
                                                  "speed": 153, "destination": "London Heathrow"} | kw))


def test_a_plane_last_read_at_two_thousand_feet_minutes_ago_is_not_flown_past_the_airport():
    # As seen: BAW2X, 12.9 km out and 2,100 ft up when last read, was drawn over
    # Windsor at 2,100 ft three minutes later, and "next to land".
    baw2x = _heathrow("BAW2X", 12.9, 2100, 190)
    assert plane_now(baw2x, NOW) is None
    behind = [_heathrow("EWG6K", 14, 2600, 40), _heathrow("BAW9", 22, 3800, 30), _heathrow("BAW10", 30, 5000, 20)]
    scene = landing_scene(HEATHROW, [baw2x, *behind], NOW)
    assert [r["main"].split()[0] for r in scene["list"]] == ["EWG6K", "BAW9", "BAW10"]
    assert [p["name"] for p in scene["profile"]["planes"]] == ["EWG6K", "BAW9", "BAW10"]


def test_the_story_has_each_plane_where_it_is_now_not_where_it_was_last_read():
    planes = [_heathrow("EWG6K", 14, 2600, 60), _heathrow("BAW9", 22, 3800, 0), _heathrow("BAW10", 30, 5000, 0)]
    scene = landing_scene(HEATHROW, planes, NOW)
    first = scene["profile"]["planes"][0]
    assert first["name"] == "EWG6K" and abs(first["km"] - (14 - 153 * 1.852 / 60)) < 0.1      # a minute further in
    assert first["ft"] == 2600 - 700
    assert planes[0].altitude_ft == 2600 and abs(planes[0].lon - (-0.4543 + 14 / 69.35)) < 1e-9    # the live record is not touched


def test_a_plane_high_in_the_stack_beside_the_airport_is_not_landing_in_a_minute():
    stack = _heathrow("ACA860", 0, 9000, 0, lat=51.33, lon=-0.27, heading=330, bearing=330, speed=270, vertical_rate_fpm=-500)   # over Epsom
    minutes = {a.name: m for m, a, _ in arrivals(HEATHROW, [stack, _heathrow("BAW9", 12, 2100, 0)], NOW)}
    assert minutes["ACA860"] >= 7 and minutes["BAW9"] < 3


def test_each_reading_brings_the_airports_queue_as_it_is_now(monkeypatch):
    # As seen: BAW2X was on the map five miles out, but had joined the queue
    # after the story was made, so the card had an empty side view and no BAW2X.
    from app import main, tv_server
    from fastapi.testclient import TestClient
    now = datetime.now(timezone.utc)
    late = [_heathrow("BAW2X", 14, 2400, 0, last_updated=now - timedelta(seconds=5)),
            _heathrow("EWG6K", 22, 4200, 0, last_updated=now - timedelta(seconds=5)),
            _ryanair("RYR16EW", 9, 1700, 0, last_updated=now, destination="London Stansted")]
    monkeypatch.setattr(main.state, "all", lambda **kw: late)
    monkeypatch.setattr(tv_server, "_tv_positions", {})
    monkeypatch.setattr(tv_server, "_tv_landings_now", {})
    client = TestClient(main.app)
    view = {"w": -0.9, "s": 51.2, "e": 0.4, "n": 51.75, "kinds": "a"}
    story = client.get("/api/tv/positions", params={**view, "landing": "Heathrow"}).json()["story"]
    assert story["key"] == "landings:Heathrow" and story["why"] == "2 aircraft lining up to land at Heathrow"     # two is enough to keep a story up to date
    assert [p["name"] for p in story["profile"]["planes"]] == ["BAW2X", "EWG6K"]
    assert "story" not in client.get("/api/tv/positions", params=view).json()
    assert client.get("/api/tv/positions", params={**view, "landing": "Narnia"}).json()["story"] is None
