from __future__ import annotations

import json
from datetime import date, datetime

from app.rail_specials import describe, passing_near, public, specials_on
from app.schedule_store import ScheduleStore
from app.timeutils import london_tz

DAY = date(2026, 12, 6)   # a Sunday


def _add(store, uid, headcode, operator, locations, *, days="1111111", stp="P", source="SCHEDULE"):
    with store._connect() as conn:
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,signalling_id,atoc_code,source,locations_json)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (uid, "2026-12-01", "2026-12-31", days, stp, headcode, operator, source, json.dumps(locations)),
        )


def _store(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as conn:
        conn.executemany("INSERT INTO tiplocs(tiploc,description,lat,lon) VALUES(?,?,?,?)", [
            ("CREWE", "CREWE", 53.0890, -2.4330), ("HLFD", "HELLIFIELD", 54.0108, -2.2276),
            ("CARLILE", "CARLISLE", 54.8906, -2.9334), ("SETTLEJ", "SETTLE JN", 54.0590, -2.2850),
            ("LESTER", "LEICESTER", 52.6313, -1.1253), ("NOTTM", "NOTTINGHAM", 52.9470, -1.1460),
        ])
    tour = [{"tiploc_code": "CREWE", "departure": "0812", "public_departure": "0812"},
            {"tiploc_code": "SETTLEJ", "pass": "0951"},
            {"tiploc_code": "HLFD", "arrival": "1001", "departure": "1005", "public_departure": "1005"},
            {"tiploc_code": "CARLILE", "arrival": "1214", "public_arrival": "1214"}]
    _add(store, "W10001", "1Z86", "WR", tour)
    _add(store, "W10002", "5Z86", "WR", [{"tiploc_code": "CARLILE", "departure": "1240"},
                                          {"tiploc_code": "HLFD", "arrival": "1430"}])
    # A franchised extra on its own route is not a tour.
    _add(store, "E10003", "1Z10", "EM", [{"tiploc_code": "LESTER", "departure": "0900"},
                                          {"tiploc_code": "NOTTM", "arrival": "0935"}])
    # A railtour cancelled for today does not show.
    _add(store, "L10004", "1Z40", "LS", [{"tiploc_code": "LESTER", "departure": "0700"},
                                          {"tiploc_code": "NOTTM", "arrival": "0740"}])
    _add(store, "L10004", "1Z40", "LS", [], stp="C")
    # Runs on weekdays only.
    _add(store, "L10005", "1Z41", "LS", tour, days="1111100")
    return store


def test_the_days_specials_are_the_charters_not_the_franchised_extras(tmp_path):
    specials = specials_on(_store(tmp_path), DAY)
    assert [(s["headcode"], s["kind"]) for s in specials] == [("1Z86", "railtour"), ("5Z86", "empty coaches")]
    tour = specials[0]
    assert tour["operator"] == "West Coast Railways" and tour["origin"] == "Crewe" and tour["destination"] == "Carlisle"
    assert (tour["departs"], tour["arrives"]) == ("08:12", "12:14")
    assert describe(tour) == "Railtour by West Coast Railways, often steam"
    assert describe(tour, steam_live=True) == "Steam railtour by West Coast Railways"
    assert [s["name"] for s in public(tour)["stops"]] == ["Crewe", "Hellifield", "Carlisle"]   # Settle Jn is only passed


def test_passing_near_gives_the_closest_point_and_its_booked_time(tmp_path):
    specials = specials_on(_store(tmp_path), DAY)
    near = passing_near(specials, 54.07, -2.28, 10)        # Settle
    assert [s["headcode"] for s in near] == ["1Z86", "5Z86"]
    assert near[0]["near"]["name"] == "Settle Junction" and near[0]["near"]["time"] == "09:51" and near[0]["near"]["passes"]
    assert passing_near(specials, 51.5, -0.1, 25) == []      # nothing near London
    later = datetime(2026, 12, 6, 13, 0, tzinfo=london_tz())
    assert [s["headcode"] for s in passing_near(specials, 54.07, -2.28, 10, after=later)] == ["5Z86"]


def test_the_steam_board_lists_the_tours_and_says_steam_only_when_seen(tmp_path):
    from app.uk_now import POST_ROOM, _x_length, steam_board
    specials = specials_on(_store(tmp_path), DAY)
    board = steam_board(specials, "07:30", "today (Sun 6 Dec)")
    assert board["big"] == "1" and board["path"] == "/steam-today" and board["small"] == "1 stock or engine move"
    assert board["rows"] == [{"label": "08:12 · 1Z86", "headline": "Crewe to Carlisle",
                              "detail": "West Coast Railways", "tone": "good"}]
    assert board["post"].startswith("🚂 Steam and specials today (Sun 6 Dec): 1 special train, often steam-hauled.\n\n"
                                    "08:12 Crewe to Carlisle, West Coast Railways.")
    assert board["post"].endswith("#steam #railtour #trainspotting") and _x_length(board["post"]) <= POST_ROOM
    assert "calls at Hellifield" in board["list"][0]["detail"]
    seen = steam_board(specials, "09:00", "today", frozenset({"W10001"}))
    assert seen["rows"][0]["detail"] == "West Coast Railways · steam now" and seen["small"].startswith("1 running as steam")
    quiet = steam_board([], "07:30", "today")
    assert quiet["big"] == "0" and "no railtours booked" in quiet["post"]


def test_spotters_who_tick_steam_get_one_morning_heads_up(tmp_path):
    from app.commute_alerts import specials_morning_alert
    specials = specials_on(_store(tmp_path), DAY)
    spotter = {"lat": 54.07, "lon": -2.28, "radius_miles": 10, "kinds": ["steam"]}
    morning = datetime(2026, 12, 6, 8, 5, tzinfo=london_tz())
    alert = specials_morning_alert(specials, spotter, morning)
    assert alert["title"] == "Railtour by West Coast Railways, often steam near you today"
    assert alert["body"] == "09:51 Settle Junction: Crewe to Carlisle" and alert["key"] == "specials:2026-12-06"
    assert alert["url_path"] == "/steam-today"
    assert specials_morning_alert(specials, {**spotter, "kinds": ["military"]}, morning) is None
    assert specials_morning_alert(specials, spotter, datetime(2026, 12, 6, 7, 0, tzinfo=london_tz())) is None
    assert specials_morning_alert(specials, {**spotter, "lat": 51.5, "lon": -0.1}, morning) is None


def test_the_api_page_and_card(tmp_path, monkeypatch):
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    import app.main as main
    specials = specials_on(_store(tmp_path), DAY)
    monkeypatch.setattr(main, "_specials_today", lambda: specials)
    monkeypatch.setattr(main, "_now_cache", {})
    monkeypatch.setattr(main, "_now_cards", {})
    client = TestClient(main.app)
    body = client.get("/api/rail/specials").json()
    assert [s["headcode"] for s in body["specials"]] == ["1Z86", "5Z86"] and "near" not in body
    assert body["specials"][0]["stops"][1] == {"name": "Hellifield", "time": "10:05"} and body["specials"][0]["steam"] is False
    assert client.get("/api/rail/specials?lat=40&lon=0").status_code == 400
    page = client.get("/steam-today")
    assert page.status_code == 200 and "Crewe to Carlisle" in page.text and "calls at Hellifield" in page.text
    assert Image.open(BytesIO(client.get("/steam-today/card.png?fit=post").content)).size == (1200, 675)
    assert client.get("/api/now/steam").json()["topic"] == "steam"


def test_a_station_page_names_the_specials_passing_through():
    from app.seo_pages import _specials_html
    html = _specials_html("Settle", [{"origin": "Crewe", "destination": "Carlisle", "kind": "railtour", "operator": "West Coast Railways",
                                      "near": {"time": "09:51", "name": "Settle Junction", "passes": True}}])
    assert "Steam and specials near Settle today" in html and "09:51" in html and "passes Settle Junction" in html
    assert _specials_html("Settle", []) == ""


def test_a_tour_booked_twice_shows_once_and_a_shuttle_is_one_route(tmp_path):
    from app.uk_now import steam_board
    store = _store(tmp_path)
    # The same tour again under a short-notice id, retimed: the newer one stands.
    _add(store, "V20001", "1Z86", "WR", [{"tiploc_code": "CREWE", "departure": "0830"},
                                          {"tiploc_code": "CARLILE", "arrival": "1230"}], source="VSTP")
    for n, (a, b, t) in enumerate([("LESTER", "NOTTM", "1100"), ("NOTTM", "LESTER", "1200"), ("LESTER", "NOTTM", "1300")]):
        _add(store, f"T3000{n}", f"1Z5{n}", "TY", [{"tiploc_code": a, "departure": t}, {"tiploc_code": b, "arrival": t[:2] + "40"}])
    specials = specials_on(store, DAY)
    assert [s["departs"] for s in specials if s["headcode"] == "1Z86"] == ["08:30"]
    board = steam_board(specials, "10:00", "today", now=datetime(2026, 12, 6, 13, 0, tzinfo=london_tz()))
    assert board["big"] == "4" and board["small"].startswith("on 2 routes")
    # Crewe to Carlisle has finished by 13:00: the shuttle still running comes first.
    assert board["rows"][0]["label"] == "FROM 11:00 · 3 RUNS" and board["rows"][0]["headline"] == "Leicester to Nottingham"
    assert board["rows"][0]["detail"] == "Vintage Trains · return"
    assert "11:00 Leicester to Nottingham and back, Vintage Trains (3 runs)" in board["post"]
