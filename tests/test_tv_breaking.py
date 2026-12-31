"""Breaking news on the TV is checked before it goes out: seen in two live
readings a little apart. And a freshly started server has a picture for the
screens at once, not after a minute and a half."""
import threading
import time

from app import main, tv_server
from app.tv_breaking import CONFIRM_SECONDS, FORGET_SECONDS, BreakingWatch
from tests.test_seo_pages import _client


def _squawk(source=""):
    return {"key": "plane:a1", "kind": "planes", "breaking": "Emergency squawk", "urgent": True, "why": "Emergency squawk 7700",
            "source": source, "score": 90}


def test_a_breaking_scene_waits_until_it_is_seen_twice_a_little_apart():
    watch, quiet = BreakingWatch(), {"key": "trains:Leeds", "kind": "trains", "score": 40}
    assert watch.scenes([_squawk(), quiet], 1000) == [quiet]                 # first reading: held back altogether
    assert watch.scenes([_squawk(), quiet], 1020) == [quiet]                 # again, but too soon after
    shown = watch.scenes([_squawk(), quiet], 1000 + CONFIRM_SECONDS)
    assert [s["key"] for s in shown] == ["plane:a1", "trains:Leeds"]
    assert shown[0]["checked"] == f"Checked: seen in 3 live readings over {CONFIRM_SECONDS} seconds"
    assert shown[0]["source"] == shown[0]["checked"] and shown[0]["urgent"]
    # A source already named keeps its place, the check after it.
    later = watch.scenes([_squawk("ADS-B Exchange")], 1000 + CONFIRM_SECONDS + 30)
    assert later[0]["source"].startswith("ADS-B Exchange · Checked: seen in 4 live readings")
    # One reading only, however long ago: never confirmed.
    assert BreakingWatch().scenes([_squawk()], 5000) == []
    # Gone for a quarter of an hour, then back: checked afresh.
    assert watch.scenes([_squawk()], 1000 + CONFIRM_SECONDS + 30 + FORGET_SECONDS + 1) == []


def test_a_breaking_alert_is_an_ordinary_news_line_until_confirmed():
    watch = BreakingWatch()
    items = [{"tag": "RAIL", "text": "Lines closed between Crewe and Stafford", "alert": True}, {"tag": "ROADS", "text": "M6 queues"}]
    assert watch.news(items, 1000) == [{"tag": "RAIL", "text": "Lines closed between Crewe and Stafford"}, items[1]]
    assert watch.news(items, 1000 + CONFIRM_SECONDS)[0]["alert"] is True
    assert items[0]["alert"] is True                                          # the caller's list is left as it was


def test_the_first_screen_gets_a_quick_picture_and_the_full_one_follows(monkeypatch):
    client = _client(monkeypatch)
    calls, done = [], threading.Event()

    def build(quick=False):
        calls.append(quick)
        if not quick:
            done.set()
        return {"scenes": [{"key": "quick" if quick else "full"}]}
    monkeypatch.setattr(tv_server, "_tv_build", build)
    monkeypatch.setattr(tv_server, "_tv_cache", (-1e9, {}))
    assert client.get("/api/tv").json()["scenes"][0]["key"] == "quick"
    assert done.wait(2)
    for _ in range(40):
        if tv_server._tv_cache[1]["scenes"][0]["key"] == "full":
            break
        time.sleep(0.05)
    assert calls == [True, False] and tv_server._tv_cache[1]["scenes"][0]["key"] == "full"


def test_the_start_up_build_waits_for_the_first_trains_then_builds_quick_and_full(monkeypatch):
    calls, seen = [], iter([10, 50, 400])
    monkeypatch.setattr(main.state, "all", lambda **kw: [None] * next(seen))
    monkeypatch.setattr(tv_server, "_tv_cache", (-1e9, {}))
    monkeypatch.setattr(tv_server, "_tv_refresh", lambda quick=False: calls.append(quick))
    slept = []
    monkeypatch.setattr(main.time, "sleep", lambda s: slept.append(s))
    tv_server._tv_warm(wait=60, every=5)
    assert slept == [5, 5] and calls == [True, False]
    # No trains at all: it gives up waiting and builds anyway.
    calls.clear()
    slept.clear()
    monkeypatch.setattr(main.state, "all", lambda **kw: [])
    tv_server._tv_warm(wait=20, every=5)
    assert slept == [5, 5, 5, 5] and calls == [True, False]


def test_the_quick_build_leaves_out_the_slow_parts(monkeypatch):
    client = _client(monkeypatch)
    slow = []
    monkeypatch.setattr(main, "_specials_today", lambda: slow.append("specials") or [])
    monkeypatch.setattr(main, "_did_you_know", lambda: slow.append("facts") or [])
    monkeypatch.setattr(tv_server, "_tv_boards", lambda board, now: slow.append("boards") or [])
    quick = tv_server._tv_build(quick=True)
    assert slow == [] and quick["scenes"] and "news" in quick
    tv_server._tv_build()
    assert slow == ["specials", "facts", "boards"]
    del client


# --- the detectors ------------------------------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from app.tv import AIRPORTS, AirportTraffic  # noqa: E402
from app.tv_breaking import GoArounds, punctuality_drop, quiet_airports, very_late_train  # noqa: E402
from tests.test_tv import _vehicle  # noqa: E402

LONDON = ZoneInfo("Europe/London")
HEATHROW = next(a for a in AIRPORTS if a["place"] == "Heathrow")
T0 = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)


def _jet(feet, east_km, at, **kw):
    """An airliner east of Heathrow on the approach, ``feet`` above the sea."""
    base = dict(id="a1", type="aircraft", name="BAW117", lat=HEATHROW["lat"], lon=HEATHROW["lon"] + east_km / 69.4,
                altitude_ft=feet, speed=150, aircraft_model="Airbus A320", last_updated=T0 + timedelta(seconds=at))
    return _vehicle(**(base | kw))


def _fly(watch, readings, **kw):
    """Feed one plane's readings (feet, km east, seconds) to the watch, one build each."""
    for feet, km, at in readings:
        watch.observe([_jet(feet, km, at, **kw)], 1000 + at)
    return watch.scenes([_jet(*readings[-1], **kw)], T0.astimezone(LONDON) + timedelta(seconds=readings[-1][2]))


APPROACH = [(2600, 9, 0), (1900, 7, 25), (1250, 5, 50), (700, 3, 75)]


def test_a_plane_that_comes_down_on_the_approach_and_climbs_away_is_a_go_around():
    found = _fly(GoArounds(), APPROACH + [(1400, 2, 100), (2300, 1, 125)])
    assert len(found) == 1
    scene = found[0]
    assert scene["breaking"] == "Go-around at Heathrow" and scene["follow"] == "a1" and scene["kind"] == "planes"
    assert scene["why"] == "Go-around at Heathrow: BAW117 climbed away instead of landing"
    assert scene["stats"][0]["value"] == "620 ft" and scene["list"][0]["main"].startswith("Came down to 620 ft, 3")
    assert scene["list"][0]["sub"] == "At 14:01"


def test_landings_take_offs_and_bad_readings_are_not_go_arounds():
    # Landing: down to the runway and no climb.
    assert _fly(GoArounds(), APPROACH + [(300, 2, 100), (150, 1, 125)]) == []
    # Taking off: it never came down first.
    assert _fly(GoArounds(), [(400, 1, 0), (1100, 3, 25), (1900, 5, 50), (2700, 7, 75)]) == []
    # One altitude far out of line with the rest: a glitch, not a go-around.
    assert _fly(GoArounds(), [(3000, 9, 0), (2950, 8, 25), (400, 7, 50), (2900, 6, 75), (2950, 5, 100)]) == []
    # A helicopter, and a slow light aircraft, are left alone.
    assert _fly(GoArounds(), APPROACH + [(1400, 2, 100), (2300, 1, 125)], aircraft_category="A7") == []
    assert _fly(GoArounds(), APPROACH + [(1400, 2, 100), (2300, 1, 125)], speed=70) == []
    # The same report seen again by the next build is not a new reading.
    watch = GoArounds()
    for _ in range(5):
        watch.observe([_jet(1250, 5, 50)], 1000)
    assert len(watch.tracks["a1"]) == 1


def _traffic(moves):
    """AirportTraffic's record: (minutes before now, airport) per movement."""
    return {f"m{i}": (10_000 - minutes * 60, place, "arr") for i, (minutes, place) in enumerate(moves)}


def test_a_busy_airport_with_nothing_moving_for_twenty_minutes_while_the_others_carry_on():
    busy_then = [(m, "Gatwick") for m in range(22, 60, 2)]                 # 19 movements, the last 22 minutes ago
    elsewhere = [(m, "Heathrow") for m in range(1, 20, 3)]
    afternoon = datetime(2026, 12, 19, 15, 0, tzinfo=LONDON)
    found = quiet_airports(_traffic(busy_then + elsewhere), begun=0, clock=10_000, now=afternoon)
    assert [s["breaking"] for s in found] == ["Nothing moving at Gatwick"]
    assert found[0]["why"] == "Nothing has landed at or taken off from Gatwick for 22 minutes"
    assert found[0]["list"][0]["main"] == "Last plane in or out at 14:38"
    # The feed itself gone quiet (nothing anywhere): not the airport's news.
    assert quiet_airports(_traffic(busy_then), begun=0, clock=10_000, now=afternoon) == []
    # Watching for under an hour, at night, or an airport that was never busy: nothing.
    assert quiet_airports(_traffic(busy_then + elsewhere), begun=8000, clock=10_000, now=afternoon) == []
    assert quiet_airports(_traffic(busy_then + elsewhere), begun=0, clock=10_000, now=afternoon.replace(hour=23)) == []
    assert quiet_airports(_traffic(busy_then[:5] + elsewhere), begun=0, clock=10_000, now=afternoon) == []
    # Still moving: nothing.
    assert quiet_airports(_traffic(busy_then + elsewhere + [(4, "Gatwick")]), begun=0, clock=10_000, now=afternoon) == []


def test_the_airport_count_knows_when_it_started_on_the_steady_clock():
    traffic = AirportTraffic()
    traffic.observe([], datetime(2026, 12, 19, 14, 0, tzinfo=LONDON), 500.0)
    traffic.observe([], datetime(2026, 12, 19, 14, 1, tzinfo=LONDON), 560.0)
    assert traffic.begun == 500.0


def _samples(values, end=datetime(2026, 12, 19, 17, 30, tzinfo=LONDON), trains=900):
    return [{"t": (end - timedelta(minutes=5 * (len(values) - 1 - i))).isoformat(timespec="minutes"), "on_time": v,
             "trains": trains, "aircraft": 300} for i, v in enumerate(values)]


def test_punctuality_falling_fast_across_britain_from_two_readings_in_a_row():
    falling = _samples([90, 90, 89, 89, 88, 86, 84, 81, 79, 77])
    scene = punctuality_drop(falling, datetime(2026, 12, 19, 17, 32, tzinfo=LONDON))
    assert scene["breaking"] == "Punctuality falling" and scene["card"]
    assert scene["why"] == "Trains across Britain are running late: 77% on time, down from 89% half an hour ago"
    # Only the latest reading down: it could be one bad reading, so not yet.
    assert punctuality_drop(_samples([90, 90, 89, 89, 88, 88, 88, 88, 88, 77]), datetime(2026, 12, 19, 17, 32, tzinfo=LONDON)) is None
    # Down, but still a good day; a small night-time sample; readings gone stale: nothing.
    assert punctuality_drop(_samples([97, 97, 97, 97, 96, 95, 93, 90, 88, 86]), datetime(2026, 12, 19, 17, 32, tzinfo=LONDON)) is None
    assert punctuality_drop(_samples([90] * 7 + [79, 77], trains=120), datetime(2026, 12, 19, 17, 32, tzinfo=LONDON)) is None
    assert punctuality_drop(falling, datetime(2026, 12, 19, 18, 30, tzinfo=LONDON)) is None


def test_a_passenger_train_two_hours_late_and_reporting_now():
    now = datetime(2026, 12, 19, 15, 0, tzinfo=LONDON)
    recent = now - timedelta(minutes=3)

    def train(**kw):
        base = dict(id="t1", headcode="1S66", lat=54.9, lon=-2.9, delay_minutes=137, operator="Avanti West Coast",
                    origin="LONDON EUSTON", destination="GLASGOW CENTRAL", next_location="CARLISLE", last_updated=recent)
        return _vehicle(**(base | kw))
    scene = very_late_train([train(), train(id="t2", headcode="2C10", delay_minutes=125)], now)
    assert scene["breaking"] == "Very late train" and scene["follow"] == "t1"
    assert scene["why"] == "1S66 London Euston to Glasgow Central is running 2 hours 17 min late"
    assert scene["key"] == "verylate:2026121915"                                  # one an hour at most
    assert very_late_train([train(delay_minutes=95)], now) is None                # late, not very late
    assert very_late_train([train(headcode="6M50")], now) is None                 # freight
    assert very_late_train([train(last_updated=now - timedelta(hours=1))], now) is None   # an old report
    assert very_late_train([train(delay_minutes=900)], now) is None               # not believable


def test_a_motorway_shut_by_an_incident_is_breaking_and_roadworks_are_not():
    from app.tv_traffic import _incident_scene
    crash = SimpleNamespace(id="r1", type="incident", road="M6", lat=52.6, lon=-2.0, direction="northbound", source="National Highways",
                            details={}, reason=None)
    plain = {"what": "Road closed", "title": "M6 closed", "level": "severe", "rank": 4, "when": "Now", "impact": "", "why": "Collision"}
    assert _incident_scene(crash, plain, [], [])["breaking"] == "M6 closed"
    works = SimpleNamespace(**{**crash.__dict__, "type": "road"})
    assert "breaking" not in _incident_scene(works, plain, [], [])
    a_road = SimpleNamespace(**{**crash.__dict__, "road": "A38"})
    assert "breaking" not in _incident_scene(a_road, plain, [], [])


def test_the_feed_runs_each_detector_on_its_own(monkeypatch):
    import app.tv_breaking as tb
    monkeypatch.setattr(tv_server, "_tv_airports", AirportTraffic())
    monkeypatch.setattr(tv_server, "_tv_history", SimpleNamespace(recent=lambda now, hours=24: []))
    monkeypatch.setattr(tv_server, "_tv_go_arounds", None)
    monkeypatch.setattr(tb, "quiet_airports", lambda *a: 1 / 0)                  # one detector broken
    now = datetime(2026, 12, 19, 15, 0, tzinfo=LONDON)
    late = _vehicle(id="t1", headcode="1S66", lat=54.9, lon=-2.9, delay_minutes=137, last_updated=now - timedelta(minutes=3))
    found = tv_server._tv_breaking_now([late], [], now, 1000.0)
    assert [s["breaking"] for s in found] == ["Very late train"]
    assert found[0]["news"] and found[0]["link"] and "sun" in found[0]


def test_a_snapshot_left_unasked_for_hours_is_never_shown(monkeypatch):
    """Nobody watched from 06:45 to noon: the first screen got the 06:45 picture
    (the night look, 22 trains at 100% on time) for its first half minute."""
    client = _client(monkeypatch)
    calls = []

    def build(quick=False):
        calls.append(quick)
        return {"scenes": [{"key": "quick" if quick else "full"}]}
    monkeypatch.setattr(tv_server, "_tv_build", build)
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic() - 5 * 3600, {"scenes": [{"key": "06:45"}]}))
    assert client.get("/api/tv").json()["scenes"][0]["key"] == "quick"
    for _ in range(40):
        if tv_server._tv_cache[1]["scenes"][0]["key"] == "full":
            break
        time.sleep(0.05)
    assert calls[:2] == [True, False]
    # A snapshot a minute old is still answered at once, and rebuilt behind it.
    release = threading.Event()
    monkeypatch.setattr(tv_server, "_tv_build", lambda quick=False: release.wait(5) and {"scenes": [{"key": "rebuilt"}]})
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic() - 60, {"scenes": [{"key": "minute"}]}))
    assert client.get("/api/tv").json()["scenes"][0]["key"] == "minute"
    release.set()


def test_with_no_screen_open_a_snapshot_is_still_built_every_few_minutes(monkeypatch):
    import asyncio
    built, naps = [], []

    async def nap(seconds):
        naps.append(seconds)
        if len(naps) > 3:
            raise asyncio.CancelledError
    # A build left running by an earlier test would save its fresh snapshot
    # over the old one below, or hold the lock: let it finish.
    import threading
    with tv_server._tv_building:
        pass
    monkeypatch.setattr(main.asyncio, "sleep", nap)
    monkeypatch.setattr(tv_server, "_tv_refresh", lambda quick=False: built.append(quick))
    monkeypatch.setattr(tv_server, "_tv_building", threading.Lock())
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic() - tv_server.TV_KEEP_WARM_SECONDS - 1, {"scenes": []}))
    try:
        asyncio.run(tv_server._tv_keep_warm_loop())
    except asyncio.CancelledError:
        pass
    assert built                                         # an old snapshot is rebuilt with nobody asking
    built.clear()
    naps.clear()
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic(), {"scenes": []}))
    try:
        asyncio.run(tv_server._tv_keep_warm_loop())
    except asyncio.CancelledError:
        pass
    assert built == []                                   # a fresh one is left alone


def test_a_build_lets_go_of_the_lock_it_took_even_if_the_lock_was_changed_meanwhile(monkeypatch):
    # A build left running by one test outlived it: it let go of the next
    # test's lock (an error) and held the real one for good, so no screen
    # could start a build again.
    import threading
    real = threading.Lock()
    monkeypatch.setattr(tv_server, "_tv_building", real)

    def build(quick=False):
        monkeypatch.setattr(tv_server, "_tv_building", threading.Lock())
        return {"scenes": []}
    monkeypatch.setattr(tv_server, "_tv_build", build)
    monkeypatch.setattr(tv_server, "_tv_cache", (0, {"scenes": []}))
    tv_server._tv_refresh()
    assert not real.locked() and not tv_server._tv_building.locked()
