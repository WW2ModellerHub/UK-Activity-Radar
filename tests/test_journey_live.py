"""What is happening now on a planned journey: live buses, notices, change times and route lines."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.journey_live import add_bus_notices, add_live_buses, add_rail_notices, match_bus, strip_private
from app.rail_planner import RailPlanner
from app.transit_planner import BUS_TO_TRAIN_MINUTES, TRAIN_TO_BUS_MINUTES, TransitPlanner
from tests.test_rail_planner import TRAINS, _Store
from tests.test_transit_planner import WHEN, _buses

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
# A trip along a straight road: stops every 10 minutes, you get on at the fourth.
CALLS = [(52.50 + n * 0.01, -1.40, NOW + timedelta(minutes=10 * (n - 2)), name)
         for n, name in enumerate(["Hinckley Bus Station", "Castle Street", "Market Place", "Station Road", "Earl Shilton"])]


def _bus(lat, lon, route="7", destination="Earl Shilton", id="bus:1"):
    return SimpleNamespace(id=id, type="bus", lat=lat, lon=lon, route=route, destination=destination)


def test_the_bus_on_the_road_is_found_with_its_lateness():
    # At Castle Street (due 09:50) at 10:00: ten minutes late, two stops from yours.
    found = match_bus(CALLS, 3, "7", [_bus(52.510, -1.40)], NOW)
    assert found == {"live": True, "vehicle_id": "bus:1", "delay_minutes": 10, "early_minutes": 0, "stops_away": 2}


def test_other_buses_are_not_mistaken_for_it():
    assert match_bus(CALLS, 3, "7", [_bus(52.511, -1.40, route="8")], NOW) is None            # another route
    assert match_bus(CALLS, 3, "7", [_bus(52.541, -1.40)], NOW) is None                       # already past your stop
    assert match_bus(CALLS, 3, "7", [_bus(52.511, -1.30)], NOW) is None                       # not on this road
    assert match_bus(CALLS, 3, "7", [_bus(52.511, -1.40, destination="Hinckley Bus Station")], NOW) is None   # the other way
    # Between stops, its lateness is from where it is on that stretch: 09:55 there at 10:00.
    assert match_bus(CALLS, 3, "7", [_bus(52.515, -1.40)], NOW)["delay_minutes"] == 5
    # The trip's own bus is chosen over a later one on the same road.
    two = [_bus(52.500, -1.40, id="later"), _bus(52.520, -1.40, id="ours")]
    assert match_bus(CALLS, 3, "7", two, NOW)["vehicle_id"] == "ours"


def test_live_buses_are_only_looked_for_on_soon_leaving_legs():
    soon = {"mode": "bus", "route": "7", "departs": (NOW + timedelta(minutes=10)).isoformat(), "_calls": CALLS, "_board": 3}
    later = dict(soon, departs=(NOW + timedelta(hours=3)).isoformat())
    journeys = [{"legs": [soon]}, {"legs": [later]}]
    add_live_buses(journeys, lambda box: [_bus(52.52, -1.40)], NOW)
    assert soon["live"] and soon["delay_minutes"] == 0 and soon["stops_away"] == 1
    assert "live" not in later
    strip_private(journeys)
    assert "_calls" not in soon and "_board" not in soon


def test_bus_notices_for_the_route_near_its_stops():
    leg = {"mode": "bus", "route": "7", "path": [[52.50, -1.40], [52.53, -1.40]]}
    events = [
        SimpleNamespace(name="Castle Street stop closed", lat=52.511, lon=-1.401, details={"bus_disruption": True, "line": "7"}),
        SimpleNamespace(name="Route 8 diverted", lat=52.511, lon=-1.401, details={"bus_disruption": True, "line": "8"}),
        SimpleNamespace(name="7 diverted in Leicester", lat=52.63, lon=-1.13, details={"bus_disruption": True, "line": "7"}),
        SimpleNamespace(name="Lane closed", lat=52.511, lon=-1.401, details={}),
    ]
    journeys = [{"legs": [leg]}]
    add_bus_notices(journeys, events)
    assert leg["alerts"] == [{"text": "Castle Street stop closed", "kind": "bus"}]
    assert journeys[0]["alerts"] == 1


def test_rail_notices_and_cancellations_on_train_legs():
    legs = [{"mode": "train", "from_crs": "HNK", "to_crs": "BHM"},
            {"from_crs": "LEI", "to_crs": "NUN", "cancelled": True}]
    asked = []

    def notices(crs):
        asked.append(crs)
        return [{"category": "Train service", "text": "Lines blocked at Nuneaton"}] if crs == "NUN" else \
            [{"category": "Station", "text": "Lift out of order"}]
    journeys = [{"legs": legs}]
    add_rail_notices(journeys, notices)
    assert sorted(asked) == ["BHM", "HNK", "LEI", "NUN"]
    assert "alerts" not in legs[0]                     # a broken lift is not a train problem
    assert [row["text"] for row in legs[1]["alerts"]] == ["This train is cancelled.", "Lines blocked at Nuneaton"]
    assert journeys[0]["alerts"] == 2


def test_a_notice_about_one_train_company_goes_on_its_trains_once():
    legs = [{"mode": "train", "operator": "CrossCountry", "from_crs": "HNK", "to_crs": "NUN"},
            {"mode": "train", "operator": "West Midlands Trains", "from_crs": "NUN", "to_crs": "RUG"},
            {"mode": "train", "operator": "Avanti West Coast", "from_crs": "RUG", "to_crs": "COV"},
            {"mode": "train", "operator": "CrossCountry", "from_crs": "COV", "to_crs": "BHM"}]
    xc = {"category": "Train service", "text": "A reduced CrossCountry service is in operation on some routes.",
          "link": "https://www.nationalrail.co.uk/disruptions/reduced-xc-20261127/"}
    lines = {"category": "Train service", "text": "Lines blocked between Rugby and Coventry."}
    journeys = [{"legs": legs}]
    add_rail_notices(journeys, lambda crs: [xc, lines] if crs in {"RUG", "COV"} else [xc])
    texts = [[row["text"] for row in leg.get("alerts", [])] for leg in legs]
    assert texts[0] == [xc["text"]]                                   # the CrossCountry train, once
    assert texts[1] == [lines["text"]]                                # a problem for every company, once
    assert texts[2] == [] and texts[3] == []                          # not repeated on later legs
    assert legs[0]["alerts"][0]["link"] == xc["link"]


def test_the_national_rail_filler_is_dropped_from_notices():
    from app.station_knowledge import disruption_items
    payload = {"station_messages": [{"stationDisruptions": [{"category": "Train service", "severity": "Minor", "summary":
        'A reduced CrossCountry service is in operation on some routes. More details and the full impact to your journey can be found in the Disruptions area of the <a href="https://www.nationalrail.co.uk/disruptions/reduced-xc-20261127/">National Rail website</a>.'}]}]}
    row = disruption_items(payload)[0]
    assert row["text"] == "A reduced CrossCountry service is in operation on some routes."
    assert row["link"] == "https://www.nationalrail.co.uk/disruptions/reduced-xc-20261127/"


def test_changing_between_bus_and_train_allows_time():
    walked_from_stop = {"R:HNK": ("walk", "B:D", 4, 0, "R:HNK")}
    assert TransitPlanner._change_slack(walked_from_stop, "R:HNK") == BUS_TO_TRAIN_MINUTES >= 5
    walked_from_station = {"B:D": ("walk", "R:HNK", 4, 0, "B:D")}
    assert TransitPlanner._change_slack(walked_from_station, "B:D") == TRAIN_TO_BUS_MINUTES
    across_the_road = {"B:C": ("walk", "B:B", 2, 0, "B:C")}
    assert TransitPlanner._change_slack(across_the_road, "B:C") == 0
    assert TransitPlanner._change_slack({"B:A": ("walk_in", "B:A", 3)}, "B:A") == 0


def test_every_leg_has_a_line_for_the_map(tmp_path):
    rail = RailPlanner(_Store(tmp_path, TRAINS))
    planner = TransitPlanner(rail, _buses(tmp_path))
    result = planner.plan((52.5652, -1.4052), (52.4785, -1.8985), WHEN)
    combined = next(j for j in result["journeys"] if j["type"] == "Bus + Train")
    for leg in combined["legs"]:
        assert len(leg["path"]) >= 2, leg
    bus = next(leg for leg in combined["legs"] if leg["mode"] == "bus")
    assert bus["path"] == [[52.565, -1.405], [52.5368, -1.3712]]           # Barwell Road to Station Road
    assert bus["_calls"] and bus["_board"] == 0
    train = next(leg for leg in combined["legs"] if leg["mode"] == "train")
    assert train["from_crs"] and train["to_crs"]
