"""'When should I leave?': minutes to the station worked out from where you are."""
from fastapi.testclient import TestClient

import app.main as main


class _Planner:
    stations = {"NUN": {"lat": 52.5263, "lon": -1.4645}, "STA": {"lat": 52.8041, "lon": -2.1222}}

    def station_by_name(self, name):
        return {"NUNEATON": "NUN", "STAFFORD": "STA"}.get(str(name).upper())

    def _name(self, crs):
        return {"NUN": "Nuneaton", "STA": "Stafford"}[crs]


class _Roads:
    configured = True

    def __init__(self):
        self.asked = []

    def plan(self, *args, depart_at=None, **kwargs):
        self.asked.append(depart_at)
        return {"itineraries": [{"duration_seconds": 3000}, {"duration_seconds": 3300}]}


def _client(monkeypatch, roads=None, plus=False):
    monkeypatch.setattr(main, "rail_planner", _Planner())
    monkeypatch.setattr(main, "road_journey_planner", roads or type("Off", (), {"configured": False})())
    monkeypatch.setattr(main, "_billing_context", lambda request: type("C", (), {"has": lambda self, f: plus})())
    return TestClient(main.app)


def test_a_station_close_by_is_a_walk(monkeypatch):
    body = _client(monkeypatch).get("/api/leave/estimate", params={"station": "Nuneaton", "lat": 52.5180, "lon": -1.4680}).json()
    assert body["station"] == "Nuneaton" and body["suggest"] == "walk"
    assert body["km"] == 1.0 and body["walk_minutes"] == 17 and body["minutes"] == 17
    assert body["drive_minutes"] is not None and body["drive_source"] == "estimate"


def test_a_station_far_away_is_a_drive_with_the_traffic_when_you_set_off(monkeypatch):
    roads = _Roads()
    client = _client(monkeypatch, roads, plus=True)
    body = client.get("/api/leave/estimate", params={"station": "Stafford", "lat": 52.5389, "lon": -1.3727,
                                                     "depart": "2099-01-05T09:00:00+00:00"}).json()
    assert body["suggest"] == "drive" and body["drive_source"] == "traffic"
    assert body["drive_minutes"] == 55 and body["minutes"] == 55          # fastest route, plus 5 min to park
    assert roads.asked[0] is not None and roads.asked[0].isoformat() < "2099-01-05T09:00:00+00:00"


def test_without_radar_plus_driving_is_estimated_not_routed(monkeypatch):
    roads = _Roads()
    body = _client(monkeypatch, roads, plus=False).get(
        "/api/leave/estimate", params={"station": "Stafford", "lat": 52.5389, "lon": -1.3727}).json()
    assert body["drive_source"] == "estimate" and roads.asked == []


def test_an_unknown_station_or_a_place_abroad_is_refused(monkeypatch):
    client = _client(monkeypatch)
    assert client.get("/api/leave/estimate", params={"station": "Atlantis", "lat": 52.5, "lon": -1.4}).status_code == 404
    assert client.get("/api/leave/estimate", params={"station": "Nuneaton", "lat": 40.0, "lon": -1.4}).status_code == 400
