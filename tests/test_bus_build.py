"""A region's timetable indexed in a process of its own (app/bus_build.py)."""
import os
import sqlite3
import zipfile
from types import SimpleNamespace

from app.bus_timetable import BusTimetableService

FILES = {
    "agency.txt": "agency_id,agency_name\na,Buses\n",
    "stops.txt": "stop_id,stop_code,stop_name,stop_lat,stop_lon\nS1,,Co-operative Store,52.52,-1.46\nS2,,Bus Station (Stand 4),52.54,-1.48\n",
    "routes.txt": "route_id,agency_id,route_short_name,route_long_name\nr,a,7,\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id\nr,d,t,Town,0,\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nd,1,1,1,1,1,1,1,20200101,20991231\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt,10:00:00,10:00:00,S1,1\nt,10:10:00,10:10:00,S2,2\n",
}


def _zip(path, **changes):
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in {**FILES, **changes}.items():
            archive.writestr(name, text)
    return path


def _service(tmp_path, zip_path, monkeypatch):
    said = []
    service = BusTimetableService(tmp_path, SimpleNamespace(set_source=said.append))
    service.build_apart = True
    monkeypatch.setattr("app.cpu_profile.lower_this_thread", lambda: True)      # this is the tests' own thread

    class Response:
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def raise_for_status(self): pass
        def iter_content(self, _n): yield zip_path.read_bytes()
    monkeypatch.setattr(service._session, "get", lambda *a, **k: Response())
    monkeypatch.setattr(service, "_index_zip", lambda *a: (_ for _ in ()).throw(AssertionError("built in the server's process")))
    return service, said


def test_a_new_timetable_is_built_apart_and_its_stops_are_found(tmp_path, monkeypatch):
    service, said = _service(tmp_path, _zip(tmp_path / "one.zip"), monkeypatch)
    bus = SimpleNamespace(lat=52.52, lon=-1.47, route="7")
    service._build_region("east_midlands")
    assert service.ready("east_midlands")
    assert (said[-1].mode, said[-1].connected) == ("ready", True) and "2 stop calls" in said[-1].message
    assert service.stop_position(bus, "Co operative Store") == (52.52, -1.46)
    assert service.stop_position(bus, "Bus Station") == (52.54, -1.48)            # the start of the timetable's name
    assert service.stop_position(bus, "New Road") is None
    assert [p.name for p in service.data_dir.iterdir() if "building" in p.name or "download" in p.name] == []

    # The next day's timetable has a stop the last one had not: an index of
    # names read once was kept until the server restarted.
    newer = _zip(tmp_path / "two.zip", **{"stops.txt": FILES["stops.txt"].replace("Co-operative Store", "New Road")})
    monkeypatch.setattr(service._session, "get", _service(tmp_path, newer, monkeypatch)[0]._session.get)
    service._build_region("east_midlands")
    assert service.stop_position(bus, "New Road") == (52.52, -1.46)


def test_a_build_that_fails_says_why_and_leaves_the_old_timetable(tmp_path, monkeypatch):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("stops.txt", FILES["stops.txt"])
    service, said = _service(tmp_path, bad, monkeypatch)
    service._db("wales").write_bytes(b"yesterday's")
    service._build_region("wales")
    assert service._db("wales").read_bytes() == b"yesterday's"
    assert said[-1].mode == "error" and "missing" in service._index_errors["wales"]


def test_a_file_without_the_stop_names_gets_them_and_keeps_its_date(tmp_path, monkeypatch):
    service, _ = _service(tmp_path, _zip(tmp_path / "one.zip"), monkeypatch)
    service._build_region("east_midlands")
    db = service._db("east_midlands")
    with sqlite3.connect(db) as con:
        con.execute("DROP TABLE stop_letters")
    con.close()
    os.utime(db, (1_700_000_000, 1_700_000_000))
    assert [row[2] for row in service._stops_named("east_midlands", "cooperativestore")] == ["S1"]
    assert db.stat().st_mtime == 1_700_000_000                  # its date says how old the timetable is
