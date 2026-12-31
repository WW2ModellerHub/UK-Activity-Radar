"""The timetable change tracker: keep each day's timetable, compare either side of a change."""
import json
import sqlite3
from datetime import date

from app.rail_planner import RailPlanner
from app.timetable_change import (SnapshotStore, change_dates, delivery, nearest_change, operator_detail,
                                  operators_compared, pick_days, snapshot)

OLD, NEW = date(2026, 12, 9), date(2026, 12, 16)      # Wednesdays either side of 13 December


class _Store:
    def __init__(self, tmp_path, days):
        self.path = tmp_path / "s.db"
        with sqlite3.connect(self.path) as con:
            con.execute("CREATE TABLE tiplocs(tiploc TEXT, stanox TEXT, crs TEXT, description TEXT, lat REAL, lon REAL)")
            for tiploc, crs, name in (("CHRX", "CHX", "LONDON CHARING CROSS"), ("DRTFD", "DFD", "DARTFORD"),
                                      ("SEVNOKS", "SEV", "SEVENOAKS"), ("ASHFKY", "AFK", "ASHFORD INTERNATIONAL")):
                con.execute("INSERT INTO tiplocs VALUES(?,?,?,?,?,?)", (tiploc, "", crs, name, 51.5, 0.1))
        self.days = days

    def _connect(self):
        return sqlite3.connect(self.path)

    def each_effective_row(self, running_date, columns=None):
        return self.effective_rows(running_date)

    def effective_rows(self, running_date):
        out = []
        for n, (op, category, calls) in enumerate(self.days[running_date]):
            locations = [{"tiploc_code": t, "public_arrival": a, "public_departure": d} for t, a, d in calls]
            out.append({"train_uid": f"T{n}", "signalling_id": "2D00", "atoc_code": op, "train_category": category,
                        "locations_json": json.dumps(locations)})
        return out


def _train(dep, arr, to="DRTFD"):
    return ("SE", "OO", [("CHRX", None, dep), (to, arr, None)])


DAYS = {
    OLD: [_train("0700", "0745"), _train("0800", "0845"), _train("0900", "0930", "SEVNOKS"),
          ("SE", "BR", [("SEVNOKS", None, "1000"), ("ASHFKY", "1100", None)])],          # a replacement bus
    NEW: [_train("0630", "0710"), _train("0700", "0740"), _train("0800", "0840"), _train("2330", "0010"),
          _train("1000", "1100", "ASHFKY")],                                              # a new direct route, past midnight
}


def test_change_days_are_the_second_sunday_of_december_and_third_of_may():
    assert change_dates(2026) == [date(2026, 5, 17), date(2026, 12, 13)]
    assert nearest_change(date(2026, 12, 6)) == date(2026, 12, 13)
    assert nearest_change(date(2027, 1, 20)) == date(2026, 12, 13)
    assert nearest_change(date(2027, 4, 20)) == date(2027, 5, 16)


def test_a_snapshot_counts_trains_departures_and_journeys(tmp_path):
    planner = RailPlanner(_Store(tmp_path, DAYS))
    snap = snapshot(planner, OLD, hub_codes={"CHX"})
    assert snap["operators"]["Southeastern"] == {"services": 3, "buses": 1}
    assert snap["stations"]["CHX"]["Southeastern"] == [3, 420, 540]
    assert snap["pairs"]["Southeastern|CHX|DFD"] == [2, 45, 90]
    assert "Southeastern|SEV|AFK" not in snap["pairs"]                 # buses are not trains


def test_the_comparison_finds_more_trains_new_routes_and_faster_journeys(tmp_path):
    planner = RailPlanner(_Store(tmp_path, DAYS))
    store = SnapshotStore(tmp_path / "snaps")
    for day in DAYS:
        store.save(snapshot(planner, day, hub_codes={"CHX"}))
    before_days, after_days = pick_days(store.days(), date(2026, 12, 13), "weekday")
    assert (before_days, after_days) == (["2026-12-09"], ["2026-12-16"])
    before, after = [store.load(d) for d in before_days], [store.load(d) for d in after_days]
    rows = operators_compared(before, after)
    assert rows[0]["operator"] == "Southeastern" and (rows[0]["before"], rows[0]["after"], rows[0]["percent"]) == (3, 5, 66.7)
    assert rows[0]["buses_before"] == 1
    detail = operator_detail(before, after, "Southeastern", {"CHX": "London Charing Cross", "DFD": "Dartford", "AFK": "Ashford International"}, min_trains=1)
    dartford = next(r for r in detail["routes"] if r["to"] == "DFD")
    assert (dartford["before"], dartford["after"], dartford["typical_before"], dartford["typical_after"]) == (2, 4, 45, 40)
    assert [r["to_name"] for r in detail["new_direct"]] == ["Ashford International"]
    assert [r["to"] for r in detail["lost_direct"]] == ["SEV"]
    assert detail["faster"][0]["to"] == "DFD"
    chx = next(s for s in detail["stations"] if s["crs"] == "CHX")
    assert (chx["first_before"], chx["first_after"], chx["last_after"]) == ("07:00", "06:30", "23:30")


def test_delivery_compares_four_weeks_before_with_every_day_since():
    days = [{"day": "2026-12-10", "trains": 100, "on_time": 80, "cancelled": 5},
            {"day": "2026-12-14", "trains": 100, "on_time": 70, "cancelled": 10}]
    assert delivery(days, date(2026, 12, 13)) == {
        "before": {"days": 1, "trains": 100, "on_time": 80.0, "cancelled": 5.0},
        "after": {"days": 1, "trains": 100, "on_time": 70.0, "cancelled": 10.0}}


def test_the_pages(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    planner = RailPlanner(_Store(tmp_path, DAYS))
    store = SnapshotStore(tmp_path / "snaps")
    for day in DAYS:
        store.save(snapshot(planner, day, hub_codes={"CHX"}))
    monkeypatch.setattr(main, "timetable_snapshots", store)
    monkeypatch.setattr("app.timetable_change.nearest_change", lambda today: date(2026, 12, 13))
    monkeypatch.setattr(main, "_seo_page_cache", {})
    monkeypatch.setattr(main, "_stations", lambda: [{"crs": "CHX", "name": "London Charing Cross"}, {"crs": "DFD", "name": "Dartford"}])
    client = TestClient(main.app)
    page = client.get("/timetable-change")
    assert page.status_code == 200 and 'href="/timetable-change/southeastern?day=weekday"' in page.text
    detail = client.get("/timetable-change/southeastern")
    assert detail.status_code == 200 and "London Charing Cross to Dartford" in detail.text
    assert client.get("/timetable-change/nobody").status_code == 404
    api = client.get("/api/timetable-change?operator=Southeastern").json()
    assert api["change"] == "2026-12-13" and api["detail"]["after"] == 5


def test_before_the_change_the_pages_say_booked_not_done(tmp_path):
    from app.timetable_pages import national_page, operator_page
    planner = RailPlanner(_Store(tmp_path, DAYS))
    before, after = [snapshot(planner, OLD, hub_codes={"CHX"})], [snapshot(planner, NEW, hub_codes={"CHX"})]
    change = date(2026, 12, 13)
    rows = operators_compared(before, after)
    detail = operator_detail(before, after, "Southeastern", min_trains=1)
    served = {"before": {"days": 28, "trains": 30000, "on_time": 75.9, "cancelled": 1.0}, "after": None}
    coming = operator_page("https://x.test", change, "weekday", detail, served, date(2026, 12, 6))
    assert "new timetable starts on <strong>Sunday 13 December</strong>" in coming and "booked to run <strong>5</strong> trains" in coming
    assert "Southeastern: the coming timetable" in coming and "Will it deliver?" in coming and "75.9%</strong> on time" in coming
    assert "<th>Now</th><th>Booked</th>" in coming and "goes from" not in coming
    done = operator_page("https://x.test", change, "weekday", detail, {**served, "after": {"days": 3, "trains": 3000, "on_time": 80.0, "cancelled": 2.0}}, date(2026, 12, 20))
    assert "has gone from <strong>3</strong> to <strong>5</strong>" in done and "Does it deliver?" in done and "<th>Before</th><th>After</th>" in done
    assert "starts on <strong>Sunday 13 December 2026</strong>" in national_page("https://x.test", change, "weekday", rows, date(2026, 12, 6))
    assert "Since Sunday 13 December 2026" in national_page("https://x.test", change, "weekday", rows, date(2026, 12, 20))


def _snap(day: str, services: int, pairs: dict, stations: dict | None = None) -> dict:
    return {"day": day, "operators": {"Thameslink": {"services": services, "buses": 0}},
            "stations": stations or {}, "pairs": {f"Thameslink|{k}": v for k, v in pairs.items()}}


def test_one_day_of_engineering_is_not_a_timetable_change():
    # Seen live: the Wimbledon loop closed on the day compared ("4 → 35
    # trains") and a diversion via St Pancras high level ("new direct trains").
    loop, diverted = "WIM|LTN", "SPX|BDM"
    before = [_snap("2026-12-07", 650, {loop: [35, 70, 2450]}), _snap("2026-12-08", 651, {loop: [4, 70, 280]}),
              _snap("2026-12-09", 649, {loop: [35, 70, 2450]}), _snap("2026-12-10", 650, {loop: [35, 70, 2450]})]
    after = [_snap("2026-12-14", 665, {loop: [35, 68, 2380], diverted: [8, 60, 480]}),
             _snap("2026-12-15", 664, {loop: [35, 68, 2380]}),
             _snap("2026-12-16", 664, {loop: [36, 68, 2448]})]
    detail = operator_detail(before, after, "Thameslink", min_trains=1)
    route = next(r for r in detail["routes"] if r["from"] == "WIM")
    assert (route["before"], route["after"]) == (35, 35)
    assert not detail["new_direct"] and not any(r["from"] == "SPX" for r in detail["routes"])
    assert (detail["before"], detail["after"]) == (651, 665)   # the operator total is still its fullest day
