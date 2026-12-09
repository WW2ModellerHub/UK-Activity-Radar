import re
from datetime import datetime, timedelta, timezone
from io import BytesIO

from PIL import Image

from app.models import Event
from app.uk_now import POST_ROOM, _x_length, floods_board, road_facts, roads_board, weather_board

NOW = datetime(2026, 12, 5, 21, 0, tzinfo=timezone.utc)


def _event(id, type, name="", *, road=None, details=None, severity=None, subtitle="", start=None, end=None, lat=52.5, lon=-1.5):
    return Event(id=id, type=type, name=name or id, subtitle=subtitle, lat=lat, lon=lon, road=road, details=details,
                 severity=severity, start_time=start or NOW - timedelta(hours=1), end_time=end, source="test")


ROADS = [
    _event("nh:1", "incident", road="M1", details={"cause": "Accident", "delay_minutes": 35, "location": "M1 southbound J22 to J21A",
                                                   "lanes_closed": 2}),
    _event("nh:2", "incident", road="M25", details={"road_closed": True, "location": "M25 clockwise J10 to J11"}),
    _event("nh:3", "incident", road="M25", details={"cause": "Broken down vehicle", "queue_metres": 4200}),
    _event("nh:4", "road", road="M25", details={"lanes_closed": 1, "planned": True}),
    _event("nh:5", "incident", road="A14", details={"delay_minutes": 9999}),             # a feed error, never the longest
    _event("nh:6", "incident", road="A1", start=NOW + timedelta(hours=3)),             # not happening yet
    _event("nh-vms:1", "incident", road="M6", details={}),                             # a sign, not a problem
    _event("lfb:1", "incident", details={}),                                          # a fire call, not a road
    _event("bus:1", "incident", details={"bus_disruption": True}),
]


def test_the_roads_board_picks_the_worst_incident_and_believable_leaders():
    facts = road_facts(ROADS, NOW)
    assert facts["incidents"] == 4 and facts["closures"] == 1 and facts["crashes"] == 1 and facts["roadworks"] == 1
    assert facts["worst"]["road"] == "M1" and facts["worst"]["what"] == "Crash"
    assert facts["longest_delay"]["minutes"] == 35
    assert facts["longest_queue"]["metres"] == 4200 and facts["longest_queue"]["road"] == "M25"
    assert facts["busiest_road"] == {"road": "M25", "count": 3}


def test_the_roads_post_fits_on_x_and_the_card_has_four_rows():
    board = roads_board(ROADS, "21:00", NOW)
    assert board["post"].startswith("🚗 UK roads at 21:00: 5 closures and incidents on the main roads, 1 road fully closed.\n\n"
                                    "Worst: crash on the M1 southbound")
    assert board["post"].endswith("#UKtraffic #roadworks") and _x_length(board["post"]) <= POST_ROOM
    # The worst incident is also the longest delay: said once.
    assert [r["label"] for r in board["rows"]] == ["WORST INCIDENT", "FULLY CLOSED · M25", "LONGEST QUEUE · M25", "BUSIEST ROAD"]
    assert board["rows"][1]["headline"] == "M25 clockwise J10 to J11" and board["rows"][1]["detail"] == "1 road fully closed"
    assert "Fully closed: M25 clockwise J10 to J11" in board["post"]
    assert "lanes closed, delays of about 35 min" in board["post"]
    assert board["big"] == "5" and board["path"] == "/roads-now"
    assert board["small"] == "4 incidents · 1 roadworks · 1 full closure · 1 crash"


def test_a_quiet_night_with_only_roadworks_still_has_a_headline():
    works = [_event("nh:w1", "road", road="A47", details={"lanes_closed": 1, "planned": True}),
             _event("nh:w2", "road", road="M6", details={"road_closed": True, "planned": True, "location": "M6 northbound J3 to J4"})]
    board = roads_board(works, "22:00", NOW)
    assert board["big"] == "2" and board["rows"][0]["label"] == "BIGGEST CLOSURE"
    assert board["rows"][0]["headline"] == "Road closed · M6"
    assert "Biggest closure: road closed on the M6 northbound J3 to J4" in board["post"]


FLOODS = [
    _event("ea-flood:1", "flood", "River Severn at Bewdley", severity="1", details={"river": "River Severn", "county": "Worcestershire"}),
    _event("ea-flood:2", "flood", "River Severn at Upton", severity="2", details={"river": "River Severn", "county": "Worcestershire"},
           start=NOW - timedelta(minutes=10)),
    _event("ea-flood:3", "flood", "River Wye at Hereford", severity="3", details={"river": "River Wye", "county": "Herefordshire"}),
    _event("ea-flood:4", "flood", "Old warning", severity="4"),                       # no longer in force
]


def test_the_floods_board_leads_with_the_most_serious_warning():
    board = floods_board(FLOODS, "21:00")
    assert board["big"] == "3" and board["small"] == "1 severe · 1 warning · 1 alert"
    assert board["rows"][0] == {"label": "MOST SERIOUS", "headline": "River Severn at Bewdley",
                                "detail": "severe flood warning", "tone": "bad"}
    assert ("COUNTY WITH MOST", "Worcestershire") in [(r["label"], r["headline"]) for r in board["rows"]]
    assert board["post"].startswith("🌊 UK floods at 21:00: 1 severe flood warning, 1 flood warning, 1 flood alert in force.\n\n")


def test_no_floods_and_no_weather_warnings_still_make_a_card_worth_posting():
    floods = floods_board([], "21:00")
    assert floods["big"] == "0" and floods["post"].startswith("🌊 UK floods at 21:00: no flood warnings in force.")
    weather = weather_board([], "21:00")
    assert weather["big"] == "0" and weather["small"] == "All clear from the Met Office" and "no Met Office weather warnings in force" in weather["post"]


def test_the_weather_board_puts_the_worst_colour_first():
    warnings = [
        _event("metoffice:1", "weather", "Yellow • Rain", severity="Yellow"),
        _event("metoffice:2", "weather", "Amber • Wind", severity="Amber", end=NOW + timedelta(hours=10)),
        _event("metoffice:3", "weather", "Yellow • Rain", severity="Yellow"),
    ]
    board = weather_board(warnings, "21:00")
    assert board["rows"][0]["headline"] == "Amber warning: wind" and board["rows"][0]["tone"] == "bad"
    assert board["rows"][1] == {"label": "RAIN", "headline": "2 warnings", "detail": "", "tone": "late"}
    assert board["post"].startswith("⚠️ UK weather at 21:00: 1 amber, 2 yellow warnings in force.\n\nMost serious: amber warning for wind")


def test_every_board_has_a_page_a_card_and_the_cards_page_lists_them(monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    monkeypatch.setattr(main.state, "all_events", lambda *a, **k: ROADS + FLOODS)
    monkeypatch.setattr(main, "_now_cache", {})
    monkeypatch.setattr(main, "_now_cards", {})
    monkeypatch.setattr(main, "_rail_cache", (-1e9, {}))
    monkeypatch.setattr(main, "_rail_league", lambda: {"running": 1500, "percent_on_time": 86, "post": "🚆 UK rail"})
    monkeypatch.setattr(main, "_sky_now", lambda: {"up": 170, "military": 2, "post": "✈️ UK sky"})
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_did_you_know", lambda: [])
    client = TestClient(main.app)
    for path, words in (("/roads-now", "UK road incidents right now"), ("/floods-now", "Flood warnings in force"),
                        ("/weather-now", "UK weather warnings"), ("/uk-now", "The UK right now")):
        page = client.get(path)
        assert page.status_code == 200 and words in page.text and re.search(re.escape(f'{path}/card.png') + r'\?at=\d{12}"', page.text)
        assert Image.open(BytesIO(client.get(f"{path}/card.png").content)).size == (1200, 630)
        assert Image.open(BytesIO(client.get(f"{path}/card.png?fit=post").content)).size == (1200, 675)
    uk = client.get("/api/now/uk").json()
    assert [r["label"] for r in uk["rows"]] == ["TRAINS", "PLANES", "ROADS", "FLOODS"]
    assert uk["post"].startswith("🇬🇧 The UK at ") and "\n\n1,500 trains" in uk["post"] and "1,500 trains running, 86% on time" in uk["post"]
    assert client.get("/api/now/nonsense").status_code == 404
    cards = client.get("/cards")
    assert cards.status_code == 200 and "noindex" in cards.text and cards.text.count('class="share-card"') == 9
    assert "/static/cards.js" in cards.text and "x.com/intent/post" in cards.text
    # Each post links to an address of its own, so X fetches this moment's card, not one from days ago.
    assert re.search(r'data-link="[^"]*/sky-now\?at=\d{12}"', cards.text)


def test_every_post_has_the_same_layout():
    from app.rail_league import post_text as rail_post
    from app.sky_league import post_text as sky_post
    posts = [roads_board(ROADS, "21:00", NOW)["post"], floods_board(FLOODS, "21:00")["post"], weather_board([], "21:00")["post"],
             sky_post({"up": 158, "star": None, "military": 0, "highest": None, "fastest": None,
                       "busiest_airline": {"operator": "Ryanair", "count": 38}}, "21:40"),
             rail_post({"percent_on_time": 80, "worst_operator": {"operator": "Northern", "late": 9, "running": 30}}, "21:40")]
    for post in posts:
        blocks = post.split("\n\n")
        assert len(blocks) >= 2 and blocks[-1].startswith("#") and all(b.endswith(".") for b in blocks[:-1]), post


def test_a_closure_said_only_in_the_comment_counts_and_tomtom_is_left_out():
    shut = _event("nh:c1", "road", road="M1", details={"planned": True, "location": "M1 southbound J15 to J14",
                                                       "comment": "M1 Southbound J15 to J14 carriageway closure for resurfacing"})
    local = _event("tomtom:1", "incident", road="B4100", details={"road_closed": True})
    facts = road_facts([shut, local], NOW)
    assert facts["closures"] == 1 and facts["incidents"] == 0 and facts["roadworks"] == 1
    assert facts["full_closures"][0]["where"] == "M1 southbound J15 to J14"


def test_the_picture_is_drawn_again_whenever_the_words_change(monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    moments = iter([{"running": 900, "percent_on_time": 71, "clock": "20:48", "post": "old"},
                    {"running": 940, "percent_on_time": 76, "clock": "22:37", "post": "new"}])
    monkeypatch.setattr(main, "_rail_league", lambda: next(moments))
    monkeypatch.setattr(main, "_rail_cache", (-1e9, {}))
    monkeypatch.setattr(main, "_league_card", (None, b""))
    client = TestClient(main.app)
    first = client.get("/rail-now/card.png").content
    assert client.get("/api/rail/league").json()["clock"] == "20:48"
    monkeypatch.setattr(main, "_rail_cache", (-1e9, {}))      # a minute later: new facts
    assert client.get("/api/rail/league").json()["clock"] == "22:37"
    assert client.get("/rail-now/card.png").content != first   # the picture follows the words
