"""National Rail incident records: why and where, on the trains they concern."""
from app.journey_live import add_rail_notices
from app.rail_incidents import IncidentIndex, describe, mentions, slug

RECORD = {"incident": {
    "id": "A5E369EFAAB542EE890204151633EE2F", "status": "Active", "isPlanned": False,
    "summary": "Reduced CrossCountry service on some routes today",
    "description": "<p>There is a shortage of CrossCountry train crew available today.</p><p>As a result of this, a reduced service is in operation.</p>",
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
