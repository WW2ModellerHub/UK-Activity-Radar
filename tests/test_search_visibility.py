"""Pages search engines were sent to that answered "Busy", or answered nothing."""
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app import main
from app.aircraft_seo_pages import aircraft_landing_page, live_aircraft
from app.bus_route_pages import bus_title
from app.kept_pages import KeptPages

KEY = "journey:TST:END"


@pytest.fixture(autouse=True)
def _no_copy_in_memory(monkeypatch):
    monkeypatch.setitem(main._runtime, "memory_now_mb", 900.0)
    main._seo_page_cache.pop(KEY, None)
    yield
    main._seo_page_cache.pop(KEY, None)


def _never():
    raise AssertionError("must not plan")


def _age(seconds):
    import os
    import time
    file = main._kept_journeys._file(KEY)
    os.utime(file, (time.time() - seconds,) * 2)


def test_a_journey_page_survives_a_restart_and_a_server_short_of_memory(monkeypatch):
    assert main._cached_page(KEY, 60, lambda: "<h1>Built</h1>", planner=True).status_code == 200
    main._seo_page_cache.pop(KEY)                                    # restarted
    assert main._cached_page(KEY, 60, _never, planner=True).body == b"<h1>Built</h1>"
    _age(3 * 86400)
    monkeypatch.setitem(main._runtime, "memory_now_mb", 1750.0)      # where the live server sits
    assert main._cached_page(KEY, 60, _never, planner=True).body == b"<h1>Built</h1>"


def test_without_a_copy_a_server_short_of_memory_still_says_busy(monkeypatch):
    monkeypatch.setitem(main._runtime, "memory_now_mb", 1750.0)
    with pytest.raises(HTTPException) as busy:
        main._cached_page(KEY, 60, _never, planner=True)
    assert busy.value.status_code == 503


def test_an_old_copy_is_built_again_when_there_is_room_and_shown_when_that_fails():
    main._kept_journeys.put(KEY, "old")
    _age(3 * 86400)

    def loading():
        raise HTTPException(status_code=503, detail="Timetables are loading")
    assert main._cached_page(KEY, 60, loading, planner=True).body == b"old"
    assert main._cached_page(KEY, 60, lambda: "new", planner=True).body == b"new"
    assert main._kept_journeys.get(KEY) == "new"


def test_a_copy_past_its_age_is_not_shown_and_a_full_disk_stops_nothing(tmp_path):
    kept = KeptPages(tmp_path / "pages", -1)
    kept.put("a", "page")
    assert kept.get("a") is None and kept.age("a") is None
    (tmp_path / "file").write_text("")
    KeptPages(tmp_path / "file", 60).put("a", "page")                # not a folder: no error


def test_the_sitemap_lists_only_journeys_that_answer(monkeypatch):
    stations = [{"name": "Hinckley", "crs": "HNK", "lat": 52.535, "lon": -1.372, "path": "/station/hinckley-hnk"},
                {"name": "Coventry", "crs": "COV", "lat": 52.401, "lon": -1.513, "path": "/station/coventry-cov"}]
    monkeypatch.setattr(main, "_stations", lambda: stations)
    monkeypatch.setattr(main, "_MIN_PUBLIC_STATION_DIRECTORY", 0)
    assert main._sitemap_paths("journeys") == ["/journeys"]
    main._kept_journeys.put("journey:HNK:COV", "page")
    assert main._sitemap_paths("journeys") == ["/journeys", "/journeys/hinckley-to-coventry"]


def _aircraft(name, category=None, subtype=None, **more):
    return SimpleNamespace(**{"id": name, "type": "aircraft", "name": name, "aircraft_category": category, "cool_subtype": subtype,
                              "cool_score": 50, "cool_badge": None, "altitude_ft": 1200, "aircraft_model": None,
                              "aircraft_type_code": None, "operator": None, "lat": 53.8, "lon": -1.5, **more})


HELICOPTER = "Helicopter / rotorcraft"


def test_aircraft_pages_open_with_the_answer_but_never_place_police_or_medical_flights():
    live = live_aircraft([_aircraft("NPAS21", HELICOPTER), _aircraft("HELIMED99", HELICOPTER, type="sar"),
                          _aircraft("RRR7201", subtype="military-transport", aircraft_model="Airbus A400M"),
                          _aircraft("EZY12"), _aircraft("PARKED", HELICOPTER, status="on ground")])
    assert (live["up"], live["helicopters"], live["police"], live["ambulances"], live["military"]) == (4, 2, 1, 1, 1)
    pages = {path: aircraft_landing_page("https://radar.example", path, live) for path in
             ("/police-helicopter-tracker", "/air-ambulance-tracker", "/helicopter-tracker", "/military-aircraft-tracker", "/what-plane-is-above-me")}
    assert "1 police helicopter is showing over the UK" in pages["/police-helicopter-tracker"]
    assert "1 air ambulance is showing" in pages["/air-ambulance-tracker"]
    assert "2 helicopters are showing" in pages["/helicopter-tracker"]
    assert "RRR7201, an Airbus A400M" in pages["/military-aircraft-tracker"]
    assert "4 aircraft are flying" in pages["/what-plane-is-above-me"]
    for html in pages.values():
        assert "NPAS21" not in html and "HELIMED99" not in html
    assert "Right now" not in aircraft_landing_page("https://radar.example", "/helicopter-tracker", live_aircraft([]))


def test_pages_that_repeated_a_better_one_send_people_there():
    client = TestClient(main.app)
    for old, new in (("/live-trains/birmingham-new-street", "/station/birmingham-new-street-bhm"), ("/uk-train-cancellations", "/rail-now")):
        reply = client.get(old, follow_redirects=False)
        assert reply.status_code == 301 and reply.headers["location"] == new
    assert client.get("/planes-over/birmingham").status_code == 200


def test_a_bus_title_never_loses_the_word_timetable():
    assert bus_title("274", "Lancaster Gate Station – Islington, Angel", "Metroline Travel") == "274 bus times, timetable and live map | Metroline Travel"
    assert bus_title("YX1", "Airport – Poole", "morebus") == "YX1 bus times, timetable and live map: Airport – Poole"
