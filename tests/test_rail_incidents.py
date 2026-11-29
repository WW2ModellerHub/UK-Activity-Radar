"""National Rail incident records: why and where, on the trains they concern."""
from app.journey_live import add_rail_notices
from app.rail_incidents import IncidentIndex, describe, mentions, slug

RECORD = {"incident": {
    "id": "A5E369EFAAB542EE890204151633EE2F", "status": "Active", "isPlanned": False,
    "summary": "Reduced CrossCountry service on some routes today",
    "description": "<p>There is a shortage of CrossCountry train crew available today.</p><p>As a result of this, a reduced service is in operation.</p>"
                   "<h4><strong>Ticket flexibility:</strong></h4><p>If your train is cancelled, you will be able to travel on an alternative service operated by any other participating train company, either two hours before or two hours after.</p>"
                   "<p>For further information and guidance please contact your train company or speak to a member of railway staff.</p>"
                   "<h4><strong>Compensation:</strong></h4><p>You may be entitled to compensation if you experience a delay.</p>",
    "affectedOperators": [{"tocCode": "XC", "tocName": "CrossCountry"}],
    "affectedRoutes": [{"routeDetails": "<p>Between Leeds and Bristol Temple Meads, and also between Birmingham New Street and Cardiff Central / Plymouth</p>"}],
    "startDateTime": "2026-11-27T17:44:00.000+00:00",
    "disruptionLinks": [{"uri": "https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/", "label": "Incident detail page"}]}}
PLANNED = {"incident": {
    "id": "B1", "status": "Active", "isPlanned": True, "summary": "Engineering works at Gloucester",
    "description": "<p>Buses replace trains.</p>", "affectedRoutes": [{"routeDetails": "Between Cheltenham Spa and Gloucester"}],
    "startDateTime": "2026-11-01T00:00:00+00:00", "endDateTime": "2026-12-31T00:00:00+00:00"}}
INDICATORS = [{"tocCode": "XC", "tocName": "CrossCountry", "tocServiceGroup": [
    {"currentDisruption": "A5E369EFAAB542EE890204151633EE2F", "customURL": "https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/"},
    {"currentDisruption": "B1", "customURL": "https://www.nationalrail.co.uk/service-disruptions/gloucester-20260305/"}]},
    {"tocCode": "LM", "tocName": "West Midlands Railway", "tocServiceGroup": []}]


def test_an_incident_says_what_why_and_where():
    incident = describe(RECORD)
    assert incident["summary"] == "Reduced CrossCountry service on some routes today"
    assert incident["cause"] == "There is a shortage of CrossCountry train crew available today."
    assert incident["routes"].startswith("Between Leeds and Bristol Temple Meads")
    assert incident["link"] == "https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/"
    assert slug("https://www.nationalrail.co.uk/disruptions/reduced-xc-20261127/") == "reduced-xc-20261127"
    assert mentions(incident["routes"], ["Hinckley", "Birmingham New Street"]) and not mentions(incident["routes"], ["Leicester"])
    assert describe({"incident": {"summary": "Old", "status": "Cleared"}}) is None


def test_journey_legs_get_the_incidents_that_concern_them():
    fetched = []

    def fetch(ident):
        fetched.append(ident)
        return {"A5E369EFAAB542EE890204151633EE2F": RECORD, "B1": PLANNED}[ident]
    index = IncidentIndex(INDICATORS, fetch)
    legs = [{"mode": "train", "operator": "CrossCountry", "from": "Hinckley", "to": "Nuneaton", "towards": "Birmingham New Street",
             "from_crs": "HNK", "to_crs": "NUN", "departs": "2026-11-29T10:38:00+00:00"},
            {"mode": "train", "operator": "West Midlands Trains", "from": "Nuneaton", "to": "Rugby", "towards": "London Euston",
             "from_crs": "NUN", "to_crs": "RUG", "departs": "2026-11-29T10:57:00+00:00"},
            {"mode": "train", "operator": "CrossCountry", "from": "Birmingham New Street", "to": "Cardiff Central",
             "from_crs": "BHM", "to_crs": "CDF", "departs": "2026-11-29T12:00:00+00:00"}]
    station = {"category": "Train service", "text": "A reduced CrossCountry service is in operation on some routes.",
               "link": "https://www.nationalrail.co.uk/disruptions/reduced-xc-20261127/"}
    journeys = [{"legs": legs}]
    add_rail_notices(journeys, lambda crs: [station] if crs == "NUN" else [], incidents=index)
    note = legs[0]["alerts"][0]
    assert note["text"] == "Reduced CrossCountry service on some routes today"
    assert note["why"] == "There is a shortage of CrossCountry train crew available today."
    assert note["where"].startswith("Between Leeds") and note["link"].endswith("/reduced-xc-20261127/")
    assert "alerts" not in legs[1]                     # West Midlands Trains: not their problem
    assert "alerts" not in legs[2]                     # the same incident, already shown on this journey
    assert sorted(fetched) == ["A5E369EFAAB542EE890204151633EE2F", "B1"]
    assert journeys[0]["alerts"] == 1


def test_a_company_incident_needs_its_routes_to_name_the_leg():
    index = IncidentIndex(INDICATORS, lambda ident: {"A5E369EFAAB542EE890204151633EE2F": RECORD, "B1": PLANNED}[ident])
    elsewhere = {"mode": "train", "operator": "CrossCountry", "from": "Derby", "to": "Sheffield", "towards": "Newcastle",
                 "from_crs": "DBY", "to_crs": "SHF", "departs": "2026-11-29T10:00:00+00:00"}
    gloucester = {"mode": "train", "operator": "CrossCountry", "from": "Cheltenham Spa", "to": "Gloucester",
                  "from_crs": "CNM", "to_crs": "GCR", "departs": "2027-01-10T10:00:00+00:00"}
    add_rail_notices([{"legs": [elsewhere, gloucester]}], lambda crs: [], incidents=index)
    assert "alerts" not in elsewhere                   # its routes do not name Derby, Sheffield or Newcastle
    assert "alerts" not in gloucester                  # planned works over by then


def test_what_your_ticket_lets_you_do():
    incident = describe(RECORD)
    assert incident["ticket"] == ("If your train is cancelled, you will be able to travel on an alternative service operated by any other "
                                  "participating train company, either two hours before or two hours after. "
                                  "You may be entitled to compensation if you experience a delay.")
    assert incident["cause"] == "There is a shortage of CrossCountry train crew available today."


def test_an_incident_for_several_companies_gives_each_its_own_routes():
    from app.rail_incidents import routes_for
    record = {"incident": {"id": "S1", "status": "Active", "summary": "Disruption between Crewe and Stafford",
              "description": "<p>Emergency services are on the track.</p>",
              "affectedRoutes": [{"routeDetails": "<p>Avanti West Coast between Glasgow Central and London Euston</p>"
                                  "<p>CrossCountry between Manchester Piccadilly and Bristol Temple Meads</p>"
                                  "<p>London Northwestern Railway between Crewe and Stafford</p>"}]}}
    incident = describe(record)
    assert routes_for(incident, "CrossCountry") == "CrossCountry between Manchester Piccadilly and Bristol Temple Meads"
    assert routes_for(incident, "Avanti West Coast") == "Avanti West Coast between Glasgow Central and London Euston"
    index = IncidentIndex([{"tocCode": "XC", "tocName": "CrossCountry", "tocServiceGroup": [{"currentDisruption": "S1"}]},
                           {"tocCode": "VT", "tocName": "Avanti West Coast", "tocServiceGroup": [{"currentDisruption": "S1"}]}],
                          lambda ident: record)
    xc = {"mode": "train", "operator": "CrossCountry", "from": "Crewe", "to": "Stafford", "departs": "2026-11-29T10:00:00+00:00"}
    vt = {"mode": "train", "operator": "Avanti West Coast", "from": "Stafford", "to": "London Euston", "departs": "2026-11-29T11:00:00+00:00"}
    add_rail_notices([{"legs": [xc]}, {"legs": [vt]}], lambda crs: [], incidents=index)
    assert "alerts" not in xc                         # Crewe-Stafford is on London Northwestern's line, not CrossCountry's
    assert vt["alerts"][0]["where"] == "Avanti West Coast between Glasgow Central and London Euston"


def test_a_journey_on_a_later_day_says_a_problem_now_may_be_over():
    from datetime import date
    index = IncidentIndex(INDICATORS, lambda ident: {"A5E369EFAAB542EE890204151633EE2F": RECORD, "B1": PLANNED}[ident])
    tomorrow = {"mode": "train", "operator": "CrossCountry", "from": "Hinckley", "to": "Leicester", "towards": "Birmingham New Street",
                "from_crs": "HNK", "to_crs": "LEI", "departs": "2026-11-30T07:30:00+00:00"}
    today = dict(tomorrow, departs="2026-11-29T11:30:00+00:00")
    add_rail_notices([{"legs": [tomorrow]}, {"legs": [today]}], lambda crs: [], incidents=index, today=date(2026, 11, 29))
    assert tomorrow["alerts"][0]["now_only"] is True                 # crew shortage today, no end date: may be over tomorrow
    assert "now_only" not in today["alerts"][0]
    # Planned works: shown on a later day only when they are on then.
    works = {"mode": "train", "operator": "CrossCountry", "from": "Cheltenham Spa", "to": "Gloucester",
             "from_crs": "CNM", "to_crs": "GCR", "departs": "2026-12-05T10:00:00+00:00"}
    add_rail_notices([{"legs": [works]}], lambda crs: [], incidents=index, today=date(2026, 11, 29))
    assert works["alerts"][0]["text"] == "Engineering works at Gloucester" and "now_only" not in works["alerts"][0]
