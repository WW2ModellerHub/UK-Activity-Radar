"""Roadworks, incidents and floods: what the map needs to tell the story."""
from datetime import datetime, timedelta, timezone

from app.collectors.national_highways import _line
from app.models import Event
from app.road_impact import describe
from app.state import LiveState


def test_a_closure_keeps_the_stretch_of_road_it_covers():
    record = {"location": {"posList": "52.50 -1.70 52.51 -1.71 52.52 -1.72"}}
    assert _line(record) == [[52.5, -1.7], [52.51, -1.71], [52.52, -1.72]]
    assert _line({"location": {"posList": "52.5 -1.7"}}) is None          # a single point is not a line
    long = " ".join(f"{52 + i / 1000} -1.5" for i in range(500))
    assert len(_line({"posList": long})) == 60                             # thinned


def _event(**extra):
    return Event(**{"id": "nh:1", "type": "road", "name": "M1", "lat": 52.5, "lon": -1.2, "source": "National Highways", **extra})


def test_severity_level_and_times_for_the_map():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    closed = describe(_event(category="Road closed", reason="roadClosed", start_time=now - timedelta(hours=1),
                             end_time=now + timedelta(hours=3), details={"management": "roadClosed"}), now)
    assert closed["level"] == "severe" and closed["ends_at"] == (now + timedelta(hours=3)).isoformat()
    later = describe(_event(start_time=now + timedelta(hours=2), details={"lanes_closed": 1}), now)
    assert later["level"] == "planned"


def test_an_event_remembers_when_it_first_appeared_across_refreshes():
    state = LiveState()
    state.replace_events_for_source("National Highways", [_event()])
    first = state.get_event("nh:1").first_seen
    assert first is not None
    state.replace_events_for_source("National Highways", [_event(name="M1 again")])
    assert state.get_event("nh:1").first_seen == first
    state.upsert_event(_event(name="M1 third"))
    assert state.get_event("nh:1").first_seen == first
