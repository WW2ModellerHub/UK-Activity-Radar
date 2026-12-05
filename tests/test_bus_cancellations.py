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


from types import SimpleNamespace

from app.bus_cancellations import CancelledJourneys, mark_board, mark_legs
from app.transit_planner import TransitPlanner


def cancelled_158():
    return SimpleNamespace(details={"cancellation": True, "line": "158",
                                    "calls": [["2600LEIC1", "2026-12-01T19:45:00+00:00"], ["2400HNK9", "2026-12-01T20:38:00+00:00"]]})


def test_a_cancelled_journey_shows_on_the_board_and_not_every_bus_on_the_route():
    rows = [{"route": "158", "scheduled": "2026-12-01T19:45:00+00:00", "status": "Live • scheduled", "live_vehicle_id": "bus:1"},
            {"route": "158", "scheduled": "2026-12-01T20:15:00+00:00", "status": "scheduled"},
            {"route": "48", "scheduled": "2026-12-01T19:45:00+00:00", "status": "scheduled"}]
    mark_board(rows, ["2600LEIC1"], CancelledJourneys([cancelled_158()]))
    assert rows[0]["status"] == "Cancelled" and rows[0]["cancelled"] and "live_vehicle_id" not in rows[0]
    assert rows[1]["status"] == "scheduled" and rows[2]["status"] == "scheduled"


def test_a_planned_bus_that_is_cancelled_says_so_and_its_journey_goes_below_ones_that_run():
    journeys = [
        {"departs": "a", "legs": [{"mode": "bus", "route": "158", "departs": "2026-12-01T19:45:00+00:00", "_board_stop": "2600LEIC1"}]},
        {"departs": "b", "legs": [{"mode": "bus", "route": "158", "departs": "2026-12-01T20:15:00+00:00", "_board_stop": "2600LEIC1"}]},
    ]
    mark_legs(journeys, CancelledJourneys([cancelled_158()]))
    assert [j["departs"] for j in journeys] == ["b", "a"]
    gone = journeys[1]["legs"][0]
    assert gone["cancelled"] and gone["alerts"][0] == {"text": "This bus is cancelled", "kind": "bus", "cancellation": True}
    assert "cancelled" not in journeys[0]


def test_the_planner_rides_through_a_stop_to_avoid_but_never_boards_or_leaves_there():
    # Trip T: A -> B -> C. Trip U: B -> C, earlier. B is closed.
    hops = [(600, 610, "B:A", "B:B", "T", 0, 1), (605, 612, "B:B", "B:C", "U", 0, 1), (611, 620, "B:B", "B:C", "T", 1, 2)]
    steps = TransitPlanner._scan(iter(hops), {"B:A": 0}, {"B:C": 0}, {}, 590, blocked={"B:B"})
    rides = [step for step in steps if step[0] == "ride"]
    assert len(rides) == 1 and rides[0][1] == "T"           # straight through on T, no change at B
    assert TransitPlanner._scan(iter(hops), {"B:B": 0}, {"B:C": 0}, {}, 590, blocked={"B:B"}) is None


def test_disruptions_that_block_journey_planners_name_their_stops_for_the_time_they_apply(monkeypatch):
    from datetime import datetime, timezone
    from app.collectors.bods_sx import parse_siri_sx
    import app.main as main
    feed = b"""<Siri xmlns='http://www.siri.org.uk/siri'><ServiceDelivery><SituationExchangeDelivery><Situations>
<PtSituationElement><SituationNumber>x</SituationNumber><Summary>Stop closed</Summary>
<ValidityPeriod><StartTime>2026-12-01T08:00:00Z</StartTime><EndTime>2026-12-05T18:00:00Z</EndTime></ValidityPeriod>
<Consequences><Consequence><Affects><StopPoints><AffectedStopPoint><StopPointRef>2400HNK9</StopPointRef><StopPointName>The Crescent</StopPointName>
<Location><Longitude>-1.37</Longitude><Latitude>52.54</Latitude></Location></AffectedStopPoint></StopPoints></Affects>
<Blocking><JourneyPlanner>true</JourneyPlanner></Blocking></Consequence></Consequences></PtSituationElement>
</Situations></SituationExchangeDelivery></ServiceDelivery></Siri>"""
    rows = parse_siri_sx(feed)
    assert rows[0].details["blocked_stops"] == ["2400HNK9"]
    monkeypatch.setattr(main.state, "all_events", lambda *a, **k: rows)
    assert main._blocked_bus_stops(datetime(2026, 12, 2, 12, tzinfo=timezone.utc)) == {"2400HNK9"}
    assert main._blocked_bus_stops(datetime(2026, 12, 6, 12, tzinfo=timezone.utc)) == set()


def test_disruptions_are_fetched_every_5_minutes_and_cancellations_every_poll(monkeypatch):
    # The 4.8 MB disruptions feed every minute was about 7 GB a day.
    import app.collectors.bods_sx as sx
    clock = {"now": 0.0}
    monkeypatch.setattr(sx.time, "monotonic", lambda: clock["now"])
    asked = []
    settings = SimpleNamespace(bods_api_key="k", bods_disruptions_url="disruptions", bods_cancellations_url="cancellations",
                               bods_sx_poll_seconds=60)
    state = SimpleNamespace(set_source=lambda status: None, replace_events_for_source=lambda source, rows: None)
    collector = sx.BODSSXCollector(settings, state)
    collector._get = lambda url: asked.append(url) or b"<Siri/>"
    polls = {"n": 0}

    def wait(seconds):
        polls["n"] += 1
        clock["now"] += seconds
        if polls["n"] >= 11:
            collector._stop.set()
    collector._stop = SimpleNamespace(is_set=lambda: polls["n"] >= 11, set=lambda: None, wait=wait)
    collector._run()
    assert asked.count("cancellations") == 11
    assert asked.count("disruptions") == 3                  # at 0, 5 and 10 minutes
