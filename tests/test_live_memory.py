"""What the live map keeps in memory: one small record a vehicle, and no spare copies."""
import sys
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import app.main as main
from app.collectors.bods import BODSCollector
from app.models import Vehicle


def _bus(number: int = 1, **fields) -> Vehicle:
    return Vehicle(**{"id": f"bus:{number}", "type": "bus", "name": "Bus 7", "lat": 52.6, "lon": -1.1, "route": "7",
                      "last_updated": datetime.now(timezone.utc), **fields})


def test_a_vehicle_keeps_only_the_fields_it_has():
    # 92 fields, nearly all empty on a bus, took 3.6 KB a copy.
    bus = _bus()
    assert len(bus.__dict__) < 30
    assert sys.getsizeof(bus.__dict__) < 1200
    for copy in (bus.model_copy(), deepcopy(bus)):
        assert len(copy.__dict__) == len(bus.__dict__)


def test_an_empty_field_still_reads_writes_and_serialises_as_before():
    bus = _bus()
    assert bus.speed is None and bus.estimate_path is None
    copy = bus.model_copy()
    copy.speed = 12.5
    assert (copy.speed, bus.speed, _bus().speed) == (12.5, None, None)
    full = bus.model_dump(mode="json")
    assert list(full) == list(Vehicle.model_fields)              # the API's rows: every field, in order
    assert full["speed"] is None and full["status"] == "Unknown"
    assert "speed" not in bus.model_dump(mode="json", exclude_none=True)
    assert Vehicle.model_validate(full) == bus


def test_only_buses_with_something_to_learn_are_looked_up():
    collector = BODSCollector.__new__(BODSCollector)
    collector._learner = None
    collector.trip_label = lambda vehicle: None
    collector.destination_town = None
    collector._trip_labels, collector._towns_by_destination = {}, {}
    looked_at = []
    collector.label_from_timetable = lambda rows: looked_at.append([row.id for row in rows])
    known, new = _bus(1, journey_ref="A1"), _bus(2, journey_ref="B2")
    collector._trip_labels[("A1", 53, -1)] = {"route": "7"}
    collector.learn_in_background([known, new])
    collector._learner.join(5)
    assert looked_at == [["bus:2"]]
    collector._trip_labels[("B2", 53, -1)] = None                # looked up, nothing found: not asked again
    before = collector._learner
    collector.learn_in_background([known, new])
    assert collector._learner is before


def test_alerts_copy_the_live_map_only_for_a_saved_place(monkeypatch):
    asked = []
    monkeypatch.setattr(main.state, "all_activities", lambda *a, **k: asked.append(1) or [])
    monkeypatch.setattr(main.state, "cool_candidates", lambda *a, **k: [])
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "within_alert_hours", lambda preferences: True)
    saved = lambda mode: SimpleNamespace(endpoint_hash="e", subscription={}, preferences={"mode": mode})  # noqa: E731
    store = SimpleNamespace(active=lambda: [], delivered_count=lambda *a: 0, already_delivered=lambda *a: False)
    main._send_commute_alerts(store)
    store.active = lambda: [saved("trains-only")]
    main._send_commute_alerts(store)
    assert asked == []
    store.active = lambda: [saved("all"), saved("all")]
    main._send_commute_alerts(store)
    assert asked == [1]                                          # once, shared by everyone
