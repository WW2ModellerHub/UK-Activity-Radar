from types import SimpleNamespace

import app.road_shapes as road_shapes
from app.road_shapes import RoadShapes


class Session:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if self.fail:
            raise RuntimeError("down")
        points = [{"latitude": 52.40, "longitude": -1.51}, {"latitude": 52.45, "longitude": -1.45}, {"latitude": 52.54, "longitude": -1.37}]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"routes": [{"legs": [{"points": points}]}]})


STOPS = [[52.40, -1.51], [52.54, -1.37]]


def test_a_route_without_a_published_drawing_follows_the_roads_and_is_asked_for_once(tmp_path):
    session = Session()
    shapes = RoadShapes(tmp_path / "s.sqlite", "key", session=session)
    line = shapes.shape(STOPS)
    assert line == [[52.4, -1.51], [52.45, -1.45], [52.54, -1.37]]
    assert session.calls[0][1]["travelMode"] == "bus"
    assert RoadShapes(tmp_path / "s.sqlite", "key", session=session).shape(STOPS) == line   # after a restart too
    assert len(session.calls) == 1


def test_a_long_trip_is_thinned_to_the_waypoint_limit_keeping_both_ends(tmp_path):
    session = Session()
    stops = [[52.0 + i / 1000, -1.0] for i in range(400)]
    RoadShapes(tmp_path / "s.sqlite", "key", session=session).shape(stops)
    sent = session.calls[0][0].split("calculateRoute/")[1].split("/json")[0].split(":")
    assert len(sent) <= road_shapes.MAX_WAYPOINTS
    assert sent[0] == "52.000000,-1.000000" and sent[-1] == "52.399000,-1.000000"


def test_failures_are_not_kept_and_the_daily_limit_holds(tmp_path, monkeypatch):
    failing = RoadShapes(tmp_path / "s.sqlite", "key", session=Session(fail=True))
    assert failing.shape(STOPS) is None
    assert RoadShapes(tmp_path / "s.sqlite", "key", session=Session()).shape(STOPS)     # tried again later
    monkeypatch.setattr(road_shapes, "DAILY_LIMIT", 1)
    limited = RoadShapes(tmp_path / "t.sqlite", "key", session=Session())
    assert limited.shape(STOPS)
    assert limited.shape([[51.0, -1.0], [51.1, -1.1]]) is None
    assert RoadShapes(tmp_path / "u.sqlite", "", session=Session()).shape(STOPS) is None   # no key
