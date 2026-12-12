"""Each operator's service in one word, from the live trains."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient

import app.main as main
from app.line_status import operator_status
from app.models import Vehicle
from app.state import LiveState


def _train(index, operator, delay=0, **fields):
    return Vehicle(id=f"nr:{operator[:2]}{index}", type="train", name=f"1A{index:02d}", lat=52, lon=-1, source="Network Rail TRUST",
                   operator=operator, delay_minutes=delay, destination="London", **fields)


def test_operators_are_graded_and_listed_worst_first():
    now = datetime.now(timezone.utc)
    trains = (
        [_train(i, "Northern", 25) for i in range(5)] + [_train(i + 5, "Northern", 0) for i in range(5)]
        + [_train(i, "LNER", 7) for i in range(2)] + [_train(i + 2, "LNER", 0) for i in range(8)]
        + [_train(i, "Southern", 0) for i in range(9)] + [_train(9, "Southern", 3)]
        + [_train(i, "Merseyrail", 30) for i in range(2)]
        + [_train(1, "Some Freight Co", 90)]
        + [_train(i, "ScotRail", 0) for i in range(8)] + [_train(8, "ScotRail", None, cancelled_at=now), _train(9, "ScotRail", None, cancelled_at=now)]
    )
    rows = operator_status(trains)
    assert [(row["operator"], row["status"]) for row in rows] == [
        ("Northern", "severe"), ("LNER", "minor"), ("ScotRail", "minor"), ("Southern", "good"), ("Merseyrail", "unknown")]
    northern = rows[0]
    assert (northern["late"], northern["running"], northern["average_delay"]) == (5, 10, 25)
    assert northern["worst"][0]["delay_minutes"] == 25 and len(northern["worst"]) == 5
    assert rows[2]["cancelled"] == 2 and rows[2]["worst"][0]["cancelled"] is True


def test_empty_coaches_and_engines_do_not_count_against_an_operator():
    """LNER's '5G19' (empty coaches, 54 min late) was counted as a late passenger train."""
    trains = [_train(i, "LNER", 0) for i in range(6)]
    trains += [Vehicle(id=f"nr:ecs{i}", type="train", name=code, lat=52, lon=-1, source="Network Rail TRUST",
                       operator="LNER", delay_minutes=54) for i, code in enumerate(["5G19", "0Z12", "6M45"])]
    trains += [Vehicle(id="nr:x9", type="train", name="9S61", lat=52, lon=-1, source="Network Rail TRUST",
                       operator="LNER", delay_minutes=30)]                       # 9: passengers, counts
    lner = operator_status(trains)[0]
    assert (lner["running"], lner["late"]) == (7, 1)
    assert [row["name"] for row in lner["worst"]] == ["9S61"]


def test_the_status_endpoint_serves_the_board(monkeypatch):
    state = LiveState()
    for i in range(6):
        state.upsert(_train(i, "Avanti West Coast", 12, last_updated=datetime.now(timezone.utc)))
    monkeypatch.setattr(main, "state", state)
    monkeypatch.setattr(main, "_operator_status_cache", (-1e9, []))
    rows = TestClient(main.app).get("/api/rail/status").json()["operators"]
    assert rows[0]["operator"] == "Avanti West Coast" and rows[0]["status"] == "severe"


def test_a_cache_that_was_never_filled_is_stale_even_just_after_boot(monkeypatch):
    monkeypatch.setattr(main.time, "monotonic", lambda: 3.0)
    assert main.time.monotonic() - main._operator_status_cache[0] > 30 or main._operator_status_cache[1]
    assert main.time.monotonic() - main._delay_hotspot_cache[0] > 20 or main._delay_hotspot_cache[1]
