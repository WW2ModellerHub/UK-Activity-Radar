"""When GTFS-RT fails and SIRI-VM stands in, every bus is still one marker, with its route.

Seen live: the server swapped between the two feeds every few minutes. SIRI-VM
named each bus "bus:{operator}:{fleet number}" and GTFS-RT "bus:{fleet
number}", so every bus was on the map twice (18,720 held for 9,400 buses), and
the GTFS-RT polls between put "Bus" back on buses SIRI-VM had a route for.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.collectors import bods as bods_module
from app.collectors.bods import BODSCollector, RouteFill, same_ids_as_gtfs
from app.models import Vehicle
from app.state import LiveState


def _bus(id, ref, route=None, lat=52.534, lon=-1.412, operator=None, destination=None):
    return Vehicle(id=id, type="bus", name=f"Bus {route}" if route else "Bus",
                   subtitle=f"To {destination}" if destination else "DfT BODS GTFS-RT",
                   lat=lat, lon=lon, route=route, operator=operator, destination=destination, vehicle_ref=ref,
                   source="DfT Bus Open Data Service", last_updated=datetime.now(timezone.utc))


def _gtfs():
    return [_bus("bus:4552", "4552"),
            _bus("bus:3006", "3006", "6", lat=52.543, lon=-1.448),
            _bus("bus:3105_-_YH75_RUW", "3105_-_YH75_RUW", lat=52.524, lon=-1.467)]


def _siri():
    return [_bus("bus:AMID:4552", "4552", "158", operator="AMID", destination="National Dairies"),
            _bus("bus:AMNO:3006", "3006", "6", lat=52.543, lon=-1.448, operator="AMNO", destination="George Eliot Hospital"),
            _bus("bus:SCNH:YH75RUW", "YH75RUW", "48", lat=52.524, lon=-1.467, operator="SCNH", destination="Coventry")]


class _Polls:
    """Stands in for the poll loop's wait: one poll per item, then stop."""

    def __init__(self, polls):
        self.left = polls

    def is_set(self):
        return self.left <= 0

    def wait(self, _seconds):
        self.left -= 1

    def set(self):
        self.left = 0


def _run(polls, monkeypatch, state=None):
    state = state or LiveState()
    collector = BODSCollector(SimpleNamespace(bods_api_key="k", bods_max_age_seconds=300, bods_poll_seconds=15), state)
    collector.fill_routes_in_background = lambda vehicles: None      # no look-ups over the network
    queue, current = list(polls), {}

    def fetch():
        mode, buses = queue.pop(0)
        current["buses"] = buses()
        return b"x", "x", mode
    collector._fetch = fetch
    monkeypatch.setattr(bods_module, "parse_bods_payload", lambda payload, content_type: current["buses"])
    monkeypatch.setattr(bods_module, "parse_siri_predictions_from_payload", lambda *_: [])
    collector._stop = _Polls(len(polls))
    collector._run()
    return collector, state


def _buses(state):
    return {v.id: v for v in state.all() if v.type == "bus"}


def test_siri_standing_in_for_gtfs_puts_each_bus_on_the_map_once(monkeypatch):
    _, state = _run([("gtfs-rt", _gtfs), ("siri-vm", _siri)], monkeypatch)
    buses = _buses(state)
    assert set(buses) == {"bus:4552", "bus:3006", "bus:3105_-_YH75_RUW"}
    assert buses["bus:4552"].route == "158" and buses["bus:3105_-_YH75_RUW"].route == "48"


def test_gtfs_back_after_siri_keeps_the_routes_siri_gave(monkeypatch):
    collector, state = _run([("gtfs-rt", _gtfs), ("siri-vm", _siri), ("gtfs-rt", _gtfs)], monkeypatch)
    buses = _buses(state)
    assert set(buses) == {"bus:4552", "bus:3006", "bus:3105_-_YH75_RUW"}
    assert (buses["bus:4552"].route, buses["bus:4552"].name) == ("158", "Bus 158")
    assert buses["bus:4552"].destination == "National Dairies"
    assert buses["bus:3105_-_YH75_RUW"].route == "48"
    assert collector.feed_stats["gtfs_polls"] == 2 and collector.feed_stats["siri_fallbacks"] == 1


def test_a_bus_one_feed_names_differently_is_not_left_behind_when_the_feed_changes(monkeypatch):
    gone = lambda: [*_gtfs(), _bus("bus:777", "777", lat=53.0, lon=-1.0)]              # off the road by the next poll
    stranger = lambda: [*_siri(), _bus("bus:XYZ:Q9", "Q9", "12", lat=54.0, lon=-1.5)]  # a ref GTFS-RT writes otherwise
    _, state = _run([("gtfs-rt", gone), ("siri-vm", stranger)], monkeypatch)
    assert "bus:777" not in _buses(state) and "bus:Q9" in _buses(state)
    _, state = _run([("gtfs-rt", gone), ("siri-vm", stranger), ("gtfs-rt", _gtfs)], monkeypatch)
    assert set(_buses(state)) == {"bus:4552", "bus:3006", "bus:3105_-_YH75_RUW"}


def test_siri_ids_follow_gtfs_ids_only_where_they_are_clearly_the_same_bus():
    gtfs_ids = {"bus:4555", "bus:4555~2", "bus:3105_-_YH75_RUW", "bus:0337_-_YX25_OFJ"}
    buses = [_bus("bus:AMID:4555", "4555"),               # shared number: plain id, then told apart by place
             _bus("bus:SCNH:YH75RUW", "YH75RUW"),         # the registration names one GTFS-RT bus
             _bus("bus:SCNH:YH75RUW2", "YH75 RUW"),       # a second bus claiming it keeps its own id
             _bus("bus:KBUS:NEW1", "NEW1")]               # unknown to GTFS-RT
    same_ids_as_gtfs(buses, gtfs_ids)
    assert [b.id for b in buses] == ["bus:4555", "bus:3105_-_YH75_RUW", "bus:YH75 RUW", "bus:NEW1"]


def test_a_routeless_bus_on_screen_gets_its_route_as_soon_as_its_area_is_answered():
    """Opening the map over Hinckley, every bus said "Bus" until the next poll after the look-up."""
    state = LiveState()
    bus = _bus("bus:2319", "2319", lat=52.54, lon=-1.37)
    state.upsert(bus)
    siri = (b'<?xml version="1.0" encoding="UTF-8"?><Siri xmlns="http://www.siri.org.uk/siri" version="2.0">'
            b'<ServiceDelivery><VehicleMonitoringDelivery><VehicleActivity><RecordedAtTime>2026-12-21T06:16:00Z</RecordedAtTime>'
            b'<MonitoredVehicleJourney><PublishedLineName>158</PublishedLineName><OperatorRef>AMID</OperatorRef>'
            b'<DestinationName>National Dairies</DestinationName><VehicleLocation><Longitude>-1.371</Longitude>'
            b'<Latitude>52.541</Latitude></VehicleLocation><VehicleRef>2319</VehicleRef></MonitoredVehicleJourney>'
            b'</VehicleActivity></VehicleMonitoringDelivery></ServiceDelivery></Siri>')
    collector = BODSCollector(SimpleNamespace(bods_api_key="k", bods_siri_url="https://example.invalid/datafeed/"), state)
    collector._session = SimpleNamespace(get=lambda url, **_: SimpleNamespace(
        content=siri, headers={"content-type": "application/xml"}, raise_for_status=lambda: None))
    collector._routeless = [(bus.id, bus.lat, bus.lon)]
    collector._ask_area(RouteFill.cell_of(bus.lat, bus.lon))
    live = state.get("bus:2319")
    assert (live.route, live.name, live.destination) == ("158", "Bus 158", "National Dairies")


def test_the_status_says_why_gtfs_rt_was_passed_over():
    class Response:
        def __init__(self, status):
            self.status_code, self.content, self.headers = status, b"<Siri/>", {"content-type": "application/xml"}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    collector = BODSCollector(SimpleNamespace(bods_api_key="secret", bods_api_url="https://api.invalid/gtfsrt",
                                              bods_siri_url="https://api.invalid/siri", bods_bounding_box=""), None)
    collector._session = SimpleNamespace(get=lambda url, **_: Response(504 if "gtfsrt" in url else 200))
    assert collector._fetch()[2] == "siri-vm"
    assert "504" in collector.feed_stats["last_gtfs_error"] and "secret" not in collector.feed_stats["last_gtfs_error"]
