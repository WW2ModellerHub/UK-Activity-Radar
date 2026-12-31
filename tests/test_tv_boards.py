from datetime import datetime

from app.tv_boards import STATIONS, BoardLookups, board_scene, league_scene, ranks, stations_now


def _dep(minutes, dest, delay=0, **kw):
    return {"minutes": minutes, "scheduled": f"21:{10 + minutes:02d}", "destination": dest, "platform": "4",
            "delay_minutes": delay, "operator_name": "Avanti West Coast", **kw}


def test_a_big_station_s_departures_are_a_card_like_the_others():
    board = {"departures": [_dep(-2, "GONE"), _dep(1, "MANCHESTER PICCADILLY"), _dep(4, "Birmingham New Street", delay=7,
             expected="2026-12-13T21:21:00+00:00"), _dep(6, "Glasgow Central", cancelled=True, status="Cancelled"),
             _dep(9, "Northampton"), _dep(12, "Liverpool Lime Street", delay=None)]}
    scene = board_scene(STATIONS[0], {**board, "read_at": 1_000_000}, ["Stafford", "Crewe", "Stockport"])
    rows = scene["list"]
    assert scene["kind"] == "board" and scene["why"] == "Next trains from London Euston" and "board" not in scene
    assert rows[0]["main"] == "21:11  Manchester Piccadilly"                       # past trains go
    assert rows[0]["sub"] == "Platform 4 · On time · Avanti · calls at Stafford, Crewe, Stockport" and rows[0]["value"] == ""
    assert (rows[1]["value"], rows[1]["tone"]) == ("21:21", "late") and "Expected 21:21" in rows[1]["sub"]
    assert rows[2]["tone"] == "bad" and "Cancelled" in rows[2]["sub"]
    assert rows[4]["sub"] == "Platform 4 · Avanti"                                 # no live report: no guess
    assert scene["stats"][0] == {"value": "1 min", "label": "to Manchester Piccadilly, platform 4", "leaves": 1_000_060}
    assert scene["stats"][1] == {"value": "2", "label": "of the next 5 running late", "tone": "late"}
    assert len(scene["stats"]) == 2 and scene["zoom"] < 13           # no arrivals given; wide enough to see trains come in


def test_the_board_names_its_trains_and_says_what_is_next_in_and_out():
    board = {"departures": [_dep(-3, "Leeds", delay=5, headcode="1P89", expected="2026-12-13T21:12:00+00:00"),
                            _dep(-6, "Hull", delay=1, headcode="2R33"), _dep(4, "London Kings Cross", headcode="1Y92"),
                            _dep(6, "Scarborough", headcode="1E99"), _dep(9, "Harrogate", headcode="bus")],
             "arrivals": [_dep(-2, "York", origin="NEWCASTLE"), _dep(3, "York", origin="SALTBURN", delay=4,
                                                                    expected="2026-12-13T21:17:00+00:00")]}
    scene = board_scene(STATIONS[9], board, ["LEEDS"], at=2_000_000)
    rows = scene["list"]
    # a late train still at its platform stays on the board; one long gone does not
    assert [r["main"].split("  ")[1] for r in rows] == ["Leeds", "London Kings Cross", "Scarborough", "Harrogate"]
    assert rows[0]["sub"].startswith("1P89 · Platform 4") and rows[3]["sub"].startswith("Platform 4")
    assert "calls at" not in rows[0]["sub"]                              # the only stop is where it is going
    assert scene["headcodes"] == ["1P89", "1Y92", "1E99"]
    assert scene["stats"][0] == {"value": "2 min", "label": "to Leeds, platform 4", "leaves": 2_000_120}
    assert scene["stats"][2] == {"value": "21:17", "label": "next arrival, from Saltburn"}


def test_a_quiet_board_is_not_worth_a_scene():
    assert board_scene(STATIONS[0], {"departures": [_dep(1, "Crewe")]}) is None
    assert board_scene(STATIONS[0], None) is None


def test_the_board_tours_the_big_stations_through_the_day():
    a, b = stations_now(datetime(2026, 12, 13, 21, 0)), stations_now(datetime(2026, 12, 13, 21, 10))
    assert len(a) == 2 and a[0] != a[1] and a != b


def test_the_league_ranks_the_day_so_far_and_says_who_moved():
    today = [{"operator": f"Op{i}", "trains": 500 + i, "on_time": 500 - i * 20, "cancelled": 0} for i in range(8)]
    before = ranks(today) | {"Op0": 2, "Op1": 1}
    scene = league_scene(today, before)
    league = scene["list"]
    assert [r["main"] for r in league[:2]] == ["1. Op0", "2. Op1"] and len(league) == 7
    assert league[0]["sub"] == "500 trains · ▲ up 1" and league[1]["sub"] == "501 trains · ▼ down 1" and league[2]["sub"] == "502 trains"
    assert league[0]["value"] == "100.0%" and scene["stay"] and scene["why"].startswith("Op0 lead today")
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


def test_the_calling_points_go_under_the_top_train():
    board = {"departures": [_dep(-3, "Gone"), _dep(1, "Wolverhampton", delay=None), _dep(3, "Crewe"), _dep(5, "Rugby"), _dep(7, "Tring")]}
    scene = board_scene(STATIONS[0], board, ["Watford Junction", "Milton Keynes", "Rugby", "Coventry", "Birmingham International",
                                             "Sandwell", "Bilston", "Wolverhampton"])
    assert scene["list"][0]["main"].endswith("Wolverhampton")
    assert scene["list"][0]["sub"].endswith("calls at Watford Junction, Milton Keynes, Rugby, Coventry, Birmingham International, Sandwell…")


def test_buses_name_their_busiest_routes_when_the_feed_has_no_operators():
    from types import SimpleNamespace
    from app.tv import PLACES, _bus_scene, bus_national_scene
    city = PLACES[0]
    buses = [SimpleNamespace(lat=city["lat"], lon=city["lon"], operator=None, route=str(i % 3 + 1)) for i in range(12)]
    scene = _bus_scene(city, buses)
    assert scene["list_title"] == "Busiest routes" and scene["list"][0] == {"main": "Route 1", "sub": "", "value": "4 buses", "tone": ""}
    assert scene["stats"][2] == {"value": "Route 1", "label": "busiest, 4 buses"}
    assert bus_national_scene(buses) is None                                   # too few to be the whole country
    country = bus_national_scene(buses * 20)
    assert country["layers"] == "b" and country["zoom"] <= 6.5 and country["list"][0]["main"] == city["place"]


def test_watch_live_goes_to_the_stream(monkeypatch):
    from app import main, tv_server
    from tests.test_seo_pages import _client
    client = _client(monkeypatch)
    monkeypatch.setattr(tv_server.tv_youtube, "video_id", "abcDEF12345")
    r = client.get("/live", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://www.youtube.com/watch?v=abcDEF12345"
    monkeypatch.setattr(tv_server.tv_youtube, "video_id", None)
    from dataclasses import replace
    monkeypatch.setattr(main, "settings", replace(main.settings, youtube_video_id="", youtube_channel_id=""))
    assert client.get("/live", follow_redirects=False).headers["location"] == "/tv"


def test_each_train_says_when_it_goes_so_the_screen_can_drop_it_once_gone():
    # A board read a few minutes before its card was shown listed trains
    # that had already left, and "17 min to Gourock" for one long gone.
    board = {"read_at": 1_000_000, "departures": [
        _dep(1, "Crewe"), _dep(4, "Rugby", delay=7, expected="2026-12-13T21:21:00+00:00"),
        _dep(6, "Glasgow Central", cancelled=True, status="Cancelled"), _dep(9, "Northampton", platform=None)]}
    rows = board_scene(STATIONS[0], board)["list"]
    assert [r["leaves"] for r in rows] == [1_000_060, 1_000_660, 1_000_360, 1_000_540]   # a late train goes when it is expected
    assert [r.get("next") for r in rows] == ["to Crewe, platform 4", "to Rugby, platform 4", None, "to Northampton"]


def test_a_station_card_s_list_says_when_each_train_goes():
    from app.tv import _with_board
    scene = {"place": "London", "station": "London Liverpool Street", "list": []}
    _with_board(scene, {"read_at": 1_000_000, "departures": [
        {"scheduled": "16:43", "destination": "Cheshunt", "minutes": 4},
        {"scheduled": "16:45", "destination": "Shoeburyness", "minutes": 6, "delay_minutes": 7, "expected": "16:52"}]})
    assert [r["leaves"] for r in scene["list"]] == [1_000_240, 1_000_780]


def test_board_lookups_read_each_station_once_and_stop_when_a_build_has_waited_long_enough():
    clock = [0.0]
    reads = []

    def read(crs):
        reads.append(crs)
        clock[0] += 12.0                         # a slow morning: 12 seconds a board
        return {"departures": [crs]}
    boards = BoardLookups(read, fresh=120, budget=20, clock=lambda: clock[0], wall=lambda: 5_000 + clock[0])
    boards.start()
    assert boards("KGX") == {"departures": ["KGX"], "read_at": 5_000.0}
    assert boards("KGX")["read_at"] == 5_000.0 and reads == ["KGX"]      # read once, not once a scene
    assert boards("EUS")["departures"] == ["EUS"]                         # 24 seconds spent now
    assert boards("MAN") is None and reads == ["KGX", "EUS"]              # the rest wait for the next build
    boards.start()
    assert boards("MAN")["departures"] == ["MAN"]
    clock[0] += 200
    boards.start()
    assert boards("KGX")["read_at"] == 5_236.0 and boards("EUS")["read_at"] == 5_248.0   # two minutes on: read again
    assert boards("MAN")["read_at"] == 5_024.0                            # over budget: the last copy, not nothing
    assert boards("") is None
