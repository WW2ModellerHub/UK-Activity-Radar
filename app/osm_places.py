"""Towns and streets from OpenStreetMap, built with the road graph.

The weekly road-graph build (``scripts/build_road_graph.py``) also writes:

- every named city, town, village and hamlet (``place_*``), for "which town
  is this point in" (bus stop names, route ends): no look-up service, no
  allowance;
- every named street with its town, and notable venues (hospitals, stadiums,
  museums, supermarkets…) in ``streets.txt``, sorted so that what has been
  typed so far is found by a binary search over the memory-mapped file.

Data © OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import json
import math
import mmap
import re
from pathlib import Path

import numpy as np

# Kinds of place, and roughly how far (km) a place of that kind reaches: a
# point 6 km from the middle of Leicester is still in Leicester; 6 km from a
# village it is not.
KINDS = ("city", "town", "village", "hamlet")
REACH_KM = (6.0, 3.0, 1.2, 0.5)
MAX_REACH_KM = 22.0
FAR_KM = 22.0          # further than this from any town: no town
_CELL = 0.1            # grid of places: 0.1° cells
_ROW = 1000

# Notable venues worth suggesting by name: (key, value) -> what it is.
VENUES = {
    ("amenity", "hospital"): "Hospital", ("amenity", "university"): "University",
    ("amenity", "college"): "College", ("amenity", "school"): "School",
    ("amenity", "bus_station"): "Bus station", ("amenity", "ferry_terminal"): "Ferry terminal",
    ("amenity", "theatre"): "Theatre", ("amenity", "cinema"): "Cinema", ("amenity", "library"): "Library",
    ("amenity", "townhall"): "Town hall", ("tourism", "attraction"): "Attraction",
    ("tourism", "museum"): "Museum", ("tourism", "zoo"): "Zoo", ("tourism", "theme_park"): "Theme park",
    ("tourism", "gallery"): "Gallery", ("tourism", "hotel"): "Hotel", ("leisure", "stadium"): "Stadium",
    ("leisure", "park"): "Park", ("leisure", "sports_centre"): "Sports centre",
    ("shop", "supermarket"): "Supermarket", ("shop", "mall"): "Shopping centre",
    ("shop", "department_store"): "Department store", ("historic", "castle"): "Castle",
    ("aeroway", "aerodrome"): "Airport",
}


def venue_kind(tags) -> str | None:
    for (key, value), label in VENUES.items():
        if tags.get(key) == value:
            return label
    return None


def search_key(text: str) -> str:
    """What a name is sorted and matched by: lower case, plain spaces, no
    punctuation ("St. Mary's Road" -> "st marys road")."""
    text = str(text or "").casefold().replace("'", "").replace("’", "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text)).strip()


def reach_km(kind: int, population=None) -> float:
    """How far a place reaches: by its kind, or by its population where the
    map gives one (London ~20 km, Leicester ~6 km, a market town ~3 km)."""
    try:
        people = float(str(population or "").replace(",", "").split()[0])
    except (ValueError, IndexError):
        people = 0.0
    return min(MAX_REACH_KM, max(REACH_KM[kind], math.sqrt(max(people, 0.0)) / 150.0))


def _cells(lat, lon):
    return (np.floor(np.asarray(lat, np.float64) / _CELL).astype(np.int64) * _ROW
            + np.floor((np.asarray(lon, np.float64) + 20) / _CELL).astype(np.int64))


class PlaceGrid:
    """The town a point is in: the place whose reach it is most inside."""

    def __init__(self, lat, lon, kind, names, reach=None) -> None:
        self.lat = np.asarray(lat, np.float32)
        self.lon = np.asarray(lon, np.float32)
        self.kind = np.asarray(kind, np.uint8)
        self.names = names
        self.reach = (np.asarray(reach, np.float32) if reach is not None
                      else np.asarray(REACH_KM, np.float32)[self.kind])
        keys = _cells(self.lat, self.lon)
        self._order = np.argsort(keys, kind="stable").astype(np.int32)
        self._keys = keys[self._order]

    def nearest(self, lat: float, lon: float, kinds=(0, 1, 2)) -> int:
        """Index of the place a point is in, or -1."""
        if not len(self._keys):
            return -1
        base_lat, base_lon = math.floor(lat / _CELL), math.floor((lon + 20) / _CELL)
        found = []
        for dy in (-1, 0, 1, 2, -2):
            row = (base_lat + dy) * _ROW
            # 0.1° of longitude is ~6.5 km: four cells each way covers the reach of London.
            lo = np.searchsorted(self._keys, row + base_lon - 4)
            hi = np.searchsorted(self._keys, row + base_lon + 4, side="right")
            found.append(self._order[lo:hi])
        idx = np.concatenate(found)
        if not len(idx):
            return -1
        idx = idx[np.isin(self.kind[idx], kinds)]
        if not len(idx):
            return -1
        dy = (self.lat[idx] - lat) * 110.57
        dx = (self.lon[idx] - lon) * 111.32 * math.cos(math.radians(lat))
        km = np.hypot(dx, dy)
        near = km <= FAR_KM
        if not near.any():
            return -1
        idx, km = idx[near], km[near]
        score = km / self.reach[idx]
        best = int(np.argmin(score))
        return int(idx[best]) if score[best] <= FAR_KM / 3 else -1

    def town_at(self, lat, lon) -> str | None:
        try:
            i = self.nearest(float(lat), float(lon))
        except (TypeError, ValueError):
            return None
        return self.names[i] if i >= 0 else None


class OsmPlaces:
    """The places and streets files of one road-graph folder."""

    def __init__(self, folder: Path | str) -> None:
        folder = Path(folder)
        self.places = PlaceGrid(np.fromfile(folder / "place_lat.f4", "<f4"), np.fromfile(folder / "place_lon.f4", "<f4"),
                                np.fromfile(folder / "place_kind.u1", "u1"),
                                json.loads((folder / "place_names.json").read_text(encoding="utf-8")),
                                np.fromfile(folder / "place_reach.f4", "<f4") if (folder / "place_reach.f4").exists() else None)
        self._offsets = np.fromfile(folder / "streets_off.i8", "<i8")
        handle = open(folder / "streets.txt", "rb")
        try:
            self._text = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) if self._offsets.size > 1 else b""
        finally:
            handle.close()
        self.count = max(0, len(self._offsets) - 1)
        # How big each town is (its reach, km): of many "Downing Street"s, London's first.
        self._town_size: dict[str, float] = {}
        for name, reach in zip(self.places.names, self.places.reach.tolist()):
            if reach > self._town_size.get(name, 0.0):
                self._town_size[name] = reach

    @staticmethod
    def present(folder: Path | str) -> bool:
        folder = Path(folder)
        return all((folder / f).exists() for f in ("place_lat.f4", "place_names.json", "streets.txt", "streets_off.i8"))

    def town_at(self, lat, lon) -> str | None:
        return self.places.town_at(lat, lon)

    # ---- streets and venues ---------------------------------------------------
    def _key_at(self, i: int) -> bytes:
        start = int(self._offsets[i])
        return self._text[start:self._text.find(b"\t", start)]

    def _row(self, i: int) -> dict:
        line = self._text[int(self._offsets[i]):int(self._offsets[i + 1])].decode("utf-8").rstrip("\n")
        _, name, town, kind, lat, lon = line.split("\t")
        return {"name": name, "town": town, "kind": kind, "lat": float(lat), "lon": float(lon)}

    def _first(self, prefix: bytes) -> int:
        lo, hi = 0, self.count
        while lo < hi:
            mid = (lo + hi) // 2
            if self._key_at(mid) < prefix:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def streets(self, query: str, limit: int = 5, scan: int = 4000) -> list[dict]:
        """Streets and venues whose name starts with what was typed.

        "castle street, hinckley" narrows to that town; "12 Castle Street"
        drops the house number (the street's own position is given)."""
        if not self.count:
            return []
        text, comma, town = str(query or "").partition(",")
        text = re.sub(r"^\s*\d+[a-z]?\s+", "", text, flags=re.I)
        key, town_key = search_key(text), search_key(town)
        if len(key) < 3:
            return []
        found = self._search(key, town_key, limit, scan)
        if not found and not comma:
            # "castle street hinckley": the last word or two may be the town.
            words = key.split(" ")
            for k in (1, 2):
                if len(words) > k and len(" ".join(words[:-k])) >= 3:
                    found = self._search(" ".join(words[:-k]), " ".join(words[-k:]), limit, scan)
                    if found:
                        break
        return found

    def _search(self, key: str, town_key: str, limit: int, scan: int) -> list[dict]:
        prefix = key.encode("utf-8")
        i = self._first(prefix)
        rows = []
        end = min(self.count, i + scan)
        while i < end and self._key_at(i).startswith(prefix):
            row = self._row(i)
            i += 1
            if town_key and not search_key(row["town"]).startswith(town_key):
                continue
            exact = search_key(row["name"]) == key
            # Whole-name matches first, then those in bigger places, venues before streets.
            row["_rank"] = (0 if exact else 1, -round(self._town_size.get(row["town"], 0.0), 1),
                            0 if row["kind"] else 1, len(row["name"]))
            rows.append(row)
        rows.sort(key=lambda r: r["_rank"])
        seen, out = set(), []
        for row in rows:
            label = (row["name"].casefold(), row["town"].casefold())
            if label in seen:
                continue
            seen.add(label)
            row.pop("_rank")
            out.append(row)
            if len(out) >= limit:
                break
        return out


def write_streets(rows, out: Path) -> int:
    """rows: (key, name, town, kind, lat, lon). Sorted by key bytes, written
    one per line with an offsets file. Returns the count."""
    lines = sorted({(k.encode("utf-8"), f"{k}\t{n}\t{t}\t{kind}\t{lat:.5f}\t{lon:.5f}\n".encode("utf-8"))
                    for k, n, t, kind, lat, lon in rows if k and "\t" not in n and "\n" not in n})
    offsets = np.zeros(len(lines) + 1, np.int64)
    with open(out / "streets.txt", "wb") as handle:
        pos = 0
        for i, (_, line) in enumerate(lines):
            handle.write(line)
            pos += len(line)
            offsets[i + 1] = pos
    offsets.astype("<i8").tofile(out / "streets_off.i8")
    return len(lines)
