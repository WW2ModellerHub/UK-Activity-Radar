import json
from datetime import datetime, timedelta
from pathlib import Path

from app import timetable_window
from app.schedule_store import ScheduleStore
from app.timeutils import london_tz

DAY = datetime.now(london_tz()).date()


def _store(tmp_path: Path) -> ScheduleStore:
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as con:
        for tip, crs, name, lat, lon in [
            ("WOKING", "WOK", "WOKING", 51.3185, -0.5569),
            ("CLPHMJM", "CLJ", "CLAPHAM JUNCTION", 51.4643, -0.1704),
            ("VAUXHLM", "VXH", "VAUXHALL", 51.4862, -0.1229),
            ("WATRLMN", "WAT", "LONDON WATERLOO", 51.5031, -0.1132),
            ("WATRLOO", "WAT", "LONDON WATERLOO", 51.5031, -0.1132),
        ]:
            con.execute("INSERT INTO tiplocs(tiploc,stanox,crs,description,lat,lon) VALUES(?,?,?,?,?,?)", (tip, None, crs, name, lat, lon))

        def add(uid, headcode, stops, end="WATRLMN"):
            locs = []
            for tip, arrive, leave in stops:
                loc = {"tiploc_code": tip}
                if arrive:
                    loc.update(scheduled_arrival=arrive, public_arrival=arrive if not headcode.startswith("6") else None)
                if leave:
                    loc.update(scheduled_departure=leave, public_departure=leave if not headcode.startswith("6") else None)
                locs.append(loc)
            con.execute("""INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,signalling_id,
                           origin_tiploc,destination_tiploc,origin_name,destination_name,locations_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (uid, DAY.isoformat(), DAY.isoformat(), "1111111", "P", "SW", headcode, stops[0][0], end,
                         "Woking", "London Waterloo", json.dumps(locs)))

        add("A00001", "1A10", [("WOKING", None, "0700"), ("CLPHMJM", "0722", "0723"), ("VAUXHLM", "0727", "0728"), ("WATRLMN", "0732", None)])
        add("A00002", "1A12", [("WOKING", None, "0900"), ("CLPHMJM", "0922", "0923"), ("WATRLMN", "0932", None)])   # after the window
        add("A00003", "6A99", [("WOKING", None, "0700"), ("WATRLMN", "0740", None)])                               # freight
        add("A00004", "2C30", [("WATRLMN", None, "0705"), ("CLPHMJM", "0712", "0713"), ("WOKING", "0740", None)], end="WOKING")  # leaves London
    store.ensure_call_index()
    return store


def test_trains_booked_to_end_at_the_stations_in_the_window(tmp_path):
    store = _store(tmp_path)
    tz = london_tz()
    out = timetable_window.build(store, ["WAT"], DAY, datetime(DAY.year, DAY.month, DAY.day, 7, 0, tzinfo=tz), datetime(DAY.year, DAY.month, DAY.day, 8, 0, tzinfo=tz))
    assert out["ready"]
    assert [train["headcode"] for train in out["trains"]] == ["1A10"]
    train = out["trains"][0]
    assert train["to"] == "WAT"
    assert out["stations"]["WAT"]["trains"] == 1
    # Timed points in order, ending at Waterloo at 07:32, with both the
    # arrival and the departure at a stop so a video can hold the train there.
    times = [point[2] for point in train["points"]]
    assert times == sorted(times)
    assert train["points"][-1][:2] == [51.5031, -0.1132]
    assert datetime.fromtimestamp(times[-1], tz).strftime("%H:%M") == "07:32"
    assert sum(1 for p in train["points"] if p[:2] == [51.4643, -0.1704]) == 2
    # A path from where it starts to the terminal.
    # (on the real track, so a few metres from the station's map point).
    from app.railway_graph import distance_km
    assert distance_km(tuple(train["path"][0]), tuple(train["points"][0][:2])) < 0.3
    assert distance_km(tuple(train["path"][-1]), (51.5031, -0.1132)) < 0.3
    assert len(train["path"]) > 4


def test_the_answer_is_worked_out_in_the_background_then_kept(tmp_path, monkeypatch):
    store = _store(tmp_path)
    timetable_window._results.clear()
    first = timetable_window.window(store, ["WAT"], DAY.isoformat(), "07:00", "08:00")
    assert first["ready"] is False
    for thread in __import__("threading").enumerate():
        if thread.name == "timetable-window":
            thread.join(5)
    second = timetable_window.window(store, ["WAT"], DAY.isoformat(), "07:00", "08:00")
    assert second["ready"] and [t["headcode"] for t in second["trains"]] == ["1A10"]


def test_a_window_longer_than_four_hours_is_refused(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        timetable_window.window(_store(tmp_path), ["WAT"], DAY.isoformat(), "05:00", "10:00")


def test_only_days_the_timetable_index_covers(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        timetable_window.window(_store(tmp_path), ["WAT"], (DAY - timedelta(days=3)).isoformat(), "07:00", "08:00")


def _long_store(tmp_path: Path) -> ScheduleStore:
    store = ScheduleStore(tmp_path / "long.sqlite")
    with store._connect() as con:
        for tip, crs, name, lat, lon in [
            ("ABRDEEN", "ABD", "ABERDEEN", 57.1435, -2.0981),
            ("EDINBUR", "EDB", "EDINBURGH", 55.9521, -3.1890),
            ("YORK", "YRK", "YORK", 53.9580, -1.0931),
            ("BHAMNWS", "BHM", "BIRMINGHAM NEW STREET", 52.4778, -1.8990),
            ("BRSTLTM", "BRI", "BRISTOL TEMPLE MEADS", 51.4491, -2.5813),
            ("PENZNCE", "PNZ", "PENZANCE", 50.1218, -5.5323),
            ("WOKING", "WOK", "WOKING", 51.3185, -0.5569),
        ]:
            con.execute("INSERT INTO tiplocs(tiploc,stanox,crs,description,lat,lon) VALUES(?,?,?,?,?,?)", (tip, None, crs, name, lat, lon))

        def add(uid, headcode, stops, start=DAY, end=DAY):
            locs = []
            for tip, arrive, leave, public in stops:
                loc = {"tiploc_code": tip}
                if arrive:
                    loc.update(scheduled_arrival=arrive, public_arrival=arrive if public else None)
                if leave:
                    loc.update(scheduled_departure=leave, public_departure=leave if public else None)
                if not public:
                    loc = {"tiploc_code": tip, "scheduled_pass": arrive or leave}
                locs.append(loc)
            con.execute("""INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,signalling_id,
                           origin_tiploc,destination_tiploc,origin_name,destination_name,locations_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (uid, start.isoformat(), end.isoformat(), "1111111", "P", "XC", headcode, stops[0][0], stops[-1][0],
                         stops[0][0].title(), stops[-1][0].title(), json.dumps(locs)))

        add("L00001", "1V60", [("ABRDEEN", None, "0820", True), ("EDINBUR", "1050", "1055", True), ("YORK", None, "1300", False),
                               ("BHAMNWS", "1530", "1540", True), ("BRSTLTM", "1710", "1715", True), ("PENZNCE", "2140", None, True)])
        add("L00002", "1V52", [("EDINBUR", None, "0900", True), ("BHAMNWS", "1330", "1340", True), ("PENZNCE", "1740", None, True)])
        add("L00003", "6V99", [("ABRDEEN", None, "0100", True), ("PENZNCE", "1800", None, True)])                  # freight: left out
        add("L00004", "1V61", [("ABRDEEN", None, "0700", True), ("PENZNCE", "2000", None, True)],
            start=DAY - timedelta(days=30), end=DAY - timedelta(days=1))                                             # not running today
        add("L00005", "2W10", [("WOKING", None, "0700", True), ("BHAMNWS", "0900", None, True)])
    return store


def test_the_longest_journeys_of_the_day_and_the_longest_one_whole(tmp_path):
    out = timetable_window.build_longest(_long_store(tmp_path), DAY)
    assert out["ready"] and out["date"] == DAY.isoformat()
    # Longest first, by distance through its calling points; freight and a
    # train not running today are left out.
    assert [j["headcode"] for j in out["journeys"]] == ["1V60", "1V52", "2W10"]
    first = out["journeys"][0]
    assert 900 < first["km"] < 1000                # straight between its six timing points, here
    tz = london_tz()
    assert [datetime.fromtimestamp(first[k], tz).strftime("%H:%M") for k in ("depart", "arrive")] == ["08:20", "21:40"]
    train = out["train"]
    assert train["headcode"] == "1V60"
    assert train["km"] >= first["km"]
    # The whole run, not only its last 45 km.
    assert train["points"][0][:2] == [57.1435, -2.0981] and train["points"][-1][:2] == [50.1218, -5.5323]
    # The stations it calls at for passengers, named and timed (not York, which it passes).
    assert [c[2] for c in train["calls"]] == ["ABERDEEN", "EDINBURGH", "BIRMINGHAM NEW STREET", "BRISTOL TEMPLE MEADS", "PENZANCE"]
    assert datetime.fromtimestamp(train["calls"][1][3], tz).strftime("%H:%M") == "10:50"


def test_the_longest_journeys_only_for_yesterday_today_or_tomorrow(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        timetable_window.longest(_long_store(tmp_path), (DAY + timedelta(days=3)).isoformat())


def test_the_station_call_index_moves_on_to_a_new_day(tmp_path, monkeypatch):
    # Built yesterday, the index is not used today, and every station board
    # scanned the whole timetable (53 s each) until the next restart.
    from app import main
    store = _store(tmp_path)
    with store._connect() as con:
        con.execute("UPDATE meta SET value=? WHERE key='schedule_calls_date'", ((DAY - timedelta(days=1)).isoformat(),))
        con.commit()
    assert not store.call_index_ready()
    monkeypatch.setattr(main, "schedules", store)
    main._keep_day_indexes()
    assert store.call_index_ready()
