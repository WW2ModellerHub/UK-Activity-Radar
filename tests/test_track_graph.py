import json

from app.railway_graph import distance_km
from app.track_graph import PhysicalRailwayGraph


def test_physical_graph_follows_track_curve_instead_of_endpoint_chord(tmp_path):
    geometry = tmp_path / "track.geojson"
    geometry.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "properties": {},
                "geometry": {"type": "MultiLineString", "coordinates": [[
                    [-1.50, 52.50], [-1.46, 52.55], [-1.42, 52.50],
                ]]},
            },
            {
                "type": "Feature", "properties": {},
                "geometry": {"type": "MultiLineString", "coordinates": [[
                    [-1.42, 52.50], [-1.38, 52.46], [-1.34, 52.50],
                ]]},
            },
        ],
    }), encoding="utf-8")
    graph = PhysicalRailwayGraph(geometry)

    path = graph.route([[52.50, -1.50], [52.50, -1.34]])

    assert path[0] == [52.50, -1.50]
    assert path[-1] == [52.50, -1.34]
    assert [52.55, -1.46] in path
    assert [52.46, -1.38] in path


def test_parallel_platform_line_does_not_disconnect_main_route(tmp_path):
    geometry = tmp_path / "track.geojson"
    geometry.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "properties": {},
                "geometry": {"type": "MultiLineString", "coordinates": [[
                    [-1.50, 52.50], [-1.40, 52.50], [-1.30, 52.50],
                ]]},
            },
            {
                "type": "Feature", "properties": {},
                "geometry": {"type": "MultiLineString", "coordinates": [[
                    [-1.405, 52.5001], [-1.395, 52.5001],
                ]]},
            },
        ],
    }), encoding="utf-8")
    graph = PhysicalRailwayGraph(geometry)

    path = graph.route([[52.5001, -1.40], [52.50, -1.30]])

    assert path
    assert path[-1] == [52.50, -1.30]


def _graph(tmp_path, *lines):
    geometry = tmp_path / "track.geojson"
    geometry.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in line]}} for line in lines]}))
    return PhysicalRailwayGraph(geometry)


def test_a_branch_that_ends_part_way_along_a_main_line_is_joined_to_it(tmp_path):
    # Southampton to Woolston, Horley to Purley and 300 more had no way
    # between them: lines were only joined end to end.
    main = [(52.0, -1.0), (52.0, -0.9), (52.0, -0.8)]
    branch = [(52.0001, -0.87), (52.05, -0.87), (52.1, -0.86)]          # 11 m short of the main line, between its points
    graph = _graph(tmp_path, main, branch)
    route = graph.route([[52.0, -0.98], [52.1, -0.86]])
    assert route[0] == [52.0, -0.98] and route[-1] == [52.1, -0.86]
    assert [52.0001, -0.87] in route and [52.0, -0.8] not in route
    back = graph.route([[52.1, -0.86], [52.0, -0.98]])
    assert back == route[::-1]


def test_a_station_on_a_long_straight_is_on_the_track_where_it_stands(tmp_path):
    # Lancing is a mile from the nearest bend: no track was found for it, and
    # elsewhere the path began at the bend, up to 800 m from the platform.
    graph = _graph(tmp_path, [(50.82, -0.40), (50.82, -0.20)])
    assert graph.route([[50.8201, -0.32], [50.8201, -0.27]]) == [[50.82, -0.32], [50.82, -0.27]]


def test_lines_that_only_cross_are_not_joined(tmp_path):
    graph = _graph(tmp_path, [(52.0, -1.0), (52.0, -0.8)], [(51.9, -0.9), (52.1, -0.9)])
    assert graph.route([[52.0, -0.99], [52.1, -0.9]]) == []


def test_the_national_map_connects_places_either_side_of_a_junction():
    from pathlib import Path
    graph = PhysicalRailwayGraph(Path(__file__).resolve().parents[1] / "app" / "assets" / "rail_track_geometry.geojson")
    for name, start, end, km in (
            ("Southampton Central to Woolston", [50.90745, -1.41360], [50.89892, -1.37706], 7.0),
            ("Worthing to Lancing", [50.81850, -0.37618], [50.82708, -0.32311], 3.9),
            ("Horley to Purley", [51.16878, -0.16105], [51.33758, -0.11404], 20.0),
            ("Glasgow Queen Street to Stirling", [55.86219, -4.25146], [56.11982, -3.93562], 47.0)):
        route = graph.route([start, end])
        assert len(route) > 1, name
        length = sum(distance_km(tuple(a), tuple(b)) for a, b in zip(route, route[1:]))
        assert abs(length - km) < km * 0.12, (name, length)
        assert distance_km(tuple(route[0]), tuple(start)) < 0.1 and distance_km(tuple(route[-1]), tuple(end)) < 0.1, name


def test_the_track_between_two_places_is_worked_out_once(tmp_path, monkeypatch):
    graph = _graph(tmp_path, [(52.0, -1.0), (52.01, -0.95), (52.0, -0.9), (52.02, -0.8)])
    first = graph.route([[52.0, -1.0], [52.0, -0.9], [52.02, -0.8]])
    monkeypatch.setattr(graph, "_route_pair", lambda *_places: 1 / 0)
    first[1][0] = 0.0                                   # what a caller does to its path stays its own
    again = graph.route([[52.0, -1.0], [52.0, -0.9], [52.02, -0.8]])
    assert again == [[52.0, -1.0], [52.01, -0.95], [52.0, -0.9], [52.02, -0.8]]
