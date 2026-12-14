"""Cancellations and platform changes reach the map, boards and train panel."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.models import Vehicle
from app.rail_service_notes import RailServiceNotes, call_is_cancelled
from app.schedule_store import ScheduleStore
from app.smart_places import SmartPlacesService
from app.state import CANCELLED_VISIBLE_MINUTES, LiveState
from app.timeutils import london_tz

from tests.test_trust_collector import make_collector, movement


def _trust(collector, msg_type, **body):
    body.setdefault("train_id", "251F10MU05")
    collector.handle_message(json.dumps({"header": {"msg_type": msg_type}, "body": body}))


def _train_ids(state):
    return {row.id for row in state.all(include_buses=False, include_vessels=False) if row.type == "train"}


def test_cancelled_train_is_struck_through_then_leaves_the_map(tmp_path):
    collector, state, now = make_collector(tmp_path)
    movement(collector, now, event_type="DEPARTURE")
    train = state.get("nr:251F10MU05")
    _trust(collector, "0002", loc_stanox="12345", canx_type="EN ROUTE",
           canx_timestamp=int(now.timestamp() * 1000))
    cancelled = state.get("nr:251F10MU05")
    assert cancelled.status == "Cancelled"
    assert cancelled.cancelled_at is not None
    assert cancelled.estimate_path is None
    note = state.rail_notes.get(train.train_uid, train.service_date)
    assert note["cancelled"]["scope"] == "part"
    assert "LESTER" in note["cancelled"]["tiplocs"]
    assert cancelled.id in _train_ids(state)

    state._vehicles[cancelled.id].cancelled_at = datetime.now(timezone.utc) - timedelta(minutes=CANCELLED_VISIBLE_MINUTES + 1)
    assert cancelled.id not in _train_ids(state)


def test_a_train_cancelled_before_it_runs_is_remembered_and_can_be_reinstated(tmp_path):
    collector, state, now = make_collector(tmp_path)
    departs = now + timedelta(hours=2)
    # The service date is the departure's own day (after 22:00 that is tomorrow).
    day = departs.astimezone(london_tz()).date().isoformat()
    _trust(collector, "0001", train_uid="C1F10", toc_id="28", tp_origin_timestamp=day,
           origin_dep_timestamp=int(departs.timestamp() * 1000),
           creation_timestamp=int(now.timestamp() * 1000))
    _trust(collector, "0002", loc_stanox="12345", canx_type="AT ORIGIN")
    assert state.rail_notes.get("C1F10", day)["cancelled"]["scope"] == "whole"
    _trust(collector, "0005", loc_stanox="12345")
    assert state.rail_notes.get("C1F10", day)["cancelled"] is None


def test_reported_platform_is_kept_with_the_booked_one(tmp_path):
    collector, state, now = make_collector(tmp_path)
    with collector.schedules._connect() as conn:
        row = conn.execute("SELECT id, locations_json FROM schedules").fetchone()
        locations = json.loads(row[1])
        locations[0]["platform"] = "2"
        conn.execute("UPDATE schedules SET locations_json=? WHERE id=?", (json.dumps(locations), row[0]))
    movement(collector, now, event_type="DEPARTURE", platform=" 4")
    train = state.get("nr:251F10MU05")
    assert (train.platform, train.booked_platform) == ("4", "2")
    assert state.rail_notes.get(train.train_uid, train.service_date)["platforms"] == {"LESTER": "4"}


def test_which_calls_a_cancellation_removes():
    codes = ["A", "B", "C", "D"]
    notes = RailServiceNotes()
    notes.cancel("U1", "2026-11-13", tiplocs={"C"}, kind="EN ROUTE")
    part = notes.get("U1", "2026-11-13")
    assert [call_is_cancelled(part, codes, i, "departure") for i in range(4)] == [False, False, True, True]
    # It still arrives where it was cut short.
    assert [call_is_cancelled(part, codes, i, "arrival") for i in range(4)] == [False, False, False, True]
    notes.cancel("U2", "2026-11-13", tiplocs={"A"}, kind="AT ORIGIN")
    whole = notes.get("U2", "2026-11-13")
    assert all(call_is_cancelled(whole, codes, i, "arrival") for i in range(4))
    assert not call_is_cancelled(None, codes, 2, "departure")


def _board_service(tmp_path: Path, monkeypatch):
    import app.smart_places as smart_places
    from tests.noon import pin_noon
    store = ScheduleStore(tmp_path / "schedule.sqlite")
    now = pin_noon(monkeypatch, smart_places)       # trains 12-75 minutes away stay in today's timetable
    day = now.date().isoformat()
    with store._connect() as con:
        con.execute("INSERT INTO tiplocs(tiploc,stanox,crs,description,lat,lon) VALUES(?,?,?,?,?,?)",
                    ("LESTER", "12345", "LEI", "LEICESTER", 52.631, -1.125))
        for uid, offset in (("CANX01", 12), ("MOVED1", 20), ("NORMAL", 25)):
            locations = [
                {"tiploc_code": "LESTER", "scheduled_departure": (now + timedelta(minutes=offset)).strftime("%H%M"), "platform": "2"},
                {"tiploc_code": "DEST", "scheduled_arrival": (now + timedelta(minutes=offset + 50)).strftime("%H%M")},
            ]
            con.execute(
                """INSERT INTO schedules(train_uid,start_date,end_date,days_runs,stp_indicator,atoc_code,signalling_id,origin_name,destination_name,locations_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (uid, day, day, "1111111", "P", "EM", "1F10", "Leicester", "Sheffield", json.dumps(locations)),
            )
    state = LiveState()
    return SmartPlacesService(tmp_path, store, state), state, day


def test_board_marks_cancelled_services_and_platform_changes(tmp_path: Path, monkeypatch):
    service, state, day = _board_service(tmp_path, monkeypatch)
    state.rail_notes.cancel("CANX01", day, tiplocs={"LESTER"}, kind="AT ORIGIN")
    state.rail_notes.platform("MOVED1", day, "LESTER", "5")
    rows = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}
    assert rows["CANX01"]["status"] == "Cancelled" and rows["CANX01"]["cancelled"] is True
    assert rows["MOVED1"]["platform"] == "5"
    assert rows["MOVED1"]["platform_changed"] is True and rows["MOVED1"]["booked_platform"] == "2"
    assert rows["NORMAL"]["status"] == "Scheduled" and "platform_changed" not in rows["NORMAL"]


def test_cancelled_service_is_not_given_a_live_delay(tmp_path: Path, monkeypatch):
    service, state, day = _board_service(tmp_path, monkeypatch)
    state.upsert(Vehicle(id="nr:x", type="train", name="1F10", train_uid="CANX01", service_date=day,
                         lat=52.6, lon=-1.1, delay_minutes=7, source="Network Rail TRUST"))
    state.rail_notes.cancel("CANX01", day, kind="ON CALL")
    rows = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}
    assert rows["CANX01"]["status"] == "Cancelled"
    assert "delay_minutes" not in rows["CANX01"]


def test_platform_history_predicts_only_when_recent_days_mostly_agree():
    from app.platform_history import PlatformHistory

    history = PlatformHistory(":memory:")
    for day, platform in (("2026-11-09", "6"), ("2026-11-10", "6")):
        history.record("normal", day, "lester", platform)
    assert history.usual("NORMAL", "LESTER") is None  # two days is not a habit
    history.record("NORMAL", "2026-11-11", "LESTER", "6")
    history.record("NORMAL", "2026-11-12", "LESTER", "4")
    assert history.usual("NORMAL", "LESTER") == {"platform": "6", "seen": 3, "of": 4}
    history.record("NORMAL", "2026-11-12", "LESTER", "6")  # a correction replaces that day's entry
    assert history.usual("NORMAL", "LESTER") == {"platform": "6", "seen": 4, "of": 4}
    for day, platform in (("2026-11-09", "1"), ("2026-11-10", "2"), ("2026-11-11", "3")):
        history.record("VARIES", day, "LESTER", platform)
    assert history.usual("VARIES", "LESTER") is None
    history.record("", "2026-11-11", "LESTER", "3")  # ignored
    history.close()


def test_board_says_the_usual_platform_until_the_real_one_is_announced(tmp_path: Path, monkeypatch):
    from app.platform_history import PlatformHistory

    service, state, day = _board_service(tmp_path, monkeypatch)
    state.platform_history = PlatformHistory(":memory:")
    for index in range(4):
        past = f"2026-10-0{index + 1}"
        state.platform_history.record("NORMAL", past, "LESTER", "6")   # booked 2, always uses 6
        state.platform_history.record("CANX01", past, "LESTER", "2")   # uses what is booked: nothing to add
        state.platform_history.record("MOVED1", past, "LESTER", "6")
    state.rail_notes.platform("MOVED1", day, "LESTER", "5")            # announced today: no prediction
    rows = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}
    assert rows["NORMAL"]["usual_platform"] == {"platform": "6", "seen": 4, "of": 4}
    assert "usual_platform" not in rows["CANX01"] and "usual_platform" not in rows["MOVED1"]


def test_board_uses_darwins_forecast_for_this_station_over_the_whole_train_delay(tmp_path: Path, monkeypatch):
    """Seen at Leicester: the screen said 08:06, the app 08:09 (scheduled + the train's delay elsewhere)."""
    service, state, day = _board_service(tmp_path, monkeypatch)
    scheduled = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}["NORMAL"]
    booked = datetime.fromisoformat(f"{day}T{scheduled['scheduled']}:00")
    state.upsert(Vehicle(id="nr:n", type="train", name="1F10", train_uid="NORMAL", service_date=day,
                         lat=52.6, lon=-1.1, delay_minutes=8, source="Network Rail TRUST"))
    state.rail_notes.forecast("NORMAL", day, "LESTER", departure=(booked + timedelta(minutes=5)).strftime("%H:%M"))
    row = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}["NORMAL"]
    assert row["status"] == "5 min late" and row["delay_minutes"] == 5 and row["forecast_source"] == "darwin"
    assert row["live_train_id"] == "nr:n"
    state.rail_notes.forecast("NORMAL", day, "LESTER", departure=scheduled["scheduled"])
    row = {row["train_uid"]: row for row in service._scheduled_station_calls("LEI", 10)["departures"]}["NORMAL"]
    assert row["status"] == "On time"


def test_darwin_forecasts_are_kept_per_calling_point():
    from app.collectors.darwin_kafka import DarwinKafkaFeed
    from app.config import Settings
    state = LiveState()
    feed = DarwinKafkaFeed(Settings(), state)
    feed.handle(json.dumps({"uR": {"TS": {"rid": "R", "uid": "C1", "ssd": "2026-11-25", "Location": [
        {"tpl": "LESTER", "ptd": "08:01", "dep": {"et": "08:06"}},
        {"tpl": "MKTHBRO", "pta": "08:15", "arr": {"at": "08:19"}},
    ]}}}).encode())
    forecasts = state.rail_notes.get("C1", "2026-11-25")["forecasts"]
    assert forecasts == {"LESTER": {"departure": "08:06"}, "MKTHBRO": {"arrival": "08:19"}}
