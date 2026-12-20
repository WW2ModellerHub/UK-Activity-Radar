from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import main
from app.models import Vehicle
from app.state import LiveState


def test_nearby_aircraft_returns_retained_map_positions_when_point_feed_fails(monkeypatch):
    class BrokenPointFeed:
        def fetch_nearby(self, lat, lon, radius_nm):
            raise TimeoutError("provider did not answer")

        def retained_nearby(self, lat, lon, radius_miles):
            raise RuntimeError("rotating cache is still starting")

    retained_state = LiveState()
    retained_state.upsert(Vehicle(
        id="aircraft:retained", type="aircraft", name="RRR01",
        lat=52.55, lon=-1.35, source="ADSB.lol",
        position_method="gps", position_label="Retained ADS-B position",
        interesting=True, last_updated=datetime.now(timezone.utc),
    ))
    # Outside the requested radius and therefore never leaked into the result.
    retained_state.upsert(Vehicle(
        id="aircraft:distant", type="aircraft", name="DISTANT",
        lat=55.0, lon=-4.0, source="ADSB.lol",
        position_method="gps", last_updated=datetime.now(timezone.utc),
    ))

    monkeypatch.setattr(main, "state", retained_state)
    monkeypatch.setattr(main, "adsb_sar_collector", BrokenPointFeed())
    monkeypatch.setattr(main, "_enforce_public_budget", lambda request, budget: None)

    response = TestClient(main.app).get(
        "/api/aircraft/nearby",
        params={"lat": 52.54, "lon": -1.37, "radius_miles": 50},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["degraded"] is True
    assert payload["source"] == "Retained UK aircraft feed"
    assert "retrying" in payload["warning"]
    assert [row["id"] for row in payload["activities"]] == ["aircraft:retained"]


def test_nearby_aircraft_reports_the_live_provider_without_exposing_its_key(monkeypatch):
    aircraft = Vehicle(
        id="aircraft:live", type="aircraft", name="BAW123",
        lat=52.55, lon=-1.35, source="FlyItalyADSB",
        position_method="gps", position_label="Live ADS-B position",
        last_updated=datetime.now(timezone.utc),
    )

    class HealthyPointFeed:
        def fetch_nearby(self, lat, lon, radius_nm):
            return [aircraft], 1, "FlyItalyADSB"

    monkeypatch.setattr(main, "adsb_sar_collector", HealthyPointFeed())
    monkeypatch.setattr(main, "_enforce_public_budget", lambda request, budget: None)

    response = TestClient(main.app).get(
        "/api/aircraft/nearby",
        params={"lat": 52.54, "lon": -1.37, "radius_miles": 50},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["degraded"] is False
    assert payload["source"] == "FlyItalyADSB point feed"
    assert [row["id"] for row in payload["activities"]] == ["aircraft:live"]


def test_nearby_aircraft_uses_fresh_regional_snapshot_without_waiting_for_point_feed(monkeypatch):
    aircraft = Vehicle(
        id="aircraft:regional", type="aircraft", name="EZY456",
        lat=51.48, lon=-0.46, source="FlyItalyADSB",
        position_method="gps", last_updated=datetime.now(timezone.utc),
    )

    class PrimedRegionalFeed:
        def retained_nearby(self, lat, lon, radius_miles):
            return [aircraft], "FlyItalyADSB"

        def fetch_nearby(self, lat, lon, radius_nm):
            raise AssertionError("a covered airport must not wait for another provider request")

    monkeypatch.setattr(main, "adsb_sar_collector", PrimedRegionalFeed())
    monkeypatch.setattr(main, "_enforce_public_budget", lambda request, budget: None)

    response = TestClient(main.app).get(
        "/api/aircraft/nearby",
        params={"lat": 51.47, "lon": -0.4543, "radius_miles": 50},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["degraded"] is False
    assert payload["source"] == "FlyItalyADSB regional snapshot"
    assert [row["id"] for row in payload["activities"]] == ["aircraft:regional"]


def test_a_zero_altitude_is_kept_and_ground_or_missing_is_none():
    # 0 ft is a real reading (Birmingham's runway on a high-pressure day).
    # `alt_baro or alt_geom` dropped it and fell through to the raw GNSS height.
    # With a GPS height too it is corrected to the true height: sea level at
    # Birmingham is 162 ft above the GPS ellipsoid, so 475 ft GPS is 313 ft.
    from app.collectors.adsb_lol import parse_nearby_aircraft_response
    now = datetime(2026, 11, 22, 17, 0, tzinfo=timezone.utc)
    base = {"lat": 52.45, "lon": -1.74, "gs": 122, "flight": "EZY682G", "seen_pos": 0}
    planes, _ = parse_nearby_aircraft_response({"ac": [
        {**base, "hex": "aaa001", "alt_baro": 0, "alt_geom": 475},
        {**base, "hex": "aaa002", "alt_baro": "ground", "alt_geom": 475},
        {**base, "hex": "aaa003", "alt_geom": 475},
        {**base, "hex": "aaa004"},
        {**base, "hex": "aaa005", "alt_baro": 0},
    ]}, now=now)
    by_hex = {plane.source_id: plane for plane in planes}
    assert by_hex["aaa001"].altitude_ft == 313 and by_hex["aaa001"].status == "Airborne"
    assert by_hex["aaa002"].altitude_ft is None and by_hex["aaa002"].status == "On ground"
    assert by_hex["aaa003"].altitude_ft == 313
    assert by_hex["aaa004"].altitude_ft is None
    assert by_hex["aaa005"].altitude_ft == 0 and by_hex["aaa005"].status == "Airborne"


def test_bus_route_lines_are_matched_cached_and_limited(monkeypatch):
    from types import SimpleNamespace
    calls = []

    class Timetables:
        def journey_for_vehicle(self, vehicle, limit=3):
            calls.append(vehicle.id)
            return {"shape": [[52.0 + i / 1000, -1.0] for i in range(400)]}

    monkeypatch.setattr(main, "smart_places", SimpleNamespace(bus_timetables=Timetables()))
    main._bus_shape_cache.clear()
    live = LiveState()
    for index in range(12):
        live.upsert(Vehicle(id=f"bus:X:{index}", type="bus", name="Bus 7", lat=52.0, lon=-1.0, route="7",
                            destination="Town", last_updated=datetime.now(timezone.utc)))
    monkeypatch.setattr(main, "state", live)
    client = TestClient(main.app)
    ids = ",".join(f"bus:X:{index}" for index in range(12))
    first = client.get(f"/api/buses/shapes?ids={ids}").json()["shapes"]
    assert len(first) == 8 and len(calls) == 8                 # at most 8 fresh matches a request
    assert all(len(line) <= 150 for line in first.values())    # thinned
    second = client.get(f"/api/buses/shapes?ids={ids}").json()["shapes"]
    assert len(second) == 12 and len(calls) == 12              # the first 8 from the cache
    assert client.get("/api/buses/shapes?ids=nope").json()["shapes"] == {}


def test_one_broken_train_estimate_does_not_break_the_live_stream():
    from datetime import timedelta
    live = LiveState()
    now = datetime.now(timezone.utc)
    good = Vehicle(id="tr:good", type="train", name="1A01", lat=52.48, lon=-1.9, last_updated=now)
    # A naive datetime in the estimate: comparing it with "now" raises TypeError.
    bad = Vehicle(id="tr:bad", type="train", name="1A02", lat=50.0, lon=-5.0, last_updated=now,
                  estimate_path=[[52.4, -1.9], [52.5, -1.9]], estimate_started_at=now - timedelta(minutes=1),
                  estimate_due_at=now + timedelta(minutes=5))
    bad.estimate_started_at = bad.estimate_started_at.replace(tzinfo=None)
    live.upsert(good); live.upsert(bad)
    rows = live.all(bbox=(-2.2, 52.3, -1.6, 52.7), train_bbox=(-2.2, 52.3, -1.6, 52.7), include_trains=True,
                    train_limit=100, include_buses=False, include_vessels=False)
    assert [row.id for row in rows] == ["tr:good"]
    assert live.estimate_errors == 1 and "tr:bad" in live.estimate_error


def test_a_bus_with_no_route_line_yet_is_asked_about_again_soon(monkeypatch):
    from types import SimpleNamespace
    answers = [{"mode": "timetable_sync", "shape": []}, {"shape": [[52.0, -1.0], [52.01, -1.0]]}]

    class Timetables:
        def journey_for_vehicle(self, vehicle, limit=3):
            return answers.pop(0)

    monkeypatch.setattr(main, "smart_places", SimpleNamespace(bus_timetables=Timetables()))
    main._bus_shape_cache.clear()
    live = LiveState()
    live.upsert(Vehicle(id="bus:Y:1", type="bus", name="Bus 9", lat=52.0, lon=-1.0, route="9",
                        destination="Town", last_updated=datetime.now(timezone.utc)))
    monkeypatch.setattr(main, "state", live)
    clock = [1000.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    client = TestClient(main.app)
    assert client.get("/api/buses/shapes?ids=bus:Y:1").json()["shapes"] == {}     # timetable still indexing
    clock[0] += 61
    assert len(client.get("/api/buses/shapes?ids=bus:Y:1").json()["shapes"]["bus:Y:1"]) == 2


def test_every_aircraft_goes_on_the_map_when_the_uk_is_reread_often():
    from types import SimpleNamespace
    from app.collectors.adsb_lol import ADSBLolSARCollector
    points = [(50.8, -3.5, 220)] * 4
    fast = ADSBLolSARCollector(SimpleNamespace(adsb_sar_points=points, adsb_sar_poll_seconds=15, all_aircraft_enabled=True), None)
    slow = ADSBLolSARCollector(SimpleNamespace(adsb_sar_points=points, adsb_sar_poll_seconds=180, all_aircraft_enabled=True), None)
    off = ADSBLolSARCollector(SimpleNamespace(adsb_sar_points=points, adsb_sar_poll_seconds=15, all_aircraft_enabled=False), None)
    assert fast.shows_all_aircraft() is True          # whole UK every minute
    assert slow.shows_all_aircraft() is False         # 12 minutes: an airliner would be miles off
    assert off.shows_all_aircraft() is False
