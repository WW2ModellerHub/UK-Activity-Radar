"""Our own train journey planner: direct trains, changes, several options, from the timetable."""
import json
import sqlite3
from datetime import date, datetime

from app.rail_planner import RailPlanner
from app.timeutils import london_tz

DAY = date(2026, 12, 1)


class _Store:
    """Just enough of ScheduleStore: station codes and the day's schedules."""
    def __init__(self, tmp_path, trains):
        self.path = tmp_path / "s.db"
        with sqlite3.connect(self.path) as con:
            con.execute("CREATE TABLE tiplocs(tiploc TEXT, stanox TEXT, crs TEXT, description TEXT, lat REAL, lon REAL)")
            for tiploc, crs, name, lat, lon in (("LESTER", "LEI", "LEICESTER", 52.631, -1.125), ("NUNEATN", "NUN", "NUNEATON", 52.526, -1.464),
                                                ("HINCKLY", "HNK", "HINCKLEY", 52.536, -1.372), ("CVNTRY", "COV", "COVENTRY", 52.400, -1.513),
                                                ("BHAMNWS", "BHM", "BIRMINGHAM NEW STREET", 52.478, -1.899), ("NRBRO", "NBR", "NARBOROUGH", 52.571, -1.203)):
                con.execute("INSERT INTO tiplocs VALUES(?,?,?,?,?,?)", (tiploc, "", crs, name, lat, lon))
        self.trains = trains

    def _connect(self):
        return sqlite3.connect(self.path)

    def effective_rows(self, running_date):
        rows = []
        for uid, headcode, calls in self.trains:
            locations = [{"tiploc_code": t, "public_arrival": a, "public_departure": d, "scheduled_departure": d or a, "platform": p}
                         for t, a, d, p in calls]
            rows.append({"train_uid": uid, "signalling_id": headcode, "atoc_code": "EM", "train_category": "OO",
                         "locations_json": json.dumps(locations)})
        return rows


TRAINS = [
    # Leicester - Birmingham, direct, via Narborough, Hinckley and Nuneaton
    ("D1", "1N10", [("LESTER", None, "1000", "4"), ("NRBRO", "1009", "1010", None), ("HINCKLY", "1020", "1021", None),
                    ("NUNEATN", "1030", "1031", "2"), ("BHAMNWS", "1105", None, "7")]),
    # Leicester - Nuneaton fast, then Nuneaton - Coventry
    ("F1", "1N20", [("LESTER", None, "1015", "3"), ("NUNEATN", "1035", None, "1")]),
    ("C1", "2C30", [("NUNEATN", None, "1042", "6"), ("CVNTRY", "1059", None, "1")]),
    ("C2", "2C40", [("NUNEATN", None, "1038", "6"), ("CVNTRY", "1055", None, "1")]),
    ("D2", "1N12", [("LESTER", None, "1100", "4"), ("HINCKLY", "1118", "1119", None), ("BHAMNWS", "1205", None, "7")]),
]


def _planner(tmp_path):
    return RailPlanner(_Store(tmp_path, TRAINS))


def test_a_direct_train_and_the_next_ones_are_offered(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 9, 50, tzinfo=london_tz())
    result = planner.plan({"LEI": 0}, {"BHM": 0}, when)
    assert [j["legs"][0]["headcode"] for j in result["journeys"]] == ["1N10", "1N12"]
    first = result["journeys"][0]
    assert first["type"] == "Direct" and first["duration_minutes"] == 65
    assert first["legs"][0]["platform"] == "4" and first["legs"][0]["destination"] == "Birmingham New Street"


def test_a_journey_with_a_change_allows_time_to_change(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 9, 55, tzinfo=london_tz())
    journeys = planner.plan({"LEI": 0}, {"COV": 0}, when)["journeys"]
    first = journeys[0]
    assert first["type"] == "1 change"
    assert [(l["headcode"], l["origin"], l["destination"]) for l in first["legs"]] == [
        ("1N10", "Leicester", "Nuneaton"), ("2C40", "Nuneaton", "Coventry")]   # 8 minutes to change
    assert first["arrives"].endswith("10:55:00+00:00")
    # The fast 1N20 reaches Nuneaton at 10:35: 3 minutes is too tight for the 10:38, so it takes the 10:42.
    second = journeys[1]
    assert [l["headcode"] for l in second["legs"]] == ["1N20", "2C30"]


def test_a_place_is_planned_from_the_stations_within_walking_distance(tmp_path):
    planner = _planner(tmp_path)
    near = planner.stations_near(52.538, -1.370)
    assert near[0][0] == "HNK"
    walk = {crs: km / 0.075 for crs, km in near}
    result = planner.plan(walk, {"BHM": 0}, datetime(2026, 12, 1, 10, 0, tzinfo=london_tz()))
    assert result["journeys"][0]["legs"][0]["origin"] == "Hinckley"
    assert planner.station_by_name("Coventry") == "COV" and planner.station_by_name("nun") == "NUN" and planner.station_by_name("nowhere") is None


def test_a_late_evening_search_carries_on_into_the_next_morning(tmp_path):
    planner = _planner(tmp_path)
    when = datetime(2026, 12, 1, 22, 30, tzinfo=london_tz())
    journeys = planner.plan({"LEI": 0}, {"BHM": 0}, when)["journeys"]
    assert journeys and journeys[0]["departs"].startswith("2026-12-02T10:00")      # tomorrow's 10:00
    assert planner.day(date(2026, 12, 2)) is not None


def test_a_journey_can_be_planned_for_another_day(tmp_path):
    planner = _planner(tmp_path)
    journey = planner.plan({"LEI": 0}, {"COV": 0}, datetime(2026, 12, 5, 9, 55, tzinfo=london_tz()))["journeys"][0]
    assert journey["departs"].startswith("2026-12-05T10:00") and journey["type"] == "1 change"
