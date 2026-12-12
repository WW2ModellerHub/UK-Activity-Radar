"""Our own driving router, on OpenStreetMap roads.

The graph is built off the server (``scripts/build_road_graph.py`` on GitHub
Actions) and published as a release download. Here the files are memory
mapped: a search reads only the few thousand entries it touches, so the
router costs little memory however big the country.

A search is A* by driving time. Near the two ends every road may be used;
further away only bigger roads, the way a driver heads for the main road and
stays on it. That keeps a search across Britain to a few hundred thousand
steps. Closed roads (live National Highways closures) are left out.

Times are typical speeds for each road (from its limit where the map gives
one), with a rush-hour allowance on weekdays: there is no live speed data.
"""

from __future__ import annotations

import heapq
import json
import math
import mmap
import os
import tarfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

LONDON = ZoneInfo("Europe/London")
RELEASE_URL = "https://github.com/WW2ModellerHub/UK-Activity-Radar/releases/download/road-graph/road-graph.tar.gz"
ATTRIBUTION = "Road data © OpenStreetMap contributors"

# How far from either end (km) each class of road may be used: 4 local
# streets, 3 tertiary, 2 secondary; primary roads and above always.
RADII = [(5.0, 15.0, 35.0), (20.0, 60.0, 140.0), (1e9, 1e9, 1e9)]
MAX_STEPS = 2_500_000
SNAP_KM = 2.0                     # no road within this of a point: no route
ACCESS_KMH = 15.0                 # from the exact point to the first junction
RUSH = {0: 1.30, 1: 1.30, 2: 1.20, 3: 1.20, 4: 1.10}
_FORMATS = {"f4": "f", "i4": "i", "i8": "q", "u1": "B"}


def rush_hour(moment: datetime) -> bool:
    local = moment.astimezone(LONDON)
    minutes = local.hour * 60 + local.minute
    return local.weekday() < 5 and (7 * 60 <= minutes <= 9 * 60 + 30 or 16 * 60 <= minutes <= 18 * 60 + 30)


def _bearing(lat1, lon1, lat2, lon2) -> float:
    y = math.sin(math.radians(lon2 - lon1)) * math.cos(math.radians(lat2))
    x = (math.cos(math.radians(lat1)) * math.sin(math.radians(lat2))
         - math.sin(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.cos(math.radians(lon2 - lon1)))
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _km(lat1, lon1, lat2, lon2) -> float:
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return 6371.0 * math.hypot(x, math.radians(lat2 - lat1))


COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def _turn(change: float) -> str:
    change = (change + 540) % 360 - 180          # -180..180, right is positive
    if abs(change) < 20:
        return "Continue"
    if abs(change) < 45:
        return "Keep right" if change > 0 else "Keep left"
    if abs(change) < 135:
        return "Turn right" if change > 0 else "Turn left"
    return "Make a U-turn"


_SEARCHES = threading.BoundedSemaphore(2)
_ROW = 4000  # grid cells per row of latitude: longitudes -20..+20 at 0.01°


class RoadGraph:
    """The memory-mapped arrays of one built graph."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.meta = json.loads((self.folder / "meta.json").read_text(encoding="utf-8"))
        # Road names as one UTF-8 blob plus offsets: a Python list of 400k
        # strings would hold ~30 MB, the blob about a third of that.
        names = [n.encode("utf-8") for n in json.loads((self.folder / "names.json").read_text(encoding="utf-8"))]
        self._name_off = np.zeros(len(names) + 1, np.int64)
        if names:
            np.cumsum(np.fromiter((len(n) for n in names), np.int64, len(names)), out=self._name_off[1:])
        self._name_blob = b"".join(names)
        del names
        self._maps = []
        for file in self.meta["files"]:
            setattr(self, file.split(".")[0], self._view(self.folder / file, _FORMATS[file.rsplit(".", 1)[1]]))
        self.n = int(self.meta["nodes"])
        self.fastest = float(self.meta.get("fastest_kmh", 113)) / 3.6
        # A grid of junctions for snapping a point to the road: 32-bit cell keys,
        # worked out in chunks and sorted once, to keep the server's memory low.
        lat = np.frombuffer(self.node_lat, dtype=np.float32) if self.n else np.zeros(0, np.float32)
        lon = np.frombuffer(self.node_lon, dtype=np.float32) if self.n else np.zeros(0, np.float32)
        keys = np.empty(len(lat), np.int32)
        for i in range(0, len(lat), 1_000_000):
            keys[i:i + 1_000_000] = self._key(lat[i:i + 1_000_000], lon[i:i + 1_000_000])
        self._order = np.argsort(keys, kind="stable").astype(np.int32)
        self._keys = keys[self._order]
        del keys

    def _view(self, path: Path, fmt: str):
        size = path.stat().st_size
        if size == 0:
            return memoryview(b"").cast(fmt)
        handle = open(path, "rb")
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        handle.close()
        self._maps.append(mapped)
        return memoryview(mapped).cast(fmt)

    @staticmethod
    def _key(lat, lon):
        return (np.floor(np.asarray(lat, np.float64) * 100).astype(np.int32) * _ROW
                + np.floor((np.asarray(lon, np.float64) + 20) * 100).astype(np.int32))

    def near(self, lat: float, lon: float, km: float = SNAP_KM) -> list[tuple[float, int]]:
        """Junctions within ``km``, nearest first: (km, node)."""
        cells = int(math.ceil(km / 0.6)) + 1
        base_lat, base_lon = math.floor(lat * 100), math.floor((lon + 20) * 100)
        found = []
        for dy in range(-cells, cells + 1):
            row = (base_lat + dy) * _ROW
            lo = np.searchsorted(self._keys, np.int32(row + base_lon - cells))
            hi = np.searchsorted(self._keys, np.int32(row + base_lon + cells), side="right")
            for node in self._order[lo:hi].tolist():
                d = _km(lat, lon, self.node_lat[node], self.node_lon[node])
                if d <= km:
                    found.append((d, node))
        found.sort()
        return found

    def name(self, seg: int) -> str:
        i = self.seg_name[seg]
        if not 0 <= i < len(self._name_off) - 1:
            return ""
        return self._name_blob[self._name_off[i]:self._name_off[i + 1]].decode("utf-8")

    def shape(self, code: int) -> list[tuple[float, float]]:
        """The points along one directed edge, start to end."""
        seg, back = code >> 1, code & 1
        a, b = self.seg_a[seg], self.seg_b[seg]
        lo, hi = self.seg_geo[seg], self.seg_geo[seg + 1]
        pts = [(self.node_lat[a], self.node_lon[a])] + [(self.geo_lat[i], self.geo_lon[i]) for i in range(lo, hi)] \
            + [(self.node_lat[b], self.node_lon[b])]
        return pts[::-1] if back else pts

    def ends(self, code: int) -> tuple[int, int]:
        seg = code >> 1
        a, b = self.seg_a[seg], self.seg_b[seg]
        return (b, a) if code & 1 else (a, b)


class RoadRouter:
    """Driving routes on our own road graph, in the same shape the journey
    planner already shows."""

    def __init__(self, folder: Path | str, url: str = RELEASE_URL, *, download: bool = True) -> None:
        self.folder = Path(folder)
        self.url = url
        self.graph: RoadGraph | None = None
        self.places = None              # towns and streets (app/osm_places.py), when the build has them
        self.error: str | None = None
        self._lock = threading.Lock()
        self._loading = False
        if (self.folder / "meta.json").exists():
            self._open()
        if download and self.graph is None:
            self.start()

    @property
    def configured(self) -> bool:
        return self.graph is not None

    def status(self) -> dict:
        meta = self.graph.meta if self.graph else {}
        return {"ready": self.graph is not None, "loading": self._loading, "error": self.error,
                "nodes": meta.get("nodes"), "built": meta.get("built")}

    def _open(self) -> None:
        try:
            self.graph = RoadGraph(self.folder)
            self.error = None
        except Exception as exc:                       # a half-written folder: fetch again
            self.graph, self.error = None, f"{type(exc).__name__}: {exc}"
            return
        try:
            from .osm_places import OsmPlaces
            self.places = OsmPlaces(self.folder) if OsmPlaces.present(self.folder) else None
        except Exception:                              # routes still work without the towns index
            self.places = None

    def start(self) -> None:
        """Download the graph if it is missing, then look for the weekly
        rebuild once a day (a small request: only the release's ETag)."""
        with self._lock:
            if self._loading:
                return
            self._loading = True
        threading.Thread(target=self._keep_fresh, name="road-graph", daemon=True).start()

    def _keep_fresh(self) -> None:
        while True:
            self.refresh()
            self._loading = False
            time.sleep(24 * 3600 if self.graph is not None else 600)
            self._loading = True

    def refresh(self) -> None:
        """Fetch the graph if there is none, or if the release has a newer one."""
        try:
            have = (self.folder / "etag.txt").read_text().strip() if (self.folder / "etag.txt").exists() else ""
            if self.graph is None or not have:
                self._fetch()
            else:
                latest = self._latest_etag()
                if latest and latest != have:
                    self._fetch()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

    def _latest_etag(self) -> str:
        """The release file's ETag, from its first byte. Not a HEAD request:
        GitHub sends downloads on to a link signed for GET only, which answers
        HEAD with 401 and no ETag, so the weekly rebuild was never noticed."""
        import requests
        with requests.get(self.url, headers={"Range": "bytes=0-0"}, stream=True, timeout=20) as response:
            response.raise_for_status()
            return response.headers.get("ETag", "").strip()

    def _fetch(self) -> None:
        import requests
        try:
            part = self.folder.with_name(self.folder.name + ".part")
            if part.exists():                           # an earlier download that did not finish
                _remove(part)
            part.mkdir(parents=True)
            archive = part / "road-graph.tar.gz"
            with requests.get(self.url, stream=True, timeout=(10, 120)) as response:
                response.raise_for_status()
                etag = response.headers.get("ETag", "").strip()
                with open(archive, "wb") as handle:
                    for chunk in response.iter_content(1 << 20):
                        handle.write(chunk)
            with tarfile.open(archive) as tar:
                for member in tar.getmembers():         # flat files only, nothing outside the folder
                    name = member.name.removeprefix("./")
                    if member.isdir() and name in {"", "."}:
                        continue                        # the archive's own folder ("tar -C road-graph .")
                    if not member.isfile() or not name or "/" in name or name.startswith(".."):
                        raise ValueError(f"Unexpected file in road graph: {member.name}")
                tar.extractall(part, filter="data")
            archive.unlink()
            (part / "etag.txt").write_text(etag or "unknown")
            if self.folder.exists():
                old = self.folder.with_name(self.folder.name + ".old")
                if old.exists():
                    _remove(old)
                self.folder.rename(old)
            part.rename(self.folder)
            self._open()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

    # --- searching -------------------------------------------------------

    def _blocked(self, closures) -> set[int]:
        """Directed edges shut by a live closure: road with the same number
        within 300 m of the closure, in its direction when the feed gives one."""
        g, blocked = self.graph, set()
        for item in closures or []:
            lat, lon = float(item["lat"]), float(item["lon"])
            road = str(item.get("road") or "").upper()
            heading = {"northbound": 0, "eastbound": 90, "southbound": 180, "westbound": 270}.get(
                str(item.get("direction") or "").lower())
            for _, node in g.near(lat, lon, 0.3):
                for off, edges in ((g.fwd_off, g.fwd_edge), (g.rev_off, g.rev_edge)):
                    for k in range(off[node], off[node + 1]):
                        code = edges[k]
                        label = g.name(code >> 1).upper()
                        if not road or not (label == road or label.startswith(road + " ")):
                            continue
                        if heading is not None:
                            a, b = g.ends(code)
                            turn = abs((_bearing(g.node_lat[a], g.node_lon[a], g.node_lat[b], g.node_lon[b]) - heading + 540) % 360 - 180)
                            if turn > 75:
                                continue
                        blocked.add(code)
        return blocked

    def _search(self, starts, goals, dest, radii, blocked, penalty=None):
        """A* from ``starts`` {node: seconds} to any of ``goals`` {node: seconds}."""
        g = self.graph
        dlat, dlon = dest
        olat, olon = starts["_point"]
        r4, r3, r2 = radii
        speed = g.fastest
        reach = max(goals.values()) if goals else 0
        cost, came = {}, {}
        heap = []
        for node, secs in starts.items():
            if node == "_point":
                continue
            cost[node] = secs
            heapq.heappush(heap, (secs, node))
        best, best_node, steps = math.inf, None, 0
        lat_of, lon_of = g.node_lat, g.node_lon
        off, edges, secs_of, cls = g.fwd_off, g.fwd_edge, g.seg_secs, g.seg_class
        cos = math.cos(math.radians(dlat))
        while heap:
            f, node = heapq.heappop(heap)
            here = cost[node]
            if f > best:
                break
            if f - self._h(node, dlat, dlon, cos, speed, reach) > here + 1e-6:
                continue                                # a stale entry
            steps += 1
            if steps > MAX_STEPS:
                break
            if node in goals and here + goals[node] < best:
                best, best_node = here + goals[node], node
            nlat, nlon = lat_of[node], lon_of[node]
            far = min(_km(nlat, nlon, olat, olon), 111.2 * math.hypot((nlon - dlon) * cos, nlat - dlat))
            allowed = 4 if far < r4 else 3 if far < r3 else 2 if far < r2 else 1
            for k in range(off[node], off[node + 1]):
                code = edges[k]
                seg = code >> 1
                if cls[seg] > allowed or code in blocked:
                    continue
                step = secs_of[seg]
                if penalty and seg in penalty:
                    step *= 1.45
                nxt = g.seg_b[seg] if not code & 1 else g.seg_a[seg]
                total = here + step
                if total < cost.get(nxt, math.inf):
                    cost[nxt] = total
                    came[nxt] = code
                    heapq.heappush(heap, (total + self._h(nxt, dlat, dlon, cos, speed, reach), nxt))
        if best_node is None:
            return None
        path, node = [], best_node
        while node in came:
            code = came[node]
            path.append(code)
            node = g.ends(code)[0]
        path.reverse()
        return path, node, best_node

    def _h(self, node, dlat, dlon, cos, speed, reach):
        g = self.graph
        metres = 111200.0 * math.hypot((g.node_lon[node] - dlon) * cos, g.node_lat[node] - dlat)
        return max(0.0, metres / speed - reach)

    def _ends(self, lat, lon, comp=None):
        g = self.graph
        found = [(d, n) for d, n in g.near(lat, lon) if comp is None or g.node_comp[n] == comp][:6]
        return {n: d * 1000 / (ACCESS_KMH / 3.6) for d, n in found}

    def route(self, origin, destination, *, closures=(), avoid=None) -> dict | None:
        """The quickest route between two (lat, lon) points, or None."""
        # A long search holds ~100 MB while it runs: at most two at once.
        with _SEARCHES:
            return self._route(origin, destination, closures=closures, avoid=avoid)

    def _route(self, origin, destination, *, closures=(), avoid=None) -> dict | None:
        g = self.graph
        if g is None:
            raise RuntimeError("The road map is still loading")
        near = g.near(origin[0], origin[1])
        if not near:
            return None
        comp = g.node_comp[near[0][1]]
        starts = self._ends(origin[0], origin[1], comp)
        goals = self._ends(destination[0], destination[1], comp)
        if not starts or not goals:
            return None
        starts["_point"] = origin
        blocked = self._blocked(closures)
        for radii in RADII:
            found = self._search(starts, goals, destination, radii, blocked, avoid)
            if found:
                return self._describe(found, starts, goals, origin, destination)
        return None

    def _describe(self, found, starts, goals, origin, destination) -> dict:
        g = self.graph
        path, first, last = found
        points = [origin]
        seconds, length, by_class = starts[first], 0.0, {}
        groups: list[dict] = []
        for code in path:
            seg = code >> 1
            shape = g.shape(code)
            points += shape if points[-1] != shape[0] else shape[1:]
            secs, metres = float(g.seg_secs[seg]), float(g.seg_len[seg])
            seconds += secs
            length += metres
            by_class[g.seg_class[seg]] = by_class.get(g.seg_class[seg], 0.0) + secs
            name = g.name(seg)
            if groups and groups[-1]["name"] == name:
                groups[-1]["metres"] += metres
                groups[-1]["seconds"] += secs
                groups[-1]["end"] = shape[-1]
                groups[-1]["out"] = shape[-2:]
            else:
                groups.append({"name": name, "metres": metres, "seconds": secs, "start": shape[0],
                               "in": shape[:2], "out": shape[-2:], "end": shape[-1], "at": length - metres})
        seconds += goals[last]
        points.append(destination)
        return {"seconds": seconds, "metres": length, "points": points, "groups": groups, "by_class": by_class,
                "segments": {code >> 1 for code in path}}

    # --- the planner's answer -------------------------------------------

    def plan(self, origin_lat: float, origin_lon: float, destination_lat: float, destination_lon: float, mode: str = "car",
             *, from_name: str = "", to_name: str = "", depart_at=None, arrive_at=None, closures=()) -> dict[str, Any]:
        if str(mode or "").casefold() != "car":
            raise ValueError("Our road router plans driving routes only")
        for lat, lon in ((origin_lat, origin_lon), (destination_lat, destination_lon)):
            if not (-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180):
                raise ValueError("Journey coordinates are invalid")
        origin, destination = (float(origin_lat), float(origin_lon)), (float(destination_lat), float(destination_lon))
        best = self.route(origin, destination, closures=closures)
        routes = [best] if best else []
        if best:
            # A second choice: the quickest route that avoids most of the first.
            other = self.route(origin, destination, closures=closures, avoid=best["segments"])
            if other and len(other["segments"] & best["segments"]) < 0.7 * len(other["segments"]) \
                    and other["seconds"] <= best["seconds"] * 1.35:
                routes.append(other)
        when = arrive_at or depart_at or datetime.now(timezone.utc)
        itineraries = [self._itinerary(r, from_name, to_name, depart_at, arrive_at, when) for r in routes]
        itineraries.sort(key=lambda r: r["duration_seconds"])
        return {
            "status": "ok" if itineraries else "no_route",
            "available": True,
            "provider": "Activity Radar road router",
            "attribution": ATTRIBUTION,
            "message": ("Times use typical speeds"
                        + (" with rush-hour traffic" if rush_hour(when) else "") + "; live closures are avoided.")
            if itineraries else "No driving route found between those places.",
            "itineraries": itineraries,
            "routing_errors": [],
        }

    def _itinerary(self, route: dict, from_name, to_name, depart_at, arrive_at, when) -> dict:
        base = int(round(route["seconds"]))
        extra = 0
        if rush_hour(when):
            extra = int(round(sum(secs * (RUSH.get(level, 1.1) - 1) for level, secs in route["by_class"].items())))
        total = base + extra
        if arrive_at is not None:
            arrive = arrive_at.astimezone(timezone.utc)
            depart = arrive - timedelta(seconds=total)
        else:
            depart = (depart_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
            arrive = depart + timedelta(seconds=total)
        metres = int(round(route["metres"]))
        return {
            "duration_seconds": total,
            "distance_meters": metres,
            "depart_at": depart.isoformat(),
            "arrive_at": arrive.isoformat(),
            "transfers": 0,
            "walking_distance_meters": 0,
            "traffic_delay_seconds": extra,
            "no_traffic_duration_seconds": base,
            "traffic_sections": [],
            "instructions": self._instructions(route),
            "geometry": [{"lat": round(float(lat), 6), "lon": round(float(lon), 6)} for lat, lon in route["points"]],
            "legs": [{
                "mode": "car", "from": from_name or "Origin", "to": to_name or "Destination",
                "duration_seconds": total, "distance_m": metres, "distance_meters": metres,
                "depart_at": depart.isoformat(), "arrive_at": arrive.isoformat(), "traffic_delay_seconds": extra,
            }],
        }

    @staticmethod
    def _road(name: str) -> tuple[str | None, list[str]]:
        if not name:
            return None, []
        ref, _, title = name.partition(" · ")
        if ref and (ref[0] in "AMB" and any(c.isdigit() for c in ref)):
            return (title or ref), [ref]
        return name, []

    def _instructions(self, route: dict) -> list[dict]:
        # Short unnamed bits (a slip road, a car park lane) fold into the road after them.
        groups = []
        for group in route["groups"]:
            if groups and not group["name"] and group["metres"] < 150:
                groups[-1]["metres"] += group["metres"]
                groups[-1]["seconds"] += group["seconds"]
                groups[-1]["out"], groups[-1]["end"] = group["out"], group["end"]
                continue
            groups.append(dict(group))
        steps = []
        previous = None
        for group in groups:
            road, numbers = self._road(group["name"])
            label = " · ".join(numbers + ([road] if road and road not in numbers else [])) or "the road"
            (a_lat, a_lon), (b_lat, b_lon) = group["in"][0], group["in"][-1]
            heading = _bearing(a_lat, a_lon, b_lat, b_lon)
            if previous is None:
                message = f"Head {COMPASS[int((heading + 22.5) // 45) % 8]} on {label}"
            else:
                (c_lat, c_lon), (d_lat, d_lon) = previous["out"][0], previous["out"][-1]
                turn = _turn(heading - _bearing(c_lat, c_lon, d_lat, d_lon))
                message = f"{turn} onto {label}" if turn != "Continue" else f"Continue on {label}"
            steps.append({
                "message": message, "road": road, "road_numbers": numbers, "exit_number": None,
                "route_offset_meters": int(round(group["at"])), "travel_time_seconds": int(round(group["seconds"])),
                "distance_meters": int(round(group["metres"])),
                "point": {"lat": round(float(group["start"][0]), 6), "lon": round(float(group["start"][1]), 6)},
            })
            previous = group
        end = route["points"][-1]
        steps.append({"message": "Arrive at your destination", "road": None, "road_numbers": [], "exit_number": None,
                      "route_offset_meters": int(round(route["metres"])), "travel_time_seconds": 0, "distance_meters": 0,
                      "point": {"lat": round(end[0], 6), "lon": round(end[1], 6)}})
        return steps


def _remove(folder: Path) -> None:
    for item in folder.iterdir():
        item.unlink()
    folder.rmdir()
