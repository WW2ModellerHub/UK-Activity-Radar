"""Pages for search: the busiest train routes, and town to town bus and train journeys."""
from datetime import date
from types import SimpleNamespace

import app.main as main
from app.journey_pages import journey_page, journey_path, next_weekday, resolve, town_pairs
from app.popular_routes import PopularRoutes, busiest_pairs
from app.route_pages import route_page
from tests.test_seo_pages import _client, sitemap_text


def _trip(*codes):
    return SimpleNamespace(stops=[(code, None, None, None) for code in codes])


def test_each_stations_busiest_direct_destinations():
    trips = [_trip("NUN", "HNK", "LEI")] * 5 + [_trip("NUN", "COV")] * 8 + [_trip("NUN", "RUG")] * 2
    pairs = busiest_pairs(trips, per_station=2, min_trains=4)
    assert ("NUN", "COV", 8) in pairs and ("NUN", "HNK", 5) in pairs
    assert not any(a == "NUN" and b == "LEI" for a, b, _ in pairs)       # third busiest: not kept
    assert not any(b == "RUG" for _, b, _ in pairs)                      # too few trains a day
    assert ("HNK", "LEI", 5) in pairs and not any(a == "LEI" for a, _, _ in pairs)


def test_busiest_routes_are_kept_on_disk(tmp_path):
    routes = PopularRoutes(tmp_path / "popular.json")
    routes.refresh([_trip("NUN", "COV")] * 6, "2026-12-01")
    again = PopularRoutes(tmp_path / "popular.json")
    assert again.pairs() == [("NUN", "COV", 6)] and again.from_station("NUN") == [("COV", 6)]


def test_popular_train_routes_are_in_the_sitemap_and_on_station_pages(monkeypatch, tmp_path):
    client = _client(monkeypatch)
    routes = PopularRoutes(tmp_path / "popular.json")
    routes.refresh([_trip("RUG", "COV")] * 30, "2026-12-01")
    monkeypatch.setattr(main, "popular_routes", routes)
    assert "http://testserver/trains/rugby-to-coventry</loc>" in sitemap_text(client)
    page = client.get("/station/rugby-rug").text
    assert "Popular train routes from Rugby" in page
    assert '<a href="/trains/rugby-to-coventry">Rugby to Coventry trains</a> <small>30 direct a day</small>' in page


def test_train_route_pages_answer_the_usual_questions():
    frm = {"name": "Rugby", "crs": "RUG", "lat": 52.379, "lon": -1.25, "path": "/station/rugby-rug"}
    to = {"name": "Coventry", "crs": "COV", "lat": 52.401, "lon": -1.513, "path": "/station/coventry-cov"}
    trains = [{"depart": "07:10", "arrive": "07:22", "minutes": 12, "operator": "Avanti West Coast"},
              {"depart": "08:10", "arrive": "08:25", "minutes": 15, "operator": "West Midlands Trains"}]
    page = route_page("https://x.test", frm, to, {"trains": trains})
    assert '"@type": "FAQPage"' in page or '"@type":"FAQPage"' in page
    assert "How long is the train from Rugby to Coventry?" in page
    assert "2 direct trains today, the first at 07:10 and the last at 08:10." in page


def test_town_pairs_and_their_addresses():
    assert journey_path("Stratford-upon-Avon", "Leamington Spa") == "/journeys/stratford-upon-avon-to-leamington-spa"
    a, b = resolve("stratford-upon-avon-to-leamington-spa")
    assert (a[0], b[0]) == ("Stratford-upon-Avon", "Leamington Spa")
    assert resolve("hinckley-to-nowhere") is None
    stations = {"HNK": {"lat": 52.535, "lon": -1.372}, "COV": {"lat": 52.401, "lon": -1.513}, "EDB": {"lat": 55.952, "lon": -3.189}}
    names = {(a[0], b[0]) for a, b in town_pairs(stations)}
    assert ("Hinckley", "Coventry") in names and ("Coventry", "Hinckley") in names
    assert not any("Edinburgh" in pair for pair in names)                # too far for a bus page
    assert next_weekday(date(2026, 12, 4)) == date(2026, 12, 7)          # Friday → Monday


JOURNEY = {"type": "Bus + Train", "changes": 1, "departs": "2026-12-01T08:05:00+00:00", "arrives": "2026-12-01T08:52:00+00:00",
           "duration_minutes": 47, "legs": [
               {"mode": "bus", "route": "158", "from": "Hinckley Bus Station", "to": "Nuneaton Bus Station",
                "departs": "2026-12-01T08:05:00+00:00", "arrives": "2026-12-01T08:30:00+00:00", "towards": "Nuneaton"},
               {"mode": "walk", "minutes": 4, "from": "Nuneaton Bus Station", "to": "Nuneaton"},
               {"mode": "train", "operator": "West Midlands Trains", "from": "Nuneaton", "to": "Coventry",
                "departs": "2026-12-01T08:38:00+00:00", "arrives": "2026-12-01T08:52:00+00:00"}]}
BUS = {"type": "Bus", "changes": 0, "departs": "2026-12-01T08:10:00+00:00", "arrives": "2026-12-01T09:05:00+00:00",
       "duration_minutes": 55, "legs": [{"mode": "bus", "route": "48", "from": "Hinckley", "to": "Coventry Pool Meadow",
                                          "departs": "2026-12-01T08:10:00+00:00", "arrives": "2026-12-01T09:05:00+00:00"}]}


def test_a_journey_page_gives_the_quickest_way_and_the_bus_only_way():
    hinckley, coventry = resolve("hinckley-to-coventry")
    sa, sb = {"lat": 52.535, "lon": -1.372}, {"lat": 52.401, "lon": -1.513}
    page = journey_page("https://x.test", hinckley, coventry, sa, sb, date(2026, 12, 1),
                        {"journeys": [JOURNEY, BUS]}, {"journeys": [BUS]}, "/trains/hinckley-to-coventry")
    assert "<h1>Hinckley to Coventry by bus and train</h1>" in page
    assert "the quickest way is <strong>Bus 158 → Train</strong>: leave at 08:05 and arrive in Coventry at 08:52, 47 min door to door, 1 change." in page
    assert "By bus alone: Bus 48, leaving 08:10, arriving 09:05 (55 min)." in page
    assert "08:05 Bus 158 towards Nuneaton from Hinckley Bus Station, get off at Nuneaton Bus Station 08:30" in page
    assert 'href="/journeys/coventry-to-hinckley"' in page and 'href="/trains/hinckley-to-coventry"' in page
    assert "Is there a bus from Hinckley to Coventry?" in page
    assert "<title>Hinckley to Coventry by bus and train: times and journey planner | UK Activity Radar</title>" in page


def test_journey_pages_are_served_listed_and_linked(monkeypatch):
    client = _client(monkeypatch)
    stations = [{"name": "Hinckley", "crs": "HNK", "lat": 52.535, "lon": -1.372, "path": "/station/hinckley-hnk"},
                {"name": "Coventry", "crs": "COV", "lat": 52.401, "lon": -1.513, "path": "/station/coventry-cov"}]
    monkeypatch.setattr(main, "_stations", lambda: stations)
    calls = []

    class Planner:
        def __init__(self, *_):
            pass

        def plan(self, origin, destination, when, modes=frozenset({"bus", "train"})):
            calls.append((origin, when.weekday(), when.hour, modes))
            return {"journeys": [JOURNEY, BUS] if "train" in modes else [BUS]}
    monkeypatch.setattr("app.transit_planner.TransitPlanner", Planner)
    page = client.get("/journeys/hinckley-to-coventry")
    assert page.status_code == 200 and "Bus 158 → Train" in page.text
    assert calls[0][0] == (52.535, -1.372) and calls[0][1] < 5 and calls[0][2] == 8     # a weekday, 8am
    assert client.get("/journeys/Hinckley-to-Coventry", follow_redirects=False).status_code == 301
    assert client.get("/journeys/hinckley-to-atlantis").status_code == 404
    assert "/journeys/hinckley-to-coventry" in client.get("/journeys").text
    sitemap = sitemap_text(client)
    assert "http://testserver/journeys/hinckley-to-coventry</loc>" in sitemap and "http://testserver/journeys</loc>" in sitemap


def test_journey_pages_are_built_ahead_so_visitors_never_wait(monkeypatch):
    monkeypatch.setattr(main, "_prebuild_hour", lambda now=None: True)     # run as if at night
    # Every page missing or over four hours old is built in the background,
    # one at a time; a fresh one is left alone; a visitor then gets it at once.
    client = _client(monkeypatch)
    stations = [{"name": "Hinckley", "crs": "HNK", "lat": 52.535, "lon": -1.372, "path": "/station/hinckley-hnk"},
                {"name": "Coventry", "crs": "COV", "lat": 52.401, "lon": -1.513, "path": "/station/coventry-cov"}]
    monkeypatch.setattr(main, "_stations", lambda: stations)
    monkeypatch.setattr(main, "JOURNEY_PREBUILD_PAUSE_SECONDS", 0)
    calls = []

    class Planner:
        def __init__(self, *_):
            pass

        def plan(self, origin, destination, when, modes=frozenset({"bus", "train"})):
            calls.append(origin)
            # Building ahead holds the one planner slot: two planners at once
            # took the server past its memory.
            assert not main._planner_build_slots.acquire(blocking=False)
            return {"journeys": [JOURNEY, BUS] if "train" in modes else [BUS]}
    monkeypatch.setattr("app.transit_planner.TransitPlanner", Planner)
    for key in [k for k in main._seo_page_cache if k.startswith("journey:")]:
        main._seo_page_cache.pop(key)
    progress = {}
    first = main._prebuild_journey_pages_once(progress)
    assert first == {"built": 2, "fresh": 0, "failed": 0}           # Hinckley to Coventry, and back
    assert progress == {"built": 2, "fresh": 0, "failed": 0, "running": True,   # shown in /api/health as it goes
                        "current": "Coventry to Hinckley"}
    assert main._prebuild_journey_pages_once() == {"built": 0, "fresh": 2, "failed": 0}
    planned = len(calls)
    page = client.get("/journeys/hinckley-to-coventry")
    assert page.status_code == 200 and "Bus 158 → Train" in page.text
    assert len(calls) == planned                                    # served from the page built ahead


def test_a_train_route_page_links_the_other_busy_routes_from_both_ends(monkeypatch, tmp_path):
    # Route pages were reached only from one station page; now from their neighbours too.
    client = _client(monkeypatch)
    stations = [{"name": n, "crs": c, "lat": 52.4, "lon": -1.5, "path": f"/station/{n.lower()}-{c.lower()}"}
                for n, c in (("Rugby", "RUG"), ("Coventry", "COV"), ("Birmingham New Street", "BHM"), ("Nuneaton", "NUN"))]
    monkeypatch.setattr(main, "_stations", lambda: stations)
    routes = PopularRoutes(tmp_path / "popular.json")
    routes.refresh([_trip("RUG", "COV")] * 30 + [_trip("RUG", "NUN")] * 20 + [_trip("COV", "BHM")] * 40, "2026-12-01")
    monkeypatch.setattr(main, "popular_routes", routes)
    page = client.get("/trains/rugby-to-coventry").text
    assert "More direct trains from Rugby" in page and 'href="/trains/rugby-to-nuneaton">Rugby to Nuneaton trains</a>' in page
    assert "More direct trains from Coventry" in page and 'href="/trains/coventry-to-birmingham-new-street"' in page
    assert 'href="/trains/rugby-to-coventry">' not in page.split("More direct trains")[1]      # not itself


def test_arrive_by_offers_the_latest_journeys_that_still_arrive_in_time(monkeypatch):
    # The planners search forward from a time: arrive by moves the start on
    # while everything found still arrives early, and keeps only what makes it.
    from datetime import datetime, timedelta
    from app.timeutils import london_tz
    trains = [(h, m) for h in range(6, 12) for m in (5, 35)]            # a train every 30 min, 25 min long
    asked = []

    def search(plan):
        start = datetime.fromisoformat(plan.depart_at)
        asked.append(start)
        found = []
        for h, m in trains:
            leave = datetime(2026, 12, 3, h, m, tzinfo=london_tz())
            if leave >= start and len(found) < 4:
                found.append({"type": "Direct", "departs": leave.isoformat(), "arrives": (leave + timedelta(minutes=25)).isoformat(), "legs": []})
        return {"status": "ok", "journeys": found}
    plan = main.JourneyPlanIn(origin_name="Hinckley", destination_name="Coleshill Parkway", origin_lat=52.5357, origin_lon=-1.3721,
                              destination_lat=52.5163, destination_lon=-1.7082, mode="train", arrive_by=True)
    arrive = datetime(2026, 12, 3, 9, 0, tzinfo=london_tz())
    result = main._plan_arriving_by(plan, arrive, search)
    departs = [j["departs"][11:16] for j in result["journeys"]]
    assert departs[:3] == ["08:35", "08:05", "07:35"]                      # latest first; 09:00 exactly is in time
    assert result["arrive_by"] == arrive.isoformat()
    late = main._plan_arriving_by(plan, datetime(2026, 12, 3, 5, 0, tzinfo=london_tz()), search)
    assert late["journeys"] == [] and "arrives by 05:00" in late["message"]


def test_memory_guard_lets_go_of_what_can_be_rebuilt_and_restarts_leave_a_record(tmp_path, monkeypatch):
    # The server restarted (out of memory) with no trace: the black box says
    # what it was doing, and the guard sheds train days and saved pages first.
    from datetime import date, datetime as real_datetime
    from app.timeutils import london_tz
    today = real_datetime.now(london_tz()).date()
    monkeypatch.setattr(main.rail_planner, "_days", {today: object(), date(2030, 1, 1): object()})
    main._store_page("journey:test", (0.0, "x" * 1000))
    main._store_page("journey:test2", (1.0, "y" * 1000))
    before = main._runtime.get("memory_shed", 0)
    main._shed_memory()
    assert list(main.rail_planner._days) == [today]
    assert main._runtime["memory_shed"] == before + 1
    monkeypatch.setattr(main, "RUNTIME_RECORD", tmp_path / "runtime-last.json")
    main._write_runtime_record()
    import json
    record = json.loads((tmp_path / "runtime-last.json").read_text())
    assert {"memory_mb", "requests_running", "caches", "uptime_seconds"} <= set(record)
    assert record["caches"]["rail_days"] == [today.isoformat()]


def test_the_guard_keeps_tomorrow_in_the_evening_and_the_prebuild_waits_for_memory(monkeypatch):
    # Dropping tomorrow at 6pm only had the next plan build it again (the
    # memory climbed straight back), and the page prebuild piled on top.
    from datetime import date, datetime as real_datetime
    from app.timeutils import london_tz
    evening = real_datetime(2026, 12, 3, 18, 30, tzinfo=london_tz())
    days = {date(2026, 12, 2): object(), date(2026, 12, 3): object(), date(2026, 12, 4): object(), date(2026, 12, 6): object()}
    monkeypatch.setattr(main.rail_planner, "_days", dict(days))
    main._shed_memory(evening)
    assert sorted(main.rail_planner._days) == [date(2026, 12, 3), date(2026, 12, 4)]
    small_hours = real_datetime(2026, 12, 4, 1, 0, tzinfo=london_tz())
    assert main._days_needed_now(small_hours) == {date(2026, 12, 3), date(2026, 12, 4)}
    readings = iter([1700.0, 1600.0, 1400.0])
    monkeypatch.setattr(main, "_memory_mb", lambda: next(readings))
    monkeypatch.setattr(main.time, "sleep", lambda seconds: None)
    assert main._memory_settles(1450, 60) is True
    monkeypatch.setattr(main, "_memory_mb", lambda: 1700.0)
    assert main._memory_settles(1450, 0) is False


def test_journey_pages_are_only_built_ahead_at_night_when_memory_is_spare():
    from datetime import datetime as real_datetime
    from app.timeutils import london_tz
    assert main._prebuild_hour(real_datetime(2026, 12, 5, 3, 0, tzinfo=london_tz()))
    assert not main._prebuild_hour(real_datetime(2026, 12, 5, 9, 0, tzinfo=london_tz()))
    assert not main._prebuild_hour(real_datetime(2026, 12, 5, 6, 0, tzinfo=london_tz()))
