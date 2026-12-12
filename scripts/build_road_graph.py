"""Build the driving router's road graph from an OpenStreetMap extract.

    python scripts/build_road_graph.py great-britain-latest.osm.pbf out/road-graph

Runs on GitHub Actions (the whole of Great Britain needs a few GB of memory,
more than the web server has); the server downloads the finished files.

The graph keeps every road a car may use. Junctions are the nodes; the road
between two junctions is one *segment*, with its length, typical driving
time, class, name and shape. Each segment gives one directed edge, or two
when it is not one-way. Everything is written as flat little-endian arrays,
so the server can memory-map them and read a few entries per step of a
search without loading the files.

Files (counts in ``meta.json``):
  node_lat.f4, node_lon.f4        junction positions
  node_comp.i4                    connected piece of road network the node is in
  fwd_off.i8, fwd_edge.i4         edges out of each node: edge = segment * 2 + reversed
  rev_off.i8, rev_edge.i4         edges into each node (same encoding)
  seg_a.i4, seg_b.i4              the segment's two junctions (a -> b is its drawn direction)
  seg_len.f4 (metres), seg_secs.f4 (seconds), seg_class.u1, seg_name.i4
  seg_geo.i8, geo_lat.f4, geo_lon.f4   shape: points between a and b, both ends excluded
  names.json                      road names and numbers ("A64 · York Road")

With them, for the towns and streets index (``app/osm_places.py``):
  place_lat.f4, place_lon.f4, place_kind.u1, place_names.json
                                  named cities, towns, villages and hamlets
  streets.txt, streets_off.i8     named streets with their town, and notable
                                  venues, sorted for a typed-prefix search

Road data © OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import json
import math
import re
import sys
import time
from array import array
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.osm_places import KINDS, VENUES, PlaceGrid, reach_km, search_key, venue_kind, write_streets  # noqa: E402

# Roads a car may use, the class the router prunes by (0 is the trunk
# network, 4 the local streets) and a typical speed in km/h where the map
# gives no limit.
ROADS = {
    "motorway": (0, 105), "motorway_link": (0, 60), "trunk": (0, 85), "trunk_link": (0, 50),
    "primary": (1, 65), "primary_link": (1, 45), "secondary": (2, 55), "secondary_link": (2, 40),
    "tertiary": (3, 45), "tertiary_link": (3, 35), "unclassified": (4, 40), "residential": (4, 28),
    "living_street": (4, 10), "service": (4, 15), "road": (4, 30),
}
FASTEST_KMH = 113          # 70 mph: no edge is quicker, so the search's estimate never overshoots
NO_ACCESS = {"no", "private", "agricultural", "forestry", "delivery", "destination_only", "emergency", "permit"}
SERVICE_KEEP = {None, "", "driveway_main"}     # parking aisles and drive-throughs are no through roads


def maxspeed_kmh(value: str | None) -> float | None:
    """'30 mph' -> 48.3; 'GB:nsl_single' -> 96.6; '50' (km/h) -> 50."""
    if not value:
        return None
    text = value.strip().lower()
    named = {"gb:nsl_single": 60, "gb:nsl_dual": 70, "gb:motorway": 70, "uk:nsl_single": 60, "uk:nsl_dual": 70}
    if text in named:
        return named[text] * 1.609
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(mph)?$", text)
    if not m:
        return None
    number = float(m.group(1))
    return number * 1.609 if m.group(2) else number


def drive_kmh(highway: str, tags) -> float:
    """What a car averages on this road: under the limit, and slower on
    small roads where junctions and bends cost time."""
    level, typical = ROADS[highway]
    limit = maxspeed_kmh(tags.get("maxspeed"))
    if limit is None:
        speed = typical
    else:
        speed = limit * (0.92 if level == 0 else 0.8 if level <= 2 else 0.7)
        speed = min(speed, typical * 1.25)
    return max(5.0, min(speed, FASTEST_KMH))


def usable(tags) -> str | None:
    highway = tags.get("highway")
    if highway not in ROADS:
        return None
    if tags.get("area") == "yes":
        return None
    for key in ("motor_vehicle", "motorcar", "vehicle", "access"):
        value = tags.get(key)
        if value is not None:
            if value in NO_ACCESS:
                return None
            break                                   # the most specific key decides
    if highway == "service" and tags.get("service") not in SERVICE_KEEP:
        return None
    return highway


def oneway(tags, highway: str) -> int:
    """1 drawn direction only, -1 against it, 0 both ways."""
    value = tags.get("oneway")
    if value in {"yes", "true", "1"}:
        return 1
    if value == "-1":
        return -1
    if value == "no":
        return 0
    if tags.get("junction") in {"roundabout", "circular"} or highway in {"motorway", "motorway_link"}:
        return 1
    return 0


def metres(lat1, lon1, lat2, lon2):
    """Distance between consecutive points (arrays), metres."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 6371008.8 * 2 * np.arcsin(np.sqrt(np.minimum(1.0, a)))


def simplify(lat: np.ndarray, lon: np.ndarray, tolerance_m: float = 4.0) -> np.ndarray:
    """Douglas-Peucker on a short line: the indexes worth keeping."""
    n = len(lat)
    if n <= 2:
        return np.arange(n)
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    scale = math.cos(math.radians(float(lat[0])))
    x, y = lon * scale * 111320.0, lat * 111320.0
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        dx, dy = x[j] - x[i], y[j] - y[i]
        seg = dx * dx + dy * dy
        px, py = x[i + 1:j] - x[i], y[i + 1:j] - y[i]
        if seg == 0:
            d = np.hypot(px, py)
        else:
            t = np.clip((px * dx + py * dy) / seg, 0, 1)
            d = np.hypot(px - t * dx, py - t * dy)
        k = int(np.argmax(d))
        if d[k] > tolerance_m:
            keep[i + 1 + k] = True
            stack += [(i, i + 1 + k), (i + 1 + k, j)]
    return np.flatnonzero(keep)


class Ways:
    """Every usable road from the extract, flat: node ids and positions in
    one long array each, a start offset per way."""

    def __init__(self):
        self.ids, self.lat, self.lon = array("q"), array("d"), array("d")
        self.start = array("q", [0])
        self.highway, self.direction, self.kmh, self.name = [], array("b"), array("f"), []
        self.street = []                            # the name tag alone ("York Road"), for the streets index
        # Named places and venues: (name, kind index, lat, lon, reach km) and (name, what, lat, lon).
        self.places, self.venues = [], []

    def add_node(self, node) -> None:
        tags = node.tags
        name = (tags.get("name") or "").strip()
        if not name:
            return
        place = tags.get("place")
        try:
            lat, lon = node.location.lat, node.location.lon
        except Exception:
            return
        if place in KINDS:
            kind = KINDS.index(place)
            self.places.append((name, kind, lat, lon, reach_km(kind, tags.get("population"))))
        what = venue_kind(tags)
        if what:
            self.venues.append((name, what, lat, lon))

    def add_venue_way(self, way) -> None:
        """A venue drawn as an outline (most hospitals, stadiums, parks): its middle."""
        tags = way.tags
        name = (tags.get("name") or "").strip()
        what = venue_kind(tags) if name else None
        if not what:
            return
        lat = lon = 0.0
        count = 0
        for node in way.nodes:
            try:
                lat += node.lat
                lon += node.lon
                count += 1
            except Exception:
                continue
        if count:
            self.venues.append((name, what, lat / count, lon / count))

    def add(self, way) -> None:
        tags = way.tags
        highway = usable(tags)
        if highway is None:
            return
        points = []
        for node in way.nodes:
            try:
                points.append((node.ref, node.lat, node.lon))
            except Exception:                       # a node missing from the extract
                continue
        if len(points) < 2:
            return
        for ref, lat, lon in points:
            self.ids.append(ref)
            self.lat.append(lat)
            self.lon.append(lon)
        self.start.append(len(self.ids))
        self.highway.append(highway)
        self.direction.append(oneway(tags, highway))
        self.kmh.append(drive_kmh(highway, tags))
        ref, name = (tags.get("ref") or "").split(";")[0].strip(), (tags.get("name") or "").strip()
        self.name.append(" · ".join(x for x in (ref, name) if x))
        self.street.append(name)


def read(pbf: str) -> Ways:
    import osmium

    ways = Ways()

    class Handler(osmium.SimpleHandler):
        def node(self, n):
            if n.tags:
                ways.add_node(n)

        def way(self, w):
            ways.add(w)
            ways.add_venue_way(w)

    # Only objects with these keys reach Python (locations are still filled
    # in for every way): a callback per node of Britain would take an age.
    keys = {"highway", "place"} | {key for key, _ in VENUES}
    Handler().apply_file(pbf, locations=True, idx="flex_mem", filters=[osmium.filter.KeyFilter(*sorted(keys))])
    return ways


def build(ways: Ways, out: Path) -> dict:
    ids = np.frombuffer(ways.ids, dtype=np.int64)
    lat_all, lon_all = np.frombuffer(ways.lat, dtype=np.float64), np.frombuffer(ways.lon, dtype=np.float64)
    start = np.frombuffer(ways.start, dtype=np.int64)
    # Junctions: a node on two roads or more, or the end of a road.
    ends = np.concatenate([ids[start[:-1]], ids[start[1:] - 1]])
    unique, counts = np.unique(ids, return_counts=True)
    junction_ids = np.union1d(unique[counts >= 2], ends)
    node_of = {}                                   # filled lazily below: osm id -> graph node
    is_junction = np.isin(ids, junction_ids)

    names: dict[str, int] = {"": 0}
    seg_a, seg_b, seg_len, seg_secs, seg_class, seg_name = array("i"), array("i"), array("f"), array("f"), array("B"), array("i")
    seg_geo, geo_lat, geo_lon = array("q", [0]), array("f"), array("f")
    node_lat, node_lon = array("f"), array("f")
    fwd_a, fwd_b, fwd_e = array("i"), array("i"), array("i")   # every directed edge: from, to, code

    def node(k: int) -> int:
        osm = int(ids[k])
        found = node_of.get(osm)
        if found is None:
            found = node_of[osm] = len(node_lat)
            node_lat.append(lat_all[k])
            node_lon.append(lon_all[k])
        return found

    for w in range(len(ways.highway)):
        s, e = int(start[w]), int(start[w + 1])
        level = ROADS[ways.highway[w]][0]
        speed = ways.kmh[w] / 3.6
        direction = ways.direction[w]
        name_id = names.setdefault(ways.name[w], len(names))
        cuts = np.flatnonzero(is_junction[s:e]) + s
        for i, j in zip(cuts[:-1], cuts[1:]):
            if j <= i:
                continue
            la, lo = lat_all[i:j + 1], lon_all[i:j + 1]
            length = float(metres(la[:-1], lo[:-1], la[1:], lo[1:]).sum())
            a, b = node(int(i)), node(int(j))
            if a == b and length < 1:
                continue
            seg = len(seg_a)
            seg_a.append(a)
            seg_b.append(b)
            seg_len.append(length)
            seg_secs.append(length / speed)
            seg_class.append(level)
            seg_name.append(name_id)
            inner = simplify(la, lo)[1:-1]
            geo_lat.extend(la[inner].astype(np.float32).tolist())
            geo_lon.extend(lo[inner].astype(np.float32).tolist())
            seg_geo.append(len(geo_lat))
            if direction >= 0:
                fwd_a.append(a); fwd_b.append(b); fwd_e.append(seg * 2)
            if direction <= 0:
                fwd_a.append(b); fwd_b.append(a); fwd_e.append(seg * 2 + 1)

    n = len(node_lat)
    src, dst, code = (np.frombuffer(x, dtype=np.int32) for x in (fwd_a, fwd_b, fwd_e))

    def csr(by: np.ndarray, payload: np.ndarray):
        order = np.argsort(by, kind="stable")
        offsets = np.zeros(n + 1, np.int64)
        np.cumsum(np.bincount(by, minlength=n), out=offsets[1:])
        return offsets, payload[order].astype(np.int32)

    fwd_off, fwd_edge = csr(src, code)
    rev_off, rev_edge = csr(dst, code)
    comp = components(n, src, dst)

    out.mkdir(parents=True, exist_ok=True)
    arrays = {
        "node_lat.f4": np.frombuffer(node_lat, np.float32), "node_lon.f4": np.frombuffer(node_lon, np.float32),
        "node_comp.i4": comp.astype(np.int32),
        "fwd_off.i8": fwd_off, "fwd_edge.i4": fwd_edge, "rev_off.i8": rev_off, "rev_edge.i4": rev_edge,
        "seg_a.i4": np.frombuffer(seg_a, np.int32), "seg_b.i4": np.frombuffer(seg_b, np.int32),
        "seg_len.f4": np.frombuffer(seg_len, np.float32), "seg_secs.f4": np.frombuffer(seg_secs, np.float32),
        "seg_class.u1": np.frombuffer(seg_class, np.uint8), "seg_name.i4": np.frombuffer(seg_name, np.int32),
        "seg_geo.i8": np.frombuffer(seg_geo, np.int64),
        "geo_lat.f4": np.frombuffer(geo_lat, np.float32), "geo_lon.f4": np.frombuffer(geo_lon, np.float32),
    }
    for file, values in arrays.items():
        dtype = {"f4": "<f4", "i4": "<i4", "i8": "<i8", "u1": "u1"}[file.rsplit(".", 1)[1]]
        np.ascontiguousarray(values, dtype=dtype).tofile(out / file)
    (out / "names.json").write_text(json.dumps(sorted(names, key=names.get), ensure_ascii=False), encoding="utf-8")
    meta = {"version": 1, "nodes": n, "segments": len(seg_a), "edges": int(len(code)), "shape_points": len(geo_lat),
            "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "fastest_kmh": FASTEST_KMH,
            "files": sorted(arrays), "licence": "Road data © OpenStreetMap contributors, ODbL"}
    meta.update(build_places(ways, lat_all, lon_all, start, out))
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def build_places(ways: Ways, lat_all, lon_all, start, out: Path) -> dict:
    """The towns and streets index: places, then every named street once per
    town it runs through, then the venues."""
    places = sorted(ways.places, key=lambda p: (p[1], p[0]))
    names = [p[0] for p in places]
    lat = np.array([p[2] for p in places], np.float32)
    lon = np.array([p[3] for p in places], np.float32)
    kind = np.array([p[1] for p in places], np.uint8)
    reach = np.array([p[4] for p in places], np.float32)
    reach.astype("<f4").tofile(out / "place_reach.f4")
    lat.astype("<f4").tofile(out / "place_lat.f4")
    lon.astype("<f4").tofile(out / "place_lon.f4")
    kind.tofile(out / "place_kind.u1")
    (out / "place_names.json").write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    grid = PlaceGrid(lat, lon, kind, names, reach)

    def town(la: float, lo: float) -> str:
        i = grid.nearest(la, lo)
        return names[i] if i >= 0 else ""

    rows, seen = [], set()
    for w, street in enumerate(ways.street):
        if not street:
            continue
        mid = (int(start[w]) + int(start[w + 1])) // 2
        la, lo = float(lat_all[mid]), float(lon_all[mid])
        place = town(la, lo)
        label = (street.casefold(), place)
        if label in seen:
            continue
        seen.add(label)
        rows.append((search_key(street), street, place, "", la, lo))
    for name, what, la, lo in ways.venues:
        place = town(la, lo)
        key = search_key(name)
        rows.append((key, name, place, what, la, lo))
        # "Leicester Royal Infirmary" is also found by "royal infirmary".
        words = key.split(" ")
        for k in range(1, min(len(words), 4)):
            if len(words[k]) >= 3:
                rows.append((" ".join(words[k:]), name, place, what, la, lo))
    count = write_streets(rows, out)
    return {"places": len(names), "streets": count, "extras": ["place_lat.f4", "place_lon.f4", "place_kind.u1", "place_reach.f4",
                                                               "place_names.json", "streets.txt", "streets_off.i8"]}


def components(n: int, src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Which joined-up piece of road each junction is in (ignoring one-way),
    numbered biggest first, so a route is only tried within one piece."""
    parent = np.arange(n, dtype=np.int64)
    # Union-find by repeated vectorised pointer jumping: fine for millions of edges.
    a, b = src.astype(np.int64), dst.astype(np.int64)
    while True:
        ra, rb = parent[a], parent[b]
        while True:                                    # flatten
            pa, pb = parent[ra], parent[rb]
            if np.array_equal(pa, ra) and np.array_equal(pb, rb):
                break
            ra, rb = pa, pb
        differ = ra != rb
        if not differ.any():
            break
        lo, hi = np.minimum(ra[differ], rb[differ]), np.maximum(ra[differ], rb[differ])
        parent[hi] = lo                                # last write wins: repeat until settled
    while True:
        nxt = parent[parent]
        if np.array_equal(nxt, parent):
            break
        parent = nxt
    labels, sizes = np.unique(parent, return_inverse=True, return_counts=True)[1:]
    rank = np.argsort(-sizes, kind="stable")
    order = np.empty_like(rank)
    order[rank] = np.arange(len(rank))
    return order[labels]


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    t = time.time()
    ways = read(argv[1])
    print(f"read {len(ways.highway):,} roads, {len(ways.ids):,} points in {time.time() - t:.0f}s", flush=True)
    meta = build(ways, Path(argv[2]))
    print(json.dumps(meta), f"in {time.time() - t:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
