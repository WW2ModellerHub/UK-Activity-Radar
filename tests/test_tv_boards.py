from datetime import datetime

from app.tv_boards import STATIONS, board_scene, league_scene, ranks, stations_now


def _dep(minutes, dest, delay=0, **kw):
    return {"minutes": minutes, "scheduled": f"21:{10 + minutes:02d}", "destination": dest, "platform": "4",
            "delay_minutes": delay, "operator_name": "Avanti West Coast", **kw}


def test_a_big_station_board_flips_its_next_departures():
    board = {"departures": [_dep(-2, "GONE"), _dep(1, "MANCHESTER PICCADILLY"), _dep(4, "Birmingham New Street", delay=7,
             expected="2026-12-13T21:21:00+00:00"), _dep(6, "Glasgow Central", cancelled=True, status="Cancelled"),
             _dep(9, "Northampton"), _dep(12, "Liverpool Lime Street", delay=None)]}
    scene = board_scene(STATIONS[0], board, ["Stafford", "Crewe", "Stockport"])
    rows = scene["board"]["rows"]
    assert scene["kind"] == "board" and scene["wide"] and scene["why"] == "London Euston"
    assert rows[0]["dest"] == "MANCHESTER PICC"                             # past trains go, names fit the flaps
    assert (rows[0]["status"], rows[0]["tone"]) == ("ON TIME", "good")
    assert (rows[1]["status"], rows[1]["tone"]) == ("EXP 21:21", "late")
    assert (rows[2]["status"], rows[2]["tone"]) == ("CANCELLED", "bad")
    assert rows[4]["status"] == "SCHEDULED"                                 # no live report: no guess
    assert scene["board"]["calling"].endswith("calls at Stafford, Crewe and Stockport")


def test_a_quiet_board_is_not_worth_a_scene():
    assert board_scene(STATIONS[0], {"departures": [_dep(1, "Crewe")]}) is None
    assert board_scene(STATIONS[0], None) is None


def test_the_board_tours_the_big_stations_through_the_day():
    a, b = stations_now(datetime(2026, 12, 13, 21, 0)), stations_now(datetime(2026, 12, 13, 21, 10))
    assert len(a) == 2 and a[0] != a[1] and a != b


def test_the_league_ranks_the_day_so_far_with_arrows():
    today = [{"operator": f"Op{i}", "trains": 500 + i, "on_time": 500 - i * 20, "cancelled": 0} for i in range(8)]
    before = ranks(today) | {"Op0": 2, "Op1": 1}
    scene = league_scene(today, before)
    league = scene["board"]["league"]
    assert [r["operator"] for r in league[:2]] == ["OP0", "OP1"] and len(league) == 7
    assert (league[0]["move"], league[1]["move"], league[2]["move"]) == ("up", "down", "")
    assert league[0]["share"] == "100.0%" and scene["stay"] and "lead today" in scene["board"]["calling"]
    assert league_scene(today[:3]) is None


def test_the_history_gives_each_company_s_day_so_far():
    from types import SimpleNamespace
    from app.history import HistoryStore
    store = HistoryStore(":memory:")
    trains = [SimpleNamespace(type="train", train_uid=f"U{i}", headcode="1A00", operator="Northern", origin="A", destination="B",
                              delay_minutes=12 if i < 3 else 0, cancelled_at=None) for i in range(10)]
    trains.append(SimpleNamespace(type="train", train_uid="X1", headcode="1A00", operator="c2c", origin="A", destination="B",
                                  delay_minutes=0, cancelled_at=None))
    store.record(trains, day="2026-12-13")
    assert store.operators_on("2026-12-13", min_trains=5) == [{"operator": "Northern", "trains": 10, "on_time": 7, "cancelled": 0}]


def test_calling_points_after_the_board_s_station(tmp_path):
    import json
    import sqlite3
    from types import SimpleNamespace
    from app.smart_places import SmartPlacesService as SmartPlaces
    db = tmp_path / "s.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE tiplocs (tiploc TEXT, crs TEXT)")
        con.execute("CREATE TABLE schedules (id INTEGER, locations_json TEXT)")
        con.execute("INSERT INTO tiplocs VALUES ('EUSTON', 'EUS')")
        stops = [{"tiploc_code": "EUSTON", "public_departure": "2115"}, {"tiploc_code": "WATFDJ"},
                 {"tiploc_code": "STAFFRD", "public_arrival": "2220"}, {"tiploc_code": "CREWE", "public_arrival": "2240"}]
        con.execute("INSERT INTO schedules VALUES (7, ?)", (json.dumps(stops),))
    names = {"STAFFRD": {"name": "STAFFORD"}, "CREWE": {"name": "CREWE"}}
    places = SmartPlaces.__new__(SmartPlaces)
    places.schedules = SimpleNamespace(db_path=db, location_geography=lambda codes: {c: names[c] for c in codes if c in names})
    assert places.calling_after(7, "EUS") == ["Stafford", "Crewe"]
    assert places.calling_after(None, "EUS") == [] and places.calling_after(7, "MAN") == []


def test_long_destinations_are_shortened_like_a_station_board():
    from app.tv_boards import _fit
    assert _fit("Glasgow Queen Street") == "GLASGOW QUEEN ST"
    assert _fit("Manchester Piccadilly") == "MANCHESTER PICC"
    assert _fit("Glenrothes with Thornton") == "GLENROTHES"
    assert _fit("Birmingham International") == "BIRMINGHAM INTL"
    assert _fit("Watford Junction") == "WATFORD JUNCTION"        # fits: left alone


def test_a_train_with_no_live_report_says_scheduled_and_the_calling_line_is_the_top_train():
    board = {"departures": [_dep(-3, "Gone"), _dep(1, "Wolverhampton", delay=None, operator_name="Avanti West Coast"),
                            _dep(3, "Crewe"), _dep(5, "Rugby"), _dep(7, "Tring")]}
    scene = board_scene(STATIONS[0], board, ["Watford Junction", "Coventry"])
    assert (scene["board"]["rows"][0]["status"], scene["board"]["rows"][0]["tone"]) == ("SCHEDULED", "dim")
    assert scene["board"]["calling"].startswith("The 21:11 Avanti service to Wolverhampton calls at")
    assert "_row" not in scene["board"]["rows"][0]
