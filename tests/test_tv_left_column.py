"""The TV's left column: who is running the trains, freight on the move, and
the totals that tick every second; and the weather where the map is."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import main, tv_server
from app.schedule_store import ScheduleStore
from app.tv import operator_share
from app.tv_counters import JOURNEYS_PER_TRAIN_KM, MILES_PER_KM, DayCounters
from app.tv_freight import along, freight_widget

LONDON = ZoneInfo("Europe/London")


def _train(id, headcode, lat, lon, origin="", destination="", schedule_id=None, operator="", **kw):
    return SimpleNamespace(id=id, headcode=headcode, name=headcode, lat=lat, lon=lon, origin=origin, destination=destination,
                           schedule_id=schedule_id, operator=operator, cancelled_at=kw.get("cancelled_at"),
                           terminated_at=kw.get("terminated_at"), cool_subtype=None)


# --- who is running the trains ---------------------------------------------

def test_each_companys_share_of_the_passenger_trains_moving_the_biggest_first():
    rows = [{"operator": "Northern", "running": 420, "late": 60, "cancelled": 20},
            {"operator": "Southern", "running": 300, "late": 30, "cancelled": 0},
            {"operator": "c2c", "running": 8, "late": 0, "cancelled": 0},
            {"operator": "Avanti West Coast", "running": 90, "late": 30, "cancelled": 0},
            {"operator": "Lumo", "running": 4, "late": 1, "cancelled": 4},          # every train cancelled: none moving
            {"operator": "GWR", "running": 200, "late": 20, "cancelled": 0},
            {"operator": "Merseyrail", "running": 60, "late": 1, "cancelled": 0},
            {"operator": "ScotRail", "running": 250, "late": 25, "cancelled": 0}]
    share = operator_share(rows, limit=5)
    assert share["total"] == 400 + 300 + 8 + 90 + 200 + 60 + 250
    names = [p["operator"] for p in share["parts"]]
    assert names == ["Northern", "Southern", "ScotRail", "GWR", "Avanti West Coast", "Others"]
    assert share["parts"][0] == {"operator": "Northern", "trains": 400, "on_time": 85, "share": 31}
    assert share["parts"][-1] == {"operator": "Others", "trains": 68, "on_time": None, "companies": 2, "share": 5}
    assert 98 <= sum(p["share"] for p in share["parts"]) <= 102
    # On the screen, eight by name: with seven companies running, no "Others".
    assert [p["operator"] for p in operator_share(rows)["parts"]] == [
        "Northern", "Southern", "ScotRail", "GWR", "Avanti West Coast", "Merseyrail", "c2c"]
    assert operator_share([]) == {"total": 0, "parts": []}
    # Under ten trains, no on-time figure: two late of three is not "33% on time" news.
    assert operator_share([{"operator": "Grand Central", "running": 3, "late": 2}])["parts"][0]["on_time"] is None


# --- freight on the move ---------------------------------------------------

def test_how_far_along_its_timetabled_way_a_train_is():
    way = [[52.0, -1.0], [52.0, 0.0], [52.0, 1.0]]          # two equal stretches, due east
    share, km = along(way, 52.0, -0.5)
    assert abs(share - 0.25) < 0.01 and 135 < km < 139
    share, _ = along(way, 52.02, 0.5)                        # beside the second stretch, half way along it
    assert abs(share - 0.75) < 0.01
    assert along(way, 55.0, -4.0) is None                    # nowhere near: a wrong match says nothing
    assert along([[52.0, -1.0]], 52.0, -1.0) is None


def test_freight_on_the_move_the_longest_journeys_first_with_how_far_along():
    ways = {1: [[51.96, 1.33], [52.5, -1.9], [53.46, -2.32]],          # Felixstowe to Trafford Park
            2: [[51.5, -0.1], [51.6, -0.2]],                           # a short trip
            3: [[52.0, -1.0], [53.0, -1.0]]}
    trains = [
        _train("t:1", "4M23", 52.2, -0.5, "FELIXSTOWE NORTH F.L.T.", "TRAFFORD PARK F.L.T.", 1, "Freightliner"),
        _train("t:2", "6L90", 51.55, -0.15, "Willesden", "Cricklewood", 2, "Rail operator"),   # a stand-in, not a name
        _train("t:3", "1A23", 52.5, -1.0, "Leeds", "London Kings Cross", 3),      # passengers: not freight
        _train("t:4", "6E01", 52.5, -1.0, "Toton", "Toton", 3),                     # out and back: no from and to
        _train("t:5", "7Z12", 52.5, -1.0, "Doncaster", "Hither Green", None),       # no timetable: counted, not listed
        _train("t:6", "6M50", 52.5, -1.0, "Westbury", "Bescot", 3, cancelled_at=datetime(2026, 12, 21, tzinfo=timezone.utc)),
    ]
    got = freight_widget(trains, lambda t: ways.get(t.schedule_id, []))
    assert got["moving"] == 4                              # 4M23, 6L90, 6E01, 7Z12; not the cancelled one
    assert [r["headcode"] for r in got["rows"]] == ["4M23", "6L90"]
    first = got["rows"][0]
    assert first["from"].startswith("Felixstowe") and first["to"].startswith("Trafford Park")
    assert 10 <= first["along"] <= 40 and first["operator"] == "Freightliner" and first["miles"] > 100
    assert got["rows"][1]["operator"] == ""


def test_a_freight_trains_timetable_is_looked_up_once_and_only_a_few_each_build(monkeypatch):
    asked = []
    monkeypatch.setattr(tv_server, "_tv_freight_paths", {})
    monkeypatch.setattr(main.schedules, "timing_point_path", lambda sid: asked.append(sid) or [[52, -1], [53, -1]])
    trains = [SimpleNamespace(schedule_id=i) for i in range(1, 8)]
    path_of = tv_server._tv_freight_path([3])
    assert [len(path_of(t)) for t in trains] == [2, 2, 2, 0, 0, 0, 0]
    path_of = tv_server._tv_freight_path([3])                  # the next build: the next three, the first three kept
    assert [len(path_of(t)) for t in trains] == [2, 2, 2, 2, 2, 2, 0]
    assert asked == [1, 2, 3, 4, 5, 6]
    assert tv_server._tv_freight_path([3])(SimpleNamespace(schedule_id=None)) == []


def test_a_timetables_timing_points_in_order_as_a_way_to_measure_along(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    with sqlite3.connect(store.db_path) as conn:
        conn.executemany("INSERT INTO tiplocs(tiploc, description, lat, lon) VALUES (?,?,?,?)",
                         [("FLXSNFT", "Felixstowe North", 51.97, 1.32), ("TRFPKFT", "Trafford Park", 53.46, -2.32)])
        locations = [{"tiploc_code": "FLXSNFT"}, {"tiploc_code": "NOWHERE"}, {"tiploc_code": "TRFPKFT"}]
        conn.execute("INSERT INTO schedules(id, train_uid, locations_json) VALUES (7, 'L12345', ?)", (json.dumps(locations),))
    assert store.timing_point_path(7) == [[51.97, 1.32], [53.46, -2.32]]
    assert store.timing_point_path(8) == [] and store.timing_point_path(None) == []


# --- the totals that tick --------------------------------------------------

def test_miles_run_are_measured_from_each_trains_moves_and_journeys_estimated_from_them(tmp_path):
    path = tmp_path / "tv-counters.json"
    counters = DayCounters(path)
    t0 = datetime(2026, 12, 21, 5, 2, tzinfo=LONDON)          # just after the railway's day starts
    counters.observe(t0, [_train("a", "1A01", 52.0, -1.0), _train("f", "6M23", 53.0, -1.0),
                          _train("j", "2B02", 54.0, -1.0)])
    t1 = t0 + timedelta(seconds=60)
    counters.observe(t1, [_train("a", "1A01", 52.0 + 1 / 111.2, -1.0),      # 1 km in a minute: 60 km/h
                          _train("f", "6M23", 53.0 + 0.5 / 111.2, -1.0),    # freight: miles, but no journeys
                          _train("j", "2B02", 55.0, -1.0),                  # 111 km in a minute: a jump, left out
                          _train("n", "1N01", 50.0, -1.0)])                 # new: nothing to measure yet
    assert abs(counters.km - 1.5) < 0.01 and abs(counters.passenger_km - 1.0) < 0.01
    w = counters.widget(t1)
    assert w["since"] == "5am"
    miles, journeys = w["rows"]
    assert miles["key"] == "miles" and miles["value"] == round(1.5 * MILES_PER_KM)
    assert journeys == {"key": "journeys", "label": "Rail journeys", "estimate": True,
                        "value": round(1.0 * JOURNEYS_PER_TRAIN_KM), "per_second": journeys["per_second"]}
    assert miles["per_second"] > 0 and journeys["per_second"] > 0
    # Kept through a restart; the next day starts again from nothing, at five.
    again = DayCounters(path)
    assert abs(again.km - 1.5) < 0.01 and again.widget(t1)["since"] == "5am"
    again.observe(datetime(2026, 12, 22, 5, 1, tzinfo=LONDON), [])
    assert again.km == 0 and again.widget(datetime(2026, 12, 22, 5, 1, tzinfo=LONDON))["since"] == "5am"


def test_a_train_that_reports_every_few_minutes_is_timed_by_its_reports_not_by_the_looks():
    # The screen looks every 25 seconds; this train reports every three
    # minutes. Between reports it seems to stand still, then moves 3 km at
    # once: 60 km/h over its reports, not 430 km/h over one look.
    counters = DayCounters(None)
    t0 = datetime(2026, 12, 21, 9, 0, tzinfo=LONDON)
    counters.observe(t0 - timedelta(minutes=10), [])
    km = 1 / 111.2
    reported = t0
    for look in range(8):
        now = t0 + timedelta(seconds=25 * look)
        if look == 7:                                           # the next report, three minutes on
            reported = t0 + timedelta(seconds=180)
        lat = 52.0 + (3 * km if look == 7 else 0)
        train = _train("a", "1A01", lat, -1.0)
        train.last_updated = reported.astimezone(timezone.utc)
        counters.observe(now, [train])
    assert abs(counters.km - 3.0) < 0.01 and abs(counters.passenger_km - 3.0) < 0.01
    # Ticking at about the speed the moves came in from the first looks, not
    # climbing slowly from nothing.
    assert 0.01 < counters.rate_km < 0.03


def test_a_jump_between_two_reports_is_still_left_out_and_counting_carries_on_from_there():
    counters = DayCounters(None)
    t0 = datetime(2026, 12, 21, 9, 0, tzinfo=LONDON)
    km = 1 / 111.2

    def look(seconds, lat, reported):
        train = _train("a", "1A01", lat, -1.0)
        train.last_updated = (t0 + timedelta(seconds=reported)).astimezone(timezone.utc)
        counters.observe(t0 + timedelta(seconds=seconds), [train])

    look(0, 52.0, 0)
    look(30, 52.0 + 50 * km, 30)                               # 50 km in 30 seconds: matched to the wrong place
    assert counters.km == 0
    look(90, 52.0 + 51 * km, 90)                               # then 1 km on from there in a minute
    assert abs(counters.km - 1.0) < 0.01
    look(90 + 3600, 52.0 + 61 * km, 90 + 3600)                 # an hour without a report: its path is unknown
    assert abs(counters.km - 1.0) < 0.01


def test_counters_started_mid_day_say_since_when():
    counters = DayCounters(None)
    noon = datetime(2026, 12, 21, 12, 40, tzinfo=LONDON)
    counters.observe(noon, [])
    assert counters.widget(noon)["since"] == "12:40"
    # Before five in the morning it is still the railway's day before.
    late = datetime(2026, 12, 22, 2, 0, tzinfo=LONDON)
    counters.observe(late, [])
    assert counters.day == "2026-12-21" and counters.widget(late)["since"] == "12:40"
    # Running through five o'clock, the new day counts from five.
    counters.observe(datetime(2026, 12, 22, 4, 58, tzinfo=LONDON), [])
    counters.observe(datetime(2026, 12, 22, 5, 3, tzinfo=LONDON), [])
    assert counters.day == "2026-12-22" and counters.widget(datetime(2026, 12, 22, 9, 0, tzinfo=LONDON))["since"] == "5am"


def test_a_stale_file_from_yesterday_does_not_claim_since_five(tmp_path):
    path = tmp_path / "tv-counters.json"
    path.write_text(json.dumps({"day": "2026-12-20", "since": "2026-12-20T05:00+00:00", "km": 9000, "passenger_km": 8000}))
    counters = DayCounters(path)
    noon = datetime(2026, 12, 21, 12, 0, tzinfo=LONDON)       # the server was off overnight
    counters.observe(noon, [])
    assert counters.km == 0 and counters.widget(noon)["since"] == "12:00"


# --- the weather where the map is ------------------------------------------

def test_the_weather_where_the_map_is_says_rain_only_when_the_radar_shows_it(monkeypatch):
    weather = SimpleNamespace(get=lambda place: {"temp_c": 6} if place == "Leeds" else None)
    monkeypatch.setattr(tv_server, "_tv_weather", weather)
    monkeypatch.setattr(main.rain_radar, "rain_near", lambda lat, lon, km=15: {"max_mm_h": 3.1, "share": 0.6})
    scene = {"lat": 53.8, "lon": -1.55}
    tv_server._tv_scene_weather(scene)
    assert scene["temp"] == "Leeds 6°C" and scene["weather"] == {"place": "Leeds", "temp_c": 6, "rain": "Rain"}
    monkeypatch.setattr(main.rain_radar, "rain_near", lambda lat, lon, km=15: {"max_mm_h": 4.0, "share": 0.1})
    scene = {"lat": 53.8, "lon": -1.55}
    tv_server._tv_scene_weather(scene)                            # a shower nearby, not over the city
    assert scene["weather"] == {"place": "Leeds", "temp_c": 6}
    scene = {"lat": 57.5, "lon": -5.5}                       # far from any city: nothing said
    tv_server._tv_scene_weather(scene)
    assert "weather" not in scene and "temp" not in scene
