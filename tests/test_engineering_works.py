from __future__ import annotations

import json
from datetime import date

from app.engineering_works import area_board, areas_on, national_board, weekend_days
from app.schedule_store import ScheduleStore
from app.uk_now import POST_ROOM, _x_length

DAY = date(2026, 12, 6)   # a Sunday


def _bus(store, uid, operator, calls, origin, destination, *, days="0000001"):
    with store._connect() as conn:
        conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,signalling_id,atoc_code,
                   train_category,origin_name,destination_name,source,locations_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, "2026-12-01", "2026-12-31", days, "N", "0B00", operator, "BR", origin, destination, "SCHEDULE",
             json.dumps([{"tiploc_code": t, "departure": c} for t, c in calls])))


def _store(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with store._connect() as conn:
        conn.executemany("INSERT INTO tiplocs(tiploc,crs,description,lat,lon) VALUES(?,?,?,?,?)", [
            ("ESTLGH", "ESL", "EASTLEIGH", 50.969, -1.35), ("SOTON", "SOU", "SOUTHAMPTON CENTRAL", 50.907, -1.414),
            ("BOMO", "BMH", "BOURNEMOUTH", 50.727, -1.864), ("SOTPKWY", "SOA", "SOUTHAMPTON AIRPORT PKWY", 50.950, -1.363),
            ("LESTER", "LEI", "LEICESTER", 52.631, -1.125), ("MKTHRBR", "MHR", "MARKET HARBOROUGH", 52.479, -0.912),
            ("BOMOJN", None, "BOURNEMOUTH JN", None, None),
        ])
    for n in range(5):
        _bus(store, f"B1000{n}", "SW", [("ESTLGH", f"0{n}15"), ("SOTPKWY", f"0{n}25"), ("SOTON", f"0{n}40"), ("BOMOJN", f"0{n}55"), ("BOMO", f"1{n}10")],
             "EASTLEIGH", "BOURNEMOUTH")
    _bus(store, "B20000", "XC", [("SOTON", "1200"), ("BOMO", "1300")], "SOUTHAMPTON CENTRAL", "BOURNEMOUTH")
    _bus(store, "B20001", "SW", [("SOTON", "1400"), ("ESTLGH", "1420")], "SOUTHAMPTON CENTRAL", "EASTLEIGH")
    _bus(store, "B30000", "EM", [("LESTER", "2300"), ("MKTHRBR", "2345")], "LEICESTER", "MARKET HARBOROUGH")
    _bus(store, "B40000", "EM", [("LESTER", "0900"), ("MKTHRBR", "0945")], "LEICESTER", "MARKET HARBOROUGH", days="0000010")
    store.ensure_replacement_index()
    with store._connect() as conn:     # built for "today": rebuild for the test's day
        store._rebuild_replacement_index_on(conn, "2026-12-05")
    return store


def test_buses_that_share_stations_are_one_area_named_like_national_rail(tmp_path):
    areas = areas_on(_store(tmp_path), [DAY])
    assert [(a["name"], a["buses"]) for a in areas] == [
        ("Southampton Central, Bournemouth and Eastleigh", 7), ("Leicester and Market Harborough", 1)]
    south = areas[0]
    assert south["key"] == "sou" and south["operators"] == ["South Western Railway", "CrossCountry"]
    assert (south["first"], south["last"]) == ("00:15", "14:20")
    assert south["routes"][0] == {"between": ["Bournemouth", "Eastleigh"], "buses": 5}
    assert [s["crs"] for s in south["stations"]] == ["SOU", "BMH", "ESL", "SOA"]     # a junction is not a station


def test_the_national_card_and_post(tmp_path):
    areas = areas_on(_store(tmp_path), [DAY])
    board = national_board(areas, "07:00", [DAY], topic="engineering", path="/engineering-today")
    assert board["big"] == "8" and board["small"] == "2 areas · 6 stations"
    assert board["rows"][0]["label"] == "SOUTH WESTERN RAILWAY AND CROSSCOUNTRY"
    assert board["rows"][0]["headline"] == "Southampton Central, Bournemouth and Eastleigh"
    assert board["post"].startswith("🚧 Rail engineering today (Sun 6 Dec): buses replace trains in 2 areas, 8 replacement buses booked.\n\n"
                                    "Southampton Central, Bournemouth and Eastleigh: 7 buses, South Western Railway and CrossCountry.")
    assert board["list"][0]["href"] == "/engineering-today/sou" and _x_length(board["post"]) <= POST_ROOM


def test_a_weekend_card_says_which_days(tmp_path):
    saturday = date(2026, 12, 5)
    assert weekend_days(date(2026, 12, 3)) == [saturday, DAY] and weekend_days(DAY) == [DAY]
    areas = areas_on(_store(tmp_path), [saturday, DAY])
    leicester = next(a for a in areas if a["key"] == "lei")
    assert leicester["buses"] == 2
    board = national_board(areas, "18:00", [saturday, DAY], topic="weekend", path="/engineering-weekend")
    assert "this weekend (Sat 5 Dec to Sun 6 Dec)" in board["post"]
    south = area_board(next(a for a in areas if a["key"] == "sou"), "18:00", [saturday, DAY], topic="weekend", path="/engineering-weekend")
    assert "Sunday only" in south["post"]


def test_the_reply_card_says_more_than_the_notice(tmp_path):
    area = areas_on(_store(tmp_path), [DAY])[0]
    stops = {"SOU": [{"description": "Blechynden Terrace, north side of the station"}]}
    board = area_board(area, "07:00", [DAY], topic="engineering", path="/engineering-today", stops=stops)
    assert board["path"] == "/engineering-today/sou" and board["big"] == "7"
    assert [r["label"] for r in board["rows"]] == ["4 STATIONS", "BUSIEST ROUTE", "TRAIN COMPANIES", "BUSES LEAVE · SOUTHAMPTON CENTRAL"]
    post = board["post"]
    assert post.startswith("🚌 Sun 6 Dec: 7 replacement buses, 00:15 to 14:20.\n\n"
                           "At Southampton Central, buses leave from Blechynden Terrace, north side of the station.")
    assert board["more"].startswith("🚌 More detail.\n\n"
                                    "Trains affected: South Western Railway and CrossCountry.\n\nBusiest: Bournemouth to Eastleigh, 5 buses")
    assert post.endswith("#railreplacement") and _x_length(post) <= POST_ROOM


def test_pages_cards_and_reply_cards_on_the_cards_page(tmp_path, monkeypatch):
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    import app.main as main
    store = _store(tmp_path)
    real = areas_on(store, [DAY])
    monkeypatch.setattr("app.engineering_works.areas_on", lambda _store, days: real)
    monkeypatch.setattr(main.schedules, "ready", lambda: True)
    monkeypatch.setattr(main, "_now_cache", {})
    monkeypatch.setattr(main, "_now_cards", {})
    monkeypatch.setattr(main, "_area_boards", {})
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_rail_now", lambda: {"running": 900, "percent_on_time": 80, "post": "🚆 UK rail"})
    monkeypatch.setattr(main, "_sky_now", lambda: {"up": 150, "military": 0, "post": "✈️ UK sky"})
    client = TestClient(main.app)
    page = client.get("/engineering-today")
    assert page.status_code == 200 and 'href="/engineering-today/sou"' in page.text
    area = client.get("/engineering-today/sou")
    assert area.status_code == 200 and "Buses replace trains: Southampton Central, Bournemouth and Eastleigh" in area.text
    assert Image.open(BytesIO(client.get("/engineering-today/sou/card.png?fit=post").content)).size == (1200, 675)
    assert Image.open(BytesIO(client.get("/engineering-today/card.png").content)).size == (1200, 630)
    gone = client.get("/engineering-today/zzz", follow_redirects=False)
    assert gone.status_code == 302 and gone.headers["location"] == "/engineering-today"
    assert "Southampton Central" in client.get("/engineering-today/esl").text      # a station in the area finds it
    cards = client.get("/cards").text
    assert "Reply: Southampton Central, Bournemouth and Eastleigh (today)" in cards and "Follow-up reply" in cards and "/engineering-today/sou/card.png" in cards


def test_separate_works_that_only_meet_at_one_station_stay_apart(tmp_path):
    store = _store(tmp_path)
    with store._connect() as conn:
        conn.executemany("INSERT INTO tiplocs(tiploc,crs,description,lat,lon) VALUES(?,?,?,?,?)",
                         [("PMTH", "PMH", "PORTSMOUTH HARBOUR", 50.797, -1.108), ("FAREHAM", "FRM", "FAREHAM", 50.853, -1.178)])
    for n in range(2):
        _bus(store, f"P5000{n}", "SN", [("PMTH", f"0{n}00"), ("FAREHAM", f"0{n}20"), ("SOTON", f"0{n}50")], "PORTSMOUTH HARBOUR", "SOUTHAMPTON CENTRAL")
    with store._connect() as conn:
        store._rebuild_replacement_index_on(conn, "2026-12-05")
    names = [a["name"] for a in areas_on(store, [DAY])]
    assert "Fareham, Portsmouth Harbour and Southampton Central" in names
    assert "Southampton Central, Bournemouth and Eastleigh" in names


def test_a_long_bus_stop_note_is_cut_and_all_day_is_said_plainly():
    from app.engineering_works import _short_stop, _when
    note = ("Rail replacement buses/coaches during engineering works will depart from the north side of the station, "
            "on Blechynden Terrace. Please allow extra time.")
    assert _short_stop(note) == "the north side of the station, on Blechynden Terrace"
    assert _short_stop("Outside the main entrance on Station Road.") == "Outside the main entrance on Station Road"
    assert _short_stop("Replacement buses depart from the Station forecourt.") == "the station forecourt"
    assert _when({"first": "00:01", "last": "23:59"}) == "all day" and _when({"first": "08:40", "last": "23:45"}) == "08:40 to 23:45"


def test_finding_the_works_at_a_station_from_the_cards_page(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    real = areas_on(_store(tmp_path), [DAY])
    monkeypatch.setattr("app.engineering_works.areas_on", lambda _store, days: real)
    monkeypatch.setattr(main.schedules, "ready", lambda: True)
    for name, value in (("_now_cache", {}), ("_now_cards", {}), ("_area_boards", {})):
        monkeypatch.setattr(main, name, value)
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_rail_now", lambda: {"running": 900, "percent_on_time": 80, "post": "🚆 UK rail"})
    monkeypatch.setattr(main, "_sky_now", lambda: {"up": 150, "military": 0, "post": "✈️ UK sky"})
    client = TestClient(main.app)
    cards = client.get("/cards").text
    assert 'action="/cards/engineering"' in cards and 'href="#engineering"' in cards and 'id="engineering"' in cards
    found = client.get("/cards/engineering?q=eastleigh").text
    assert "Engineering works at eastleigh today" in found and found.count('class="share-card"') == 1
    assert "Reply: Southampton Central, Bournemouth and Eastleigh (today)" in found and "Copy follow-up" in found
    assert client.get("/cards/engineering?q=ESL").text.count('class="share-card"') == 1
    every = client.get("/cards/engineering").text
    assert every.count('class="share-card"') == 3           # the national card and both areas
    none = client.get("/cards/engineering?q=Penzance").text
    assert "No engineering works at Penzance today" in none and "<li>Leicester and Market Harborough</li>" in none


def test_a_station_page_links_to_the_works_around_it():
    from datetime import datetime

    from app.seo_pages import engineering_html
    from app.timeutils import london_tz
    today = datetime.now(london_tz()).date().isoformat()
    html = engineering_html("Eastleigh", [{"day": today, "buses": 12, "first": "08:00", "last": "20:00", "between": []}], [], "ESL")
    assert 'href="/engineering-today/esl"' in html
    assert "/engineering-" not in engineering_html("Eastleigh", [{"day": "2099-01-01", "buses": 1}], [], "ESL")
