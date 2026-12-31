"""What a page asks other services for never holds the page up."""
import threading
import time

import app.main as main


def test_a_page_does_not_wait_for_a_slow_service(monkeypatch):
    # /station/leicester-lei took over 40 s on 31 Dec: four lookups at National
    # Rail, one after another, each allowed 12 s.
    monkeypatch.setattr(main, "PAGE_EXTRAS_SECONDS", 0.2)
    release = threading.Event()
    started = time.monotonic()
    try:
        found = main._page_extras(slow=lambda: release.wait(5), quick=lambda: ["a notice"], broken=lambda: 1 / 0)
    finally:
        release.set()
    assert time.monotonic() - started < 1.0
    assert found == {"quick": ["a notice"]}


def test_lookups_for_one_page_are_asked_side_by_side(monkeypatch):
    together = threading.Barrier(3, timeout=2)      # passes only if all three are being asked at once
    found = main._page_extras(a=together.wait, b=together.wait, c=together.wait)
    assert sorted(found.values()) == [0, 1, 2]


def test_a_station_page_is_built_without_what_did_not_come(monkeypatch):
    station = {"crs": "LEI", "name": "Leicester", "lat": 52.63, "lon": -1.12, "path": "/station/leicester-lei", "naptan": True}
    release = threading.Event()

    class Slow:
        def status(self):
            return {"stations": True, "disruptions": True}

        def station(self, crs):
            release.wait(5)

        station_disruptions = service_indicators = lambda self, *args: release.wait(5)

    monkeypatch.setattr(main, "PAGE_EXTRAS_SECONDS", 0.2)
    monkeypatch.setattr(main, "rdm", Slow())
    monkeypatch.setattr(main, "_stations", lambda: [station])
    monkeypatch.setattr(main, "_specials_today", lambda: [])
    monkeypatch.setattr(main, "_cached_page", lambda key, seconds, build, **_: build())
    from starlette.requests import Request
    request = Request({"type": "http", "method": "GET", "path": station["path"], "query_string": b"", "scheme": "https",
                       "headers": [(b"host", b"activityradar.uk")], "server": ("activityradar.uk", 443), "client": ("1.1.1.1", 1)})
    started = time.monotonic()
    try:
        page = main.station_page_route("leicester-lei", request)
    finally:
        release.set()
    assert time.monotonic() - started < 3
    assert "Leicester" in page
