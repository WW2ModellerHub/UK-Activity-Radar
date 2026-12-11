"""Caches and live rows that grew until the server passed 2 GB (11 December)."""
from datetime import datetime, timezone

from app import memory
from app.platform_history import CACHE_MAX, PlatformHistory
from app.state import LiveState
from tests.test_live_state_fast_paths import _vehicle


def test_a_bounded_cache_drops_old_entries_then_the_oldest_half():
    cache = {i: (float(i), "x") for i in range(10)}
    memory.bound_cache(cache, max_entries=20, max_age=5, now=10.0)
    assert len(cache) == 10                                  # under the cap: untouched
    memory.bound_cache(cache, max_entries=10, max_age=5, now=10.0)
    assert sorted(cache) == [6, 7, 8, 9]                     # the expired ones went
    fresh = {i: (100.0 + i, "x") for i in range(10)}
    memory.bound_cache(fresh, max_entries=10, max_age=500, now=110.0)
    assert sorted(fresh) == [5, 6, 7, 8, 9]                  # none expired: the oldest half


def test_the_bus_journey_cache_stops_growing(tmp_path, monkeypatch):
    from app import bus_timetable
    from tests.test_bus_timetable_cache import _State
    monkeypatch.setattr(bus_timetable, "JOURNEY_CACHE_MAX", 50)
    service = bus_timetable.BusTimetableService(tmp_path, _State())
    monkeypatch.setattr(service, "ready", lambda region: True)
    db = service._db("wales")
    import sqlite3
    with sqlite3.connect(db) as con:
        con.executescript("CREATE TABLE trips(trip_id TEXT, headsign TEXT); CREATE TABLE stop_times(trip_id TEXT, stop_id TEXT, stop_sequence INT);"
                          "CREATE TABLE stops(stop_id TEXT, name TEXT, lat REAL, lon REAL);")
    monkeypatch.setattr(bus_timetable, "region_for", lambda lat, lon: "wales", raising=False)

    class Bus:
        lat, lon = 51.5, -3.2
    for n in range(400):
        bus = Bus()
        bus.journey_ref = f"T{n}"
        service.trip_ends(bus)
    assert 0 < len(service._journey_cache) <= 50


def test_platform_history_lookups_are_not_kept_for_ever(tmp_path):
    history = PlatformHistory(tmp_path / "platforms.sqlite")
    for n in range(CACHE_MAX + 500):
        history.usual(f"U{n:06d}", "LESTER")
    assert len(history._cache) <= CACHE_MAX


def test_signalling_only_train_rows_go_after_45_minutes():
    now = datetime.now(timezone.utc)
    state = LiveState()
    ghost = _vehicle("td:LN:1B81", "train", "1B81", age_minutes=50)          # this area's row, train long gone
    known = _vehicle("nr:872A08MA11", "train", "2A08", age_minutes=50)
    known.train_uid = "A08MA1"
    recent = _vehicle("td:AD:3Y07", "train", "3Y07", age_minutes=10)
    for row in (ghost, known, recent):
        state.upsert(row)
    assert state.prune_stale(now=now) == 1
    assert state.get("td:LN:1B81") is None and state.get("nr:872A08MA11") and state.get("td:AD:3Y07")


def test_short_of_memory_only_what_the_map_can_show_is_kept():
    now = datetime.now(timezone.utc)
    state = LiveState()
    old = _vehicle("nr:old", "train", "1A01", age_minutes=60)
    old.train_uid = "OLD001"
    state.upsert(old)
    assert state.prune_stale(now=now) == 0                   # normally kept for three hours
    assert state.prune_stale(now=now, tight=True) == 1
