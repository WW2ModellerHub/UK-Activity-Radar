"""Booked buses through an area, for the buses-like-ants timetable Short."""
import sqlite3
from datetime import date, datetime

import pytest

from app import bus_timetable_window as btw
from app.bus_timetable import _pack_shape, build_plan_tables
from app.timeutils import london_tz

DAY = date(2026, 12, 18)    # a Friday


def _timetable() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE stops(stop_id TEXT PRIMARY KEY,stop_code TEXT,name TEXT,lat REAL,lon REAL);
        CREATE TABLE routes(route_id TEXT PRIMARY KEY,agency_id TEXT,short_name TEXT,long_name TEXT);
        CREATE TABLE trips(trip_id TEXT PRIMARY KEY,route_id TEXT,service_id TEXT,headsign TEXT,direction_id TEXT,shape_id TEXT);
        CREATE TABLE calendar(service_id TEXT PRIMARY KEY,monday INTEGER,tuesday INTEGER,wednesday INTEGER,thursday INTEGER,friday INTEGER,saturday INTEGER,sunday INTEGER,start_date TEXT,end_date TEXT);
        CREATE TABLE calendar_dates(service_id TEXT,date TEXT,exception_type INTEGER);
        CREATE TABLE stop_times(stop_id TEXT,trip_id TEXT,arrival_time TEXT,departure_time TEXT,stop_sequence INTEGER);
        CREATE TABLE shape_lines(shape_id TEXT PRIMARY KEY,points BLOB) WITHOUT ROWID;
        INSERT INTO routes VALUES('r11','a','11',''); INSERT INTO routes VALUES('r9','a','9','');
        INSERT INTO calendar VALUES('weekdays',1,1,1,1,1,0,0,'20260101','20271231');
        INSERT INTO calendar VALUES('sundays',0,0,0,0,0,0,1,'20260101','20271231');
        -- Along Oxford Street to Bank, and one stop far outside the area.
        INSERT INTO stops VALUES('A','','Marble Arch',51.5131,-0.1589);
        INSERT INTO stops VALUES('B','','Oxford Circus',51.5152,-0.1418);
        INSERT INTO stops VALUES('C','','Holborn',51.5174,-0.1200);
        INSERT INTO stops VALUES('D','','Bank',51.5133,-0.0890);
        INSERT INTO stops VALUES('F','','Croydon',51.3727,-0.1000);
        INSERT INTO trips VALUES('t1','r11','weekdays','Bank','0','s1');
        INSERT INTO trips VALUES('t2','r11','weekdays','Bank','0','s1');
        INSERT INTO trips VALUES('sun','r9','sundays','Bank','0','s1');
        INSERT INTO trips VALUES('far','r9','weekdays','Croydon','0','');
        INSERT INTO trips VALUES('late','r11','weekdays','Bank','0','s1');
    """)
    for trip, start in (("t1", 8 * 60), ("t2", 8 * 60 + 20), ("sun", 8 * 60), ("late", 12 * 60)):
        for seq, (stop, gap) in enumerate((("A", 0), ("B", 6), ("C", 13), ("D", 22)), start=1):
            minute = start + gap
            arrive = f"{minute // 60:02d}:{minute % 60:02d}:00"
            leave = minute + (1 if stop == "B" else 0)          # a minute's wait at Oxford Circus
            con.execute("INSERT INTO stop_times VALUES(?,?,?,?,?)", (stop, trip, arrive, f"{leave // 60:02d}:{leave % 60:02d}:00", seq))
    con.execute("INSERT INTO stop_times VALUES('F','far','08:10:00','08:10:00',1)")
    con.execute("INSERT INTO stop_times VALUES('F','far','08:40:00','08:40:00',2)")
    line = [(i, 51.5131 + (51.5133 - 51.5131) * i / 20 + 0.004 * (1 - abs(i - 10) / 10), -0.1589 + (0.0699 * i / 20)) for i in range(21)]
    con.execute("INSERT INTO shape_lines VALUES('s1',?)", (_pack_shape(line),))
    build_plan_tables(con)
    return con


def test_the_buses_booked_through_an_area_with_their_stops_and_shared_route_line():
    result = btw.build(_timetable(), (51.49, -0.20, 51.54, -0.07), DAY, 8 * 60, 9 * 60)
    assert result["ready"] and result["routes"] == {"11": 2}
    # Weekday buses in the window only: not the Sunday one, not the one at noon,
    # not the one that never comes into the area.
    assert len(result["buses"]) == 2
    first = result["buses"][0]
    assert first["route"] == "11" and first["shape"] == "s1"
    assert len(result["shapes"]) == 1 and len(result["shapes"]["s1"]) >= 2
    eight = int(datetime(2026, 12, 18, 8, 0, tzinfo=london_tz()).timestamp())
    times = [p[2] for p in first["points"]]
    assert times[0] == eight and times[-1] == eight + 22 * 60
    # Arrive and leave Oxford Circus: two points in one place, a minute apart.
    assert [p for p in first["points"] if p[1] == -0.1418] == [[51.5152, -0.1418, eight + 360], [51.5152, -0.1418, eight + 420]]
    assert times == sorted(times)
    assert result["start"] == eight and result["end"] == eight + 3600


def test_a_window_is_checked_and_worked_out_in_the_background(tmp_path, monkeypatch):
    class Store:
        def ready(self, region):
            return region == "london"

        def _db(self, region):
            return tmp_path / "london.sqlite"

    disk = sqlite3.connect(tmp_path / "london.sqlite")
    _timetable().backup(disk)
    disk.close()
    btw._results.clear()
    btw._errors.clear()
    today = datetime.now(london_tz()).date()
    monkeypatch.setattr(btw, "build", lambda con, bbox, day, a, b: {"ready": True, "buses": [{"route": "11"}], "shapes": {}})
    box = (51.49, -0.20, 51.54, -0.07)
    first = btw.window(Store(), box, today.isoformat(), "08:00", "09:00")
    assert first["ready"] is False
    for _ in range(200):
        answer = btw.window(Store(), box, today.isoformat(), "08:00", "09:00")
        if answer["ready"]:
            break
        import time
        time.sleep(0.01)
    assert answer["buses"] == [{"route": "11"}]
    with pytest.raises(ValueError):
        btw.window(Store(), (51.0, -0.5, 51.9, 0.3), None, "08:00", "09:00")      # too big an area
    with pytest.raises(ValueError):
        btw.window(Store(), box, None, "05:00", "10:00")                          # too long
    with pytest.raises(ValueError):
        btw.window(Store(), box, "2020-01-01", "08:00", "09:00")                  # not in the timetable's reach
    assert btw.window(Store(), (53.40, -2.30, 53.50, -2.20), None, "08:00", "09:00")["ready"] is False   # Manchester's not loaded


def test_the_underground_in_the_london_bundle_is_not_counted_as_buses():
    con = _timetable()
    con.executescript("""
        CREATE TABLE agencies(agency_id TEXT PRIMARY KEY,name TEXT);
        INSERT INTO agencies VALUES('a','London Buses'); INSERT INTO agencies VALUES('lu','London Underground (TfL)');
        INSERT INTO routes VALUES('rC','lu','Central','');
        INSERT INTO routes VALUES('rD','a','District','');
        INSERT INTO trips VALUES('tube','rC','weekdays','Bank','0','');
        INSERT INTO trips VALUES('dist','rD','weekdays','Bank','0','');
        INSERT INTO stop_times VALUES('A','tube','08:05:00','08:05:00',1); INSERT INTO stop_times VALUES('D','tube','08:15:00','08:15:00',2);
        INSERT INTO stop_times VALUES('A','dist','08:05:00','08:05:00',1); INSERT INTO stop_times VALUES('D','dist','08:15:00','08:15:00',2);
    """)
    build_plan_tables(con)
    result = btw.build(con, (51.49, -0.20, 51.54, -0.07), DAY, 8 * 60, 9 * 60)
    assert result["routes"] == {"11": 2}


def test_an_area_with_too_many_buses_is_refused_rather_than_cut(monkeypatch):
    monkeypatch.setattr(btw, "MAX_BUSES", 1)
    with pytest.raises(btw.TooManyBuses):
        btw.build(_timetable(), (51.49, -0.20, 51.54, -0.07), DAY, 8 * 60, 9 * 60)
