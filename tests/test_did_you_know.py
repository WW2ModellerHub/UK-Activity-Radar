from __future__ import annotations

from datetime import date

from app.did_you_know import live_facts, station_facts
from app.uk_now import POST_ROOM, _x_length

YEAR = "2025-26"


def _usage():
    stations = {}
    for i in range(40):
        stations[f"S{i:02d}"] = {"name": f"Station {i}", "region": "London" if i < 5 else "Wales", "district": "Somewhere",
                                 "usage": {"2019-20": 2_000_000 + i * 10_000, YEAR: 50_000_000 // (i + 1)},
                                 "interchanges": 1_000_000 - i * 1000, "rank": i + 1}
    stations["HWV"] = {"name": "Heathrow Terminal 5 (Rail Station Only)", "region": "London", "district": "Hillingdon",
                       "usage": {"2019-20": 1_000_000, YEAR: 40_000_000}, "interchanges": 0, "rank": 3}
    stations["RDS"] = {"name": "Reddish South", "region": "North West", "district": "Stockport",
                       "usage": {"2019-20": 300, YEAR: 94}, "interchanges": 0, "rank": 42}
    return {"latest": YEAR, "ranked": 42, "stations": stations}


def test_station_facts_are_true_to_the_figures_and_fit_on_x():
    facts = {f["key"]: f for f in station_facts(_usage(), date(2026, 12, 6))}
    assert set(facts) == {"busiest-station", "quietest-station", "fastest-growing", "biggest-fall", "busiest-interchange",
                          "half-of-all-journeys", "station-of-the-day"}
    busiest = facts["busiest-station"]
    assert busiest["big"] == "50.0 million" and busiest["post"].startswith(
        "💡 Did you know? Station 0 is Britain's busiest station: 50.0 million entries and exits in 2025-26.")
    quiet = facts["quietest-station"]
    assert quiet["big"] == "94" and "Reddish South: just 94 entries and exits" in quiet["post"] and "fewer than 2 a week" in quiet["post"]
    assert facts["fastest-growing"]["rows"][0]["headline"] == "Heathrow Terminal 5"       # '(Rail Station Only)' dropped
    assert facts["fastest-growing"]["big"] == "+3,900%"
    for fact in facts.values():
        assert fact["eyebrow"] == "DID YOU KNOW?" and fact["path"] == f"/did-you-know/{fact['key']}"
        assert _x_length(fact["post"]) <= POST_ROOM and fact["post"].endswith("#DidYouKnow #UKRail")
        assert fact["source"] and fact["rows"]
    # Each fact about one station says which, so the TV map goes there.
    assert facts["busiest-interchange"]["crs"] == "S00" and "Station 0" in facts["busiest-interchange"]["lede"]
    assert all(facts[k].get("crs") for k in ("busiest-station", "quietest-station", "fastest-growing", "biggest-fall", "busiest-interchange"))


def test_the_station_of_the_day_changes_each_day():
    picks = {station_facts(_usage(), date(2026, 12, d))[-1]["small"] for d in range(1, 15)}
    assert len(picks) > 3


def test_live_facts_and_missing_data_is_left_out():
    sky = {"up": 262, "military": 3, "highest": {"name": "LXJ485", "model_name": None, "altitude_ft": 43000},
           "fastest": {"name": "AAL80", "speed_kt": 534}, "busiest_airline": {"operator": "Ryanair", "count": 46}}
    facts = {f["key"]: f for f in live_facts(sky=sky, rail={"running": 632, "percent_on_time": 90}, routes=[], steam=None, engineering=None)}
    assert set(facts) == {"highest-plane", "busiest-airline", "trains-now"}
    assert "LXJ485 at 43,000 ft, 8.1 miles up" in facts["highest-plane"]["post"] and "1.5 times the height of Everest" in facts["highest-plane"]["post"]
    assert "doing 615 mph" in facts["highest-plane"]["post"]
    assert "about 1 in 6 planes over the UK is Ryanair: 46 of 262" in facts["busiest-airline"]["post"]
    assert live_facts(sky=None, rail=None, routes=None, steam=None, engineering=None) == []


def test_pages_cards_and_the_cards_section(monkeypatch):
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    import app.main as main
    monkeypatch.setattr(main, "_dyk_cache", (-1e9, []))
    monkeypatch.setattr(main, "_now_cache", {})
    monkeypatch.setattr(main, "_now_cards", {})
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_rail_now", lambda: {"running": 900, "percent_on_time": 80, "post": "🚆 UK rail"})
    monkeypatch.setattr(main, "_sky_now", lambda: {"up": 150, "military": 0, "post": "✈️ UK sky"})
    client = TestClient(main.app)
    index = client.get("/did-you-know")
    assert index.status_code == 200 and 'href="/did-you-know/busiest-station"' in index.text
    page = client.get("/did-you-know/quietest-station")
    assert page.status_code == 200 and "Did you know?" in page.text and "Office of Rail and Road" in page.text
    assert Image.open(BytesIO(client.get("/did-you-know/busiest-station/card.png?fit=post").content)).size == (1200, 675)
    assert client.get("/did-you-know/nonsense", follow_redirects=False).status_code == 302
    cards = client.get("/cards").text
    assert 'id="didyouknow"' in cards and "/did-you-know/trains-now/card.png" in cards
    assert client.get("/api/did-you-know").json()[0]["key"] == "busiest-station"


def test_the_busiest_station_in_each_nation():
    usage = _usage()
    usage["stations"]["GLC"] = {"name": "Glasgow Central", "region": "Scotland", "district": "Glasgow", "usage": {YEAR: 30_000_000}, "rank": 5}
    usage["stations"]["EDB"] = {"name": "Edinburgh", "region": "Scotland", "district": "Edinburgh", "usage": {YEAR: 25_000_000}, "rank": 6}
    facts = {f["key"]: f for f in station_facts(usage, date(2026, 12, 6))}
    nations = facts["busiest-per-nation"]
    assert [(r["label"], r["headline"]) for r in nations["rows"]] == [("ENGLAND", "Station 0"), ("SCOTLAND", "Glasgow Central"),
                                                                      ("WALES", "Station 5")]
    scotland = facts["busiest-in-scotland"]
    assert scotland["post"].startswith("💡 Did you know? Glasgow Central is the busiest station in Scotland: 30.0 million")
    assert "Next: Edinburgh (25.0 million)" in scotland["post"] and scotland["post"].endswith("#DidYouKnow #ScotRail")
    assert facts["busiest-in-wales"]["rows"][0]["headline"] == "Station 5"
    for fact in facts.values():
        assert _x_length(fact["post"]) <= POST_ROOM


def test_the_longest_journey_from_the_timetable():
    from types import SimpleNamespace

    from app.popular_routes import longest_trips
    def trip(code, op, a, b, start, end, n=10):
        return SimpleNamespace(headcode=code, operator=op, origin=a, destination=b,
                               stops=[(f"X{i}", None if i == 0 else start + i, start + i if i < n - 1 else None, None) for i in range(n - 1)]
                               + [("END", end, None, None)])
    trips = [trip("1S25", "Caledonian Sleeper", "London Euston", "Fort William", 21 * 60 + 15, 35 * 60 + 2, 20),
             trip("1S25", "Caledonian Sleeper", "London Euston", "Fort William", 21 * 60 + 15, 35 * 60 + 2, 20),
             trip("1V60", "CrossCountry", "Aberdeen", "Penzance", 8 * 60 + 20, 21 * 60 + 47, 40),
             trip("2A10", "Northern", "Leeds", "York", 9 * 60, 9 * 60 + 25)]
    longest = longest_trips(trips)
    assert [t["origin"] for t in longest] == ["London Euston", "Aberdeen", "Leeds"]      # each route once
    assert longest[0]["minutes"] == 827 and longest[0]["depart"] == "21:15" and longest[0]["arrive"] == "11:02"
    fact = live_facts(sky=None, rail=None, routes=None, steam=None, engineering=None, longest=longest)[0]
    assert fact["key"] == "longest-journey" and fact["big"] == "13h 47m"
    assert fact["post"].startswith("💡 Did you know? The longest train journey you can make in Britain today without changing is "
                                   "London Euston to Fort William: 13h 47m, leaving at 21:15.")
    assert "Longest by day: Aberdeen to Penzance, 13h 27m" in fact["post"]
    assert _x_length(fact["post"]) <= POST_ROOM
