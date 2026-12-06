"""Route pages pick up closures and cancellations themselves, not from a report."""
from datetime import datetime

from app.rail_service_notes import RailServiceNotes
from app.route_pages import route_page
from app.route_status import route_notices, says_closed, with_cancellations
from app.timeutils import london_tz

SOU = {"name": "Southampton Central", "crs": "SOU", "lat": 50.907, "lon": -1.414, "path": "/station/southampton-central-sou"}
BMH = {"name": "Bournemouth", "crs": "BMH", "lat": 50.727, "lon": -1.864, "path": "/station/bournemouth-bmh"}
NOTICE = {"category": "Train service", "severity": "Major",
          "text": "Buses replace trains between Southampton Central and Bournemouth all day.",
          "link": "https://www.nationalrail.co.uk/engineering-works/southampton-central-20261206/"}
TRAINS = [{"depart": "10:00", "arrive": "10:45", "minutes": 45, "stops_between": 4, "operator": "South Western Railway", "train_uid": "A1"},
          {"depart": "11:00", "arrive": "11:45", "minutes": 45, "stops_between": 4, "operator": "South Western Railway", "train_uid": "A2"}]
NINE = datetime(2026, 12, 6, 9, 0, tzinfo=london_tz())


def test_closure_wording_is_recognised_and_ordinary_notices_are_not():
    for text in ("Buses replace trains between Eastleigh and Bournemouth", "Rail replacement buses are running",
                 "The line is closed between Woking and Basingstoke", "No trains will run between X and Y",
                 "All lines are blocked", "Services are suspended between Leeds and York", "Coaches will replace trains"):
        assert says_closed(text), text
    for text in ("Trains may be delayed by up to 15 minutes", "A reduced service is running", "The lift is out of order"):
        assert not says_closed(text), text


def test_only_notices_naming_the_other_end_count():
    other = {"category": "Train service", "severity": "Minor", "text": "Buses replace trains between Southampton Central and Eastleigh."}
    lift = {"category": "Station", "severity": "Normal", "text": "Lift to platform 4 at Bournemouth is out of order."}
    found = route_notices("Southampton Central", "Bournemouth", [other, NOTICE], [lift, NOTICE])
    assert [(n["at"], n["closed"]) for n in found] == [("Southampton Central", True)]
    # "Southampton" alone names Southampton Central.
    short = {"category": "Train service", "text": "Trains to Southampton are delayed."}
    assert route_notices("Southampton Central", "Bournemouth", [], [short])[0]["closed"] is False


def test_a_closure_notice_leads_the_route_page():
    notices = route_notices("Southampton Central", "Bournemouth", [NOTICE], [])
    html = route_page("https://x.test", SOU, BMH, {"trains": TRAINS}, now=NINE, notices=notices)
    assert "Check before you travel:</strong> National Rail says buses replace trains between Southampton Central and Bournemouth all day." in html
    assert "next direct train leaves" not in html and "Disrupted today" in html
    assert "Booked direct trains today" in html and "National Rail notices for this route" in html
    assert 'href="https://www.nationalrail.co.uk/engineering-works/southampton-central-20261206/"' in html
    assert 'href="/station/southampton-central-sou"' in html
    quiet = route_page("https://x.test", SOU, BMH, {"trains": TRAINS}, now=NINE)
    assert "next direct train leaves" in quiet and "National Rail notices" not in quiet


def test_live_cancellations_are_marked_and_all_cancelled_is_said():
    notes = RailServiceNotes()
    notes.cancel("A1", "2026-12-06")
    marked = with_cancellations(TRAINS, notes.get, "2026-12-06")
    assert [t.get("cancelled") for t in marked] == [True, None] and "cancelled" not in TRAINS[0]
    html = route_page("https://x.test", SOU, BMH, {"trains": marked}, now=NINE)
    assert "2 direct trains today, 1 cancelled" in html and "leaves Southampton Central at <strong>11:00</strong>" in html
    notes.cancel("A2", "2026-12-06", tiplocs=["BRANKSM"], kind="P")
    notes.cancel("A2", "2026-12-06")
    html = route_page("https://x.test", SOU, BMH, {"trains": with_cancellations(TRAINS, notes.get, "2026-12-06")}, now=NINE)
    assert "Every direct train still to run today is cancelled." in html
