"""Our own train journey planner: direct trains, changes, several options, from the timetable."""
import json
import sqlite3
from datetime import date, datetime

from app.rail_planner import RailPlanner
from app.timeutils import london_tz

DAY = date(2026, 12, 1)


class _Store:
    """Just enough of ScheduleStore: station codes and the day's schedules."""
    def __init__(self, tmp_path, trains):
        self.path = tmp_path / "s.db"
        with sqlite3.connect(self.path) as con:
            con.execute("CREATE TABLE tiplocs(tiploc TEXT, stanox TEXT, crs TEXT, description TEXT, lat REAL, lon REAL)")
            for tiploc, crs, name, lat, lon in (("LESTER", "LEI", "LEICESTER", 52.631, -1.125), ("NUNEATN", "NUN", "NUNEATON", 52.526, -1.464),
                                                ("HINCKLY", "HNK", "HINCKLEY", 52.536, -1.372), ("CVNTRY", "COV", "COVENTRY", 52.400, -1.513),
                                                ("BHAMNWS", "BHM", "BIRMINGHAM NEW STREET", 52.478, -1.899), ("NRBRO", "NBR", "NARBOROUGH", 52.571, -1.203)):
                con.execute("INSERT INTO tiplocs VALUES(?,?,?,?,?,?)", (tiploc, "", crs, name, lat, lon))
        self.trains = trains

    def _connect(self):
        return sqlite3.connect(self.path)

    def each_effective_row(self, running_date, columns=None):
        return self.effective_rows(running_date)

    def effective_rows(self, running_date):
        rows = []
        for uid, headcode, calls in self.trains:
            locations = [{"tiploc_code": t, "public_arrival": a, "public_departure": d, "scheduled_departure": d or a, "platform": p}
                         for t, a, d, p in calls]
            rows.append({"train_uid": uid, "signalling_id": headcode, "atoc_code": "EM", "train_category": "OO",
                         "locations_json": json.dumps(locations)})
        return rows


TRAINS = [
    # Leicester - Birmingham, direct, via Narborough, Hinckley and Nuneaton
    ("D1", "1N10", [("LESTER", None, "1000", "4"), ("NRBRO", "1009", "1010", None), ("HINCKLY", "1020", "1021", None),
                    ("NUNEATN", "1030", "1031", "2"), ("BHAMNWS", "1105", None, "7")]),
    # Leicester - Nuneaton fast, then Nuneaton - Coventry
    ("F1", "1N20", [("LESTER", None, "1015", "3"), ("NUNEATN", "1035", None, "1")]),
    ("C1", "2C30", [("NUNEATN", None, "1042", "6"), ("CVNTRY", "1059", None, "1")]),
    ("C2", "2C40", [("NUNEATN", None, "1038", "6"), ("CVNTRY", "1055", None, "1")]),
    ("D2", "1N12", [("LESTER", None, "1100", "4"), ("HINCKLY", "1118", "1119", None), ("BHAMNWS", "1205", None, "7")]),
]


def _planner(tmp_path):
    return RailPlanner(_Store(tmp_path, TRAINS))


def test_a_direct_train_and_the_next_ones_are_offered(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 9, 50, tzinfo=london_tz())
    result = planner.plan({"LEI": 0}, {"BHM": 0}, when)
    assert [j["legs"][0]["headcode"] for j in result["journeys"]] == ["1N10"]
    first = result["journeys"][0]
    assert [t[11:16] for t in first["also_at"]] == ["11:00"]          # the next direct train, folded in
    assert first["type"] == "Direct" and first["duration_minutes"] == 65
    assert first["legs"][0]["platform"] == "4" and first["legs"][0]["destination"] == "Birmingham New Street"


def test_a_journey_with_a_change_allows_time_to_change(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 9, 55, tzinfo=london_tz())
    journeys = planner.plan({"LEI": 0}, {"COV": 0}, when)["journeys"]
    first = journeys[0]
    assert first["type"] == "1 change"
    assert [(l["headcode"], l["origin"], l["destination"]) for l in first["legs"]] == [
        ("1N10", "Leicester", "Nuneaton"), ("2C40", "Nuneaton", "Coventry")]   # 8 minutes to change
    assert first["arrives"].endswith("10:55:00+00:00")
    # The fast 1N20 reaches Nuneaton at 10:35: 3 minutes is too tight for the 10:38, so it takes the 10:42.
    # Same stations and change: shown as "Also at 10:15" on the first card.
    assert [t[11:16] for t in first.get("also_at", [])] == ["10:15"]


def test_a_place_is_planned_from_the_stations_within_walking_distance(tmp_path):
    planner = _planner(tmp_path)
    near = planner.stations_near(52.538, -1.370)
    assert near[0][0] == "HNK"
    walk = {crs: km / 0.075 for crs, km in near}
    result = planner.plan(walk, {"BHM": 0}, datetime(2026, 12, 1, 10, 0, tzinfo=london_tz()))
    assert result["journeys"][0]["legs"][0]["origin"] == "Hinckley"
    # The time at the top is door to door: leave home in time for the walk.
    walked = planner.plan({"HNK": 13}, {"BHM": 0}, datetime(2026, 12, 1, 10, 0, tzinfo=london_tz()))["journeys"][0]
    assert walked["train_departs"].startswith("2026-12-01T10:21") and walked["departs"].startswith("2026-12-01T10:08")
    assert walked["duration_minutes"] == 57 and walked["legs"][0]["departs"].startswith("2026-12-01T10:21")
    assert planner.station_by_name("Coventry") == "COV" and planner.station_by_name("nun") == "NUN" and planner.station_by_name("nowhere") is None


def test_a_late_evening_search_carries_on_into_the_next_morning(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 22, 30, tzinfo=london_tz())
    journeys = planner.plan({"LEI": 0}, {"BHM": 0}, when)["journeys"]
    assert journeys and journeys[0]["departs"].startswith("2026-12-02T10:00")      # tomorrow's 10:00
    assert planner.day(date(2026, 12, 2)) is not None


def test_a_journey_can_be_planned_for_another_day(tmp_path):
    planner = _planner(tmp_path)
    journey = planner.plan({"LEI": 0}, {"COV": 0}, datetime(2026, 12, 5, 9, 55, tzinfo=london_tz()))["journeys"][0]
    assert journey["departs"].startswith("2026-12-05T10:00") and journey["type"] == "1 change"


def _real_store(tmp_path):
    from app.schedule_store import ScheduleStore
    store = ScheduleStore(tmp_path / "schedule.sqlite")

    def calls(dep, arr):
        return json.dumps([{"tiploc_code": "LESTER", "public_departure": dep, "scheduled_departure": dep},
                           {"tiploc_code": "NUNEATN", "public_arrival": arr, "scheduled_arrival": arr}])
    with store._connect() as conn:
        for tiploc, crs, name, lat, lon in (("LESTER", "LEI", "LEICESTER", 52.631, -1.125), ("NUNEATN", "NUN", "NUNEATON", 52.526, -1.464)):
            conn.execute("INSERT INTO tiplocs(tiploc,stanox,crs,description,lat,lon) VALUES(?,?,?,?,?,?)", (tiploc, "", crs, name, lat, lon))
        rows = [
            ("P1", "2026-01-01", "2026-12-31", "1111111", "P", "1A01", calls("1000", "1030")),
            ("P1", "2026-12-01", "2026-12-01", "1111111", "O", "1A01", calls("1005", "1040")),   # today's overlay
            ("P2", "2026-01-01", "2026-12-31", "1111111", "P", "1A02", calls("1100", "1130")),
            ("P2", "2026-12-01", "2026-12-01", "1111111", "C", "1A02", None),                    # cancelled today
            ("P3", "2026-01-01", "2026-12-31", "0000011", "P", "1A03", calls("1200", "1230")),   # weekends only
        ]
        for uid, start, end, days, stp, headcode, locations in rows:
            conn.execute("""INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,signalling_id,
                            train_category,locations_json) VALUES(?,?,?,?,?,?,?,?,?)""",
                         (uid, start, end, days, stp, "EM", headcode, "OO", locations))
    return store


def test_the_real_store_is_read_one_train_at_a_time_with_the_days_changes(tmp_path):
    """Same choice as effective_rows: a cancellation removes a train; an overlay replaces its times."""
    planner = RailPlanner(_real_store(tmp_path))
    journeys = planner.plan({"LEI": 0}, {"NUN": 0}, datetime(2026, 12, 1, 9, 0, tzinfo=london_tz()))["journeys"]
    today = [j for j in journeys if j["departs"].startswith("2026-12-01")]
    assert [(j["legs"][0]["headcode"], j["departs"][11:16]) for j in today] == [("1A01", "10:05")]


def test_a_day_built_by_another_process_is_the_same_day(tmp_path, monkeypatch):
    """Built in the server's own, its working memory stayed there."""
    from datetime import date
    store = _real_store(tmp_path)
    here = RailPlanner(store).day(date(2026, 12, 1))
    planner = RailPlanner(store, cache_dir=tmp_path / "days")
    planner.build_apart = True
    monkeypatch.setattr(planner, "_build", lambda on: (_ for _ in ()).throw(AssertionError("built in the server's process")))
    apart = planner.day(date(2026, 12, 1))
    assert [(t.uid, t.operator, t.origin, t.destination, list(t.stops)) for t in apart.trips] == [
        (t.uid, t.operator, t.origin, t.destination, list(t.stops)) for t in here.trips] != []
    assert (list(apart.dep), list(apart.arr)) == (list(here.dep), list(here.arr))


def test_the_app_builds_its_days_apart_with_the_rail_feeds_on_or_off(monkeypatch):
    # Set only beside the feeds, /tv's Train v Car race still built one in the server.
    from fastapi.testclient import TestClient

    from app import main
    assert not main.settings.network_rail_enabled
    monkeypatch.setattr(main.rail_planner, "build_apart", False)
    with TestClient(main.app):
        assert main.rail_planner.build_apart


def test_a_day_is_built_here_when_the_other_process_fails(tmp_path, monkeypatch):
    from datetime import date

    import app.rail_planner as rp
    planner = RailPlanner(_real_store(tmp_path), cache_dir=tmp_path / "days")
    planner.build_apart = True

    def fails(*_a, **_k):
        raise RuntimeError("build ended with 1")
    monkeypatch.setattr(rp.apart, "run", fails)
    assert [t.uid for t in planner.day(date(2026, 12, 1)).trips] == ["P1"]


def test_a_morning_search_builds_one_day_and_no_more_than_three_are_kept(tmp_path, monkeypatch):
    # A search for Thursday morning built Thursday and Friday, beside the days
    # already held, and the server ran out of memory.
    from datetime import date, datetime, timedelta
    import app.rail_planner as rp
    from app.timeutils import london_tz
    planner = RailPlanner(_Store(tmp_path, TRAINS))
    built = []
    real_build = planner._build
    monkeypatch.setattr(planner, "_build", lambda on: built.append(on) or real_build(on))
    thursday = date(2026, 12, 3)
    planner.plan({"NUN": 0}, {"COV": 0}, datetime(2026, 12, 3, 8, 0, tzinfo=london_tz()))
    assert built == [thursday]
    planner.plan({"NUN": 0}, {"COV": 0}, datetime(2026, 12, 3, 19, 0, tzinfo=london_tz()))
    assert built == [thursday, thursday + timedelta(days=1)]        # the evening may run past midnight
    for extra in range(2, 6):
        planner.day(thursday + timedelta(days=extra))
    assert len(planner._days) <= rp.RailPlanner.MAX_DAYS


def test_a_search_waits_for_a_day_already_being_built_instead_of_saying_try_again(tmp_path, monkeypatch):
    # Straight after a restart today's timetable is built in the background;
    # a search then said "being prepared, try again in a minute".
    import threading, time as _time
    from datetime import date, datetime
    from app.timeutils import london_tz
    planner = RailPlanner(_Store(tmp_path, TRAINS))
    started, release = threading.Event(), threading.Event()
    real_build = planner._build

    def slow_build(on):
        started.set()
        release.wait(5)
        return real_build(on)
    monkeypatch.setattr(planner, "_build", slow_build)
    thursday = date(2026, 12, 3)
    builder = threading.Thread(target=planner.day, args=(thursday,))
    builder.start()
    assert started.wait(5)
    assert planner.day(thursday) is None                     # no wait asked: still None
    threading.Timer(0.2, release.set).start()
    began = _time.monotonic()
    result = planner.plan({"NUN": 0}, {"COV": 0}, datetime(2026, 12, 3, 8, 0, tzinfo=london_tz()))
    builder.join(5)
    assert result["status"] == "ok" and result["journeys"]
    assert _time.monotonic() - began < 5


def test_tomorrow_is_built_ahead_in_the_evening_once_with_room_to_spare(monkeypatch):
    from datetime import date, datetime, timedelta
    import app.main as main
    from app.timeutils import london_tz
    asked = []
    monkeypatch.setattr(main, "_built_ahead", set())
    monkeypatch.setattr(main.schedules, "ready", lambda: True)
    monkeypatch.setattr(main.rail_planner, "has_day", lambda day: day == date(2026, 12, 3))
    monkeypatch.setattr(main.rail_planner, "build_ahead", lambda day: asked.append(day) or True)
    evening = datetime(2026, 12, 3, 18, 0, tzinfo=london_tz())
    assert not main._build_tomorrow_ahead(900, datetime(2026, 12, 3, 9, 0, tzinfo=london_tz()))   # morning
    assert not main._build_tomorrow_ahead(1500, evening)                                           # short of memory
    assert main._build_tomorrow_ahead(900, evening)
    assert asked == [date(2026, 12, 4)]
    assert not main._build_tomorrow_ahead(900, evening + timedelta(minutes=5))                    # once a day
    monkeypatch.setattr(main.rail_planner, "has_day", lambda day: False)
    monkeypatch.setattr(main, "_built_ahead", set())
    assert not main._build_tomorrow_ahead(900, evening)                                            # today first


def test_a_city_is_reached_at_its_own_stations_not_only_the_three_nearest_its_centre(tmp_path):
    planner = RailPlanner(_Store(tmp_path, TRAINS))
    planner.stations = {
        "CHX": {"crs": "CHX", "name": "LONDON CHARING CROSS", "lat": 51.508, "lon": -0.125, "tiplocs": set()},
        "STP": {"crs": "STP", "name": "LONDON ST PANCRAS INTERNATIONAL", "lat": 51.531, "lon": -0.126, "tiplocs": set()},
        "EUS": {"crs": "EUS", "name": "LONDON EUSTON", "lat": 51.528, "lon": -0.134, "tiplocs": set()},
        "LTN": {"crs": "LTN", "name": "LUTON AIRPORT PARKWAY", "lat": 51.872, "lon": -0.395, "tiplocs": set()},
        "SAC": {"crs": "SAC", "name": "ST ALBANS CITY", "lat": 51.750, "lon": -0.327, "tiplocs": set()},
    }
    centre = (51.5074, -0.1278)
    found = planner.city_stations("London", *centre)
    assert set(found) == {"CHX", "STP", "EUS"}
    assert found["CHX"] < 5 and found["STP"] == RailPlanner.CITY_HOP_MINUTES       # across town at most 20 min
    assert planner.city_stations("Lo", *centre) == {}
    assert planner.city_stations("London", 52.0, -1.0) == {}                      # named so, but far away
    # The timetable's own name may leave the city out; the directory's has it.
    planner.stations["STP"]["name"] = "ST PANCRAS INTERNATIONAL"
    assert "STP" not in planner.city_stations("London", *centre)
    assert "STP" in planner.city_stations("London", *centre, {"STP": "London St Pancras International"})


def test_a_time_just_past_midnight_never_takes_a_train_back_in_time(tmp_path):
    # Public 00:01 beside working 23:59½ was read as the start of the day: a
    # connection that arrived before it left, and journeys that went round in
    # loops (the same two trains eight times) arriving before they set off.
    from datetime import date
    late = [{"tiploc_code": "NUNEATN", "public_departure": "2350", "scheduled_departure": "2350"},
            {"tiploc_code": "CVNTRY", "public_arrival": "0001", "scheduled_arrival": "2359H"},
            {"tiploc_code": "CVNTRY", "public_departure": "0003", "scheduled_departure": "0003"},
            {"tiploc_code": "BHAMNWS", "public_arrival": "0030", "scheduled_arrival": "0030"}]

    class LateStore(_Store):
        def effective_rows(self, running_date):
            return [{"train_uid": "L1", "signalling_id": "1Z99", "atoc_code": "XC", "train_category": "OO",
                     "locations_json": json.dumps(late)}]
    planner = RailPlanner(LateStore(tmp_path, []))
    day = planner._build(date(2026, 12, 3))
    stops = day.trips[0].stops
    times = [t for _, a, d, _ in stops for t in (a, d) if t is not None]
    assert times == sorted(times) and times[0] == 23 * 60 + 50 and times[-1] == 1440 + 30
    assert all(a >= d for d, a in zip(day.dep, day.arr))


def test_a_built_day_is_kept_on_disk_so_a_restart_does_not_build_it_again(tmp_path, monkeypatch):
    # Every deploy threw the built days away: the first search afterwards
    # waited three minutes while today and tomorrow were built again.
    import os
    from datetime import timedelta
    store = _Store(tmp_path, TRAINS)
    store.db_path = store.path
    # Tomorrow: days gone by are cleared from disk as new ones are saved.
    thursday = datetime.now(london_tz()).date() + timedelta(days=1)
    first = RailPlanner(store, cache_dir=tmp_path / "days")
    built = first.day(thursday)
    assert (tmp_path / "days" / f"{thursday.isoformat()}.pickle").exists()
    again = RailPlanner(store, cache_dir=tmp_path / "days")           # after a restart
    monkeypatch.setattr(again, "_build", lambda on: (_ for _ in ()).throw(AssertionError("built again")))
    loaded = again.day(thursday)
    assert len(loaded.trips) == len(built.trips) and list(loaded.dep) == list(built.dep)
    # A new timetable: the kept day is not used.
    stat = os.stat(store.path)
    os.utime(store.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    fresh = RailPlanner(store, cache_dir=tmp_path / "days")
    calls = []
    real = fresh._build
    monkeypatch.setattr(fresh, "_build", lambda on: calls.append(on) or real(on))
    fresh.day(thursday)
    assert calls == [thursday]


def test_a_day_packs_its_stops_to_save_memory():
    from array import array
    from datetime import date
    from app.rail_planner import Day, Trip, _compact
    trips = [Trip(uid=f"U{i}", headcode="1A00", operator="".join(["East ", "Midlands Railway"]), origin="Leicester",
                  destination="London", stops=[("LEI", None, float(600), "".join(["1", ""])), ("STP", float(670), None, "3")])
             for i in range(3)]
    day = _compact(Day(date(2026, 12, 5), trips, *(array("f") for _ in range(7)), 0.0))
    stops = day.trips[1].stops
    assert len(stops.data) * stops.data.itemsize == 2 * 8           # eight bytes a stop
    assert stops.names is day.trips[2].stops.names                  # codes and platforms once for the whole day
    assert day.trips[0].operator is day.trips[2].operator
    # Read like the list it was: by index, from the end, in part and in full.
    assert list(stops) == [("LEI", None, 600.0, "1"), ("STP", 670.0, None, "3")]
    assert stops[1] == stops[-1] == ("STP", 670.0, None, "3") and stops[1:] == [stops[1]] and len(stops) == 2
    half = _compact(Day(date(2026, 12, 5), [Trip("U", "1A00", None, "A", "B", stops=[("LEI", 1439.5, 1441.0, None)])],
                        *(array("f") for _ in range(7)), 0.0))
    assert list(half.trips[0].stops) == [("LEI", 1439.5, 1441.0, None)]      # half minutes and past midnight kept


def test_a_replacement_bus_is_offered_but_called_a_bus(tmp_path):
    class _BusStore(_Store):
        def effective_rows(self, running_date):
            rows = super().effective_rows(running_date)
            for row in rows:
                if row["train_uid"] == "D1":
                    row["train_category"] = "BR"
            return rows
    planner = RailPlanner(_BusStore(tmp_path, TRAINS))
    when = datetime(2026, 12, 1, 9, 50, tzinfo=london_tz())
    leg = planner.plan({"LEI": 0}, {"BHM": 0}, when)["journeys"][0]["legs"][0]
    assert leg["headcode"] == "1N10" and leg["replacement_bus"] is True
    assert "live" not in leg
