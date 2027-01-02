"""Departure and arrival airports for airline flights."""
from types import SimpleNamespace

import pytest
import requests

from app.flight_routes import FlightRouteLookup, airline_callsign, fits, parse_route

ROUTE = {
    "callsign": "BAW117", "airport_codes": "EGLL-KJFK", "_airport_codes_iata": "LHR-JFK", "plausible": True,
    "_airports": [
        {"name": "London Heathrow Airport", "iata": "LHR", "icao": "EGLL", "location": "London"},
        {"name": "John F Kennedy International Airport", "iata": "JFK", "icao": "KJFK", "location": "New York"},
    ],
}


class FakeSession:
    def __init__(self, payload, fail=False):
        self.payload, self.fail, self.calls = payload, fail, []

    def post(self, url, json, timeout):
        self.calls.append((url, json))
        if self.fail:
            raise requests.ConnectionError("down")
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: self.payload)


def test_only_airline_callsigns_are_looked_up():
    assert airline_callsign(" baw117 ") == "BAW117"
    assert airline_callsign("RYR1YY") == "RYR1YY"
    assert airline_callsign("G-ABCD") is None
    assert airline_callsign("RESCUE924") is None


def test_route_names_drop_the_word_airport():
    route = parse_route(ROUTE)
    assert route["origin"] == {"name": "London Heathrow", "iata": "LHR", "icao": "EGLL"}
    assert route["destination"]["name"] == "John F Kennedy"
    assert route["via"] == []


def test_implausible_or_unknown_routes_are_not_shown():
    assert parse_route({**ROUTE, "plausible": False}) is None
    assert parse_route({"callsign": "XYZ1", "airport_codes": "unknown"}) is None
    assert parse_route({"callsign": "EZY12", "_airport_codes_iata": "LGW-GVA"})["destination"]["name"] == "GVA"


def test_lookup_caches_by_callsign_and_survives_failure():
    session = FakeSession([ROUTE])
    lookup = FlightRouteLookup("https://api.adsb.lol", session)
    assert lookup.lookup("BAW117", 51.5, -0.4)["origin"]["iata"] == "LHR"
    assert lookup.lookup("BAW117", 51.6, -0.5)["origin"]["iata"] == "LHR"
    assert len(session.calls) == 1
    assert session.calls[0] == ("https://api.adsb.lol/api/0/routeset",
                                {"planes": [{"callsign": "BAW117", "lat": 51.5, "lng": -0.4}]})
    assert FlightRouteLookup("https://api.adsb.lol", FakeSession(None, fail=True)).lookup("BAW117", 51.5, -0.4) is None
    assert lookup.lookup("G-ABCD", 51.5, -0.4) is None
    assert len(session.calls) == 1


class FallbackSession(FakeSession):
    def __init__(self, routeset_payload, adsbdb_payload, routeset_fail=False):
        super().__init__(routeset_payload, fail=routeset_fail)
        self.adsbdb_payload = adsbdb_payload

    def get(self, url, timeout):
        self.calls.append((url, None))
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: self.adsbdb_payload)


ADSBDB = {"response": {"flightroute": {
    "callsign": "VIR3N",
    "origin": {"name": "London Heathrow Airport", "iata_code": "LHR", "icao_code": "EGLL", "latitude": 51.47, "longitude": -0.46, "municipality": "London"},
    "destination": {"name": "John F Kennedy International Airport", "iata_code": "JFK", "icao_code": "KJFK", "latitude": 40.64, "longitude": -73.78, "municipality": "New York"},
}}}


def test_adsbdb_is_used_when_adsb_lol_fails_or_has_no_route():
    failing = FlightRouteLookup("https://api.adsb.lol", FallbackSession(None, ADSBDB, routeset_fail=True))
    route = failing.lookup("VIR3N", 51.6, -1.0)
    assert (route["origin"]["iata"], route["destination"]["iata"]) == ("LHR", "JFK")
    unknown = FlightRouteLookup("https://api.adsb.lol", FallbackSession([{"callsign": "VIR3N", "airport_codes": "unknown"}], ADSBDB))
    assert unknown.lookup("VIR3N", 51.6, -1.0)["destination"]["name"] == "John F Kennedy"


def test_adsbdb_route_far_from_the_aircraft_is_ignored_and_reasons_are_reported():
    lookup = FlightRouteLookup("https://api.adsb.lol", FallbackSession([{"callsign": "VIR3N", "airport_codes": "unknown"}], ADSBDB))
    assert lookup.lookup("VIR3N", 35.0, 139.0) is None  # over Tokyo
    assert lookup.last_reason == "no_published_route"
    broken = FlightRouteLookup("https://api.adsb.lol", FakeSession(None, fail=True), fallback_url="")
    assert broken.lookup("VIR3N", 51.6, -1.0) is None
    assert broken.last_reason == "lookup_failed" and "ConnectionError" in broken.last_error


def test_a_routes_airports_keep_their_positions_so_the_route_can_be_drawn():
    from app.flight_routes import parse_route, parse_adsbdb
    route = parse_route({"_airports": [
        {"name": "Birmingham Airport", "iata": "BHX", "icao": "EGBB", "lat": 52.4539, "lon": -1.748},
        {"name": "Malaga Airport", "iata": "AGP", "icao": "LEMG", "lat": 36.6749, "lon": -4.4991},
    ]})
    assert (route["origin"]["lat"], route["destination"]["lon"]) == (52.4539, -4.4991)
    fallback = parse_adsbdb({"response": {"flightroute": {
        "origin": {"name": "Birmingham Airport", "iata_code": "BHX", "icao_code": "EGBB", "latitude": 52.4539, "longitude": -1.748},
        "destination": {"name": "Malaga Airport", "iata_code": "AGP", "icao_code": "LEMG", "latitude": 36.6749, "longitude": -4.4991},
    }}}, 50.0, -2.5)
    assert fallback["destination"]["lat"] == 36.6749
    plain = parse_route({"_airport_codes_iata": "LHR-JFK"})
    assert "lat" not in plain["origin"]                                   # unknown: not drawn


# A published route is only shown when it fits how the plane is flying. TOM7GM on 2 January 2027 was shown as Gatwick to
# Fuerteventura: it had come over Birmingham and Warwick, still climbing, and went on past Gatwick to the west.
def airport(name, iata, lat, lon):
    return {"name": name, "iata": iata, "icao": iata, "lat": lat, "lon": lon}


LGW, FUE = airport("London Gatwick", "LGW", 51.1481, -0.19028), airport("Fuerteventura", "FUE", 28.4527, -13.8638)
MAN, LHR, JFK = airport("Manchester", "MAN", 53.3537, -2.275), airport("London Heathrow", "LHR", 51.47, -0.4543), airport("New York", "JFK", 40.6413, -73.7781)
AGP, DUB = airport("Malaga", "AGP", 36.6749, -4.4991), airport("Dublin", "DUB", 53.4213, -6.2701)
KEF = airport("Reykjavik", "KEF", 63.985, -22.6056)


def plane(lat, lon, altitude=None, track=None, rate=0, status="Airborne"):
    return SimpleNamespace(lat=lat, lon=lon, altitude_ft=altitude, bearing=track, heading=None, vertical_rate_fpm=rate, status=status)


def route(*stops):
    return {"origin": stops[0], "via": list(stops[1:-1]), "destination": stops[-1]}


@pytest.mark.parametrize("where, stops", [
    (plane(52.2423, -1.5694, 29500, 150, 1900), (LGW, FUE)),             # over Warwick, still climbing
    (plane(51.990332, -1.356103, 33100, 149.44, 1536), (LGW, FUE)),      # near Banbury
    (plane(51.450694, -0.849993, 35000, 150.09), (LGW, FUE)),            # level, 30 miles from Gatwick
    (plane(52.45, -1.75, None, None, None, "On ground"), (LGW, FUE)),    # parked at Birmingham
    (plane(53.38, -2.2, 2500, 230, -800), (LGW, FUE)),                   # landing at Manchester
    (plane(51.6, -0.6, 36000, 120), (DUB, LHR)),                         # far too high to be landing at Heathrow
    (plane(54.9, -3.2, 34000, 350), (MAN, AGP)),                         # over Carlisle going north
    (plane(50.93, -0.16, 8475, 57.53, -1280), (LGW, KEF)),               # coming in to land at Gatwick, not leaving it
    (plane(53.2, -2.3, 7000, 170, 2200), (AGP, MAN)),                    # climbing away from Manchester, not landing there
])
def test_a_route_that_does_not_fit_the_planes_flying_is_wrong(where, stops):
    assert not fits(route(*stops), where)


@pytest.mark.parametrize("where, stops", [
    (plane(50.9, -0.9, 14000, 240, 2400), (LGW, FUE)),                   # climbing out of Gatwick
    (plane(50.2, -3.4, 36000, 215), (LGW, FUE)),                         # over the Channel
    (plane(51.3, -0.5, 9000, 20, 1500), (LGW, FUE)),                     # just off, still turning onto its way
    (plane(52.24, -1.57, 29500, 165, 1500), (MAN, AGP)),                 # over Warwick from Manchester
    (plane(51.7, -0.1, 9000, 200, 0), (JFK, LHR)),                       # holding north of Heathrow, past it
    (plane(51.9, -1.2, 21000, 110, -1800), (JFK, LHR)),                  # coming down for Heathrow
    (plane(51.47, -0.35, 2800, 90, 1900), (JFK, LHR)),                   # going round for another try at landing
    (plane(52.9, -4.5, 33000, 285), (LHR, DUB, JFK)),                    # a stop on the way
    (plane(51.151, -0.18, None, None, None, "On ground"), (LGW, FUE)),
    (plane(52.24, -1.57), (LGW, FUE)),                                   # height unknown: no reason to doubt it
])
def test_a_route_that_fits_is_kept(where, stops):
    assert fits(route(*stops), where)


def test_a_wrong_route_gives_way_to_the_other_source_and_does_not_come_back():
    wrong = [{"callsign": "TOM7GM", "_airports": [LGW, FUE]}]
    other = {"response": {"flightroute": {end: {"name": a["name"], "iata_code": a["iata"], "icao_code": a["icao"], "latitude": a["lat"], "longitude": a["lon"]}
                                          for end, a in (("origin", MAN), ("destination", AGP))}}}
    banbury, channel = plane(51.990332, -1.356103, 33100, 149.44, 1536), plane(49.9, -3.0, 35000, 205)
    lookup = FlightRouteLookup("https://api.adsb.lol", FallbackSession(wrong, other))
    assert lookup.lookup("TOM7GM", banbury.lat, banbury.lon, banbury)["origin"]["iata"] == "MAN"

    nothing_else = FlightRouteLookup("https://api.adsb.lol", FallbackSession(wrong, {"response": "unknown callsign"}))
    # Shown first to someone whose plane is not known here, then found to be wrong.
    assert nothing_else.lookup("TOM7GM", banbury.lat, banbury.lon)["origin"]["iata"] == "LGW"
    assert nothing_else.peek("TOM7GM", banbury) == (False, None)
    assert nothing_else.lookup("TOM7GM", banbury.lat, banbury.lon, banbury) is None
    assert nothing_else.last_reason == "route_does_not_fit"
    # Over the Channel it would fit where the plane is, but it is the same flight.
    nothing_else._cache.clear()
    assert fits(route(LGW, FUE), channel)
    assert nothing_else.lookup("TOM7GM", channel.lat, channel.lon, channel) is None
