"""Places suggested while a journey's From and To are typed.

The planner used to find a place only when Find was pressed, through the
map's own search (live vehicles, bus routes, then a geocoder): a second or
more for each end. Suggestions come from what answers quickly:

- railway stations, from memory;
- towns, villages and suburbs, from postcodes.io (OS Open Names);
- postcodes, full or partial, from postcodes.io;
- streets and addresses, from TomTom, only for text that looks like one and
  within a daily allowance (each keystroke is not worth a paid lookup).

Answers are kept for a day, so the same letters typed again cost nothing.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Callable
from urllib.parse import quote

import requests

FULL_POSTCODE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})$")
PART_POSTCODE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)(?:\s+\d[A-Z]{0,2})?$")
# "12 Castle Street", "Castle Street, Hinckley", "Mill Lane": worth a street lookup.
STREET_WORDS = re.compile(
    r"\b(street|st|road|rd|lane|ln|avenue|ave|close|drive|dr|way|crescent|grove|place|square|terrace|"
    r"gardens|court|hill|park|row|walk|mews|parade|green)\b", re.I)

SETTLEMENT_RANK = {"City": 16, "Town": 13, "Suburban Area": 7, "Village": 6, "Other Settlement": 3, "Hamlet": 2}
CACHE_SECONDS = 24 * 3600
CACHE_SIZE = 4000
TOMTOM_PER_DAY = 1500
LOOKUP_TIMEOUT = 2.0


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _score(name: str, query: str) -> int:
    """How well a name matches what was typed: whole name, start, a word's start."""
    name, query = name.casefold(), query.casefold()
    if name == query:
        return 100
    if name.startswith(query):
        return 60
    if re.search(rf"(?<![a-z0-9]){re.escape(query)}", name):
        return 40
    return 10


class PlaceSuggest:
    def __init__(self, stations: Callable[[], list[dict]], tomtom_api_key: str = "",
                 tomtom_base_url: str = "https://api.tomtom.com", session: requests.Session | None = None) -> None:
        self._stations = stations
        self._tomtom_key = (tomtom_api_key or "").strip()
        self._tomtom_url = (tomtom_base_url or "https://api.tomtom.com").rstrip("/")
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", "UKActivityRadar/1.0 place suggestions")
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, tuple[float, list[dict]]] = OrderedDict()
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="place-suggest")
        self._tomtom_day = ""
        self._tomtom_used = 0
        self.stats = {"asked": 0, "cached": 0, "postcodes_io": 0, "tomtom": 0, "errors": 0}

    # ---- the answer -----------------------------------------------------------
    def suggest(self, query: str, limit: int = 7) -> list[dict]:
        query = _norm(query)[:80]
        if len(query) < 2:
            return []
        key = query.casefold()
        with self._lock:
            self.stats["asked"] += 1
            hit = self._cache.get(key)
            if hit and hit[0] > time.time():
                self._cache.move_to_end(key)
                self.stats["cached"] += 1
                return hit[1][:limit]
        rows = self._gather(query)
        with self._lock:
            self._cache[key] = (time.time() + CACHE_SECONDS, rows)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return rows[:limit]

    def _gather(self, query: str) -> list[dict]:
        upper = query.upper()
        lookups: list[Callable[[], list[dict]]] = []
        full = FULL_POSTCODE.match(upper)
        part = None if full else PART_POSTCODE.match(upper)
        if full:
            lookups.append(lambda: self._postcode(f"{full.group(1)} {full.group(2)}"))
        elif part and re.search(r"\d", upper):
            lookups.append(lambda: self._postcodes_starting(upper, part.group(1)))
        else:
            lookups.append(lambda: self._towns(query))
            if len(query) >= 4 and (re.search(r"\d", query) or STREET_WORDS.search(query) or "," in query):
                lookups.append(lambda: self._streets(query))
        rows: list[dict] = [] if full or (part and re.search(r"\d", upper)) else self._station_rows(query)
        futures = [self._pool.submit(fn) for fn in lookups]
        done, _ = wait(futures, timeout=LOOKUP_TIMEOUT)
        for future in futures:
            if future in done and future.exception() is None:
                rows.extend(future.result() or [])
            else:
                with self._lock:
                    self.stats["errors"] += 1
        # A street lookup is the fallback, not the headline: when towns or
        # stations match, they come first.
        rows.sort(key=lambda row: -row.pop("_score", 0))
        seen, out = set(), []
        for row in rows:
            label = (row["name"].casefold(), round(row["lat"], 2), round(row["lon"], 2))
            if label in seen:
                continue
            seen.add(label)
            out.append(row)
        return out[:10]

    # ---- sources ---------------------------------------------------------------
    def _station_rows(self, query: str) -> list[dict]:
        needle = query.casefold().removesuffix(" station").strip()
        out = []
        for row in self._stations() or []:
            name, crs = str(row.get("name") or ""), str(row.get("crs") or "")
            if row.get("lat") is None or row.get("lon") is None or not name:
                continue
            exact_code = needle == crs.casefold()
            if not exact_code and not re.search(rf"(?<![a-z0-9]){re.escape(needle)}", name.casefold()):
                continue
            score = (90 if exact_code else _score(name, needle)) + 10
            out.append({"name": name, "detail": f"Station · {crs}" if crs else "Station", "kind": "station",
                        "crs": crs or None, "lat": float(row["lat"]), "lon": float(row["lon"]), "_score": score})
        out.sort(key=lambda r: -r["_score"])
        return out[:4]

    def _get(self, url: str, **params) -> dict | None:
        response = self._session.get(url, params=params or None, timeout=(1.0, LOOKUP_TIMEOUT))
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def _towns(self, query: str) -> list[dict]:
        payload = self._get("https://api.postcodes.io/places", q=query, limit=20)
        with self._lock:
            self.stats["postcodes_io"] += 1
        out = []
        for row in (payload or {}).get("result") or []:
            kind = str(row.get("local_type") or "")
            if kind not in SETTLEMENT_RANK or row.get("latitude") is None:
                continue
            name = str(row.get("name_1") or "").strip()
            area = row.get("county_unitary") or row.get("district_borough") or row.get("region") or ""
            out.append({"name": name, "detail": " · ".join(x for x in (kind.replace("Suburban Area", "Area"), area) if x),
                        "kind": "town", "lat": float(row["latitude"]), "lon": float(row["longitude"]),
                        "_score": _score(name, query) + SETTLEMENT_RANK[kind]})
        return out

    def _postcode(self, code: str) -> list[dict]:
        payload = self._get(f"https://api.postcodes.io/postcodes/{quote(code)}")
        with self._lock:
            self.stats["postcodes_io"] += 1
        row = (payload or {}).get("result") or {}
        if row.get("latitude") is None:
            return []
        return [self._postcode_row(row, 100)]

    def _postcodes_starting(self, text: str, outcode: str) -> list[dict]:
        out = []
        if text == outcode:            # "LE10": the district itself first
            payload = self._get(f"https://api.postcodes.io/outcodes/{quote(outcode)}")
            row = (payload or {}).get("result") or {}
            if row.get("latitude") is not None:
                towns = row.get("admin_district") or []
                # A district can span council areas (LE10: Blaby, Hinckley and Bosworth).
                town = " / ".join(towns[:2]) if isinstance(towns, list) else str(towns or "")
                out.append({"name": outcode, "detail": " · ".join(x for x in ("Postcode area", town) if x),
                            "kind": "postcode", "lat": float(row["latitude"]), "lon": float(row["longitude"]), "_score": 100})
        payload = self._get("https://api.postcodes.io/postcodes", q=text, limit=6)
        with self._lock:
            self.stats["postcodes_io"] += 1
        out.extend(self._postcode_row(row, 50) for row in (payload or {}).get("result") or [] if row.get("latitude") is not None)
        return out

    @staticmethod
    def _postcode_row(row: dict, score: int) -> dict:
        town = row.get("admin_district")
        street = row.get("parish") if row.get("parish") and "unparished" not in str(row.get("parish")).casefold() else None
        return {"name": row.get("postcode") or "", "detail": " · ".join(x for x in ("Postcode", street, town) if x),
                "kind": "postcode", "lat": float(row["latitude"]), "lon": float(row["longitude"]), "_score": score}

    def _tomtom_allowed(self) -> bool:
        if not self._tomtom_key:
            return False
        today = time.strftime("%Y-%m-%d")
        with self._lock:
            if today != self._tomtom_day:
                self._tomtom_day, self._tomtom_used = today, 0
            if self._tomtom_used >= TOMTOM_PER_DAY:
                return False
            self._tomtom_used += 1
            self.stats["tomtom"] += 1
        return True

    def _streets(self, query: str) -> list[dict]:
        if not self._tomtom_allowed():
            return []
        payload = self._get(f"{self._tomtom_url}/search/2/search/{quote(query, safe='')}.json", key=self._tomtom_key,
                            countrySet="GB", limit=5, typeahead="true", language="en-GB", idxSet="Str,Addr,PAD,POI")
        out = []
        for row in (payload or {}).get("results") or []:
            pos, address = row.get("position") or {}, row.get("address") or {}
            if pos.get("lat") is None:
                continue
            poi = (row.get("poi") or {}).get("name")
            street = " ".join(x for x in (address.get("streetNumber"), address.get("streetName")) if x)
            name = poi or street or address.get("freeformAddress") or query
            town = address.get("municipality") or address.get("localName") or ""
            out.append({"name": f"{name}, {town}" if town and town not in name else name,
                        "detail": " · ".join(x for x in ("Place" if poi else "Street", address.get("postalCode")) if x),
                        "kind": "street", "lat": float(pos["lat"]), "lon": float(pos["lon"]), "_score": 20})
        return out
