"""The live map's stream: what each open map sees, sent as it changes."""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections import Counter
from contextlib import suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from . import bus_interest as _bus_interest
from . import main as site  # its services are set at start-up: always read as site.name (import app.main first)
from .billing import PLUS_FEATURES, AccessContext
from .config import settings
from .error_safety import same_origin_websocket
from .state import one_per_train

router = APIRouter()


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
stats = {"connections": 0, "compression_offered": 0, "messages": 0, "bytes": 0}

# The layers a browser may ask for.
LAYERS = frozenset({
    "train", "bus", "vessel", "sar", "aircraft", "rescue",
    "road", "roadfeature", "incident", "weather", "flood", "earthquake",
    "river", "tide", "wave", "grid", "airquality", "bike",
    "space", "satellite", "outage", "gritter", "camera", "other",
})
viewer_counts: dict[str, int] = {}
viewer_lock = asyncio.Lock()


_viewer_shared: dict[str, tuple[object, float, object]] = {}


def _for_every_viewer(name: str, seconds: float, build):
    """An answer that is the same for every open map, worked out once for all
    of them: walking 24,000 vehicles for its totals took each viewer 25 ms of
    every second, on the one thread that serves everybody."""
    made_from, made_at, answer = _viewer_shared.get(name, (None, 0.0, None))
    if made_from is not site.state or time.monotonic() - made_at > seconds:
        answer = build()
        _viewer_shared[name] = (site.state, time.monotonic(), answer)
    return answer


def _stream_sources() -> tuple[list[dict], list[dict]]:
    """The feeds' status, and what of it a viewer sees change (each one's
    last-message time and age change every second)."""
    rows = [site._source_payload(s) for s in site.state.sources()]
    return rows, [{k: (_COUNTS.sub("#", v) if k == "message" and isinstance(v, str) else v)
                   for k, v in row.items() if k not in SOURCE_CLOCK_FIELDS} for row in rows]


def _row_mark(row) -> tuple:
    """Equal for two copies of a live row that would be sent as the same JSON."""
    if row.kind == "event":
        return (row,)          # state.all_events gives the same object until it changes, compared first by identity
    return (row._state_write, row.last_updated, row.lat, row.lon, row.tracking_count, row.cool_candidate, row.position_label)


def _access(websocket: WebSocket) -> AccessContext:
    """What this visitor's Radar+ (if any) lets them have."""
    if not settings.public_deployment and not site.billing_configuration.enabled:
        return AccessContext(
            token_valid=True, customer_id="local-development", plan="plus",
            subscription_status="active", features=PLUS_FEATURES,
        )
    preview = site._preview_context(websocket.cookies.get(site.PREVIEW_COOKIE))
    if preview.plus:
        return preview
    if site.billing_store is not None:
        return site.billing_store.access_context(websocket.cookies.get(site.ACCESS_COOKIE))
    return AccessContext()


def _most_shown(zoom: float) -> dict[str, int]:
    """How many of each to send. At regional zooms clusters communicate density
    better than thousands of individual records: the caps rise as the user
    zooms in, so local detail remains complete while the broad map stays
    responsive on ordinary laptops and phones."""
    return {
        "train": min(settings.train_max_stream, 250 if zoom < 7 else 800 if zoom < 9 else 1400 if zoom < 10 else settings.train_max_stream),
        "bus": min(settings.bus_max_stream, 900 if zoom < 9 else 1600 if zoom < 10 else settings.bus_max_stream),
        "vessel": min(settings.maritime_max_stream, 450 if zoom < 7 else 600 if zoom < 9 else 1000 if zoom < 10 else settings.maritime_max_stream),
    }


def _in_view(viewport: dict, most: dict[str, int], keep_trains: set[str], every_find: bool) -> tuple[list, list]:
    """The vehicles and the events one map shows. ``keep_trains`` are on it already
    (or being watched): they stay while others compete for the same places."""
    zoom, wanted = float(viewport["zoom"]), viewport.get("types")
    all_types = wanted is None                       # Discover
    include_buses = (all_types or "bus" in wanted) and zoom >= settings.bus_min_map_zoom
    if include_buses:
        # Buses drawn (on, and zoomed in enough): the feed at full rate,
        # and route look-ups for this part of the map first.
        _bus_interest.note("map", viewport.get("bbox"))
    west, south, east, north = viewport["bbox"]
    # A train can be visually interpolated ahead of its last confirmed
    # reporting point. Keep a modest off-screen rail buffer so crossing
    # a viewport edge or panning a few pixels cannot remove/recreate it.
    lon_pad = max(0.01, abs(east - west) * 0.2)
    lat_pad = max(0.01, abs(north - south) * 0.2)
    selection = dict(
        bbox=viewport["bbox"],
        train_bbox=(west - lon_pad, south - lat_pad, east + lon_pad, north + lat_pad),
        include_trains=all_types or "train" in wanted,
        train_limit=most["train"],
        cool_trains_only=zoom < settings.train_min_map_zoom,
        include_buses=include_buses,
        bus_limit=most["bus"],
        include_vessels=(all_types or bool({"vessel", "sar"} & wanted)) and zoom >= settings.maritime_min_map_zoom,
        vessel_limit=most["vessel"],
        train_priority_ids=keep_trains,
    )
    try:
        vehicles = site.state.all(**selection)
    except Exception as error:  # noqa: BLE001 - reported; keep the other layers
        site._note_stream_error(error)
        vehicles = site.state.all(**{**selection, "include_trains": False})
    too_dense: set[str] = set()
    if zoom < 10:
        too_dense.add("bike")
    if zoom < 8:
        too_dense.update({"tide", "river", "wave", "airquality"})
    events = site.state.all_events(viewport["bbox"], too_dense)
    if not all_types:
        return [row for row in vehicles if row.type in wanted], [row for row in events if row.type in wanted]
    if not every_find:
        # ``types: null`` is the Discover request. Free visitors get the
        # same number of finds as the Discover list; the browser cannot
        # bypass the Radar+ limit by reading the websocket directly.
        finds = one_per_train(sorted(
            (row for row in [*vehicles, *events] if row.cool_candidate),
            key=lambda row: (row.cool_score or 0, row.last_updated),
            reverse=True,
        ))[:site.FREE_DISCOVER_FINDS]
        return [row for row in finds if row.kind != "event"], [row for row in finds if row.kind == "event"]
    return vehicles, events


def _as_json(rows: list, before: dict[str, tuple[tuple, dict]]) -> dict[str, tuple[tuple, dict]]:
    """Each row as it is sent, by id, with its mark. A row not written since this
    viewer's last message is the same JSON: most of a map does not change from
    one second to the next."""
    out = {}
    for row in rows:
        mark, held = _row_mark(row), before.get(row.id)
        if held is not None and held[0] == mark:
            out[row.id] = held
            continue
        # One record that cannot be serialised is left out, never
        # the whole stream: a failure here used to drop the socket.
        try:
            out[row.id] = (mark, row.model_dump(mode="json", exclude_none=True, exclude=STREAM_EXCLUDED_FIELDS))
        except Exception as error:  # noqa: BLE001 - reported, never raised
            site._note_stream_error(error, row)
    return out


def _map_counts(zoom: float, wanted: set[str] | None, most: dict[str, int], vehicles: list, events: list) -> dict:
    """How much is on this map, how much there is, and the limits."""
    everywhere = _for_every_viewer("counts", 2.0, lambda: site.state.type_counts({"train": 45, "bus": 5, "vessel": 10, "sar": 10}))
    here = Counter(row.type for row in vehicles)
    marks = Counter(row.type for row in events)
    return {
        "train_min_zoom": settings.train_min_map_zoom,
        "trains_in_memory": everywhere.get("train", 0),
        "trains_streamed": here["train"],
        "train_limit": most["train"],
        "environment_detail_min_zoom": 8,
        "bike_min_zoom": 10,
        "bus_min_zoom": settings.bus_min_map_zoom,
        "buses_in_memory": everywhere.get("bus", 0),
        "buses_streamed": here["bus"],
        "bus_limit": most["bus"],
        "maritime_min_zoom": settings.maritime_min_map_zoom,
        "vessels_in_memory": everywhere.get("vessel", 0),
        "sar_in_memory": everywhere.get("sar", 0),
        "vessels_streamed": here["vessel"] + here["sar"],
        "maritime_limit": most["vessel"],
        "road_events": marks["road"] + marks["incident"],
        "flood_events": marks["flood"],
        "rnli_events": marks["rescue"],
        "weather_events": marks["weather"],
        "zoom": zoom,
        "selected_types": None if wanted is None else sorted(wanted),
    }


def _changes(held: dict[str, dict], rows: dict[str, dict], watched_id: str | None, patches: bool) -> tuple[dict, dict[str, dict]]:
    """What to send a browser that holds ``held`` so that it shows ``rows``,
    and what it holds afterwards."""
    upsert, patch, after = [], [], dict(rows)
    for key, row in rows.items():
        old = held.get(key)
        if old is row or old == row:
            continue
        if old is None or not patches:
            upsert.append(row)
            continue
        # A train that moved changes its position, time and a few
        # words; resending all ~60 fields was ~3 KB a move.
        detail = key == watched_id
        change = {k: v for k, v in row.items() if old.get(k) != v and (detail or k not in PANEL_ONLY_FIELDS)}
        gone = [k for k in old if k not in row and (detail or k not in PANEL_ONLY_FIELDS)]
        if not change and not gone:
            # Only panel detail changed: nothing on the map moves.
            after[key] = old
            continue
        if not detail:
            # What this browser now holds: the new map fields, and
            # the detail as last sent, so opening the panel sends
            # whatever has changed since.
            after[key] = {**{k: v for k, v in old.items() if k not in gone}, **change}
        if gone:
            change["$unset"] = gone
        change["id"] = row["id"]
        patch.append(change)
    delta = {"upsert": upsert, "remove": [key for key in held if key not in rows]}
    if patch:
        delta["patch"] = patch
    return delta, after


@router.websocket("/ws")
async def websocket_updates(websocket: WebSocket):
    if not same_origin_websocket(websocket.headers.get("origin"), websocket.headers.get("host")):
        await websocket.close(code=1008, reason="WebSocket origin is not allowed")
        return
    await websocket.accept()
    stats["connections"] += 1
    if "permessage-deflate" in (websocket.headers.get("sec-websocket-extensions") or "").lower():
        stats["compression_offered"] += 1
    websocket_access = _access(websocket)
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
                site.state.set_tracking_count(watched_id, viewer_counts[watched_id])
                if viewer_counts[watched_id] == 0:
                    viewer_counts.pop(watched_id, None)
            watched_id = new_id
            if watched_id and site.state.get(watched_id):
                viewer_counts[watched_id] = viewer_counts.get(watched_id, 0) + 1
                site.state.set_tracking_count(watched_id, viewer_counts[watched_id])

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
                        if requested_types is None:
                            viewport["types"] = None
                        elif isinstance(requested_types, list):
                            viewport["types"] = LAYERS.intersection(map(str, requested_types))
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
            current_state_revision = site.state.revision
            current_viewport_revision = viewport_revision
            if (
                current_state_revision == last_state_revision
                and current_viewport_revision == last_viewport_revision
                and watched_id == last_watched_id
                and time.monotonic() - last_send_at < 10.0
            ):
                await wait_for_refresh()
                continue
            zoom, wanted = float(viewport["zoom"]), viewport.get("types")
            most = _most_shown(zoom)
            streamed_vehicles, streamed_events = _in_view(
                viewport, most, streamed_train_ids | ({watched_id} if watched_id else set()), websocket_access.has("cool_full"))
            streamed = [*streamed_vehicles, *streamed_events]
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
            dumped = _as_json(streamed, dumped)
            activity_payload = {key: values for key, (_, values) in dumped.items()}
            viewport_moved = current_viewport_revision != last_viewport_revision
            # A pan or a layer switched on resent everything in view, ~500 KB
            # with planes on, though the browser held most of it. A browser
            # that merges patches gets only what entered, left or changed.
            force_full_snapshot = last_viewport_revision < 0 or (viewport_moved and not client_patches)
            if force_full_snapshot:
                activity_transport = {"activities": list(activity_payload.values())}
                transport_mode = "full"
            else:
                delta, activity_payload = _changes(last_activity_payload, activity_payload, watched_id, client_patches)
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
            stream_meta = _map_counts(zoom, wanted, most, streamed_vehicles, streamed_events)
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
                payload["summary"] = _for_every_viewer("summary", 5.0, site.state.summary)   # the map does not read it
                last_sources, last_sources_at = sources_signature, now_monotonic
            empty = (transport_mode == "delta" and not viewport_moved
                     and not any(activity_transport["activity_delta"].values())
                     and set(payload) <= {"activity_delta", "server_time_ms"} and now_monotonic - last_send_at < 10.0)
            if not empty:
                text = json.dumps(payload, separators=(",", ":"))
                stats["messages"] += 1
                stats["bytes"] += len(text)
                await websocket.send_text(text)
                last_send_at = now_monotonic
            last_state_revision = current_state_revision
            last_viewport_revision = current_viewport_revision
            last_activity_signature = activity_signature
            last_activity_payload = activity_payload
            last_watched_id = watched_id
            streamed_train_ids = {v.id for v in streamed_vehicles if v.type == "train"}
            await wait_for_refresh()
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception as error:  # noqa: BLE001 - recorded for the health page, then the socket closes
        site._note_stream_error(error)
        raise
    finally:
        await set_watching(None)
        receiver.cancel()
        with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
            await receiver
