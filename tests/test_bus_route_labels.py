"""Buses say where they run: "Bus 4 · Lutterworth → St Margaret's Bus Station, Leicester"."""
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

from app.bus_timetable import BusTimetableService, stop_with_town
from app.collectors.bods import BODSCollector
from app.models import Vehicle
from app.search import ActivitySearch
from app.state import LiveState
from app.timeutils import london_tz


class _State:
    def set_source(self, _source):
        pass


def _service_with_route_4(tmp_path, stops=40):
    service = BusTimetableService(tmp_path, _State())
    now = datetime.now(tz=london_tz())
    start = max(0, now.hour * 60 + now.minute - 10)
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO agencies VALUES('a','Arriva Midlands');
            INSERT INTO routes VALUES('r','a','4','Lutterworth - Leicester');
            INSERT INTO trips VALUES('trip-4','r','daily','Leicester','0');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
        """)
        for n in range(stops):
            name = "Lutterworth Bus Station" if n == 0 else "St Margaret's Bus Station" if n == stops - 1 else f"Stop {n}"
            con.execute("INSERT INTO stops VALUES(?,?,?,?,?)", (f"s{n}", f"c{n}", name, 52.45 + n * 0.004, -1.2 + n * 0.002))
            hour, minute = divmod(start + n * 2, 60)
            clock = f"{hour:02d}:{minute:02d}:00"
            con.execute("INSERT INTO stop_times VALUES(?,?,?,?,?)", (f"s{n}", "trip-4", clock, clock, n + 1))
    return service


def test_the_last_stop_gets_its_town_from_the_headsign():
    assert stop_with_town("St Margaret's Bus Station", "Leicester") == "St Margaret's Bus Station, Leicester"
    assert stop_with_town("Leicester Haymarket", "Leicester") == "Leicester Haymarket"
    assert stop_with_town("Coventry", "Coventry") == "Coventry"
    assert stop_with_town("Pool Meadow", None) == "Pool Meadow"


def test_a_long_route_always_ends_with_its_final_stop_and_says_where_it_runs(tmp_path):
    service = _service_with_route_4(tmp_path)
    bus = SimpleNamespace(lat=52.47, lon=-1.19, journey_ref="trip-4", next_location="s5", route="4", destination="Leicester")
    journey = service.journey_for_vehicle(bus)
    assert journey["origin"] == "Lutterworth Bus Station"
    assert journey["final_stop"] == "St Margaret's Bus Station, Leicester"
    last = journey["stops"][-1]
    assert last["name"] == "St Margaret's Bus Station" and last["after_gap"] is True
    assert len(journey["stops"]) < 40
    ends = service.trip_ends(bus)
    assert (ends["origin"], ends["destination"]) == ("Lutterworth Bus Station", "St Margaret's Bus Station, Leicester")
    assert ends["last"]["town"] == "Leicester" and journey["ends"]["last"]["name"] == "St Margaret's Bus Station"


def test_searching_a_route_number_lists_each_bus_with_where_it_runs(tmp_path):
    service = _service_with_route_4(tmp_path)
    state = LiveState()
    state.upsert(Vehicle(id="bus:ARBB:1", type="bus", name="Bus 4", subtitle="Trip trip-4", lat=52.47, lon=-1.19,
                         route="4", operator="Arriva Midlands", journey_ref="trip-4", last_updated=datetime.now(timezone.utc)))
    state.upsert(Vehicle(id="bus:X:2", type="bus", name="Bus 4", subtitle="Hinckley → Coventry", lat=52.5, lon=-1.4,
                         route="4", origin="Hinckley", destination="Coventry", operator="Stagecoach",
                         last_updated=datetime.now(timezone.utc)))
    search = ActivitySearch(state, "", enabled=False)
    search.bus_trip_ends = service.trip_ends
    rows = {row["id"]: row for row in search.search("4", lat=52.47, lon=-1.19)["matches"]}
    assert rows["bus:ARBB:1"]["name"] == "Bus 4"
    assert rows["bus:ARBB:1"]["subtitle"] == "Lutterworth Bus Station → St Margaret's Bus Station, Leicester · Arriva Midlands"
    assert rows["bus:X:2"]["subtitle"].startswith("Hinckley → Coventry")


def test_the_bus_feed_backs_off_while_bods_refuses_it():
    collector = BODSCollector(SimpleNamespace(), None)
    assert collector.retry_after(1) == 30
    assert collector.retry_after(3) == 120
    assert collector.retry_after(10) == 900
    assert collector.retry_after(1, "BODS error: HTTP 403") == 300


def test_searching_a_route_and_a_town_finds_the_timetabled_route_even_with_no_buses_live(tmp_path):
    from app.bus_timetable import routes_serving
    service = _service_with_route_4(tmp_path)
    found = routes_serving(service, "4", "lutterworth")
    assert [(r["operator"], r["route"], r["ends"]) for r in found] == [
        ("Arriva Midlands", "4", "Lutterworth Bus Station → St Margaret's Bus Station, Leicester")]
    assert found[0]["last"]["name"] == "St Margaret's Bus Station"
    assert routes_serving(service, "4", "Hinckley") == []          # route 4 does not call there
    assert routes_serving(service, "8", "Lutterworth") == []
    search = ActivitySearch(LiveState(), "", enabled=False)
    search.bus_routes_serving = lambda route, place, near: routes_serving(service, route, place, near)
    for query in ("4 lutterworth", "bus 4 to Lutterworth", "Lutterworth 4"):
        found = search.search(query)
        assert found["location"] is None                           # not "4 Lutterworth Road, Newcastle"
        assert found["matches"][0]["name"] == "Bus 4 · Arriva Midlands"
        assert found["matches"][0]["subtitle"] == "Lutterworth Bus Station → St Margaret's Bus Station, Leicester"
        assert found["matches"][0]["url"] == "/bus/arriva-midlands/4"
    assert search.search("4 hinckley").get("intent") is None       # no route 4 there: an ordinary search
    assert search._route_place("A5 Hinckley") == ("A5", "Hinckley")
    assert search.search("A5 Hinckley").get("intent") != {"type": "bus", "route": "A5", "place": "Hinckley"}   # a road
    assert search._route_place("LE17 4") is None and search._route_place("1Q15 leicester") is None



class _Reply:
    def __init__(self, town):
        self.town = town

    def raise_for_status(self):
        pass

    def json(self):
        return {"addresses": [{"address": {"municipality": self.town}}]}


def test_route_ends_are_named_after_their_post_town_when_the_timetable_leaves_it_out():
    search = ActivitySearch(LiveState(), "", enabled=False, tomtom_api_key="k")
    calls = []

    def get(url, params=None, timeout=None):
        calls.append(url)
        return _Reply("Lutterworth" if "52.45" in url else "Hinckley")
    search._session.get = get
    first = {"name": "George Street Car Park", "lat": 52.455, "lon": -1.2, "town": None}
    last = {"name": "The Crescent Bus Station", "lat": 52.54, "lon": -1.37, "town": "The Crescent Bus Station"}
    assert search.route_ends_label(first, last) == "George Street Car Park, Lutterworth → The Crescent Bus Station, Hinckley"
    search.route_ends_label(first, last)
    assert len(calls) == 2                                           # each place looked up once
    offline = ActivitySearch(LiveState(), "", enabled=False)        # no key: the headsign's town
    assert offline.stop_label({"name": "St Margaret's Bus Station", "lat": 52.6, "lon": -1.1, "town": "Leicester"}) == "St Margaret's Bus Station, Leicester"


def test_live_buses_with_only_ids_get_route_destination_and_via_from_the_timetable(tmp_path):
    from app.bus_timetable import route_via
    assert route_via("Leicester - Lutterworth via Blaby, Whetstone") == "Blaby"
    assert route_via("Hinckley - Lutterworth") is None
    service = _service_with_route_4(tmp_path)
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.execute("UPDATE routes SET long_name='Lutterworth - Leicester via Blaby'")
    collector = BODSCollector(SimpleNamespace(), None)
    collector.trip_label = service.trip_label
    bus = Vehicle(id="bus:1", type="bus", name="Bus 17345", subtitle="Trip trip-4", lat=52.47, lon=-1.19, route="17345",
                  journey_ref="trip-4", position_label="Live GPS from DfT BODS GTFS-RT", last_updated=datetime.now(timezone.utc))
    unknown = Vehicle(id="bus:2", type="bus", name="Bus 9", subtitle="x", lat=52.47, lon=-1.19, route="9",
                      journey_ref="nope", last_updated=datetime.now(timezone.utc))
    collector.label_from_timetable([bus, unknown])
    assert (bus.route, bus.name, bus.destination, bus.via) == ("4", "Bus 4", "Leicester", "Blaby")
    assert bus.subtitle == "To Leicester via Blaby"
    assert (unknown.route, unknown.destination) == ("9", None)
    assert service.trip_label(unknown) is None                      # a miss is remembered too


def test_the_map_uses_a_street_map_for_buses_only():
    from app.main import _map_browser_config
    from app import main
    original = main.settings.mapbox_public_token
    try:
        object.__setattr__(main.settings, "mapbox_public_token", "pk.test")
        config = _map_browser_config()
    finally:
        object.__setattr__(main.settings, "mapbox_public_token", original)
    assert "mapbox/light-v11" in config["tile_url"] and "mapbox/streets-v12" in config["bus_tile_url"]


def test_route_and_town_lists_only_buses_running_that_route_not_a_same_number_route_nearby(tmp_path):
    from app.bus_timetable import routes_serving
    service = _service_with_route_4(tmp_path)
    state = LiveState()
    now = datetime.now(timezone.utc)
    state.upsert(Vehicle(id="bus:AMID:1", type="bus", name="Bus 4", subtitle="St Margaret's Bus Station → Lutterworth Bus Station",
                         lat=52.5, lon=-1.18, route="4", origin="St Margaret's Bus Station", destination="Lutterworth Bus Station",
                         operator="AMID", last_updated=now))
    state.upsert(Vehicle(id="bus:SCNH:2", type="bus", name="Bus 4", subtitle="Rugby → Nuneaton", lat=52.46, lon=-1.25, route="4",
                         origin="Rugby", destination="Nuneaton", operator="SCNH", last_updated=now))
    search = ActivitySearch(state, "", enabled=False)
    search.bus_routes_serving = lambda route, place, near: routes_serving(service, route, place, near)
    ids = [row["id"] for row in search.search("4 lutterworth")["matches"]]
    assert ids == ["route:Arriva Midlands:4", "bus:AMID:1"]


def test_after_bods_refuses_the_key_the_public_snapshot_is_used_for_half_an_hour():
    import time as _time
    calls = []

    class _Response:
        def __init__(self, status, content=b"x", ctype="application/zip"):
            self.status_code, self.content, self.headers = status, content, {"content-type": ctype}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    settings = SimpleNamespace(bods_api_key="k", bods_api_url="https://api/gtfs", bods_siri_url="https://api/siri",
                               bods_bulk_url="https://bulk")
    collector = BODSCollector(settings, None)

    def get(url, **_):
        calls.append(url)
        return _Response(200) if url == "https://bulk" else _Response(403)
    collector._session.get = get
    assert collector._fetch()[2] == "bulk-siri"
    assert calls == ["https://api/gtfs", "https://api/siri", "https://bulk"]
    calls.clear()
    assert collector._fetch()[2] == "bulk-siri" and calls == ["https://bulk"]      # not refused again every poll
    collector._api_refused_until = _time.monotonic() - 1
    collector._fetch()
    assert calls[-3:] == ["https://api/gtfs", "https://api/siri", "https://bulk"]   # tried again later


def test_a_bus_near_a_region_boundary_finds_its_journey_in_the_next_region(tmp_path):
    """Stagecoach's 56 at Nuneaton: the West Midlands timetable, the East Midlands box."""
    import os
    built = _service_with_route_4(tmp_path / "built")               # route 4's timetable...
    service = BusTimetableService(tmp_path, _State())
    os.replace(built._db("east_midlands"), service._db("west_midlands"))   # ...in the West Midlands bundle
    with sqlite3.connect(service._db("east_midlands")) as con:      # and an East Midlands bundle without it
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO stop_times VALUES('x','other','07:00:00','07:00:00',1);
        """)
    bus = SimpleNamespace(lat=52.52, lon=-1.46, journey_ref="trip-4", next_location="s5", route="4", destination="Leicester")
    journey = service.journey_for_vehicle(bus)
    assert journey["mode"] == "matched_timetable" and journey["region"] == "west_midlands"
    assert service.trip_label(bus)["route"] == "4"



def test_a_generic_end_stop_reads_town_first():
    search = ActivitySearch(LiveState(), "", enabled=False, tomtom_api_key="k")
    search._session.get = lambda url, params=None, timeout=None: _Reply("Nuneaton")
    assert search.stop_label({"name": "Bus Station", "lat": 52.52, "lon": -1.46}) == "Nuneaton Bus Station"



def test_a_coach_is_not_matched_to_the_trip_running_the_other_way(tmp_path):
    """National Express 777 from Stansted to Birmingham was shown Birmingham -> Stansted."""
    service = BusTimetableService(tmp_path, _State())
    now = datetime.now(tz=london_tz())
    base = max(0, now.hour * 60 + now.minute - 30)
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO agencies VALUES('nx','National Express');
            INSERT INTO routes VALUES('r','nx','777','');
            INSERT INTO trips VALUES('to-stansted','r','daily','Digbeth, Birmingham - Stansted Airport','0');
            INSERT INTO trips VALUES('to-birmingham','r','daily','Digbeth, Birmingham - Stansted Airport','1');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('bham','','Birmingham Coach Station',52.47,-1.89);
            INSERT INTO stops VALUES('mid','','Coventry Pool Meadow',52.41,-1.51);
            INSERT INTO stops VALUES('stn','','Coach Station',51.89,0.26);
        """)
        def clock(m):
            return f"{m // 60:02d}:{m % 60:02d}:00"
        for trip, order in (("to-stansted", ("bham", "mid", "stn")), ("to-birmingham", ("stn", "mid", "bham"))):
            for n, stop in enumerate(order):
                minute = base + (n * 30 if trip == "to-birmingham" else 25 + n * 5)   # the wrong one is nearer in time
                con.execute("INSERT INTO stop_times VALUES(?,?,?,?,?)", (stop, trip, clock(minute), clock(minute), n + 1))
    coach = SimpleNamespace(lat=52.41, lon=-1.51, journey_ref="op-123", next_location=None, route="777",
                            origin="Stansted Airport Coach Station Bays 20 - 22", destination="Birmingham Coach Stn Digbeth")
    journey = service.journey_for_vehicle(coach)
    assert journey["trip_id"] == "to-birmingham"


def test_the_next_stop_comes_from_where_the_bus_is_not_the_clock():
    from app.bus_timetable import next_stop_from_position
    stops = [{"lat": 52.50 + i * 0.01, "lon": -1.40} for i in range(10)]
    # The clock says stop 6; the bus is just past stop 3 on the way to 4: running late.
    assert next_stop_from_position(stops, 52.532, -1.40, guess=6) == 4
    assert next_stop_from_position(stops, 52.530, -1.40, guess=6) == 3          # at stop 3
    assert next_stop_from_position(stops, 52.528, -1.40, guess=6) == 3          # short of it
    assert next_stop_from_position(stops, 52.10, -1.90, guess=6) is None        # off the route: the clock stays


def test_a_bus_far_from_a_route_is_not_given_that_route(tmp_path):
    """A Coventry "7" was shown Hinckley's route 7 timetable, 16 km away."""
    service = _service_with_route_4(tmp_path)
    far = SimpleNamespace(lat=52.30, lon=-1.19, journey_ref="op-9", next_location=None, route="4", destination="Leicester")
    assert service.journey_for_vehicle(far)["mode"] == "trip_not_in_cache"
    near = SimpleNamespace(lat=52.47, lon=-1.19, journey_ref="op-10", next_location=None, route="4", destination="Leicester")
    first = service.journey_for_vehicle(near)
    assert first["mode"] == "matched_timetable" and first["next_from_position"] is True
    assert ("east_midlands", "", "4", "op-10", datetime.now(tz=london_tz()).date().isoformat()) in service._matched_refs
