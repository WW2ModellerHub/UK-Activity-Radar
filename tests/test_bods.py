from datetime import datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

from app.collectors.bods import parse_bods_payload, parse_siri_stop_predictions, parse_siri_vm

SAMPLE = b'''<?xml version="1.0" encoding="UTF-8"?>
<Siri xmlns="http://www.siri.org.uk/siri" version="2.0">
  <ServiceDelivery>
    <VehicleMonitoringDelivery>
      <VehicleActivity>
        <RecordedAtTime>2026-10-04T18:30:10Z</RecordedAtTime>
        <ItemIdentifier>item-1</ItemIdentifier>
        <MonitoredVehicleJourney>
          <Bearing>135</Bearing>
          <VehicleJourneyRef>journey-447183</VehicleJourneyRef>
          <OriginName>Nuneaton</OriginName>
          <DestinationName>Leicester</DestinationName>
          <PublishedLineName>158</PublishedLineName>
          <OperatorRef>ARMD</OperatorRef>
          <VehicleLocation><Longitude>-1.37284</Longitude><Latitude>52.54129</Latitude></VehicleLocation>
          <Velocity>12.5</Velocity>
          <MonitoredCall><StopPointRef>2600NEXT</StopPointRef></MonitoredCall>
          <VehicleRef>4407</VehicleRef>
        </MonitoredVehicleJourney>
      </VehicleActivity>
    </VehicleMonitoringDelivery>
  </ServiceDelivery>
</Siri>'''


def test_parse_siri_vm():
    rows = parse_siri_vm(SAMPLE)
    assert len(rows) == 1
    v = rows[0]
    assert v.type == "bus"
    assert v.position_method == "gps"
    assert v.route == "158"
    assert v.operator == "ARMD"
    assert v.vehicle_ref == "4407"
    assert v.origin == "Nuneaton"
    assert v.destination == "Leicester"
    assert v.next_location == "2600NEXT"
    assert round(v.lat, 5) == 52.54129
    assert round(v.lon, 5) == -1.37284
    assert v.last_updated.tzinfo == timezone.utc


def test_siri_machine_place_names_and_dated_trip_ref_are_humanised():
    payload = SAMPLE.replace(
        b"<VehicleJourneyRef>journey-447183</VehicleJourneyRef>",
        b"<DatedVehicleJourneyRef>dated-trip-158</DatedVehicleJourneyRef>",
    ).replace(b"<OriginName>Nuneaton</OriginName>", b"<OriginName>Bus_Station</OriginName>").replace(
        b"<DestinationName>Leicester</DestinationName>",
        b"<DestinationName>St_Margaret_s_Bus_Station</DestinationName>",
    )
    vehicle = parse_siri_vm(payload)[0]
    assert vehicle.origin == "Bus Station"
    assert vehicle.destination == "St Margaret's Bus Station"
    assert vehicle.journey_ref == "dated-trip-158"


def test_dated_trip_reference_wins_when_publisher_also_sends_an_operational_reference():
    payload = SAMPLE.replace(
        b"<VehicleJourneyRef>journey-447183</VehicleJourneyRef>",
        b"<VehicleJourneyRef>operator-only-ref</VehicleJourneyRef><DatedVehicleJourneyRef>gtfs-trip-158</DatedVehicleJourneyRef>",
    )
    assert parse_siri_vm(payload)[0].journey_ref == "gtfs-trip-158"


def test_parse_zip():
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("one.xml", SAMPLE)
    rows = parse_bods_payload(buf.getvalue(), "application/zip")
    assert len(rows) == 1
    assert rows[0].id == "bus:ARMD:4407"


def test_stop_prediction_keeps_scheduled_time_delay_and_confidence():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    aimed = now + timedelta(minutes=12)
    expected = aimed + timedelta(minutes=6)
    payload = f'''<Siri xmlns="http://www.siri.org.uk/siri"><ServiceDelivery>
      <VehicleMonitoringDelivery><VehicleActivity><MonitoredVehicleJourney>
        <PublishedLineName>7</PublishedLineName><DestinationName>City Centre</DestinationName>
        <OperatorRef>TEST</OperatorRef><VehicleJourneyRef>trip-7</VehicleJourneyRef>
        <VehicleRef>bus-7</VehicleRef><MonitoredCall><StopPointRef>stop-7</StopPointRef>
        <AimedDepartureTime>{aimed.isoformat()}</AimedDepartureTime>
        <ExpectedDepartureTime>{expected.isoformat()}</ExpectedDepartureTime>
        </MonitoredCall></MonitoredVehicleJourney></VehicleActivity></VehicleMonitoringDelivery>
      </ServiceDelivery></Siri>'''.encode()

    rows = parse_siri_stop_predictions(payload)

    assert len(rows) == 1
    assert rows[0]["aimed"] == aimed.isoformat()
    assert rows[0]["expected"] == expected.isoformat()
    assert rows[0]["delay_minutes"] == 6
    assert rows[0]["prediction_confidence"] == "operator_live"
    assert rows[0]["status"] == "Live • 6 min late"


def _siri(vehicle_ref: str, line: str, lat: float, lon: float, destination: str = "Loughborough") -> bytes:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<Siri xmlns="http://www.siri.org.uk/siri" version="2.0"><ServiceDelivery><VehicleMonitoringDelivery>
<VehicleActivity><RecordedAtTime>2026-12-18T10:00:00Z</RecordedAtTime><MonitoredVehicleJourney>
<LineRef>{line}</LineRef><PublishedLineName>{line}</PublishedLineName><OperatorRef>KBUS</OperatorRef>
<OriginName>Shepshed</OriginName><DestinationName>{destination}</DestinationName>
<VehicleLocation><Longitude>{lon}</Longitude><Latitude>{lat}</Latitude></VehicleLocation>
<VehicleRef>{vehicle_ref}</VehicleRef></MonitoredVehicleJourney></VehicleActivity>
</VehicleMonitoringDelivery></ServiceDelivery></Siri>'''.encode()


def _routeless(vehicle_ref: str, lat: float = 52.77, lon: float = -1.20):
    from app.models import Vehicle
    return Vehicle(id=f"bus:{vehicle_ref}", type="bus", name="Bus", subtitle="DfT BODS GTFS-RT",
                   lat=lat, lon=lon, route=None, vehicle_ref=vehicle_ref, source="DfT Bus Open Data Service",
                   last_updated=datetime.now(timezone.utc))


def test_vehicle_refs_match_across_feeds_by_fleet_number_or_registration():
    from app.collectors.bods import vehicle_ref_keys
    assert vehicle_ref_keys("3105_-_YH75_RUW") == {"3105YH75RUW", "3105", "YH75RUW"}
    assert vehicle_ref_keys("YH75 RUW") == {"YH75RUW"}


def test_a_bus_sent_without_a_route_gets_the_route_siri_gave_for_it():
    """GTFS-RT sends some buses with no trip, so the map said only "Bus"."""
    from app.collectors.bods import RouteFill
    fill = RouteFill()
    gtfs = [_routeless("3105_-_YH75_RUW"), _routeless("0337_-_YX25_OFJ")]
    cell = fill.next_area(gtfs, now=100.0)
    assert cell == RouteFill.cell_of(52.77, -1.20)
    assert RouteFill.box_of(cell) == "-1.5,52.5,-1,53"
    fill.learn(cell, parse_siri_vm(_siri("YH75RUW", "2", 52.771, -1.201)), now=100.0)
    assert fill.apply(gtfs, now=110.0) == 1
    assert gtfs[0].route == "2" and gtfs[0].name == "Bus 2"
    assert gtfs[0].destination == "Loughborough" and gtfs[0].subtitle == "To Loughborough"
    assert gtfs[1].route is None
    # The same area is not asked again straight away; it is once the answer is old.
    assert fill.next_area(gtfs, now=120.0) is None
    assert fill.next_area(gtfs, now=100.0 + 6 * 60) == cell


def test_a_route_is_not_borrowed_from_a_far_away_bus_or_kept_for_ever():
    from app.collectors.bods import RouteFill
    fill = RouteFill()
    cell = RouteFill.cell_of(52.77, -1.20)
    fill.learn(cell, parse_siri_vm(_siri("646", "127", 52.48, -1.90)), now=0.0)  # Birmingham's 646
    far = _routeless("646")
    assert fill.apply([far], now=10.0) == 0 and far.route is None
    fill.learn(cell, parse_siri_vm(_siri("646", "9", 52.772, -1.199)), now=0.0)
    late = _routeless("646")
    assert fill.apply([late], now=13 * 60.0) == 0 and late.route is None
    soon = _routeless("646")
    assert fill.apply([soon], now=60.0) == 1 and soon.route == "9"


def test_a_bus_with_a_route_is_left_as_it_is():
    from app.collectors.bods import RouteFill
    fill = RouteFill()
    bus = _routeless("YB75OSC")
    bus.route, bus.name = "12", "Bus 12"
    fill.learn(RouteFill.cell_of(bus.lat, bus.lon), parse_siri_vm(_siri("YB75OSC", "99", bus.lat, bus.lon)), now=0.0)
    assert fill.next_area([bus], now=0.0) is None
    assert fill.apply([bus], now=1.0) == 0 and bus.route == "12"


def test_the_collector_asks_siri_for_one_small_area_off_the_poll_thread():
    from types import SimpleNamespace
    from app.collectors.bods import BODSCollector

    asked = []

    class Session:
        headers = {}

        def get(self, url, params=None, headers=None, timeout=None):
            asked.append(params)
            return SimpleNamespace(content=_siri("YH75RUW", "2", 52.771, -1.201), headers={"content-type": "application/xml"},
                                   raise_for_status=lambda: None)

    collector = BODSCollector(SimpleNamespace(bods_api_key="k", bods_siri_url="https://example.invalid/datafeed/"), state=None)
    collector._session = Session()
    buses = [_routeless("3105_-_YH75_RUW")]
    collector.fill_routes_in_background(buses)
    collector._filler.join(5)
    assert asked == [{"api_key": "k", "boundingBox": "-1.5,52.5,-1,53"}]
    collector.fill_routes_in_background(buses)   # too soon for another look-up
    assert collector._filler.join(5) is None and len(asked) == 1
    assert collector.route_fill.apply(buses) == 1 and buses[0].route == "2"


def _siri_journey(vehicle_ref: str, line: str, lat: float, lon: float, journey: str) -> bytes:
    return _siri(vehicle_ref, line, lat, lon).replace(
        b"<VehicleRef>", f"<FramedVehicleJourneyRef><DatedVehicleJourneyRef>{journey}</DatedVehicleJourneyRef></FramedVehicleJourneyRef><VehicleRef>".encode())


def test_the_area_on_someones_screen_is_asked_before_a_busier_one():
    """By count alone Nottingham or London won every turn: a bus in Hinckley never had its route."""
    from app.collectors.bods import RouteFill
    fill = RouteFill()
    nottingham = [_routeless(f"N{i}", lat=52.95, lon=-1.15) for i in range(40)]
    hinckley = [_routeless("2319", lat=52.54, lon=-1.37)]
    assert fill.next_area(nottingham + hinckley, now=0.0) == RouteFill.cell_of(52.95, -1.15)
    on_screen = [(-1.40, 52.52, -1.33, 52.56)]                     # a phone's map over Hinckley
    assert fill.next_area(nottingham + hinckley, now=0.0, areas=on_screen) == RouteFill.cell_of(52.54, -1.37)
    # A map of half the country counts only the area at its middle.
    assert RouteFill.cells_in_view([(-4.0, 51.0, 1.0, 54.0)]) == {RouteFill.cell_of(52.5, -1.5)}


def test_a_route_from_siri_brings_its_journey_so_the_timetable_can_find_the_stops():
    from app.collectors.bods import RouteFill
    fill = RouteFill()
    bus = _routeless("2319", lat=52.54, lon=-1.37)
    fill.learn(RouteFill.cell_of(bus.lat, bus.lon), parse_siri_vm(_siri_journey("2319", "158", 52.541, -1.371, "VJ_1234")), now=0.0)
    assert fill.apply([bus], now=5.0) == 1
    assert bus.route == "158" and bus.journey_ref == "VJ_1234"


def test_a_tapped_bus_with_no_route_has_its_area_asked_at_once():
    from types import SimpleNamespace
    from app.collectors.bods import BODSCollector
    asked, stored = [], []

    class Session:
        headers = {}

        def get(self, url, params=None, headers=None, timeout=None):
            asked.append(params)
            return SimpleNamespace(content=_siri_journey("2319", "158", 52.541, -1.371, "VJ_1234"),
                                   headers={"content-type": "application/xml"}, raise_for_status=lambda: None)

    state = SimpleNamespace(upsert=lambda v, owned=False: stored.append(v))
    collector = BODSCollector(SimpleNamespace(bods_api_key="k", bods_siri_url="https://example.invalid/datafeed/"), state=state)
    collector._session = Session()
    bus = _routeless("2319", lat=52.54, lon=-1.37)
    found = collector.fill_for(bus)
    assert asked == [{"api_key": "k", "boundingBox": "-1.5,52.5,-1,53"}]
    assert found.route == "158" and found.journey_ref == "VJ_1234" and found.name == "Bus 158"
    assert bus.route is None                                   # the live one is left alone; a filled copy is stored
    assert stored == [found]
    # Tapped again: what was learned is used, the area is not asked again.
    assert collector.fill_for(_routeless("2319", lat=52.54, lon=-1.37)).route == "158" and len(asked) == 1
    # A bus SIRI does not know either: its area was just asked, so it is not asked again for a minute.
    other = _routeless("9999", lat=52.55, lon=-1.36)
    assert collector.fill_for(other) is other and len(asked) == 1


def _pb_varint(n: int) -> bytes:
    out = b""
    while True:
        byte, n = n & 0x7F, n >> 7
        out += bytes([byte | (0x80 if n else 0)])
        if not n:
            return out


def _pb(field: int, value) -> bytes:
    import struct
    if isinstance(value, float):
        return _pb_varint(field << 3 | 5) + struct.pack("<f", value)
    if isinstance(value, int):
        return _pb_varint(field << 3) + _pb_varint(value)
    data = value.encode() if isinstance(value, str) else value
    return _pb_varint(field << 3 | 2) + _pb_varint(len(data)) + data


def _gtfsrt(*buses) -> bytes:
    """A GTFS-RT FeedMessage: (entity id, fleet number, lat, lon, seconds ago, route or None)."""
    import time as _t
    feed = b""
    for entity, ref, lat, lon, ago, route in buses:
        trip = _pb(1, f"VJ{entity}") + _pb(5, route) if route else b""
        position = _pb(1, float(lat)) + _pb(2, float(lon))
        vehicle = (_pb(1, trip) if trip else b"") + _pb(2, position) + _pb(5, int(_t.time()) - ago) + _pb(8, _pb(1, ref))
        feed += _pb(2, _pb(1, entity) + _pb(4, vehicle))
    return feed


def test_a_bus_never_shows_its_trip_id_as_its_subtitle():
    """A Hinckley 6 showed "Trip VJe088e715bc038cc9e87f8d6b3f41121bc526ec63"
    under its name until its destination was looked up."""
    from app.collectors.bods import parse_gtfsrt_payload
    bus, = parse_gtfsrt_payload(_gtfsrt(("e088e715", "SP_TH", 52.55, -1.40, 5, "6")))
    assert bus.journey_ref == "VJe088e715"
    assert "VJ" not in bus.subtitle and not bus.subtitle.startswith("Trip")


def test_two_buses_with_the_same_fleet_number_are_both_on_the_map():
    """A Hinckley 4555 and a Liverpool 4555: GTFS-RT names no operator. Kept as
    one, they took turns on the map and a tap on one showed the other's route."""
    from app.collectors.bods import parse_gtfsrt_payload
    buses = parse_gtfsrt_payload(_gtfsrt(
        ("e1", "4555", 52.565, -1.350, 10, "158"),       # Hinckley
        ("e2", "4555", 53.420, -2.950, 5, "60"),          # Liverpool
        ("e3", "4555", 52.5651, -1.3502, 40, "158"),      # Hinckley's again, older: the same bus
        ("e4", "7001", 52.60, -1.10, 5, "48")))
    by_route = {bus.route: bus for bus in buses}
    assert len(buses) == 3
    assert {bus.id for bus in buses} == {"bus:4555", "bus:4555~2", "bus:7001"}
    assert by_route["158"].id == "bus:4555" and by_route["60"].id == "bus:4555~2"
    assert all(bus.vehicle_ref == "4555" for bus in buses if bus.route != "48")


def test_buses_sharing_a_fleet_number_keep_their_own_ids_poll_after_poll():
    from types import SimpleNamespace
    from app.collectors.bods import SharedFleetNumbers, parse_gtfsrt_payload
    ids = SharedFleetNumbers()
    # Before the second bus appeared, "bus:4555" was the Liverpool one.
    before = {"bus:4555": SimpleNamespace(lat=53.42, lon=-2.95)}
    poll = parse_gtfsrt_payload(_gtfsrt(("e1", "4555", 52.565, -1.350, 5, "158"), ("e2", "4555", 53.421, -2.951, 5, "60")))
    ids.assign(poll, before.get, now=0.0)
    assert {bus.route: bus.id for bus in poll} == {"60": "bus:4555", "158": "bus:4555~2"}
    # Next poll the feed lists them the other way round: each keeps its id.
    poll = parse_gtfsrt_payload(_gtfsrt(("e2", "4555", 53.423, -2.952, 5, "60"), ("e1", "4555", 52.566, -1.351, 5, "158")))
    ids.assign(poll, before.get, now=15.0)
    assert {bus.route: bus.id for bus in poll} == {"60": "bus:4555", "158": "bus:4555~2"}
    # Liverpool's misses a poll: Hinckley's stays ~2, the plain id is held for it.
    poll = parse_gtfsrt_payload(_gtfsrt(("e1", "4555", 52.567, -1.352, 5, "158")))
    ids.assign(poll, before.get, now=30.0)
    assert poll[0].id == "bus:4555~2"
    # A number seen once is left alone.
    one = parse_gtfsrt_payload(_gtfsrt(("e4", "7001", 52.60, -1.10, 5, "48")))
    ids.assign(one, before.get, now=30.0)
    assert one[0].id == "bus:7001" and ids.shared == 1
    # Liverpool's gone for good: Hinckley's keeps ~2 while it runs, its plain id
    # no longer held once Liverpool's has been gone half an hour.
    for minutes in (10, 20, 30, 46):
        poll = parse_gtfsrt_payload(_gtfsrt(("e1", "4555", 52.570, -1.360, 5, "158")))
        ids.assign(poll, before.get, now=minutes * 60.0)
        assert poll[0].id == "bus:4555~2"
    # A new 4555 somewhere else now takes the plain id.
    poll = parse_gtfsrt_payload(_gtfsrt(("e1", "4555", 52.571, -1.361, 5, "158"), ("e9", "4555", 51.45, -2.59, 5, "72")))
    ids.assign(poll, before.get, now=47 * 60.0)
    assert {bus.route: bus.id for bus in poll} == {"158": "bus:4555~2", "72": "bus:4555"}
