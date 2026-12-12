"""Our own driving router, on a small made-up road map built by the real
build script (no OpenStreetMap download, no osmium needed)."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.road_router import RoadRouter, rush_hour

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_road_graph", ROOT / "scripts" / "build_road_graph.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

# A town on a 1 km grid (nodes 1..25, rows of 5 from the south-west), with a
# fast motorway along the north edge, a one-way street and a private road.
STEP = 0.009                 # about 1 km of latitude


def _node(i):
    row, col = divmod(i - 1, 5)
    return SimpleNamespace(ref=i, lat=52.0 + row * STEP, lon=-1.5 + col * STEP * 1.6)


def _way(nodes, **tags):
    return SimpleNamespace(nodes=[_node(i) for i in nodes], tags=tags)


def _map(tmp_path) -> Path:
    ways = builder.Ways()
    for row in range(4):                                  # the south four rows: residential streets
        ways.add(_way(range(row * 5 + 1, row * 5 + 6), highway="residential", name=f"Row {row} Street"))
    for col in range(1, 6):                               # north-south streets, columns
        ways.add(_way(range(col, 26, 5), highway="residential", name=f"Column {col} Road"))
    ways.add(_way(range(21, 26), highway="motorway", ref="M99", maxspeed="70 mph"))
    ways.add(_way([1, 7], highway="residential", oneway="yes", name="One Way"))      # a diagonal short cut
    ways.add(_way([7, 13], highway="residential", access="private", name="Private Drive"))
    out = tmp_path / "graph"
    builder.build(ways, out)
    return out


def _router(tmp_path) -> RoadRouter:
    return RoadRouter(_map(tmp_path), download=False)


def test_the_build_writes_a_joined_up_graph(tmp_path):
    router = _router(tmp_path)
    g = router.graph
    assert g.meta["nodes"] == 25 and g.meta["licence"].startswith("Road data © OpenStreetMap")
    assert len(set(g.node_comp[i] for i in range(g.n))) == 1
    names = {g.name(seg) for seg in range(len(g.seg_name))}
    assert "M99" in names and not any("Private" in n for n in names)


def test_a_route_follows_the_roads_and_says_where_to_turn(tmp_path):
    router = _router(tmp_path)
    a, b = _node(1), _node(5)
    plan = router.plan(a.lat, a.lon, b.lat, b.lon, "car", from_name="Home", to_name="Work",
                       depart_at=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc))
    assert plan["status"] == "ok" and plan["attribution"] == "Road data © OpenStreetMap contributors"
    best = plan["itineraries"][0]
    assert 3500 < best["distance_meters"] < 4500                       # along row 0: about 4 km
    assert best["traffic_delay_seconds"] == 0                           # a Sunday lunchtime
    assert best["instructions"][0]["message"].startswith("Head east on")
    assert best["instructions"][-1]["message"] == "Arrive at your destination"
    assert best["geometry"][0] == {"lat": round(a.lat, 6), "lon": round(a.lon, 6)}
    assert best["legs"][0]["from"] == "Home" and best["legs"][0]["mode"] == "car"


def test_the_motorway_is_quicker_than_the_streets_for_a_long_way(tmp_path):
    router = _router(tmp_path)
    a, b = _node(16), _node(20)                     # one row below the motorway
    best = router.plan(a.lat, a.lon, b.lat, b.lon)["itineraries"][0]
    assert any("M99" in s["road_numbers"] for s in best["instructions"])


def test_one_way_streets_and_private_roads_are_respected(tmp_path):
    router = _router(tmp_path)
    route = router.route((_node(1).lat, _node(1).lon), (_node(7).lat, _node(7).lon))
    g = router.graph
    assert {g.name(s) for s in route["segments"]} == {"One Way"}          # with the flow: the short cut
    back = router.route((_node(7).lat, _node(7).lon), (_node(1).lat, _node(1).lon))
    assert "One Way" not in {g.name(s) for s in back["segments"]}         # against it: round by the streets
    private = router.route((_node(7).lat, _node(7).lon), (_node(13).lat, _node(13).lon))
    assert private["metres"] > 1800                  # round two sides of the block, not the 1.4 km private drive


def test_a_live_closure_is_driven_around(tmp_path):
    router = _router(tmp_path)
    a, b = _node(16), _node(20)
    shut = [{"lat": _node(23).lat, "lon": _node(23).lon, "road": "M99", "direction": "Eastbound"}]
    plan = router.plan(a.lat, a.lon, b.lat, b.lon, closures=shut)
    best = plan["itineraries"][0]
    used = router.route((a.lat, a.lon), (b.lat, b.lon), closures=shut)
    g = router.graph
    near_23 = {s for s in used["segments"] if 23 - 1 in (g.seg_a[s], g.seg_b[s]) and g.name(s) == "M99"}
    assert not near_23 and best["distance_meters"] > 0


def test_rush_hour_adds_typical_traffic():
    assert rush_hour(datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc))          # Monday 08:00
    assert not rush_hour(datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc))      # Sunday


def test_rush_hour_makes_the_trip_longer(tmp_path):
    router = _router(tmp_path)
    a, b = _node(1), _node(25)
    quiet = router.plan(a.lat, a.lon, b.lat, b.lon, depart_at=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc))
    busy = router.plan(a.lat, a.lon, b.lat, b.lon, depart_at=datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc))
    q, r = quiet["itineraries"][0], busy["itineraries"][0]
    assert r["duration_seconds"] > q["duration_seconds"] and r["traffic_delay_seconds"] > 0
    assert "rush-hour" in busy["message"]


def test_nowhere_near_a_road_has_no_route(tmp_path):
    router = _router(tmp_path)
    assert router.plan(52.0, -1.5, 55.0, -3.0)["status"] == "no_route"
    with pytest.raises(ValueError):
        router.plan(52.0, -1.5, 52.01, -1.49, "walk")


def test_the_speed_comes_from_the_limit_or_the_road():
    assert builder.maxspeed_kmh("30 mph") == pytest.approx(48.27)
    assert builder.maxspeed_kmh("GB:nsl_single") == pytest.approx(96.54)
    assert builder.drive_kmh("residential", {}) == 28
    assert builder.drive_kmh("motorway", {"maxspeed": "70 mph"}) <= builder.FASTEST_KMH
    assert builder.usable({"highway": "service", "service": "parking_aisle"}) is None
    assert builder.usable({"highway": "track"}) is None
    assert builder.usable({"highway": "residential", "motor_vehicle": "yes", "access": "no"}) == "residential"


def test_the_planner_hands_live_closures_to_the_router(monkeypatch):
    from app import main
    from app.models import Event
    shut = Event(id="nh:1", type="incident", name="M6 closed", lat=52.4, lon=-1.5, road="M6", direction="Northbound",
                 source="National Highways", details={"road_closed": True})
    lane = Event(id="nh:2", type="incident", name="M1 lane", lat=52.5, lon=-1.2, road="M1",
                 source="National Highways", details={"lanes_closed": 1})
    monkeypatch.setattr(main.state, "all_events", lambda **kw: [shut, lane])
    assert main._road_closures() == [{"lat": 52.4, "lon": -1.5, "road": "M6", "direction": "Northbound"}]


def test_the_published_archive_downloads_and_opens(tmp_path, monkeypatch):
    """The workflow packs with "tar -C road-graph .", so the archive starts
    with a "." folder entry: that must not be taken for a bad file."""
    import io
    import tarfile

    import requests

    graph = _map(tmp_path)
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        tar.add(graph, arcname=".")
    packed.seek(0)
    with tarfile.open(fileobj=packed) as check:
        assert check.getnames()[0] == "."                    # like the real release

    class Reply:
        headers = {"ETag": '"v1"'}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            yield packed.getvalue()

    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply())
    router = RoadRouter(tmp_path / "served", "https://example.test/road-graph.tar.gz", download=False)
    router._fetch()
    assert router.error is None and router.configured
    assert (tmp_path / "served" / "etag.txt").read_text() == '"v1"'
    assert router.route((52.0, -1.5), (52.027, -1.4424))


def test_an_archive_with_a_nested_or_escaping_path_is_refused(tmp_path, monkeypatch):
    import io
    import tarfile

    import requests

    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("../evil.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    class Reply:
        headers = {}
        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: False
        raise_for_status = lambda self: None
        iter_content = lambda self, size: iter([packed.getvalue()])

    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply())
    router = RoadRouter(tmp_path / "served", "https://example.test/x.tar.gz", download=False)
    router._fetch()
    assert not router.configured and "Unexpected file" in router.error
    assert not (tmp_path / "evil.txt").exists()


def test_a_newer_release_is_noticed_and_fetched(tmp_path, monkeypatch):
    """The check for a newer weekly build asks for one byte with GET: GitHub's
    signed download links answer HEAD with 401 and no ETag, so a HEAD check
    never saw a new build and the server kept the old graph."""
    import requests

    router = RoadRouter(tmp_path / "served", "https://example.test/road-graph.tar.gz", download=False)
    router.graph = object()                                   # a graph already open
    (tmp_path / "served").mkdir()
    (tmp_path / "served" / "etag.txt").write_text('"old"')
    asked, fetched = [], []

    class Reply:
        headers = {"ETag": '"new"'}
        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: False
        raise_for_status = lambda self: None

    def get(url, **kwargs):
        asked.append(kwargs.get("headers"))
        return Reply()

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "head", lambda *a, **k: (_ for _ in ()).throw(AssertionError("HEAD is refused")))
    monkeypatch.setattr(router, "_fetch", lambda: fetched.append(True))
    router.refresh()
    assert asked == [{"Range": "bytes=0-0"}] and fetched == [True]

    fetched.clear()
    (tmp_path / "served" / "etag.txt").write_text('"new"')   # already the latest
    router.refresh()
    assert fetched == []
