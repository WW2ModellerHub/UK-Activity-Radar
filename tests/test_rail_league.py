import re
from app.rail_league import _x_length, league, place, post_text


def _op(name, running, late, average=10, cancelled=0, worst=()):
    return {"operator": name, "running": running, "late": late, "cancelled": cancelled, "average_delay": average, "worst": list(worst)}


OPERATORS = [
    _op("CrossCountry", 51, 38, 23, worst=[{"id": "nr:1V56", "name": "1V56", "destination": "PLYMOUTH", "delay_minutes": 110}]),
    _op("Northern", 168, 61, 11, cancelled=4, worst=[{"id": "nr:2B11", "name": "2B11", "destination": "LEEDS", "delay_minutes": 31}]),
    _op("Elizabeth line", 42, 0, 0),
    _op("Greater Anglia", 62, 3, 7),
    _op("Lumo", 3, 3, 40),                      # too few trains to be called the worst
    _op("Broken feed", 30, 1, 9, worst=[{"id": "nr:9Z99", "name": "9Z99", "delay_minutes": 1400}]),
]
HOTSPOTS = [{"from": "DIDCOT PARKWAY", "to": "SMETHWICK GALTON BDG L.L.", "late": 14, "average_delay": 18},
            {"from": "LEEDS", "to": "YORK", "late": 3, "average_delay": 9}]


def test_the_league_names_the_worst_and_best_with_enough_trains_to_judge():
    facts = league(OPERATORS, HOTSPOTS)
    assert facts["worst_operator"]["operator"] == "CrossCountry" and facts["worst_operator"]["percent_late"] == 75
    assert facts["best_operator"]["operator"] == "Elizabeth line"
    assert facts["biggest_delay"] == {"id": "nr:1V56", "train": "1V56", "operator": "CrossCountry", "destination": "Plymouth", "minutes": 110}
    assert facts["worst_stretch"]["from"] == "Didcot Parkway" and facts["worst_stretch"]["to"] == "Smethwick Galton Bridge"
    assert facts["most_cancelled"] == {"operator": "Northern", "cancelled": 4}
    running = sum(o["running"] for o in OPERATORS)
    assert facts["percent_on_time"] == round(100 * (running - 106 - 4) / running)


def test_one_or_two_cancellations_are_not_a_headline_and_nothing_running_says_nothing():
    assert league([_op("A", 20, 2, cancelled=2)], [])["most_cancelled"] is None
    empty = league([], [])
    assert empty["percent_on_time"] is None and empty["worst_operator"] is None and empty["worst_stretch"] is None


def test_the_post_fits_on_x_with_its_link_and_drops_the_least_important_first():
    facts = league(OPERATORS, HOTSPOTS)
    text = post_text(facts, "19:25")
    assert text.startswith("🚆 UK rail at 19:25: ") and text.endswith("#UKRail #trainspotting")
    assert _x_length(text) + 24 <= 280
    assert "Worst: CrossCountry, 38 of 51 trains late" in text and "Biggest delay: 1V56 to Plymouth, 110 min" in text
    # A long stretch name pushes out the cancellations and the stretch, never the worst operator.
    facts["worst_stretch"]["from"] = "A very long station name indeed " * 3
    shorter = post_text(facts, "19:25")
    assert _x_length(shorter) + 24 <= 280 and "Worst: CrossCountry" in shorter and "Most cancelled" not in shorter


def test_station_names_are_tidied_for_people():
    assert place("SMETHWICK GALTON BDG L.L.") == "Smethwick Galton Bridge"
    assert place("LICHFIELD TRENT VALLEY HL") == "Lichfield Trent Valley"
    assert place("Milton Keynes Central") == "Milton Keynes Central"
    # Depots and yards, as the TV showed them raw: "Crewe C.s. (l&nwr Site)".
    assert place("CREWE C.S. (L&NWR SITE)") == "Crewe CS (L&NWR Site)"
    assert place("DERBY R.T.C.(NETWORK RAIL)") == "Derby RTC"
    assert place("MOSSEND LOCO HOLDING SDGS") == "Mossend Loco Holding Sidings"
    assert place("TYSELEY L.M.D.") == "Tyseley LMD"
    assert place("MADELEY (STAFFS)") == "Madeley (Staffs)"
    assert place("TOWER HILL L.T.") == "Tower Hill"
    assert place("ST. PANCRAS INTERNATIONAL") == "St Pancras International"
    assert place("NEVILLE HILL T&R.S.M.D") == "Neville Hill T&RSMD"


def test_the_page_and_its_card_are_served(monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    monkeypatch.setattr(main, "_operator_status_rows", lambda: OPERATORS)
    monkeypatch.setattr(main, "_delay_hotspot_rows", lambda: HOTSPOTS)
    monkeypatch.setattr(main, "_league_card", (None, b""))
    monkeypatch.setattr(main, "_rail_cache", (-1e9, {}))
    client = TestClient(main.app)
    page = client.get("/rail-now")
    assert page.status_code == 200 and "UK train delays right now" in page.text
    assert "CrossCountry" in page.text and "Smethwick Galton Bridge" in page.text
    assert re.search(r'/rail-now/card\.png\?at=\d{12}"', page.text) and 'name="robots" content="index' in page.text
    card = client.get("/rail-now/card.png")
    assert card.status_code == 200 and card.content.startswith(b"\x89PNG")
    body = client.get("/api/rail/league").json()
    assert body["post"].startswith("🚆 UK rail at ") and body["worst_operator"]["operator"] == "CrossCountry"


def test_the_league_picture_for_a_post_is_16_by_9(monkeypatch):
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    import app.main as main
    monkeypatch.setattr(main, "_operator_status_rows", lambda: OPERATORS)
    monkeypatch.setattr(main, "_delay_hotspot_rows", lambda: HOTSPOTS)
    monkeypatch.setattr(main, "_league_card", (None, b""))
    monkeypatch.setattr(main, "_rail_cache", (-1e9, {}))
    client = TestClient(main.app)
    assert Image.open(BytesIO(client.get("/rail-now/card.png").content)).size == (1200, 630)   # link previews
    assert Image.open(BytesIO(client.get("/rail-now/card.png?fit=post").content)).size == (1200, 675)


def test_a_stretch_with_one_end_missing_is_not_the_worst_stretch():
    from app.rail_league import league
    hotspots = [{"from": "PBRO", "to": "", "late": 30, "average_delay": 20},
                {"from": "Wellingborough", "to": "Derby", "late": 5, "average_delay": 9}]
    stretch = league([], hotspots)["worst_stretch"]
    assert stretch["from"] == "Wellingborough" and stretch["to"] == "Derby"
