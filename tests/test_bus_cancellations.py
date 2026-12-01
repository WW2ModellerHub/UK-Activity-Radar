from datetime import datetime, timezone

from app.collectors.bods_sx import parse_siri_sx


def situation(number, progress, start, end, line="158"):
    return f"""<PtSituationElement><SituationNumber>{number}</SituationNumber><Progress>{progress}</Progress>
<ValidityPeriod><StartTime>{start}</StartTime><EndTime>{end}</EndTime></ValidityPeriod>
<Affects><VehicleJourneys><AffectedVehicleJourney><Operator><OperatorRef>AMID</OperatorRef></Operator>
<LineRef>{line}</LineRef><OriginAimedDepartureTime>{start}</OriginAimedDepartureTime>
<Calls><Call><StopPointRef>2600LEIC1</StopPointRef><StopPointName>St Margaret's Bus Station</StopPointName></Call>
<Call><StopPointRef>2400HNK9</StopPointRef><StopPointName>The Crescent Bus Station</StopPointName></Call></Calls>
</AffectedVehicleJourney></VehicleJourneys></Affects>
<Consequences><Consequence><Condition>cancelled</Condition></Consequence></Consequences></PtSituationElement>"""


FEED = ("<Siri xmlns='http://www.siri.org.uk/siri'><ServiceDelivery><SituationExchangeDelivery><Situations>"
        + situation("a", "open", "2026-12-01T19:45:00Z", "2026-12-01T20:38:00Z")
        + situation("b", "closed", "2026-11-30T19:08:00Z", "2026-11-30T19:16:00Z", line="757")
        + "</Situations></SituationExchangeDelivery></ServiceDelivery></Siri>").encode()


def test_cancelled_journeys_are_placed_at_their_stop_and_named_for_people():
    # Cancellations carry no coordinates, so all 68 in the feed were dropped.
    known = {"2400HNK9": (52.54, -1.37)}                  # the first stop is unknown: the next one places it
    rows = parse_siri_sx(FEED, cancellation=True, stop_position=known.get,
                         now=datetime(2026, 12, 1, 19, 30, tzinfo=timezone.utc))
    assert len(rows) == 1                                 # yesterday's, closed, is left out
    row = rows[0]
    assert (row.lat, row.lon) == (52.54, -1.37)
    assert row.name == "Bus 158 cancelled"
    assert row.subtitle == "19:45 St Margaret's Bus Station → The Crescent Bus Station · AMID"
    assert row.reason == "The 19:45 from St Margaret's Bus Station is cancelled."
    assert row.details["stops"] == ["2600LEIC1", "2400HNK9"] and row.details["operator"] == "AMID"


def test_without_a_stop_lookup_or_once_over_nothing_is_shown():
    assert parse_siri_sx(FEED, cancellation=True) == []
    later = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
    assert parse_siri_sx(FEED, cancellation=True, stop_position=lambda ref: (52.5, -1.4), now=later) == []
