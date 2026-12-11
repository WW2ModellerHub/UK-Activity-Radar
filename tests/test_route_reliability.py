"""Route pages say how the route has actually run: what timetable sites do not."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from app.history import HistoryStore
from app.route_pages import route_page
from tests.test_route_status import BMH, NINE, SOU, TRAINS


def _seen(store, uid, delays, cancelled=()):
    for back, delay in enumerate(delays, start=1):
        day = (date.today() - timedelta(days=back)).isoformat()
        row = SimpleNamespace(type="train", train_uid=uid, headcode="1A00", operator="Test", origin="X", destination="Y",
                              delay_minutes=delay, cancelled_at="now" if back in cancelled else None)
        store.record([row], day=day, now=datetime.now(timezone.utc))


def test_the_last_week_of_runs_is_counted_by_train_and_hour():
    store = HistoryStore(":memory:")
    _seen(store, "A1", [0, 1, 2, 0, 3, 0, 1])                 # the 08:00: always fine
    _seen(store, "A2", [0, 0, 2, 1, 0, 0, 0])
    _seen(store, "A3", [12, 9, 15, 0, 20, 8, 0], cancelled={7})  # the 17:00: often late
    _seen(store, "OTHER", [30] * 7)                           # another route's train: not counted
    rel = store.route_reliability({"A1": 8, "A2": 9, "A3": 17})
    assert rel["runs"] == 21 and rel["days"] == 7
    assert rel["on_time"] == 15 and rel["cancelled"] == 1
    assert rel["worst_hours"] == [17]
    # Too few runs to be fair: nothing said.
    assert store.route_reliability({"A1": 8}) is None
    assert store.route_reliability({}) is None


def test_the_route_page_shows_it_and_google_gets_the_short_version():
    rel = {"runs": 40, "on_time": 34, "cancelled": 2, "days": 7, "share": 0.85, "worst_hours": [17]}
    html = route_page("https://x.test", SOU, BMH, {"trains": TRAINS}, now=NINE, reliability=rel)
    assert "How reliable is this route?" in html
    assert "<strong>8 in 10</strong> direct trains from Southampton Central to Bournemouth" in html
    assert "85% on time (34 of 40 runs)" in html and "4 late by 5 min or more" in html and "2 cancelled" in html
    assert "17:00–18:00" in html
    assert "8 in 10 on time this week." in html.split('name="description"')[1].split(">")[0]
    assert "Are trains from Southampton Central to Bournemouth on time?" in html
    plain = route_page("https://x.test", SOU, BMH, {"trains": TRAINS}, now=NINE)
    assert "How reliable" not in plain and "on time this week" not in plain
