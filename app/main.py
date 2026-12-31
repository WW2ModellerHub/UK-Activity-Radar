from __future__ import annotations

import asyncio
import functools
import gc
from collections import OrderedDict, deque
import hashlib
import hmac
import json
import math
import os
import tempfile
import re
import shutil
import threading
import sqlite3
import time
import zlib

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait as wait_for_all
from typing import Any

import anyio
import anyio.to_thread
import requests
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlsplit
from html import escape as html_escape

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.gzip import GZipMiddleware

from .db import connect
from . import memory as _memory

# Before any worker thread exists: one malloc arena per busy thread made
# resident memory balloon towards the 2 GB limit (see app/memory.py).
_memory.limit_malloc_arenas(2)
_memory.fix_mmap_threshold()

from .collectors.demo import run_demo
from .collectors.bods import BODSCollector
from .collectors.bods_sx import BODSSXCollector
from .collectors.environment_agency import EnvironmentAgencyFloodCollector
from .collectors.aisstream import AISStreamCollector
from .collectors.rnli import RNLILaunchCollector
from .collectors.adsb_lol import ADSBLolSARCollector
from .collectors.london_fire import LondonFireCollector
from .collectors.met_office import MetOfficeWarningCollector
from .collectors.national_highways import (
    NationalHighwaysCollector, NationalHighwaysFeaturesCollector,
    NationalHighwaysSpeedCollector, NationalHighwaysVMSCollector,
)
from .collectors.network_rail import TrustCollector
from .collectors.td import TDCollector
from .collectors.vstp import VSTPCollector
from .collectors.stomp_client import MultiplexStompFeed
from .collectors.live_world import (
    BGSEarthquakeCollector, EALevelsCollector, WaveNetCollector, CarbonIntensityCollector,
    UKAirCollector, TfLLiveCollector, GBFSCollector, SpaceWeatherCollector, ISSCollector,
    PowerOutageCollector, GritterCollector,
)
from .config import settings
from .error_safety import public_error, same_origin_websocket
from .network_environment import blocked_proxy_variables
from .models import SourceStatus, Vehicle
from .engagement import build_today_payload, safe_share_payload
from .chat_announce import Announcer, ChatPoster
from .youtube_live import YouTubeLive
from .commute_alerts import (
    MAX_PLACE_ROAD_ALERTS_PER_DAY, CommuteAlertStore, alert_for_activity, journey_alerts, road_key_prefix, journey_due, leave_alert,
    normalise_saved_trains, saved_train_alerts, specials_morning_alert, spotter_alert,
    saved_train_status, within_alert_hours,
)
from .coverage import coverage_for_event
from .media import WikimediaLookup
from .planespotters import PlanespottersPhotoLookup
from .search import ActivitySearch
from .product import ProductAnalytics, product_plans
from .smart_places import SmartPlacesService
from .cameras import TrafficCameraService
from .discoveries import (
    DiscoveryClaimError,
    catalogue_payload,
    claim_activity,
    missions_payload,
)
from .reference_data import sync_public_geography, sync_reference_data
from .train_reference import UKTrainReference
from .schedule_store import ScheduleStore, sync_schedule_data
from .request_budget import FixedWindowBudget
from .rail_snapshot import RailPositionSnapshot
from .rail_lines import RailLineLayer
from .camera_check import CameraLooks
from .flight_routes import FlightRouteLookup, facing, track_of
from .kept_pages import KeptPages
from .rail_sections import delay_hotspots, line_at
from .rdm import RailDataMarketplace
from .billing import (
    PLUS_FEATURES,
    AccessContext,
    BillingAuthenticationError,
    BillingConfiguration,
    BillingError,
    BillingPaymentPending,
    BillingStore,
    BillingWebhookError,
    billing_configuration_errors,
    StripeBillingService,
)
from .street_manager_open_data import (
    StreetManagerMessageError,
    StreetManagerSnapshotStore,
    verify_and_parse_sns_envelope,
)
from .state import _estimated_train_position, one_per_train, state

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "app" / "static"
LEGAL_DIR = BASE_DIR / "app" / "legal"
DATA_DIR = Path(os.getenv("RADAR_DATA_DIR", str(BASE_DIR / "data"))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATION_FILE = DATA_DIR / "stations.json"
SMART_FILE = DATA_DIR / "smart.json"
SCHEDULE_DB = DATA_DIR / "schedule.sqlite"
PRODUCT_DB = DATA_DIR / "product.sqlite"
STREET_MANAGER_DB = DATA_DIR / "street_manager.sqlite"
BILLING_DB = DATA_DIR / "billing.sqlite"
ALERTS_DB = DATA_DIR / "commute_alerts.sqlite"


def _provision_push_keys() -> None:
    """Give the hosted site its own Web Push keys when none were supplied.

    Only when alerts are switched on and the site is served over HTTPS; the
    key pair lives on the data disk (see ``push_keys``).
    """
    if not settings.push_alerts_enabled or not settings.public_base_url.startswith("https://"):
        return
    if not (settings.vapid_subject.startswith("mailto:") or settings.vapid_subject.startswith("https://")):
        object.__setattr__(settings, "vapid_subject", settings.public_base_url)
    if settings.vapid_public_key and settings.vapid_private_key:
        return
    try:
        from .push_keys import ensure
        public, private = ensure(DATA_DIR)
    except Exception:
        return
    object.__setattr__(settings, "vapid_public_key", public)
    object.__setattr__(settings, "vapid_private_key", private)


_provision_push_keys()
RAIL_POSITION_SNAPSHOT = DATA_DIR / "rail_positions.json"
UK_TRAIN_DATASET = BASE_DIR / "app" / "vendor" / "uk_train_dataset" / "trains.csv"
APP_VERSION = "1.5.0"
ACCESS_COOKIE = "__Host-radar_access"
CHECKOUT_COOKIE = "__Host-radar_checkout"
PREVIEW_COOKIE = "__Host-radar_preview"

schedules = ScheduleStore(SCHEDULE_DB)
rdm = RailDataMarketplace(settings)
train_reference = UKTrainReference(UK_TRAIN_DATASET)
trust_collector: TrustCollector | None = None
td_collector: TDCollector | None = None
vstp_collector: VSTPCollector | None = None
rail_feed_hub: MultiplexStompFeed | None = None
darwin_collector = None
allocation_collector = None
bods_collector: BODSCollector | None = None
bods_sx_collector: BODSSXCollector | None = None
roads_collector: NationalHighwaysCollector | None = None
vms_collector: NationalHighwaysVMSCollector | None = None
speed_collector: NationalHighwaysSpeedCollector | None = None
features_collector: NationalHighwaysFeaturesCollector | None = None
floods_collector: EnvironmentAgencyFloodCollector | None = None
ais_collector: AISStreamCollector | None = None
rnli_collector: RNLILaunchCollector | None = None
adsb_sar_collector: ADSBLolSARCollector | None = None
london_fire_collector: LondonFireCollector | None = None
met_office_collector: MetOfficeWarningCollector | None = None
smart_places: SmartPlacesService | None = None
from .rail_planner import RailPlanner, WALK_KM_PER_MINUTE  # noqa: E402
from . import bus_interest as _bus_interest
rail_planner = RailPlanner(schedules, state, cache_dir=DATA_DIR / "rail_days")
from .rail_fares import RailFares  # noqa: E402
from .popular_routes import PopularRoutes  # noqa: E402
popular_routes = PopularRoutes(DATA_DIR / "popular_routes.json")
from .timetable_change import SnapshotStore  # noqa: E402
timetable_snapshots = SnapshotStore(DATA_DIR / "timetable_snapshots")


def _fares_archive() -> Path:
    """The newest supplied fares distribution (sources/rail_fares/RJFAF*.zip).

    Not under data/: on Render the persistent disk is mounted over data/ and
    hides anything committed there.
    """
    found = sorted((BASE_DIR / "sources" / "rail_fares").glob("RJFAF*.zip"))
    return found[-1] if found else BASE_DIR / "sources" / "rail_fares" / "RJFAF.zip"


rail_fares = RailFares(_fares_archive(), DATA_DIR / "rail_fares.sqlite")
bus_towns_service = None      # set at start-up: the town of a bus stop
# Driving routes: our own router on OpenStreetMap roads (the graph is built
# weekly on GitHub Actions and downloaded at start-up, see road_router.py).
from .road_router import RoadRouter
ROAD_GRAPH_DIR = Path(os.getenv("ROAD_GRAPH_DIR", str(Path(tempfile.gettempdir()) / "activity-radar-road-graph")))
road_journey_planner = RoadRouter(ROAD_GRAPH_DIR, download=False)
street_manager_store: StreetManagerSnapshotStore | None = None
billing_store: BillingStore | None = None
billing_service: StripeBillingService | None = None
commute_alert_store: CommuteAlertStore | None = None
rail_position_snapshot = RailPositionSnapshot(RAIL_POSITION_SNAPSHOT)
# Where rail replacement buses stop at each station (Rail Data Marketplace).
from .rail_replacement import RailReplacementStops
rail_replacement = RailReplacementStops(DATA_DIR, settings.raildata_replacement_api_key)
rail_line_layer = RailLineLayer(Path(__file__).parent / "assets" / "rail_track_geometry.geojson")
world_collectors: list = []
media_lookup = WikimediaLookup(settings.wikimedia_api_url, enabled=settings.wikimedia_enabled)
planespotters_photos = PlanespottersPhotoLookup()
# Streets, venues and towns from our OpenStreetMap index, which arrives with the road graph.
activity_search = ActivitySearch(state, settings.nominatim_url, enabled=settings.nominatim_enabled,
                                 places=lambda: road_journey_planner.places)
product_analytics = ProductAnalytics(PRODUCT_DB, enabled=settings.product_analytics_enabled)
traffic_cameras = TrafficCameraService(settings.tfl_api_base, settings.tfl_app_key)
# Each camera the TV is about to show has its picture looked at first: TfL's
# are often smeared, a grey "in use" card, or a lens covered in raindrops.
tv_camera_looks = CameraLooks()
viewer_counts: dict[str, int] = {}
viewer_lock = asyncio.Lock()
tile_request_budget = FixedWindowBudget(
    per_client=settings.public_tile_requests_per_minute,
    global_limit=settings.public_tile_global_per_minute,
)
lookup_request_budget = FixedWindowBudget(
    per_client=settings.public_lookup_requests_per_minute,
    global_limit=settings.public_lookup_global_per_minute,
)

# Places suggested while From and To are typed: a request every few letters.
suggest_request_budget = FixedWindowBudget(per_client=150, global_limit=1500)

# Typing a Radar+ device code: few tries, so codes cannot be guessed.
device_code_budget = FixedWindowBudget(per_client=10, global_limit=120)

billing_configuration = BillingConfiguration(
    enabled=settings.billing_enabled,
    public_base_url=settings.public_base_url,
    stripe_secret_key=settings.stripe_secret_key,
    stripe_webhook_secret=settings.stripe_webhook_secret,
    stripe_plus_price_id=settings.stripe_plus_price_id,
    stripe_plus_yearly_price_id=settings.stripe_plus_yearly_price_id,
    trial_days=settings.radar_plus_trial_days,
    token_pepper=settings.billing_token_pepper,
    cookie_secure=settings.billing_cookie_secure,
)


class ProductEventIn(BaseModel):
    session_id: str
    event_name: str
    feature: str = ""


class DiscoveryClaimIn(BaseModel):
    activity_id: str


class RadarPlusPreviewIn(BaseModel):
    code: str


class JourneyPlanIn(BaseModel):
    origin_name: str = ""
    destination_name: str = ""
    origin_lat: float | None = None
    origin_lon: float | None = None
    destination_lat: float | None = None
    destination_lon: float | None = None
    mode: str = "car"
    arrive_by: bool = False
    wheelchair: bool = False
    depart_at: str | None = None      # ISO time; now when missing
    railcard: str | None = None       # a railcard code (rail_fares.RAILCARDS) or "CHILD": fares with it too
    # The journeys straight away, and live notices and fares from
    # /api/journeys/extras/{token} once they are found.
    extras_later: bool = False


class CommuteAlertIn(BaseModel):
    device_token: str
    subscription: dict
    preferences: dict


class CommuteAlertRemoveIn(BaseModel):
    device_token: str


ROUTE_ISSUE_KM = 0.15        # on the road the route uses, not a nearby one
_DIRECTION_BEARINGS = {"north": 0, "east": 90, "south": 180, "west": 270}


def _route_nearest(lat: float, lon: float, points: list[tuple[float, float]]) -> tuple[float, float, float]:
    """(distance km, bearing of the route there, share of the way along) for the nearest route segment."""
    lon_scale = 111.32 * math.cos(math.radians(lat))
    best = (float("inf"), 0.0, 0.0)
    walked, lengths = 0.0, []
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        lengths.append(math.hypot((lon2 - lon1) * lon_scale, (lat2 - lat1) * 111.32))
    total = sum(lengths) or 1.0
    for (lat1, lon1), (lat2, lon2), length in zip(points, points[1:], lengths):
        ax, ay = (lon1 - lon) * lon_scale, (lat1 - lat) * 111.32
        bx, by = (lon2 - lon) * lon_scale, (lat2 - lat) * 111.32
        dx, dy = bx - ax, by - ay
        denominator = dx * dx + dy * dy
        progress = 0.0 if denominator == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / denominator))
        distance = math.hypot(ax + progress * dx, ay + progress * dy)
        if distance < best[0]:
            best = (distance, (math.degrees(math.atan2(dx, dy)) + 360) % 360, (walked + length * progress) / total)
        walked += length
    return best


def _event_bearing(event) -> float | None:
    """The way a closure applies ("northbound"), or None when it is both ways or not said."""
    text = " ".join(str(v or "") for v in (getattr(event, "direction", None), event.name)).casefold()
    if "both" in text:
        return None
    found = [bearing for word, bearing in _DIRECTION_BEARINGS.items() if f"{word}bound" in text]
    return found[0] if len(found) == 1 else None


def _road_closures() -> list[dict]:
    """Roads shut now (closures and crashes that close the road), for the
    driving router to go round: where, which road, which way."""
    from .road_impact import describe
    now = datetime.now(timezone.utc)
    shut = []
    for event in state.all_events():
        if event.type not in {"road", "incident"} or not event.road:
            continue
        try:
            plain = describe(event, now)
        except Exception:
            continue
        if plain["active"] and plain["what"] == "Road closed":
            details = event.details or {}
            shut.append({"lat": event.lat, "lon": event.lon, "road": event.road,
                         "direction": details.get("direction") or event.direction})
    return shut


def _add_live_route_issues(result: dict, depart_at: datetime | None = None) -> dict:
    """Road events on each returned route: on its road (within 150 m), in its
    direction of travel, and in force when the driver gets there."""
    itineraries = result.get("itineraries") if isinstance(result, dict) else None
    if not isinstance(itineraries, list):
        return result
    for itinerary in itineraries:
        geometry = itinerary.get("geometry") if isinstance(itinerary, dict) else None
        if not isinstance(geometry, list) or len(geometry) < 2:
            continue
        try:
            points = [(float(row["lat"]), float(row["lon"])) for row in geometry]
        except (KeyError, TypeError, ValueError):
            continue
        lats, lons = [p[0] for p in points], [p[1] for p in points]
        candidates = state.all_events(bbox=(min(lons) - 0.06, min(lats) - 0.04, max(lons) + 0.06, max(lats) + 0.04))
        issues = []
        leave = depart_at or datetime.now(timezone.utc)
        try:
            minutes = float(itinerary.get("duration_minutes") or 0) or float(itinerary.get("duration_seconds") or 0) / 60
        except (TypeError, ValueError):
            minutes = 0.0
        for event in candidates:
            if event.type not in {"road", "incident"}:
                continue
            distance, route_bearing, share = _route_nearest(event.lat, event.lon, points)
            if distance > ROUTE_ISSUE_KM:
                continue
            closed_way = _event_bearing(event)
            if closed_way is not None and min(abs(closed_way - route_bearing), 360 - abs(closed_way - route_bearing)) > 75:
                continue      # the other carriageway
            arrive_there = leave + timedelta(minutes=minutes * share)
            start, end = getattr(event, "start_time", None), getattr(event, "end_time", None)
            if (start and start.tzinfo and arrive_there < start - timedelta(minutes=15)) or (end and end.tzinfo and arrive_there > end):
                continue      # not in force when the driver gets there
            issues.append({
                "id": event.id, "name": event.name, "type": event.type, "category": event.category,
                "road": event.road, "reason": event.reason, "status": event.status,
                "distance_km": round(distance, 1), "lat": event.lat, "lon": event.lon,
                "source": event.source, "last_updated": event.last_updated.isoformat(),
            })
        issues.sort(key=lambda row: (row["distance_km"], row["name"]))
        itinerary["route_issues"] = issues[:8]
    return result


_SOURCE_TTLS = {
    "network_rail": 150, "td": 150, "vstp": 900, "bods": 180, "bods_timetable": 86400, "bods_sx": 300,
    "national_highways": 300, "street_manager": 86400, "ea_floods": 1200, "aisstream": 150, "rnli": 1800,
    "adsb_sar": 420, "london_fire": 1800, "met_office": 10800,
    "bgs_earthquakes": 900, "ea_levels": 2400, "wavenet": 5400, "carbon_intensity": 5400,
    "uk_air": 10800, "tfl_live": 600, "gbfs": 1200, "space_weather": 1200, "iss": 120,
    "power_outages": 3600, "gritters": 600, "smart_places": 86400,
}


def _source_payload(status: SourceStatus) -> dict:
    row = status.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    age = None
    if status.last_message_at is not None:
        stamp = status.last_message_at
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = max(0, int((now - stamp).total_seconds()))
    ttl = _SOURCE_TTLS.get(status.name)
    stale = bool(ttl and age is not None and age > ttl and status.connected and status.mode == "live")
    if not status.enabled or status.mode == "off": health = "off"
    elif status.mode == "setup": health = "setup"
    elif status.mode == "error": health = "error"
    elif stale: health = "stale"
    elif status.connected and status.mode == "live": health = "live"
    elif status.connected: health = "ready"
    elif status.mode in {"sync", "connecting", "waiting"}: health = "sync"
    else: health = "offline"
    row.update({"health": health, "age_seconds": age, "expected_fresh_seconds": ttl, "stale": stale})
    return row


def _readiness_payload() -> dict:
    sources = [_source_payload(s) for s in state.sources()]
    core = [s for s in sources if s["name"] not in {"schedule", "rail_reference", "demo"} and s["enabled"]]
    counts = {key: sum(s["health"] == key for s in core) for key in ["live", "ready", "sync", "stale", "error", "setup", "offline"]}
    if counts["error"] or counts["stale"] or counts["offline"]: overall = "degraded"
    elif counts["setup"] and not (counts["live"] or counts["ready"]): overall = "setup"
    elif counts["live"] or counts["ready"]: overall = "healthy"
    else: overall = "starting"
    storage = _storage_payload()
    bad_core_health = {"error", "stale", "offline", "setup"}
    launch_checks = {
        "commercial_profile": bool(settings.public_deployment and settings.commercial_mode),
        "base_map": bool(settings.mapbox_public_token),
        "network_rail": (not settings.network_rail_enabled_flag) or settings.credentials_present,
        "bods": (not settings.bods_enabled) or bool(settings.bods_api_key),
        "national_highways": (not settings.national_highways_enabled) or bool(settings.national_highways_api_key),
        "billing_safe": (not settings.billing_enabled) or not billing_configuration_errors(billing_configuration),
        "seller_details": (not settings.billing_enabled) or settings.seller_details_ready,
        "push_alerts_safe": (not settings.push_alerts_enabled) or settings.push_alerts_ready,
        "storage_headroom": storage["healthy"],
        "core_feeds_healthy": not any(source["health"] in bad_core_health for source in core),
    }
    launch_blockers = [name for name, passed in launch_checks.items() if not passed]
    launch = {
        "ready": not launch_blockers,
        "checks": launch_checks,
        "blockers": launch_blockers,
        "note": "Credential values are never returned by this endpoint.",
    }
    return {
        "overall": overall,
        "counts": counts,
        "sources": sources,
        "launch": launch,
        "operations": {
            "storage": storage,
            "request_budgets": {
                "tiles": tile_request_budget.status(),
                "lookups": lookup_request_budget.status(),
            },
        },
        "version": APP_VERSION,
    }


def _storage_payload() -> dict:
    try:
        usage = shutil.disk_usage(DATA_DIR)
        total_mb = round(usage.total / 1024 / 1024)
        free_mb = round(usage.free / 1024 / 1024)
        used_percent = round((usage.used / usage.total) * 100, 1) if usage.total else 100.0
        return {
            "healthy": free_mb >= settings.min_free_disk_mb,
            "free_mb": free_mb,
            "total_mb": total_mb,
            "used_percent": used_percent,
            "minimum_free_mb": settings.min_free_disk_mb,
        }
    except OSError:
        return {
            "healthy": False,
            "free_mb": None,
            "total_mb": None,
            "used_percent": None,
            "minimum_free_mb": settings.min_free_disk_mb,
        }


def _mapped_location_count() -> int:
    try:
        raw = json.loads(STATION_FILE.read_text(encoding="utf-8"))
        return len(raw) if isinstance(raw, dict) else 0
    except Exception:
        return 0


def _file_mb(path: Path) -> float:
    try:
        return round(path.stat().st_size / 1024 / 1024, 1)
    except OSError:
        return 0.0


def _reload_collectors() -> None:
    if trust_collector:
        trust_collector.reload_references()
    if td_collector:
        td_collector.reload_references()


async def _sync_schedule() -> None:
    state.set_source(SourceStatus(
        name="schedule", enabled=True, connected=False, mode="sync",
        message="Starting Network Rail full SCHEDULE bootstrap…",
    ))

    def progress(stage: str, info: dict) -> None:
        if stage == "download-start":
            msg = f"SCHEDULE: authenticating and downloading from {info.get('host', 'Network Rail')}…"
        elif stage == "download":
            got = float(info.get("bytes", 0)) / 1024 / 1024
            expected = float(info.get("expected", 0)) / 1024 / 1024
            msg = f"SCHEDULE: downloading • {got:.1f} MB" + (f" / {expected:.1f} MB" if expected else "")
        elif stage == "download-complete":
            got = float(info.get("bytes", 0)) / 1024 / 1024
            msg = f"SCHEDULE: download complete • {got:.1f} MB • preparing station references…"
        elif stage == "download-reuse":
            got = float(info.get("bytes", 0)) / 1024 / 1024
            msg = f"SCHEDULE: reusing completed download • {got:.1f} MB • indexing now…"
        elif stage == "naptan":
            msg = "SCHEDULE: loading station reference data…"
        elif stage == "index-start":
            msg = "SCHEDULE: indexing timetable records into SQLite…"
        elif stage == "index":
            msg = f"SCHEDULE: indexing • {int(info.get('lines', 0)):,} records read • {int(info.get('schedules', 0)):,} schedules"
        elif stage == "cached":
            msg = f"SCHEDULE cache ready • {int(info.get('schedules', 0)):,} schedules"
        else:
            msg = f"SCHEDULE: {stage}"
        state.set_source(SourceStatus(name="schedule", enabled=True, connected=False, mode="sync", message=msg))

    try:
        result = await asyncio.to_thread(
            sync_schedule_data,
            settings.network_rail_username,
            settings.network_rail_password,
            DATA_DIR,
            force=settings.refresh_schedule,
            progress=progress,
        )
        _reload_collectors()
        cached = bool(result.get("cached"))
        count = int(result.get("schedules", schedules.count()) or 0)
        geocoded = result.get("geocoded_stanox")
        suffix = f" • {int(geocoded):,} station STANOX geocoded" if geocoded is not None else ""
        state.set_source(SourceStatus(
            name="schedule", enabled=True, connected=True, mode="ready",
            message=f"SCHEDULE {'cache' if cached else 'download'} ready • {count:,} schedules{suffix}",
        ))
    except Exception as exc:
        state.set_source(SourceStatus(
            name="schedule", enabled=True, connected=False, mode="error",
            message=f"SCHEDULE unavailable: {type(exc).__name__}: {exc}",
        ))


async def _sync_reference() -> None:
    state.set_source(SourceStatus(
        name="rail_reference", enabled=True, connected=False, mode="sync",
        message="Loading broad STANOX geography first…",
    ))
    try:
        # Critical v0.4.1 change: get a broad STANOX map into memory *before*
        # waiting for slower CORPUS/SMART/NaPTAN work. This lets buffered TRUST
        # movements appear on the map as soon as geography is available.
        geo = await asyncio.to_thread(
            sync_public_geography, DATA_DIR, force=settings.refresh_reference_data
        )
        _reload_collectors()
        state.set_source(SourceStatus(
            name="rail_reference", enabled=True, connected=True, mode="sync",
            message=f"Rail geography ready • {geo['stanox']:,} STANOX coordinates. Finishing CORPUS, SMART and NaPTAN…",
        ))

        result = await asyncio.to_thread(
            sync_reference_data,
            settings.network_rail_username,
            settings.network_rail_password,
            DATA_DIR,
            force=settings.refresh_reference_data,
        )
        _reload_collectors()
        rail_geo = str(result.get("rail_geo") or "not attempted")
        corpus = str(result.get("corpus") or "not attempted")
        smart = str(result.get("smart") or "not attempted")
        naptan = str(result.get("naptan") or "not attempted")
        okay = any("ready" in x for x in (rail_geo, corpus, smart, naptan))
        state.set_source(SourceStatus(
            name="rail_reference", enabled=True, connected=okay, mode="ready" if okay else "error",
            message=f"Geography {rail_geo} • CORPUS {corpus} • SMART {smart} • NaPTAN {naptan}",
        ))
    except Exception as exc:
        state.set_source(SourceStatus(
            name="rail_reference", enabled=True, connected=False, mode="error",
            message=f"Reference sync failed: {type(exc).__name__}: {exc}",
        ))


def _keep_day_indexes() -> None:
    """Move the timetable's per-day indexes on to the new day.

    Which trains run each day is held from yesterday to the day after
    tomorrow, so a new day is there before it starts; the daily sync does not
    do it, as it stops at a timetable it finds fresh."""
    for ensure in (schedules.ensure_running_days, schedules.ensure_replacement_index):
        try:
            ensure()
        except Exception:
            pass


async def _schedule_sync_loop() -> None:
    """Keep the daily schedule cache fresh without relying on service restarts."""
    while True:
        await _sync_schedule()
        # Six hours between timetable checks; the day indexes every ten
        # minutes, so they roll over soon after midnight.
        for _ in range(36):
            await asyncio.to_thread(_keep_day_indexes)
            await asyncio.sleep(600)


async def _reference_sync_loop() -> None:
    """Recheck slower-changing rail reference data once per day."""
    while True:
        await _sync_reference()
        await asyncio.sleep(24 * 3600)


def _send_commute_push(subscription: dict, payload: dict) -> None:
    from pywebpush import webpush

    webpush(
        subscription_info=subscription,
        data=json.dumps(payload),
        vapid_private_key=settings.vapid_private_key,
        vapid_claims={"sub": settings.vapid_subject},
        ttl=1800,
        timeout=12,
    )


from .rain_radar import POLL_SECONDS as RAIN_RADAR_POLL_SECONDS, RainRadar

rain_radar = RainRadar()


def _common_photo_plans() -> list[tuple[str, str | None, str | None]]:
    # Trains are drawn, never photographed: only aircraft photos are warmed.
    plans: list[tuple[str, str | None, str | None]] = [("aircraft", airline, model) for airline, model in (
        ("Ryanair", "Boeing 737-800"), ("easyJet", "Airbus A320"), ("easyJet", "Airbus A319"),
        ("easyJet", "Airbus A320neo"), ("British Airways", "Airbus A320"), ("British Airways", "Airbus A320neo"),
        ("Jet2", "Boeing 737-800"), ("TUI Airways", "Boeing 737-800"), ("Wizz Air", "Airbus A321neo"),
        ("Loganair", "ATR 72-600"), ("Aer Lingus", "Airbus A320"),
        ("easyJet", "Airbus A321neo"), ("British Airways", "Airbus A319"), ("British Airways", "Airbus A321neo"),
        ("British Airways", "Boeing 777-300ER"), ("British Airways", "Boeing 787-9"), ("British Airways", "Airbus A350-1000"),
        ("Ryanair", "Boeing 737 MAX 8"), ("Jet2", "Airbus A321neo"), ("TUI Airways", "Boeing 787-8"),
        ("Virgin Atlantic", "Airbus A350-1000"), ("Virgin Atlantic", "Boeing 787-9"), ("Wizz Air", "Airbus A321"),
        ("Loganair", "Embraer ERJ-145"), ("Aer Lingus", "Airbus A320neo"), ("KLM", "Embraer 175"),
    )]
    return plans


history_store = None


async def _line_track_warm() -> None:
    """Route every named line over real track once, soon after start."""
    await asyncio.sleep(90)
    def warm() -> None:
        from .named_lines import LINES, resolve, track_for
        stations = _stations()
        for line in LINES:
            try:
                track_for(line, resolve(line, stations))
            except Exception:
                continue
    try:
        await asyncio.to_thread(warm)
    except Exception:
        pass


async def _rail_replacement_loop() -> None:
    """Rail replacement bus stops: fetched once a day; the last good copy is kept."""
    await asyncio.sleep(120)
    while True:
        if rail_replacement.due():
            try:
                count = await asyncio.to_thread(rail_replacement.refresh)
                _runtime.pop("rail_replacement_error", None)
                _runtime["rail_replacement_stops"] = count
                _runtime["rail_replacement_refreshed_at"] = datetime.now(timezone.utc).isoformat()
            except Exception as error:  # noqa: BLE001 - keep the saved copy
                _runtime["rail_replacement_error"] = f"{type(error).__name__}: {error}"[:300]
        await asyncio.sleep(3600)


async def _orr_refresh_loop() -> None:
    """Official ORR figures: punctuality, weekly."""
    from .orr import refresh
    await asyncio.sleep(600)
    while True:
        try:
            if refresh.due(DATA_DIR / "operator_performance.json", 7):
                await asyncio.to_thread(refresh.refresh_performance, DATA_DIR)
            # Station usage is NOT refreshed here: reading ORR's yearly ODS
            # file whole needed more memory than the server has and restarted
            # it ten minutes after every start. It changes once a year; it is
            # rebuilt by hand (scripts/orr) and bundled.
        except Exception:
            pass
        await asyncio.sleep(24 * 3600)


async def _history_loop() -> None:
    await asyncio.sleep(120)
    while True:
        try:
            # Gather and write off the event loop: thousands of rows must not
            # hold up live requests.
            await asyncio.to_thread(lambda: history_store.record(
                state.all(include_buses=False, include_vessels=True, train_limit=None)))
        except Exception:
            pass
        try:
            # Bus fleet history: which route each bus is working, every 5 minutes.
            await asyncio.to_thread(lambda: history_store.record_buses(
                [row for row in state.all(include_trains=False, include_buses=True, include_vessels=False) if row.type == "bus"]))
        except Exception:
            pass
        await asyncio.sleep(300)


async def _trail_loop() -> None:
    """The TV's light trails: where every train and plane was, every half minute."""
    from .tv_trails import STEP_SECONDS, trails
    await asyncio.sleep(20)
    while True:
        try:
            await asyncio.to_thread(lambda: trails.record(
                state.all(max_age_minutes=20, include_buses=False, include_vessels=False, train_limit=None)))
        except Exception:
            pass
        await asyncio.sleep(STEP_SECONDS)


async def _photo_warm_loop() -> None:
    await asyncio.sleep(60)  # let the live feeds settle first
    while True:
        try:
            await asyncio.to_thread(media_lookup.warm, _common_photo_plans())
        except Exception:
            pass
        await asyncio.sleep(12 * 3600)


async def _rain_radar_loop() -> None:
    """Keep the last two hours of rain radar frames."""
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(rain_radar.refresh)
        except Exception as exc:  # never let the radar take the server down
            rain_radar.last_error = f"radar refresh failed: {type(exc).__name__}"
        await asyncio.sleep(RAIN_RADAR_POLL_SECONDS)




async def _commute_alert_loop() -> None:
    while True:
        await asyncio.sleep(settings.push_poll_seconds)
        if commute_alert_store is not None:
            try:
                await asyncio.to_thread(_send_commute_alerts, commute_alert_store)
            except Exception as exc:  # one bad row must not end alerts for everyone
                print(f"Commute alerts: {type(exc).__name__}: {exc}", flush=True)


def _send_commute_alerts(store) -> None:
    """One look at every saved alert. On a worker thread: copying the whole
    live map for it held up every request, and the copy was then kept until
    the next look, a minute and a half later."""
    subscriptions = store.active()
    if not subscriptions:
        return
    activities = None                       # the whole live map: only for those with a place saved
    cool_now = state.cool_candidates(limit=50)
    try:
        specials_today = _specials_today()
    except Exception:
        specials_today = []
    for saved in subscriptions:
        # Saved trains alert whenever they change, not only in commute hours.
        train_alerts = [
            alert
            for train_id in saved.preferences.get("saved_trains") or []
            for alert in saved_train_alerts(_saved_train_status(train_id))
        ]
        place_alerts = saved.preferences.get("mode") != "trains-only" and within_alert_hours(saved.preferences)
        spotter = saved.preferences.get("spotter")
        spots = [spotter_alert(item, spotter) for item in cool_now] if spotter else []
        if spotter:
            spots.insert(0, specials_morning_alert(specials_today, spotter))
        journey = saved.preferences.get("journey")
        drive_alerts: list[dict] = []
        if journey_due(journey):
            drive_alerts = journey_alerts(state.all_events(), journey)
        leave_alerts = [
            leave_alert(plan, _saved_train_status(plan["train_id"]))
            for plan in saved.preferences.get("leave_plans") or []
        ]
        if not place_alerts and not train_alerts and not any(spots) and not drive_alerts and not any(leave_alerts):
            continue
        nearby = []
        if place_alerts:
            if activities is None:
                activities = state.all_activities()
            road_cap_reached = store.delivered_count(saved.endpoint_hash, road_key_prefix()) >= MAX_PLACE_ROAD_ALERTS_PER_DAY
            scored = []
            for item in activities:
                row = alert_for_activity(item, saved.preferences)
                if row is None or (road_cap_reached and row["key"].startswith("road:")):
                    continue
                scored.append((-((getattr(item, "impact", None) or {}).get("rank") or 0), row))
            # Most serious first: closures and crashes before lane closures.
            nearby = [row for _, row in sorted(scored, key=lambda pair: pair[0])]
        candidates = leave_alerts + train_alerts + drive_alerts + spots + nearby
        candidate = next((row for row in candidates if row and not store.already_delivered(saved.endpoint_hash, row["key"])), None)
        if candidate is None:
            continue
        # Opens the app on the item itself, not the shared summary page.
        candidate["url"] = (f"{settings.public_base_url}{candidate['url_path']}" if candidate.get("url_path")
                            else f"{settings.public_base_url}/?open={quote(candidate['activity_id'], safe='')}")
        candidate["tag"] = f"commute-{hashlib.sha256(candidate['key'].encode()).hexdigest()[:20]}"
        try:
            _send_commute_push(saved.subscription, candidate)
            store.mark_delivered(saved.endpoint_hash, candidate["key"])
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            if status_code in {404, 410}:
                store.deactivate(saved.endpoint_hash)


def _recent_trains():
    return [
        row for row in state.all(
            include_trains=True,
            train_limit=None,
            include_buses=False,
            include_vessels=False,
        )
        if row.type == "train"
    ]


async def _rail_position_snapshot_loop() -> None:
    while True:
        await asyncio.sleep(15)
        await asyncio.to_thread(rail_position_snapshot.save, _recent_trains())


async def _rail_estimate_rollover_loop() -> None:
    """Keep all mapped trains moving across timetable legs between reports."""
    while True:
        # One second keeps a completed leg from visibly pausing at a station
        # before its next mapped timetable leg is published to browsers.
        await asyncio.sleep(1)
        collector = td_collector
        if collector is not None:
            await asyncio.to_thread(collector.advance_live_estimates)


async def _state_maintenance_loop() -> None:
    """Bound long-running in-memory state without touching current live rows."""
    while True:
        await asyncio.sleep(300)
        state.prune_stale()


# How the server itself is doing, for /api/health: a stall (every worker
# thread busy, or the event loop held up) shows here before it shows as 502s.
_runtime = {"started": time.time(), "loop_lag_ms": 0.0, "loop_lag_max_ms": 0.0,
            "threads_busy": 0, "threads_total": 0, "threads_busy_max": 0}


def _memory_mb() -> float | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


def _memory_breakdown() -> dict:
    """What the big in-memory caches hold, so a memory climb can be traced."""
    out: dict = {}
    with _seo_cache_lock:
        out["page_cache"] = {"pages": len(_seo_page_cache), "mb": round(_seo_page_cache_bytes / 1048576, 1)}
    try:
        rows = state._vehicles
        out["live_rows"] = len(rows)
        kinds = {kind: len(held) for kind, held in list(rows.by_type.items())}
        kinds["train (signalling only)"] = sum(
            1 for key, train in list(rows.by_type.get("train", {}).items()) if key.startswith("td:") and not train.train_uid)
        kinds["train"] = kinds.get("train", 0) - kinds["train (signalling only)"]
        out["live_rows_by_kind"] = dict(sorted(((k, n) for k, n in kinds.items() if n), key=lambda kv: -kv[1]))
    except Exception:
        pass
    try:
        out["rail_days"] = sorted(day.isoformat() for day in rail_planner._days)
    except Exception:
        pass
    return out


# A black box for restarts: Render's logs are out of reach, so every ten
# seconds the server writes what it is doing (memory, the requests running,
# what the big caches hold) to a small file. After a crash the new process
# shows the last record as previous_run in /api/health.
RUNTIME_RECORD = DATA_DIR / "runtime-last.json"
_in_flight: dict[int, tuple[str, float]] = {}
_in_flight_lock = threading.Lock()


def _read_previous_run() -> dict | None:
    try:
        return json.loads(RUNTIME_RECORD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


_previous_run = _read_previous_run()


def _runtime_record() -> dict:
    now = time.monotonic()
    with _in_flight_lock:
        running = sorted(((path, round(now - since, 1)) for path, since in _in_flight.values()), key=lambda row: -row[1])
    record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "uptime_seconds": round(time.time() - _runtime["started"]),
              "memory_mb": _memory_mb(), "memory_peak_mb_5min": _runtime.get("memory_peak_mb", 0.0),
              "requests_running": [{"path": path, "seconds": seconds} for path, seconds in running[:12]],
              "memory_shed": _runtime.get("memory_shed", 0),
              "memory_census": _runtime.get("memory_census"),
              "memory_by_part": _runtime.get("memory_by_part")}
    try:
        record["caches"] = _memory_breakdown()
    except Exception:
        pass
    # Background work a request list does not show.
    record["journey_prebuild"] = dict(_journey_prebuild_status)
    record["bus_indexing"] = _bus_index_status()
    return record


def _write_runtime_record() -> None:
    try:
        RUNTIME_RECORD.parent.mkdir(parents=True, exist_ok=True)
        tmp = RUNTIME_RECORD.with_suffix(".tmp")
        tmp.write_text(json.dumps(_runtime_record()), encoding="utf-8")
        tmp.replace(RUNTIME_RECORD)
    except OSError:
        pass


# Above this the server lets go of what it can rebuild (train planner days
# other than today, the saved pages) before the 2 GB limit restarts it.
MEMORY_SHED_MB = 1650


def _days_needed_now(now: datetime | None = None) -> set:
    """The train days a search from now uses: today, tomorrow in the evening, yesterday in the small hours."""
    from .rail_planner import NEXT_DAY_FROM_MINUTES
    now = (now or datetime.now(timezone.utc)).astimezone(london_tz_for_shed())
    today, minutes = now.date(), now.hour * 60 + now.minute
    return {today} | ({today + timedelta(days=1)} if minutes >= NEXT_DAY_FROM_MINUTES else set()) | \
        ({today - timedelta(days=1)} if minutes < 240 else set())


def _shed_memory(now: datetime | None = None) -> None:
    global _seo_page_cache_bytes
    try:
        # Not a day a search from now needs: dropping tomorrow in the evening
        # only had the next search build it again, and the memory climbed back.
        keep = _days_needed_now(now)
        with rail_planner._lock:
            for day in [d for d in rail_planner._days if d not in keep]:
                rail_planner._days.pop(day, None)
    except Exception:
        pass
    with _seo_cache_lock:
        # Oldest half of the saved pages: they are rebuilt when next asked for.
        for key in sorted(_seo_page_cache, key=lambda k: _seo_page_cache[k][0])[: len(_seo_page_cache) // 2]:
            _seo_page_cache_bytes = max(0, _seo_page_cache_bytes - len(_seo_page_cache.pop(key)[1]))
    try:
        state.prune_stale(tight=True)
    except Exception:
        pass
    import gc
    gc.collect()
    _memory.trim()
    _runtime["memory_shed"] = _runtime.get("memory_shed", 0) + 1


# In the evening, tomorrow's train timetable is built ahead (once a day), so
# a search for tomorrow morning does not wait the best part of a minute for
# it. Only with room to spare, never against the memory guard.
BUILD_AHEAD_BELOW_MB = 1350
_built_ahead: set = set()


def _build_tomorrow_ahead(resident_mb: float, now: datetime | None = None) -> bool:
    from .rail_planner import NEXT_DAY_FROM_MINUTES
    now = (now or datetime.now(timezone.utc)).astimezone(london_tz_for_shed())
    today, tomorrow = now.date(), now.date() + timedelta(days=1)
    if now.hour * 60 + now.minute < NEXT_DAY_FROM_MINUTES or tomorrow in _built_ahead:
        return False
    if not resident_mb or resident_mb > BUILD_AHEAD_BELOW_MB or not schedules.ready():
        return False
    if not rail_planner.has_day(today):
        return False                     # today's first: it is the one most asked for
    _built_ahead.add(tomorrow)
    return rail_planner.build_ahead(tomorrow)


MEMORY_CENSUS_SECONDS = 900
BLACK_BOX_CLOSE_MB = 1400


def _take_memory_census() -> None:
    """What memory is made of, every 15 minutes: shown in /api/health and the restart black box."""
    from .memory_census import census
    try:
        _runtime["memory_census"] = census(dict(globals()))
    except Exception as exc:
        _runtime["memory_census"] = {"error": f"{type(exc).__name__}: {exc}"}


DEEP_CENSUS_FIRST_SECONDS = 20 * 60
DEEP_CENSUS_EVERY_SECONDS = 2 * 3600
DEEP_CENSUS_BELOW_MB = 1550       # the walk needs ~50 MB of its own; never near the shed line


def _take_deep_census(resident: float) -> None:
    """Which part of the app holds the memory, in MB: rare, time-boxed, only with headroom."""
    from .memory_census import deep_sizes
    if resident >= DEEP_CENSUS_BELOW_MB:
        # Keep the last full one: it is the evidence a restart needs.
        last = _runtime.get("memory_by_part")
        note = f"resident {resident:.0f} MB, needs under {DEEP_CENSUS_BELOW_MB}"
        if isinstance(last, dict) and last.get("parts"):
            last["latest_skipped"] = note
        else:
            _runtime["memory_by_part"] = {"skipped": note}
        return
    try:
        _runtime["memory_by_part"] = deep_sizes(dict(globals()))
    except Exception as exc:
        _runtime["memory_by_part"] = {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        gc.collect()


def london_tz_for_shed():
    from .timeutils import london_tz
    return london_tz()


def runtime_report(detail: bool = False) -> dict:
    report = {
        "uptime_seconds": round(time.time() - _runtime["started"]),
        "memory_mb": _memory_mb(),
        "os_threads": threading.active_count(),
        "worker_threads_busy": _runtime["threads_busy"],
        "worker_threads_total": _runtime["threads_total"],
        "worker_threads_busy_max_5min": _runtime["threads_busy_max"],
        "loop_lag_ms": _runtime["loop_lag_ms"],
        "loop_lag_max_ms_5min": _runtime["loop_lag_max_ms"],
        "memory_peak_mb_5min": _runtime.get("memory_peak_mb", 0.0),
        "memory_shed": _runtime.get("memory_shed", 0),
        "pages_turned_away": _runtime.get("pages_turned_away", 0),     # by _wait_for_slot
        "memory_census": _runtime.get("memory_census"),
        "memory_by_part": _runtime.get("memory_by_part"),
        # The last record of the process before this one (crashes show here).
        "previous_run": _previous_run,
    }
    if detail:
        report["memory"] = _memory_breakdown()
        if _runtime.get("estimate_errors"):
            report["estimate_errors"] = {"count": _runtime["estimate_errors"], "last": _runtime.get("estimate_error")}
        if getattr(state, "estimate_errors", 0):
            report["stream_estimate_errors"] = {"count": state.estimate_errors, "last": state.estimate_error}
        report["train_movement_quality"] = state.movement_quality_report()
        if td_collector is not None and td_collector.kafka is not None:
            report["td_kafka"] = td_collector.kafka.report()
        if trust_collector is not None and getattr(trust_collector, "kafka", None) is not None:
            report["trust_kafka"] = trust_collector.kafka.report()
        if td_collector is not None and td_collector.berths is not None:
            report["berth_learning"] = td_collector.berths.report()
        if darwin_collector is not None:
            report["darwin_kafka"] = darwin_collector.report()
        if allocation_collector is not None:
            report["allocation_kafka"] = allocation_collector.report()
        if _runtime.get("rail_replacement_error"):
            report["rail_replacement_error"] = _runtime["rail_replacement_error"]
        if _runtime.get("rail_replacement_refreshed_at"):
            report["rail_replacement"] = {
                "live": True,
                "stops": _runtime.get("rail_replacement_stops", 0),
                "refreshed_at": _runtime["rail_replacement_refreshed_at"],
            }
        if _runtime.get("stream_errors"):
            report["stream_errors"] = {"count": _runtime["stream_errors"], "last": _runtime.get("stream_error")}
    return report


async def _runtime_monitor_loop() -> None:
    import anyio.to_thread
    window_started = time.monotonic()
    while True:
        before = time.monotonic()
        await asyncio.sleep(1.0)
        lag = max(0.0, (time.monotonic() - before - 1.0) * 1000)
        limiter = anyio.to_thread.current_default_thread_limiter()
        if time.monotonic() - window_started > 300:
            window_started = time.monotonic()
            _runtime["loop_lag_max_ms"] = 0.0
            _runtime["threads_busy_max"] = 0
            _runtime["memory_peak_mb"] = 0.0
        resident = _memory_mb() or 0.0
        _runtime["memory_now_mb"] = resident
        _runtime["memory_peak_mb"] = max(_runtime.get("memory_peak_mb", 0.0), resident)
        if resident > MEMORY_SHED_MB and time.monotonic() - _runtime.get("shed_at", 0.0) > 60:
            _runtime["shed_at"] = time.monotonic()
            await asyncio.to_thread(_shed_memory)
        # Every 10 s, and every 2 s when memory is high: the server died at
        # 1,463 MB with nothing showing, so the jump to 2 GB came in under 10 s.
        if int(time.monotonic()) % (2 if resident > BLACK_BOX_CLOSE_MB else 10) == 0:
            await asyncio.to_thread(_write_runtime_record)
        if int(time.monotonic()) % 300 == 0:
            _build_tomorrow_ahead(resident)
        if int(time.monotonic()) % MEMORY_CENSUS_SECONDS == 0:
            await asyncio.to_thread(_take_memory_census)
        if time.time() - _runtime["started"] >= DEEP_CENSUS_FIRST_SECONDS and time.monotonic() - _runtime.get("deep_census_at", -1e9) >= DEEP_CENSUS_EVERY_SECONDS:
            _runtime["deep_census_at"] = time.monotonic()
            await asyncio.to_thread(_take_deep_census, resident)
        # Every minute, hand freed heap back to the OS so a burst does not
        # leave the process permanently bigger. Off the event loop.
        if int(time.monotonic()) % 60 == 0:
            await asyncio.to_thread(_memory.trim)
        _runtime.update(
            loop_lag_ms=round(lag, 1),
            loop_lag_max_ms=round(max(_runtime["loop_lag_max_ms"], lag), 1),
            threads_busy=limiter.borrowed_tokens,
            threads_total=int(limiter.total_tokens),
            threads_busy_max=max(_runtime["threads_busy_max"], limiter.borrowed_tokens),
        )


from . import net_meter
from .geo import km as _haversine_km
net_meter.install()


def _pack_static_files() -> None:
    from .cpu_profile import lower_this_thread
    lower_this_thread()
    static_files.pack()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global trust_collector, td_collector, vstp_collector, rail_feed_hub, darwin_collector, allocation_collector, bods_collector, bods_sx_collector, roads_collector, vms_collector, speed_collector, features_collector, floods_collector, ais_collector, rnli_collector, adsb_sar_collector, london_fire_collector, met_office_collector, world_collectors, smart_places, street_manager_store, billing_store, billing_service, commute_alert_store
    tasks: list[asyncio.Task] = []
    # Always on, so a slow spell can be explained after it happens.
    from .cpu_profile import sampler as cpu_sampler
    cpu_sampler.start()
    tasks.append(asyncio.create_task(_state_maintenance_loop()))
    tasks.append(asyncio.create_task(_runtime_monitor_loop()))
    # Preparing all three railway geometry levels from the bundled 9 MB file
    # is CPU-heavy. Do it alongside startup work instead of making the first
    # person who turns on Trains wait for the lazy load.
    tasks.append(asyncio.create_task(asyncio.to_thread(rail_line_layer.national)))
    threading.Thread(target=_pack_static_files, name="static-pack", daemon=True).start()

    # Remembers which platform each train uses, for "usually platform N".
    try:
        from .platform_history import PlatformHistory
        state.platform_history = PlatformHistory(DATA_DIR / "platform_history.sqlite")
    except Exception:
        state.platform_history = None

    # What the radar has seen, day by day: train lateness and unusual finds.
    global history_store
    try:
        from .history import HistoryStore
        history_store = HistoryStore(DATA_DIR / "history.sqlite")
        tasks.append(asyncio.create_task(_history_loop()))
        tasks.append(asyncio.create_task(_line_track_warm()))
        if not settings.demo_mode and os.getenv("BUFFER_SOCIAL_MODE", "off").lower() in {"draft", "queue"}:
            from .social_buffer import run as run_social_buffer
            tasks.append(asyncio.create_task(run_social_buffer(history_store, DATA_DIR)))
    except Exception:
        history_store = None

    # Official ORR figures: refreshed copies saved earlier, then keep current.
    try:
        from .orr.refresh import load_saved
        load_saved(DATA_DIR)
    except Exception:
        pass
    if not settings.demo_mode:
        tasks.append(asyncio.create_task(_orr_refresh_loop()))
        if rail_replacement.configured:
            tasks.append(asyncio.create_task(_rail_replacement_loop()))

    if billing_configuration.enabled:
        billing_store = BillingStore(
            BILLING_DB,
            token_pepper=billing_configuration.token_pepper,
        )
        billing_service = StripeBillingService(billing_store, billing_configuration)

    if settings.rain_radar_enabled and not settings.demo_mode:
        tasks.append(asyncio.create_task(_rain_radar_loop()))
    tasks.append(asyncio.create_task(_trail_loop()))
    tasks.append(asyncio.create_task(_tv_keep_warm_loop()))
    if not settings.demo_mode:
        tasks.append(asyncio.create_task(_journey_prebuild_loop()))

    # Example photos survive restarts, and the common ones are looked up
    # before anyone asks, so photos appear straight away.
    media_lookup.use_disk_cache(DATA_DIR / "media_examples.json")
    if settings.wikimedia_enabled and not settings.demo_mode:
        tasks.append(asyncio.create_task(_photo_warm_loop()))

    if settings.push_alerts_ready:
        commute_alert_store = CommuteAlertStore(ALERTS_DB)
        tasks.append(asyncio.create_task(_commute_alert_loop()))

    if settings.demo_mode:
        tasks.append(asyncio.create_task(run_demo(state)))

    if settings.network_rail_enabled:
        for restored_train in await asyncio.to_thread(rail_position_snapshot.load):
            state.upsert(restored_train)
        trust_collector = TrustCollector(settings, state, STATION_FILE, schedules)
        rail_feeds = [trust_collector]

        if settings.td_enabled:
            td_collector = TDCollector(settings, state, STATION_FILE, SMART_FILE, schedules)
            from .berth_positions import BerthPositions
            td_collector.berths = BerthPositions(str(DATA_DIR / "berth_positions.json"))
            rail_feeds.append(td_collector)
        else:
            state.set_source(SourceStatus(name="td", enabled=False, mode="off", message="TD disabled in .env"))

        if settings.vstp_enabled:
            vstp_collector = VSTPCollector(settings, state, schedules)
            rail_feeds.append(vstp_collector)
        else:
            state.set_source(SourceStatus(name="vstp", enabled=False, mode="off", message="VSTP disabled in .env"))

        rail_feed_hub = MultiplexStompFeed(settings, rail_feeds)
        rail_feed_hub.start()
        if settings.raildata_trust_kafka_ready:
            from .collectors.kafka_feed import TrustKafkaFeed
            trust_collector.kafka = TrustKafkaFeed(settings, state, trust_collector, hub=rail_feed_hub)
            trust_collector.kafka.start()
        if settings.raildata_allocation_kafka_ready:
            from .collectors.allocation_kafka import AllocationKafkaFeed
            allocation_collector = AllocationKafkaFeed(settings, state)
            allocation_collector.start()
        if td_collector is not None and settings.raildata_td_kafka_ready:
            from .collectors.kafka_feed import TDKafkaFeed
            td_collector.kafka = TDKafkaFeed(settings, state, td_collector, hub=rail_feed_hub)
            td_collector.kafka.start()
        if settings.raildata_darwin_kafka_ready:
            from .collectors.darwin_kafka import DarwinKafkaFeed
            darwin_collector = DarwinKafkaFeed(settings, state, store_path=str(DATA_DIR / "darwin_formations.json"))
            darwin_collector.start()

        rail_fares.ensure(delay_seconds=60)      # walk-up fares, read once from the supplied distribution
        if schedules.ready():
            state.set_source(SourceStatus(
                name="schedule", enabled=True, connected=True, mode="ready",
                message=f"Local SCHEDULE index loaded • {schedules.count():,} schedules",
            ))
            tasks.append(asyncio.create_task(asyncio.to_thread(schedules.ensure_running_days)))
            # Replacement buses for engineering works, over the next week.
            tasks.append(asyncio.create_task(asyncio.to_thread(schedules.ensure_replacement_index)))
            # Today's train journey planner timetable, once start-up work has settled.
            rail_planner.warm(delay_seconds=180)
            # The busiest direct routes, for the sitemap, from that same timetable.
            from .timeutils import london_tz as _london
            popular_routes.keep_fresh(rail_planner, lambda: datetime.now(_london()).date(), delay_seconds=420)
            # Each day's timetable, kept: a timetable change can then be compared after the old one is gone.
            timetable_snapshots.keep_fresh(rail_planner, lambda: datetime.now(_london()).date(), delay_seconds=900)
        if settings.auto_sync_schedule:
            tasks.append(asyncio.create_task(_schedule_sync_loop()))

        if _mapped_location_count() > 0:
            state.set_source(SourceStatus(
                name="rail_reference", enabled=True, connected=True, mode="ready",
                message=f"{_mapped_location_count():,} mapped STANOX locations loaded; background refresh pending",
            ))
        if settings.auto_sync_reference:
            tasks.append(asyncio.create_task(_reference_sync_loop()))
        tasks.append(asyncio.create_task(_rail_position_snapshot_loop()))
        tasks.append(asyncio.create_task(_rail_estimate_rollover_loop()))
    elif not settings.demo_mode:
        state.set_source(SourceStatus(
            name="network_rail", enabled=False, connected=False, mode="setup",
            message="Network Rail credentials are missing. Run configure_network_rail.bat; other feed keys will be preserved.",
        ))

    if settings.bods_enabled:
        bods_collector = BODSCollector(settings, state)
        bods_collector.start()
    else:
        state.set_source(SourceStatus(name="bods", enabled=False, mode="off", message="BODS live buses disabled in .env"))

    smart_places = SmartPlacesService(
        DATA_DIR,
        schedules,
        state,
        bods_collector_getter=lambda: bods_collector,
        # Every region's bus times on the server, not only where someone
        # has already looked (there is room since the disk went to 30 GB).
        fetch_all_bus_regions=settings.public_deployment,
    )
    smart_places.start_background_sync()
    if getattr(smart_places, "bus_timetables", None) is not None:
        # Search results say where each bus runs ("Lutterworth → ... Leicester").
        activity_search.bus_trip_ends = smart_places.bus_timetables.trip_ends
        from .bus_timetable import routes_serving as _routes_serving
        _timetables = smart_places.bus_timetables
        _timetables.build_apart = True
        activity_search.bus_routes_serving = lambda route, place, near: _routes_serving(_timetables, route, place, near)
        # Routes with no published drawing follow the roads between their stops (our own router).
        from .road_shapes import RoadShapes
        _timetables.road_shape = RoadShapes(DATA_DIR / "road_shapes.sqlite", road_journey_planner).shape
        if settings.bus_build_task and settings.render_api_key and settings.bus_build_token:
            # Regions are built on Render Workflows, not on this server (remote_builds.py).
            from .remote_builds import RemoteBusBuilds
            global _remote_bus_builds
            _remote_bus_builds = RemoteBusBuilds(settings.render_api_key, settings.bus_build_task)
            _timetables.remote_build = _remote_bus_builds
        if bods_collector is not None:
            # Live buses get their route number, destination and via from the timetable.
            bods_collector.trip_label = _timetables.trip_label
            bods_collector.route_name = _timetables.route_name
            # ...and the town of their destination stop ("Bus Station" -> Hinckley).
            from .bus_towns import BusTowns
            _places = smart_places
            global bus_towns_service
            bus_towns = bus_towns_service = BusTowns(
                DATA_DIR / "bus_towns.json",
                lambda lat, lon: _places.rail_places((lon - 0.03, lat - 0.02, lon + 0.03, lat + 0.02), 20),
                activity_search.reverse_town,
                daily_budget=1_000_000,          # our own index: no allowance to keep to
            )

            def _destination_town(vehicle, stop=None):
                where = _timetables.stop_position(vehicle, stop or vehicle.destination)
                return bus_towns.town(*where) if where else None
            bods_collector.destination_town = _destination_town

    if settings.bods_sx_enabled:
        bods_sx_collector = BODSSXCollector(settings, state)
        bods_sx_collector.stop_position = _naptan_stop_position
        bods_sx_collector.start()
    else:
        state.set_source(SourceStatus(name="bods_sx", enabled=False, mode="off", message="BODS disruptions/cancellations disabled in .env"))

    if settings.national_highways_enabled:
        roads_collector = NationalHighwaysCollector(settings, state)
        roads_collector.start()
    else:
        state.set_source(SourceStatus(name="national_highways", enabled=False, mode="off", message="National Highways road events disabled in .env"))

    if settings.national_highways_vms_enabled:
        vms_collector = NationalHighwaysVMSCollector(settings, state)
        vms_collector.start()
    else:
        state.set_source(SourceStatus(name="national_highways_vms", enabled=False, mode="off", message="Motorway signs off"))

    if settings.national_highways_speed_enabled and settings.national_highways_speed_url:
        speed_collector = NationalHighwaysSpeedCollector(settings, state)
        speed_collector.start()
    else:
        state.set_source(SourceStatus(name="national_highways_speed", enabled=False, mode="off", message="Managed-speed areas off"))

    if settings.national_highways_features_enabled and settings.national_highways_features_url:
        features_collector = NationalHighwaysFeaturesCollector(settings, state)
        features_collector.start()
    else:
        state.set_source(SourceStatus(name="national_highways_features", enabled=False, mode="off", message="Roadside features off"))

    if settings.street_manager_enabled:
        try:
            street_manager_store = StreetManagerSnapshotStore(STREET_MANAGER_DB)
            stored_events = street_manager_store.events()
            state.replace_events_for_source("DfT Street Manager Open Data", stored_events)
            state.set_source(SourceStatus(
                name="street_manager", enabled=True, connected=True,
                mode="live" if stored_events else "ready",
                message=(
                    f"Street Manager callback ready • {len(stored_events):,} active local-road events restored"
                    if stored_events else
                    "Street Manager callback ready • register /api/integrations/street-manager with DfT"
                ),
                movements_mapped=len(stored_events),
            ))
        except Exception as exc:
            state.set_source(SourceStatus(
                name="street_manager", enabled=True, connected=False, mode="error",
                message=f"Street Manager snapshot could not open: {type(exc).__name__}",
            ))
    else:
        state.set_source(SourceStatus(
            name="street_manager", enabled=False, connected=False, mode="off",
            message="Street Manager open-data callback disabled in .env",
        ))

    if "PYTEST_CURRENT_TEST" not in os.environ:   # our driving router's roads: download in the background
        road_journey_planner.start()
        threading.Thread(target=_tv_race_loop, name="tv-races", daemon=True).start()
        threading.Thread(target=_tv_warm, name="tv-warm", daemon=True).start()
        if tv_youtube.configured:
            threading.Thread(target=tv_youtube.run_forever, name="tv-youtube", daemon=True).start()

    if settings.ea_floods_enabled:
        floods_collector = EnvironmentAgencyFloodCollector(settings, state, DATA_DIR)
        floods_collector.start()
    else:
        state.set_source(SourceStatus(name="ea_floods", enabled=False, mode="off", message="Environment Agency flood warnings disabled in .env"))

    if settings.aisstream_enabled:
        ais_collector = AISStreamCollector(settings, state)
        ais_collector.start()
    else:
        state.set_source(SourceStatus(name="aisstream", enabled=False, mode="off", message="AISStream maritime layer disabled in .env"))

    if settings.rnli_enabled:
        rnli_collector = RNLILaunchCollector(settings, state, DATA_DIR)
        rnli_collector.start()
    else:
        state.set_source(SourceStatus(name="rnli", enabled=False, mode="off", message="RNLI latest-launch layer disabled in .env"))

    if settings.adsb_sar_enabled:
        adsb_sar_collector = ADSBLolSARCollector(settings, state)
        adsb_sar_collector.start()
    else:
        state.set_source(SourceStatus(name="adsb_sar", enabled=False, mode="off", message="ADSB SAR layer disabled in .env"))

    if settings.london_fire_enabled:
        london_fire_collector = LondonFireCollector(settings, state)
        london_fire_collector.start()
    else:
        state.set_source(SourceStatus(name="london_fire", enabled=False, mode="off", message="London Fire incidents disabled in .env"))

    if settings.met_office_enabled:
        met_office_collector = MetOfficeWarningCollector(settings, state, DATA_DIR)
        met_office_collector.start()
    else:
        state.set_source(SourceStatus(name="met_office", enabled=False, mode="off", message="Met Office warnings disabled in .env"))

    # Broad free/open live-world layers. Each collector is isolated so one
    # upstream outage cannot take down the rest of the radar.
    world_collectors = []
    collector_specs = [
        (settings.bgs_earthquakes_enabled, BGSEarthquakeCollector, "bgs_earthquakes", "BGS earthquakes"),
        (settings.ea_levels_enabled, EALevelsCollector, "ea_levels", "EA river/tide levels"),
        (settings.wavenet_enabled, WaveNetCollector, "wavenet", "WaveNet"),
        (settings.carbon_intensity_enabled, CarbonIntensityCollector, "carbon_intensity", "Grid carbon intensity"),
        (settings.uk_air_enabled, UKAirCollector, "uk_air", "UK air quality"),
        (settings.tfl_live_enabled, TfLLiveCollector, "tfl_live", "TfL cycle hire"),
        (settings.gbfs_enabled, GBFSCollector, "gbfs", "GBFS shared mobility"),
        (settings.space_weather_enabled, SpaceWeatherCollector, "space_weather", "Space weather"),
        (settings.iss_enabled, ISSCollector, "iss", "ISS"),
        (settings.power_outages_enabled, PowerOutageCollector, "power_outages", "Power outages"),
        (settings.gritter_enabled, GritterCollector, "gritters", "Gritters"),
    ]
    for enabled, cls, source_name, label in collector_specs:
        if enabled:
            try:
                c = cls(settings, state); c.start(); world_collectors.append(c)
            except Exception as exc:
                state.set_source(SourceStatus(name=source_name, enabled=True, connected=False, mode="error", message=f"{label} start error: {type(exc).__name__}: {exc}"))
        else:
            state.set_source(SourceStatus(name=source_name, enabled=False, connected=False, mode="off", message=f"{label} disabled in .env"))

    yield

    if darwin_collector is not None:
        darwin_collector.stop()
        darwin_collector = None
    if allocation_collector is not None:
        allocation_collector.stop()
        allocation_collector = None
    if rail_feed_hub:
        if trust_collector is not None and trust_collector.kafka is not None:
            trust_collector.kafka.stop()
        if td_collector is not None and td_collector.kafka is not None:
            td_collector.kafka.stop()
        if td_collector is not None and td_collector.berths is not None:
            td_collector.berths.save(force=True)
        rail_feed_hub.stop()
        rail_feed_hub = None
    for collector in (trust_collector, td_collector, vstp_collector, bods_collector, bods_sx_collector, roads_collector, vms_collector, speed_collector, features_collector, floods_collector, ais_collector, rnli_collector, adsb_sar_collector, london_fire_collector, met_office_collector):
        if collector:
            collector.stop()
    for collector in world_collectors:
        try:
            collector.stop()
        except Exception:
            pass
    if settings.network_rail_enabled:
        with suppress(Exception):
            await asyncio.to_thread(rail_position_snapshot.save, _recent_trains())
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    if street_manager_store is not None:
        street_manager_store.close()
        street_manager_store = None
    if billing_store is not None:
        billing_store.close()
        billing_store = None
        billing_service = None
    if commute_alert_store is not None:
        commute_alert_store.close()
        commute_alert_store = None


app = FastAPI(
    title="UK Activity Radar",
    version=APP_VERSION,
    lifespan=lifespan,
    # The app has its own bounded request/in-flight diagnostics.  Keep
    # FastAPI's optional native OpenTelemetry layer off: its logger adapter
    # is not compatible with every resolver-selected opentelemetry-api
    # version and can otherwise make every request fail at middleware entry.
    telemetry={"auto_configure": False, "tracing": False, "metrics": False, "logs": False},
    docs_url=None if settings.public_deployment else "/docs",
    redoc_url=None if settings.public_deployment else "/redoc",
    openapi_url=None if settings.public_deployment else "/openapi.json",
)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)


class _HeadAndSlashes:
    """Answer HEAD like GET without the body, and send /page/ to /page for good.

    FastAPI answered HEAD with 405 on every page (robots.txt and sitemaps too),
    which link checkers and some crawlers read as broken; and its trailing
    slash redirect was a temporary 307, so search engines kept both URLs.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        if len(path) > 1 and path.endswith("/") and not path.startswith("/static/"):
            location = path.rstrip("/") or "/"
            if scope.get("query_string"):
                location += "?" + scope["query_string"].decode("latin-1")
            await send({"type": "http.response.start", "status": 301,
                        "headers": [(b"location", location.encode("latin-1")), (b"content-length", b"0"),
                                    (b"cache-control", b"public, max-age=86400")]})
            await send({"type": "http.response.body", "body": b""})
            return
        if scope["method"] == "GET":
            return await self.app(scope, receive, send)
        scope = dict(scope, method="GET")      # a copy: the server still knows it was HEAD

        async def without_body(message):
            if message["type"] == "http.response.body":
                message = {**message, "body": b""}
            await send(message)
        return await self.app(scope, receive, without_body)


from .static_files import PackedStaticFiles
static_files = PackedStaticFiles(directory=STATIC_DIR, kept_in=DATA_DIR / "static_packed")


app.add_middleware(_HeadAndSlashes)
app.mount("/static", static_files, name="static")


VISITS_DB = DATA_DIR / "visits.sqlite"
_visit_counter = None


def _visits():
    global _visit_counter
    if _visit_counter is None:
        from .visits import VisitCounter
        _visit_counter = VisitCounter(VISITS_DB)
    return _visit_counter


@app.middleware("http")
async def count_page_visits(request: Request, call_next):
    """Count a person loading a page (no cookie, nothing kept about them: app/visits.py)."""
    response = await call_next(request)
    try:
        from .visits import counted, embed_reload
        user_agent = request.headers.get("user-agent", "")
        own_host = urlsplit(_site_origin()).hostname or ""
        if counted(request.method, request.url.path, response.status_code,
                   response.headers.get("content-type", ""), user_agent) and \
                not embed_reload(request.url.path, request.headers.get("referer", ""), own_host):
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            ip = request.headers.get("cf-connecting-ip") or forwarded or (request.client.host if request.client else "")
            _visits().record(path=request.url.path, ip=ip, user_agent=user_agent,
                             referer=request.headers.get("referer", ""),
                             country=request.headers.get("cf-ipcountry", ""),
                             own_host=own_host)
    except Exception:
        pass
    return response


@app.middleware("http")
async def track_in_flight(request: Request, call_next):
    """Which requests are running, for the restart black box."""
    key = id(request)
    with _in_flight_lock:
        _in_flight[key] = (request.url.path[:120], time.monotonic())
    try:
        return await call_next(request)
    finally:
        with _in_flight_lock:
            _in_flight.pop(key, None)


@app.middleware("http")
async def write_taste_cookie(request: Request, call_next):
    """Record today's free taste of Radar+ only when the request worked."""
    response = await call_next(request)
    value = getattr(request.state, "taste_cookie", None)
    if value and response.status_code < 400:
        from .tastes import TASTE_COOKIE
        secure = request.url.scheme == "https" or settings.public_deployment
        response.set_cookie(TASTE_COOKIE if secure else "radar_taste", value, max_age=2 * 86400, path="/",
                            secure=secure, httponly=True, samesite="lax")
    return response


@app.middleware("http")
async def redirect_render_hostname(request: Request, call_next):
    """Make Render's service hostname forward to the public canonical site.

    Keep the private health probe local: Render must be able to verify the
    process directly without depending on custom-domain DNS or following a
    redirect. A 308 preserves the method for old POST links as well as GETs.
    """
    if (
        (request.url.hostname or "").casefold() == "uk-activity-radar.onrender.com"
        and request.url.path != "/api/health/runtime"
    ):
        destination = f"{_site_origin()}{request.url.path}"
        if request.url.query:
            destination = f"{destination}?{request.url.query}"
        return RedirectResponse(destination, status_code=308)
    return await call_next(request)


def _valid_ga4_measurement_id(value: str) -> bool:
    return bool(re.fullmatch(r"G-[A-Z0-9]{6,20}", value or ""))


def _valid_gtm_container_id(value: str) -> bool:
    return bool(re.fullmatch(r"GTM-[A-Z0-9]{4,12}", value or ""))


def _analytics_ids() -> tuple[str, str]:
    """(GA4 id, Tag Manager id) to give the page; empty when analytics are off."""
    if not getattr(settings, "ga4_enabled", False):
        return "", ""
    ga4 = str(getattr(settings, "ga4_measurement_id", "") or "").strip().upper()
    gtm = str(getattr(settings, "gtm_container_id", "") or "").strip().upper()
    return (ga4 if _valid_ga4_measurement_id(ga4) else ""), (gtm if _valid_gtm_container_id(gtm) else "")


def _site_origin(request: Request | None = None) -> str:
    configured = getattr(settings, "public_base_url", "").strip().rstrip("/")
    parsed = urlsplit(configured)
    if parsed.scheme in {"http", "https"} and parsed.netloc and not parsed.path:
        return configured
    if request is not None:
        return str(request.base_url).rstrip("/")
    return "https://activityradar.uk"


def _render_public_html(filename: str, request: Request) -> Response:
    page = (STATIC_DIR / filename).read_text(encoding="utf-8")
    origin = _site_origin(request)
    verification = getattr(settings, "google_site_verification", "").strip()
    measurement_id, container_id = _analytics_ids()
    verification_meta = (
        f'<meta name="google-site-verification" content="{html_escape(verification, quote=True)}">'
        if verification else ""
    )
    page = page.replace("{{PUBLIC_BASE_URL}}", html_escape(origin, quote=True))
    page = page.replace("{{GOOGLE_SITE_VERIFICATION_META}}", verification_meta)
    page = page.replace("{{GA4_MEASUREMENT_ID}}", html_escape(measurement_id, quote=True))
    page = page.replace("{{GTM_CONTAINER_ID}}", html_escape(container_id, quote=True))
    page = page.replace(
        "{{MAP_BROWSER_CONFIG}}",
        html_escape(json.dumps(_map_browser_config(), separators=(",", ":")), quote=True),
    )
    return Response(page, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    framed = request.url.path.startswith("/embed/")      # the departures board other sites show
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    if not framed:
        response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=(self)")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if settings.public_deployment:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        analytics_active = any(_analytics_ids())
        # Google's tag hosts are allowed only while analytics are switched on.
        # Tag Manager "Custom HTML" tags stay blocked: no inline scripts.
        script_sources = "'self' https://www.googletagmanager.com" if analytics_active else "'self'"
        connect_sources = (
            "'self' wss: https://www.googletagmanager.com https://www.google-analytics.com "
            "https://region1.google-analytics.com https://analytics.google.com"
        ) if analytics_active else "'self' wss:"
        response.headers.setdefault(
            "Content-Security-Policy",
            f"default-src 'self'; script-src {script_sources}; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: https:; media-src 'self' https:; connect-src {connect_sources}; "
            "font-src 'self' data:; object-src 'none'; base-uri 'self'; "
            + ("frame-ancestors *" if framed else "frame-ancestors 'none'"),
        )
    path = request.url.path
    if path.startswith("/api/"):
        # Live positions, entitlements and account state must never be cached by
        # a shared proxy. Tile routes set their own safe public cache policy.
        response.headers.setdefault("Cache-Control", "private, no-store")
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    elif path.startswith("/live/") or path.startswith("/billing/") or path.startswith("/embed/"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    elif path.startswith("/static/"):
        if request.query_params.get("v"):
            # Every first-party CSS/JS URL carries a release version. These
            # names are immutable, so browsers and the CDN can keep them for a
            # year without making a returning visitor re-download the app.
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif path.endswith((".png", ".ico", ".webp", ".woff2")) or "/vendor/" in path:
            response.headers.setdefault("Cache-Control", "public, max-age=86400, stale-while-revalidate=604800")
        else:
            response.headers.setdefault("Cache-Control", "public, max-age=300, stale-while-revalidate=86400")
    elif path == "/" or path.startswith("/live/") or path in {"/data-licences", "/terms"}:
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


def _require_local_debug_route() -> None:
    if settings.public_deployment:
        raise HTTPException(status_code=404, detail="Not found")


def _enforce_public_budget(request: Request, budget: FixedWindowBudget) -> None:
    if not settings.public_deployment:
        return
    client = request.client.host if request.client else "unknown"
    allowed, retry_after = budget.consume(client)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Public beta request budget reached. Please wait before retrying.",
            headers={"Retry-After": str(retry_after)},
        )


def _billing_context(request: Request) -> AccessContext:
    if not settings.public_deployment and not billing_configuration.enabled:
        return AccessContext(
            token_valid=True,
            customer_id="local-development",
            plan="plus",
            subscription_status="active",
            features=PLUS_FEATURES,
        )
    preview = _preview_context(request.cookies.get(PREVIEW_COOKIE))
    if preview.plus:
        return preview
    if billing_store is None:
        return AccessContext()
    return billing_store.access_context(request.cookies.get(ACCESS_COOKIE))


def _preview_cookie_value() -> str:
    secret = settings.radar_plus_preview_key
    return hmac.new(secret.encode("utf-8"), b"radar-plus-launch-preview", hashlib.sha256).hexdigest() if secret else ""


def _preview_context(cookie: str | None) -> AccessContext:
    expected = _preview_cookie_value()
    if not expected or not cookie or not hmac.compare_digest(cookie, expected):
        return AccessContext()
    return AccessContext(
        token_valid=True,
        customer_id="launch-preview",
        plan="plus",
        subscription_status="active",
        features=PLUS_FEATURES,
    )


def _taste_key() -> bytes | None:
    from . import tastes
    return tastes.signing_key(settings.stripe_webhook_secret, settings.stripe_secret_key, settings.radar_plus_preview_key)


def _taste_state(request: Request) -> dict:
    from . import tastes
    return tastes.read(request.cookies.get(tastes.TASTE_COOKIE) or request.cookies.get("radar_taste"), _taste_key())


def _taste_left(state: dict) -> dict:
    from . import tastes
    return tastes.remaining(state)


def _require_plus(request: Request, feature: str, *, taste: bool = False) -> AccessContext:
    context = _billing_context(request)
    if not context.has(feature):
        if taste:
            # Give before you ask: today's free taste, if there is one left.
            from . import tastes
            key = _taste_key()
            state = _taste_state(request)
            allowed, new_state = tastes.take(state, feature)
            if allowed and key:
                request.state.taste_used = feature
                request.state.taste_state = new_state
                if new_state != state:
                    request.state.taste_cookie = tastes.write(new_state, key)
                return context
        raise HTTPException(
            status_code=402,
            detail={
                "code": "radar_plus_required",
                "feature": feature,
                "message": "This advanced tool is included with Radar+.",
                "taste_used": bool(taste),
            },
            headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
        )
    return context


def _require_same_origin_post(request: Request) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if origin and not same_origin_websocket(origin, host):
        raise HTTPException(status_code=403, detail="Cross-site request rejected")


@app.get("/", include_in_schema=False)
def home(request: Request):
    return _render_public_html("index.html", request)


@app.get("/about", include_in_schema=False)
def about(request: Request):
    return _render_public_html("about.html", request)


@app.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    origin = _site_origin(request)
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Disallow: /billing/\n"
        "Disallow: /stats\n"
        f"Sitemap: {origin}/sitemap.xml\n"
    )
    return Response(body, media_type="text/plain", headers={"Cache-Control": "public, max-age=3600"})


# ---- Pages for search: stations and operators -----------------------------
_station_directory: tuple[float, list[dict]] = (-1e9, [])
_seo_page_cache: dict[str, tuple[float, bytes]] = {}          # key -> (when built, the page, zlib)
_seo_page_cache_bytes = 0
# Thousands of station, route and town pages at 30-60 KB each, kept at about a
# sixth of that: bound the cache by size, not count, so crawling cannot fill
# the server's memory.
SEO_PAGE_CACHE_MAX_BYTES = 12 * 1024 * 1024
SEO_PAGE_CACHE_MAX_PAGES = 3000


def _saved_page(key: str) -> tuple[float, str] | None:
    with _seo_cache_lock:
        hit = _seo_page_cache.get(key)
    return (hit[0], zlib.decompress(hit[1]).decode()) if hit else None


def _store_page(key: str, page: tuple[float, str]) -> None:
    global _seo_page_cache_bytes
    hit = (page[0], zlib.compress(page[1].encode(), 3))
    with _seo_cache_lock:
        old = _seo_page_cache.pop(key, None)
        if old is not None:
            _seo_page_cache_bytes -= len(old[1])
        _seo_page_cache[key] = hit
        _seo_page_cache_bytes += len(hit[1])
        if _seo_page_cache_bytes > SEO_PAGE_CACHE_MAX_BYTES or len(_seo_page_cache) > SEO_PAGE_CACHE_MAX_PAGES:
            # Oldest first, down to three quarters, so eviction is not per page.
            for victim in sorted(_seo_page_cache, key=lambda k: _seo_page_cache[k][0]):
                if (_seo_page_cache_bytes <= SEO_PAGE_CACHE_MAX_BYTES * 3 // 4
                        and len(_seo_page_cache) <= SEO_PAGE_CACHE_MAX_PAGES * 5 // 6):
                    break
                _seo_page_cache_bytes = max(0, _seo_page_cache_bytes - len(_seo_page_cache.pop(victim)[1]))
_MIN_PUBLIC_STATION_DIRECTORY = 2500


def _station_point_by_name(text: str):
    """(lat, lon) of the station with this name ("Cambridge", "Ely"), or None."""
    global _station_names
    rows = _stations()
    if _station_names[0] is not rows:
        index: dict[str, tuple[float, float]] = {}
        for row in rows:
            key = str(row.get("name") or "").strip().lower()
            if key and key not in index:
                index[key] = (row["lat"], row["lon"])
        _station_names = (rows, index)
    return _station_names[1].get(str(text or "").strip().lower())


_station_names: tuple = (None, {})


# What a page asks other services for is extra: it is asked for side by side
# and gets three seconds in all. What comes later is kept for the next build.
# One after another, a station page could wait 48 s for National Rail.
PAGE_EXTRAS_SECONDS = 3.0
_page_extras_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="page-extras")


def _page_extras(**wanted: Callable[[], Any]) -> dict[str, Any]:
    """The answers that came in time, by name."""
    asked = {name: _page_extras_pool.submit(ask) for name, ask in wanted.items()}
    wait_for_all(asked.values(), timeout=PAGE_EXTRAS_SECONDS)
    found = {}
    for name, answer in asked.items():
        if answer.done():
            if answer.exception() is None:
                found[name] = answer.result()
        else:
            answer.cancel()
    return found


def _station_notices(crs: str) -> list[dict]:
    """National Rail's messages for a station, less those about somewhere far away."""
    from .station_knowledge import disruption_items
    code = str(crs or "").upper()
    here = next((row for row in _stations() if row["crs"] == code), None)
    return disruption_items(rdm.station_disruptions(code), here=here, locate=_station_point_by_name)


def _stations() -> list[dict]:
    """Every station with a CRS code, named and pathed, refreshed hourly."""
    global _station_directory
    from .seo_pages import directory
    built_at, rows = _station_directory
    if rows and time.monotonic() - built_at < 3600:
        return rows
    places = []
    if smart_places is not None:
        places = list(getattr(smart_places, "_rail", []) or []) + smart_places.rail_places((-9.9, 49.0, 3.5, 61.8), 6000)
    candidate = directory(places)
    if len(candidate) >= _MIN_PUBLIC_STATION_DIRECTORY:
        _station_directory = (time.monotonic(), candidate)
        return candidate
    # A provider can briefly expose only a fraction of the station catalogue
    # while its reference data warms. Never replace a known-complete snapshot
    # with that truncated result.
    if len(rows) >= _MIN_PUBLIC_STATION_DIRECTORY:
        return rows
    return candidate


_operator_status_cache: tuple[float, list[dict]] = (-1e9, [])


def _operator_rows() -> list[dict]:
    global _operator_status_cache
    computed_at, rows = _operator_status_cache
    if time.monotonic() - computed_at > 30:
        from .line_status import official_status, operator_status, with_official
        rows = operator_status(_live_trains())
        # National Rail's own status per operator (Disruptions API), when connected.
        if rdm.status().get("disruptions"):
            try:
                rows = with_official(rows, official_status(rdm.service_indicators()))
            except Exception:
                pass
        _operator_status_cache = (time.monotonic(), rows)
    return rows


# Building a page with a live board is heavy. A search engine crawling
# thousands at once must never start duplicate builds for the same page, but
# one slow station must not make unrelated station, operator or index pages
# return 503. Locks are therefore scoped to a cache key.
_seo_build_locks: dict[str, threading.Lock] = {}
_seo_build_locks_guard = threading.Lock()
# Pages built from live data (station boards, towns, train and bus routes)
# mostly wait on other services: a few at once keeps a crawler from being
# turned away. Journey pages run the route planner, heavy on the one CPU:
# one at a time, in their own slot.
_seo_heavy_build_slots = threading.BoundedSemaphore(3)
_planner_build_slots = threading.BoundedSemaphore(1)
# Journey pages also live on disk: see kept_pages. Two weeks, as timetables change.
_kept_journeys = KeptPages(DATA_DIR / "journey-pages", 14 * 86400)
HEAVY_BUILD_WAIT_SECONDS = 8
# A journey page waits longer: the one planner slot may be building a page
# ahead (5 to 20 seconds), and two planners at once pushed the server past
# its memory and restarted it.
PLANNER_WAIT_SECONDS = 25
# A page waiting for a slot holds one of the server's 40 worker threads while it
# waits. A search engine asking for train routes faster than they are built
# filled all 40 with waiting pages, and nothing else on the site was answered,
# the TV stream included. So only a few may wait; the rest are told to come back.
PAGES_WAITING = 4
_heavy_line = threading.BoundedSemaphore(PAGES_WAITING)
_planner_line = threading.BoundedSemaphore(PAGES_WAITING)
_seo_cache_lock = threading.Lock()


def _wait_for_slot(slots, line, seconds: float) -> bool:
    """A build slot: at once if one is free, else after a wait of at most
    ``seconds``, if there is still room in the line for one more."""
    if slots.acquire(blocking=False):
        return True
    if not line.acquire(blocking=False):
        _runtime["pages_turned_away"] = _runtime.get("pages_turned_away", 0) + 1
        return False
    try:
        return slots.acquire(timeout=seconds)
    finally:
        line.release()


def _seo_lock_for(key: str) -> threading.Lock:
    with _seo_build_locks_guard:
        return _seo_build_locks.setdefault(key, threading.Lock())


def _seo_busy() -> HTTPException:
    """Tell crawlers to retry instead of indexing an incomplete fallback page."""
    return HTTPException(
        status_code=503,
        detail="Busy, try again shortly",
        headers={"Retry-After": "30", "Cache-Control": "no-store"},
    )


def _cached_page(key: str, seconds: int, build, light=None, *, heavy: bool = False, planner: bool = False) -> Response:
    now = time.monotonic()
    hit = _saved_page(key)
    if hit and now - hit[0] <= seconds:
        return Response(hit[1], media_type="text/html", headers={"Cache-Control": f"public, max-age={seconds}"})
    if planner:
        # The copy on disk, rather than minutes of planning or a refusal. The
        # night's run replaces it; a day-old copy is built again when there is room.
        kept_age = _kept_journeys.age(key)
        kept = _kept_journeys.get(key) if kept_age is not None else None
        if kept is not None:
            if kept_age <= JOURNEY_KEPT_FRESH_SECONDS or (_runtime.get("memory_now_mb") or 0.0) > JOURNEY_PLAN_BELOW_MB:
                return Response(kept, media_type="text/html", headers={"Cache-Control": "public, max-age=3600"})
            if hit is None:
                hit = (now - seconds - 1, kept)
    build_lock = _seo_lock_for(key)
    if not build_lock.acquire(timeout=0.5 if light is None else 0):
        if hit:
            return Response(hit[1], media_type="text/html", headers={"Cache-Control": "public, max-age=60"})
        if light is not None:
            return Response(light(), media_type="text/html", headers={"Cache-Control": "public, max-age=60"})
        raise _seo_busy()
    try:
        # Another request may have filled the cache while this one waited for
        # the same key. Recheck inside the lock to avoid duplicate live-board
        # calls and duplicate rendering work.
        now = time.monotonic()
        hit = _saved_page(key) or hit
        if hit and now - hit[0] <= seconds:
            return Response(hit[1], media_type="text/html", headers={"Cache-Control": f"public, max-age={seconds}"})

        heavy_slot = False
        slots = _planner_build_slots if planner else _seo_heavy_build_slots
        if heavy or planner:
            # With nothing else to show (no older copy, no light version),
            # wait a few seconds for the page being built ahead to finish.
            if planner and (_runtime.get("memory_now_mb") or 0.0) > JOURNEY_PLAN_BELOW_MB:
                heavy_slot = False          # memory near the limit: no new route planning
            elif hit or light is not None:
                heavy_slot = slots.acquire(blocking=False)
            else:
                heavy_slot = (_wait_for_slot(slots, _planner_line, PLANNER_WAIT_SECONDS) if planner
                              else _wait_for_slot(slots, _heavy_line, HEAVY_BUILD_WAIT_SECONDS))
            if not heavy_slot:
                if hit:
                    return Response(hit[1], media_type="text/html", headers={"Cache-Control": "public, max-age=60"})
                if light is not None:
                    return Response(light(), media_type="text/html", headers={"Cache-Control": "public, max-age=60"})
                raise _seo_busy()
        try:
            try:
                hit = (time.monotonic(), build())
            except HTTPException:
                # Timetables still loading after a restart: the kept copy, if there is one.
                if not (planner and hit):
                    raise
                return Response(hit[1], media_type="text/html", headers={"Cache-Control": "public, max-age=60"})
            _store_page(key, hit)
            if planner:
                _kept_journeys.put(key, hit[1])
        finally:
            if heavy_slot:
                slots.release()
    finally:
        build_lock.release()
    return Response(hit[1], media_type="text/html", headers={"Cache-Control": f"public, max-age={seconds}"})


@app.get("/stations", include_in_schema=False)
def stations_page(request: Request):
    from .seo_pages import stations_index
    origin = _site_origin(request)
    return _cached_page("stations", 3600, lambda: stations_index(origin, _stations()))


@app.get("/stations/{letter}", include_in_schema=False)
def stations_letter_page_route(letter: str, request: Request):
    from .seo_pages import stations_letter_page
    wanted = str(letter).strip().upper()
    if not re.fullmatch(r"[A-Z]", wanted):
        raise HTTPException(status_code=404, detail="Station directory page not found")
    if letter != letter.lower():
        return RedirectResponse(f"/stations/{wanted.lower()}", status_code=301)
    stations = _stations()
    if not any(row["name"][:1].upper() == wanted for row in stations):
        raise HTTPException(status_code=404, detail="Station directory page not found")
    origin = _site_origin(request)
    return _cached_page(f"stations:{wanted}", 3600, lambda: stations_letter_page(origin, wanted, stations))


@app.get("/station/{name}", include_in_schema=False)
def station_page_route(name: str, request: Request):
    from .seo_pages import crs_from_path, station_page
    crs = crs_from_path(name)
    station = next((row for row in _stations() if row["crs"] == crs), None) if crs else None
    if station is None:
        raise HTTPException(status_code=404, detail="Station not found")
    if name != station["path"].rsplit("/", 1)[-1]:
        return RedirectResponse(station["path"], status_code=301)  # one address per station
    origin = _site_origin(request)

    def build() -> str:
        board = None
        if smart_places is not None:
            try:
                board = smart_places.rail_board(crs, 16)
            except Exception:
                board = None
        others = sorted(
            (row for row in _stations() if row["crs"] != crs),
            key=lambda row: _haversine_km(station["lat"], station["lon"], row["lat"], row["lon"]),
        )[:6]
        facts: dict = {}
        if smart_places is not None:
            try:
                facts["direct"] = smart_places.direct_destinations(crs)
            except Exception:
                facts["direct"] = None
            try:
                facts["bus_stops"] = smart_places.bus_stops_near(station["lat"], station["lon"])
            except Exception:
                pass
        try:
            facts["engineering"] = schedules.replacements_at(crs) or []
        except Exception:
            pass
        facts["replacement_stops"] = rail_replacement.at(crs)
        try:
            from .rail_specials import passing_near
            facts["specials"] = passing_near(_specials_today(), station["lat"], station["lon"], 1,
                                             after=datetime.now(timezone.utc))
        except Exception:
            pass
        # From National Rail (Rail Data Marketplace): its Knowledgebase (step-free
        # access, staffing, ticket office, toilets...), notices, each operator's status.
        on = rdm.status()
        extras = _page_extras(operators=_operator_rows,
                              **({"knowledge": lambda: rdm.station(crs)} if on.get("stations") else {}),
                              **({"notices": lambda: _station_notices(crs)} if on.get("disruptions") else {}))
        operators = extras.pop("operators", None) or _operator_status_cache[1]
        facts.update(extras)
        # Each direct destination links to its route page ("Hinckley to Leicester trains").
        from .route_pages import route_path
        paths = {row["crs"]: route_path(station, row) for row in _stations() if row["crs"] != crs}
        by_crs = {row["crs"]: row for row in _stations()}
        popular = [{"name": by_crs[b]["name"], "path": paths[b], "trains": n}
                   for b, n in popular_routes.from_station(crs) if b in by_crs and b in paths]
        if isinstance(board, dict):
            try:
                _board_fares(crs, board.get("departures") or [])
            except Exception:
                pass
        return station_page(origin, station, board, others, operators, settings.trainline_affiliate_url, facts, paths, popular)
    # A reduced station shell is not a safe crawl fallback: at scale it makes
    # thousands of distinct URLs look like thin duplicates. The cache helper
    # will serve an expired complete copy while this page is rebuilding, or a
    # non-cacheable 503 when no complete copy exists yet.
    return _cached_page(f"station:{crs}", 600, build, heavy=True)


@app.get("/trains/{pair}", include_in_schema=False)
def route_page_route(pair: str, request: Request):
    from .route_pages import resolve, route_page, route_path
    found = resolve(pair, _stations())
    if found is None:
        raise HTTPException(status_code=404, detail="Route not found")
    frm, to = found
    if pair != route_path(frm, to).rsplit("/", 1)[-1]:
        return RedirectResponse(route_path(frm, to), status_code=301)
    origin = _site_origin(request)

    def build() -> str:
        data = None
        if smart_places is not None:
            try:
                data = smart_places.direct_trains(frm["crs"], to["crs"])
            except Exception:
                data = None
        works: list[str] = []
        try:
            # Days when replacement buses serve both ends: engineering on this route.
            ends = [{row["day"] for row in (schedules.replacements_at(code) or [])} for code in (frm["crs"], to["crs"])]
            works = sorted(ends[0] & ends[1])
        except Exception:
            works = []
        try:
            fares = rail_fares.between(frm["crs"], to["crs"], railcard="YNG")   # with the national ⅓-off railcards too
        except Exception:
            fares = []
        # What the timetable cannot say: closures in National Rail's notices,
        # and trains cancelled in the live feed. Picked up here, not by hand.
        from .route_status import route_notices, with_cancellations
        from .timeutils import london_tz as _london_zone
        notices: list[dict] = []
        if rdm.status().get("disruptions"):
            told = _page_extras(frm=lambda: _station_notices(frm["crs"]), to=lambda: _station_notices(to["crs"]))
            try:
                notices = route_notices(frm["name"], to["name"], told.get("frm") or [], told.get("to") or [],
                                        today=datetime.now(_london_zone()).date())
            except Exception:
                notices = []
        if data and data.get("trains"):
            try:
                data = {**data, "trains": with_cancellations(data["trains"], state.rail_notes.get, data.get("day") or "")}
            except Exception:
                pass
        reliability = None
        if history_store is not None and data and data.get("trains"):
            try:
                hours = {t["train_uid"]: int(str(t["depart"])[:2]) for t in data["trains"]
                         if t.get("train_uid") and not t.get("bus") and str(t.get("depart") or "")[:2].isdigit()}
                reliability = history_store.route_reliability(hours)
            except Exception:
                reliability = None
        return route_page(origin, frm, to, data, settings.trainline_affiliate_url, engineering_days=works, fares=fares,
                          related=_related_train_routes(frm, to), notices=notices, reliability=reliability)
    # Short: live cancellations and notices change through the day.
    return _cached_page(f"route:{frm['crs']}:{to['crs']}", 180, build, heavy=True)


RELATED_TRAIN_ROUTES = 8


def _related_train_routes(frm: dict, to: dict) -> list[tuple[str, list]]:
    """The other busiest direct routes from each end, linked from a route page.

    A route page was reached only from its first station's page; now each is
    also linked from its neighbours' pages.
    """
    from .route_pages import route_path
    by_crs = {row["crs"]: row for row in _stations()}
    groups = []
    for here, skip in ((frm, to), (to, frm)):
        rows = [(f"{here['name']} to {by_crs[b]['name']}", route_path(here, by_crs[b]), n)
                for b, n in popular_routes.from_station(here["crs"]) if b in by_crs and b != skip["crs"]]
        groups.append((f"More direct trains from {here['name']}", rows[:RELATED_TRAIN_ROUTES]))
    return groups


def _timetable_compare(kind: str):
    from .timeutils import london_tz
    from .timetable_change import nearest_change, operators_compared, pick_days
    today = datetime.now(london_tz()).date()
    change = nearest_change(today)
    before_days, after_days = pick_days(timetable_snapshots.days(), change, kind)
    before = [s for s in (timetable_snapshots.load(d) for d in before_days) if s]
    after = [s for s in (timetable_snapshots.load(d) for d in after_days) if s]
    return today, change, before, after, (operators_compared(before, after) if before and after else [])


def _timetable_kind(day: str | None) -> str:
    return day if day in {"weekday", "saturday", "sunday"} else "weekday"


@app.get("/api/timetable-change")
def timetable_change_api(request: Request, day: str | None = None, operator: str | None = None):
    """Trains before and after the nearest timetable change, by operator (or one operator in detail)."""
    _enforce_public_budget(request, lookup_request_budget)
    from .timetable_change import delivery, operator_detail
    kind = _timetable_kind(day)
    today, change, before, after, rows = _timetable_compare(kind)
    out = {"change": change.isoformat(), "kind": kind, "kept_days": timetable_snapshots.days(),
           "before_days": [s["day"] for s in before], "after_days": [s["day"] for s in after], "operators": rows}
    if operator:
        names = {s["crs"]: s["name"] for s in _stations()}
        out["detail"] = operator_detail(before, after, operator, names) if before and after else None
        out["delivery"] = delivery(history_store.operator_days(operator, days=120), change) if history_store else None
    return out


@app.get("/timetable-change", include_in_schema=False)
def timetable_change_page(request: Request, day: str | None = None):
    from .timetable_pages import national_page
    kind = _timetable_kind(day)
    origin = _site_origin(request)
    def build():
        today, change, before, after, rows = _timetable_compare(kind)
        return national_page(origin, change, kind, rows, today)
    return _cached_page(f"timetable-change:{kind}", 900, build, heavy=True)


@app.get("/timetable-change/{operator_slug}", include_in_schema=False)
def timetable_change_operator_page(operator_slug: str, request: Request, day: str | None = None):
    from .seo_pages import slug
    from .timetable_change import delivery, operator_detail
    from .timetable_pages import operator_page
    kind = _timetable_kind(day)
    origin = _site_origin(request)
    def build():
        today, change, before, after, rows = _timetable_compare(kind)
        match = next((r["operator"] for r in rows if slug(r["operator"]) == operator_slug), None)
        if match is None:
            raise HTTPException(status_code=404, detail="No timetable change for this operator")
        names = {s["crs"]: s["name"] for s in _stations()}
        detail = operator_detail(before, after, match, names)
        served = delivery(history_store.operator_days(match, days=120), change) if history_store else None
        return operator_page(origin, change, kind, detail, served, today)
    return _cached_page(f"timetable-change:{operator_slug}:{kind}", 900, build, heavy=True)


@app.get("/operators", include_in_schema=False)
def operators_page(request: Request):
    from .seo_pages import operators_index
    origin = _site_origin(request)
    return _cached_page("operators", 90, lambda: operators_index(origin, _operator_rows()))


@app.get("/operators/league-table", include_in_schema=False)
def operators_league_page(request: Request):
    from .seo_pages import operators_league
    return Response(operators_league(_site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/operator/{name}", include_in_schema=False)
def operator_page_route(name: str, request: Request):
    from .line_status import PASSENGER_OPERATORS
    from .seo_pages import operator_page, slug
    wanted = next((op for op in sorted(set(PASSENGER_OPERATORS.values())) if slug(op) == name), None)
    if wanted is None:
        raise HTTPException(status_code=404, detail="Operator not found")
    origin = _site_origin(request)

    def build() -> str:
        row = next((r for r in _operator_rows() if r["operator"] == wanted), None) or {
            "operator": wanted, "status": "unknown", "label": "No trains reporting", "running": 0, "late": 0,
            "cancelled": 0, "average_delay": 0, "worst": []}
        return operator_page(origin, row)
    return _cached_page(f"operator:{wanted}", 90, build)


@app.get("/discover-archive", include_in_schema=False)
def discover_archive_page(request: Request):
    from .discover_archive import archive_index
    days = history_store.sighting_days() if history_store is not None else []
    return _cached_page("discover-archive", 300, lambda: archive_index(_site_origin(request), days))


@app.get("/discover/{day}", include_in_schema=False)
def discover_day_page(day: str, request: Request):
    from .discover_archive import day_page
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or history_store is None:
        raise HTTPException(status_code=404, detail="No archive for that day")
    rows = history_store.sightings_on(day)
    if not rows:
        raise HTTPException(status_code=404, detail="No archive for that day")
    days = sorted(d for d, _ in history_store.sighting_days(limit=400))
    i = days.index(day) if day in days else -1
    previous = days[i - 1] if i > 0 else None
    following = days[i + 1] if 0 <= i < len(days) - 1 else None
    return _cached_page(f"discover:{day}", 300, lambda: day_page(_site_origin(request), day, rows, previous, following))


@app.get("/api/airports")
def airports_api():
    """The airports with pages, for markers on the map."""
    from .airport_pages import AIRPORTS, airport_path
    return JSONResponse([{"name": a["name"], "iata": a["iata"], "lat": a["lat"], "lon": a["lon"],
                          "elevation_ft": a["elevation_ft"], "path": airport_path(a)}
                         for a in AIRPORTS], headers={"Cache-Control": "public, max-age=86400"})


def _bus_routes() -> list[dict]:
    service = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    if service is None:
        return []
    from .bus_timetable import route_index
    try:
        return route_index(service)
    except Exception:
        return []


_BUS_ROUTE_SLUGS: tuple[int, dict, dict] | None = None


def _bus_route_slugs() -> tuple[dict, dict]:
    """({(operator slug, route slug): route}, {operator slug: [routes]}), built once per route list.

    Each /bus page slugged every one of tens of thousands of routes (two
    regular expressions each) to find its own.
    """
    global _BUS_ROUTE_SLUGS
    from .seo_pages import slug
    routes = _bus_routes()
    cached = _BUS_ROUTE_SLUGS
    if cached is not None and cached[0] == id(routes):
        return cached[1], cached[2]
    by_route: dict = {}
    by_operator: dict = {}
    for row in routes:
        op = slug(row["operator"])
        by_route.setdefault((op, slug(row["route"])), row)
        by_operator.setdefault(op, []).append(row)
    _BUS_ROUTE_SLUGS = (id(routes), by_route, by_operator)
    return by_route, by_operator


def _fleet_vehicle_path(operator: str | None, vehicle: str | None) -> str | None:
    from .fleet_pages import vehicle_path
    return vehicle_path(operator, vehicle) if operator and vehicle else None


def _bus_ids_live(code: str) -> dict[str, object]:
    """This operator's buses on the road now, by vehicle reference."""
    out: dict[str, object] = {}
    for row in state.all(include_trains=False, include_buses=True, include_vessels=False):
        if row.type == "bus" and str(row.operator or "").upper() == code and row.vehicle_ref:
            out[str(row.vehicle_ref)] = row
    return out


@app.get("/fleet", include_in_schema=False)
def fleet_index_route(request: Request):
    from .fleet_pages import fleet_index
    if history_store is None:
        raise HTTPException(status_code=503, detail="Fleet history is starting")
    origin = _site_origin(request)
    return _cached_page("fleet", 600, lambda: fleet_index(origin, history_store.bus_operators(), history_store.operator_names()))


@app.get("/fleet/{code}", include_in_schema=False)
def fleet_operator_route(code: str, request: Request):
    from .fleet_pages import fleet_page, operator_label
    if history_store is None:
        raise HTTPException(status_code=503, detail="Fleet history is starting")
    code = code.upper()
    if not re.fullmatch(r"[A-Z0-9]{2,12}", code):
        raise HTTPException(status_code=404, detail="Operator not found")
    origin = _site_origin(request)

    def build() -> str:
        vehicles = history_store.bus_fleet(code)
        if not vehicles:
            raise HTTPException(status_code=404, detail="No buses seen for this operator")
        return fleet_page(origin, code, operator_label(code, history_store.operator_names()), vehicles, set(_bus_ids_live(code)))
    return _cached_page(f"fleet:{code}", 300, build, heavy=True)


@app.get("/fleet/{code}/find", include_in_schema=False)
def fleet_find_route(code: str, q: str = ""):
    """The fleet page's "find a bus by its number" box."""
    from .fleet_pages import fleet_path, vehicle_path, vehicle_slug
    code = code.upper()
    if history_store is None or not re.fullmatch(r"[A-Z0-9]{2,12}", code):
        raise HTTPException(status_code=404, detail="Operator not found")
    def key(value: str) -> str:
        # "YX13 ABC", "yx13abc" and "yx13-abc" are the same bus.
        return vehicle_slug(value).replace("-", "")
    wanted = key(q)
    fleet = history_store.bus_fleet(code, days=90) if wanted else []
    match = next((v["vehicle"] for v in fleet if key(v["vehicle"]) == wanted), None)
    if match is None:
        # A partial number: the first bus whose number contains it.
        match = next((v["vehicle"] for v in fleet if wanted in key(v["vehicle"])), None)
    target = vehicle_path(code, match) if match else fleet_path(code)
    return RedirectResponse(target, status_code=303, headers={"X-Robots-Tag": "noindex"})


@app.get("/fleet/{code}/{vehicle}", include_in_schema=False)
def fleet_vehicle_route(code: str, vehicle: str, request: Request):
    from .fleet_pages import operator_label, vehicle_page, vehicle_slug
    if history_store is None:
        raise HTTPException(status_code=503, detail="Fleet history is starting")
    code = code.upper()
    if not re.fullmatch(r"[A-Z0-9]{2,12}", code):
        raise HTTPException(status_code=404, detail="Operator not found")
    match = next((v["vehicle"] for v in history_store.bus_fleet(code, days=90) if vehicle_slug(v["vehicle"]) == vehicle), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Bus not found")
    origin = _site_origin(request)

    def build() -> str:
        return vehicle_page(origin, code, operator_label(code, history_store.operator_names()), match,
                            history_store.bus_vehicle(code, match), _bus_ids_live(code).get(match))
    return _cached_page(f"fleet:{code}:{match}", 120, build, heavy=True)


@app.get("/buses", include_in_schema=False)
def buses_page(request: Request):
    from .bus_route_pages import buses_index
    return _cached_page("buses", 600, lambda: buses_index(_site_origin(request), _bus_routes()))


@app.get("/bus/{operator}", include_in_schema=False)
def bus_operator_page(operator: str, request: Request):
    from .bus_route_pages import operator_routes_page
    routes = _bus_route_slugs()[1].get(operator) or []
    if not routes:
        raise HTTPException(status_code=404, detail="Bus operator not found")
    return _cached_page(f"bus-op:{operator}", 600, lambda: operator_routes_page(_site_origin(request), routes[0]["operator"], routes,
                                                                             _fleets_for(routes[0]["operator"])))


def _fleets_for(operator_name: str) -> list[tuple[str, str]]:
    """The fleet pages (in the sitemap: 5+ buses this week) of the operator with this name."""
    from .fleet_pages import fleet_path
    if history_store is None:
        return []
    try:
        names = history_store.operator_names()
        busy = {row["operator"] for row in history_store.bus_operators() if row["vehicles"] >= 5}
    except Exception:
        return []
    wanted = str(operator_name or "").strip().casefold()
    return [(f"{name} fleet", fleet_path(code)) for code, name in sorted(names.items())
            if code in busy and str(name or "").strip().casefold() == wanted]


@app.get("/bus/{operator}/{route}", include_in_schema=False)
def bus_route_page(operator: str, route: str, request: Request):
    from .bus_route_pages import live_on_route, route_page
    from .bus_timetable import route_profile
    found = _bus_route_slugs()[0].get((operator, route))
    if found is None:
        raise HTTPException(status_code=404, detail="Bus route not found")
    origin = _site_origin(request)

    def build() -> str:
        profile = route_profile(smart_places.bus_timetables, found["region"], found["operator"], found["route"])
        if profile is None:
            raise HTTPException(status_code=404, detail="Bus route not found")
        buses = state.live_buses()          # read only: copying every live bus per page was costly
        from .bus_route_pages import neighbour_routes
        siblings = [r for r in _bus_route_slugs()[1].get(operator) or [] if r["operator"] == found["operator"]]
        return route_page(origin, profile, live_on_route(profile, buses), _fleets_for(found["operator"]),
                          related=neighbour_routes(siblings, found["route"]))
    return _cached_page(f"bus:{operator}/{route}", 120, build, heavy=True)


@app.get("/towns", include_in_schema=False)
def towns_page(request: Request):
    from .town_pages import towns_index
    return Response(towns_index(_site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/town/{name}", include_in_schema=False)
def town_page_route(name: str, request: Request):
    from .airport_pages import AIRPORTS, airport_path
    from .named_lines import LINES, line_path, on_track, resolve, track_for
    from .town_pages import BUS_KM, ROAD_KM, bbox, find, km, town_page
    town = find(name)
    if town is None:
        raise HTTPException(status_code=404, detail="Town not found")
    origin = _site_origin(request)

    def build() -> str:
        stations = _stations()
        centre = next((row for row in stations if row["crs"] == town[1]), None)
        if centre is None:
            raise HTTPException(status_code=503, detail="Station directory is loading", headers={"Retry-After": "60"})
        lat, lon = centre["lat"], centre["lon"]
        board = None
        if smart_places is not None:
            try:
                board = smart_places.rail_board(town[1], 12)
            except Exception:
                board = None
        buses = [row for row in state.all(bbox=bbox(lat, lon, BUS_KM), include_trains=False, include_vessels=False, bus_limit=3000)
                 if row.type == "bus" and km(lat, lon, row.lat, row.lon) <= BUS_KM]
        roads = sorted((e for e in state.all_events(bbox=bbox(lat, lon, ROAD_KM))
                        if e.type in {"road", "incident"} and km(lat, lon, e.lat, e.lon) <= ROAD_KM),
                       key=lambda e: (e.type != "incident", km(lat, lon, e.lat, e.lon)))
        lines = []
        for line in LINES:
            points = resolve(line, stations)
            track = track_for(line, points, build=False)
            if any(p["crs"] == town[1] for p in points) or (track is not None and on_track(track, lat, lon) is not None):
                lines.append({"name": line["name"], "path": line_path(line["name"])})
        nearest = min(AIRPORTS, key=lambda a: km(lat, lon, a["lat"], a["lon"]))
        distance = km(lat, lon, nearest["lat"], nearest["lon"])
        airport = {"name": nearest["name"], "path": airport_path(nearest), "km": distance} if distance <= 90 else None
        return town_page(origin, town, centre, stations, board, buses, roads, lines, airport)
    return _cached_page(f"town:{town[1]}", 120, build, heavy=True)


@app.get("/airports", include_in_schema=False)
def airports_page(request: Request):
    from .airport_pages import airports_index
    return Response(airports_index(_site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


def _airport_aircraft_snapshot(airport: dict, radius_nm: float) -> list[Vehicle]:
    """Return the primed regional sample before making a point request."""
    if adsb_sar_collector is None:
        return []
    retained_lookup = getattr(adsb_sar_collector, "retained_nearby", None)
    if callable(retained_lookup):
        try:
            rows, source_name = retained_lookup(
                airport["lat"], airport["lon"], float(radius_nm) * 1.15078
            )
            # A source with no rows means the fresh snapshot covered the
            # airport and correctly found no aircraft there.
            if source_name is not None:
                return rows
        except Exception:
            pass
    try:
        return adsb_sar_collector.fetch_nearby(
            airport["lat"], airport["lon"], radius_nm
        )[0]
    except Exception:
        return []


@app.get("/airport/{name}", include_in_schema=False)
def airport_page_route(name: str, request: Request):
    from .airport_pages import RADIUS_NM, airport_page, find
    airport = find(name)
    if airport is None:
        raise HTTPException(status_code=404, detail="Airport not found")
    origin = _site_origin(request)

    def build() -> str:
        planes = _airport_aircraft_snapshot(airport, RADIUS_NM)
        return airport_page(origin, airport, planes, _runway_summary(airport, planes))
    return _cached_page(f"airport:{airport['iata']}", 60, build)


_metar_feed = None


def _airport_runways(airport: dict, planes: list) -> dict:
    """Runways in use from live planes, else from the wind in the latest METAR."""
    global _metar_feed
    from .airport_pages import AIRPORTS
    from .airport_runways import MetarFeed, runways_in_use
    if _metar_feed is None:
        _metar_feed = MetarFeed()
    report = _metar_feed.report(airport["icao"], [a["icao"] for a in AIRPORTS])
    state = runways_in_use(airport, planes, report["wind"] if report else None)
    state["metar"] = report["raw"] if report else None
    return state


def _runway_summary(airport: dict, planes: list) -> str | None:
    from .airport_runways import summary
    try:
        return summary(_airport_runways(airport, planes))
    except Exception:
        return None


@app.get("/api/airports/{iata}/runways")
def airport_runways_api(iata: str):
    """Runways in use and the wind at one airport, for the app's airport panel."""
    from .airport_pages import AIRPORTS, RADIUS_NM
    from .airport_runways import summary
    airport = next((a for a in AIRPORTS if a["iata"] == iata.upper()), None)
    if airport is None:
        raise HTTPException(status_code=404, detail="Airport not found")
    planes = _airport_aircraft_snapshot(airport, RADIUS_NM)
    state = _airport_runways(airport, planes)
    return JSONResponse({**state, "summary": summary(state)}, headers={"Cache-Control": "public, max-age=60"})


@app.get("/railway-lines", include_in_schema=False)
def railway_lines_page(request: Request):
    from .named_lines import lines_index
    return Response(lines_index(_site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/railway-line/{name}", include_in_schema=False)
def railway_line_page(name: str, request: Request):
    from .named_lines import LINES, line_page, resolve
    from .seo_pages import slug
    line = next((row for row in LINES if slug(row["name"]) == name), None)
    if line is None:
        raise HTTPException(status_code=404, detail="Railway line not found")
    origin = _site_origin(request)
    return _cached_page(f"line:{name}", 90, lambda: line_page(origin, line, resolve(line, _stations()), _live_trains()))


@app.get("/guides", include_in_schema=False)
def guides_page(request: Request):
    from .seo_pages import guides_index
    return Response(guides_index(_site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/guides/{name}", include_in_schema=False)
def guide_page_route(name: str, request: Request):
    from .seo_pages import guide_page, guide_slugs
    if name not in guide_slugs():
        raise HTTPException(status_code=404, detail="Guide not found")
    return Response(guide_page(_site_origin(request), name), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/military-aircraft-tracker", include_in_schema=False)
@app.get("/helicopter-tracker", include_in_schema=False)
@app.get("/police-helicopter-tracker", include_in_schema=False)
@app.get("/air-ambulance-tracker", include_in_schema=False)
@app.get("/what-plane-is-above-me", include_in_schema=False)
def aircraft_landing_page_route(request: Request):
    from .aircraft_seo_pages import aircraft_landing_page
    return Response(
        aircraft_landing_page(_site_origin(request), request.url.path, _aircraft_now()),
        media_type="text/html",
        headers={"Cache-Control": "public, max-age=60"},
    )


_aircraft_now_cache: tuple[float, dict] = (-1e9, {})


def _aircraft_now() -> dict | None:
    """The live numbers on the aircraft pages, made at most once a minute."""
    global _aircraft_now_cache
    if time.monotonic() - _aircraft_now_cache[0] > 60:
        from .aircraft_seo_pages import live_aircraft
        try:
            items = state.all(max_age_minutes=3, include_trains=False, include_buses=False, include_vessels=False)
            _aircraft_now_cache = (time.monotonic(), live_aircraft(items))
        except Exception:
            return None
    return _aircraft_now_cache[1]


@app.get("/live-trains/birmingham-new-street", include_in_schema=False)
def birmingham_trains_moved():
    """A page of words about a station that has its own live page: one address for both."""
    return RedirectResponse("/station/birmingham-new-street-bhm", status_code=301)


@app.get("/uk-train-cancellations", include_in_schema=False)
def train_cancellations_moved():
    """The same question /rail-now answers with live numbers."""
    return RedirectResponse("/rail-now", status_code=301)


@app.get("/planes-over/birmingham", include_in_schema=False)
@app.get("/live-buses/leicester", include_in_schema=False)
def marketing_landing_page_route(request: Request):
    from .marketing_pages import marketing_page
    return Response(marketing_page(_site_origin(request), request.url.path), media_type="text/html", headers={"Cache-Control": "public, max-age=3600"})


def _popular_route_paths(stations: list[dict]) -> list[str]:
    """Each station's busiest direct train routes ("Coventry to Birmingham New Street trains")."""
    from .route_pages import route_path
    by_crs = {row["crs"]: row for row in stations}
    return [route_path(by_crs[a], by_crs[b]) for a, b, _ in popular_routes.pairs() if a in by_crs and b in by_crs]


@app.get("/journeys", include_in_schema=False)
def journeys_index_route(request: Request):
    from .journey_pages import journeys_index, town_pairs
    origin = _site_origin(request)
    return _cached_page("journeys:index", 3600, lambda: journeys_index(origin, town_pairs({row["crs"]: row for row in _stations()})))


@app.get("/journeys/{pair}", include_in_schema=False)
def journey_page_route(pair: str, request: Request):
    """"Hinckley to Coventry by bus and train": real planned journeys for a weekday morning."""
    from .journey_pages import JOURNEY_KM, journey_path, km, resolve
    found = resolve(pair)
    if found is None:
        raise HTTPException(status_code=404, detail="Journey not found")
    a, b = found
    if pair != journey_path(a[0], b[0]).rsplit("/", 1)[-1]:
        return RedirectResponse(journey_path(a[0], b[0]), status_code=301)
    by_crs = {row["crs"]: row for row in _stations()}
    sa, sb = by_crs.get(a[1]), by_crs.get(b[1])
    if sa is None or sb is None:
        raise HTTPException(status_code=503, detail="Station directory is loading", headers={"Retry-After": "60"})
    if km(sa["lat"], sa["lon"], sb["lat"], sb["lon"]) > JOURNEY_KM:
        raise HTTPException(status_code=404, detail="Journey not found")
    origin = _site_origin(request)
    return _cached_page(_journey_key(a, b), JOURNEY_PAGE_SECONDS, _journey_builder(origin, a, b, sa, sb), planner=True)


JOURNEY_PAGE_SECONDS = 6 * 3600
JOURNEY_KEPT_FRESH_SECONDS = 24 * 3600
JOURNEY_PREBUILD_AFTER_SECONDS = 4 * 3600     # rebuilt in the background before visitors see it expire


def _journey_key(a: tuple, b: tuple) -> str:
    return f"journey:{a[1]}:{b[1]}"


def _journey_builder(origin: str, a: tuple, b: tuple, sa: dict, sb: dict):
    from .journey_pages import LEAVE_AT, journey_page, next_weekday
    from .route_pages import route_path
    from .timeutils import london_tz
    from .transit_planner import TransitPlanner

    def build() -> str:
        on = next_weekday(datetime.now(london_tz()).date())
        when = datetime(on.year, on.month, on.day, *LEAVE_AT, tzinfo=london_tz())
        planner = TransitPlanner(rail_planner, getattr(smart_places, "bus_timetables", None) if smart_places is not None else None)
        planner.blocked_stops = _blocked_bus_stops
        ends = ((sa["lat"], sa["lon"]), (sb["lat"], sb["lon"]))
        transit = planner.plan(*ends, when)
        if transit.get("status") == "preparing" or transit.get("note"):
            # Timetables still loading: no half page for a crawler to keep.
            raise HTTPException(status_code=503, detail="Timetables are loading", headers={"Retry-After": "300"})
        buses = planner.plan(*ends, when, modes=frozenset({"bus"}))
        for run, result in (("page:transit", transit), ("page:bus", buses)):
            _planner_timings.append({"at": datetime.now(timezone.utc).strftime("%H:%M:%S"), "mode": run,
                                     "journeys": len(result.get("journeys") or []), **(result.get("took_ms") or {})})
        try:
            _add_train_fares(transit.get("journeys") or [])
        except Exception:
            pass
        direct = any(x == b[1] for x, _ in popular_routes.from_station(a[1]))
        train_path = route_path(sa, sb) if direct else None
        return journey_page(origin, a, b, sa, sb, on, transit, buses, train_path)
    return build


def _prebuild_journey_pages_once(progress: dict | None = None) -> dict:
    """Build every journey page that is missing or over four hours old, one at a time.

    Visitors and crawlers then get a page straight from the cache, and the
    areas these journeys cover have their bus times in memory after a restart.
    """
    from .journey_pages import town_pairs
    done = {"built": 0, "fresh": 0, "failed": 0}
    by_crs = {row["crs"]: row for row in _stations()}
    origin = _site_origin(None)
    for a, b in town_pairs(by_crs):
        key = _journey_key(a, b)
        with _seo_cache_lock:
            hit = _seo_page_cache.get(key)
        kept_age = _kept_journeys.age(key)
        if (hit and time.monotonic() - hit[0] < JOURNEY_PREBUILD_AFTER_SECONDS) or (
                kept_age is not None and kept_age < JOURNEY_KEPT_FRESH_SECONDS / 2):
            done["fresh"] += 1
            continue
        if not _prebuild_hour():
            break                            # morning: the rest waits for tonight
        # Not on top of a server already short of memory: wait for it to
        # settle, and leave the page for the next round if it does not.
        if not _memory_settles(JOURNEY_PREBUILD_BELOW_MB, JOURNEY_PREBUILD_MEMORY_WAIT_SECONDS):
            done["failed"] += 1
            done["waited_for_memory"] = done.get("waited_for_memory", 0) + 1
            continue
        # The one planner slot, shared with visitors: two planners at once
        # took the server past its memory. A visitor waits for at most the
        # page being built (PLANNER_WAIT_SECONDS).
        if not _planner_build_slots.acquire(timeout=60):
            done["failed"] += 1
            continue
        if progress is not None:
            progress["current"] = f"{a[0]} to {b[0]}"
        try:
            page = _journey_builder(origin, a, b, by_crs[a[1]], by_crs[b[1]])()
            _store_page(key, (time.monotonic(), page))
            _kept_journeys.put(key, page)
            done["built"] += 1
        except Exception:
            done["failed"] += 1
        finally:
            _planner_build_slots.release()
            _memory.trim()
        if progress is not None:
            progress.update(done, running=True)
        time.sleep(JOURNEY_PREBUILD_PAUSE_SECONDS)
    return done


JOURNEY_PREBUILD_PAUSE_SECONDS = 1.0
JOURNEY_PREBUILD_BELOW_MB = 1450
JOURNEY_PREBUILD_MEMORY_WAIT_SECONDS = 120.0


def _memory_settles(below_mb: float, wait_seconds: float) -> bool:
    """True once the server's memory is below ``below_mb``, waiting up to ``wait_seconds`` (trimming as it waits)."""
    deadline = time.monotonic() + wait_seconds
    while True:
        resident = _memory_mb()
        if resident is None or resident < below_mb:
            return True
        if time.monotonic() >= deadline:
            return False
        _memory.trim()
        time.sleep(min(10.0, max(0.0, deadline - time.monotonic())))
_journey_prebuild_status: dict = {}


# Building journey pages ahead takes several hundred MB at a time on a 2 GB
# server: it ran all day and pushed memory to the limit. Night hours only
# (UK time); visitors still get any page built on demand.
JOURNEY_PREBUILD_HOURS = range(1, 6)


def _prebuild_hour(now: datetime | None = None) -> bool:
    return (now or datetime.now(timezone.utc)).astimezone(london_tz_for_shed()).hour in JOURNEY_PREBUILD_HOURS


async def _journey_prebuild_loop() -> None:
    await asyncio.sleep(240)                 # the bus and train timetables load first
    while True:
        if not _prebuild_hour():
            _journey_prebuild_status.update(running=False, waiting="for the night (01:00-06:00)")
            await asyncio.sleep(600)
            continue
        started = time.monotonic()
        try:
            result = await asyncio.to_thread(_prebuild_journey_pages_once, _journey_prebuild_status)
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {exc}"}
        _journey_prebuild_status.clear()
        _journey_prebuild_status.update(result, running=False, at=datetime.now(timezone.utc).strftime("%H:%M:%S"),
                                        seconds=round(time.monotonic() - started))
        # Pages that failed (timetables still loading) are tried again soon.
        await asyncio.sleep(600 if result.get("failed") or result.get("error") else 1800)


# One sitemap per kind of page, listed in /sitemap.xml, so Search Console
# shows how many of each (stations, train routes, bus routes…) are indexed.
SITEMAP_KINDS = ("pages", "stations", "train-routes", "bus-routes", "journeys", "fleet")


def _sitemap_paths(kind: str) -> list[str]:
    from .aircraft_seo_pages import aircraft_landing_paths
    from .line_status import PASSENGER_OPERATORS
    from .seo_pages import guide_slugs, operator_path, station_letter_path
    stations = _stations()
    if settings.public_deployment and len(stations) < _MIN_PUBLIC_STATION_DIRECTORY:
        # A partial 200 sitemap can cause Google to forget thousands of valid
        # station URLs. Ask the crawler to retry until the stable directory is
        # available instead.
        raise HTTPException(status_code=503, detail="Station directory is loading",
                            headers={"Retry-After": "60", "Cache-Control": "no-store"})
    from .airport_pages import AIRPORTS, airport_path
    from .named_lines import LINES, line_path
    from .town_pages import TOWNS, town_path
    from .bus_route_pages import operator_path as bus_operator_path, route_path as bus_route_path
    from .marketing_pages import marketing_paths
    if kind == "pages":
        letters = sorted({row["name"][:1].upper() for row in stations if re.fullmatch(r"[A-Z]", row["name"][:1].upper())})
        return ["/", "/about", "/privacy", "/terms", "/data-licences", "/stations", "/operators", "/guides",
                "/operators/league-table", "/rail-now", "/sky-now", "/uk-now", "/roads-now", "/floods-now", "/weather-now", "/steam-today", "/engineering-today", "/engineering-weekend", "/did-you-know", "/timetable-change", "/widgets",
                "/railway-lines", *(line_path(line["name"]) for line in LINES),
                "/airports", *(airport_path(a) for a in AIRPORTS),
                "/towns", *(town_path(t[0]) for t in TOWNS),
                "/discover-archive", *(f"/discover/{d}" for d, n in (history_store.sighting_days(limit=400) if history_store else []) if n >= 3),
                *aircraft_landing_paths(),
                *marketing_paths(),
                *(f"/guides/{slug}" for slug in guide_slugs()),
                *(station_letter_path(letter) for letter in letters),
                *(operator_path(op) for op in sorted(set(PASSENGER_OPERATORS.values())))]
    if kind == "stations":
        return [row["path"] for row in stations]
    if kind == "train-routes":
        return list(_popular_route_paths(stations))
    if kind == "bus-routes":
        routes = _bus_routes()
        return ["/buses", *dict.fromkeys(bus_operator_path(r["operator"]) for r in routes),
                *(bus_route_path(r["operator"], r["route"]) for r in routes)]
    if kind == "journeys":
        # Only the pages there is a copy of: an address that answers "Busy"
        # teaches a search engine to come back less often.
        from .journey_pages import journey_path, town_pairs
        return ["/journeys", *(journey_path(a[0], b[0]) for a, b in town_pairs({row["crs"]: row for row in stations})
                               if _kept_journeys.age(_journey_key(a, b)) is not None)]
    if kind == "fleet":
        from .fleet_pages import named_operator
        names = history_store.operator_names() if history_store else {}
        return ["/fleet", *(f"/fleet/{o['operator'].lower()}" for o in (history_store.bus_operators() if history_store else [])
                            if o["vehicles"] >= 5 and named_operator(o["operator"], names))]
    raise HTTPException(status_code=404, detail="Sitemap not found")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request):
    origin = html_escape(_site_origin(request), quote=True)
    _sitemap_paths("stations")                     # 503 while the station directory is partial
    entries = "".join(f"<sitemap><loc>{origin}/sitemaps/{kind}.xml</loc></sitemap>" for kind in SITEMAP_KINDS)
    body = f'<?xml version="1.0" encoding="UTF-8"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</sitemapindex>'
    return Response(body, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/sitemaps/{name}.xml", include_in_schema=False)
def sitemap_part(name: str, request: Request):
    if name not in SITEMAP_KINDS:
        raise HTTPException(status_code=404, detail="Sitemap not found")
    origin = html_escape(_site_origin(request), quote=True)
    entries = "".join(f"<url><loc>{origin}{path}</loc></url>" for path in _sitemap_paths(name))
    body = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>'
    return Response(body, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/data-licences", include_in_schema=False)
def data_licences(request: Request):
    return _render_public_html("data-licences.html", request)


def _legal_page(filename: str, request: Request) -> Response:
    page = (LEGAL_DIR / filename).read_text(encoding="utf-8")
    seller = settings.seller_legal_name or "Seller details pending"
    email = settings.support_email or "Support contact pending"
    page = page.replace("{{SELLER_LEGAL_NAME}}", html_escape(seller))
    page = page.replace("{{SUPPORT_EMAIL}}", html_escape(email))
    page = page.replace("{{SUPPORT_EMAIL_URL}}", quote(email, safe="@.+-_"))
    page = page.replace("{{PUBLIC_BASE_URL}}", html_escape(_site_origin(request), quote=True))
    return Response(
        page,
        media_type="text/html",
        headers={"Cache-Control": "public, max-age=300, stale-while-revalidate=3600"},
    )


@app.get("/terms", include_in_schema=False)
def service_terms(request: Request):
    return _legal_page("terms.html", request)


_remote_bus_builds = None


@app.put("/internal/bus-timetables/{region}", include_in_schema=False)
async def receive_bus_timetable(region: str, request: Request):
    """A region built on Render Workflows (bus_workflow.py), uploaded over the private network.

    Written to the temp disk (big) while its SHA-256 is checked, then put in
    place of the old file (BusTimetableService.install_built).
    """
    import anyio
    token = settings.bus_build_token
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(status_code=404)
    timetables = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    from .bus_timetable import REGION_URLS
    if timetables is None or region not in REGION_URLS:
        raise HTTPException(status_code=404)
    expected = request.headers.get("x-content-sha256", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise HTTPException(status_code=400, detail="X-Content-SHA256 is required")
    import hashlib
    import tempfile
    incoming = Path(tempfile.gettempdir()) / f"{region}.{os.getpid()}.incoming.sqlite"
    digest, size, buffer = hashlib.sha256(), 0, bytearray()

    def write(handle, block: bytes) -> None:
        digest.update(block)
        handle.write(block)

    try:
        with incoming.open("wb") as handle:
            async for chunk in request.stream():
                buffer += chunk
                size += len(chunk)
                if len(buffer) >= 8 * 1024 * 1024:          # off the event loop, a few MB at a time
                    block, buffer = bytes(buffer), bytearray()
                    await anyio.to_thread.run_sync(write, handle, block)
            if buffer:
                await anyio.to_thread.run_sync(write, handle, bytes(buffer))
        if digest.hexdigest() != expected:
            raise HTTPException(status_code=422, detail="SHA-256 does not match; nothing installed")

        def check_and_install() -> None:
            import sqlite3
            try:
                with connect(f"file:{incoming}?mode=ro", uri=True) as con:
                    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.DatabaseError:
                tables = set()
            if not {"stops", "trips", "stop_times", "meta"} <= tables:
                raise HTTPException(status_code=422, detail="Not a built region; nothing installed")
            timetables.install_built(region, incoming)

        await anyio.to_thread.run_sync(check_and_install)
    finally:
        incoming.unlink(missing_ok=True)
    if _remote_bus_builds is not None:
        _remote_bus_builds.installed(region)
    return {"region": region, "bytes": size, "installed": True}


@app.get("/stats", include_in_schema=False)
def visit_stats(request: Request, key: str = "", days: int = 30):
    """Visit counts for the site's owner: /stats?key=<STATS_TOKEN>."""
    token = getattr(settings, "stats_token", "")
    if not token or not hmac.compare_digest(key.encode(), token.encode()):
        raise HTTPException(status_code=404)
    report = _visits().report(days=days)
    if "json" in request.query_params.get("format", ""):
        return JSONResponse(report, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
    from .visits import report_html
    return HTMLResponse(report_html(report), headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.get("/privacy", include_in_schema=False)
def privacy_notice(request: Request):
    return _legal_page("privacy.html", request)


def _share_payload_for(item) -> dict:
    """The safe shared facts for an item, with the nearest station for trains and buses."""
    nearest = None
    if item.type in {"train", "bus"}:
        best = None
        for station in _passenger_stations():
            distance = _haversine_km(item.lat, item.lon, station["lat"], station["lon"])
            if distance <= 15 and (best is None or distance < best[0]):
                best = (distance, station["name"])
        nearest = best[1] if best else None
    elif item.type in {"aircraft", "sar"} and bus_towns_service is not None:
        try:
            nearest = bus_towns_service.town(item.lat, item.lon)    # the town it is over
        except Exception:
            nearest = None
    payload = safe_share_payload(item, nearest)
    # Some feeds give the airports as codes ("BFS", "BHX"): look up the names.
    codes = all(re.fullmatch(r"[A-Z]{3,4}", str(payload.get(end) or "")) for end in ("origin", "destination"))
    if item.type == "aircraft" and not payload.get("sensitive") and (codes or not (payload.get("origin") and payload.get("destination"))):
        try:     # the airports, from the route lookup the aircraft panel has normally just made (cached)
            route = facing(flight_route_lookup.lookup(item.name, item.lat, item.lon), item.lat, item.lon,
                           track_of(item), getattr(item, "vertical_rate_fpm", None)) or {}
            names = [(route.get(end) or {}).get("name") for end in ("origin", "destination")]
            if all(names):
                payload["origin"], payload["destination"] = names
        except Exception:
            pass
    return payload


SHARE_PHOTO_MAX_BYTES = 4 * 1024 * 1024


def _share_photo(item):
    """(picture, credit) for a train's or plane's preview card, or (None, "").

    The same openly licensed Commons photos the photo lookup finds (licences
    that forbid commercial use or changes are already refused), credited on
    the card. A photo of the type rather than this exact train or aircraft
    says so on the card. Planespotters photos are never used here: they may
    only be shown as their own linked, credited thumbnail, not copied into
    our picture. Search and rescue stays without a photo.
    """
    if item.type not in {"train", "aircraft"}:
        return None, ""
    try:
        found = media_lookup.lookup(item)
        url = found.get("thumbnail_url") if found.get("ok") else None
        if not url or (item.type == "aircraft" and _wrong_livery(item, found)):
            return None, ""
        # The panel's 500 px thumbnail is blurry stretched across the card;
        # 960 px is also a standard Commons width.
        # A photo smaller than that has no 960 px version: then the usual one.
        response = None
        for attempt in dict.fromkeys((re.sub(r"/500px-", "/960px-", url), url)):
            response = media_lookup._session.get(attempt, timeout=(2, 4), stream=True)
            if getattr(response, "status_code", 200) < 400:
                break
        response.raise_for_status()
        data = response.raw.read(SHARE_PHOTO_MAX_BYTES + 1, decode_content=True)
        if len(data) > SHARE_PHOTO_MAX_BYTES:
            return None, ""
        from io import BytesIO
        from PIL import Image
        picture = Image.open(BytesIO(data))
        picture.load()
        who = re.sub(r"\s+", " ", str(found.get("artist") or found.get("credit") or "")).strip()
        # "Alec Wilson from Hampton-in-Arden, United Kingdom": the name is the
        # credit; the place pushed the licence off the card.
        who = re.sub(r"\s+from\s+.+$", "", who)[:40].strip()
        credit = " · ".join(x for x in (f"Photo: {who}" if who else "Photo", found.get("license"), "Commons") if x)
        # Only a photo that names this train's unit or this plane's
        # registration shows the very one; anything else is an example.
        ref = re.sub(r"[^0-9a-z]", "", str(item.vehicle_ref or "").casefold())
        named = re.sub(r"[^0-9a-z]", "", f"{found.get('title') or ''} {found.get('original_url') or ''}".casefold())
        if found.get("match_kind") == "type_reference" or not (len(ref) >= 4 and ref in named):
            what = "aircraft" if item.type == "aircraft" else "train"
            credit = f"Example of the type, not this {what}\n{credit}"
        return picture, credit
    except Exception:
        return None, ""


def _share_preview_text(payload: dict) -> tuple[str, str]:
    from .share_card import card_lines
    lines = card_lines(payload)
    running = lines["running"][0] if lines["running"] else None
    title = " · ".join(x for x in (lines["title"], lines["line"]) if x)
    description = " · ".join(x for x in (running, lines["where"], lines["details"], payload.get("what_it_is")) if x)
    if not description:
        kind = {"train": "train", "bus": "bus", "aircraft": "aircraft", "sar": "rescue aircraft"}.get(payload.get("type"), "activity")
        where = "n" + lines["line"][1:] if lines["line"].startswith("Near ") else ""
        description = f"Live {kind} {where}".strip() + " · follow it on the live map"
    return title, description


_card_cache: dict[str, tuple[float, bytes]] = {}
SHARE_CARD_CACHE = 60


# Browsers and Google look for the site icon at the root, not under /static.
_ROOT_ICONS = {"favicon.ico": "image/x-icon", "apple-touch-icon.png": "image/png", "apple-touch-icon-precomposed.png": "image/png"}


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/apple-touch-icon.png", include_in_schema=False)
@app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
def root_icon(request: Request):
    name = request.url.path.lstrip("/")
    source = "apple-touch-icon.png" if name.startswith("apple-touch-icon") else name
    return FileResponse(STATIC_DIR / source, media_type=_ROOT_ICONS[name],
                        headers={"Cache-Control": "public, max-age=604800"})


@app.get("/card.png", include_in_schema=False)
def site_card():
    from .share_card import render
    now = time.monotonic()
    hit = _card_cache.get("")
    if not hit or now - hit[0] > 86400:
        hit = (now, render(None))
        _card_cache[""] = hit
    return Response(hit[1], media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/live/{activity_id:path}/card.png", include_in_schema=False)
def shared_live_card(activity_id: str, fit: str | None = None):
    """The preview picture for a shared link: 1200 x 630, no coordinates.

    ``?fit=post``: 1200 x 675 (16:9), for a picture attached to a post.
    """
    from .share_card import render
    item = state.get(activity_id)
    if item is None:
        return site_card()
    now = time.monotonic()
    hit = _card_cache.get(activity_id)
    if not hit or now - hit[0] > 120:
        photo, credit = _share_photo(item)
        hit = (now, render(_share_payload_for(item), photo, credit))
        _card_cache[activity_id] = hit
        if len(_card_cache) > SHARE_CARD_CACHE:  # small: a photo card is ~150 KB
            for key in sorted(_card_cache, key=lambda k: _card_cache[k][0])[:SHARE_CARD_CACHE // 4]:
                _card_cache.pop(key, None)
    kind = "image/jpeg" if hit[1][:2] == b"\xff\xd8" else "image/png"
    data = hit[1]
    if fit == "post":
        from .share_card import for_post
        data = for_post(data)
    return Response(data, media_type=kind, headers={"Cache-Control": "public, max-age=120"})


@app.get("/live/{activity_id:path}", include_in_schema=False)
def shared_live_page(activity_id: str, request: Request):
    """The shared page, with this item's title and picture for link previews."""
    page = (STATIC_DIR / "share.html").read_text(encoding="utf-8")
    item = state.get(activity_id)
    origin = _site_origin(request)
    if item is not None:
        title, description = _share_preview_text(_share_payload_for(item))
        image = f"{origin}/live/{quote(activity_id, safe='')}/card.png"
    else:
        title, description, image = "UK Activity Radar", "Live UK trains, buses, aircraft and roads on one map.", f"{origin}/card.png"
    url = f"{origin}/live/{quote(activity_id, safe='')}"
    tags = "".join([
        '<meta property="og:type" content="website"><meta property="og:site_name" content="UK Activity Radar">',
        f'<meta property="og:title" content="{html_escape(title, quote=True)}">',
        f'<meta property="og:description" content="{html_escape(description, quote=True)}">',
        f'<meta property="og:url" content="{html_escape(url, quote=True)}">',
        f'<meta property="og:image" content="{html_escape(image, quote=True)}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">',
        f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{html_escape(title, quote=True)}">',
        f'<meta name="twitter:description" content="{html_escape(description, quote=True)}"><meta name="twitter:image" content="{html_escape(image, quote=True)}">',
    ])
    page = page.replace("<title>Live activity — UK Activity Radar</title>", f"<title>{html_escape(title)} — UK Activity Radar</title>{tags}", 1)
    return Response(page, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/service-worker.js", include_in_schema=False)
def service_worker():
    """The worker, served from the top of the site.

    A worker only covers pages at or below its own path. Served from
    /static/ it never covered the app's page at "/", so phone alerts (which
    wait for a worker covering the page) could not be switched on.
    """
    return FileResponse(
        STATIC_DIR / "service-worker.js", media_type="text/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


def _portal_login_url() -> str:
    url = str(getattr(settings, "stripe_portal_login_url", "") or "").strip()
    return url if re.fullmatch(r"https://billing\.stripe\.com/p/login/[A-Za-z0-9_-]{6,80}", url) else ""


@app.get("/api/billing/status")
def billing_status(request: Request, response: Response):
    context = _billing_context(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    return {
        "enabled": bool(billing_service),
        "plan": context.plan,
        "plus": context.plus,
        "subscription_status": context.subscription_status,
        "features": sorted(context.features),
        "price_display": settings.radar_plus_price_display,
        "yearly_available": bool(billing_service and settings.stripe_plus_yearly_price_id),
        "yearly_price_display": settings.radar_plus_yearly_price_display,
        "trial_days": settings.radar_plus_trial_days if billing_service else 0,
        "portal_login_url": _portal_login_url() if billing_service else "",
        "preview_available": len(settings.radar_plus_preview_key) >= 24,
        "free_features": ["live_map", "core_layers", "basic_cool", "field_guide", "basic_my_radar"],
        "plus_features": sorted(PLUS_FEATURES),
        # What a free visitor can still try today, before being asked.
        "tastes": {} if context.plus or not _taste_key() else _taste_left(_taste_state(request)),
    }


@app.post("/api/billing/preview")
def billing_preview(payload: RadarPlusPreviewIn, request: Request):
    """Grant an HTTP-only owner preview cookie without requiring Stripe."""
    _require_same_origin_post(request)
    _enforce_public_budget(request, lookup_request_budget)
    secret = settings.radar_plus_preview_key
    if len(secret) < 24 or not hmac.compare_digest(payload.code.strip(), secret):
        raise HTTPException(status_code=403, detail="Preview code not recognised")
    response = JSONResponse({"ok": True, "plus": True})
    response.set_cookie(
        PREVIEW_COOKIE,
        _preview_cookie_value(),
        max_age=60 * 60 * 24 * 14,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/api/weather/radar")
def rain_radar_index(response: Response):
    """Which rain radar frames are available, where they go and how to credit them."""
    response.headers["Cache-Control"] = "public, max-age=60"
    return {**rain_radar.index(), "enabled": settings.rain_radar_enabled}


@app.get("/api/weather/radar/{key}.png", include_in_schema=False)
def rain_radar_frame(key: str):
    if not re.fullmatch(r"\d{8}T\d{4}", key):
        raise HTTPException(status_code=404, detail="No such radar frame")
    png = rain_radar.png(key)
    if png is None:
        raise HTTPException(status_code=404, detail="That radar frame is no longer kept")
    # A frame never changes once made.
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400, immutable"})


@app.get("/api/alerts/status")
def commute_alert_status(request: Request, response: Response):
    device_token = request.headers.get("x-radar-device") or ""
    saved = commute_alert_store.status(device_token) if commute_alert_store is not None and device_token else None
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "configured": settings.push_alerts_ready,
        "public_key": settings.vapid_public_key if settings.push_alerts_ready else None,
        "subscribed": bool(saved and saved["active"]),
        "preferences": saved["preferences"] if saved and saved["active"] else None,
        "requires_https": True,
    }


FREE_SAVED_TRAIN_ALERTS = 1


def _free_alert_allowance(preferences: dict, request: Request) -> dict:
    """Without Radar+ (once payments are on): alerts for one saved train only.

    While payments are off nobody can buy Radar+, so nothing is limited.
    """
    if billing_service is None or _billing_context(request).has("alerts_pro"):
        return preferences
    trimmed = dict(preferences or {})
    trimmed["saved_trains"] = list(trimmed.get("saved_trains") or [])[:FREE_SAVED_TRAIN_ALERTS]
    for key in ("spotter", "journey"):
        trimmed[key] = None
    trimmed["leave_plans"] = []
    trimmed["mode"] = "trains-only"
    return trimmed


@app.post("/api/alerts/subscribe")
def subscribe_commute_alerts(payload: CommuteAlertIn, request: Request):
    _require_same_origin_post(request)
    _enforce_public_budget(request, lookup_request_budget)
    if commute_alert_store is None or not settings.push_alerts_ready:
        raise HTTPException(status_code=503, detail="Commute alerts will become available when Web Push is configured on the hosted site")
    preferences = _free_alert_allowance(payload.preferences, request)
    try:
        commute_alert_store.upsert(payload.device_token, payload.subscription, preferences)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": "Commute alerts are active on this device"}


@app.post("/api/alerts/test")
async def test_commute_alert(payload: CommuteAlertRemoveIn, request: Request):
    """Send one notification to this device, to prove alerts reach it."""
    _require_same_origin_post(request)
    _enforce_public_budget(request, lookup_request_budget)
    if commute_alert_store is None or not settings.push_alerts_ready:
        raise HTTPException(status_code=503, detail="Alerts are not available")
    saved = commute_alert_store.subscription_for(payload.device_token)
    if saved is None:
        raise HTTPException(status_code=404, detail="Alerts are not on for this device")
    try:
        await asyncio.to_thread(_send_commute_push, saved.subscription, {
            "title": "Alerts are working", "body": "This is how UK Activity Radar will tell you about your train.",
            "url": f"{settings.public_base_url}/", "tag": "radar-test", "mode": "test",
        })
    except Exception as exc:
        if getattr(exc, "status_code", None) in {404, 410} or getattr(getattr(exc, "response", None), "status_code", None) in {404, 410}:
            commute_alert_store.deactivate(saved.endpoint_hash)
            raise HTTPException(status_code=410, detail="This device's alert registration has expired. Turn alerts on again.") from exc
        raise HTTPException(status_code=502, detail="The test alert could not be sent") from exc
    return {"ok": True}


@app.post("/api/alerts/unsubscribe")
def unsubscribe_commute_alerts(payload: CommuteAlertRemoveIn, request: Request):
    _require_same_origin_post(request)
    if commute_alert_store is not None:
        commute_alert_store.remove(payload.device_token)
    return {"ok": True}


@app.post("/api/billing/checkout")
def billing_checkout(request: Request, response: Response, period: str = "month"):
    _require_same_origin_post(request)
    _enforce_public_budget(request, lookup_request_budget)
    if billing_service is None:
        raise HTTPException(status_code=503, detail="Radar+ checkout is not configured yet")
    if period not in {"month", "year"}:
        raise HTTPException(status_code=400, detail="Choose monthly or yearly")
    try:
        started = billing_service.create_checkout(period=period)
    except BillingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    response.set_cookie(
        CHECKOUT_COOKIE,
        started.state_token,
        max_age=max(60, started.expires_at - int(time.time())),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return {"checkout_url": started.checkout_url}


@app.get("/billing/success", include_in_schema=False)
def billing_success(request: Request, session_id: str):
    if billing_service is None:
        return RedirectResponse(url="/?billing=unavailable", status_code=303)
    state_token = request.cookies.get(CHECKOUT_COOKIE) or ""
    try:
        confirmation = billing_service.confirm_checkout(session_id, state_token)
    except BillingPaymentPending:
        return RedirectResponse(url="/?billing=pending", status_code=303)
    except BillingError:
        return RedirectResponse(url="/?billing=failed", status_code=303)
    response = RedirectResponse(url="/?billing=success", status_code=303)
    response.set_cookie(
        ACCESS_COOKIE,
        confirmation.access_token,
        max_age=billing_configuration.access_ttl_seconds,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(CHECKOUT_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/api/billing/portal")
def billing_portal(request: Request):
    _require_same_origin_post(request)
    if billing_service is None:
        raise HTTPException(status_code=503, detail="Radar+ billing is not configured yet")
    try:
        url = billing_service.create_portal(request.cookies.get(ACCESS_COOKIE) or "")
    except BillingAuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BillingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"portal_url": url}


@app.post("/api/billing/logout")
def billing_logout(request: Request):
    _require_same_origin_post(request)
    token = request.cookies.get(ACCESS_COOKIE)
    if billing_store is not None and token:
        billing_store.revoke_access_token(token)
    response = Response(status_code=204)
    response.delete_cookie(ACCESS_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.delete_cookie(PREVIEW_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "private, no-store"
    return response


class DeviceLinkRequest(BaseModel):
    code: str = Field(min_length=4, max_length=16)


@app.post("/api/billing/device-code")
def billing_device_code(request: Request):
    """A one-time code to add this subscription to another device."""
    _require_same_origin_post(request)
    if billing_store is None or billing_service is None:
        raise HTTPException(status_code=503, detail="Radar+ billing is not configured yet")
    context = _billing_context(request)
    if not (context.plus and context.customer_id and context.token_valid):
        raise HTTPException(status_code=401, detail="Radar+ is not active on this device")
    code = billing_store.create_device_code(context.customer_id)
    return JSONResponse({"code": code, "expires_in": 600}, headers={"Cache-Control": "private, no-store"})


@app.post("/api/billing/device-link")
def billing_device_link(request: Request, payload: DeviceLinkRequest):
    """Turn on Radar+ here with a code from a device that already has it."""
    _require_same_origin_post(request)
    _enforce_public_budget(request, device_code_budget)
    if billing_store is None or billing_service is None:
        raise HTTPException(status_code=503, detail="Radar+ billing is not configured yet")
    customer_id = billing_store.consume_device_code(payload.code)
    if not customer_id:
        raise HTTPException(status_code=400, detail="That code is not right or has run out. Get a new one on the device that has Radar+.")
    token = billing_store.issue_access_token(customer_id, ttl_seconds=billing_configuration.access_ttl_seconds)
    response = JSONResponse({"ok": True}, headers={"Cache-Control": "private, no-store"})
    response.set_cookie(ACCESS_COOKIE, token, max_age=billing_configuration.access_ttl_seconds,
                        path="/", secure=True, httponly=True, samesite="lax")
    return response


@app.post("/api/billing/webhook", include_in_schema=False)
async def billing_webhook(request: Request):
    if billing_service is None:
        raise HTTPException(status_code=404, detail="Not found")
    raw = await request.body()
    try:
        result = billing_service.handle_webhook(raw, request.headers.get("stripe-signature") or "")
    except BillingWebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "received": True,
        "processed": result.processed,
        "duplicate": result.duplicate,
        "ignored": result.ignored,
    }


@app.get("/api/health/runtime")
async def health_runtime(detail: bool = False):
    """Answers even when every worker thread is busy (it needs none)."""
    # The breakdown counts live rows and cached tiles: do that off the event loop.
    report = await asyncio.to_thread(runtime_report, True) if detail else runtime_report()
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


@app.get("/api/health/cpu")
def health_cpu():
    """Which threads used the CPU, and where in the code, over the last minute and since start."""
    from .cpu_profile import sampler as cpu_sampler
    return cpu_sampler.report()


@app.get("/api/health")
def health():
    mode = "live" if settings.network_rail_enabled else ("demo" if settings.demo_mode else "setup")
    counts = state.type_counts({
        "bus": 5,
        "vessel": 10,
        "sar": 10,
        "gritter": 10,
        "aircraft": 10,
        "satellite": 10,
    })
    storage = _storage_payload()
    return {
        "ok": True,
        "version": APP_VERSION,
        "outbound_proxy_blocked": bool(blocked_proxy_variables()),
        "rail_fares": rail_fares.status(),
        "planner_timings_ms": list(_planner_timings),
        "place_suggest": dict(_place_suggest.stats) if _place_suggest is not None else {},
        "bus_interest": dict(_bus_interest.stats),
        "bus_route_fill": dict(bods_collector.route_fill.stats) if bods_collector is not None else {},
        # GTFS-RT polls, and how often SIRI-VM stood in for it and why.
        "bus_feed": dict(bods_collector.feed_stats) if bods_collector is not None else {},
        # Fleet numbers two live buses share (GTFS-RT names no operator): each kept apart.
        "bus_shared_fleet_numbers": bods_collector.fleet_numbers.shared if bods_collector is not None else 0,
        "bus_indexing": sorted(getattr(getattr(smart_places, "bus_timetables", None), "_indexing", set()) or []),
        "bus_planner_index": _bus_index_status(),
        # Hours since each region's timetable was built: built before 06:30 today and it is due a refresh.
        "bus_timetable_age_hours": (smart_places.bus_timetables.ages_hours()
                                    if smart_places is not None and getattr(smart_places, "bus_timetables", None) is not None else {}),
        # Regions being built now or whose last build failed, and the off-server runs.
        "bus_timetable_builds": {
            "here": (smart_places.bus_timetables.build_status()
                     if smart_places is not None and getattr(smart_places, "bus_timetables", None) is not None else {}),
            "off_server": {region: dict(run) for region, run in (getattr(_remote_bus_builds, "runs", None) or {}).items()},
        },
        "journey_prebuild": dict(_journey_prebuild_status),
        "live_stream": {**_stream_stats, "mb": round(_stream_stats["bytes"] / 1e6, 1)},
        "downloads": net_meter.summary(),
        "data_disk": _data_disk(),
        "mode": mode,
        "network_rail_credentials_present": settings.credentials_present,
        "mapped_rail_locations": _mapped_location_count(),
        "schedule_count": schedules.count(),
        "td_enabled": settings.td_enabled,
        "vstp_enabled": settings.vstp_enabled,
        "bods_enabled": settings.bods_enabled,
        "bods_api_key_present": bool(settings.bods_api_key),
        "live_bus_count": counts.get("bus", 0),
        "bods_sx_enabled": settings.bods_sx_enabled,
        "national_highways_enabled": settings.national_highways_enabled,
        "national_highways_api_key_present": bool(settings.national_highways_api_key),
        "road_event_count": counts.get("road", 0) + counts.get("incident", 0),
        "street_manager_enabled": settings.street_manager_enabled,
        "street_manager_callback_path": "/api/integrations/street-manager" if settings.street_manager_enabled else None,
        "base_map_provider": "Mapbox" if settings.mapbox_public_token else "OpenStreetMap fallback",
        "base_map_ready": True,
        "commercial_profile": bool(settings.public_deployment and settings.commercial_mode),
        "ea_floods_enabled": settings.ea_floods_enabled,
        "flood_event_count": counts.get("flood", 0),
        "aisstream_enabled": settings.aisstream_enabled,
        "aisstream_api_key_present": bool(settings.aisstream_api_key),
        "live_vessel_count": counts.get("vessel", 0),
        "live_sar_count": counts.get("sar", 0),
        "rnli_enabled": settings.rnli_enabled,
        "rnli_launch_count": counts.get("rescue", 0),
        "adsb_sar_enabled": settings.adsb_sar_enabled,
        "adsb_sar_count": counts.get("sar", 0),
        "london_fire_enabled": settings.london_fire_enabled,
        "met_office_enabled": settings.met_office_enabled,
        "weather_warning_count": counts.get("weather", 0),
        "earthquake_count": counts.get("earthquake", 0),
        "river_level_count": counts.get("river", 0),
        "tide_gauge_count": counts.get("tide", 0),
        "wave_buoy_count": counts.get("wave", 0),
        "grid_region_count": counts.get("grid", 0),
        "air_quality_count": counts.get("airquality", 0),
        "bike_point_count": counts.get("bike", 0),
        "power_outage_count": counts.get("outage", 0),
        "gritter_count": counts.get("gritter", 0),
        "interesting_aircraft_count": counts.get("aircraft", 0),
        "satellite_count": counts.get("satellite", 0),
        "storage_healthy": storage["healthy"],
        "storage_free_mb": storage["free_mb"],
        "billing_enabled": bool(billing_service),
        "runtime": runtime_report(),
        "seller_details_ready": settings.seller_details_ready,
    }


@app.get("/api/diagnostics")
def diagnostics():
    _require_local_debug_route()
    return {
        "version": APP_VERSION,
        "mapped_stanox": _mapped_location_count(),
        "schedule_count": schedules.count(),
        "schedule_last_sync": schedules.last_sync(),
        "files_mb": {
            "schedule_db": _file_mb(SCHEDULE_DB),
            "schedule_download": _file_mb(DATA_DIR / "schedule-full.dat"),
            "smart": _file_mb(SMART_FILE),
            "stations": _file_mb(STATION_FILE),
            "naptan_cache": _file_mb(DATA_DIR / "naptan_rail.json"),
            "public_rail_geo": _file_mb(DATA_DIR / "public_rail_geo.json"),
        },
        "sources": [_source_payload(s) for s in state.sources()],
    }


@app.get("/api/vehicles")
def vehicles(type: str | None = None, q: str | None = None):
    _require_local_debug_route()
    items = state.all()
    if type and type != "all":
        items = [v for v in items if v.type == type]
    if q:
        needle = q.lower().strip()
        items = [
            v for v in items
            if needle in " ".join(filter(None, [v.name, v.subtitle, v.operator, v.route, v.origin, v.destination, v.headcode, v.train_uid, v.vehicle_ref, v.journey_ref])).lower()
        ]
    return [v.model_dump(mode="json") for v in items]


@app.get("/api/vehicles/{vehicle_id:path}")
def vehicle(vehicle_id: str):
    item = state.get(vehicle_id)
    if not item:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    return item.model_dump(mode="json")


@app.get("/api/aircraft/nearby")
def nearby_aircraft(request: Request, lat: float, lon: float, radius_miles: float = 25):
    """Resolve aircraft around one user-selected point without widening the background feed."""
    _enforce_public_budget(request, lookup_request_budget)
    if adsb_sar_collector is None:
        raise HTTPException(status_code=503, detail="Nearby aircraft feed is not ready")
    if not (48.0 <= lat <= 62.5 and -13.5 <= lon <= 5.0):
        raise HTTPException(status_code=400, detail="Location is outside UK aircraft coverage")
    miles = max(5.0, min(50.0, float(radius_miles)))
    radius_nm = max(5, round(miles / 1.15078))
    degraded = False
    warning = None
    source_name = None
    regional_snapshot = False
    try:
        # The background collector already refreshes the whole UK every minute.
        # Prefer that regional snapshot so opening an airport never waits for
        # another provider round trip. A non-null source also represents a
        # covered, valid result containing zero nearby aircraft.
        retained_lookup = getattr(adsb_sar_collector, "retained_nearby", None)
        rows, source_name = (
            retained_lookup(lat, lon, miles) if callable(retained_lookup) else ([], None)
        )
        regional_snapshot = source_name is not None
        if regional_snapshot:
            checked = len(rows)
        else:
            result = adsb_sar_collector.fetch_nearby(lat, lon, radius_nm)
            if len(result) == 3:
                rows, checked, source_name = result
            else:  # Compatibility with test/dry-run collectors from older builds.
                rows, checked = result
                source_name = "ADSB.lol"
    except Exception as exc:
        # The point feed is a useful enhancement, but the broad live collector
        # already holds verified aircraft positions.  Do not turn a temporary
        # upstream timeout/rate limit into an empty map (or, historically, a
        # 500 caused while formatting this error).  Return nearby retained
        # positions immediately and let the browser retry its point lookup.
        retained_lookup = getattr(adsb_sar_collector, "retained_nearby", None)
        try:
            rows, source_name = (
                retained_lookup(lat, lon, miles) if callable(retained_lookup) else ([], None)
            )
        except Exception:
            # A partially initialised rotating cache must never turn an
            # upstream timeout into a public 500. The state-store fallback
            # below is independent and remains safe during startup.
            rows, source_name = [], None
        if not rows:
            retained = state.all(
                max_age_minutes=10,
                include_trains=False,
                include_buses=False,
                include_vessels=False,
            )
            rows = [
                row for row in retained
                if row.type in {"aircraft", "sar"}
                and _haversine_km(lat, lon, float(row.lat), float(row.lon)) <= miles * 1.609344
            ]
            rows.sort(key=lambda row: _haversine_km(lat, lon, float(row.lat), float(row.lon)))
            if rows:
                source_name = "Retained UK aircraft feed"
        checked = len(rows)
        degraded = True
        warning = (
            "The live point lookup is retrying; showing the latest retained "
            "aircraft positions."
        )
        # Keep a safe diagnostic in server logs/source status without exposing
        # upstream internals to the visitor.
        try:
            state.set_source(SourceStatus(
                name="adsb_nearby", enabled=True, connected=False, mode="waiting",
                message=f"Nearby ADS-B lookup degraded • {public_error(exc)}",
            ))
        except Exception:
            pass
    # Start finding their photos now, so a tapped plane shows one at once.
    try:
        media_lookup.prefetch([
            ("sar" if row.type == "sar" else "aircraft", row.operator, row.aircraft_model or row.aircraft_type_code, row.name)
            for row in rows
            if row.aircraft_model or row.aircraft_type_code
        ])
    except Exception:
        pass
    if degraded:
        response_source = (
            source_name
            if source_name == "Retained UK aircraft feed"
            else (f"{source_name} retained snapshot" if source_name else "Retained UK aircraft feed")
        )
    else:
        response_source = (
            f"{source_name} regional snapshot"
            if regional_snapshot
            else (f"{source_name} point feed" if source_name else "Live aircraft point feed")
        )
    return {
        "activities": [row.model_dump(mode="json") for row in rows],
        "checked": checked,
        "radius_miles": miles,
        "source": response_source,
        "degraded": degraded,
        "warning": warning,
    }


@app.get("/api/events")
def events(type: str | None = None, q: str | None = None):
    _require_local_debug_route()
    items = state.all_events()
    if type and type != "all":
        items = [e for e in items if e.type == type]
    if q:
        needle = q.lower().strip()
        items = [e for e in items if needle in " ".join(filter(None, [e.name, e.subtitle, e.category, e.road, e.reason, e.source])).lower()]
    return [e.model_dump(mode="json") for e in items]




@app.get("/api/places")
def places(west: float, south: float, east: float, north: float, zoom: float = 10, mode: str = "all"):
    if smart_places is None:
        return {"places": [], "ready": False}
    bbox=(west,south,east,north)
    return {"places": smart_places.list_places(bbox, zoom, mode), "ready": True, "mode": mode}


@app.get("/api/places/nearest-rail")
def nearest_rail_place(request: Request, lat: float, lon: float):
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Smart places are not ready")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    place=smart_places.nearest_rail_station(lat, lon)
    if not place:
        raise HTTPException(status_code=404, detail="No rail-station geography is ready near this map point yet")
    return {"place":place}


@app.get("/api/places/nearest-bus")
def nearest_bus_place(request: Request, lat: float, lon: float):
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Smart places are not ready")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    place=smart_places.nearest_bus_stop(lat,lon)
    if not place:
        raise HTTPException(status_code=404, detail="No cached bus stop is available near this location yet")
    return {"place":place}


def _board_fares(crs: str, rows: list[dict], railcard: str | None = None) -> None:
    """Each departure's cheapest walk-up single from this station to where the train is going."""
    from .rail_fares import RAILCARDS, cheapest_single
    railcard = railcard if railcard in RAILCARDS else None
    if not rows or not rail_fares.ready():
        return
    found: dict[str, dict | None] = {}
    for row in rows:
        dest = rail_planner.station_by_name(row.get("destination") or "")
        if not dest or dest == crs:
            continue
        if dest not in found:
            try:
                found[dest] = cheapest_single(rail_fares.between(crs, dest, None, railcard))
            except Exception:
                found[dest] = None
        if found[dest]:
            row["fare"] = dict(found[dest], **({"railcard": RAILCARDS[railcard]} if railcard and "railcard_pence" in found[dest] else {}))


@app.get("/api/places/{place_id:path}/board")
def place_board(place_id: str, request: Request, limit: int = 10, railcard: str | None = None):
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Smart places are not ready")
    place=smart_places.get_place(place_id)
    if not place:
        raise HTTPException(status_code=404, detail="Place not found")
    limit=max(1,min(25,int(limit)))
    typ=place.get("place_type")
    if typ == "rail_station":
        crs = place.get("crs") or ""
        payload=smart_places.rail_board(crs, limit)
        if isinstance(payload, dict):
            payload["replacement_stops"]=rail_replacement.at(crs)
            try:
                _board_fares(crs, payload.get("departures") or [], railcard)
            except Exception:
                pass
        # Official RDM context is additive: a slow or temporarily unavailable
        # product must never make the working local/live station board fail.
        if rdm.status().get("stations"):
            try:
                payload["station_knowledge"] = rdm.station(crs)
            except (ValueError, RuntimeError, requests.RequestException):
                payload["station_knowledge_unavailable"] = True
        if rdm.status().get("disruptions"):
            try:
                payload["official_disruptions"] = rdm.station_disruptions(crs)
                from .station_knowledge import disruption_items
                here = next((row for row in _stations() if row["crs"] == str(crs).upper()), None)
                payload["station_notices"] = disruption_items(payload["official_disruptions"], here=here,
                                                              locate=_station_point_by_name)
            except (ValueError, RuntimeError, requests.RequestException):
                payload["official_disruptions_unavailable"] = True
    elif typ == "bus_stop":
        payload=smart_places.bus_board(place, limit)
        # "To Nuneaton Bus Station", not just "Bus Station": the town where each bus finishes.
        if bus_towns_service is not None and isinstance(payload, dict):
            from .bus_towns import with_town
            for row in payload.get("rows") or []:
                if row.get("destination") and row.get("end_lat") is not None:
                    try:
                        town = bus_towns_service.town(row["end_lat"], row["end_lon"])
                    except Exception:
                        town = None
                    row["destination"] = with_town(row["destination"], town) or row["destination"]
    elif typ == "ferry_terminal": payload=smart_places.ferry_board(place, limit)
    else: payload={"rows": []}
    return {"place": place, "board": payload}


@app.get("/api/rail-data/status")
def rail_data_status():
    """Report configured RDM products without exposing credentials."""
    configured = rdm.status()
    return {
        "provider": "Rail Data Marketplace",
        "configured": configured,
        "configured_count": sum(configured.values()),
    }


@app.get("/api/rail-data/stations/{crs}")
def rail_data_station(crs: str, request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"station": rdm.station(crs)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except requests.RequestException as exc:
        raise HTTPException(status_code=503, detail=_rdm_unavailable(exc)) from exc


@app.get("/api/rail-data/stations/{crs}/disruptions")
def rail_data_station_disruptions(crs: str, request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return rdm.station_disruptions(crs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except requests.RequestException as exc:
        raise HTTPException(status_code=503, detail=_rdm_unavailable(exc)) from exc


@app.get("/api/rail-data/service-indicators")
def rail_data_service_indicators(request: Request):
    """National Rail's status for every train company, as published (Open Government Licence)."""
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"indicators": rdm.service_indicators()}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.get("/api/rail-data/incidents/{incident_id}")
def rail_data_incident(incident_id: str, request: Request):
    """One National Rail incident in full: what, why, where and until when."""
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"incident": rdm.incident(incident_id)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


def _rdm_unavailable(exc: Exception) -> str:
    """Say why the Marketplace refused (its HTTP status and path), never the key."""
    response = getattr(exc, "response", None)
    if response is not None:
        path = str(getattr(getattr(response, "request", None), "path_url", "") or "").split("?")[0]
        return f"Rail Data Marketplace answered {response.status_code} for {path}"
    return f"Rail Data Marketplace is temporarily unavailable ({type(exc).__name__})"


def _rdm_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=503, detail=_rdm_unavailable(exc))


@app.get("/api/rail-data/services/rid/{rid}")
def rail_data_service_by_rid(rid: str, request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"service": rdm.service_by_rid(rid)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.get("/api/rail-data/services/{service_id}/{service_date}")
def rail_data_services(service_id: str, service_date: str, request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"services": rdm.query_services(service_id, service_date)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.post("/api/rail-data/history/service-details")
async def rail_data_historical_service_details(request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        payload = await request.json()
        return {"history": rdm.historical_service(payload)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.post("/api/rail-data/history/service-metrics")
async def rail_data_historical_service_metrics(request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        payload = await request.json()
        return {"metrics": rdm.historical_service(payload, metrics=True)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.get("/api/rail-data/performance/reference/{dataset}")
def rail_data_performance_reference(dataset: str, request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    try:
        return {"reference": rdm.performance_reference(dataset)}
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        raise _rdm_error(exc) from exc


@app.get("/api/journeys/status")
def journey_status():
    return {
        "provider": "Activity Radar road router",
        "configured": road_journey_planner.configured,
        "available": road_journey_planner.configured,
        "modes": ["car", "train", "bus", "transit"],
        "message": "Driving routes are available" if road_journey_planner.configured else "Driving routes are loading",
        # Loading, built when, places index, last error: so a stuck download shows.
        "road_graph": {**road_journey_planner.status(), "places": road_journey_planner.places is not None},
    }


# Train and bus searches share the one CPU: a dozen at once each ran for
# minutes, held their memory the whole time and took the server past 2 GB
# (15 Dec: twelve plans running 3 to 16 minutes when it was restarted). Two
# run at a time; the next waits a little, then is told to try again.
_journey_plan_slots = threading.BoundedSemaphore(2)
JOURNEY_PLAN_WAIT_SECONDS = 20
JOURNEY_PLAN_BELOW_MB = 1500        # memory this high: no new searches until it comes down


def _journey_planner_busy() -> HTTPException:
    return HTTPException(status_code=503, detail="The journey planner is busy right now. Try again in a minute.",
                         headers={"Retry-After": "60", "Cache-Control": "no-store"})


@app.post("/api/journeys/plan")
def plan_journey(request: Request, plan: JourneyPlanIn):
    """Plan a driving journey without inventing transit routes."""
    _enforce_public_budget(request, lookup_request_budget)
    heavy = str(plan.mode or "car").strip().casefold() in {"train", "bus", "transit"}
    if heavy and (_runtime.get("memory_now_mb") or 0.0) > JOURNEY_PLAN_BELOW_MB:
        raise _journey_planner_busy()
    if heavy and not _journey_plan_slots.acquire(timeout=JOURNEY_PLAN_WAIT_SECONDS):
        raise _journey_planner_busy()
    try:
        _require_plus(request, "journey_planner", taste=True)
        result = _plan_journey(plan)
    finally:
        if heavy:
            _journey_plan_slots.release()
    if getattr(request.state, "taste_used", None) == "journey_planner" and isinstance(result, dict):
        # The free plan for today: the page says so, after showing it.
        result["taste"] = {"feature": "journey_planner", **_taste_left(request.state.taste_state)["journey_planner"]}
    return result


def _plan_journey(plan: JourneyPlanIn):
    mode = str(plan.mode or "car").strip().casefold()
    if mode in {"train", "bus", "transit"}:
        started = time.perf_counter()
        search = (lambda p: _plan_train_journey(p)) if mode == "train" else \
            (lambda p: _plan_transit_journey(p, frozenset({"bus"}) if mode == "bus" else frozenset({"bus", "train"})))
        arrive_at = _journey_time(plan) if plan.arrive_by else None
        result = _plan_arriving_by(plan, arrive_at, search) if arrive_at is not None else search(plan)
        took = result.setdefault("took_ms", {})
        if isinstance(took, dict):
            took.update(mode=mode, planning=round((time.perf_counter() - started) * 1000))
        if plan.extras_later and result.get("journeys"):
            return _journey_extras_later(result, plan.railcard)
        return _journey_now(result, plan.railcard)
    if mode != "car":
        raise HTTPException(status_code=400, detail="The journey planner supports driving, train, bus and bus + train journeys")
    coordinates = (
        plan.origin_lat, plan.origin_lon,
        plan.destination_lat, plan.destination_lon,
    )
    if road_journey_planner.configured:
        if any(value is None for value in coordinates):
            raise HTTPException(status_code=400, detail="Origin and destination coordinates are required for routing")
        try:
            depart_at = _journey_time(plan)
            arrive_at = depart_at if plan.arrive_by and depart_at is not None else None
            if arrive_at is not None:
                depart_at = None          # the router works back from the arrival time itself
            if depart_at is not None and depart_at <= datetime.now(timezone.utc) + timedelta(minutes=2):
                depart_at = None          # leaving now
            result = road_journey_planner.plan(
                float(plan.origin_lat), float(plan.origin_lon),
                float(plan.destination_lat), float(plan.destination_lon),
                mode, from_name=plan.origin_name, to_name=plan.destination_name, depart_at=depart_at,
                arrive_at=arrive_at, closures=_road_closures(),
            )
            if arrive_at is not None:
                result["arrive_by"] = arrive_at.isoformat()
            if depart_at is not None:
                result["depart_at"] = depart_at.isoformat()
            return _add_live_route_issues(result, depart_at)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except requests.RequestException as exc:
            raise HTTPException(status_code=503, detail="Driving routes are temporarily unavailable") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "status": "unavailable", "available": False,
        "provider": "Activity Radar road router",
        "message": "Driving routes are loading. Try again in a minute.",
        "itineraries": [],
    }


def _rail_ends(name: str, lat: float | None, lon: float | None) -> dict[str, float]:
    """{station code: minutes walking}: the named station, else those within walking distance."""
    crs = rail_planner.station_by_name(name)
    if crs:
        return {crs: 0.0}
    if lat is None or lon is None:
        return {}
    ends = {code: km / WALK_KM_PER_MINUTE for code, km in rail_planner.stations_near(float(lat), float(lon))}
    try:
        directory = {row["crs"]: row["name"] for row in _stations()}
    except Exception:
        directory = {}
    for code, minutes in rail_planner.city_stations(name, float(lat), float(lon), directory).items():
        ends.setdefault(code, minutes)
    return ends


ARRIVE_BY_ROUNDS = 4


def _plan_arriving_by(plan: JourneyPlanIn, arrive_at: datetime, search) -> dict:
    """Journeys that arrive by ``arrive_at``, leaving as late as possible.

    The planners search forward from a time; this starts a little before the
    arrival time (allowing for the distance), keeps what arrives in time,
    moves on while every journey found still arrives early, and starts
    earlier when nothing does.
    """
    from .route_pages import _miles
    from .timeutils import london_tz
    try:
        miles = _miles({"lat": plan.origin_lat, "lon": plan.origin_lon}, {"lat": plan.destination_lat, "lon": plan.destination_lon}) \
            if None not in (plan.origin_lat, plan.origin_lon, plan.destination_lat, plan.destination_lon) else 25.0
    except Exception:
        miles = 25.0
    lookback = timedelta(minutes=max(75, min(360, round(miles * 2.4) + 60)))

    def at(text):
        try:
            value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        return value if value.tzinfo else value.replace(tzinfo=arrive_at.tzinfo)

    kept: dict[tuple, dict] = {}
    last: dict = {}
    for widen in (1, 2):
        start = arrive_at - lookback * widen
        for _ in range(ARRIVE_BY_ROUNDS):
            last = search(plan.model_copy(update={"depart_at": start.isoformat(), "arrive_by": False}))
            if last.get("status") == "preparing":
                return last
            found = [j for j in last.get("journeys") or [] if j.get("type") != "Walk" and at(j.get("departs")) and at(j.get("arrives"))]
            for journey in found:
                if at(journey["arrives"]) <= arrive_at:
                    kept[(journey["departs"], journey["arrives"], journey.get("type"))] = journey
            if not found or any(at(j["arrives"]) > arrive_at for j in found):
                break                                   # past the deadline: nothing later will do
            start = max(at(j["departs"]) for j in found) + timedelta(minutes=1)
        if kept:
            break
    journeys = sorted(kept.values(), key=lambda j: at(j["departs"]), reverse=True)[:6]
    clock = arrive_at.astimezone(london_tz()).strftime("%H:%M")
    return {**last, "journeys": journeys, "arrive_by": arrive_at.isoformat(),
            "status": "ok" if journeys else "no_route",
            "message": None if journeys else f"No journey found that arrives by {clock}. Try a later time.",
            "note": last.get("note")}


def _journey_time(plan: JourneyPlanIn) -> datetime | None:
    """The chosen leaving time (UK local when no zone is given), or None for now."""
    from .timeutils import london_tz
    if not plan.depart_at:
        return None
    try:
        when = datetime.fromisoformat(str(plan.depart_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=london_tz())


def _data_disk() -> dict:
    """How full the data disk is, and its biggest files (names and sizes only)."""
    try:
        usage = shutil.disk_usage(DATA_DIR)
        files = []
        for path in DATA_DIR.rglob("*"):
            try:
                if path.is_file():
                    files.append((path.stat().st_size, str(path.relative_to(DATA_DIR))))
            except OSError:
                continue
        files.sort(reverse=True)
        gb = lambda n: round(n / 1e9, 2)
        temp = {}
        try:
            import tempfile
            temp = {"temp_free_gb": gb(shutil.disk_usage(tempfile.gettempdir()).free)}
        except OSError:
            pass
        return {"total_gb": gb(usage.total), "used_gb": gb(usage.used), "free_gb": gb(usage.free), **temp,
                "biggest": [[name, gb(size)] for size, name in files[:15]]}
    except OSError as exc:
        return {"error": str(exc)}


def _bus_index_status() -> dict:
    service = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    try:
        return service.index_status() if service is not None else {}
    except Exception:
        return {}


_planner_timings: deque = deque(maxlen=12)       # the last searches: where the time went (shown in /api/health)

# A phone can submit the same search twice while a slow response is arriving,
# and the journey page asks for closely related variants. Re-running the bus
# timetable SQL and connection scan is wasteful, especially on the single
# Render worker. Keep only a short-lived, bounded copy of the core answer;
# live notices and fares are still added per request below.
_TRANSIT_PLAN_CACHE: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_TRANSIT_PLAN_CACHE_LOCK = threading.Lock()
TRANSIT_PLAN_CACHE_SECONDS = 20.0
TRANSIT_PLAN_CACHE_MAX = 96
_TRANSIT_PLANNER = None
_TRANSIT_PLANNER_BUS_SOURCE = None
_TRANSIT_PLANNER_LOCK = threading.Lock()


def _transit_plan_cache_key(plan: JourneyPlanIn, modes: frozenset[str]) -> tuple:
    def coord(value):
        # Places resolve to slightly different GPS points on repeat searches.
        # Three decimals is roughly 100 m: close enough to reuse the same
        # timetable scan without making genuinely different journeys collide.
        return None if value is None else round(float(value), 3)
    when = str(plan.depart_at or "")
    if not when:
        # Searches for "now" share a minute-sized bucket, which is short
        # enough not to make a newly departed service look current.
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    return (coord(plan.origin_lat), coord(plan.origin_lon), coord(plan.destination_lat),
            coord(plan.destination_lon), when, bool(plan.arrive_by), tuple(sorted(modes)))


def _journey_now(result: dict, railcard: str | None = None) -> dict:
    """Live buses, bus disruptions and rail notices on planned journeys."""
    started = time.perf_counter()
    try:
        return _journey_now_inner(result, railcard)
    finally:
        took = dict(result.get("took_ms") or {})
        took["live_and_fares"] = round((time.perf_counter() - started) * 1000)
        _planner_timings.append({"at": datetime.now(timezone.utc).strftime("%H:%M:%S"), "journeys": len(result.get("journeys") or []), **took})


def _journey_now_inner(result: dict, railcard: str | None = None) -> dict:
    from .journey_live import add_bus_notices, add_live_buses, add_rail_notices, strip_private
    journeys = result.get("journeys") or []
    took = result.setdefault("took_ms", {}) if isinstance(result.get("took_ms", {}), dict) else {}
    lap = time.perf_counter()

    def mark(name):
        nonlocal lap
        took[name] = round((time.perf_counter() - lap) * 1000)
        lap = time.perf_counter()
    try:
        def buses_near(box):
            return [v for v in state.all(bbox=box, include_trains=False, include_vessels=False) if v.type == "bus"]
        add_live_buses(journeys, buses_near, datetime.now(timezone.utc))
        events = state.all_events()
        add_bus_notices(journeys, events)
        from .bus_cancellations import CancelledJourneys, mark_legs
        mark_legs(journeys, CancelledJourneys(events))
        mark("live_buses")
        from .station_knowledge import disruption_items
        rail_on = bool(rdm.status().get("disruptions"))
        incidents = None
        if rail_on:
            from .rail_incidents import IncidentIndex
            try:
                incidents = IncidentIndex(rdm.service_indicators(), rdm.incident)
            except Exception:
                incidents = None
        add_rail_notices(journeys, lambda crs: disruption_items(rdm.station_disruptions(crs)) if rail_on else [],
                         incidents=incidents)
        mark("rail_notices")
    except Exception:                 # what is happening now must never lose the journeys
        pass
    try:
        _add_train_fares(journeys, railcard)
        mark("fares")
    except Exception:
        pass
    strip_private(journeys)
    return result


# Journeys first, the rest after: live notices (National Rail, a call or two
# per station) and fares once took 19 seconds on top of a one-second train
# search. The planner answers with the journeys and a token, and the page
# asks for the notices and fares with it a moment later.
JOURNEY_EXTRAS_WAIT_SECONDS = 25.0
JOURNEY_EXTRAS_KEEP_SECONDS = 600.0
_journey_extras: "OrderedDict[str, dict]" = OrderedDict()
_journey_extras_lock = threading.Lock()
_journey_extras_pool = None


def _journey_extras_later(result: dict, railcard: str | None) -> dict:
    import copy
    import secrets
    from .journey_live import strip_private
    global _journey_extras_pool
    full = copy.deepcopy(result)
    token = secrets.token_urlsafe(12)
    entry = {"done": threading.Event(), "result": None, "at": time.monotonic()}
    with _journey_extras_lock:
        now = time.monotonic()
        for key in [k for k, v in _journey_extras.items() if now - v["at"] > JOURNEY_EXTRAS_KEEP_SECONDS]:
            _journey_extras.pop(key, None)
        _journey_extras[token] = entry
        while len(_journey_extras) > 300:
            _journey_extras.popitem(last=False)
        if _journey_extras_pool is None:
            _journey_extras_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="journey-extras")

    def run():
        try:
            entry["result"] = _journey_now(full, railcard)
        except Exception:
            entry["result"] = None
        finally:
            entry["done"].set()
    _journey_extras_pool.submit(run)
    quick = copy.deepcopy(result)
    strip_private(quick.get("journeys") or [])
    quick["extras"] = token
    return quick


@app.get("/api/journeys/extras/{token}")
def journey_extras(request: Request, token: str):
    """The live notices and fares for journeys just planned (waits for them a little)."""
    _enforce_public_budget(request, lookup_request_budget)
    with _journey_extras_lock:
        entry = _journey_extras.get(token)
    if entry is None:
        raise HTTPException(status_code=404, detail="Those journeys are no longer held")
    if not entry["done"].wait(JOURNEY_EXTRAS_WAIT_SECONDS):
        return {"status": "pending"}
    result = entry["result"]
    if not result:
        return {"status": "unavailable", "journeys": []}
    return {"status": "ok", "journeys": result.get("journeys") or [], "took_ms": result.get("took_ms")}


def _add_train_fares(journeys: list[dict], railcard: str | None = None) -> None:
    """The fares for each journey's trains, first station to last (one through ticket), with a railcard's prices too."""
    from .rail_fares import RAILCARDS
    railcard = railcard if railcard in RAILCARDS else None
    seen: dict[tuple, list] = {}
    for journey in journeys:
        trains = [leg for leg in journey.get("legs") or [] if leg.get("mode", "train") == "train" and leg.get("from_crs")]
        if not trains:
            continue
        start, end = trains[0].get("from_crs"), trains[-1].get("to_crs")
        try:
            on = datetime.fromisoformat(str(trains[0].get("departs"))).date()
        except ValueError:
            on = None
        key = (start, end, on)
        if key not in seen:
            seen[key] = rail_fares.between(start, end, on, railcard)
        if seen[key]:
            journey["fares"] = {"from": trains[0].get("from") or trains[0].get("origin"),
                                "to": trains[-1].get("to") or trains[-1].get("destination"), "tickets": seen[key]}
            if railcard:
                journey["fares"]["railcard"] = RAILCARDS[railcard]


def _plan_transit_journey(plan: JourneyPlanIn, modes: frozenset[str]) -> dict:
    """Buses, or buses, trains and walking together (our own planner)."""
    import copy
    cache_key = _transit_plan_cache_key(plan, modes)
    now = time.monotonic()
    with _TRANSIT_PLAN_CACHE_LOCK:
        cached = _TRANSIT_PLAN_CACHE.get(cache_key)
        if cached and now - cached[0] <= TRANSIT_PLAN_CACHE_SECONDS:
            _TRANSIT_PLAN_CACHE.move_to_end(cache_key)
            result = copy.deepcopy(cached[1])
            result.setdefault("took_ms", {})["cache_hit"] = True
            return result
        if cached:
            _TRANSIT_PLAN_CACHE.pop(cache_key, None)
    _bus_interest.note("plan")
    from .transit_planner import TransitPlanner
    coordinates = (plan.origin_lat, plan.origin_lon, plan.destination_lat, plan.destination_lon)
    if any(value is None for value in coordinates):
        return {"status": "no_route", "journeys": [], "message": "Both places must be found on the map. Try a town, postcode or street."}
    global _TRANSIT_PLANNER, _TRANSIT_PLANNER_BUS_SOURCE
    bus_source = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    with _TRANSIT_PLANNER_LOCK:
        if _TRANSIT_PLANNER is None or _TRANSIT_PLANNER_BUS_SOURCE is not bus_source:
            _TRANSIT_PLANNER = TransitPlanner(rail_planner, bus_source)
            _TRANSIT_PLANNER_BUS_SOURCE = bus_source
        planner = _TRANSIT_PLANNER
    planner.blocked_stops = _blocked_bus_stops
    # A person planning waits for the page being built ahead to finish (one
    # planner at a time keeps memory down), and goes ahead regardless after
    # that wait rather than fail.
    slot = _planner_build_slots.acquire(timeout=PLANNER_WAIT_SECONDS)
    try:
        result = planner.plan((float(plan.origin_lat), float(plan.origin_lon)),
                              (float(plan.destination_lat), float(plan.destination_lon)), _journey_time(plan), modes, options=6)
    finally:
        if slot:
            _planner_build_slots.release()
        _memory.trim()
    result["provider"] = "BODS bus timetables" + (" and Network Rail timetable" if "train" in modes else "")
    if result.get("status") in {"ok", "no_route"}:
        with _TRANSIT_PLAN_CACHE_LOCK:
            _TRANSIT_PLAN_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(result))
            _TRANSIT_PLAN_CACHE.move_to_end(cache_key)
            while len(_TRANSIT_PLAN_CACHE) > TRANSIT_PLAN_CACHE_MAX:
                _TRANSIT_PLAN_CACHE.popitem(last=False)
    return result


def _plan_train_journey(plan: JourneyPlanIn) -> dict:
    """Our own planner over the Network Rail timetable: direct trains and changes."""
    origins = _rail_ends(plan.origin_name, plan.origin_lat, plan.origin_lon)
    targets = _rail_ends(plan.destination_name, plan.destination_lat, plan.destination_lon)
    if not origins or not targets:
        return {"status": "no_route", "journeys": [],
                "message": "No railway station near " + ("the start" if not origins else "the destination") + "."}
    if set(origins) & set(targets):
        return {"status": "no_route", "journeys": [], "message": "Both places are nearest the same station."}
    result = rail_planner.plan(origins, targets, _journey_time(plan), options=6)
    result["provider"] = "Network Rail timetable"
    return result


@app.get("/api/environment/measure")
def environment_measure(request: Request, url: str):
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Smart places are not ready")
    try:
        return smart_places.environment_measure(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Environment Agency lookup failed: {type(exc).__name__}: {exc}") from exc


@app.post("/api/integrations/street-manager", include_in_schema=False)
async def street_manager_webhook(request: Request):
    """Receive the signed DfT Street Manager public AWS SNS stream."""
    if not settings.street_manager_enabled or street_manager_store is None:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        content_length = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid content length")
    if content_length > 1_000_000:
        raise HTTPException(status_code=413, detail="Street Manager message is too large")
    raw = await request.body()
    if len(raw) > 1_000_000:
        raise HTTPException(status_code=413, detail="Street Manager message is too large")
    try:
        message = await asyncio.to_thread(verify_and_parse_sns_envelope, raw)
    except StreetManagerMessageError as exc:
        raise HTTPException(status_code=403, detail="Street Manager SNS message could not be verified") from exc

    if message.message_type == "SubscriptionConfirmation":
        confirmed = False
        if settings.street_manager_auto_confirm and message.subscribe_url:
            try:
                def _confirm_subscription() -> None:
                    response = requests.get(message.subscribe_url, timeout=12, allow_redirects=False)
                    response.raise_for_status()
                await asyncio.to_thread(_confirm_subscription)
                confirmed = True
            except requests.RequestException as exc:
                raise HTTPException(status_code=503, detail="Street Manager subscription confirmation failed") from exc
        state.set_source(SourceStatus(
            name="street_manager", enabled=True, connected=confirmed,
            mode="ready" if confirmed else "setup",
            message=(
                "Street Manager open-data subscription confirmed"
                if confirmed else
                "A valid Street Manager subscription request was received; automatic confirmation is disabled"
            ),
            last_message_at=datetime.now(timezone.utc), messages_seen=1,
        ))
        return {"accepted": True, "confirmed": confirmed}

    try:
        changed = street_manager_store.apply(message)
        events = street_manager_store.events()
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Street Manager snapshot could not be updated") from exc
    if changed:
        state.replace_events_for_source("DfT Street Manager Open Data", events)
    stats = street_manager_store.stats()
    state.set_source(SourceStatus(
        name="street_manager", enabled=True, connected=True,
        mode="live" if events else "ready",
        message=f"Street Manager open data • {len(events):,} active local-road events",
        last_message_at=datetime.now(timezone.utc),
        messages_seen=stats["objects"], movements_mapped=len(events),
    ))
    return {"accepted": True, "changed": changed, "active_events": len(events)}


@app.get("/api/traffic/status")
def traffic_status():
    """Live traffic speeds came from TomTom, whose free terms do not allow a
    public site; there is no open source of them. Kept for cached pages."""
    return {"enabled": False, "configured": False, "provider": None}


# Where "Book" buttons go. An affiliate link from the environment when one is
# set (so it can change without a release), else the operator's own site.
_BOOKING_SITES = {
    "national-express": "https://www.nationalexpress.com/",
    # Delay Repay: National Rail's compensation help, which links every
    # operator's own claim form. One place to change if the address moves.
    "delay-repay": "https://www.nationalrail.co.uk/help-and-assistance/compensation-and-refunds/",
}


def _affiliate_url(partner: str) -> str | None:
    url = {"national-express": getattr(settings, "national_express_affiliate_url", "")}.get(partner, "")
    return url if url.startswith("https://") else None


@app.get("/go/{partner}", include_in_schema=False)
def booking_redirect(partner: str):
    target = _affiliate_url(partner) or _BOOKING_SITES.get(partner)
    if not target:
        raise HTTPException(status_code=404, detail="Unknown booking partner")
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"})


def _map_browser_config() -> dict:
    """Return the read-only configuration safe to embed in the public page."""
    mapbox_token = str(getattr(settings, "mapbox_public_token", "") or "").strip()
    configured = bool(mapbox_token)
    return {
        "provider": "Mapbox",
        "configured": configured,
        # One pale base map everywhere (Mapbox Light). Railways are drawn by
        # the app's own rail line layer, so the map no longer swaps style when
        # trains are on, and the dark lines read clearly on the pale map.
        "tile_url": (
            "https://api.mapbox.com/styles/v1/mapbox/light-v11/tiles/512/"
            "{z}/{x}/{y}?access_token=" + mapbox_token
        ) if configured else None,
        # Kept for pages cached before this change; null disables the swap.
        "rail_tile_url": None,
        # Looking at buses: Mapbox Streets, with road names and junctions (same commercial licence).
        "bus_tile_url": (
            "https://api.mapbox.com/styles/v1/mapbox/streets-v12/tiles/512/"
            "{z}/{x}/{y}?access_token=" + mapbox_token
        ) if configured else None,
        # The TV screen's night look (/tv after sunset): Mapbox Dark.
        "night_tile_url": (
            "https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/512/"
            "{z}/{x}/{y}?access_token=" + mapbox_token
        ) if configured else None,
        "tile_size": 512,
        "zoom_offset": -1,
        "max_zoom": 20,
        "live_object_renderer": True,
        "attribution": (
            '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> '
            '&copy; <a href="https://www.mapbox.com/about/maps/" target="_blank" rel="noopener">Mapbox</a>'
        ),
        "aircraft_attribution": (
            'Aircraft: <a href="https://flyitalyadsb.com/" target="_blank" rel="noopener">FlyItalyADSB</a> '
            '(CC BY-SA 4.0) · <a href="https://www.adsb.lol/" target="_blank" rel="noopener">ADSB.lol</a> (ODbL)'
            if getattr(settings, "flyitaly_adsb_api_key", "") else
            'Aircraft: <a href="https://www.adsb.lol/" target="_blank" rel="noopener">ADSB.lol</a> (ODbL)'
        ),
        "message": None if configured else "Add MAPBOX_PUBLIC_TOKEN to enable the commercial basemap.",
        # Booking links that pay the site a commission must say so.
        "affiliates": {"national-express": _affiliate_url("national-express") is not None},
    }


@app.get("/api/map/config")
def map_config():
    """Publish only the read-only browser map configuration.

    Mapbox public tokens are designed for client-side use. The production token
    should be URL-restricted to the deployed domain in the Mapbox dashboard.
    """
    return JSONResponse(_map_browser_config(), headers={"Cache-Control": "no-store"})


_place_suggest = None


def _blocked_bus_stops(when: datetime | None = None) -> set[str]:
    """Stop codes BODS disruptions tell journey planners to avoid at ``when``."""
    when = when or datetime.now(timezone.utc)
    out: set[str] = set()
    for event in state.all_events():
        details = getattr(event, "details", None) or {}
        stops = details.get("blocked_stops")
        if not stops:
            continue
        if event.start_time and event.start_time > when or event.end_time and event.end_time < when:
            continue
        out.update(str(ref) for ref in stops)
    return out


def _naptan_stop_position(atco: str):
    """(lat, lon) of a bus stop by its ATCO code, from NaPTAN; None if unknown."""
    if smart_places is None or not atco:
        return None
    place = smart_places.get_place(f"bus-stop:{atco}")
    if not place or place.get("lat") is None:
        return None
    return float(place["lat"]), float(place["lon"])


def _place_suggester():
    global _place_suggest
    if _place_suggest is None:
        from .place_suggest import PlaceSuggest
        _place_suggest = PlaceSuggest(_stations, lambda: road_journey_planner.places)
    return _place_suggest


@app.get("/api/journeys/places")
def journey_places(request: Request, q: str = ""):
    """Towns, stations, postcodes and streets for the planner's From and To, as they are typed."""
    _enforce_public_budget(request, suggest_request_budget)
    return JSONResponse({"query": q, "places": _place_suggester().suggest(q)},
                        headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/search")
def search(request: Request, q: str, lat: float | None = None, lon: float | None = None):
    _enforce_public_budget(request, lookup_request_budget)
    if lat is not None and lon is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        lat = lon = None
    # Where the map is looking, so "5" finds the nearest buses on route 5.
    payload = activity_search.search(q, lat=lat, lon=lon)
    if smart_places is not None:
        try:
            from .search_places_tidy import tidy_places
            place_matches = tidy_places(smart_places.search_places(q, limit=8),
                                        near=(lat, lon) if lat is not None and lon is not None else None,
                                        town=bus_towns_service.town if bus_towns_service is not None else None)
            existing = payload.get("matches") or []
            payload["matches"] = place_matches + existing
        except Exception:
            pass
    return payload


@app.get("/api/cameras")
def cameras(request: Request, west: float, south: float, east: float, north: float, limit: int = 250):
    _enforce_public_budget(request, lookup_request_budget)
    _require_plus(request, "live_cameras", taste=True)
    if not (-180 <= west <= 180 and -180 <= east <= 180 and -90 <= south <= 90 and -90 <= north <= 90):
        raise HTTPException(status_code=400, detail="Invalid map bounds")
    if west > east or south > north:
        raise HTTPException(status_code=400, detail="Invalid map bounds")
    try:
        return traffic_cameras.for_bounds(west=west, south=south, east=east, north=north, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TfL JamCam feed unavailable: {type(exc).__name__}") from exc


@app.get("/api/cameras/nearest")
def nearest_camera(request: Request, lat: float, lon: float, max_km: float = 25.0):
    _enforce_public_budget(request, lookup_request_budget)
    _require_plus(request, "live_cameras", taste=True)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    max_km = max(1.0, min(float(max_km), 100.0))
    try:
        return traffic_cameras.nearest(lat=lat, lon=lon, max_km=max_km)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TfL JamCam feed unavailable: {type(exc).__name__}") from exc


@app.get("/api/activity/{activity_id:path}/usually")
def activity_usually(request: Request, activity_id: str):
    """How this train has run on earlier days, from the radar's own record."""
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if item is None or item.type != "train" or history_store is None:
        return {"days": 0}
    return history_store.usually(item) or {"days": 0}


@app.get("/api/activity/{activity_id:path}/lines")
def activity_lines(request: Request, activity_id: str):
    """The named railway lines a live train is on now, for a link from its panel."""
    _enforce_public_budget(request, lookup_request_budget)
    from .named_lines import lines_for
    item = state.get(activity_id)
    if item is None or item.type != "train":
        return {"lines": []}
    return {"lines": lines_for(item, _stations())}


@app.get("/api/activity/{activity_id:path}/media")
def activity_media(request: Request, activity_id: str, kind: str | None = None, model: str | None = None,
                   callsign: str | None = None, operator: str | None = None):
    _enforce_public_budget(request, lookup_request_budget)
    # A photograph is part of the core identification experience, not an
    # advanced-analysis feature. Keep the lookup rate limited, but available
    # to every visitor so the detail panel never turns into a paywall-shaped
    # blank space.
    item = state.get(activity_id)
    if item is not None and item.type == "bus":
        # Bus photos are off: Commons rarely has the right bus, and a wrong
        # one (once a 15th-century atlas page) misleads more than none.
        return {"ok": False, "reason": "no_bus_photos"}
    aircraft_hex = None
    if item is not None and item.type in {"aircraft", "sar"}:
        aircraft_hex = item.source_id
    elif item is None:
        match = re.fullmatch(r"(?:aircraft|sar):([0-9a-fA-F]{6})", activity_id)
        aircraft_hex = match.group(1) if match else None
    if aircraft_hex:
        try:
            exact_photo = planespotters_photos.lookup(aircraft_hex)
            if exact_photo.get("ok"):
                return exact_photo
            return {"ok": False, "reason": "no_planespotters_photo"}
        except requests.RequestException:
            return {"ok": False, "reason": "planespotters_unavailable"}
    if aircraft_hex or (item is not None and item.type in {"aircraft", "sar"}) or kind in {"aircraft", "sar"}:
        # Aircraft images are exact Planespotters airframe photos only. Never
        # substitute a Wikimedia type example: a plausible but unrelated
        # aircraft is materially misleading in a live identification panel.
        return {"ok": False, "reason": "no_planespotters_photo"}
    if not item:
        raise HTTPException(status_code=404, detail="Activity not found")
    try:
        return media_lookup.lookup(item)
    except Exception as exc:
        return {
            "ok": False,
            "query": media_lookup.query_for(item),
            "reason": f"Wikimedia lookup unavailable: {type(exc).__name__}",
        }


@app.get("/api/media/reference")
def media_reference(request: Request, kind: str, operator: str | None = None, model: str | None = None,
                    callsign: str | None = None):
    """An example photo of a kind of vehicle: this operator's colours, this type.

    For things the server does not keep (everyday aircraft from "planes above
    me"); the caller passes what it already knows.
    """
    _enforce_public_budget(request, lookup_request_budget)
    if kind != "train" or any(len(v or "") > 80 for v in (operator, model, callsign)):
        raise HTTPException(status_code=400, detail="Unsupported reference request")
    try:
        return media_lookup.reference(kind, operator, model, callsign)
    except Exception as exc:
        return {"ok": False, "reason": f"Wikimedia lookup unavailable: {type(exc).__name__}"}


flight_route_lookup = FlightRouteLookup(settings.adsb_lol_base_url)


@app.get("/api/activity/{activity_id:path}/flight-route")
def activity_flight_route(request: Request, activity_id: str, callsign: str | None = None,
                          lat: float | None = None, lon: float | None = None):
    """Departure and arrival airports for an airline flight, when known.

    Everyday aircraft from "planes above me" are not kept on the server, so
    the caller may pass the callsign and position it already has.
    """
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if item is not None and item.type in {"sar", "aircraft"}:
        callsign, lat, lon = item.name, item.lat, item.lon
    elif not (callsign and lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=404, detail="Aircraft activity not found")
    route = flight_route_lookup.lookup(callsign, lat, lon)
    if item is not None and item.type in {"sar", "aircraft"}:
        route = facing(route, lat, lon, track_of(item), getattr(item, "vertical_rate_fpm", None))
    payload = {"found": route is not None, "route": route}
    if route is None:
        # Why there is no route: no published route for this callsign, or the
        # route services could not be reached (with their error, no secrets).
        payload["reason"] = flight_route_lookup.last_reason
        if flight_route_lookup.last_reason == "lookup_failed":
            payload["error"] = flight_route_lookup.last_error
    return payload


@app.get("/api/activity/{activity_id:path}/aircraft")
def activity_aircraft(request: Request, activity_id: str):
    _enforce_public_budget(request, lookup_request_budget)
    _require_plus(request, "advanced_identity")
    item = state.get(activity_id)
    if not item or item.type not in {"sar", "aircraft"}:
        raise HTTPException(status_code=404, detail="Aircraft activity not found")
    return {
        "ok": True,
        "source": item.source,
        "hex": item.source_id,
        "registration": item.vehicle_ref,
        "type_code": item.aircraft_type_code,
        "model": item.aircraft_model,
        "operator": item.operator,
        "photo": None,
    }


def _train_quick_detail(item) -> dict:
    """Cheap, schedule-free facts for the first paint of a train sheet."""
    from .train_formation import describe

    coaches = darwin_collector.formation_for(item.train_uid, item.service_date) if darwin_collector is not None else []
    return {
        "available": True,
        "mode": "live_summary",
        "source": "Live railway data",
        "runs": [{
            "headcode": item.headcode,
            "train_uid": item.train_uid,
            "operator": item.operator,
            "origin": item.origin,
            "destination": item.destination,
            "next_location": item.next_location,
            "status": item.status,
            "delay_minutes": item.delay_minutes,
        }],
        "rolling_stock": train_reference.lookup(item.vehicle_ref),
        "formation": describe(item, coaches),
    }


@app.get("/api/activity/{activity_id:path}/rail")
def activity_rail(request: Request, activity_id: str, summary: bool = False):
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if not item or item.type != "train":
        raise HTTPException(status_code=404, detail="Train activity not found")
    if summary:
        return {"activity": activity_id, "detail": _train_quick_detail(item)}
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Rail intelligence is not ready")
    detail = smart_places.train_vehicle_detail(item)
    quick = _train_quick_detail(item)
    detail["rolling_stock"] = quick["rolling_stock"]
    detail["formation"] = quick["formation"]
    return {"activity": activity_id, "detail": detail}


@app.get("/api/rail/schedule/{train_uid}")
def rail_schedule(request: Request, train_uid: str, headcode: str | None = None, service_date: str | None = None):
    """Published route fallback for a station-board train without a live marker."""
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Rail intelligence is not ready")
    return {"train_uid": train_uid, "detail": smart_places.scheduled_train_detail(train_uid, headcode, service_date)}


@app.get("/api/rail/timetable/arrivals")
def rail_timetable_arrivals(request: Request, start: str, end: str, stations: str = "london", date: str | None = None):
    """Every passenger train booked to end at these stations between two clock
    times, with its timetabled path along the track (for timetable videos).
    Worked out in the background: ``ready`` is false until it is done."""
    from . import timetable_window
    _enforce_public_budget(request, lookup_request_budget)
    codes = list(timetable_window.LONDON_TERMINALS) if stations.strip().lower() == "london" else [
        code for code in stations.upper().split(",") if re.fullmatch(r"[A-Z]{3}", code.strip())]
    if not codes or not all(re.fullmatch(r"\d{2}:\d{2}", clock) for clock in (start, end)):
        raise HTTPException(status_code=400, detail="Give stations (or london) and start/end as HH:MM")
    if date is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise HTTPException(status_code=400, detail="date is YYYY-MM-DD")
    try:
        return timetable_window.window(schedules, codes, date, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/rail/timetable/longest")
def rail_timetable_longest(request: Request, date: str | None = None):
    """The longest passenger journeys booked on a day, and the longest one
    whole, with its path and calls (for timetable videos). Worked out in the
    background: ``ready`` is false until it is done."""
    from . import timetable_window
    _enforce_public_budget(request, lookup_request_budget)
    if date is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise HTTPException(status_code=400, detail="date is YYYY-MM-DD")
    try:
        return timetable_window.longest(schedules, date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/bus/timetable/window")
def bus_timetable_window_api(request: Request, bbox: str, start: str, end: str, date: str | None = None):
    """Every bus booked to run through an area (bbox south,west,north,east)
    between two clock times, with its booked stop times and route lines (for
    timetable videos). Worked out in the background: ``ready`` is false until
    it is done."""
    from . import bus_timetable_window
    _enforce_public_budget(request, lookup_request_budget)
    try:
        box = tuple(float(part) for part in bbox.split(","))
    except ValueError:
        box = ()
    if len(box) != 4 or not all(re.fullmatch(r"\d{2}:\d{2}", clock) for clock in (start, end)):
        raise HTTPException(status_code=400, detail="Give bbox as south,west,north,east and start/end as HH:MM")
    if date is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise HTTPException(status_code=400, detail="date is YYYY-MM-DD")
    store = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    if store is None:
        raise HTTPException(status_code=503, detail="Bus timetables are not available")
    try:
        return bus_timetable_window.window(store, box, date, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_RAIL_LINE_CACHE = "public, max-age=86400, stale-while-revalidate=604800"


@app.get("/api/rail/lines/national")
def rail_lines_national(request: Request):
    """Simplified railway network for national zooms (drawn when trains are on)."""
    _enforce_public_budget(request, tile_request_budget)
    return JSONResponse(rail_line_layer.national(), headers={"Cache-Control": _RAIL_LINE_CACHE})


@app.get("/api/rail/lines/{level}/{cx}/{cy}")
def rail_lines_cell(request: Request, level: int, cx: int, cy: int):
    """Detailed railway lines for one half-degree map cell."""
    _enforce_public_budget(request, tile_request_budget)
    try:
        payload = rail_line_layer.cell(level, cx, cy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": _RAIL_LINE_CACHE})


_passenger_stations_cache: tuple[float, list[dict]] = (0.0, [])


def _passenger_stations() -> list[dict]:
    """Stations with a passenger code, for naming stretches of line."""
    global _passenger_stations_cache
    loaded_at, rows = _passenger_stations_cache
    if rows and time.monotonic() - loaded_at < 3600:
        return rows
    found: dict[str, dict] = {}
    try:
        with connect(schedules.db_path) as conn:
            for crs, name, lat, lon in conn.execute(
                "SELECT crs, description, lat, lon FROM tiplocs WHERE crs IS NOT NULL AND crs<>'' AND lat IS NOT NULL AND lon IS NOT NULL"
            ):
                found.setdefault(str(crs), {"name": str(name or crs), "lat": float(lat), "lon": float(lon)})
    except sqlite3.Error:
        return rows
    _passenger_stations_cache = (time.monotonic(), list(found.values()))
    return _passenger_stations_cache[1]


def _train_position_now(vehicle, now: datetime) -> tuple[float, float] | None:
    """Where a train is now, or None if its record cannot say.

    One malformed record (a restored snapshot, a half-built estimate) must
    not fail a whole request listing every train; the error is kept for
    /api/health/runtime?detail=true so it can be fixed at the source.
    """
    try:
        return _estimated_train_position(vehicle, now) or (float(vehicle.lat), float(vehicle.lon))
    except Exception as error:  # noqa: BLE001 - reported, never raised
        _runtime["estimate_errors"] = _runtime.get("estimate_errors", 0) + 1
        _runtime["estimate_error"] = f"{type(error).__name__}: {error} ({getattr(vehicle, 'id', '?')})"[:300]
        return None


def _note_stream_error(error: Exception, row=None) -> None:
    """Count a live-stream failure for /api/health/runtime?detail=true."""
    import traceback
    _runtime["stream_errors"] = _runtime.get("stream_errors", 0) + 1
    frame = traceback.extract_tb(error.__traceback__)[-1] if error.__traceback__ else None
    where = f" at {frame.filename.rsplit('/', 1)[-1]}:{frame.lineno}" if frame else ""
    _runtime["stream_error"] = f"{type(error).__name__}: {error}{where} ({getattr(row, 'id', '-')})"[:400]


def _live_trains() -> list:
    return [row for row in state.all(include_buses=False, include_vessels=False, train_limit=None) if row.type == "train"]


@app.get("/api/rail/line")
def rail_line_at(request: Request, lat: float, lon: float, zoom: float = 12):
    """The stretch of railway at a tapped point, with the trains on it in order."""
    _enforce_public_budget(request, lookup_request_budget)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid location")
    # About 18 screen pixels at the caller's zoom, within sensible bounds.
    metres_per_pixel = 156543.03 * math.cos(math.radians(lat)) / (2 ** max(5.0, min(19.0, zoom)))
    reach_km = max(0.08, min(3.0, 18 * metres_per_pixel / 1000))
    return line_at(rail_line_layer, _live_trains(), _passenger_stations(), lat, lon, reach_km, datetime.now(timezone.utc))


_delay_hotspot_cache: tuple[float, list[dict]] = (-1e9, [])


@app.get("/api/rail/delays")
def rail_delay_hotspots(request: Request):
    """Stretches of line where trains are running late right now."""
    global _delay_hotspot_cache
    _enforce_public_budget(request, lookup_request_budget)
    return {"hotspots": _delay_hotspot_rows()}


def _delay_hotspot_rows() -> list[dict]:
    global _delay_hotspot_cache
    computed_at, rows = _delay_hotspot_cache
    if time.monotonic() - computed_at > 20:
        rows = delay_hotspots(rail_line_layer, _live_trains(), _passenger_stations(), datetime.now(timezone.utc))
        _delay_hotspot_cache = (time.monotonic(), rows)
    return rows


# "Never computed" must be older than any clock reading, including just after boot.


@app.get("/api/rail/fares")
def rail_fares_between(request: Request, origin: str, destination: str, railcard: str | None = None):
    """Walk-up and Advance fares between two stations (names as trains call them, or CRS codes)."""
    from .rail_fares import RAILCARDS
    _enforce_public_budget(request, lookup_request_budget)
    origin, destination = str(origin or "").strip()[:80], str(destination or "").strip()[:80]
    a, b = rail_planner.station_by_name(origin), rail_planner.station_by_name(destination)
    if not a or not b:
        raise HTTPException(status_code=404, detail="Station not found")
    if not rail_fares.ready():
        rail_fares.ensure()
        raise HTTPException(status_code=503, detail="Fares are loading", headers={"Retry-After": "60"})
    card = railcard if railcard in RAILCARDS else None
    result = {"from": rail_planner._name(a), "to": rail_planner._name(b), "from_crs": a, "to_crs": b,
              "tickets": rail_fares.between(a, b, None, card)}
    if card:
        result["railcard"] = RAILCARDS[card]
    return result


LEAVE_WALK_KM_PER_MINUTE = 0.075     # 4.5 km/h
LEAVE_ROAD_FACTOR = 1.3              # roads and paths are longer than a straight line
LEAVE_DRIVE_EXTRA_MINUTES = 5        # parking and walking to the platform


@app.get("/api/leave/estimate")
def leave_estimate(request: Request, station: str, lat: float, lon: float, depart: str | None = None):
    """How long from here to a station: on foot, and by car (with the traffic expected when you would set off).

    "When should I leave?" starts from these instead of asking for a guess.
    """
    _enforce_public_budget(request, lookup_request_budget)
    if not (49.0 <= lat <= 61.5 and -9.0 <= lon <= 2.5):
        raise HTTPException(status_code=400, detail="That location is outside Great Britain")
    crs = rail_planner.station_by_name(str(station or "").strip()[:80])
    row = rail_planner.stations.get(crs) if crs else None
    if not row or row.get("lat") is None:
        raise HTTPException(status_code=404, detail="Station not found")
    p1, p2 = math.radians(lat), math.radians(row["lat"])
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(row["lon"] - lon) / 2) ** 2
    km = 2 * 6371.0 * math.asin(math.sqrt(min(1.0, a)))
    walk = max(1, math.ceil(km * LEAVE_ROAD_FACTOR / LEAVE_WALK_KM_PER_MINUTE))
    drive, drive_source = None, None
    if km >= 0.8:
        # Without live routing: about 35 km/h on town roads.
        drive = math.ceil(km * LEAVE_ROAD_FACTOR / (35 / 60)) + LEAVE_DRIVE_EXTRA_MINUTES
        drive_source = "estimate"
        if road_journey_planner.configured and _billing_context(request).has("journey_planner"):
            set_off = None
            try:
                train_at = datetime.fromisoformat(str(depart)) if depart else None
                if train_at is not None and train_at.tzinfo is None:
                    train_at = train_at.replace(tzinfo=timezone.utc)
                if train_at is not None:
                    set_off = train_at - timedelta(minutes=drive)
                    if set_off <= datetime.now(timezone.utc) + timedelta(minutes=2):
                        set_off = None              # leaving now
            except ValueError:
                set_off = None
            try:
                routes = road_journey_planner.plan(lat, lon, row["lat"], row["lon"], "car", depart_at=set_off,
                                                   closures=_road_closures())
                seconds = [r["duration_seconds"] for r in routes.get("itineraries") or [] if r.get("duration_seconds")]
                if seconds:
                    drive = math.ceil(min(seconds) / 60) + LEAVE_DRIVE_EXTRA_MINUTES
                    drive_source = "traffic"
            except (ValueError, RuntimeError, requests.RequestException, KeyError, TypeError):
                pass
    suggest = "walk" if drive is None or walk <= 25 else "drive"
    return {"station": rail_planner._name(crs), "crs": crs, "km": round(km, 1),
            "walk_minutes": walk, "drive_minutes": drive, "drive_source": drive_source,
            "suggest": suggest, "minutes": walk if suggest == "walk" else drive}


@app.get("/api/rail/status")
def rail_operator_status(request: Request):
    """Each passenger operator: good service, minor or severe delays."""
    _enforce_public_budget(request, lookup_request_budget)
    return {"operators": _operator_rows()}


def _rail_league() -> dict:
    """UK rail right now: worst and best operator, biggest delay, worst stretch."""
    from .rail_league import league, post_text
    facts = league(_operator_rows(), _delay_hotspot_rows())
    from zoneinfo import ZoneInfo
    facts["clock"] = datetime.now(ZoneInfo("Europe/London")).strftime("%H:%M")
    facts["post"] = post_text(facts, facts["clock"])
    return facts


@app.get("/api/rail/league")
def rail_league_now(request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    return _rail_now()


_rail_cache: tuple[float, dict] = (-1e9, {})


def _rail_now() -> dict:
    """The rail facts, made at most once a minute: the words and the picture
    shared together come from the same moment."""
    global _rail_cache
    if time.monotonic() - _rail_cache[0] > 60:
        _rail_cache = (time.monotonic(), _rail_league())
    return _rail_cache[1]


# (the facts drawn, the picture): drawn again whenever the facts change, so a
# card never shows an older moment than the post it goes with.
_league_card: tuple[object, bytes] = (None, b"")


@app.get("/rail-now/card.png", include_in_schema=False)
def rail_league_card(fit: str | None = None):
    """The picture for a shared "UK rail right now": refreshed every two minutes.

    ``?fit=post``: 16:9, for a picture attached to a post.
    """
    global _league_card
    from .share_card import for_post, render_league
    facts = _rail_now()
    if _league_card[0] is not facts:
        _league_card = (facts, render_league(facts))
    data = for_post(_league_card[1]) if fit == "post" else _league_card[1]
    return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})


def _sky_league() -> dict:
    """UK sky right now: aircraft up, the star, military, highest, fastest."""
    from zoneinfo import ZoneInfo

    from .sky_league import league, post_text
    # Only aircraft heard in the last three minutes: a plane that landed and
    # went quiet is not "up".
    items = state.all(max_age_minutes=3, include_trains=False, include_buses=False, include_vessels=False)
    facts = league(items)
    facts["clock"] = datetime.now(ZoneInfo("Europe/London")).strftime("%H:%M")
    facts["post"] = post_text(facts, facts["clock"])
    return facts


_sky_cache: tuple[float, dict] = (-1e9, {})


def _sky_now() -> dict:
    global _sky_cache
    if time.monotonic() - _sky_cache[0] > 60:
        _sky_cache = (time.monotonic(), _sky_league())
    return _sky_cache[1]


@app.get("/api/sky/league")
def sky_league_now(request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    return _sky_now()


_sky_card: tuple[object, bytes] = (None, b"")


@app.get("/sky-now/card.png", include_in_schema=False)
def sky_league_card(fit: str | None = None):
    """The picture for a shared "UK sky right now". ``?fit=post``: 16:9."""
    global _sky_card
    from .share_card import for_post, render_sky
    facts = _sky_now()
    if _sky_card[0] is not facts:
        _sky_card = (facts, render_sky(facts))
    data = for_post(_sky_card[1]) if fit == "post" else _sky_card[1]
    return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})


@app.get("/sky-now", include_in_schema=False)
def sky_league_page(request: Request):
    """What is flying over the UK right now, as a page worth linking to."""
    from .seo_pages import sky_now_page
    return Response(sky_now_page(_sky_now(), _site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=60"})


@app.get("/embed/station/{name}", include_in_schema=False)
def embed_station_board(name: str, request: Request, rows: int = 6, theme: str = "light"):
    """A live departures board other websites show in an iframe (see embed_pages)."""
    from .embed_pages import clamp_rows, clean_theme, embed_board, embed_path
    from .seo_pages import crs_from_path
    crs = crs_from_path(name)
    station = next((row for row in _stations() if row["crs"] == crs), None) if crs else None
    if station is None:
        raise HTTPException(status_code=404, detail="Station not found")
    rows, theme = clamp_rows(rows), clean_theme(theme)
    if name != station["path"].rsplit("/", 1)[-1]:
        return RedirectResponse(embed_path(station) + f"?rows={rows}&theme={theme}", status_code=301)
    origin = _site_origin(request)

    def build() -> str:
        board = None
        if smart_places is not None:
            try:
                board = smart_places.rail_board(crs, 12)
            except Exception:
                board = None
        return embed_board(origin, station, board, rows=rows, theme=theme)

    def light() -> str:                        # busy server: say so, try again in a minute
        return embed_board(origin, station, None, rows=rows, theme=theme)
    return _cached_page(f"embed:{crs}:{rows}:{theme}", 45, build, light)


@app.get("/widgets", include_in_schema=False)
def widgets_page(request: Request):
    from .embed_pages import widgets_page_body
    from .seo_pages import _shell
    origin = _site_origin(request)

    def build() -> str:
        example = next((row for row in _stations() if row["crs"] == "LEI"), None) or next(iter(_stations()), None)
        return _shell(title="Free live train departures board for your website | UK Activity Radar",
                      description="Add a free live departures board for any GB station to your website: next trains, "
                                  "platforms, delays and cancellations, updated every minute. Copy one line of code.",
                      canonical=origin + "/widgets", body=widgets_page_body(origin, example))
    return _cached_page("widgets", 3600, build)


TV_PAGE_FILES = ("tv.html", "tv.js", "tv.css")


def _tv_page_build() -> str:
    """Which version of the screen this server has: a short hash of its page,
    script and style, worked out again only when one of them changes. A
    screen that was loaded with another one reloads itself (tv.js)."""
    stamp = tuple((name, (path := STATIC_DIR / name).stat().st_mtime_ns, path.stat().st_size) for name in TV_PAGE_FILES)
    return _tv_page_hash(stamp)


@functools.lru_cache(maxsize=4)
def _tv_page_hash(stamp: tuple) -> str:
    digest = hashlib.sha1()
    for name, *_ in stamp:
        digest.update((STATIC_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


# The TV stream's own worker threads: however busy the rest of the site is, its
# page and its data never wait behind it. (Its photos, fetched from elsewhere
# and sometimes slow, are not in this lane: they must not hold it up either.)
_tv_lane = anyio.CapacityLimiter(6)


def _in_tv_lane(endpoint):
    @functools.wraps(endpoint)
    async def run(*args, **kwargs):
        return await anyio.to_thread.run_sync(functools.partial(endpoint, *args, **kwargs), limiter=_tv_lane)
    return run


@app.get("/tv", include_in_schema=False)
@_in_tv_lane
def tv_page():
    """A 1920x1080 screen made to be streamed live (see app/tv.py), stamped
    with its version. Never kept by a cache without asking again: a screen
    reloading itself after a deploy must get the new page, not the old one."""
    html = (STATIC_DIR / "tv.html").read_text(encoding="utf-8")
    html = html.replace('<meta name="tv-build" content="">', f'<meta name="tv-build" content="{_tv_page_build()}">', 1)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


_tv_cache: tuple[float, dict] = (-1e9, {})
_tv_building = threading.Lock()
TV_FRESH_SECONDS = 25
# A snapshot is only built when a screen asks. Left unasked overnight, the
# first screen in the morning was answered with one five hours old (the dark
# night look and 22 trains at noon): older than this, it waits for a new one.
TV_STALE_SECONDS = 240
TV_KEEP_WARM_SECONDS = 180       # with no screen open, one build this often keeps the day's graphs whole
TV_HISTORY_AFTER_SECONDS = 300   # after a restart the live feeds take minutes to fill: no samples until then
# ... and sometimes longer: 22 trains at 100% on time at 06:45, after five
# minutes, stretched the day's graph across five empty hours. A sample waits
# for the trains feed to fill, or for half an hour (a quiet night).
TV_HISTORY_MIN_TRAINS = 200
TV_HISTORY_COLD_SECONDS = 1800


def _tv_history_ready(trains: int, up_for: float) -> bool:
    """Is the live feed warm enough for a sample of the day's graph?"""
    return up_for > TV_HISTORY_AFTER_SECONDS and (trains >= TV_HISTORY_MIN_TRAINS or up_for > TV_HISTORY_COLD_SECONDS)
_tv_started = time.monotonic()
TV_WARM_VEHICLES = 300       # the start-up build waits for this many trains, planes and buses (or two minutes)


def _tv_refresh(quick: bool = False) -> None:
    """Build one snapshot; only one build runs at a time, however many screens ask.
    ``quick``: leave out the parts that are slow on a cold start (today's
    specials, the station boards, the facts), for a first snapshot in seconds."""
    global _tv_cache
    lock = _tv_building                          # the lock taken is the one let go, whatever happens meanwhile
    if not lock.acquire(blocking=False):
        return
    try:
        _tv_cache = (time.monotonic(), _tv_build(quick=quick))
    except Exception as exc:                     # keep showing the last snapshot; the next poll tries again
        _tv_cache = (time.monotonic() - TV_FRESH_SECONDS + 5, {**_tv_cache[1], "error": f"{type(exc).__name__}"})
    finally:
        lock.release()


async def _tv_keep_warm_loop() -> None:
    """A snapshot every few minutes even with no screen open: the day's
    graphs had a hole from 06:45 to noon, and the first screen back an old picture."""
    while True:
        await asyncio.sleep(60)
        if time.monotonic() - _tv_cache[0] > TV_KEEP_WARM_SECONDS and not _tv_building.locked():
            await asyncio.to_thread(_tv_refresh, bool(not _tv_cache[1]))


@app.get("/api/tv")
@_in_tv_lane
def tv_snapshot(request: Request):
    """Where the TV screen goes next and why. Answers at once with the last
    snapshot and builds the next one in the background, so a screen never waits
    on the build (which reads every live feed and can take many seconds)."""
    _enforce_public_budget(request, tile_request_budget)
    if not _tv_cache[1] or time.monotonic() - _tv_cache[0] > TV_STALE_SECONDS:
        # Nothing yet, or so old it would show the wrong picture: wait for a quick build.
        with _tv_building:
            pass
        if not _tv_cache[1] or time.monotonic() - _tv_cache[0] > TV_STALE_SECONDS:
            _tv_refresh(quick=True)
            first = _tv_cache[1]
            threading.Thread(target=_tv_refresh, name="tv-build", daemon=True).start()
            return {**first, "build": _tv_page_build()}
    elif time.monotonic() - _tv_cache[0] > TV_FRESH_SECONDS and not _tv_building.locked():
        threading.Thread(target=_tv_refresh, name="tv-build", daemon=True).start()
    # The screen's version on this server: a screen loaded with another reloads itself.
    return {**_tv_cache[1], "build": _tv_page_build()}


def _with_stations(facts: list[dict]) -> list[dict]:
    """Station facts with where the station is, so the screen can go there."""
    where = {row["crs"]: row for row in _stations()} if any(f.get("crs") for f in facts) else {}
    return [{**f, "lat": where[f["crs"]]["lat"], "lon": where[f["crs"]]["lon"], "station": where[f["crs"]]["name"]}
            if f.get("crs") in where else f for f in facts]


_tv_history = None
_tv_airports = None
_tv_watch = None
_tv_go_arounds = None
_tv_weather = None
_tv_races = None
_tv_counters = None
_tv_freight_paths: dict[int, list] = {}
TV_FREIGHT_LOOKUPS = 25          # timetables looked up per build: the rest come in the next few builds
RACE_EVERY_SECONDS = 240         # one train-vs-car pair planned every four minutes


# A big station's board takes seconds to work out: once every two minutes is
# plenty for a card that shows for half a minute.
BOARD_FRESH_SECONDS = 120
_tv_board_cache: dict[str, tuple[float, dict | None]] = {}
_tv_boards_read = None


def _tv_board_lookups():
    """The station boards the TV build reads: each at most every two minutes,
    and at most 20 seconds of reading a build (the rest wait for the next)."""
    global _tv_boards_read
    if _tv_boards_read is None:
        from .tv_boards import BoardLookups

        def read(crs: str):
            return smart_places.rail_board(crs, 8) if smart_places is not None else None
        _tv_boards_read = BoardLookups(read, fresh=BOARD_FRESH_SECONDS)
    return _tv_boards_read
_tv_league_ranks: list[tuple[float, dict]] = []     # (monotonic time, operator -> rank), for the league's arrows


def _tv_boards(board, now: datetime) -> list[dict]:
    """Flap-board cards: two big stations' departures and the day's league."""
    from .tv_boards import board_scene, league_scene, ranks, stations_now
    found = []
    for station in stations_now(now):
        held = _tv_board_cache.get(station[0])
        if held and time.monotonic() - held[0] < BOARD_FRESH_SECONDS:
            if held[1]:
                found.append(held[1])
            continue
        try:
            rows = board(station[0])
            first = next((r for r in (rows or {}).get("departures") or [] if int(r.get("minutes") or 0) >= 0), None)
            calling = smart_places.calling_after(first.get("schedule_id"), station[0]) if first and smart_places else []
            scene = board_scene(station, rows, calling)
        except Exception:
            scene = None
        _tv_board_cache[station[0]] = (time.monotonic(), scene)
        if scene:
            found.append(scene)
    if history_store is not None:
        try:
            today = history_store.operators_on()
        except Exception:
            today = []
        tick = time.monotonic()
        _tv_league_ranks.append((tick, ranks(today)))
        del _tv_league_ranks[:-200]
        then = [r for t, r in _tv_league_ranks if tick - t >= 3000]
        scene = league_scene(today, then[-1] if then else None)
        if scene:
            found.append(scene)
    return found


def _tv_race_loop() -> None:
    """Plan the TV's train-vs-car races in the background, one pair at a time,
    taking the planner's one slot so it never runs beside a journey page."""
    global _tv_races
    from .tv_race import RaceBoard
    _tv_races = RaceBoard()

    def train_plan(a, b):
        return rail_planner.plan({a: 0.0}, {b: 0.0}, None, options=3)

    def car_plan(lat1, lon1, lat2, lon2, a, b):
        return road_journey_planner.plan(lat1, lon1, lat2, lon2, "car", from_name=a, to_name=b)
    while True:
        time.sleep(RACE_EVERY_SECONDS)
        if not road_journey_planner.configured or not _planner_build_slots.acquire(timeout=30):
            continue
        try:
            _tv_races.step(train_plan, car_plan)
        except Exception as exc:                # kept for /api/tv's "race_error"; the next pair still runs
            _tv_races.error = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            _planner_build_slots.release()


tv_chat_poster = ChatPoster(settings.youtube_client_id, settings.youtube_client_secret, settings.youtube_refresh_token)
tv_announcer = Announcer(DATA_DIR / "youtube-posts.json", per_day=settings.youtube_chat_posts_per_day) if tv_chat_poster.configured else None
tv_youtube = YouTubeLive(settings.youtube_api_key, settings.youtube_video_id, settings.youtube_channel_id,
                         settings.youtube_chat_on_screen, poster=tv_chat_poster if tv_announcer else None, announcer=tv_announcer,
                         skip_titles=settings.youtube_skip_titles.split(","))


@app.get("/live", include_in_schema=False)
def watch_live():
    """'Watch live on YouTube': the stream now if one is running, else the channel's live page."""
    video = tv_youtube.video_id or settings.youtube_video_id
    if video and re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        target = f"https://www.youtube.com/watch?v={video}"
    elif settings.youtube_channel_id and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", settings.youtube_channel_id):
        target = f"https://www.youtube.com/channel/{settings.youtube_channel_id}/live"
    else:
        target = "/tv"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@app.get("/api/tv/youtube", include_in_schema=False)
@_in_tv_lane
def tv_youtube_now(request: Request):
    """The stream's viewers and chat for the TV screen (polled from YouTube by one server thread)."""
    _enforce_public_budget(request, tile_request_budget)
    return JSONResponse(tv_youtube.snapshot(), headers={"Cache-Control": "no-store"})


_TV_QR_PATH = re.compile(r"^/[A-Za-z0-9/:?&=._%-]{0,200}$")


@app.get("/api/tv/qr.svg", include_in_schema=False)
@_in_tv_lane
def tv_qr(request: Request, path: str = "/"):
    """A QR code for the TV screen: a phone scans it to open this scene live.
    Only our own site's paths, so the screen cannot be made to point elsewhere."""
    _enforce_public_budget(request, tile_request_budget)
    if not _TV_QR_PATH.match(path):
        raise HTTPException(status_code=400, detail="Not a page on this site")
    return Response(_tv_qr_svg(path), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@functools.lru_cache(maxsize=256)
def _tv_qr_svg(path: str) -> bytes:
    import io

    import segno
    base = settings.public_base_url or "https://activityradar.uk"
    out = io.BytesIO()
    segno.make(base + path, error="m").save(out, kind="svg", scale=1, border=1, omitsize=True, dark="#0f1a2a", light="#ffffff", xmldecl=False)
    return out.getvalue()


# Chat requests made into scenes, by message: worked out once (a place lookup
# can take a second), kept while the request waits to be shown.
_tv_request_scenes: dict[str, dict | None] = {}


def _tv_rail_notices(crs: str) -> list[dict]:
    """National Rail's notices for one station, for a viewer's !delay request."""
    if not rdm.status().get("disruptions"):
        return []
    from .station_knowledge import disruption_items
    row = rail_planner.stations.get(crs) or {}
    here = {"name": row.get("name"), "lat": row["lat"], "lon": row["lon"]} if row.get("lat") is not None else None

    def locate(name: str):
        spot = next(iter(_place_suggester().suggest(name, limit=1)), None)
        return (float(spot["lat"]), float(spot["lon"])) if spot and spot.get("lat") is not None else None
    # A notice about somewhere far away (a station list can carry one) is left out.
    return disruption_items(rdm.station_disruptions(crs), here=here, locate=locate if here else None)


def _tv_temperature(lat: float, lon: float) -> dict | None:
    """The last temperature at the big city near a spot (within 40 km), for a !weather request."""
    from .tv import PLACES, _km
    city = min(PLACES, key=lambda p: _km(lat, lon, p["lat"], p["lon"]))
    if _tv_weather is None or _km(lat, lon, city["lat"], city["lon"]) > 40:
        return None
    temp = _tv_weather.get(city["place"])
    return {"place": city["place"], "temp_c": temp["temp_c"]} if temp else None


def _tv_chat_scenes(trains: list, aircraft: list, board, now: datetime, *, specials: list = (), races: list = (),
                    events: list = ()) -> list[dict]:
    """Viewers' requests from the live chat, and while the stream is live, the
    card that says how to make one. A request that finds nothing leaves the
    queue at once, with a note for the screen (``_tv_asks``)."""
    from .tv import scene_link, sun_line
    from .tv_requests import help_scene, missed_note, request_scene
    from .youtube_live import TOURS
    asked = tv_youtube.requests()
    waiting = {r["id"] for r in asked}
    for gone in [k for k in _tv_request_scenes if k not in waiting]:
        del _tv_request_scenes[gone]
    found = []
    for request in asked:
        if request["id"] not in _tv_request_scenes or request["what"] in TOURS:   # a tour's stops stay up to date
            try:
                _tv_request_scenes[request["id"]] = request_scene(
                    request, trains=trains, aircraft=aircraft, board=board,
                    find_place=lambda text: _place_suggester().suggest(text, limit=5),
                    stations_near=lambda lat, lon: rail_planner.stations_near(lat, lon, limit=3),
                    notices=_tv_rail_notices, specials=specials, races=races,
                    rain_near=rain_radar.rain_near, warnings=[e for e in events if e.type == "weather"],
                    temperature=_tv_temperature, now=now)
            except Exception:
                _tv_request_scenes[request["id"]] = None
        if made := _tv_request_scenes[request["id"]]:
            tv_youtube.served(request["id"])
            found += made if isinstance(made, list) else [made]       # a tour: its stops, in order
        else:
            tv_youtube.miss(request["id"], missed_note(request))
            del _tv_request_scenes[request["id"]]
    if tv_youtube.live and tv_youtube.chat_on_screen:
        found.append(help_scene())
    for scene in found:
        scene.setdefault("link", scene_link(scene))
        scene.setdefault("sun", sun_line(scene["lat"], scene["lon"], now))
    return found


def _tv_asks() -> list[dict]:
    """The chat's requests for the screen's "From the chat" list: each one
    waiting (its scene's key, so a screen knows when it has shown it), and
    for a minute or so, each that found nothing and why."""
    def said(r: dict) -> str:
        return f"!{r['what']} {r['value']}".strip()
    rows = [{"key": f"request:{r['id']}", "name": r["name"], "ask": said(r)}
            for r in tv_youtube.requests() if _tv_request_scenes.get(r["id"])]
    rows += [{"key": f"missed:{r['id']}", "name": r["name"], "ask": said(r), "note": r["note"]} for r in tv_youtube.missed()]
    return rows


def _tv_breaking_now(trains: list, aircraft: list, now: datetime, clock: float) -> list[dict]:
    """Breaking news found in the live data: a go-around, a busy airport gone
    quiet, punctuality falling across Britain, a train two hours late. Each
    detector on its own: one that fails leaves the others, and the feed, be."""
    global _tv_go_arounds
    from .tv import NEWS, scene_link, sun_line
    from .tv_breaking import GoArounds, punctuality_drop, quiet_airports, very_late_train
    if _tv_go_arounds is None:
        _tv_go_arounds = GoArounds()
    found = []
    for detect in (lambda: (_tv_go_arounds.observe(aircraft, clock), _tv_go_arounds.scenes(aircraft, now))[1],
                   lambda: quiet_airports(_tv_airports.seen, _tv_airports.begun, clock, now),
                   lambda: [punctuality_drop(_tv_history.recent(now, hours=2), now)],
                   lambda: [very_late_train(trains, now)]):
        try:
            found += [s for s in detect() if s]
        except Exception:
            continue
    for scene in found:
        scene["news"] = scene["score"] >= NEWS
        scene.setdefault("link", scene_link(scene))
        scene.setdefault("sun", sun_line(scene["lat"], scene["lon"], now))
    return found


def _tv_warm(wait: float = 120, every: float = 5) -> None:
    """At start-up: a quick snapshot first, then the full one, before any
    screen asks. After a deploy the first full build took over a minute and a
    half (cold databases), and the screens waited on it. It waits (up to two
    minutes) for the live feeds' first trains, so the first picture is not an
    empty country."""
    waited = 0.0
    while waited < wait and len(state.all(max_age_minutes=20, include_vessels=False)) < TV_WARM_VEHICLES:
        time.sleep(every)
        waited += every
    try:
        if not _tv_cache[1]:
            _tv_refresh(quick=True)
        _tv_refresh()
    except Exception:
        pass


def _tv_freight_path(budget: list[int]):
    """A freight train's timetabled way, for how far along it is: each
    timetable looked up once, a few per build, never holding the build up."""
    def path_of(train) -> list:
        sid = getattr(train, "schedule_id", None)
        if not sid:
            return []
        if sid not in _tv_freight_paths:
            if budget[0] <= 0:
                return []
            budget[0] -= 1
            if len(_tv_freight_paths) > 4000:
                _tv_freight_paths.clear()
            try:
                _tv_freight_paths[sid] = schedules.timing_point_path(sid)
            except Exception:
                _tv_freight_paths[sid] = []
        return _tv_freight_paths[sid]
    return path_of


def _tv_scene_weather(scene: dict) -> None:
    """The weather where the map is, for the screen's header: the nearest big
    city's temperature (within 40 km) and, from the radar, rain there now."""
    from .tv import PLACES, _km
    city = min(PLACES, key=lambda p: _km(scene["lat"], scene["lon"], p["lat"], p["lon"]))
    if _km(scene["lat"], scene["lon"], city["lat"], city["lon"]) > 40 or not (temp := _tv_weather.get(city["place"])):
        return
    scene["temp"] = f"{city['place']} {temp['temp_c']}°C"
    rain = None
    try:
        near = rain_radar.rain_near(city["lat"], city["lon"], km=5)
    except Exception:
        near = None
    if near and near.get("share", 0) >= 0.3:
        mm = near.get("max_mm_h") or 0
        rain = "Heavy rain" if mm >= 10 else "Rain" if mm >= 2.5 else "Light rain" if mm >= 0.5 else None
    scene["weather"] = {"place": city["place"], "temp_c": temp["temp_c"], **({"rain": rain} if rain else {})}


def _tv_build(quick: bool = False) -> dict:
    global _tv_history, _tv_airports, _tv_weather, _tv_watch, _tv_counters
    from zoneinfo import ZoneInfo

    from .city_weather import CityWeather
    from .tv import (PLACES, AirportTraffic, DayHistory, delays_widget, headlines, is_night, news, operator_bars,
                     operator_share, scenes, sky_news, sky_widget, stations_widget, weather_widget)
    from .tv_breaking import BreakingWatch
    from .tv_counters import DayCounters
    from .tv_freight import freight_widget
    if _tv_history is None:
        _tv_history = DayHistory(DATA_DIR / "tv-history.json")
    if _tv_counters is None:
        _tv_counters = DayCounters(DATA_DIR / "tv-counters.json")
    if _tv_weather is None:
        _tv_weather = CityWeather(PLACES)
    timings: dict[str, int] = {}
    mark = [time.perf_counter()]

    def took(part: str) -> None:                 # how long each part of the build took, for /api/tv's "timings_ms"
        at = time.perf_counter()
        timings[part] = round((at - mark[0]) * 1000)
        mark[0] = at
    now = datetime.now(ZoneInfo("Europe/London"))
    if _tv_airports is None:                     # landings today carry on through a restart
        _tv_airports = AirportTraffic(landed=_tv_history.landed_today(now), day=now.date())
    rail = _rail_now()
    took("rail")
    sky = _sky_now()
    took("sky")
    vehicles = state.all(max_age_minutes=20, include_vessels=False)
    aircraft = [v for v in vehicles if v.type in {"aircraft", "sar"}
                and (v.last_updated is None or (datetime.now(timezone.utc) - v.last_updated).total_seconds() < 180)]

    board = _tv_board_lookups()
    board.start()
    events = state.all_events()
    took("vehicles")
    trains = _live_trains()
    took("trains")
    try:
        specials = [] if quick else _specials_today()
    except Exception:
        specials = []
    took("specials")
    try:
        facts = [] if quick else _did_you_know()
    except Exception:
        facts = []
    took("facts")
    status_rows = _operator_rows()
    operators = operator_bars(status_rows)
    _tv_counters.observe(now, trains)
    took("operators")
    try:                                          # London's TfL cameras, for the traffic scenes
        cameras = traffic_cameras.every()
    except Exception:
        cameras = []
    took("cameras")
    boards = [] if quick else _tv_boards(board, now)
    took("boards")
    found = scenes(trains=trains, aircraft=aircraft, buses=[v for v in vehicles if v.type == "bus"],
                   events=events, rail=rail, sky=sky, rain_near=rain_radar.rain_near, board=None if quick else board, now=now,
                   specials=specials, facts=_with_stations([f for f in facts if f.get("lede")]), operators=operators,
                   airports=_tv_airports.widget(now), cameras=cameras, camera_look=tv_camera_looks,
                   races=_tv_races.scenes(datetime.now(timezone.utc)) if _tv_races is not None else [], boards=boards)
    took("scenes")
    found += _tv_chat_scenes(trains, aircraft, board, now, specials=specials, events=events,
                             races=_tv_races.scenes(datetime.now(timezone.utc)) if _tv_races is not None else [])
    took("requests")
    for scene in found:                          # the weather where the map is, when a station near it reports
        _tv_scene_weather(scene)
    if not quick:
        _tv_journeys(found, aircraft)
    took("journeys")
    if not quick and _tv_history_ready(rail.get("running") or 0, time.monotonic() - _tv_started):
        # Not a start-up build: 22 trains at 100% on time, before the feeds filled, sat in the day's graph.
        _tv_history.add(now, rail.get("percent_on_time"), rail.get("running") or 0, sky.get("up") or 0, landed=_tv_airports.landed)
    if len(_tv_history.today(now)) < 6:                     # a graph needs half an hour of the day first
        found = [s for s in found if s["key"] != "data:today"]
    clock = time.monotonic()
    _tv_airports.observe(aircraft, now, clock)
    found += _tv_breaking_now(trains, aircraft, now, clock)
    if _tv_watch is None:
        _tv_watch = BreakingWatch()
    found = _tv_watch.scenes(found, clock)                  # nothing breaking goes out until seen twice
    if tv_announcer is not None and not quick:              # what's worth a line in the live chat
        tv_announcer.offer(found)
    widgets = {"punctuality": {"now": rail.get("percent_on_time"), "history": _tv_history.recent(now),
                               "today": _tv_history.today(now)},
               "operators": operators, "sky": sky_widget(sky, _tv_national(aircraft, now)),
               "weather": weather_widget(events, rain_radar.rain_near,
                                         _tv_weather.get if _tv_weather is not None else None),
               "delays": delays_widget(trains, limit=5), "stations": stations_widget(trains, limit=8),
               "airports": _tv_airports.widget(now), "share": operator_share(status_rows),
               "freight": freight_widget(trains, _tv_freight_path([TV_FREIGHT_LOOKUPS])),
               "counters": _tv_counters.widget(now)}
    took("widgets")
    return {"at": now.isoformat(timespec="seconds"), "night": is_night(now), "scenes": found, "timings_ms": timings,
            "widgets": widgets, "asks": _tv_asks(),
            "headlines": headlines(rail, sky, _now("uk")),
            "news": _tv_watch.news(news(rail, sky, _now("uk"), _tv_rail_news())
                                   + sky_news(sky, None if quick else _tv_longest(aircraft),
                                              live=tv_youtube.live and tv_youtube.chat_on_screen), clock),
            "national": {"trains": rail.get("running") or 0, "on_time": rail.get("percent_on_time"),
                         "aircraft": sky.get("up") or 0, "military": sky.get("military") or 0}}


_tv_route_pool = None
_tv_route_asked: dict[str, float] = {}


def _tv_route(item) -> dict | None:
    """A plane's route for the TV card, from what the route lookup has lately
    found. One not looked up yet is fetched in the background for the next
    build: the TV's feed never waits on the route services."""
    global _tv_route_pool

    from .flight_routes import airline_callsign
    known, route = flight_route_lookup.peek(item.name)
    if known:
        return route
    code, clock = airline_callsign(item.name), time.monotonic()
    if code is None or clock - _tv_route_asked.get(code, -1e9) < 60:
        return None
    if len(_tv_route_asked) > 2000:
        _tv_route_asked.clear()
    _tv_route_asked[code] = clock
    if _tv_route_pool is None:
        _tv_route_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tv-routes")
    lat, lon = item.lat, item.lon

    def look() -> None:
        try:
            flight_route_lookup.lookup(code, lat, lon)
        except Exception:
            pass
    _tv_route_pool.submit(look)
    return None


def _tv_journeys(found: list, aircraft: list) -> None:
    """A plane's card says how far along its journey it is: from, to, miles
    flown and to go (in place of the card's own From / To line)."""
    from .tv_journey import journey
    from .tv_trails import trails
    by_id = {a.id: a for a in aircraft if a.type == "aircraft" and str(a.cool_category or "").lower() != "rescue"}
    for scene in found:
        item = by_id.get(scene.get("follow")) if scene.get("kind") == "planes" else None
        if item is None or not item.name or scene.get("chart"):
            continue
        try:
            found_journey = journey(item.lat, item.lon, _tv_route(item), item.name, trails.heights(item.id),
                                    track=track_of(item), rate=getattr(item, "vertical_rate_fpm", None))
        except Exception:
            found_journey = None
        if found_journey:
            speed = getattr(item, "speed", None)
            found_journey["speed_kt"] = round(speed) if isinstance(speed, (int, float)) else None   # for "lands about"
            scene["journey"], scene["chart"] = found_journey, "journey"
            scene["list"] = [r for r in scene.get("list") or []
                             if not (str(r.get("main", "")).startswith("From ") or str(r.get("sub", "")).startswith("To "))]


def _tv_national(aircraft: list, now: datetime) -> dict:
    """The "In the sky" panel's numbers: the next touchdown, landings today, people on board."""
    from .tv_national import next_touchdown, people_on_board
    out = {"landed": _tv_airports.landed if _tv_airports is not None else 0}
    for key, work in (("next", lambda: next_touchdown(aircraft, now)), ("people", lambda: people_on_board(aircraft))):
        try:
            out[key] = work()
        except Exception:
            out[key] = None
    return out


LONG_HAUL_MILES = 1500


def _tv_longest(aircraft: list) -> dict | None:
    """The longest flight over Britain right now, of those whose routes are
    known: the highest few airliners (long-haul cruise) are looked up in the
    background, so there is usually one to tell."""
    from .tv_journey import journey
    try:
        airliners = [a for a in aircraft if a.type == "aircraft" and a.name and str(a.cool_category or "").lower() != "rescue"]
        for a in sorted((a for a in airliners if isinstance(a.altitude_ft, (int, float))), key=lambda a: -a.altitude_ft)[:6]:
            _tv_route(a)
        best = None
        for a in airliners:
            known, route = flight_route_lookup.peek(a.name)
            found = journey(a.lat, a.lon, route, a.name, track=track_of(a), rate=a.vertical_rate_fpm) if known and route else None
            if found and found["flown_mi"] + found["to_go_mi"] >= LONG_HAUL_MILES and (
                    best is None or found["flown_mi"] + found["to_go_mi"] > best["flown_mi"] + best["to_go_mi"]):
                best = found
        return best
    except Exception:
        return None


_tv_positions: dict[tuple, tuple[float, list]] = {}
_tv_rail_news_cache: tuple[float, list] = (-1e9, [])


def _tv_rail_news() -> list[dict]:
    """National Rail's incident notices for the TV's news bar, every two minutes."""
    global _tv_rail_news_cache
    at, items = _tv_rail_news_cache
    if time.monotonic() - at < 120:
        return items
    items = []
    if rdm.status().get("disruptions"):
        try:
            from .rail_incidents import describe
            from .tv import rail_news
            items = rail_news(rdm.service_indicators(), lambda ident: describe(rdm.incident(ident)))
        except Exception:
            items = []
    _tv_rail_news_cache = (time.monotonic(), items)
    return items


def _wrong_livery(item, found: dict) -> bool:
    """A military aircraft is a civil airliner's type in air-force colours:
    an RAF Voyager is an A330 but a Thomas Cook A330 is no picture of it.
    For those, only a photo of the very airframe."""
    if found.get("match_kind") == "exact_airframe":
        return False
    from .tv import _flag
    return _flag(item) == "m"


@app.get("/api/tv/photo/{activity_id:path}")
def tv_photo(request: Request, activity_id: str):
    """An openly licensed Commons photo of this aircraft, or of its type, with
    its credit. Not Planespotters: those may only be shown as linked thumbnails."""
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if item is None or item.type not in {"aircraft", "sar"}:
        return {"ok": False}
    try:
        found = media_lookup.lookup(item)
    except Exception:
        return {"ok": False}
    if not found.get("ok") or not str(found.get("thumbnail_url") or "").startswith("https://"):
        return {"ok": False}
    if _wrong_livery(item, found):
        return {"ok": False}
    who = re.sub(r"\s+", " ", str(found.get("artist") or "")).strip()[:60]
    return {"ok": True, "url": found["thumbnail_url"], "type_photo": found.get("match_kind") == "type_reference",
            "credit": " · ".join(x for x in (f"Photo: {who}" if who else "Photo", found.get("license"), "Wikimedia Commons") if x)}


@app.get("/api/tv/place-photo/{key}")
def tv_place_photo(request: Request, key: str):
    """An openly licensed Commons photo of the landmark a 'Did you know?' card is about."""
    _enforce_public_budget(request, lookup_request_budget)
    from .tv_facts import PHOTOS
    if key not in PHOTOS:
        return {"ok": False}
    try:
        found = media_lookup.place(*PHOTOS[key])
    except Exception as exc:
        return {"ok": False, "reason": f"error: {type(exc).__name__}"}
    if not found.get("ok") or not str(found.get("thumbnail_url") or "").startswith("https://"):
        return {"ok": False, "reason": found.get("reason") or "no_photo"}   # says why, so it can be checked
    who = re.sub(r"\s+", " ", str(found.get("artist") or "")).strip()[:60]
    return {"ok": True, "url": found["thumbnail_url"],
            "credit": " · ".join(x for x in (f"Photo: {who}" if who else "Photo", found.get("license"), "Wikimedia Commons") if x)}


@app.get("/api/tv/positions")
@_in_tv_lane
def tv_positions(request: Request, w: float, s: float, e: float, n: float, kinds: str = "ta", trails: int = 0,
                 landing: str = ""):
    """Trains, aircraft or buses in the TV map's view, rounded so viewers share a copy.

    ``trails=1`` adds where each train and plane has been in the last few
    minutes, as a last element of its row (a flat [lat, lon, ...] list,
    oldest first), for the TV's light trails. Only for a view smaller than a
    region: the whole country's trails would be a large answer nobody can see.

    On the map-tile budget, not the lookup one: a screen asks every few
    seconds, the answer is cached, and a refusal leaves the stream's map bare."""
    _enforce_public_budget(request, tile_request_budget)
    from .tv import positions
    kinds = "".join(sorted(set(kinds) & {"t", "a", "b"})) or "ta"
    box = (math.floor(w * 2) / 2, math.floor(s * 2) / 2, math.ceil(e * 2) / 2, math.ceil(n * 2) / 2)
    if not (-12 <= box[0] < box[2] <= 6 and 48 <= box[1] < box[3] <= 62):
        raise HTTPException(status_code=400, detail="Outside the UK")
    trails = 1 if trails and (box[2] - box[0]) * (box[3] - box[1]) <= 60 else 0
    key = (*box, kinds, trails)
    hit = _tv_positions.get(key)
    if hit is None or time.monotonic() - hit[0] > 8:
        # A buses-only view of the country shows every bus, not the newest 4,000.
        items = state.all(max_age_minutes=20, bbox=box, include_trains="t" in kinds, include_buses="b" in kinds,
                          include_vessels=False, bus_limit=12000 if kinds == "b" else 4000)
        # Planes are carried on from their last report to where they are now
        # (tv.plane_now), so a region read a few minutes ago keeps its sky.
        if trails:
            from .tv_trails import trails as book
            hit = (time.monotonic(), positions(items, box, kinds, trails=book))
        else:
            hit = (time.monotonic(), positions(items, box, kinds))
        _memory.bound_cache(_tv_positions, 40, 60, time.monotonic())
        _tv_positions[key] = hit
    return {"box": box, "rows": hit[1], **({"story": _tv_landing_now(landing)} if landing else {})}


_tv_landings_now: dict[str, tuple[float, dict | None]] = {}


def _tv_landing_now(place: str) -> dict | None:
    """The landing queue at one airport as it is now, for the screen showing it.

    The story comes with the last build of the TV's tour, up to two minutes
    old: Heathrow's queue has moved on by then, and a plane that joined it
    since was on the map but not in the list or the side view."""
    from .tv_landings import AIRPORTS, WITHIN_KM, landing_scenes
    airport = next((a for a in AIRPORTS if a["place"] == place), None)
    if airport is None:
        return None
    hit = _tv_landings_now.get(place)
    if hit is None or time.monotonic() - hit[0] > 5:
        north = WITHIN_KM / 111 + 0.05
        east = north / math.cos(math.radians(airport["lat"]))
        near = state.all(max_age_minutes=3, include_trains=False, include_buses=False, include_vessels=False,
                         bbox=(airport["lon"] - east, airport["lat"] - north, airport["lon"] + east, airport["lat"] + north))
        planes = [v for v in near if v.type in {"aircraft", "sar"}]
        story = next((s for s in landing_scenes(planes, datetime.now(timezone.utc), least=1) if s["place"] == place), None)
        hit = _tv_landings_now[place] = (time.monotonic(), story)
    return hit[1]


@app.get("/rail-now", include_in_schema=False)
def rail_league_page(request: Request):
    """UK train delays right now, as a page worth linking to."""
    from .seo_pages import rail_now_page
    return Response(rail_now_page(_rail_now(), _site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=60"})


def _now_board(topic: str) -> dict:
    """Roads, floods, weather or the whole UK right now (see uk_now)."""
    from zoneinfo import ZoneInfo

    from . import uk_now
    clock = datetime.now(ZoneInfo("Europe/London")).strftime("%H:%M")
    if topic == "uk":
        summary = state.summary()
        return uk_now.overview_board(
            clock, live_total=int(summary.get("visible") or 0), buses=int((summary.get("by_type") or {}).get("bus") or 0),
            rail=_rail_now(), sky=_sky_now(), roads=_now("roads"), floods=_now("floods"), weather=_now("weather"))
    if topic in {"engineering", "weekend"}:
        from .engineering_works import areas_on, national_board, weekend_days
        today = datetime.now(ZoneInfo("Europe/London")).date()
        days = [today] if topic == "engineering" else weekend_days(today)
        try:
            areas = areas_on(schedules, days) if schedules.ready() else []
        except Exception:
            areas = []
        board = national_board(areas, clock, days, topic=topic, path=uk_now.TOPICS[topic]["path"])
        board["areas"], board["days"] = areas[:60], [d.isoformat() for d in days]
        return board
    if topic == "steam":
        today = datetime.now(ZoneInfo("Europe/London"))
        return uk_now.steam_board(_specials_today(), clock, f"today ({today.strftime('%a')} {today.day} {today.strftime('%b')})",
                                  _steam_running(), now=today)
    events = state.all_events()
    if topic == "roads":
        return uk_now.roads_board(events, clock)
    if topic == "floods":
        return uk_now.floods_board(events, clock)
    return uk_now.weather_board(events, clock)


_NOW_TOPICS = ("roads", "floods", "weather", "uk", "steam", "engineering", "weekend")
_now_cache: dict[str, tuple[float, dict]] = {}
_now_cards: dict[str, tuple[object, bytes]] = {}


def _now(topic: str) -> dict:
    hit = _now_cache.get(topic)
    if hit is None or time.monotonic() - hit[0] > 60:
        hit = _now_cache[topic] = (time.monotonic(), _now_board(topic))
    return hit[1]


# Today's railtours and charters, from the timetable: one query a day, kept
# ten minutes so late-added (VSTP) specials show up.
_specials_cache: tuple[str, float, list] = ("", -1e9, [])


def _specials_today() -> list[dict]:
    global _specials_cache
    from zoneinfo import ZoneInfo

    from .rail_specials import specials_on
    today = datetime.now(ZoneInfo("Europe/London")).date()
    day, at, found = _specials_cache
    if day != today.isoformat() or time.monotonic() - at > 600:
        try:
            found = specials_on(schedules, today) if schedules.ready() else []
        except sqlite3.Error:
            found = []
        _specials_cache = (today.isoformat(), time.monotonic(), found)
    return found


def _steam_running() -> frozenset[str]:
    """UIDs of trains on the map now that the classifier is sure are steam."""
    return frozenset(str(v.train_uid).strip() for v in state.cool_candidates(limit=50)
                     if getattr(v, "cool_subtype", None) == "steam" and getattr(v, "train_uid", None))


@app.get("/api/rail/specials")
def rail_specials(request: Request, lat: float | None = None, lon: float | None = None, radius: float = 15):
    """Today's railtours and charters; with lat and lon, those still to pass within ``radius`` miles."""
    from zoneinfo import ZoneInfo

    from .rail_specials import passing_near, public
    _enforce_public_budget(request, lookup_request_budget)
    specials, steam = _specials_today(), _steam_running()
    body: dict = {"specials": [{**public(s), "steam": s["uid"] in steam} for s in specials]}
    if lat is not None and lon is not None:
        if not (49 <= lat <= 61 and -9 <= lon <= 2.5):
            raise HTTPException(status_code=400, detail="Outside Great Britain")
        now = datetime.now(ZoneInfo("Europe/London"))
        body["near"] = [{**s, "steam": s["uid"] in steam} for s in passing_near(specials, lat, lon, radius, after=now)]
    return JSONResponse(body, headers={"Cache-Control": "public, max-age=120"})


@app.get("/api/now/{topic}")
def now_board(request: Request, topic: str):
    if topic not in _NOW_TOPICS:
        raise HTTPException(status_code=404, detail="Unknown board")
    _enforce_public_budget(request, lookup_request_budget)
    return _now(topic)


def _now_card(topic: str, fit: str | None = None) -> Response:
    """The picture for a shared board, refreshed every two minutes. ``?fit=post``: 16:9."""
    from .share_card import for_post, render_board
    board = _now(topic)
    hit = _now_cards.get(topic)
    if hit is None or hit[0] is not board:
        hit = _now_cards[topic] = (board, render_board(board))
    data = for_post(hit[1]) if fit == "post" else hit[1]
    return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})


def _now_page(topic: str, request: Request) -> Response:
    from .seo_pages import now_page
    return Response(now_page(_now(topic), _site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=60"})


def _add_now_routes(topic: str) -> None:
    from .uk_now import TOPICS

    def page(request: Request) -> Response:
        return _now_page(topic, request)

    def card(fit: str | None = None) -> Response:
        return _now_card(topic, fit)
    path = TOPICS[topic]["path"]
    app.add_api_route(path, page, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{path}/card.png", card, methods=["GET"], include_in_schema=False)


for _topic in _NOW_TOPICS:
    _add_now_routes(_topic)


# One area of engineering works in detail: a page, a card and a post written
# to reply to an official notice with what it leaves out.
_area_boards: dict[tuple[str, str], tuple[object, dict]] = {}


def _works_area(topic: str, key: str) -> dict:

    from .engineering_works import area_board
    national = _now(topic)
    hit = _area_boards.get((topic, key))
    if hit is None or hit[0] is not national:
        areas = national.get("areas") or []
        # Areas are worked out afresh each day: a link already posted finds
        # the area its station is in now.
        area = next((a for a in areas if a["key"] == key), None) or next(
            (a for a in areas if any(s["crs"].lower() == key for s in a["stations"])), None)
        if area is None:
            raise HTTPException(status_code=404, detail="No engineering works there on these days")
        days = [date.fromisoformat(d) for d in national["days"]]
        stops = {s["crs"]: rail_replacement.at(s["crs"]) for s in area["stations"][:12]}
        board = area_board(area, national["clock"], days, topic=topic, path=national["path"], stops=stops)
        paths = {row["crs"]: row["path"] for row in _stations()}
        for row in board["list"]:
            row["href"] = paths.get(row["label"])
        hit = _area_boards[(topic, key)] = (national, board)
    return hit[1]


def _add_works_area_routes(topic: str) -> None:
    from .uk_now import TOPICS
    path = TOPICS[topic]["path"]

    def page(key: str, request: Request) -> Response:
        from .seo_pages import now_page
        try:
            board = _works_area(topic, key.lower())
        except HTTPException:
            return RedirectResponse(path, status_code=302)     # the works are over: every area today
        return Response(now_page(board, _site_origin(request)), media_type="text/html",
                        headers={"Cache-Control": "public, max-age=60"})

    def card(key: str, fit: str | None = None) -> Response:
        from .share_card import for_post, render_board
        board = _works_area(topic, key.lower())
        hit = _now_cards.get(f"{topic}:{key}")
        if hit is None or hit[0] is not board:
            hit = _now_cards[f"{topic}:{key}"] = (board, render_board(board))
        return Response(for_post(hit[1]) if fit == "post" else hit[1], media_type="image/png",
                        headers={"Cache-Control": "public, max-age=60"})
    app.add_api_route(path + "/{key}", page, methods=["GET"], include_in_schema=False)
    app.add_api_route(path + "/{key}/card.png", card, methods=["GET"], include_in_schema=False)


for _topic in ("engineering", "weekend"):
    _add_works_area_routes(_topic)


def _works_cards(topic: str, *, limit: int | None = None, q: str = "") -> list[dict]:
    """The national engineering card, then a reply card for each area (those
    with a station matching ``q``, when given), biggest first."""
    when = "today" if topic == "engineering" else "this weekend"
    national = _now(topic)
    found = []
    if not q:
        found.append({"title": f"Rail engineering {when}", "path": national["path"], "post": national["post"], "section": topic})
    wanted = " ".join(q.lower().split())
    areas = [a for a in national.get("areas") or []
             if not wanted or any(wanted == s["crs"].lower() or wanted in s["name"].lower() for s in a["stations"])]
    for area in areas[:limit] if limit else areas:
        try:
            board = _works_area(topic, area["key"])
        except HTTPException:
            continue
        found.append({"title": f"Reply: {area['name']} ({when})", "path": board["path"], "post": board["post"],
                      "more": board.get("more") or "", "section": topic})
    return found


# --- Did you know? -----------------------------------------------------------
_dyk_cache: tuple[float, list] = (-1e9, [])
_dyk_stations: tuple[str, list] = ("", [])


def _did_you_know() -> list[dict]:
    """Every 'did you know' fact: station ones once a day, live ones each minute."""
    global _dyk_cache, _dyk_stations
    from zoneinfo import ZoneInfo

    from . import did_you_know, seo_pages
    if time.monotonic() - _dyk_cache[0] <= 60:
        return _dyk_cache[1]
    today = datetime.now(ZoneInfo("Europe/London")).date()
    if _dyk_stations[0] != today.isoformat():
        seo_pages.station_usage("")                    # loads the bundled figures
        _dyk_stations = (today.isoformat(), did_you_know.station_facts(seo_pages._USAGE or {}, today))
    names = {row["crs"]: row["name"] for row in _stations()}
    best: dict[frozenset, tuple] = {}
    for a, b, n in popular_routes.pairs():           # each way round is listed: keep the busier
        if a in names and b in names and n > best.get(frozenset((a, b)), (0,))[0]:
            best[frozenset((a, b))] = (n, a, b)
    pairs = sorted(best.values(), reverse=True)
    routes = [{"a": names[a], "b": names[b], "trains": n} for n, a, b in pairs[:4]]
    facts = []
    for build in (lambda: did_you_know.live_facts(sky=_sky_now(), rail=_rail_now(), routes=routes,
                                                   steam=_now("steam"), engineering=_now("engineering"),
                                                   longest=popular_routes.longest()),):
        try:
            facts.extend(build())
        except Exception:
            pass
    facts = _dyk_stations[1] + facts
    _dyk_cache = (time.monotonic(), facts)
    return facts


def _dyk(key: str) -> dict:
    fact = next((f for f in _did_you_know() if f["key"] == key), None)
    if fact is None:
        raise HTTPException(status_code=404, detail="No such fact right now")
    return fact


@app.get("/api/did-you-know")
def did_you_know_api(request: Request):
    _enforce_public_budget(request, lookup_request_budget)
    return [{k: f[k] for k in ("key", "big", "big_label", "post", "path", "source")} for f in _did_you_know()]


@app.get("/did-you-know", include_in_schema=False)
def did_you_know_index(request: Request):
    from .seo_pages import now_page
    facts = _did_you_know()
    board = {"topic": "didyouknow", "clock": "", "rows": [], "path": "/did-you-know",
             "lede": f"{len(facts)} true facts from the data behind the live map, some changing by the minute.",
             "list": [{"label": f["big"], "headline": f["heading"].removeprefix("Did you know? "), "detail": f["source"],
                       "tone": "good", "href": f["path"]} for f in facts]}
    return Response(now_page(board, _site_origin(request), image=False), media_type="text/html",
                    headers={"Cache-Control": "public, max-age=60"})


@app.get("/did-you-know/{key}", include_in_schema=False)
def did_you_know_page(key: str, request: Request):
    from .seo_pages import now_page
    try:
        fact = _dyk(key)
    except HTTPException:
        return RedirectResponse("/did-you-know", status_code=302)
    return Response(now_page(fact, _site_origin(request)), media_type="text/html", headers={"Cache-Control": "public, max-age=60"})


@app.get("/did-you-know/{key}/card.png", include_in_schema=False)
def did_you_know_card(key: str, fit: str | None = None):
    from .share_card import for_post, render_board
    fact = _dyk(key)
    hit = _now_cards.get(f"dyk:{key}")
    if hit is None or hit[0] is not fact:
        hit = _now_cards[f"dyk:{key}"] = (fact, render_board(fact))
    return Response(for_post(hit[1]) if fit == "post" else hit[1], media_type="image/png",
                    headers={"Cache-Control": "public, max-age=60"})


@app.get("/cards/engineering", include_in_schema=False)
def engineering_cards_page(request: Request, q: str = "", when: str = "today"):
    """Reply cards for engineering works at one station, or every area: for
    answering an official notice."""
    from html import escape

    from .seo_pages import cards_page
    topic = "weekend" if when == "weekend" else "engineering"
    q = q.strip()[:60]
    cards = _works_cards(topic, q=q)
    label = "today" if topic == "engineering" else "this weekend"
    if q:
        heading = f"Engineering works at {q} {label}" if cards else f"No engineering works at {q} {label}"
    else:
        heading = f"Every engineering works card {label}"
    extra = ""
    if q and not cards:
        names = sorted({a["name"] for a in _now(topic).get("areas") or []})
        extra = ("<p>No replacement buses are booked at a station by that name. Areas with works "
                 f"{label}:</p><ul>" + "".join(f"<li>{escape(n)}</li>" for n in names[:60]) + "</ul>")
    return Response(cards_page(cards, _site_origin(request), heading=heading, q=q, when="weekend" if topic == "weekend" else "today",
                               lede="A reply card for each area of works, with its post and a follow-up written.", extra=extra),
                    media_type="text/html", headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.get("/cards", include_in_schema=False)
def share_cards_page(request: Request):
    """Every live share card, its post written: for whoever runs the social accounts."""
    from .seo_pages import cards_page
    rail, sky = _rail_now(), _sky_now()
    cards = [
        {"title": "The UK right now", "path": "/uk-now", "post": _now("uk")["post"]},
        {"title": "UK rail right now", "path": "/rail-now", "post": rail.get("post") or ""},
        {"title": "UK sky right now", "path": "/sky-now", "post": sky.get("post") or ""},
        {"title": "UK roads right now", "path": "/roads-now", "post": _now("roads")["post"]},
        {"title": "UK floods right now", "path": "/floods-now", "post": _now("floods")["post"]},
        {"title": "UK weather right now", "path": "/weather-now", "post": _now("weather")["post"]},
        {"title": "Steam and specials today", "path": "/steam-today", "post": _now("steam")["post"]},
    ]
    cards.extend({"title": f["heading"], "path": f["path"], "post": f["post"], "section": "didyouknow"} for f in _did_you_know())
    for topic in ("engineering", "weekend"):
        cards.extend(_works_cards(topic, limit=8))
    return Response(cards_page(cards, _site_origin(request)), media_type="text/html",
                    headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.get("/api/rail/locate")
def locate_rail_service(request: Request, train_uid: str | None = None, headcode: str | None = None, service_date: str | None = None):
    """Locate a station-board service even when its layer is not streamed."""
    _enforce_public_budget(request, lookup_request_budget)
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Rail intelligence is not ready")
    item = smart_places.locate_live_train(headcode, train_uid, service_date)
    return {
        "live": item is not None,
        "activity": item.model_dump(mode="json", exclude_none=True) if item is not None else None,
        "message": "Live train position found." if item is not None else "No live train position is currently published for this service.",
    }


@app.get("/api/activity/{activity_id:path}/bus")
def activity_bus(request: Request, activity_id: str, limit: int = 30):
    _enforce_public_budget(request, lookup_request_budget)
    # A clicked live bus must always be able to show its official route and
    # next stops. Charging for this core context made every free-user request
    # fail with 402 and the browser misleadingly reported the route unavailable.
    item = state.get(activity_id)
    if not item or item.type != "bus":
        raise HTTPException(status_code=404, detail="Bus activity not found")
    if smart_places is None:
        raise HTTPException(status_code=503, detail="Bus intelligence is not ready")
    started = time.perf_counter()
    if not item.route and bods_collector is not None:
        # The feed sent this bus with no route (so no stops): its area is
        # asked of SIRI-VM now, not when its turn comes round.
        try:
            item = bods_collector.fill_for(item)
        except Exception:
            pass
    detail = smart_places.bus_vehicle_journey(item, limit=max(3, min(int(limit), 30)))
    journey_ms = round((time.perf_counter() - started) * 1000)
    if isinstance(detail, dict) and detail.get("operator") and history_store is not None:
        # The timetable names the operator behind a live bus's code (ARMD ->
        # "Arriva Midlands"): remember it for the fleet pages.
        try:
            history_store.learn_operator_name(item.operator, detail["operator"])
        except Exception:
            pass
    if isinstance(detail, dict):
        detail["fleet_path"] = _fleet_vehicle_path(item.operator, item.vehicle_ref)
        ends = detail.get("ends") if isinstance(detail.get("ends"), dict) else None
        if ends:
            # Both ends with their towns: "Lutterworth Bus Station → St Margaret's Bus Station, Leicester".
            from .bus_timetable import generic_stop_name
            first, last = dict(ends.get("first") or {}), dict(ends.get("last") or {})
            # The timetable says only "Coach Station": the live feed's
            # "Stansted Airport Coach Station Bays 20 - 22" is the better name.
            for end, live in ((first, item.origin), (last, item.destination)):
                if end.get("name") and live and generic_stop_name(end["name"]) and not generic_stop_name(live):
                    end["name"], end["lat"], end["town"] = re.sub(r"(?i)\s+(?:bays?|stands?|stops?)\s+[\w\s,&-]*$", "", str(live)).strip(), None, None
            detail["origin"] = activity_search.stop_label(first) or detail.get("origin")
            detail["final_stop"] = activity_search.stop_label(last) or detail.get("final_stop")
        # Where the time went (diagnostics; the page ignores it).
        detail["took_ms"] = {"journey": journey_ms, "total": round((time.perf_counter() - started) * 1000)}
    return {"activity": activity_id, "detail": detail}


# Route lines for live buses, so the map can move each bus along its road
# instead of in straight lines between reports. Matching a bus to its trip is
# the same work as opening its panel, so it is cached per bus for 15 minutes,
# thinned to 150 points, and limited per request.
_bus_shape_cache: dict[str, tuple[float, list]] = {}
BUS_SHAPE_TTL_S = 900
BUS_SHAPE_CACHE_MAX = 1500


@app.get("/api/buses/shapes")
def bus_shapes(ids: str = ""):
    from .bus_timetable import _thin_shape
    wanted = [item for item in dict.fromkeys(str(ids or "").split(",")) if item][:30]
    shapes: dict[str, list] = {}
    fresh = 0
    now = time.monotonic()
    service = getattr(smart_places, "bus_timetables", None) if smart_places is not None else None
    for activity_id in wanted:
        item = state.get(activity_id)
        if item is None or item.type != "bus":
            continue
        key = f"{activity_id}|{item.route or ''}|{item.destination or ''}|{item.journey_ref or ''}"
        cached = _bus_shape_cache.get(key)
        # A bus with no line yet (its region's timetable still indexing, say)
        # is asked about again after a minute, not after 15.
        if cached and now - cached[0] < (BUS_SHAPE_TTL_S if cached[1] else 60):
            if cached[1]:
                shapes[activity_id] = cached[1]
            continue
        if service is None or fresh >= 8:
            continue
        fresh += 1
        try:
            detail = service.journey_for_vehicle(item, limit=3) or {}
            line = _thin_shape([[float(p[0]), float(p[1])] for p in (detail.get("shape") or [])], 150)
        except Exception:
            line = []
        if len(_bus_shape_cache) >= BUS_SHAPE_CACHE_MAX:
            for old in sorted(_bus_shape_cache, key=lambda k: _bus_shape_cache[k][0])[:BUS_SHAPE_CACHE_MAX // 4]:
                _bus_shape_cache.pop(old, None)
        _bus_shape_cache[key] = (now, line if len(line) >= 2 else [])
        if len(line) >= 2:
            shapes[activity_id] = line
    return JSONResponse({"shapes": shapes}, headers={"Cache-Control": "no-store"})


def _saved_train_status(train_id: str) -> dict:
    vehicle = state.get(train_id)
    if vehicle is None or getattr(vehicle, "type", None) != "train":
        return {"found": False, "id": train_id}
    note = state.rail_notes.get(vehicle.train_uid, vehicle.service_date)
    formation = None
    if darwin_collector is not None:
        from .train_formation import describe
        coaches = darwin_collector.formation_for(vehicle.train_uid, vehicle.service_date)
        formation = describe(vehicle, coaches)
    return saved_train_status(vehicle, note, formation)


@app.get("/api/trains/near")
def trains_near(request: Request, lat: float, lon: float, km: float = 5.0):
    """Trains within ``km`` of a point, nearest first, at their moving position."""
    _enforce_public_budget(request, lookup_request_budget)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid location")
    radius = max(0.5, min(float(km), 25.0))
    now = datetime.now(timezone.utc)
    rows = []
    for vehicle in _live_trains():
        position = _train_position_now(vehicle, now)
        if position is None:
            continue
        distance = _haversine_km(lat, lon, position[0], position[1])
        if distance <= radius:
            rows.append({
                "id": vehicle.id, "name": vehicle.name, "origin": vehicle.origin, "destination": vehicle.destination,
                "operator": vehicle.operator, "delay_minutes": vehicle.delay_minutes,
                "cancelled": bool(vehicle.cancelled_at), "next_location": vehicle.next_location,
                "distance_km": round(distance, 2), "lat": round(position[0], 5), "lon": round(position[1], 5),
            })
    rows.sort(key=lambda row: row["distance_km"])
    return {"radius_km": radius, "trains": rows[:12]}


@app.get("/api/buses/disruptions")
def bus_disruptions(
    request: Request,
    west: float,
    south: float,
    east: float,
    north: float,
    limit: int = 30,
):
    """Return official bus cancellations, diversions and stop closures in view.

    BODS SIRI-SX rows are incident events rather than moving bus vehicles, so
    they are not part of a browser viewport that has only the Buses layer on.
    This bounded endpoint lets Buses > Disruptions work without also enabling
    every road incident on the map.
    """
    _enforce_public_budget(request, lookup_request_budget)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise HTTPException(status_code=400, detail="Invalid map bounds")
    rows = [
        event for event in state.all_events(bbox=(west, south, east, north))
        if bool((event.details or {}).get("bus_disruption"))
    ]
    feed = next((source for source in state.sources() if source.name == "bods_sx"), None)
    return {
        "disruptions": [
            event.model_dump(mode="json", exclude_none=True)
            for event in rows[: max(1, min(int(limit), 100))]
        ],
        "count": len(rows),
        "feed": {
            "enabled": bool(feed and feed.enabled),
            "connected": bool(feed and feed.connected),
            "mode": feed.mode if feed else "off",
            "message": feed.message if feed else "Bus disruption feed is not configured",
        },
    }


AROUND_TRAIN_KM = 5.0


@app.get("/api/around")
def vehicles_around(request: Request, lat: float, lon: float):
    """Trains within 5 km and buses within 1 km of a point, for the camera view."""
    _enforce_public_budget(request, lookup_request_budget)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="Invalid location")
    now = datetime.now(timezone.utc)
    rows = []
    for vehicle in _live_trains():
        if vehicle.cancelled_at or vehicle.terminated_at:
            continue
        position = _train_position_now(vehicle, now)
        if position is None:
            continue
        distance = _haversine_km(lat, lon, position[0], position[1])
        if distance <= AROUND_TRAIN_KM:
            # Where the estimate puts it ten seconds on: the phone moves the
            # label along that line between refreshes instead of freezing it.
            try:
                ahead = _estimated_train_position(vehicle, now + timedelta(seconds=10))
            except Exception:
                ahead = None
            moving = ahead is not None and ahead != position
            head = str(vehicle.headcode or vehicle.name or "")
            rows.append({"id": vehicle.id, "type": "train", "name": vehicle.name, "headcode": vehicle.headcode,
                         "origin": vehicle.origin, "destination": vehicle.destination,
                         "operator": vehicle.operator, "delay_minutes": vehicle.delay_minutes,
                         "freight": getattr(vehicle, "cool_subtype", None) == "freight" or head[:1] in {"4", "6", "7"},
                         "v_lat": round((ahead[0] - position[0]) / 10, 7) if moving else 0.0,
                         "v_lon": round((ahead[1] - position[1]) / 10, 7) if moving else 0.0,
                         "distance_km": round(distance, 2), "lat": round(position[0], 5), "lon": round(position[1], 5)})
    span_lat, span_lon = 1.0 / 111.32, 1.0 / (111.32 * max(0.2, math.cos(math.radians(lat))))
    for vehicle in state.all(bbox=(lon - span_lon, lat - span_lat, lon + span_lon, lat + span_lat),
                             include_trains=False, include_vessels=False, max_age_minutes=5):
        if vehicle.type != "bus":
            continue
        distance = _haversine_km(lat, lon, float(vehicle.lat), float(vehicle.lon))
        if distance <= 1.0:
            rows.append({"id": vehicle.id, "type": "bus", "name": vehicle.name, "destination": vehicle.destination,
                         "operator": vehicle.operator, "delay_minutes": None,
                         "distance_km": round(distance, 2), "lat": round(float(vehicle.lat), 5), "lon": round(float(vehicle.lon), 5)})
    rows.sort(key=lambda row: row["distance_km"])
    return {"vehicles": rows[:40]}


@app.get("/api/trains/status")
def saved_trains_status(request: Request, response: Response, ids: str = ""):
    """Current state of up to twelve saved trains, wherever they are."""
    _enforce_public_budget(request, lookup_request_budget)
    response.headers["Cache-Control"] = "private, no-store"
    wanted = normalise_saved_trains(ids.split(","))
    trains = [_saved_train_status(train_id) for train_id in wanted]
    for row in trains:
        row["alerts"] = [
            {"key": alert["key"], "title": alert["title"], "body": alert["body"]}
            for alert in saved_train_alerts(row)
        ]
    return {"trains": trains}


@app.get("/api/activity/{activity_id:path}")
def activity_detail(request: Request, activity_id: str):
    """Resolve one current item independently of the caller's map viewport."""
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if item is None:
        raise HTTPException(status_code=404, detail="This live activity has ended")
    return item.model_dump(mode="json")


@app.get("/api/events/{event_id}/coverage")
def event_coverage(request: Request, event_id: str):
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get_event(event_id)
    if not item:
        raise HTTPException(status_code=404, detail="Event not found")
    return coverage_for_event(item)


@app.get("/api/events/{event_id}")
def event(event_id: str):
    item = state.get_event(event_id)
    if not item:
        raise HTTPException(status_code=404, detail="Event not found")
    return item.model_dump(mode="json")


@app.get("/api/activities")
def activities(type: str | None = None, q: str | None = None):
    _require_local_debug_route()
    items = state.all_activities()
    if type and type != "all":
        items = [x for x in items if x.type == type]
    if q:
        needle = q.lower().strip()
        items = [x for x in items if needle in " ".join(str(v) for v in x.model_dump().values() if v is not None).lower()]
    return [x.model_dump(mode="json") for x in items]


@app.get("/api/summary")
def summary():
    return state.summary()


FREE_DISCOVER_FINDS = 10


@app.get("/api/cool")
def cool_activities(request: Request, limit: int = 20, category: str | None = None):
    """Small national Cool priority feed, independent of the current map viewport."""
    allowed_categories = {"air", "rail", "sea", "rescue"}
    wanted = (category or "").strip().lower() or None
    if wanted and wanted not in allowed_categories:
        raise HTTPException(status_code=400, detail="Unknown Cool category")
    context = _billing_context(request)
    # Everything while Radar+ cannot be bought; once it can, free gets a
    # good taste (10) and Radar+ the full list.
    full = billing_service is None or context.has("cool_full")
    maximum = 50 if full else FREE_DISCOVER_FINDS
    available = state.cool_candidates(limit=50, category=wanted)
    requested = max(1, min(limit, maximum))
    if full or wanted:
        rows = available[:requested]
    else:
        # A straight score sort made the free preview look aircraft-only.
        # Prefer one example from each visible Discover category, then fill
        # unused slots by score. This changes presentation, not entitlement.
        rows = []
        for category_name in ("air", "rail", "rescue"):
            match = next(
                (row for row in available if str(row.cool_category or "").lower() == category_name),
                None,
            )
            if match is not None and match not in rows:
                rows.append(match)
            if len(rows) >= requested:
                break
        rows.extend(row for row in available if row not in rows)
        rows = rows[:requested]
    available_counts = {
        name: sum(1 for row in available if str(row.cool_category or "").lower() == name)
        for name in ("air", "rail", "rescue")
    }
    return {
        "activities": [row.model_dump(mode="json") for row in rows],
        "count": len(rows),
        "available_count": len(available),
        "available_counts": available_counts,
        "full_access": full,
        "limit": maximum,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/today")
def today_on_radar(request: Request, since: datetime | None = None, lat: float | None = None, lon: float | None = None):
    """A small, public editorial summary built only from current verified state."""
    _enforce_public_budget(request, lookup_request_budget)
    if lat is not None and lon is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        lat = lon = None
    return build_today_payload(state.all_activities(), since=since, lat=lat, lon=lon)


@app.get("/api/share/{activity_id:path}")
def shared_activity(activity_id: str, request: Request):
    """Facts for a stable share page; precise coordinates are never returned."""
    _enforce_public_budget(request, lookup_request_budget)
    item = state.get(activity_id)
    if item is None:
        raise HTTPException(status_code=404, detail="This live activity is no longer available")
    payload = _share_payload_for(item)
    payload["share_url"] = str(request.base_url).rstrip("/") + "/live/" + quote(activity_id, safe="")
    payload["open_url"] = "/?open=" + quote(activity_id, safe="")
    return payload


@app.get("/api/discoveries/catalogue")
def discovery_catalogue():
    """Return the stable, server-owned map discovery catalogue."""
    return catalogue_payload()


@app.get("/api/discoveries/missions")
def discovery_missions():
    """Return stateless weekly map missions; progress remains in the browser."""
    return missions_payload()


@app.post("/api/discoveries/claim")
def discovery_claim(payload: DiscoveryClaimIn):
    try:
        discovery = claim_activity(state.get(payload.activity_id))
    except DiscoveryClaimError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return {"ok": True, "discovery": discovery}


@app.get("/api/feed-status")
def feed_status():
    return [_source_payload(s) for s in state.sources()]


@app.get("/api/readiness")
def readiness():
    return _readiness_payload()


@app.get("/api/product/plans")
def plans():
    return product_plans(
        payments_enabled=bool(billing_service),
        price_display=settings.radar_plus_price_display,
    )


@app.post("/api/product/event")
def product_event(payload: ProductEventIn):
    accepted = product_analytics.record(payload.session_id, payload.event_name, payload.feature)
    if not accepted:
        raise HTTPException(status_code=400, detail="Unsupported product event")
    return {"ok": True}


@app.get("/api/product/summary")
def product_summary():
    _require_local_debug_route()
    return product_analytics.summary()


@app.get("/api/unmapped")
def unmapped():
    _require_local_debug_route()
    return state.unmapped()


# Fields the map never reads: left out of every streamed row.
STREAM_EXCLUDED_FIELDS = {"delay_history"}
# Read only in an open aircraft's panel and its share card. A plane nobody
# has open gets them when it first appears, then only its map fields as it
# moves; the open one gets everything. They were ~40% of the stream.
PANEL_ONLY_FIELDS = frozenset({
    "indicated_airspeed_kt", "true_airspeed_kt", "mach", "selected_altitude_ft", "selected_heading",
    "wind_direction", "wind_speed_kt", "outside_air_temp_c", "roll_deg", "navigation_modes",
})
# Running counts in a source's message ("1,056 messages") tick constantly too.
_COUNTS = re.compile(r"\d[\d,.]*")
SOURCE_CLOCK_FIELDS = {"last_message_at", "age_seconds", "messages_seen", "movements_mapped", "movements_unmapped"}
# Since start-up: how much the live map has sent, and how many browsers
# offered compression (sizes here are before any compression).
_stream_stats = {"connections": 0, "compression_offered": 0, "messages": 0, "bytes": 0}


_viewer_shared: dict[str, tuple[object, float, object]] = {}


def _for_every_viewer(name: str, seconds: float, build):
    """An answer that is the same for every open map, worked out once for all
    of them: walking 24,000 vehicles for its totals took each viewer 25 ms of
    every second, on the one thread that serves everybody."""
    made_from, made_at, answer = _viewer_shared.get(name, (None, 0.0, None))
    if made_from is not state or time.monotonic() - made_at > seconds:
        answer = build()
        _viewer_shared[name] = (state, time.monotonic(), answer)
    return answer


def _stream_sources() -> tuple[list[dict], list[dict]]:
    """The feeds' status, and what of it a viewer sees change (each one's
    last-message time and age change every second)."""
    rows = [_source_payload(s) for s in state.sources()]
    return rows, [{k: (_COUNTS.sub("#", v) if k == "message" and isinstance(v, str) else v)
                   for k, v in row.items() if k not in SOURCE_CLOCK_FIELDS} for row in rows]


def _row_mark(row) -> tuple:
    """Equal for two copies of a live row that would be sent as the same JSON."""
    if row.kind == "event":
        return (row,)          # state.events_on_map gives the same object until it changes, compared first by identity
    return (row._state_write, row.last_updated, row.lat, row.lon, row.tracking_count, row.cool_candidate, row.position_label)


@app.websocket("/ws")
async def websocket_updates(websocket: WebSocket):
    if not same_origin_websocket(websocket.headers.get("origin"), websocket.headers.get("host")):
        await websocket.close(code=1008, reason="WebSocket origin is not allowed")
        return
    await websocket.accept()
    _stream_stats["connections"] += 1
    if "permessage-deflate" in (websocket.headers.get("sec-websocket-extensions") or "").lower():
        _stream_stats["compression_offered"] += 1
    if not settings.public_deployment and not billing_configuration.enabled:
        websocket_access = AccessContext(
            token_valid=True, customer_id="local-development", plan="plus",
            subscription_status="active", features=PLUS_FEATURES,
        )
    elif _preview_context(websocket.cookies.get(PREVIEW_COOKIE)).plus:
        websocket_access = _preview_context(websocket.cookies.get(PREVIEW_COOKIE))
    elif billing_store is not None:
        websocket_access = billing_store.access_context(websocket.cookies.get(ACCESS_COOKIE))
    else:
        websocket_access = AccessContext()
    # Start with a broad Britain viewport. Buses are intentionally hidden at
    # national zoom to avoid shipping tens of thousands of GPS points every
    # second. The browser sends its real viewport/zoom immediately after open.
    viewport: dict[str, object] = {
        "bbox": (-8.7, 49.5, 2.1, 59.2),
        "zoom": 6.0,
        # Empty means the default Useful map is intentionally clear. ``None``
        # means Cool mode needs the complete candidate pool for classification.
        "types": set(),
    }
    viewport_revision = 0
    viewport_changed = asyncio.Event()
    # A browser that says it can merge field patches gets only what changed
    # on things it already has; an older page keeps whole records.
    client_patches = False

    watched_id: str | None = None

    async def set_watching(new_id: str | None) -> None:
        nonlocal watched_id
        new_id = (new_id or "").strip() or None
        # Everyone with a panel open counts towards "N people watching": a
        # count grants nothing, and counting only Radar+ visitors undercounted.
        if new_id == watched_id:
            return
        async with viewer_lock:
            if watched_id:
                viewer_counts[watched_id] = max(0, viewer_counts.get(watched_id, 1) - 1)
                state.set_tracking_count(watched_id, viewer_counts[watched_id])
                if viewer_counts[watched_id] == 0:
                    viewer_counts.pop(watched_id, None)
            watched_id = new_id
            if watched_id and state.get(watched_id):
                viewer_counts[watched_id] = viewer_counts.get(watched_id, 0) + 1
                state.set_tracking_count(watched_id, viewer_counts[watched_id])

    async def receive_client() -> None:
        nonlocal viewport_revision, client_patches
        try:
            while True:
                message = await websocket.receive_json()
                action = message.get("action")
                if action == "watching":
                    await set_watching(str(message.get("activity_id") or "") or None)
                    # Send the opened panel its detail now, not on the next move.
                    viewport_changed.set()
                    continue
                if action != "viewport":
                    continue
                if message.get("patches") is True:
                    client_patches = True
                raw = message.get("bbox")
                try:
                    if isinstance(raw, list) and len(raw) == 4:
                        west, south, east, north = [float(x) for x in raw]
                        if -180 <= west <= east <= 180 and -90 <= south <= north <= 90:
                            viewport["bbox"] = (west, south, east, north)
                    viewport["zoom"] = float(message.get("zoom", viewport["zoom"]))
                    if "types" in message:
                        requested_types = message.get("types")
                        allowed_types = {
                            "train", "bus", "vessel", "sar", "aircraft", "rescue",
                            "road", "roadfeature", "incident", "weather", "flood", "earthquake",
                            "river", "tide", "wave", "grid", "airquality", "bike",
                            "space", "satellite", "outage", "gritter", "camera", "other",
                        }
                        if requested_types is None:
                            viewport["types"] = None
                        elif isinstance(requested_types, list):
                            viewport["types"] = {
                                str(item) for item in requested_types
                                if str(item) in allowed_types
                            }
                    viewport_revision += 1
                    viewport_changed.set()
                except (TypeError, ValueError):
                    pass
        except (WebSocketDisconnect, RuntimeError):
            return

    receiver = asyncio.create_task(receive_client())
    # The browser sends its real viewport as soon as the socket opens. Waiting
    # briefly avoids sending a redundant national snapshot immediately before
    # the useful local one; that removes hundreds of kilobytes from cold start.
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(viewport_changed.wait(), timeout=0.35)
    viewport_changed.clear()

    async def wait_for_refresh() -> None:
        """Keep the normal cadence, but send a newly requested viewport now."""
        base_cadence = max(0.5, settings.websocket_refresh_seconds)
        # Deliver fresh TRUST reports promptly to everyone. Radar+ halves the
        # delivery interval, while the underlying reporting-point data remains
        # source-faithful rather than being visually interpolated as GPS.
        cadence = max(0.5, base_cadence / 2) if websocket_access.has("fast_updates") else base_cadence
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(
                viewport_changed.wait(),
                timeout=cadence,
            )
        viewport_changed.clear()
    last_state_revision = -1
    last_viewport_revision = -1
    last_activity_signature = None
    last_activity_payload: dict[str, dict] = {}
    last_send_at = 0.0
    last_sources = None
    last_sources_at = 0.0
    streamed_train_ids: set[str] = set()
    dumped: dict[str, tuple[tuple, dict]] = {}
    last_stream_meta: dict | None = None
    last_stream_meta_at = 0.0
    last_watched_id: str | None = None
    try:
        while True:
            current_state_revision = state.revision
            current_viewport_revision = viewport_revision
            if (
                current_state_revision == last_state_revision
                and current_viewport_revision == last_viewport_revision
                and watched_id == last_watched_id
                and time.monotonic() - last_send_at < 10.0
            ):
                await wait_for_refresh()
                continue
            zoom = float(viewport["zoom"])
            requested_types = viewport.get("types")
            all_types = requested_types is None
            visible_types = set() if all_types else set(requested_types or set())
            include_trains = all_types or "train" in visible_types
            include_buses = (all_types or "bus" in visible_types) and zoom >= settings.bus_min_map_zoom
            if include_buses:
                # Buses drawn (on, and zoomed in enough): the feed at full rate,
                # and route look-ups for this part of the map first.
                _bus_interest.note("map", viewport.get("bbox"))
            include_vessels = (all_types or bool({"vessel", "sar"} & visible_types)) and zoom >= settings.maritime_min_map_zoom
            # At regional zooms clusters communicate density better than
            # thousands of individual records. Raise the caps as the user
            # zooms in so local detail remains complete while the broad map
            # stays responsive on ordinary laptops and phones.
            train_limit = min(
                settings.train_max_stream,
                250 if zoom < 7 else 800 if zoom < 9 else 1400 if zoom < 10 else settings.train_max_stream,
            )
            bus_limit = min(
                settings.bus_max_stream,
                900 if zoom < 9 else 1600 if zoom < 10 else settings.bus_max_stream,
            )
            vessel_limit = min(
                settings.maritime_max_stream,
                450 if zoom < 7 else 600 if zoom < 9 else 1000 if zoom < 10 else settings.maritime_max_stream,
            )
            west, south, east, north = viewport["bbox"]
            # A train can be visually interpolated ahead of its last confirmed
            # reporting point. Keep a modest off-screen rail buffer so crossing
            # a viewport edge or panning a few pixels cannot remove/recreate it.
            lon_pad = max(0.01, abs(east - west) * 0.2)
            lat_pad = max(0.01, abs(north - south) * 0.2)
            train_bbox = (west - lon_pad, south - lat_pad, east + lon_pad, north + lat_pad)
            selection = dict(
                bbox=viewport["bbox"],
                train_bbox=train_bbox,
                include_trains=include_trains,
                train_limit=train_limit,
                cool_trains_only=zoom < settings.train_min_map_zoom,
                include_buses=include_buses,
                bus_limit=bus_limit,
                include_vessels=include_vessels,
                vessel_limit=vessel_limit,
                train_priority_ids=streamed_train_ids | ({watched_id} if watched_id else set()),
            )
            try:
                streamed_vehicles = state.all(**selection)
            except Exception as error:  # noqa: BLE001 - reported; keep the other layers
                _note_stream_error(error)
                streamed_vehicles = state.all(**{**selection, "include_trains": False})
            if not all_types:
                streamed_vehicles = [row for row in streamed_vehicles if row.type in visible_types]
            dense_event_types: set[str] = set()
            if zoom < 10:
                dense_event_types.add("bike")
            if zoom < 8:
                dense_event_types.update({"tide", "river", "wave", "airquality"})
            streamed_events = state.events_on_map(viewport["bbox"], dense_event_types)
            if not all_types:
                streamed_events = [row for row in streamed_events if row.type in visible_types]
            streamed = [*streamed_vehicles, *streamed_events]
            if all_types and not websocket_access.has("cool_full"):
                # ``types: null`` is the Discover request. Free visitors get the
                # same number of finds as the Discover list; the browser cannot
                # bypass the Radar+ limit by reading the websocket directly.
                streamed = one_per_train(sorted(
                    (row for row in streamed if row.cool_candidate),
                    key=lambda row: (row.cool_score or 0, row.last_updated),
                    reverse=True,
                ))[:FREE_DISCOVER_FINDS]
                allowed_ids = {row.id for row in streamed}
                streamed_vehicles = [row for row in streamed_vehicles if row.id in allowed_ids]
                streamed_events = [row for row in streamed_events if row.id in allowed_ids]
            activity_signature = tuple(
                (
                    item.id,
                    item.last_updated,
                    round(item.lat, 6),
                    round(item.lon, 6),
                    item.tracking_count,
                    item.cool_candidate,
                )
                for item in streamed
            )
            now_monotonic = time.monotonic()
            if (
                current_viewport_revision == last_viewport_revision
                and activity_signature == last_activity_signature
                and watched_id == last_watched_id
                and now_monotonic - last_send_at < 10.0
            ):
                last_state_revision = current_state_revision
                await wait_for_refresh()
                continue
            live_counts = _for_every_viewer("counts", 2.0, lambda: state.type_counts({"train": 45, "bus": 5, "vessel": 10, "sar": 10}))
            activity_rows = []
            dumped, dumped_before = {}, dumped
            for row in streamed:
                # A row not written since this viewer's last message is the
                # same JSON: most of a map does not change from one second to the next.
                mark = _row_mark(row)
                held = dumped_before.get(row.id)
                if held is not None and held[0] == mark:
                    dumped[row.id] = held
                    activity_rows.append(held[1])
                    continue
                # One record that cannot be serialised is left out, never
                # the whole stream: a failure here used to drop the socket.
                try:
                    values = row.model_dump(mode="json", exclude_none=True, exclude=STREAM_EXCLUDED_FIELDS)
                except Exception as error:  # noqa: BLE001 - reported, never raised
                    _note_stream_error(error, row)
                    continue
                dumped[row.id] = (mark, values)
                activity_rows.append(values)
            activity_payload = {str(row["id"]): row for row in activity_rows}
            viewport_moved = current_viewport_revision != last_viewport_revision
            # A pan or a layer switched on resent everything in view, ~500 KB
            # with planes on, though the browser held most of it. A browser
            # that merges patches gets only what entered, left or changed.
            force_full_snapshot = last_viewport_revision < 0 or (viewport_moved and not client_patches)
            if force_full_snapshot:
                activity_transport = {"activities": activity_rows}
                transport_mode = "full"
            else:
                upsert, patch = [], []
                sent_payload = dict(activity_payload)
                for key, row in activity_payload.items():
                    old = last_activity_payload.get(key)
                    if old is row or old == row:
                        continue
                    if old is None or not client_patches:
                        upsert.append(row)
                        continue
                    # A train that moved changes its position, time and a few
                    # words; resending all ~60 fields was ~3 KB a move.
                    detail = key == watched_id
                    change = {k: v for k, v in row.items()
                              if old.get(k) != v and (detail or k not in PANEL_ONLY_FIELDS)}
                    gone = [k for k in old if k not in row and (detail or k not in PANEL_ONLY_FIELDS)]
                    if not change and not gone:
                        # Only panel detail changed: nothing on the map moves.
                        sent_payload[key] = old
                        continue
                    if not detail:
                        # What this browser now holds: the new map fields, and
                        # the detail as last sent, so opening the panel sends
                        # whatever has changed since.
                        held = {**old, **change}
                        for k in gone:
                            held.pop(k, None)
                        sent_payload[key] = held
                    if gone:
                        change["$unset"] = gone
                    change["id"] = row["id"]
                    patch.append(change)
                removed = [key for key in last_activity_payload if key not in activity_payload]
                delta = {"upsert": upsert, "remove": removed}
                if patch:
                    delta["patch"] = patch
                if viewport_moved:
                    # Out of view or switched off: gone now, not held as a
                    # feed gap the way a train dropping out of the feed is.
                    delta["viewport"] = True
                activity_transport = {"activity_delta": delta}
                transport_mode = "delta"
            # The summary and source list change far less often than
            # vehicles move: sent only when they change (they were 12 KB of
            # every message, every second), and the browser keeps the last.
            sources_payload, sources_signature = _for_every_viewer("sources", 0.4, _stream_sources)
            payload = {
                **activity_transport,
                # Rail estimates are timed on the server clock. The browser
                # uses this to correct for a fast/slow device clock, which
                # otherwise makes every train start late, run ahead or jump.
                "server_time_ms": int(time.time() * 1000),
            }
            stream_meta = {
                    "train_min_zoom": settings.train_min_map_zoom,
                    "trains_in_memory": live_counts.get("train", 0),
                    "trains_streamed": sum(v.type == "train" for v in streamed_vehicles),
                    "train_limit": train_limit,
                    "environment_detail_min_zoom": 8,
                    "bike_min_zoom": 10,
                    "bus_min_zoom": settings.bus_min_map_zoom,
                    "buses_in_memory": live_counts.get("bus", 0),
                    "buses_streamed": sum(v.type == "bus" for v in streamed_vehicles),
                    "bus_limit": bus_limit,
                    "maritime_min_zoom": settings.maritime_min_map_zoom,
                    "vessels_in_memory": live_counts.get("vessel", 0),
                    "sar_in_memory": live_counts.get("sar", 0),
                    "vessels_streamed": sum(v.type in {"vessel", "sar"} for v in streamed_vehicles),
                    "maritime_limit": vessel_limit,
                    "road_events": sum(e.type in {"road", "incident"} for e in streamed_events),
                    "flood_events": sum(e.type == "flood" for e in streamed_events),
                    "rnli_events": sum(e.type == "rescue" for e in streamed_events),
                    "weather_events": sum(e.type == "weather" for e in streamed_events),
                    "zoom": zoom,
                    "selected_types": sorted(visible_types) if not all_types else None,
            }
            # The map's counts and limits: sent when what is on the map
            # changes, and the national totals (which tick every second) at
            # most every 30 s; 530 bytes a message before, a browser keeps the last.
            meta_signature = {k: v for k, v in stream_meta.items() if not k.endswith("_in_memory")}
            if (not client_patches or meta_signature != last_stream_meta
                    or now_monotonic - last_stream_meta_at >= 30):
                payload["stream"] = stream_meta
                last_stream_meta, last_stream_meta_at = meta_signature, now_monotonic
            if sources_signature != last_sources or now_monotonic - last_sources_at >= 30:
                payload["sources"] = sources_payload
                payload["summary"] = _for_every_viewer("summary", 5.0, state.summary)   # the map does not read it
                last_sources, last_sources_at = sources_signature, now_monotonic
            empty = (transport_mode == "delta" and not viewport_moved
                     and not any(activity_transport["activity_delta"].values())
                     and set(payload) <= {"activity_delta", "server_time_ms"} and now_monotonic - last_send_at < 10.0)
            if not empty:
                text = json.dumps(payload, separators=(",", ":"))
                _stream_stats["messages"] += 1
                _stream_stats["bytes"] += len(text)
                await websocket.send_text(text)
                last_send_at = now_monotonic
            last_state_revision = current_state_revision
            last_viewport_revision = current_viewport_revision
            last_activity_signature = activity_signature
            last_activity_payload = sent_payload if transport_mode == "delta" else activity_payload
            last_watched_id = watched_id
            streamed_train_ids = {v.id for v in streamed_vehicles if v.type == "train"}
            await wait_for_refresh()
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception as error:  # noqa: BLE001 - recorded for the health page, then the socket closes
        _note_stream_error(error)
        raise
    finally:
        await set_watching(None)
        receiver.cancel()
        with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
            await receiver
