"""Which schedule of each train runs on a day, worked out ahead and kept in step with live changes."""
from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta

import pytest

from app import running_days
from app.schedule_store import ScheduleStore, ingest_schedule_file
from app.timeutils import london_tz

TODAY = date(2026, 11, 5)
PLACES = ["LESTER", "HNK", "NUNEAT", "BHAMNWS", "CREWE", "DRBY"]


def _calls(rng):
    minutes, calls = rng.randint(0, 1439), []
    for place in rng.sample(PLACES, rng.randint(2, 4)):
        calls.append({"tiploc_code": place, "departure": f"{minutes % 1440 // 60:02d}{minutes % 60:02d}" + rng.choice(["", "H"])})
        minutes += rng.randint(5, 200)
    return calls


def _insert(store, uid, start, end, days, stp, headcode, source, calls):
    with store._connect() as conn:
        return conn.execute(
            """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,signalling_id,source,locations_json)
               VALUES(?,?,?,?,?,?,?,?)""", (uid, start, end, days, stp, headcode, source, json.dumps(calls))).lastrowid


def _runs(store, day):
    """The rules written out plainly, from every row: the answer the index must match."""
    chosen = {}
    with store._connect() as conn:
        for row in conn.execute("SELECT * FROM schedules"):
            if (row["start_date"] or "") > day.isoformat() or (row["end_date"] and row["end_date"] < day.isoformat()):
                continue
            if row["days_runs"] and row["days_runs"][day.weekday()] != "1":
                continue
            kind = "CNOP".index(row["stp_indicator"] or "P")
            rank = (-kind, row["source"] == "VSTP", row["start_date"] or "", row["id"])
            if row["train_uid"] not in chosen or rank > chosen[row["train_uid"]][0]:
                chosen[row["train_uid"]] = (rank, row)
    return {uid: row for uid, (_rank, row) in chosen.items() if row["stp_indicator"] != "C"}


def _agrees(store, day):
    runs = _runs(store, day)
    ids = lambda rows: sorted(row["id"] for row in rows)
    assert ids(store.effective_rows(day)) == ids(runs.values())
    some = list(runs)[::3] + ["NOBODY"]
    assert ids(store.effective_rows(day, train_uids=some)) == ids(runs[uid] for uid in some if uid in runs)
    for headcode in ("1A01", "2B02", "6M03"):
        coded = [row for row in runs.values() if str(row["signalling_id"] or "").strip().upper() == headcode]
        assert ids(store.effective_rows(day, headcode=headcode)) == ids(coded)
        assert ids(store.effective_rows(day, headcode=headcode.lower(), tiplocs=["CREWE"])) == ids(
            row for row in coded if "CREWE" in row["locations_json"])
    for places in (["HNK"], ["LESTER", "DRBY"]):
        assert ids(store.effective_rows(day, tiplocs=places)) == ids(
            row for row in runs.values() if any(place in row["locations_json"] for place in places))


@pytest.fixture
def store(tmp_path, monkeypatch):
    class Clock(datetime):
        today_is = TODAY

        @classmethod
        def now(cls, tz=None):
            return datetime.combine(cls.today_is, datetime.min.time(), tzinfo=tz or london_tz()) + timedelta(hours=12)
    from app import schedule_store
    monkeypatch.setattr(schedule_store, "datetime", Clock)
    made = ScheduleStore(tmp_path / "schedule.sqlite")
    made.clock = Clock
    return made


def _fill(store, seed, trains=80):
    rng = random.Random(seed)
    for n in range(trains):
        for _ in range(rng.randint(1, 5)):
            start = TODAY + timedelta(days=rng.randint(-20, 3))
            _insert(store, f"C{n:05d}", start.isoformat(), (start + timedelta(days=rng.choice([0, 1, 5, 40]))).isoformat(),
                    rng.choice(["1111111", "1111100", "0000011", "", "1010101"]), rng.choice("PPPOOCN"),
                    rng.choice(["1A01", "2B02", " 6m03", None]), rng.choice(["SCHEDULE", "SCHEDULE", "VSTP"]), _calls(rng))


@pytest.mark.parametrize("seed", range(4))
def test_every_question_gets_the_same_answer_before_and_after_the_days_are_worked_out(store, seed):
    _fill(store, seed)
    days = [TODAY + timedelta(days=n) for n in range(-1, 5)]          # two of them further ahead than is held
    for day in days:
        _agrees(store, day)
    assert store.ensure_running_days() == 4
    assert store.running_days_ready() and store.ensure_running_days() == 0
    for day in days:
        _agrees(store, day)


@pytest.mark.parametrize("seed", range(4))
def test_short_notice_changes_count_at_once(store, seed):
    _fill(store, seed)
    store.ensure_running_days()
    rng = random.Random(seed + 100)
    for n in range(40):
        uid = f"C{rng.randint(0, 90):05d}"
        store.upsert_vstp({
            "CIF_train_uid": uid, "schedule_start_date": (TODAY + timedelta(days=rng.randint(-1, 1))).isoformat(),
            "schedule_end_date": (TODAY + timedelta(days=rng.randint(1, 2))).isoformat(), "schedule_days_runs": "1111111",
            "CIF_stp_indicator": rng.choice("CNO"), "transaction_type": rng.choice(["Create", "Create", "Delete"]),
            "schedule_segment": [{"signalling_id": rng.choice(["1A01", "2B02"]), "schedule_location": _calls(rng)}]})
        if n % 8 == 7:
            for offset in range(-1, 3):
                _agrees(store, TODAY + timedelta(days=offset))


def test_a_change_that_arrives_while_the_days_are_being_worked_out_is_not_missed(store, monkeypatch):
    _insert(store, "C00001", "2026-11-01", "2026-11-30", "1111111", "P", "1A01", "SCHEDULE", [{"tiploc_code": "HNK", "departure": "1200"}])
    real = running_days.choose
    cancelled = []

    def meanwhile(versions, days):
        chosen = real(versions, days)
        if not cancelled:
            cancelled.append(1)
            store.upsert_vstp({"CIF_train_uid": "C00001", "schedule_start_date": TODAY.isoformat(), "schedule_end_date": TODAY.isoformat(),
                               "schedule_days_runs": "1111111", "CIF_stp_indicator": "C"})
        return chosen
    monkeypatch.setattr(running_days, "choose", meanwhile)
    store.ensure_running_days()
    assert store.effective_rows(TODAY) == []
    assert [row["train_uid"] for row in store.effective_rows(TODAY + timedelta(days=1))] == ["C00001"]


def test_midnight_only_adds_the_day_that_is_new(store):
    _fill(store, 9)
    store.ensure_running_days()
    store.clock.today_is = TODAY + timedelta(days=1)
    assert store.ensure_running_days() == 1
    with store._connect() as conn:
        assert sorted(running_days.held_days(conn)) == [TODAY + timedelta(days=n) for n in range(4)]
        assert {row[0] for row in conn.execute("SELECT DISTINCT day FROM running_days")} <= {
            (TODAY + timedelta(days=n)).isoformat() for n in range(4)}
    for n in range(4):
        _agrees(store, TODAY + timedelta(days=n))


def test_a_stations_trains_can_be_asked_for_by_the_hour(store):
    evening = _insert(store, "C00001", "2026-11-05", "2026-11-05", "", "P", "1A01", "SCHEDULE",
                      [{"tiploc_code": "CREWE", "departure": "2250"}, {"tiploc_code": "HNK", "departure": "0030H"}])
    stands = _insert(store, "C00002", "2026-11-05", "2026-11-05", "", "P", "1A01", "SCHEDULE",
                     [{"tiploc_code": "HNK", "arrival": "0900", "departure": "1500"}])
    untimed = _insert(store, "C00003", "2026-11-05", "2026-11-05", "", "P", "1A01", "SCHEDULE", [{"tiploc_code": "HNK"}])
    store.ensure_running_days()
    at = lambda start, end: {row["id"] for row in store.effective_rows(TODAY, tiplocs=["HNK"], between=(start, end))}
    assert at(1440, 1500) == {evening, untimed}          # half past midnight is still the evening train's day
    assert at(0, 60) == {untimed}
    assert at(530, 600) == at(890, 910) == {stands, untimed}


def _file(tmp_path, schedules):
    path = tmp_path / "full.json"
    path.write_text("\n".join(
        [json.dumps({"TiplocV1": {"tiploc_code": place, "tps_description": place.title()}}) for place in PLACES] +
        [json.dumps({"JsonScheduleV1": {
            "CIF_train_uid": uid, "schedule_start_date": start, "schedule_end_date": "2026-11-30", "schedule_days_runs": "1111111",
            "CIF_stp_indicator": stp, "schedule_segment": {"signalling_id": headcode, "schedule_location": [
                {"tiploc_code": "HNK", "departure": "1200"}, {"tiploc_code": "CREWE", "arrival": "1300"}]}}})
         for uid, start, stp, headcode in schedules]))
    return path


def test_a_new_timetable_keeps_each_schedules_number_and_todays_short_notice_trains(store, tmp_path):
    """Running trains hold their schedule's id. Renumbered by the daily refresh, they were left with another train's."""
    stations = tmp_path / "stations.json"
    ids = lambda: {(row["train_uid"], row["stp_indicator"]): row["id"] for row in _runs(store, TODAY).values()}
    ingest_schedule_file(_file(tmp_path, [("C00001", "2026-11-01", "P", "1A01"), ("C00002", "2026-11-01", "P", "1A02"),
                                          ("C00003", "2026-11-01", "P", "1A03")]), store, {}, stations)
    first = ids()
    store.upsert_vstp({"CIF_train_uid": "V00001", "schedule_start_date": "2026-11-05", "schedule_end_date": "2026-11-05",
                       "schedule_days_runs": "1111111", "CIF_stp_indicator": "N", "schedule_segment": [
                           {"signalling_id": "1Z99", "schedule_location": [{"tiploc_code": "HNK", "departure": "1215"}]}]})
    store.upsert_vstp({"CIF_train_uid": "V00002", "schedule_start_date": "2026-11-01", "schedule_end_date": "2026-11-02",
                       "schedule_days_runs": "1111111", "CIF_stp_indicator": "N"})
    # The next day's file: one train gone, one new and listed first, one with an overlay.
    ingest_schedule_file(_file(tmp_path, [("A00009", "2026-11-01", "P", "1A09"), ("C00003", "2026-11-04", "O", "1A33"),
                                          ("C00003", "2026-11-01", "P", "1A03"), ("C00001", "2026-11-01", "P", "1A01")]),
                         store, {}, stations)
    second = ids()
    assert second["C00001", "P"] == first["C00001", "P"]
    assert "V00001" in {uid for uid, _stp in second}
    with store._connect() as conn:
        known = {row["id"]: row["train_uid"] for row in conn.execute("SELECT id,train_uid FROM schedules")}
    assert first["C00002", "P"] not in known                          # gone, and its number not given to another train
    assert known[first["C00003", "P"]] == "C00003"
    assert "V00002" not in known.values()                             # over before yesterday
    assert store.running_days_ready()
    assert {row["signalling_id"] for row in store.effective_rows(TODAY, tiplocs=["HNK"])} == {"1A09", "1A33", "1A01", "1Z99"}
