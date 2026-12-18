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
