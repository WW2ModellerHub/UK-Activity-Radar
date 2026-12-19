"""Breaking news on the TV is checked before it goes out: seen in two live
readings a little apart. And a freshly started server has a picture for the
screens at once, not after a minute and a half."""
import threading
import time

from app import main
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
    monkeypatch.setattr(main, "_tv_build", build)
    monkeypatch.setattr(main, "_tv_cache", (-1e9, {}))
    assert client.get("/api/tv").json()["scenes"][0]["key"] == "quick"
    assert done.wait(2)
    for _ in range(40):
        if main._tv_cache[1]["scenes"][0]["key"] == "full":
            break
        time.sleep(0.05)
    assert calls == [True, False] and main._tv_cache[1]["scenes"][0]["key"] == "full"


def test_the_start_up_build_waits_for_the_first_trains_then_builds_quick_and_full(monkeypatch):
    calls, seen = [], iter([10, 50, 400])
    monkeypatch.setattr(main.state, "all", lambda **kw: [None] * next(seen))
    monkeypatch.setattr(main, "_tv_cache", (-1e9, {}))
    monkeypatch.setattr(main, "_tv_refresh", lambda quick=False: calls.append(quick))
    slept = []
    monkeypatch.setattr(main.time, "sleep", lambda s: slept.append(s))
    main._tv_warm(wait=60, every=5)
    assert slept == [5, 5] and calls == [True, False]
    # No trains at all: it gives up waiting and builds anyway.
    calls.clear()
    slept.clear()
    monkeypatch.setattr(main.state, "all", lambda **kw: [])
    main._tv_warm(wait=20, every=5)
    assert slept == [5, 5, 5, 5] and calls == [True, False]


def test_the_quick_build_leaves_out_the_slow_parts(monkeypatch):
    client = _client(monkeypatch)
    slow = []
    monkeypatch.setattr(main, "_specials_today", lambda: slow.append("specials") or [])
    monkeypatch.setattr(main, "_did_you_know", lambda: slow.append("facts") or [])
    monkeypatch.setattr(main, "_tv_boards", lambda board, now: slow.append("boards") or [])
    quick = main._tv_build(quick=True)
    assert slow == [] and quick["scenes"] and "news" in quick
    main._tv_build()
    assert slow == ["specials", "facts", "boards"]
    del client
