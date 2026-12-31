import os
import sqlite3
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.bus_timetable import BODS_CACHE_MAX_AGE_SECONDS, BusTimetableService
from app.timeutils import london_tz


class _State:
    def set_source(self, _source):
        pass


def _ready_region(service: BusTimetableService, region: str) -> None:
    path = service._db(region)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE stop_times(stop_id TEXT)")
        connection.execute("INSERT INTO stop_times VALUES('stop-1')")


def test_regional_bus_timetable_cache_expires_without_becoming_unusable(tmp_path):
    service = BusTimetableService(tmp_path, _State())
    _ready_region(service, "london")
    path = service._db("london")

    assert service.ready("london") is True
    assert service.needs_refresh("london") is False

    stale = time.time() - BODS_CACHE_MAX_AGE_SECONDS - 60
    os.utime(path, (stale, stale))

    assert service.ready("london") is True
    assert service.needs_refresh("london") is True


def test_live_vehicle_trip_is_joined_to_official_stop_sequence(tmp_path):
    service = BusTimetableService(tmp_path, _State())
    path = service._db("london")
    now = datetime.now(tz=london_tz())
    minutes = now.hour * 60 + now.minute + 10
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT,shape_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE TABLE shapes(shape_id TEXT,lat REAL,lon REAL,sequence INTEGER);
            INSERT INTO agencies VALUES('agency','Example Buses');
            INSERT INTO routes VALUES('route','agency','7','Town - Centre');
            INSERT INTO trips VALUES('trip-7','route','daily','City Centre','0','shape-7');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('stop-a','A','Market Street',51.50,-0.10);
            INSERT INTO stops VALUES('stop-b','B','Central Station',51.51,-0.11);
            INSERT INTO shapes VALUES('shape-7',51.50,-0.10,1);
            INSERT INTO shapes VALUES('shape-7',51.505,-0.102,2);
            INSERT INTO shapes VALUES('shape-7',51.51,-0.11,3);
        """)
        first, second = divmod(minutes, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-a','trip-7',?,?,1)", (f"{first:02d}:{second:02d}:00", f"{first:02d}:{second:02d}:00"))
        first, second = divmod(minutes + 8, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-b','trip-7',?,?,2)", (f"{first:02d}:{second:02d}:00", f"{first:02d}:{second:02d}:00"))
    vehicle = SimpleNamespace(lat=51.50, lon=-0.10, journey_ref="trip-7", next_location="stop-a")

    result = service.journey_for_vehicle(vehicle)

    assert result["mode"] == "matched_timetable"
    assert result["route"] == "7"
    assert result["operator"] == "Example Buses"
    assert result["next_stop_id"] == "stop-a"
    assert result["stops"][0]["state"] == "next"
    assert result["shape"] == [[51.5, -0.1], [51.505, -0.102], [51.51, -0.11]]
    assert result["shape_source"] == "BODS GTFS shapes.txt"


def test_live_vehicle_with_operator_journey_ref_matches_official_route_time_and_position(tmp_path):
    service = BusTimetableService(tmp_path, _State())
    path = service._db("london")
    now = datetime.now(tz=london_tz())
    minutes = now.hour * 60 + now.minute + 4
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO agencies VALUES('agency','Example Buses');
            INSERT INTO routes VALUES('route','agency','30','City - Wollaton');
            INSERT INTO trips VALUES('gtfs-hash','route','daily','Wollaton Vale','0');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('stop-a','A','Market Street',51.50,-0.10);
            INSERT INTO stops VALUES('stop-b','B','Wollaton Vale',51.51,-0.11);
        """)
        hour, minute = divmod(minutes, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-a','gtfs-hash',?,?,1)", (f"{hour:02d}:{minute:02d}:00", f"{hour:02d}:{minute:02d}:00"))
        hour, minute = divmod(minutes + 8, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-b','gtfs-hash',?,?,2)", (f"{hour:02d}:{minute:02d}:00", f"{hour:02d}:{minute:02d}:00"))
    vehicle = SimpleNamespace(
        lat=51.50, lon=-0.10, route="30", destination="Wollaton Vale",
        journey_ref="operator-reference-that-is-not-the-gtfs-id", next_location=None,
    )

    result = service.journey_for_vehicle(vehicle)

    assert result["mode"] == "matched_timetable"
    assert result["match_method"] == "route_time_position"
    assert result["trip_id"] == "gtfs-hash"
    assert result["next_stop_id"] == "stop-a"


def test_a_route_with_no_journeys_today_says_the_operator_has_published_none(tmp_path):
    """Arriva Midlands' Hinckley routes had no times on 19 December 2026 (one
    timetable ended, the next began on the 26th): the panel said "not linked
    to a timetabled journey yet", as if the fault were ours."""
    service = BusTimetableService(tmp_path, _State())
    path = service._db("london")
    now = datetime.now(tz=london_tz())
    minutes = now.hour * 60 + now.minute + 4
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO agencies VALUES('agency','Arriva Midlands');
            INSERT INTO routes VALUES('route','agency','158','Hinckley - Leicester');
            INSERT INTO trips VALUES('next-year','route','from-2099','St Margaret''s Bus Station','0');
            INSERT INTO calendar VALUES('from-2099',1,1,1,1,1,1,1,'20990101','20991231');
            INSERT INTO stops VALUES('stop-a','A','Bus Station',51.50,-0.10);
            INSERT INTO stops VALUES('stop-b','B','St Margaret''s Bus Station',51.51,-0.11);
        """)
        hour, minute = divmod(minutes, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-a','next-year',?,?,1)", (f"{hour:02d}:{minute:02d}:00", f"{hour:02d}:{minute:02d}:00"))
        hour, minute = divmod(minutes + 8, 60)
        connection.execute("INSERT INTO stop_times VALUES('stop-b','next-year',?,?,2)", (f"{hour:02d}:{minute:02d}:00", f"{hour:02d}:{minute:02d}:00"))
        # Yesterday's journeys (the last day of the old timetable) are no journeys today.
        yesterday = (now - timedelta(days=1)).strftime("%Y%m%d")
        connection.execute("INSERT INTO calendar VALUES('yesterday',1,1,1,1,1,1,1,?,?)", (yesterday, yesterday))
        connection.execute("INSERT INTO trips VALUES('last-day','route','yesterday','St Margaret''s Bus Station','0')")
        connection.execute("INSERT INTO stop_times VALUES('stop-a','last-day',?,?,1)", (f"{hour:02d}:{minute:02d}:00", f"{hour:02d}:{minute:02d}:00"))
    vehicle = SimpleNamespace(lat=51.50, lon=-0.10, route="158", destination="National Dairies", journey_ref="3045", next_location=None)

    result = service.journey_for_vehicle(vehicle)

    assert result["mode"] == "no_timetable_today"
    assert result["route"] == "158" and result["operator"] == "Arriva Midlands"
    assert result["note"] == "Arriva Midlands has not published times for route 158 today, so its stops cannot be shown."
    assert result["stops"] == []
    # A route not in the timetable here at all is still "not found", not a gap.
    other = service.journey_for_vehicle(SimpleNamespace(lat=51.50, lon=-0.10, route="99", destination="", journey_ref="1", next_location=None))
    assert other["mode"] == "trip_not_in_cache"
    assert other["searched"] == {"stops_near": 2, "route_ids": 0, "journeys_near": False, "running_today": 0}
    assert set(service.ages_hours()) == {"london"} and service.ages_hours()["london"] < 1


def test_a_busy_route_still_finds_the_journey_running_now(tmp_path):
    """Hundreds of the route's journeys near the bus on other days' timetables
    filled the 240 looked at before today's were picked out, so a bus on a
    busy route could find none of those running now."""
    service = BusTimetableService(tmp_path, _State())
    path = service._db("london")
    now = datetime.now(tz=london_tz())
    at = lambda minutes: "%02d:%02d:00" % divmod(minutes, 60)
    minutes = now.hour * 60 + now.minute + 4
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT);
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            INSERT INTO agencies VALUES('agency','Arriva Midlands');
            INSERT INTO routes VALUES('route','agency','158','Hinckley - Leicester');
            INSERT INTO calendar VALUES('from-2099',1,1,1,1,1,1,1,'20990101','20991231');
            INSERT INTO calendar VALUES('daily',1,1,1,1,1,1,1,'20200101','20991231');
            INSERT INTO stops VALUES('stop-a','A','Bus Station',51.50,-0.10);
            INSERT INTO stops VALUES('stop-b','B','St Margaret''s Bus Station',51.51,-0.11);
        """)
        for n in range(300):
            connection.execute("INSERT INTO trips VALUES(?,'route','from-2099','St Margaret''s Bus Station','0')", (f"later-{n:03d}",))
            connection.execute("INSERT INTO stop_times VALUES('stop-a',?,?,?,1)", (f"later-{n:03d}", at(minutes), at(minutes)))
            connection.execute("INSERT INTO stop_times VALUES('stop-b',?,?,?,2)", (f"later-{n:03d}", at(minutes + 8), at(minutes + 8)))
        connection.execute("INSERT INTO trips VALUES('now','route','daily','St Margaret''s Bus Station','0')")
        connection.execute("INSERT INTO stop_times VALUES('stop-a','now',?,?,1)", (at(minutes), at(minutes)))
        connection.execute("INSERT INTO stop_times VALUES('stop-b','now',?,?,2)", (at(minutes + 8), at(minutes + 8)))
    vehicle = SimpleNamespace(lat=51.50, lon=-0.10, route="158", destination="St Margaret's Bus Station",
                              journey_ref="3045", next_location=None)

    result = service.journey_for_vehicle(vehicle)

    assert result["mode"] == "matched_timetable", result
    assert [stop["name"] for stop in result["stops"]][-1] == "St Margaret's Bus Station"


def test_a_timetable_from_before_this_morning_is_refreshed_once_a_day(tmp_path, monkeypatch):
    """BODS makes each region's timetable every morning: one built yesterday
    evening is due once this morning's is out, not a day and a half later."""
    import app.bus_timetable as bt
    service = BusTimetableService(tmp_path, _State())
    _ready_region(service, "east_midlands")
    path = service._db("east_midlands")
    monkeypatch.setattr(bt, "BODS_DAILY_READY", (0, 0))       # out at midnight, for the test
    midnight = datetime.now(tz=london_tz()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    os.utime(path, (midnight - 60, midnight - 60))           # last night: yesterday's files
    assert service.needs_refresh("east_midlands") is True
    os.utime(path, (midnight + 1, midnight + 1))             # since this morning's
    assert service.needs_refresh("east_midlands") is False


def test_refreshes_wait_their_turn_while_another_region_builds(tmp_path, monkeypatch):
    service = BusTimetableService(tmp_path, _State())
    _ready_region(service, "east_midlands")
    stale = time.time() - BODS_CACHE_MAX_AGE_SECONDS - 60
    os.utime(service._db("east_midlands"), (stale, stale))
    started = []
    monkeypatch.setattr(service, "_build_region", lambda region: started.append(region))
    service._building.add("london")

    service.ensure_region("east_midlands")
    assert started == [] and service.build_status() == {"london": "building"}

    service._building.discard("london")
    service.ensure_region("east_midlands")
    for _ in range(50):
        if started:
            break
        time.sleep(0.01)
    assert started == ["east_midlands"]


def test_planner_index_replaces_the_old_stop_index_and_compacts(tmp_path):
    import sqlite3
    from app.bus_timetable import BusTimetableService

    class _State:
        def set_source(self, _):
            pass
    service = BusTimetableService(tmp_path, _State())
    with sqlite3.connect(service._db("west_midlands")) as con:
        con.executescript("""
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT,shape_id TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE INDEX idx_stop_times_stop ON stop_times(stop_id);
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
        """)
        con.executemany("INSERT INTO stop_times VALUES(?,?,?,?,?)",
                        [(f"s{i % 500}", f"t{i}", "10:00:00", "10:00:00", 1) for i in range(20000)])
    before = service._db("west_midlands").stat().st_size
    service._ensure_query_indexes("west_midlands")
    with sqlite3.connect(service._db("west_midlands")) as con:
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        plan = " ".join(row[3] for row in con.execute("EXPLAIN QUERY PLAN SELECT trip_id FROM stop_times WHERE stop_id='s1'"))
    assert "idx_stop_times_window" in names and "idx_stop_times_stop" not in names
    assert "idx_stop_times_window" in plan                    # "calls at this stop" look-ups use the new index
    assert service.index_status()["west_midlands"] is True
    assert service._db("west_midlands").stat().st_size > 0 and before > 0


def test_an_old_format_region_is_downloaded_again_with_its_old_file_deleted_first(tmp_path):
    # Shapes a row per point leave over a gigabyte to reclaim, which needs as
    # much room again to sort or copy: a fresh build is compact instead.
    service = BusTimetableService(tmp_path, _State())
    with sqlite3.connect(service._db("west_midlands")) as con:
        con.executescript("""
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE TABLE shapes(shape_id TEXT,lat REAL,lon REAL,sequence INTEGER);
        """)
    seen = []

    def build(region):
        seen.append((region, service._db(region).exists()))
        with sqlite3.connect(service._db(region)) as con:
            con.execute("CREATE TABLE shape_lines(shape_id TEXT PRIMARY KEY,points BLOB) WITHOUT ROWID")
        service._building.discard(region)
    service._build_region = build
    service._ensure_query_indexes("west_midlands")
    assert seen == [("west_midlands", False)]           # deleted before the new one is built
    assert service._needs_rebuild("west_midlands") is False
    service._ensure_query_indexes("west_midlands")      # now current: not built again
    assert len(seen) == 1


def test_sorting_and_compacting_use_the_folder_with_most_room(tmp_path, monkeypatch):
    import shutil as real_shutil
    service = BusTimetableService(tmp_path, _State())
    roomy = str(service.data_dir / ".sqlite-tmp")
    monkeypatch.setattr("app.bus_timetable.shutil.disk_usage",
                        lambda folder: real_shutil._ntuple_diskusage(10, 0, 9 if str(folder) == roomy else 1))
    assert str(service.scratch_dir()) == roomy


def test_a_downloaded_timetable_stores_shapes_packed_in_sequence_order(tmp_path):
    import zipfile
    from app.bus_timetable import _unpack_shape
    files = {
        "agency.txt": "agency_id,agency_name\na,Buses\n",
        "stops.txt": "stop_id,stop_code,stop_name,stop_lat,stop_lon\nS1,,One,52.1,-1.7\nS2,,Two,52.3,-1.9\n",
        "routes.txt": "route_id,agency_id,route_short_name,route_long_name\nr,a,7,\n",
        "trips.txt": "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id\nr,d,t,Town,0,s1\n",
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nd,1,1,1,1,1,1,1,20200101,20991231\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt,10:00:00,10:00:00,S1,1\nt,10:10:00,10:10:00,S2,2\n",
        "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\ns1,52.3,-1.9,3\ns1,52.2,-1.8,2\ns1,52.1,-1.7,1\n",
    }
    zip_path = tmp_path / "gtfs.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    service = BusTimetableService(tmp_path, _State())
    service._index_zip("west_midlands", zip_path)
    with sqlite3.connect(service._db("west_midlands")) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        points = con.execute("SELECT points FROM shape_lines WHERE shape_id='s1'").fetchone()[0]
    assert "shapes" not in tables
    assert _unpack_shape(points) == [[52.1, -1.7], [52.2, -1.8], [52.3, -1.9]]
    with sqlite3.connect(service._db("west_midlands")) as con:
        calls = con.execute("SELECT at, arr, seq FROM plan_calls ORDER BY seq").fetchall()
    assert calls == [(600, 600, 1), (610, 610, 2)]              # 10:00 and 10:10 as minutes after midnight
    assert service.index_status()["west_midlands"] is True
    # Built straight into the slim layout: stop calls kept in trip order, no
    # separate trip index, the shape compressed, no scratch file left behind.
    from app.bus_timetable import SHAPE_MAGIC, is_slim
    with sqlite3.connect(service._db("west_midlands")) as con:
        assert is_slim(con)
        indexes = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='stop_times'")}
        assert indexes == {"idx_stop_times_window"}
        assert con.execute("SELECT stop_id FROM stop_times WHERE trip_id='t' ORDER BY stop_sequence").fetchall() == [("S1",), ("S2",)]
    assert points[:4] == SHAPE_MAGIC
    assert not list(service.scratch_dir().glob("*.load.sqlite"))


def test_shapes_compress_and_the_older_plain_packing_still_reads():
    import struct
    from app.bus_timetable import _pack_shape, _unpack_shape
    points = [(i, 52.0 + i / 1000, -1.5 - i / 2000) for i in range(500)]
    packed = _pack_shape(points)
    assert _unpack_shape(packed) == [[round(lat, 5), round(lon, 5)] for _, lat, lon in points]
    plain = struct.pack("<4i", 5210000, -170000, 5220000, -180000)
    assert len(packed) < 500 * 8 / 3 and _unpack_shape(plain) == [[52.1, -1.7], [52.2, -1.8]]


def test_a_first_layout_region_is_made_slim_in_place_with_every_call_kept(tmp_path):
    # The server's regions were built in the first layout (26 GB on a 30 GB
    # disk). Converted at start-up: about a third smaller, same answers.
    import struct
    from app.bus_timetable import SHAPE_MAGIC, _unpack_shape, is_slim
    service = BusTimetableService(tmp_path, _State())
    db = service._db("wales")
    with sqlite3.connect(db) as con:
        con.executescript("""
            CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
            CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT,shape_id TEXT);
            CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
            CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
            CREATE TABLE shape_lines(shape_id TEXT PRIMARY KEY,points BLOB) WITHOUT ROWID;
            CREATE INDEX idx_stop_times_window ON stop_times(stop_id, departure_time, arrival_time, trip_id, stop_sequence);
            CREATE INDEX idx_stop_times_trip ON stop_times(trip_id);
        """)
        con.executemany("INSERT INTO stops VALUES(?,?,?,?,?)", [("S1", "", "One", 52.1, -3.1), ("S2", "", "Two", 52.2, -3.2)])
        con.executemany("INSERT INTO trips VALUES(?,?,?,?,?,?)", [("t1", "r", "d", "Town", "0", "s1"), ("t2", "r", "d", "Town", "0", None)])
        con.executemany("INSERT INTO stop_times VALUES(?,?,?,?,?)",
                        [("S2", "t2", "11:10:00", "11:10:00", 2), ("S1", "t1", "10:00:00", "10:00:00", 1),
                         ("S2", "t1", "10:10:00", "10:11:00", 2), ("S1", "t2", "11:00:00", "11:00:00", 1)])
        con.execute("INSERT INTO shape_lines VALUES('s1', ?)", (struct.pack("<4i", 5210000, -310000, 5220000, -320000),))
    service._ensure_query_indexes("wales")
    assert service._index_errors == {}
    with sqlite3.connect(db) as con:
        assert is_slim(con)
        assert con.execute("SELECT * FROM stop_times ORDER BY trip_id, stop_sequence").fetchall() == [
            ("S1", "t1", "10:00:00", "10:00:00", 1), ("S2", "t1", "10:10:00", "10:11:00", 2),
            ("S1", "t2", "11:00:00", "11:00:00", 1), ("S2", "t2", "11:10:00", "11:10:00", 2)]
        indexes = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='stop_times'")}
        assert indexes == {"idx_stop_times_window"}
        blob = con.execute("SELECT points FROM shape_lines").fetchone()[0]
        assert blob[:4] == SHAPE_MAGIC and _unpack_shape(blob) == [[52.1, -3.1], [52.2, -3.2]]
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='plan_calls'").fetchone()
    assert not list(service.scratch_dir().glob("*.slim.sqlite"))


def test_a_region_is_not_fetched_without_disk_space_for_it(tmp_path, monkeypatch):
    # Each attempt filled the server's disk to its last few MB then failed.
    import app.bus_timetable as bt
    service = BusTimetableService(tmp_path, SimpleNamespace(set_source=lambda _s: None))
    started = []
    monkeypatch.setattr(service, "_build_region", lambda region: started.append(region))
    monkeypatch.setattr(bt.shutil, "disk_usage", lambda _p: SimpleNamespace(free=400_000_000))
    service.ensure_region("south_east")
    time.sleep(0.05)
    assert started == [] and service.no_room("south_east")
    assert "not enough disk space" in service._progress["south_east"]
    monkeypatch.setattr(bt.shutil, "disk_usage", lambda _p: SimpleNamespace(free=40_000_000_000))
    monkeypatch.setattr(bt, "NO_ROOM_RECHECK_SECONDS", 0)
    service.ensure_region("south_east")
    time.sleep(0.05)
    assert started == ["south_east"] and not service.no_room("south_east")


def test_a_big_region_is_not_rebuilt_without_room_for_a_second_copy(tmp_path, monkeypatch):
    # Scotland (3.4 GB) came due each morning with 3.2 GB free: the build
    # filled the disk, failed "database or disk is full", and started again.
    import app.bus_timetable as bt
    service = BusTimetableService(tmp_path, SimpleNamespace(set_source=lambda _s: None))
    _ready_region(service, "scotland")
    stale = time.time() - BODS_CACHE_MAX_AGE_SECONDS - 60
    os.utime(service._db("scotland"), (stale, stale))
    monkeypatch.setattr(bt, "BUILD_FREE_BYTES", 1_000)
    monkeypatch.setattr(bt, "REBUILD_MARGIN_BYTES", 1_000)
    size = service._db("scotland").stat().st_size
    started = []
    monkeypatch.setattr(service, "_build_region", lambda region: started.append(region))
    monkeypatch.setattr(bt.shutil, "disk_usage", lambda _p: SimpleNamespace(free=size + 1_000))   # room for the old copy, not a new one beside it
    service.ensure_region("scotland")
    time.sleep(0.05)
    assert started == [] and service.no_room("scotland") and service.ready("scotland")          # the old copy still serves
    assert "cannot be refreshed on this server" in service.build_status()["scotland"]
    monkeypatch.setattr(bt.shutil, "disk_usage", lambda _p: SimpleNamespace(free=3 * size))
    monkeypatch.setattr(bt, "NO_ROOM_RECHECK_SECONDS", 0)
    service.ensure_region("scotland")
    for _ in range(50):
        if started:
            break
        time.sleep(0.01)
    assert started == ["scotland"]


def test_downloads_cut_short_by_a_restart_are_cleared_at_start(tmp_path):
    folder = tmp_path / "bus_timetables"
    folder.mkdir()
    (folder / "south_east.download.zip").write_bytes(b"x")
    (folder / "south_east.building.sqlite").write_bytes(b"x")
    (folder / ".sqlite-tmp").mkdir()
    (folder / ".sqlite-tmp" / "london.load.sqlite").write_bytes(b"x")
    (folder / "wales.sqlite").write_bytes(b"x")
    BusTimetableService(tmp_path, SimpleNamespace(set_source=lambda _s: None))
    assert sorted(p.name for p in folder.rglob("*") if p.is_file()) == ["wales.sqlite"]


def test_every_missing_region_is_fetched_one_after_another(tmp_path, monkeypatch):
    # Only regions someone had looked at were ever fetched: four of eleven.
    import app.bus_timetable as bt
    service = BusTimetableService(tmp_path, SimpleNamespace(set_source=lambda _s: None))
    _ready_region(service, "wales")
    built = []

    def build(region):
        built.append(region)
        _ready_region(service, region)
        with service._lock:
            service._building.discard(region)
    monkeypatch.setattr(service, "_build_region", build)
    monkeypatch.setattr(service, "_ensure_query_indexes", lambda region: None)
    free = iter([40e9] * 4 + [1e9] * 20)
    monkeypatch.setattr(bt.shutil, "disk_usage", lambda _p: SimpleNamespace(free=next(free)))
    fetched = service.fetch_missing_regions()
    assert built == fetched == ["north_east", "east_anglia", "east_midlands", "north_west"]   # smallest first, wales already here
    assert service.no_room("london") and not service.ready("london")                      # out of room: skipped, not tried


def test_only_one_region_is_indexed_at_a_time(tmp_path, monkeypatch):
    # Three regions indexing at once took the server past its memory.
    import threading
    service = BusTimetableService(tmp_path, SimpleNamespace(set_source=lambda _s: None))
    running, most = [0], [0]
    gate = threading.Lock()

    def index(region, zip_path, tmp_db=None):
        with gate:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        with gate:
            running[0] -= 1
        return 0

    class Response:
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def raise_for_status(self): pass
        def iter_content(self, _n): yield b"zip"
    monkeypatch.setattr(service, "_index_zip", index)
    monkeypatch.setattr(service._session, "get", lambda *a, **k: Response())
    threads = [threading.Thread(target=service._build_region, args=(region,)) for region in ("wales", "london", "scotland")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most[0] == 1


def test_bank_holidays_with_weekend_substitutes():
    from datetime import date
    from app.bus_timetable import uk_bank_holidays
    england = uk_bank_holidays(2026)
    assert {date(2026, 4, 3), date(2026, 4, 6), date(2026, 8, 31), date(2026, 12, 28)} <= england   # Boxing Day Sat → Mon
    assert date(2026, 12, 1) not in england
    assert date(2026, 11, 30) in uk_bank_holidays(2026, scotland=True)
    assert {date(2027, 12, 27), date(2027, 12, 28)} <= uk_bank_holidays(2027)                       # both on a weekend


def test_a_day_most_services_are_wrongly_marked_off_is_ignored_but_christmas_is_not(tmp_path):
    # 1 December 2026: the feed marked every 148 and 158 off (an old St
    # Andrew's substitute day) while they ran. Christmas Day is genuinely off.
    from datetime import date
    from app.bus_timetable import _service_ids
    db = tmp_path / "east_midlands.sqlite"
    with sqlite3.connect(db) as con:
        con.executescript("""
            CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
            CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);""")
        con.executemany("INSERT INTO calendar VALUES(?,1,1,1,1,1,0,0,'20261101','20270101')", [(f"s{i}",) for i in range(40)])
        con.executemany("INSERT INTO calendar_dates VALUES(?,?,2)",
                        [(f"s{i}", "20261201") for i in range(30)] + [(f"s{i}", "20261225") for i in range(30)]
                        + [("s0", "20261203")])                                    # one real change on another day
    with sqlite3.connect(db) as con:
        assert len(_service_ids(con, date(2026, 12, 1))) == 40          # 75% off on an ordinary Tuesday: ignored
        assert len(_service_ids(con, date(2026, 12, 25))) == 10         # Christmas: as published
        assert "s0" not in _service_ids(con, date(2026, 12, 3))         # a single change is kept
