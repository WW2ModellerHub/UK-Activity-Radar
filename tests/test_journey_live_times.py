from datetime import datetime, timedelta

from app.journey_options import live_times, tidy
from app.rail_planner import RailPlanner


def journey(departs, arrives, late=None, *, to="Market Harborough", cancelled=False):
    leg = {"headcode": "1C40", "operator": "East Midlands Railway", "origin": "Leicester", "destination": to,
           "from_crs": "LEI", "to_crs": "MHR", "departs": departs, "arrives": arrives}
    if late is not None:
        leg["delay_minutes"] = late
    if cancelled:
        leg["cancelled"] = True
    return {"type": "Direct", "changes": 0, "departs": departs, "arrives": arrives, "legs": [leg]}


def test_a_late_train_gets_expected_times_and_the_on_time_one_after_it_comes_first():
    # Leicester 08:12 running 37 min late, shown ahead of the on-time 08:41 with it folded in as "Also at".
    late = journey("2026-12-02T08:12:00+00:00", "2026-12-02T08:38:00+00:00", 37)
    on_time = journey("2026-12-02T08:41:00+00:00", "2026-12-02T09:07:00+00:00")
    later = journey("2026-12-02T09:11:00+00:00", "2026-12-02T09:37:00+00:00")
    out = tidy([late, on_time, later], 4)
    assert out[0]["departs"].startswith("2026-12-02T08:41")              # gets you there first
    late_row = next(j for j in out if j["departs"].startswith("2026-12-02T08:12"))
    assert late_row["expected_departs"].startswith("2026-12-02T08:49")
    assert late_row["expected_arrives"].startswith("2026-12-02T09:15") and late_row["delay_minutes"] == 37
    assert "also_at" not in late_row                                      # a late train is not "the same again"
    assert out[0].get("also_at") == ["2026-12-02T09:11:00+00:00"]


def test_a_delay_that_breaks_a_change_is_flagged_and_cancelled_journeys_go_last():
    first = {"headcode": "1A", "origin": "Hinckley", "destination": "Nuneaton", "departs": "2026-12-02T08:00:00+00:00",
             "arrives": "2026-12-02T08:08:00+00:00", "delay_minutes": 6}
    second = {"headcode": "1B", "origin": "Nuneaton", "destination": "London Euston", "departs": "2026-12-02T08:15:00+00:00",
              "arrives": "2026-12-02T09:20:00+00:00"}
    changing = live_times({"departs": first["departs"], "arrives": second["arrives"], "changes": 1, "legs": [first, second]})
    assert changing["connection_at_risk"] == "Nuneaton"
    gone = journey("2026-12-02T08:00:00+00:00", "2026-12-02T08:26:00+00:00", cancelled=True)
    fine = journey("2026-12-02T08:41:00+00:00", "2026-12-02T09:07:00+00:00")
    assert [j["departs"] for j in tidy([gone, fine], 4)] == [fine["departs"], gone["departs"]]


def test_leaving_now_a_late_train_booked_before_now_is_offered_if_it_has_not_left():
    now = datetime(2026, 12, 2, 8, 10)
    booked = (now - timedelta(minutes=20)).isoformat()
    assert RailPlanner._still_to_leave(journey(booked, (now + timedelta(minutes=6)).isoformat(), 37), now)
    assert not RailPlanner._still_to_leave(journey(booked, (now + timedelta(minutes=6)).isoformat(), 5), now)
    assert not RailPlanner._still_to_leave(journey(booked, (now + timedelta(minutes=6)).isoformat()), now)
