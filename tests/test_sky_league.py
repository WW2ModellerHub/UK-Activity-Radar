import re
from datetime import datetime, timezone

from app.models import Vehicle
from app.sky_league import _x_length, describe, league, post_text


def _air(id, name, *, type="aircraft", model=None, code=None, operator=None, alt=30000, speed=420, subtype=None, score=0, badge=None,
         status="Airborne", lat=52.5, lon=-1.5):
    return Vehicle(id=id, type=type, name=name, lat=lat, lon=lon, aircraft_model=model, aircraft_type_code=code, operator=operator,
                   altitude_ft=alt, speed=speed, speed_unit="kt", cool_subtype=subtype, cool_score=score, cool_badge=badge,
                   status=status, source="ADS-B", last_updated=datetime.now(timezone.utc))


SKY = [
    _air("aircraft:1", "RCH244", model="Boeing C-17 Globemaster III", operator="Military / special-interest aircraft",
         subtype="military-transport", score=84, badge="AIRLIFT", lat=54.6, lon=-6.0),
    _air("aircraft:2", "RAZOR11", model="Eurofighter Typhoon", operator="Royal Air Force", subtype="combat-aircraft", score=100, badge="FAST JET"),
    _air("aircraft:3", "VAJ96V", code="GL5T", alt=45000),
    _air("aircraft:4", "SIA21", model="Airbus A350-900", operator="Singapore Airlines", speed=513),
    _air("aircraft:5", "GLITCH", alt=99000, speed=4000),                     # feed errors, never the highest or fastest
    _air("aircraft:6", "TRAINER1", subtype="military-unresolved", score=40),  # military, but never the star
    *[_air(f"aircraft:r{n}", f"RYR{n}", model="Boeing 737-800", operator="Ryanair") for n in range(4)],
    _air("aircraft:g", "EZY1", operator="easyJet", status="On ground", alt=0),
    _air("sar:1", "RESCUE 100", type="sar", subtype="coastguard-aircraft", score=98),
]


def test_the_sky_league_counts_what_is_up_and_picks_believable_leaders():
    facts = league(SKY)
    assert facts["up"] == 11 and facts["rescue"] == 1          # the plane on the ground is not up
    assert facts["military"] == 3
    assert facts["star"]["name"] == "RAZOR11" and facts["star"]["badge"] == "fast jet"
    assert facts["star"]["region"] == "Central Britain"         # a broad area, never a position
    assert "lat" not in facts["star"] and "lon" not in facts["star"]
    assert facts["highest"]["name"] == "VAJ96V" and facts["highest"]["altitude_ft"] == 45000
    assert facts["fastest"]["name"] == "SIA21" and facts["fastest"]["speed_kt"] == 513
    assert facts["busiest_airline"] == {"operator": "Ryanair", "count": 4}


def test_rescue_flights_are_only_counted_and_an_empty_sky_says_so():
    facts = league([_air("sar:1", "RESCUE 100", type="sar", subtype="coastguard-aircraft", score=98)])
    assert facts["up"] == 1 and facts["rescue"] == 1 and facts["star"] is None
    empty = league([])
    assert empty["up"] == 0 and empty["star"] is None and empty["busiest_airline"] is None


def test_the_post_fits_on_x_and_names_what_each_aircraft_is():
    facts = league(SKY)
    text = post_text(facts, "20:10")
    assert text.startswith("✈️ UK sky at 20:10: 11 aircraft in the air.\n\nStar of the sky: RAZOR11, a Eurofighter Typhoon (fast jet), over Central Britain.")
    assert text.endswith("#avgeek #MilAviation") and _x_length(text) + 24 <= 280
    assert describe(facts["star"]) == "RAZOR11, a Eurofighter Typhoon (fast jet)"


def test_the_sky_page_and_card_are_served(monkeypatch):
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    import app.main as main
    monkeypatch.setattr(main.state, "all", lambda **kwargs: SKY)
    monkeypatch.setattr(main, "_sky_cache", (-1e9, {}))
    monkeypatch.setattr(main, "_sky_card", (None, b""))
    client = TestClient(main.app)
    page = client.get("/sky-now")
    assert page.status_code == 200 and "What's flying over the UK right now" in page.text
    assert "Eurofighter Typhoon" in page.text and "RESCUE 100" not in page.text
    # A new picture address each minute: X keeps a link's card for days.
    assert re.search(r'/sky-now/card\.png\?at=\d{12}"', page.text)
    assert Image.open(BytesIO(client.get("/sky-now/card.png").content)).size == (1200, 630)
    assert Image.open(BytesIO(client.get("/sky-now/card.png?fit=post").content)).size == (1200, 675)
    assert client.get("/api/sky/league").json()["post"].startswith("✈️ UK sky at ")


def test_a_bare_type_code_is_named_when_it_is_known():
    facts = league(SKY)
    assert facts["highest"]["model_name"] == "Bombardier Global 5000"   # sent as "GL5T"
    assert "GL5T" not in post_text(facts, "21:06")
    unknown = league([_air("aircraft:x", "ZZZ1", code="ZZZZ")])
    assert unknown["highest"]["model"] == "ZZZZ" and unknown["highest"]["model_name"] is None


def test_the_star_is_not_counted_again_as_the_only_military_aircraft():
    from app.share_card import sky_rows
    facts = league([SKY[0], *SKY[6:10]])     # the C-17, an unsure military trainer, Ryanair
    facts["military"] = 1
    assert "Military" not in post_text(facts, "21:00")
    assert all(row[0] != "MILITARY" for row in sky_rows(facts))
    facts["military"] = 3
    assert "Military aircraft: 3" in post_text(facts, "21:00")


def test_the_card_never_leads_with_a_bare_type_code():
    from app.share_card import sky_rows
    facts = league([_air("aircraft:x", "VJT229", code="ZZZZ", alt=41000)])
    assert ("HIGHEST", "VJT229", "41,000 ft", "good") in sky_rows(facts)


def test_a_speed_the_aircraft_cannot_do_is_not_the_fastest():
    sky = [_air("aircraft:a", "BAW1", model="Airbus A350-900", speed=560),
           _air("aircraft:c", "GBXYZ", code="C152", alt=2000, speed=951),          # a Cessna 152 at 951 knots: a bad reading
           _air("aircraft:x", "EZY9", model="Airbus A320", speed=900),             # no airliner does 900 over the ground
           _air("aircraft:t", "RAZOR1", model="Eurofighter Typhoon", subtype="combat-aircraft", speed=620)]
    assert league(sky)["fastest"]["name"] == "RAZOR1"
