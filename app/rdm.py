"""Rail Data Marketplace experience-API client.

The marketplace gives each subscribed product a separate ``x-apikey``.  This
module deliberately keeps those keys in one server-only boundary, allow-lists
every upstream path, caches successful replies and can serve the last good
reply during a short provider outage.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
import threading
import time
from typing import Any, Mapping

import requests


@dataclass(frozen=True)
class Product:
    base_url: str
    api_key: str


class RailDataMarketplace:
    BASES = {
        "stations": "https://api1.raildata.org.uk/1010-nationalrail-knowledgebase-stations-feed-_json_---production5_0",
        "query": "https://api1.raildata.org.uk/1010-query-services-and-service-details1_0/LDBSVWS/api/20220120",
        "hsp": "https://api1.raildata.org.uk/1010-historical-service-performance-_hsp_1_1",
        "disruptions": "https://api1.raildata.org.uk/1010-disruptions-experience-api-11_1",
        "performance_reference": "https://api1.raildata.org.uk/1033-realtime-performance-data-experience-api---reference-datav4_0_1",
        "performance": "https://api1.raildata.org.uk/1033-realtime-performance-data-experience-api---performance-datav4_0",
        "reference": "https://api1.raildata.org.uk/1010-reference-data1_0/LDBSVWS/api/ref/20211101",
        "rail_replacement": "https://api1.raildata.org.uk/1018-rail-replacement-location-data-api2_0/v1/rail-replacement",
    }
    PATHS = {
        "stations": (r"/stations", r"/stations/[A-Z0-9]{3}", r"/stations/tocs/[A-Z0-9]{2,4}"),
        "query": (r"/QueryServices/[A-Z0-9]+/(?:\d{8}|\d{4}-\d{2}-\d{2})", r"/GetServiceDetailsByRID/[A-Za-z0-9_-]+"),
        "hsp": (r"/serviceDetails", r"/serviceMetrics"),
        "disruptions": (
            r"/stations/disruptions/incidents", r"/stations/disruptions/stationMessages",
            r"/tocs/[A-Z0-9]+/serviceIndicators", r"/tocs/serviceIndicators",
            r"/disruptions/incidents/[^/]+", r"/disruptions/incidents/search",
            r"/bulletins/search", r"/bulletins/getLatest",
        ),
        "performance_reference": (
            r"/referenceData/rag", r"/referenceData/rag/[^/]+", r"/referenceData/stanox",
            r"/referenceData/operator", r"/referenceData/stanoxGroup",
            r"/referenceData/stanoxGroup/[^/]+/listMembers", r"/referenceData/route",
        ),
        "performance": (
            r"/performanceData/[^/]+", r"/performanceData/[^/]+/sector/[^/]+",
            r"/performanceData/[^/]+/toc/[^/]+", r"/performanceData/[^/]+/serviceGroup/[^/]+",
            r"/performanceData/RTOTM/route", r"/performanceData/RTOTM/route/[^/]+",
            r"/performanceData/RTOTM/toc/[^/]+/stanox",
            r"/performanceData/RTOTM/stanoxGroup/[^/]+",
        ),
        "reference": (
            r"/GetLoadingCategoryData/[^/]+", r"/GetTOCList/[^/]+", r"/GetStationList/[^/]+",
            r"/GetReasonCodeList/[^/]+", r"/GetReasonCode/[^/]+", r"/GetSourceInstanceNames/[^/]+",
        ),
        "rail_replacement": (r"/stops/download", r"/last-updated"),
    }

    REST_SECONDS = 20.0     # after no answer, before that product is asked again
    CACHE_ENTRIES = 1000

    def __init__(self, settings, *, session: requests.Session | None = None) -> None:
        self.timeout = float(settings.rdm_timeout_seconds)
        self.products = {}
        for name, base in self.BASES.items():
            attribute = "raildata_replacement_api_key" if name == "rail_replacement" else f"rdm_{name}_api_key"
            self.products[name] = Product(base, str(getattr(settings, attribute, "") or "").strip())
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": "UK-Activity-Radar/1.5 (+https://activityradar.uk)"})
        # Replies as JSON text: a fifth of the memory of the parsed objects, and
        # each caller parses a copy of its own. (asked at, kept until, text)
        self._cache: dict[tuple, tuple[float, float, str]] = {}
        self._resting: dict[str, float] = {}   # product: not asked again before
        self._lock = threading.Lock()

    def status(self) -> dict[str, bool]:
        return {name: bool(product.api_key) for name, product in self.products.items()}

    def _path_allowed(self, product: str, path: str) -> bool:
        return bool(path.startswith("/") and any(re.fullmatch(pattern, path) for pattern in self.PATHS.get(product, ())))

    @staticmethod
    def _cache_key(product: str, path: str, params: Mapping[str, Any] | None) -> tuple:
        cleaned = tuple(sorted((str(k), str(v)) for k, v in (params or {}).items()))
        return product, path, cleaned

    def get(
        self, product: str, path: str, *, params: Mapping[str, Any] | None = None,
        ttl: int = 60, stale_ttl: int = 900,
    ) -> Any:
        """GET one allow-listed product operation."""
        asked = dict(params or {})
        return self._ask("get", product, path, {"params": asked}, asked, ttl, stale_ttl)

    def post(
        self, product: str, path: str, payload: Mapping[str, Any], *,
        ttl: int = 60, stale_ttl: int = 900,
    ) -> Any:
        """POST to one allow-listed product operation without exposing its key."""
        body = dict(payload or {})
        return self._ask("post", product, path, {"json": body}, {"body": repr(sorted(body.items()))}, ttl, stale_ttl)

    def _ask(self, method: str, product: str, path: str, sent: dict, asked: Mapping[str, Any], ttl: int, stale_ttl: int) -> Any:
        definition = self.products.get(product)
        if definition is None or not self._path_allowed(product, path):
            raise ValueError("Unsupported Rail Data Marketplace operation")
        if not definition.api_key:
            raise RuntimeError(f"Rail Data Marketplace {product} subscription is not configured")
        key = self._cache_key(product, path, asked)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            resting = now < self._resting.get(product, 0.0)
        if cached and now - cached[0] <= ttl:
            return json.loads(cached[2])
        try:
            if resting:
                raise requests.ConnectionError(f"Rail Data Marketplace {product} did not answer a moment ago")
            response = getattr(self.session, method)(
                definition.base_url + path, **sent,
                headers={"x-apikey": definition.api_key, "Accept": "application/json"},
                timeout=(min(4.0, self.timeout), self.timeout),
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as error:
            if not resting and isinstance(error, (requests.ConnectionError, requests.Timeout)):
                # Every page asked again and waited up to 12 s, four times over.
                self._resting[product] = time.monotonic() + self.REST_SECONDS
            if cached and now - cached[0] <= stale_ttl:
                return json.loads(cached[2])
            raise
        with self._lock:
            self._cache.pop(key, None)
            if len(self._cache) >= self.CACHE_ENTRIES:
                self._cache = {k: row for k, row in self._cache.items() if row[1] > now}
                for oldest in list(self._cache)[:max(0, len(self._cache) - self.CACHE_ENTRIES * 3 // 4)]:
                    del self._cache[oldest]
            self._cache[key] = (now, now + stale_ttl, json.dumps(payload, separators=(",", ":")))
        return payload

    def query_services(self, service_id: str, service_date: str) -> Any:
        identifier = str(service_id or "").strip().upper()
        day = str(service_date or "").strip()
        if not re.fullmatch(r"[A-Z0-9]+", identifier) or not re.fullmatch(r"(?:\d{8}|\d{4}-\d{2}-\d{2})", day):
            raise ValueError("Invalid service identifier or date")
        return self.get("query", f"/QueryServices/{identifier}/{day}", ttl=60, stale_ttl=600)

    def service_by_rid(self, rid: str) -> Any:
        identifier = str(rid or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", identifier):
            raise ValueError("Invalid RID")
        return self.get("query", f"/GetServiceDetailsByRID/{identifier}", ttl=60, stale_ttl=600)

    def historical_service(self, payload: Mapping[str, Any], *, metrics: bool = False) -> Any:
        if not isinstance(payload, Mapping) or not payload or len(payload) > 30:
            raise ValueError("Historical service request must be a non-empty object")
        return self.post("hsp", "/serviceMetrics" if metrics else "/serviceDetails", payload,
                         ttl=300, stale_ttl=3600)

    def performance_reference(self, dataset: str) -> Any:
        paths = {
            "rag": "/referenceData/rag",
            "stanox": "/referenceData/stanox",
            "operators": "/referenceData/operator",
            "stanox-groups": "/referenceData/stanoxGroup",
            "routes": "/referenceData/route",
        }
        path = paths.get(str(dataset or "").strip().lower())
        if not path:
            raise ValueError("Unknown performance reference dataset")
        return self.get("performance_reference", path, ttl=86400, stale_ttl=604800)

    def station(self, crs: str) -> Any:
        code = str(crs or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{3}", code):
            raise ValueError("Invalid station CRS")
        return self.get("stations", f"/stations/{code}", ttl=3600, stale_ttl=86400)

    def service_indicators(self) -> Any:
        """Each train company's status from National Rail ("Good service", or what is wrong)."""
        return self.get("disruptions", "/tocs/serviceIndicators", ttl=120, stale_ttl=1800)

    def incident(self, incident_id: str) -> Any:
        code = str(incident_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{8,64}", code):
            raise ValueError("Invalid incident id")
        return self.get("disruptions", f"/disruptions/incidents/{code}", ttl=600, stale_ttl=3600)

    def station_disruptions(self, crs: str) -> dict[str, Any]:
        code = str(crs or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{3}", code):
            raise ValueError("Invalid station CRS")
        # The experience API filters the national response by CRS query. Keep
        # the unfiltered feed away from browsers and cache this short-lived view.
        incidents = self.get(
            "disruptions", "/stations/disruptions/incidents",
            params={"crsCode": code}, ttl=45, stale_ttl=600,
        )
        # Station messages are a second, optional call: a refusal there must
        # not hide the incidents.
        try:
            messages = self.get(
                "disruptions", "/stations/disruptions/stationMessages",
                params={"crsCode": code}, ttl=45, stale_ttl=600,
            )
        except requests.RequestException:
            messages = None
        return {"incidents": incidents, "station_messages": messages}
