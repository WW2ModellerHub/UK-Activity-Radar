"""Bus journeys, and bus + train + walking together, from our own planner."""
import sqlite3
from datetime import datetime

from app.bus_timetable import BusTimetableService
from app.rail_planner import RailPlanner
from app.timeutils import london_tz
from app.transit_planner import TransitPlanner
from tests.test_rail_planner import TRAINS, _Store

WHEN = datetime(2026, 12, 1, 9, 50, tzinfo=london_tz())    # a Tuesday


class _State:
    def set_source(self, _source):
        pass


def _buses(tmp_path):
    service = BusTimetableService(tmp_path, _State())
    service.ensure_region = lambda region: None        # no downloads in tests
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE INDEX idx_stop_times_stop ON stop_times(stop_id);
            CREATE INDEX idx_stops_latlon ON stops(lat,lon);
            INSERT INTO agencies VALUES('a','Arriva Midlands');
            INSERT INTO routes VALUES('r7','a','7',''); INSERT INTO routes VALUES('r8','a','8',''); INSERT INTO routes VALUES('r9','a','9','');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('A','','Castle Street',52.5400,-1.3750);
            INSERT INTO stops VALUES('B','','Market Place',52.5450,-1.3600);
            INSERT INTO stops VALUES('C','','Market Place (opposite)',52.5458,-1.3612);
            INSERT INTO stops VALUES('D','','Station Road',52.5368,-1.3712);
            INSERT INTO stops VALUES('E','','Earl Shilton Square',52.5770,-1.3060);
            INSERT INTO trips VALUES('t7','r7','daily','Market Place','0');
            INSERT INTO trips VALUES('t8','r8','daily','Earl Shilton','0');
            INSERT INTO trips VALUES('t9','r9','daily','Railway Station','0');
            INSERT INTO stops VALUES('F','','Barwell Road',52.5650,-1.4050);
            INSERT INTO stop_times VALUES('A','t7','10:00:00','10:00:00',1); INSERT INTO stop_times VALUES('B','t7','10:08:00','10:08:00',2);
            INSERT INTO stop_times VALUES('C','t8','10:15:00','10:15:00',1); INSERT INTO stop_times VALUES('E','t8','10:40:00','10:40:00',2);
            INSERT INTO stop_times VALUES('F','t9','10:02:00','10:02:00',1); INSERT INTO stop_times VALUES('D','t9','10:12:00','10:12:00',2);
        """)
    return service


def test_a_bus_journey_changes_buses_with_a_walk_across_the_road(tmp_path):
    planner = TransitPlanner(None, _buses(tmp_path))
    result = planner.plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN, modes=frozenset({"bus"}))
    journey = result["journeys"][0]
    assert journey["type"] == "Bus" and journey["changes"] == 1
    rides = [leg for leg in journey["legs"] if leg["mode"] == "bus"]
    assert [(leg["route"], leg["from"], leg["to"]) for leg in rides] == [
        ("7", "Castle Street", "Market Place"), ("8", "Market Place (opposite)", "Earl Shilton Square")]
    walks = [leg for leg in journey["legs"] if leg["mode"] == "walk"]
    assert any(leg.get("from") == "Market Place" and leg["to"] == "Market Place (opposite)" for leg in walks)
    assert rides[0]["operator"] == "Arriva Midlands" and rides[1]["towards"] == "Earl Shilton"
    assert journey["arrives"].endswith("10:40:00+00:00")


def test_bus_to_the_station_then_the_train(tmp_path):
    rail = RailPlanner(_Store(tmp_path, TRAINS))
    planner = TransitPlanner(rail, _buses(tmp_path))
    result = planner.plan((52.5652, -1.4052), (52.4785, -1.8985), WHEN)      # 3.5 km out, to Birmingham New Street
    modes = [[leg["mode"] for leg in j["legs"]] for j in result["journeys"]]
    combined = next(j for j in result["journeys"] if j["type"] == "Bus + Train")
    rides = [leg for leg in combined["legs"] if leg["mode"] != "walk"]
    assert [(leg["mode"], leg.get("route") or leg.get("headcode")) for leg in rides] == [("bus", "9"), ("train", "1N10")]
    assert rides[0]["from"] == "Barwell Road" and rides[0]["to"] == "Station Road"
    assert rides[1]["from"] == "Hinckley" and rides[1]["to"] == "Birmingham New Street"
    assert any("walk" in m for m in modes)


def test_too_far_for_buses_alone_says_so(tmp_path):
    planner = TransitPlanner(None, _buses(tmp_path))
    result = planner.plan((52.54, -1.37), (51.50, -0.12), WHEN, modes=frozenset({"bus"}))
    assert result["journeys"] == [] and "Bus + train" in result["message"]



def test_a_region_still_loading_is_a_note_naming_it_not_the_headline(tmp_path):
    rail = RailPlanner(_Store(tmp_path, TRAINS))
    planner = TransitPlanner(rail, _buses(tmp_path))
    result = planner.plan((52.5652, -1.4052), (52.4785, -1.8985), WHEN)      # the Birmingham end is in West Midlands
    assert result["journeys"] and result["message"] is None
    assert "West Midlands" in result["note"] and "still loading" in result["note"]


def test_a_stop_board_leaves_out_buses_ending_there_and_cleans_destinations(tmp_path, monkeypatch):
    import app.bus_timetable as bus_timetable
    from app.bus_timetable import clean_headsign
    from tests.noon import pin_noon
    assert clean_headsign("SN St Margaret's Bus Station") == "St Margaret's Bus Station"
    assert clean_headsign("Leicester") == "Leicester" and clean_headsign("X84 Lutterworth") == "Lutterworth"
    service = _buses(tmp_path)
    now = pin_noon(monkeypatch, bus_timetable)      # buses 10-25 minutes away stay in today's timetable
    soon = now.hour * 60 + now.minute + 10
    clock = f"{soon // 60 % 24:02d}:{soon % 60:02d}:00"
    later = soon + 15
    end = f"{later // 60 % 24:02d}:{later % 60:02d}:00"
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript(f"""
            INSERT INTO trips VALUES('ends','r7','daily','Market Place','0');
            INSERT INTO stop_times VALUES('A','ends','{clock}','{clock}',1); INSERT INTO stop_times VALUES('B','ends','{end}','{end}',2);
            INSERT INTO trips VALUES('goes','r8','daily','SN Earl Shilton','0');
            INSERT INTO stop_times VALUES('B','goes','{clock}','{clock}',1); INSERT INTO stop_times VALUES('E','goes','{end}','{end}',2);
        """)
    board = service.board_for_stop({"name": "Market Place", "atco_code": "B", "lat": 52.545, "lon": -1.36})
    trips = [(row["trip_id"], row["destination"]) for row in board["rows"]]
    assert ("goes", "Earl Shilton") in trips
    assert not any(trip == "ends" for trip, _ in trips)          # it finishes here



def test_a_destination_beyond_the_last_stop_is_still_reached_by_bus_and_a_walk(tmp_path):
    """Coventry: the 148 finishes about 1.5 km from where "Coventry" is put on the map."""
    planner = TransitPlanner(None, _buses(tmp_path))
    result = planner.plan((52.5402, -1.3752), (52.5770, -1.2840), WHEN, modes=frozenset({"bus"}))   # 1.5 km past Earl Shilton Square
    journey = result["journeys"][0]
    assert [leg["mode"] for leg in journey["legs"]][-1] == "walk"
    assert [leg.get("route") for leg in journey["legs"] if leg["mode"] == "bus"][-1] == "8"



def test_more_changes_for_little_gain_are_dropped_and_repeats_fold_into_also_at():
    from app.journey_options import tidy

    def j(dep, arr, changes, routes):
        legs = [{"mode": "bus", "route": r, "from": f"S{i}", "to": f"S{i + 1}"} for i, r in enumerate(routes)]
        return {"type": "Bus", "changes": changes, "departs": f"2026-12-01T{dep}:00+00:00", "arrives": f"2026-12-01T{arr}:00+00:00", "legs": legs}
    direct = j("09:01", "10:28", 0, ["148"])
    messy = j("09:16", "10:58", 2, ["148", "158", "148"])          # leaves 15 min later, two changes, arrives later
    later_direct = j("10:01", "11:28", 0, ["148"])
    kept = tidy([messy, later_direct, direct], 4)
    assert kept == [direct] and [t[11:16] for t in direct["also_at"]] == ["10:01"]


def test_a_bus_network_read_is_reused_for_the_next_search(tmp_path):
    from app import transit_planner
    transit_planner._NETWORKS.clear()
    buses = _buses(tmp_path)
    planner = TransitPlanner(None, buses)
    reads = []
    original = planner._read_bus_network
    planner._read_bus_network = lambda *a, **k: reads.append(a) or original(*a, **k)
    first = planner.plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN, modes=frozenset({"bus"}))
    again = planner.plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN.replace(minute=55), modes=frozenset({"bus"}))
    assert len(reads) == 1                                   # five minutes later, the same window: read once
    assert first["journeys"][0]["arrives"] == again["journeys"][0]["arrives"]
    assert first["took_ms"]["scans"] >= 1


def test_a_last_stop_with_only_an_arrival_time_is_still_reached(tmp_path):
    from app import transit_planner
    transit_planner._NETWORKS.clear()
    buses = _buses(tmp_path)
    with sqlite3.connect(buses._db("east_midlands")) as con:
        con.execute("UPDATE stop_times SET departure_time='' WHERE trip_id='t8' AND stop_id='E'")
    result = TransitPlanner(None, buses).plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN, modes=frozenset({"bus"}))
    assert result["journeys"][0]["arrives"].endswith("10:40:00+00:00")


def test_bus_reads_start_from_the_areas_stops_not_every_stop_time(tmp_path):
    """The query plan must walk the (stop, departure) index, never scan stop_times."""
    import re
    from app import transit_planner
    source = open(transit_planner.__file__, encoding="utf-8").read()
    query = re.search(r'rows = con\.execute\(\s*"""(.*?)"""', source, re.S).group(1)
    buses = _buses(tmp_path)
    with sqlite3.connect(buses._db("east_midlands")) as con:
        con.execute("CREATE INDEX idx_stop_times_window ON stop_times(stop_id, departure_time, arrival_time, trip_id, stop_sequence)")
        con.execute("CREATE TEMP TABLE plan_stops(stop_id TEXT PRIMARY KEY)")
        con.execute("CREATE TEMP TABLE plan_services(service_id TEXT PRIMARY KEY)")
        plan = [row[3] for row in con.execute("EXPLAIN QUERY PLAN " + query, ("09:00:00", "12:00:00") * 2)]
    assert not any(step.startswith("SCAN st") for step in plan), plan
    # From the index alone: no stop time row read from disk.
    assert any("COVERING INDEX idx_stop_times_window" in step for step in plan), plan


def test_a_longer_bus_journey_changes_in_a_town_off_the_straight_line(tmp_path):
    # Hinckley to Birmingham by bus goes round by Coventry, well south of the
    # line between them, and takes over three hours: both were cut off before.
    service = BusTimetableService(tmp_path, _State())
    service.ensure_region = lambda region: None
    with sqlite3.connect(service._db("east_midlands")) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE INDEX idx_stop_times_stop ON stop_times(stop_id);
            INSERT INTO agencies VALUES('a','Buses');
            INSERT INTO routes VALUES('r158','a','158',''); INSERT INTO routes VALUES('rX1','a','X1','');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('H','','Hinckley Bus Station',52.5390,-1.3730);
            INSERT INTO stops VALUES('C','','Pool Meadow',52.4100,-1.5070);
            INSERT INTO stops VALUES('B','','Bullring',52.4780,-1.8930);
            INSERT INTO trips VALUES('t158','r158','daily','Coventry','0');
            INSERT INTO trips VALUES('tX1','rX1','daily','Birmingham','0');
            INSERT INTO stop_times VALUES('H','t158','10:00:00','10:00:00',1); INSERT INTO stop_times VALUES('C','t158','11:20:00','11:20:00',2);
            INSERT INTO stop_times VALUES('C','tX1','11:45:00','11:45:00',1); INSERT INTO stop_times VALUES('B','tX1','13:20:00','13:20:00',2);
        """)
    result = TransitPlanner(None, service).plan((52.5389, -1.3727), (52.4797, -1.9026), WHEN, modes=frozenset({"bus"}))
    rides = [leg["route"] for leg in result["journeys"][0]["legs"] if leg["mode"] == "bus"]
    assert rides == ["158", "X1"]


def test_longer_journeys_read_enough_hours_of_buses():
    from app.transit_planner import WINDOW_HOURS, bus_window_hours
    assert bus_window_hours(10) == WINDOW_HOURS
    assert bus_window_hours(37) >= 3.9         # Hinckley to Birmingham: over three hours by bus
    assert bus_window_hours(60) <= WINDOW_HOURS


def test_the_planner_table_gives_the_same_journeys_as_the_stop_times(tmp_path):
    # The planner reads its own table (map square, then time) when a region
    # has one: the same buses, found with far fewer reads from disk.
    from app.bus_timetable import build_plan_tables
    service = _buses(tmp_path)
    before = TransitPlanner(None, service).plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN, modes=frozenset({"bus"}))
    with sqlite3.connect(service._db("east_midlands")) as con:
        build_plan_tables(con)
        assert con.execute("SELECT COUNT(*) FROM plan_calls").fetchone()[0] == 6
    from app import transit_planner
    transit_planner._NETWORKS.clear()
    after = TransitPlanner(None, service).plan((52.5402, -1.3752), (52.5772, -1.3062), WHEN, modes=frozenset({"bus"}))
    legs = lambda result: [(leg["route"], leg["from"], leg["to"], leg.get("departs"), leg.get("arrives"))
                           for leg in result["journeys"][0]["legs"] if leg["mode"] == "bus"]
    assert legs(after) == legs(before) and len(legs(after)) == 2


def test_map_squares_cover_the_whole_area():
    from app.bus_timetable import plan_cell, plan_cells
    cells = set(plan_cells(52.39, 52.63, -2.04, -1.23))
    for lat in (52.39, 52.5, 52.629):
        for lon in (-2.04, -1.6, -1.231):
            assert plan_cell(lat, lon) in cells


def test_a_region_with_no_room_to_fetch_is_left_out_not_loading_for_ever(tmp_path):
    # The server had no disk space for the West Midlands: journeys are
    # planned without those buses, with no "still loading" note, so journey
    # pages are built instead of answering 503 for ever.
    rail = RailPlanner(_Store(tmp_path, TRAINS))
    buses = _buses(tmp_path)
    buses.no_room = lambda region: region == "west_midlands"
    result = TransitPlanner(rail, buses).plan((52.5652, -1.4052), (52.4785, -1.8985), WHEN)
    assert result["journeys"] and result["note"] is None
