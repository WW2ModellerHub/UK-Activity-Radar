"""Routes along the real railway, over the national track map.

Britain's lines arrive as about 1,100 polylines (see
``assets/RAIL_TRACK_DATA_LICENSE.md``). A branch usually ends part-way along
the line it joins, so the lines are cut wherever another one meets them.
Without that the map was 642 separate pieces, and a train whose next stop was
on another piece was given no track: it stood still, then leapt.

The 210,000 points are held in flat arrays; as Python tuples they took 46 MB.
"""
from __future__ import annotations

import heapq
import json
import math
import threading
from array import array
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

from .railway_graph import distance_km

Coordinate = tuple[float, float]  # latitude, longitude

CELL = 0.02                  # degrees
SNAP_KM = 0.8                # how far a station's position may be from its track
SNAP_EDGES = 12
OFF_TRACK_WEIGHT = 3.0       # a longer way on the station's own track beats a short cut from a line beside it
MEETS_KM = 0.025             # a line's end this near another line is a junction
LOOSE_END_KM = 0.1           # and this near, when it joins nothing else
KM_PER_DEGREE = 111.195
PAIRS_KEPT = 8192            # tracks between two places, remembered for every train that runs there


def pack(points) -> array:
    """A path as flat numbers: an eighth of the memory of lists of pairs."""
    return array("d", [number for point in points for number in point])


def unpack(packed: array) -> list[list[float]]:
    return [[packed[at], packed[at + 1]] for at in range(0, len(packed), 2)]


def _append_path(target: list[Coordinate], points) -> None:
    for point in points:
        if not target or point != target[-1]:
            target.append(point)


def simplify(points: list[Coordinate], tolerance: float = 0.000045, max_points: int | None = 96) -> list[Coordinate]:
    """Fewer points for the same line (Douglas-Peucker; ``tolerance`` in degrees)."""
    if len(points) <= 2:
        return points
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    limit = tolerance * tolerance
    while stack:
        first, last = stack.pop()
        (ay, ax), (by, bx) = points[first], points[last]
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        furthest, distance = 0, limit
        for index in range(first + 1, last):
            py, px = points[index]
            share = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length)) if length else 0.0
            away = (px - ax - share * dx) ** 2 + (py - ay - share * dy) ** 2
            if away > distance:
                furthest, distance = index, away
        if furthest:
            keep.add(furthest)
            stack.extend(((first, furthest), (furthest, last)))
    result = [points[index] for index in sorted(keep)]
    if max_points is None or len(result) <= max_points:
        return result
    # Retain a bounded payload for the live websocket while preserving both
    # confirmed endpoints. Full selected routes request a larger limit.
    indexes = {round(index * (len(result) - 1) / (max_points - 1)) for index in range(max_points)}
    return [result[index] for index in sorted(indexes)]


def simplify_path(points: list[list[float]], *, max_points: int = 96) -> list[list[float]]:
    clean = [(float(point[0]), float(point[1])) for point in points if isinstance(point, list) and len(point) >= 2]
    return [[lat, lon] for lat, lon in simplify(clean, max_points=max_points)]


def read_lines(geojson_path: Path) -> list[list[Coordinate]]:
    """Every line of a GeoJSON file as (lat, lon) points; none when it cannot be read."""
    try:
        payload = json.loads(geojson_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return []
    lines: list[list[Coordinate]] = []
    for feature in payload.get("features") or []:
        geometry = (feature.get("geometry") if isinstance(feature, dict) else None) or {}
        parts = geometry.get("coordinates") or []
        if geometry.get("type") == "LineString":
            parts = [parts]
        elif geometry.get("type") != "MultiLineString":
            continue
        for part in parts:
            line: list[Coordinate] = []
            _append_path(line, ((float(p[1]), float(p[0])) for p in part if isinstance(p, list) and len(p) >= 2))
            if len(line) >= 2:
                lines.append(line)
    return lines


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lon / CELL), math.floor(lat / CELL)


def _cells_of(a: Coordinate, b: Coordinate):
    (ax, ay), (bx, by) = _cell(*a), _cell(*b)
    for x in range(min(ax, bx), max(ax, bx) + 1):
        for y in range(min(ay, by), max(ay, by) + 1):
            yield x, y


def _nearest_on(lat: float, lon: float, a: Coordinate, b: Coordinate) -> tuple[float, float]:
    """(km from the point to the segment, how far along the segment that is)."""
    scale = math.cos(math.radians(lat))
    ax, ay = (a[1] - lon) * scale, a[0] - lat
    dx, dy = (b[1] - a[1]) * scale, b[0] - a[0]
    length = dx * dx + dy * dy
    share = max(0.0, min(1.0, -(ax * dx + ay * dy) / length)) if length else 0.0
    return math.hypot(ax + share * dx, ay + share * dy) * KM_PER_DEGREE, share


def _cut_where_lines_meet(lines: list[list[Coordinate]]) -> list[tuple[int, int, list[Coordinate]]]:
    """The lines cut at every junction, as (node, node, points): pieces that touch share a node."""
    beside: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    ends = [(number, line[end]) for number, line in enumerate(lines) for end in (0, -1)]
    wanted = {(x + dx, y + dy) for _number, point in ends for x, y in (_cell(*point),) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for number, line in enumerate(lines):
        for index, (a, b) in enumerate(zip(line, line[1:])):
            for cell in _cells_of(a, b):
                if cell in wanted:
                    beside[cell].append((number, index))

    same: dict[Coordinate, Coordinate] = {}

    def node(point: Coordinate) -> Coordinate:
        key = round(point[0], 6), round(point[1], 6)
        while (up := same.get(key, key)) != key:
            key = up
        return key

    cuts: dict[int, dict[tuple[int, float], Coordinate]] = defaultdict(dict)
    for own, point in ends:
        nearest: dict[int, tuple[float, int, float]] = {}
        x, y = _cell(*point)
        for number, index in {held for dx in (-1, 0, 1) for dy in (-1, 0, 1) for held in beside.get((x + dx, y + dy), ())}:
            if number == own:
                continue
            km, share = _nearest_on(*point, lines[number][index], lines[number][index + 1])
            if km <= LOOSE_END_KM and (number not in nearest or km < nearest[number][0]):
                nearest[number] = km, index, share
        if nearest and min(nearest.values())[0] > MEETS_KM:
            closest = min(nearest, key=nearest.get)
            nearest = {closest: nearest[closest]}
        else:
            nearest = {number: held for number, held in nearest.items() if held[0] <= MEETS_KM}
        for number, (_km, index, share) in nearest.items():
            line = lines[number]
            a, b = line[index], line[index + 1]
            met = a[0] + share * (b[0] - a[0]), a[1] + share * (b[1] - a[1])
            end = next((line[at] for at in (0, -1) if distance_km(met, line[at]) <= MEETS_KM), None)
            if end is None:
                cuts[number][index, share] = point
            elif node(end) != node(point):
                same[node(end)] = node(point)

    pieces = []
    for number, line in enumerate(lines):
        piece = [line[0]]
        at = 0
        for (index, _share), point in sorted(cuts[number].items()):
            _append_path(piece, line[at + 1:index + 1])
            _append_path(piece, [point])
            if len(piece) > 1:
                pieces.append(piece)
            piece, at = [point], index
        _append_path(piece, line[at + 1:])
        if len(piece) > 1:
            pieces.append(piece)
    numbers: dict[Coordinate, int] = {}
    return [(numbers.setdefault(node(piece[0]), len(numbers)), numbers.setdefault(node(piece[-1]), len(numbers)), piece)
            for piece in pieces]


class PhysicalRailwayGraph:
    """Route between railway timing points over real track polylines.

    Timetable locations constrain which branch a service takes; this graph
    supplies the missing curves between those locations. It never invents a
    straight station-to-station chord.
    """

    def __init__(self, geojson_path: Path) -> None:
        self.geojson_path = geojson_path
        self._lock = threading.Lock()
        self._loaded = False
        # Points of every edge end to end; edge e has points _first[e] to _first[e + 1] - 1.
        self._lat, self._lon, self._km = array("d"), array("d"), array("f")
        self._first = array("I", [0])
        self._nodes: list[tuple[int, int]] = []                       # the two nodes of each edge
        self._edges_at: dict[int, list[int]] = defaultdict(list)
        self._place: dict[int, Coordinate] = {}
        self._segments: dict[tuple[int, int], array] = {}             # by cell: the first point of each segment
        self._pairs: dict[tuple[Coordinate, Coordinate], array] = {}

    @property
    def available(self) -> bool:
        self._load()
        return bool(self._nodes)

    def _load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            segments: dict[tuple[int, int], array] = defaultdict(lambda: array("I"))
            for start, end, points in _cut_where_lines_meet(read_lines(self.geojson_path)):
                edge = len(self._nodes)
                self._nodes.append((start, end))
                for node, point in ((start, points[0]), (end, points[-1])):
                    self._edges_at[node].append(edge)
                    self._place[node] = point
                km = 0.0
                for index, point in enumerate(points):
                    if index:
                        km += distance_km(points[index - 1], point)
                        for cell in _cells_of(points[index - 1], point):
                            segments[cell].append(len(self._lat) - 1)
                    self._lat.append(point[0])
                    self._lon.append(point[1])
                    self._km.append(km)
                self._first.append(len(self._lat))
            self._segments = dict(segments)
            self._loaded = True

    def _point(self, index: int) -> Coordinate:
        return self._lat[index], self._lon[index]

    def _length(self, edge: int) -> float:
        return self._km[self._first[edge + 1] - 1]

    def _beside(self, point: Coordinate) -> dict[int, tuple[float, float, int, Coordinate]]:
        """The tracks near a point: edge -> (km off it, km along it, segment, the spot on it)."""
        nearest: dict[int, tuple[float, int, float]] = {}
        x, y = _cell(*point)
        for cx in range(x - 1, x + 2):
            for cy in range(y - 1, y + 2):
                for index in self._segments.get((cx, cy), ()):
                    off, share = _nearest_on(*point, self._point(index), self._point(index + 1))
                    if off <= SNAP_KM:
                        edge = bisect_right(self._first, index) - 1
                        if edge not in nearest or off < nearest[edge][0]:
                            nearest[edge] = off, index, share
        found = {}
        for edge, (off, index, share) in sorted(nearest.items(), key=lambda item: item[1])[:SNAP_EDGES]:
            a, b = self._point(index), self._point(index + 1)
            along = self._km[index] + share * (self._km[index + 1] - self._km[index])
            found[edge] = off, along, index, (a[0] + share * (b[0] - a[0]), a[1] + share * (b[1] - a[1]))
        return found

    def _along(self, edge: int, first: int, last: int) -> list[Coordinate]:
        """Points ``first`` to ``last`` of an edge, both included, in that order."""
        points = [self._point(index) for index in range(min(first, last), max(first, last) + 1)]
        return points if first <= last else points[::-1]

    def _route_pair(self, start: Coordinate, end: Coordinate) -> list[Coordinate]:
        leaving, arriving = self._beside(start), self._beside(end)
        if not leaving or not arriving:
            return []
        best_total, best_path = float("inf"), None
        for edge in leaving.keys() & arriving.keys():
            (off_a, along_a, index_a, spot_a), (off_b, along_b, index_b, spot_b) = leaving[edge], arriving[edge]
            total = (off_a + off_b) * OFF_TRACK_WEIGHT + abs(along_a - along_b)
            if total < best_total:
                between = ([] if index_a == index_b else self._along(edge, index_a + 1, index_b) if index_a < index_b
                           else self._along(edge, index_a, index_b + 1))
                best_total, best_path = total, [spot_a, *between, spot_b]

        # Every track beside the start is a way out: at stations the nearest
        # line is not always the service's own.
        cost: dict[int, float] = {}
        came: dict[int, tuple[int | None, int]] = {}                 # node -> (the node before it, by which edge)
        queue: list[tuple[float, float, int]] = []

        def reach(node: int, km: float, before: int | None, edge: int) -> None:
            if km < cost.get(node, float("inf")) and km <= furthest:
                cost[node], came[node] = km, (before, edge)
                heapq.heappush(queue, (km + distance_km(self._place[node], end), km, node))

        furthest = max(8.0, distance_km(start, end) * 2.5)
        for edge, (off, along, _index, _spot) in leaving.items():
            first, last = self._nodes[edge]
            reach(first, off * OFF_TRACK_WEIGHT + along, None, edge)
            reach(last, off * OFF_TRACK_WEIGHT + self._length(edge) - along, None, edge)
        finish: dict[int, tuple[float, int]] = {}
        for edge, (off, along, _index, _spot) in arriving.items():
            for node, km in zip(self._nodes[edge], (along, self._length(edge) - along)):
                km += off * OFF_TRACK_WEIGHT
                if node not in finish or km < finish[node][0]:
                    finish[node] = km, edge
        last_node = None
        while queue:
            at_least, km, node = heapq.heappop(queue)
            if at_least >= best_total:
                break
            if km > cost[node]:
                continue
            if node in finish and km + finish[node][0] < best_total:
                best_total, last_node = km + finish[node][0], node
            for edge in self._edges_at[node]:
                first, last = self._nodes[edge]
                reach(last if node == first else first, km + self._length(edge), node, edge)
        if last_node is None:
            return best_path or []

        ways: list[tuple[int | None, int, int]] = []
        node = last_node
        while node is not None:
            before, edge = came[node]
            ways.append((before, edge, node))
            node = before
        ways.reverse()
        _none, edge, node = ways[0]
        _off, _along_km, index, spot = leaving[edge]
        path = [spot]
        first_point, last_point = self._first[edge], self._first[edge + 1] - 1
        to_start = node == self._nodes[edge][0] and (
            node != self._nodes[edge][1] or _along_km <= self._length(edge) - _along_km)
        _append_path(path, self._along(edge, index, first_point) if to_start else self._along(edge, index + 1, last_point))
        for before, edge, _node in ways[1:]:
            first_point, last_point = self._first[edge], self._first[edge + 1] - 1
            _append_path(path, self._along(edge, first_point, last_point) if before == self._nodes[edge][0]
                         else self._along(edge, last_point, first_point))
        edge = finish[last_node][1]
        _off, _along_km, index, spot = arriving[edge]
        first_point, last_point = self._first[edge], self._first[edge + 1] - 1
        from_start = last_node == self._nodes[edge][0] and (
            last_node != self._nodes[edge][1] or _along_km <= self._length(edge) - _along_km)
        _append_path(path, self._along(edge, first_point, index) if from_start else self._along(edge, last_point, index + 1))
        _append_path(path, [spot])
        return path

    def _between(self, start: Coordinate, end: Coordinate) -> list[Coordinate]:
        """The track between two places, simplified; empty when there is none."""
        held = self._pairs.get((start, end))
        if held is None:
            held = pack(simplify(self._route_pair(start, end), max_points=None))
            with self._lock:
                if len(self._pairs) >= PAIRS_KEPT:
                    self._pairs.pop(next(iter(self._pairs)))
                self._pairs[start, end] = held
        return list(zip(held[::2], held[1::2]))

    def route(self, timing_points: list[list[float]], *, max_points: int = 96) -> list[list[float]]:
        """Follow the physical railway through every supplied timing point."""
        self._load()
        points: list[Coordinate] = []
        for raw in timing_points:
            if not isinstance(raw, list) or len(raw) < 2:
                continue
            try:
                point = float(raw[0]), float(raw[1])
            except (TypeError, ValueError):
                continue
            if not points or point != points[-1]:
                points.append(point)
        if len(points) < 2:
            return []
        result: list[Coordinate] = []
        for first, second in zip(points, points[1:]):
            pair = self._between(first, second)
            if len(pair) < 2:
                return []
            _append_path(result, pair)
        simplified = simplify(result, max_points=max(2, max_points))
        return [[lat, lon] for lat, lon in simplified]
