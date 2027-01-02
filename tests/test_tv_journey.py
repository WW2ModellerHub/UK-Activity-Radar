"""A plane's card on the TV says how far along its journey it is."""
from types import SimpleNamespace

from app import main, tv_server
from app.flight_routes import FlightRouteLookup
from app.tv_journey import journey
from app.tv_trails import TrailBook

JFK = {"name": "John F Kennedy", "iata": "JFK", "icao": "KJFK", "lat": 40.6413, "lon": -73.7781}
LHR = {"name": "London Heathrow", "iata": "LHR", "icao": "EGLL", "lat": 51.47, "lon": -0.4543}
DUB = {"name": "Dublin", "iata": "DUB", "icao": "EIDW", "lat": 53.4213, "lon": -6.2701}
EDI = {"name": "Edinburgh", "iata": "EDI", "icao": "EGPH", "lat": 55.95, "lon": -3.3725}


def test_miles_flown_and_to_go_along_the_leg():
    over_cornwall = journey(50.3, -5.0, {"origin": JFK, "destination": LHR}, "BAW117 ")
    assert over_cornwall["from"]["code"] == "JFK" and over_cornwall["to"]["name"] == "London Heathrow"
    assert over_cornwall["callsign"] == "BAW117"
    assert 3100 < over_cornwall["flown_mi"] < 3300 and 180 < over_cornwall["to_go_mi"] < 230
    assert 0.9 < over_cornwall["share"] < 1
    assert "heights" not in over_cornwall


def test_a_route_that_does_not_fit_where_the_plane_is_gives_no_journey():
    assert journey(50.3, -5.0, {"origin": EDI, "destination": LHR}) is None          # over Cornwall: another leg
    assert journey(51.0, -1.0, {"origin": {"name": "Leeds"}, "destination": LHR}) is None   # no position for one end
    assert journey(51.0, -1.0, None) is None


def test_a_stop_on_the_way_counts_the_leg_it_is_flying():
    route = {"origin": LHR, "via": [DUB], "destination": JFK}
    on_first_leg = journey(52.6, -3.5, route)
    assert (on_first_leg["from"]["code"], on_first_leg["to"]["code"]) == ("LHR", "DUB")
    on_second_leg = journey(53.0, -20.0, route)
    assert (on_second_leg["from"]["code"], on_second_leg["to"]["code"]) == ("DUB", "JFK")


def test_its_height_shows_only_while_climbing_or_coming_down():
    route = {"origin": EDI, "destination": LHR}
    assert journey(53.0, -1.6, route, heights=[3000, 5200, 7800, 10400])["heights"] == [3000, 5200, 7800, 10400]
    assert "heights" not in journey(53.0, -1.6, route, heights=[36000, 36025, 35975])       # level: the tile says it
    assert "heights" not in journey(53.0, -1.6, route, heights=[3000, 9000])                # too few to draw


def test_the_trail_book_keeps_each_planes_height():
    book = TrailBook()
    plane = SimpleNamespace(id="a1", type="aircraft", lat=51.5, lon=-0.5, altitude_ft=2000.4, speed=None, heading=None,
                            last_updated=None)
    train = SimpleNamespace(id="t1", type="train", lat=52.0, lon=-1.0, altitude_ft=None)
    book.record([plane, train], now=1000)
    plane.lat, plane.altitude_ft = 51.6, 4100
    book.record([plane, train], now=1031)
    assert book.heights("a1", now=1031) == [2000, 4100]
    assert book.heights("t1", now=1031) == []
    assert book.trail("a1", now=1031) == [51.5, -0.5, 51.6, -0.5]


def test_the_route_cache_is_read_without_fetching():
    lookup = FlightRouteLookup("https://example.invalid", fallback_url="")
    assert lookup.peek("G-ABCD") == (True, None)                  # not an airline flight: nothing to look up
    assert lookup.peek("BAW117") == (False, None)
    lookup._cache["BAW117"] = (1e18, {"origin": JFK, "destination": LHR})
    assert lookup.peek("baw117")[1]["destination"]["iata"] == "LHR"


def test_the_tv_card_gets_the_journey_in_place_of_from_and_to(monkeypatch):
    plane = SimpleNamespace(id="a1", type="aircraft", name="BAW117", lat=50.3, lon=-5.0, cool_category="")
    found = [{"key": "plane:a1", "kind": "planes", "follow": "a1",
              "list": [{"main": "Airbus A350", "sub": "British Airways"}, {"main": "From New York", "sub": "To London"}]},
             {"key": "trains:x", "kind": "trains"}]
    monkeypatch.setattr(main.flight_route_lookup, "peek", lambda callsign, plane=None: (True, {"origin": JFK, "destination": LHR}))
    tv_server._tv_journeys(found, [plane])
    assert found[0]["chart"] == "journey" and found[0]["journey"]["to"]["code"] == "LHR"
    assert [r["main"] for r in found[0]["list"]] == ["Airbus A350"]
    assert "journey" not in found[1]


def test_a_route_not_looked_up_yet_is_fetched_in_the_background_once(monkeypatch):
    calls = []

    class Pool:
        def submit(self, work):
            calls.append(work)
    monkeypatch.setattr(tv_server, "_tv_route_pool", Pool())
    monkeypatch.setattr(tv_server, "_tv_route_asked", {})
    monkeypatch.setattr(main.flight_route_lookup, "peek", lambda callsign, plane=None: (False, None))
    monkeypatch.setattr(main.flight_route_lookup, "lookup", lambda callsign, lat, lon, plane=None: calls.append(callsign))
    plane = SimpleNamespace(id="a1", type="aircraft", name="BAW117", lat=50.3, lon=-5.0, cool_category="")
    assert tv_server._tv_route(plane) is None and tv_server._tv_route(plane) is None     # the feed does not wait
    assert len(calls) == 1                                                  # asked once a minute at most
    calls[0]()
    assert calls[1:] == ["BAW117"]
