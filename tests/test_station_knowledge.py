"""Station facilities from the National Rail Knowledgebase, as plain facts."""
from datetime import datetime

from app.seo_pages import station_knowledge_html
from app.station_knowledge import facts, hours_on, plain

STATION = {
    "staffingLevel": "Full Time",
    "stationAccessibility": {"stepFreeCategory": {"category": "A, Compliant step-free access to all platform(s)"},
                             "wheelchairsAvailable": True},
    "ticketBuying": {"ticketOffice": {"available": True, "openingTimes": [
        {"daysOfTheWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "openingStatus": "Specific Hours",
         "openPeriod": [{"startTime": "05:20:00.000", "endTime": "22:30:00.000"}]},
        {"daysOfTheWeek": ["Sunday"], "openingStatus": "Closed", "openPeriod": []}]}, "ticketMachinesAvailable": True},
    "toiletsAndChanging": {"toilets": {"available": True, "accessibleToiletsAvailable": True, "babyChangingAvailable": True}},
    "lifts": {"available": True, "liftsInfo": [{}, {}, {}]},
    "carParks": {"parkingSpacesAvailable": True, "numberOfSpaces": 458, "numberOfAccessibleSpaces": 19},
    "cycling": {"cycleStorageAvailable": True, "spaces": {"numberOfSpaces": 222}, "sheltered": True},
    "staffAssistance": {"helpline": {"operatorContactDetails": {"note": "<p>08000 11 33 23</p>"}}},
    "transportLinks": {"replacementBus": {"available": True, "notes": "<p>Coaches leave from the Station front.</p>"}},
}


def test_the_facts_a_traveller_asks_come_out_in_plain_words():
    rows = dict(facts(STATION, datetime(2026, 11, 25)))   # a Wednesday
    assert rows["Step-free access"] == "Step-free to all platforms"
    assert rows["Ticket office"] == "Open today 05:20–22:30"
    assert rows["Toilets"] == "Yes, including accessible, baby changing"
    assert rows["Lifts"] == "3 lifts"
    assert rows["Car park"] == "458 spaces (19 accessible)"
    assert rows["Cycle parking"] == "222 spaces, sheltered"
    assert rows["Help line"] == "08000 11 33 23"
    assert dict(facts(STATION, datetime(2026, 11, 29)))["Ticket office"] == "Closed today"   # Sunday


def test_station_page_section_and_html_notes():
    html = station_knowledge_html("Leicester", {"station": STATION})
    assert "At Leicester station" in html and "Coaches leave from the Station front." in html
    assert station_knowledge_html("Nowhere", None) == ""
    assert plain("<p>A&#160;B</p>") == "A B"
    assert hours_on([{"daysOfTheWeek": ["Monday"], "openingStatus": "24 Hours"}], "Monday") == "24 hours"


def test_official_disruption_messages_become_plain_notices_worst_first():
    from app.seo_pages import station_notices_html
    from app.station_knowledge import disruption_items
    payload = {"incidents": [{"crsCode": "BHM", "disruptions": []}], "station_messages": [{"crsCode": "BHM", "stationDisruptions": [
        {"category": "Station", "severity": "Normal", "summary": "<p>The lift serving&nbsp;platform 12 is out of order.</p>"},
        {"category": "Train service", "severity": "Minor", "summary": 'Reduced service between Crewe and Stafford. Latest information can be found in the Disruptions area of the<a href="https://www.nationalrail.co.uk/disruptions/crewe-20261125/"> National Rail website</a>. '},
        {"category": "Station", "severity": "Normal", "summary": "<p>The lift serving&nbsp;platform 12 is out of order.</p>"},
    ]}]}
    notices = disruption_items(payload)
    assert [n["category"] for n in notices] == ["Train service", "Station"]       # train first, duplicate dropped
    assert notices[0]["text"] == "Reduced service between Crewe and Stafford."
    assert notices[0]["link"] == "https://www.nationalrail.co.uk/disruptions/crewe-20261125/"
    assert notices[1]["text"] == "The lift serving platform 12 is out of order."
    assert "Disruption at Birmingham New Street now" in station_notices_html("Birmingham New Street", notices)
    assert disruption_items(None) == [] and station_notices_html("X", []) == ""


def test_operator_status_from_national_rail_drops_stale_incident_links():
    from datetime import date
    from app.line_status import official_status, with_official
    indicators = [
        {"tocCode": "LN", "tocStatus": "Custom", "tocStatusDescription": "Reduced service between Crewe and Stafford ",
         "tocServiceGroup": [{"customURL": "https://www.nationalrail.co.uk/service-disruptions/crewe-20261125/"},
                             {"customURL": "https://www.nationalrail.co.uk/service-disruptions/birmingham-new-street-20260524/"}]},
        {"tocCode": "CC", "tocStatus": "Good service", "tocStatusDescription": "Good service", "tocServiceGroup": []},
        {"tocCode": "CH", "tocStatus": "Custom", "tocStatusDescription": "Reduced service via Amersham",
         "tocServiceGroup": [{"customURL": "javascript:alert(1)"}]},
    ]
    official = official_status(indicators, date(2026, 11, 25))
    wm = official["West Midlands Trains"]
    assert wm["disrupted"] and wm["text"] == "Reduced service between Crewe and Stafford"
    assert [i["place"] for i in wm["incidents"]] == ["Crewe"]          # the May link is dropped
    assert official["Chiltern Railways"]["incidents"] == []              # never a non-https link
    rows = with_official([{"operator": "West Midlands Trains", "status": "good", "label": "Good service", "running": 40,
                           "late": 1, "cancelled": 0, "average_delay": 6, "worst": []}], official)
    assert rows[0]["status"] == "minor" and rows[0]["label"] == "Disruption"   # never "Good service" while disrupted
    assert any(r["operator"] == "Chiltern Railways" for r in rows)            # listed even with no live trains


def test_a_train_message_about_somewhere_far_away_is_left_off_the_station() -> None:
    """Hinckley showed "Trains between Ely and Cambridge may be delayed" (CrossCountry serves both)."""
    from app.station_knowledge import disruption_items
    places = {"ely": (52.3912, 0.2671), "cambridge": (52.1943, 0.1374), "nuneaton": (52.5264, -1.4637),
              "hinckley": (52.5364, -1.3720)}
    locate = lambda name: places.get(name.strip().lower())
    here = {"name": "Hinckley", "lat": 52.5364, "lon": -1.3720}
    far = {"category": "Train service", "severity": "Minor", "description": "P2 #Cambridge",
           "summary": "Trains between Ely and Cambridge may de delayed or revised."}
    near = {"category": "Train service", "severity": "Minor", "description": "#Nuneaton",
            "summary": "Trains between Nuneaton and Leicester may be delayed."}
    unknown = {"category": "Train service", "severity": "Minor", "summary": "Some trains may be busier than usual."}
    lift = {"category": "Station", "severity": "Normal", "summary": "The lift to platform 2 is out of order."}
    payload = {"incidents": [], "station_messages": [{"crsCode": "HNK", "stationDisruptions": [far, near, unknown, lift]}]}
    texts = [row["text"] for row in disruption_items(payload, here=here, locate=locate)]
    assert not any("Ely" in t for t in texts)
    assert any("Nuneaton" in t for t in texts)
    assert any("busier" in t for t in texts)
    assert any("lift" in t for t in texts)
    # The station itself named: always kept. Without a location, nothing is dropped.
    named = {**far, "summary": "Trains between Ely and Cambridge, and at Hinckley, may be delayed."}
    assert disruption_items({"station_messages": [{"stationDisruptions": [named]}]}, here=here, locate=locate)
    assert disruption_items({"station_messages": [{"stationDisruptions": [far]}]})
