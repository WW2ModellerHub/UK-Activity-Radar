"""The TV's light trails: where each train and plane has been in the last few minutes."""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.tv import positions
from app.tv_trails import KEEP_SECONDS, STEP_SECONDS, TrailBook


def train(id_, lat, lon, headcode="1A01"):
    return SimpleNamespace(id=id_, type="train", lat=lat, lon=lon, delay_minutes=0, headcode=headcode, name=headcode, cancelled_at=None)


def test_a_moving_train_leaves_a_trail_oldest_first_and_a_standing_one_does_not_pile_up_points():
    book = TrailBook()
    for i in range(5):
        book.record([train("t1", 51.5 + i * 0.01, -0.1), train("t2", 52.0, -1.0)], now=1000 + i * STEP_SECONDS)
    assert book.trail("t1", now=1000 + 4 * STEP_SECONDS) == [51.5, -0.1, 51.51, -0.1, 51.52, -0.1, 51.53, -0.1, 51.54, -0.1]
    assert book.trail("t2", now=1000 + 4 * STEP_SECONDS) == [52.0, -1.0]


def test_points_come_at_most_once_a_step_and_old_ones_and_gone_vehicles_are_dropped():
    book = TrailBook()
    book.record([train("t1", 51.5, -0.1)], now=1000)
    book.record([train("t1", 51.6, -0.1)], now=1005)            # too soon: ignored
    assert book.trail("t1", now=1005) == [51.5, -0.1]
    t = 1000
    for i in range(1, 20):
        t = 1000 + i * STEP_SECONDS
        book.record([train("t1", 51.5 + i * 0.01, -0.1)], now=t)
    pts = book.trail("t1", now=t)
    assert len(pts) // 2 <= KEEP_SECONDS // STEP_SECONDS + 1
    assert pts[-2:] == [51.69, -0.1]
    book.record([], now=t + KEEP_SECONDS + STEP_SECONDS)        # the train has gone from the feed
    assert len(book) == 0


def test_positions_add_the_trail_to_train_rows_only_when_asked():
    book = TrailBook()
    book.record([train("t1", 51.5, -0.1)], now=1000)
    items = [train("t1", 51.52, -0.1)]
    box = (-1.0, 51.0, 0.0, 52.0)
    assert positions(items, box, "t") == [["t", 51.52, -0.1, 0, "1A01"]]
    rows = positions(items, box, "t", now=datetime.now(timezone.utc), trails=book)
    assert rows[0][:5] == ["t", 51.52, -0.1, 0, "1A01"]
    assert isinstance(rows[0][5], list)


def test_a_plane_trail_follows_where_it_is_drawn_now_not_where_it_last_reported():
    """The TV draws a plane carried on from its last report (tv.plane_now); its trail must lead there."""
    book = TrailBook()
    reported = datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)
    plane = SimpleNamespace(id="a1", type="aircraft", lat=51.3, lon=-1.0, last_updated=reported, speed=300, speed_unit="kt",
                            bearing=90, heading=90)
    later = reported.timestamp() + 120                    # two minutes on, no new report
    book.record([plane], now=later)
    lat, lon = book.trail("a1", now=later)
    assert lat == 51.3 and lon > -0.85                    # about 18 km east of the report at 300 kt
