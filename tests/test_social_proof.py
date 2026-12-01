"""Social proof: what most people are looking at right now."""
from datetime import datetime, timezone

from app.engagement import build_today_payload
from app.models import Vehicle


def _vehicle(identifier, kind, watching, **extra):
    return Vehicle(id=identifier, type=kind, name=identifier, lat=52.5, lon=-1.5, source="test",
                   last_updated=datetime.now(timezone.utc), tracking_count=watching, **extra)


def test_the_most_watched_thing_is_named_with_how_many_are_watching():
    rows = [_vehicle("1Z64", "train", 12), _vehicle("Bus 48", "bus", 3), _vehicle("2C10", "train", 1)]
    payload = build_today_payload(rows)
    assert payload["most_watched"]["name"] == "1Z64" and payload["most_watched"]["watching"] == 12


def test_one_viewer_is_not_a_crowd_and_rescues_are_never_listed():
    assert build_today_payload([_vehicle("2C10", "train", 1)])["most_watched"] is None
    rescue = _vehicle("Coastguard 924", "sar", 40)
    assert build_today_payload([rescue, _vehicle("Bus 7", "bus", 2)])["most_watched"]["name"] == "Bus 7"
