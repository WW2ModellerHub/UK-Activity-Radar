import sqlite3

from app.road_shapes import RoadShapes

STOPS = [[52.50, -1.40], [52.52, -1.38], [52.54, -1.37]]


class Router:
    """Our road router, as far as bus route drawings use it."""

    def __init__(self, configured=True, fail=False, detour=False):
        self.configured, self.fail, self.detour, self.asked = configured, fail, detour, []

    def route(self, a, b):
        self.asked.append((a, b))
        if self.fail:
            raise RuntimeError("down")
        mid = ((a[0] + b[0]) / 2 + 0.001, (a[1] + b[1]) / 2)
        return {"points": [a, mid, b], "metres": 90_000 if self.detour else 2_800}


def test_a_route_is_drawn_along_the_roads_stop_to_stop_and_kept(tmp_path):
    router = Router()
    line = RoadShapes(tmp_path / "s.sqlite", router).shape(STOPS)
    assert len(router.asked) == 2 and line[0] == [52.5, -1.4] and line[-1] == [52.54, -1.37]
    assert [52.511, -1.39] in line                                   # the roads between, not a straight line
    again = Router()
    assert RoadShapes(tmp_path / "s.sqlite", again).shape(STOPS) == line and again.asked == []   # after a restart too


def test_a_leg_the_router_sends_on_a_detour_is_drawn_straight(tmp_path):
    line = RoadShapes(tmp_path / "s.sqlite", Router(detour=True)).shape(STOPS)
    assert line == STOPS                                             # a bus gate it cannot see: straight


def test_nothing_is_kept_while_the_road_map_loads_or_fails(tmp_path):
    assert RoadShapes(tmp_path / "s.sqlite", Router(configured=False)).shape(STOPS) is None
    assert RoadShapes(tmp_path / "s.sqlite", Router(fail=True)).shape(STOPS) is None
    assert RoadShapes(tmp_path / "s.sqlite", Router()).shape(STOPS)          # tried again later


def test_shapes_drawn_by_tomtom_before_are_dropped(tmp_path):
    with sqlite3.connect(tmp_path / "s.sqlite") as con:
        con.execute("CREATE TABLE road_shapes(key TEXT PRIMARY KEY, points TEXT)")
        con.execute("INSERT INTO road_shapes VALUES('x', '[]')")
    RoadShapes(tmp_path / "s.sqlite", Router()).shape(STOPS)
    with sqlite3.connect(tmp_path / "s.sqlite") as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"osm_shapes"}
