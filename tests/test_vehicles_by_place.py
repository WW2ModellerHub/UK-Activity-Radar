"""A map asks only the squares it shows, and gets what walking every vehicle would give."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from app.models import Vehicle
from app.state import LiveState, _VehicleRows

def now():
    return datetime.now(timezone.utc)        # when the test runs: the whole suite takes minutes to reach it


def bus(ident, lat, lon, **more):
    return Vehicle(id=ident, type="bus", name="Bus", lat=lat, lon=lon, last_updated=now(), **more)


def train(ident, path, started=-60, due=240):
    at = now()
    (lat, lon), (to_lat, to_lon) = path[0], path[-1]
    return Vehicle(id=ident, type="train", name="1A01", lat=lat, lon=lon, last_updated=at, estimate_path=[list(p) for p in path],
                   reported_lat=lat, reported_lon=lon, next_lat=to_lat, next_lon=to_lon,
                   estimate_started_at=at + timedelta(seconds=started), estimate_due_at=at + timedelta(seconds=due))


def ids(rows):
    return sorted(row.id for row in rows if not row.id.startswith("other"))


def rows_across_britain():
    """Enough places that a small map does not simply walk them all."""
    return _VehicleRows(bus(f"other{n}", 50 + n % 13 / 2, -5 + n // 13 / 2) for n in range(156))


def test_a_map_gets_the_same_vehicles_as_walking_them_all(monkeypatch):
    rng = random.Random(4)
    state = LiveState()
    for n in range(1500):
        state.upsert(bus(f"b{n}", rng.uniform(50, 56), rng.uniform(-5, 1)))
    for n in range(500):
        lat, lon = rng.uniform(50, 56), rng.uniform(-5, 1)
        path = [(lat, lon)]
        for _ in range(rng.randint(1, 12)):
            path.append((path[-1][0] + rng.uniform(-.1, .1), path[-1][1] + rng.uniform(-.1, .1)))
        state.upsert(train(f"t{n}", path, -rng.randint(0, 300), rng.randint(1, 300)))
    for n in range(0, 1500, 3):                                 # and after some have moved, or gone
        state.upsert(bus(f"b{n}", rng.uniform(50, 56), rng.uniform(-5, 1)))
    for n in range(0, 1500, 7):
        state.remove(f"b{n}")
    boxes = []
    for _ in range(40):
        lat, lon, size = rng.uniform(50, 56), rng.uniform(-5, 1), rng.choice((.02, .3, 1, 4))
        boxes.append((lon - size, lat - size, lon + size, lat + size))
    near = [ids(state.all(bbox=box)) for box in boxes]
    monkeypatch.setattr(_VehicleRows, "near", lambda self, kind, bbox: self.of(kind))
    assert near == [ids(state.all(bbox=box)) for box in boxes]
    assert any(near)


def test_a_train_part_way_along_its_leg_is_on_the_map_it_has_reached():
    state = LiveState()
    state.upsert(train("t", [(52.0, -1.0), (52.5, -1.0), (53.0, -1.0)], started=-150, due=150))      # reported 50 km south of the box
    assert ids(state.all(bbox=(-1.1, 52.4, -0.9, 52.6))) == ["t"]


def test_a_vehicle_that_moves_or_goes_leaves_nothing_behind():
    rows = rows_across_britain()
    rows["b"] = bus("b", 52.0, -1.0)
    rows["b"] = bus("b", 55.0, -3.0)
    assert ids(rows.near("bus", (-1.1, 51.9, -0.9, 52.1))) == []
    assert ids(rows.near("bus", (-3.1, 54.9, -2.9, 55.1))) == ["b"]
    rows["b"].lat = 50.0                                          # never done, but it must not haunt the map
    rows.pop("b")
    assert not ids(rows.of("bus")) and not any("b" in square for square in rows._squares["bus"].values())


@pytest.mark.parametrize("where", [(None, None), (float("nan"), -1.0), (float("inf"), -1.0)])
def test_a_vehicle_with_no_usable_position_is_on_no_map_and_breaks_none(where):
    rows = rows_across_britain()
    broken = bus("broken", 52.0, -1.0)
    broken.lat, broken.lon = where
    rows["broken"] = broken
    assert ids(rows.near("bus", (-2, 51, 0, 53))) == []
    assert ids(rows.of("bus")) == ["broken"]


def test_a_vessel_drawn_between_reports_is_still_stored_where_it_reported():
    state = LiveState()
    at = now()
    moving = Vehicle(id="v", type="vessel", name="Ferry", lat=50.0, lon=-1.0, last_updated=at, reported_lat=50.0, reported_lon=-1.0,
                     next_lat=50.2, next_lon=-1.0, estimate_started_at=at - timedelta(minutes=5), estimate_due_at=at + timedelta(minutes=5))
    state.upsert(moving)
    shown = state.all()[0]
    assert shown.lat == pytest.approx(50.1, abs=.01)              # drawn half way
    assert state.get("v").lat == 50.0                             # and still stored where it reported
