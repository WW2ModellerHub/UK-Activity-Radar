from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import chain
from threading import RLock

from .cool_classifier import apply_cool_classification
from .geo import km as _distance_km
from .running_profile import distance_fraction
from .models import Event, SourceStatus, Vehicle
from .rail_service_notes import RailServiceNotes
from .road_impact import describe as describe_road_event


TRAIN_LIVE_REPORT_MINUTES = 45
TRAIN_PROJECTION_MINUTES = 90
TRAIN_ROLLOVER_GRACE_MINUTES = 10
# How long a train restored from the warm-start snapshot may be shown before a
# live report replaces it.
# A train saved before a restart and not heard from since: live ones are
# reported again within ~3 minutes (TD replay), so one silent for 6 has
# finished its run while the server was down.
RESTORED_SNAPSHOT_MINUTES = 6
EVENTS_SHOWN_SECONDS = 5.0
# A finished service stays visible briefly so a viewer sees it arrive.
TERMINATED_VISIBLE_MINUTES = 2
# A cancelled train stays on the map, struck through, long enough to be seen.
CANCELLED_VISIBLE_MINUTES = 10
# A Train Describer headcode that never matched a timetable and has not moved
# for this long is usually stock stabled or laid over in a platform.
UNMATCHED_TD_IDLE_MINUTES = 20
# Any train with no report for this long, and no timetable leg it is still
# expected to be running, has stopped running: stock stabled in sidings or a
# depot after its service ended without a terminating report.
STABLED_IDLE_MINUTES = 20
# All four UK ADS-B regions refresh in about one minute. An aircraft silent
# for five has landed or left coverage and should not remain frozen in flight.
AIRCRAFT_VISIBLE_MINUTES = 5


def _train_finished(vehicle: Vehicle, now: datetime) -> bool:
    """True for a train that has finished running and should leave the map."""
    if vehicle.type != "train":
        return False
    finished_before = now - timedelta(minutes=TERMINATED_VISIBLE_MINUTES)
    if vehicle.terminated_at is not None and vehicle.terminated_at <= finished_before:
        return True
    if vehicle.cancelled_at is not None and vehicle.cancelled_at <= now - timedelta(minutes=CANCELLED_VISIBLE_MINUTES):
        return True
    if str(vehicle.status or "").lower().startswith("terminated") and vehicle.last_updated < finished_before:
        return True
    if (
        vehicle.source == "Network Rail TD"
        and not vehicle.schedule_id
        and vehicle.last_updated < now - timedelta(minutes=UNMATCHED_TD_IDLE_MINUTES)
    ):
        return True
    return bool(
        vehicle.last_updated < now - timedelta(minutes=STABLED_IDLE_MINUTES)
        and not _train_has_current_projection(vehicle, now)
    )


DELAY_HISTORY_LENGTH = 12


def _is_traffic_event(event) -> bool:
    return event.type in {"road", "incident"} or bool((event.details or {}).get("bus_disruption"))


def _carry_delay_history(previous: Vehicle | None, stored: Vehicle) -> None:
    """Keep a short record of lateness readings across reports.

    A new reading is added when the lateness or the reporting location
    changes, so the panel can say where a delay built up.
    """
    # A report built from scratch (TRUST) carries none; one edited in place
    # (TD) carries a copy of the previous history.
    history = list(stored.delay_history or (previous.delay_history if previous is not None else None) or [])
    delay = stored.delay_minutes
    if delay is not None:
        last = history[-1] if history else None
        tiploc = stored.rail_tiploc
        if last is None or last.get("delay") != delay or (tiploc and last.get("tiploc") != tiploc):
            history.append({"at": stored.last_updated.isoformat(), "tiploc": tiploc, "delay": int(delay)})
    stored.delay_history = history[-DELAY_HISTORY_LENGTH:] or None


def _valid_train_path(raw_path) -> list[list[float]]:
    points = []
    for raw in raw_path or []:
        try:
            lat, lon = float(raw[0]), float(raw[1])
        except (IndexError, TypeError, ValueError):
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            points.append([lat, lon])
    return points


def _train_motion_class(previous: Vehicle, stored: Vehicle, old_lat: float, old_lon: float,
                        new_lat: float, new_lon: float) -> str:
    """Explain a coordinate correction without second-guessing berth learning."""
    if "learned berth" in str(stored.position_label or "").lower():
        return "learned_berth_correction"
    old_path = _valid_train_path(previous.estimate_path)
    new_path = _valid_train_path(stored.estimate_path)
    if len(old_path) >= 2 and len(new_path) >= 2 and old_path != new_path:
        if _distance_km(old_path[-1][0], old_path[-1][1], new_path[0][0], new_path[0][1]) <= 1:
            return "connected_leg_transition"
    if len(old_path) >= 2:
        # Import locally: berth_positions has no dependency on LiveState and
        # this keeps the hot state module's ordinary import path small.
        from .berth_positions import project
        old_progress = project(old_path, old_lat, old_lon)
        new_progress = project(old_path, new_lat, new_lon)
        if (old_progress and new_progress and old_progress[1] <= 1 and new_progress[1] <= 1
                and new_progress[0] < old_progress[0] - 0.05):
            return "backwards_movement"
    return "unexplained_discontinuity"


def _inside(lat: float, lon: float, bbox: tuple[float, float, float, float] | None) -> bool:
    if not bbox:
        return True
    if lat is None or lon is None:
        return False   # never placeable: not on any screen (and must not fail the list)
    west, south, east, north = bbox
    return west <= lon <= east and south <= lat <= north


ARRIVAL_HOLD_KM = 0.2


def _crosses(path: list | None, bbox: tuple[float, float, float, float]) -> bool:
    """False when every point of the path is off the same side of the box: a
    train drawn along it cannot be inside, whatever the time."""
    if not path:
        return False
    west, south, east, north = bbox
    first = path[0]
    # Nearly every train off the screen starts beyond one side of it: check
    # that side alone.
    if first[1] < west:
        return any(point[1] >= west for point in path)
    if first[1] > east:
        return any(point[1] <= east for point in path)
    if first[0] < south:
        return any(point[0] >= south for point in path)
    if first[0] > north:
        return any(point[0] <= north for point in path)
    return True


def _estimated_train_position(vehicle: Vehicle, now: datetime) -> tuple[float, float] | None:
    """Return the browser-equivalent position for viewport continuity.

    The stored ``lat``/``lon`` remains the confirmed SMART reporting location.
    Streaming decisions must use the moving estimate, however, or a train whose
    reporting point sits outside the viewport disappears while its rendered
    route position is still on screen.
    """
    if not (
        vehicle.estimate_started_at and vehicle.estimate_due_at
        and vehicle.estimate_due_at > vehicle.estimate_started_at
    ):
        return None
    points = []
    for raw in vehicle.estimate_path or []:
        try:
            lat, lon = float(raw[0]), float(raw[1])
        except (IndexError, TypeError, ValueError):
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            points.append((lat, lon))
    # Report endpoints are not railway geometry.  Falling back to their
    # straight chord can put a train miles away from the physical track.
    if len(points) < 2:
        return None
    total_seconds = (vehicle.estimate_due_at - vehicle.estimate_started_at).total_seconds()
    fraction = distance_fraction((now - vehicle.estimate_started_at).total_seconds(), total_seconds,
                                 vehicle.estimate_accel_s, vehicle.estimate_brake_s)
    # Not past the next signal berth it has not stepped into (learned; motion-engine.js does the same).
    cap = vehicle.estimate_cap
    if cap and len(cap) >= 6 and now.timestamp() * 1000 <= cap[5] and all(
            abs(a - b) < 1e-4 for a, b in zip(cap[:4], (points[0][0], points[0][1], points[-1][0], points[-1][1]))):
        fraction = min(fraction, float(cap[4]))
    legs: list[tuple[tuple[float, float], tuple[float, float], float, float]] = []
    total_distance = 0.0
    for first, second in zip(points, points[1:]):
        length = _distance_km(first[0], first[1], second[0], second[1])
        if length <= 0:
            continue
        legs.append((first, second, length, total_distance))
        total_distance += length
    if not legs or total_distance <= 0:
        return None
    target = fraction * total_distance
    # Not at the next stop until a report says so: wait ~200 m out (motion-engine.js does the same).
    if (vehicle.estimate_brake_s or 0) > 0 and str(vehicle.rail_event_type or "") != "Arrival":
        target = min(target, max(0.0, total_distance - ARRIVAL_HOLD_KM)) if total_distance > 2 * ARRIVAL_HOLD_KM else min(target, total_distance / 2)
    first, second, length, started = next(
        (leg for leg in legs if target <= leg[3] + leg[2]),
        legs[-1],
    )
    local = max(0.0, min(1.0, (target - started) / length))
    return (
        first[0] + (second[0] - first[0]) * local,
        first[1] + (second[1] - first[1]) * local,
    )


def _train_has_current_projection(vehicle: Vehicle, now: datetime) -> bool:
    """Keep a matched service continuous through a temporary feed outage.

    A TRUST/TD timestamp remains the last *confirmed* railway report.  It must
    not, however, make a train vanish at the generic 45-minute cutoff while a
    bounded, track-shaped leg from that identified service is still current.
    The 90-minute ceiling prevents an old timetable from being presented as a
    live train indefinitely if the upstream feed stays unavailable.
    """
    if vehicle.type != "train" or not vehicle.schedule_id or not vehicle.service_date:
        return False
    if vehicle.terminated_at is not None or vehicle.cancelled_at is not None:
        return False
    if vehicle.last_updated < now - timedelta(minutes=TRAIN_PROJECTION_MINUTES):
        return False
    if not (
        vehicle.estimate_started_at
        and vehicle.estimate_due_at
        and vehicle.estimate_due_at > vehicle.estimate_started_at
        and vehicle.estimate_due_at >= now - timedelta(minutes=TRAIN_ROLLOVER_GRACE_MINUTES)
    ):
        return False
    return _estimated_train_position(vehicle, now) is not None


def one_per_train(rows: list) -> list:
    """One entry per unusual train, keeping order.

    The same train can be reported by the main train-position feed and by
    several signalling areas at once (3Q56 three times). Unusual headcodes
    (test, light engine, charter) are not reused by two trains at the same
    moment, so for Discover the freshest report wins, preferring the main
    feed's record.
    """
    best: dict[str, object] = {}
    for row in rows:
        code = str(getattr(row, "headcode", None) or "").strip().upper() if getattr(row, "type", None) == "train" else ""
        if not code:
            continue
        key = f"{getattr(row, 'cool_subtype', '')}|{code}"
        kept = best.get(key)
        rank = (str(getattr(row, "id", "")).startswith("nr:"), getattr(row, "last_updated", None))
        if kept is None or rank > (str(getattr(kept, "id", "")).startswith("nr:"), getattr(kept, "last_updated", None)):
            best[key] = row
    keep_ids = {id(row) for row in best.values()}
    out = []
    for row in rows:
        code = str(getattr(row, "headcode", None) or "").strip().upper() if getattr(row, "type", None) == "train" else ""
        if not code or id(row) in keep_ids:
            out.append(row)
    return out


CELLS_PER_DEGREE = 4


def _cells(vehicle: Vehicle) -> tuple[int, ...]:
    """The quarter-degree squares a vehicle is in: for a train, all that its leg covers."""
    lat, lon = vehicle.lat, vehicle.lon
    path = vehicle.estimate_path if vehicle.type == "train" else None
    try:
        if not path:
            return (math.floor(lat * CELLS_PER_DEGREE) * 10_000 + math.floor(lon * CELLS_PER_DEGREE),)
        rows = [math.floor(point[0] * CELLS_PER_DEGREE) for point in path]
        columns = [math.floor(point[1] * CELLS_PER_DEGREE) for point in path]
        if lat is not None and lon is not None:
            rows.append(math.floor(lat * CELLS_PER_DEGREE))
            columns.append(math.floor(lon * CELLS_PER_DEGREE))
    except (TypeError, ValueError, OverflowError):
        return ()          # no usable position: on nobody's map
    return tuple(row * 10_000 + column for row in range(min(rows), max(rows) + 1) for column in range(min(columns), max(columns) + 1))


class _VehicleRows(dict):
    """The live vehicles by id, by type and by place. Four in five are buses,
    and a map shows a few hundred of 27,000: each open map walked them all,
    every second (half the server's time with 20 maps open, 31 Dec).

    A stored vehicle is replaced, never moved in place, so its squares hold."""

    def __init__(self, rows: Iterable[Vehicle] = ()) -> None:
        super().__init__()
        self.by_type: dict[str, dict[str, Vehicle]] = {}
        self._squares: dict[str, dict[int, dict[str, Vehicle]]] = {}      # type: square: id: vehicle
        for row in rows:
            self[row.id] = row

    def __setitem__(self, key: str, vehicle: Vehicle) -> None:
        self._unfile(key)
        super().__setitem__(key, vehicle)
        self.by_type.setdefault(vehicle.type, {})[key] = vehicle
        squares = self._squares.setdefault(vehicle.type, {})
        for cell in _cells(vehicle):
            squares.setdefault(cell, {})[key] = vehicle

    def pop(self, key: str, default=None) -> Vehicle | None:
        self._unfile(key)
        return super().pop(key, default)

    def _unfile(self, key: str) -> None:
        before = self.get(key)
        if before is None:
            return
        self.by_type[before.type].pop(key, None)
        squares = self._squares[before.type]
        held = [squares.get(cell, {}) for cell in _cells(before)]
        if not all(key in square for square in held):
            held = list(squares.values())      # it was moved in place after all: look everywhere
        for square in held:
            square.pop(key, None)

    def of(self, kind: str) -> Iterable[Vehicle]:
        return self.by_type.get(kind, {}).values()

    def near(self, kind: str, bbox: tuple[float, float, float, float] | None) -> Iterable[Vehicle]:
        """Every vehicle of a type that can be inside the box, and some just outside it."""
        squares = self._squares.get(kind, {})
        if bbox is None:
            return self.of(kind)
        try:
            west, south, east, north = (math.floor(edge * CELLS_PER_DEGREE) for edge in bbox)
        except (TypeError, ValueError, OverflowError):
            return self.of(kind)
        if (north - south + 1) * (east - west + 1) >= len(squares):
            return self.of(kind)           # most of the country: quicker to walk them all
        found: dict[str, Vehicle] = {}
        for row in range(south, north + 1):
            for column in range(west, east + 1):
                found.update(squares.get(row * 10_000 + column, ()))
        return found.values()


class LiveState:
    def __init__(self) -> None:
        self._lock = RLock()
        self._vehicles = _VehicleRows()
        self._train_uid_index: dict[str, set[str]] = {}
        self._train_headcode_index: dict[str, set[str]] = {}
        self._events: dict[str, Event] = {}
        self._events_changed = 0
        self._events_shown: tuple = (-1, 0.0, [])        # see all_events
        self._sources: dict[str, SourceStatus] = {}
        self._unmapped: deque[dict] = deque(maxlen=500)
        # Cancellations and actual platforms by timetable identity.
        self.rail_notes = RailServiceNotes()
        self.platform_history = None  # set at startup; see platform_history.py
        # One malformed train estimate must not fail a whole stream; counted
        # here and shown at /api/health/runtime?detail=true.
        self.estimate_errors = 0
        self.estimate_error: str | None = None
        # Rolling evidence for railway movement quality. This measures server
        # coordinate discontinuities before browser smoothing, so regressions
        # remain visible even when the UI successfully hides a jump.
        self._train_motion_counts = {"over_2km": 0, "over_5km": 0, "over_10km": 0,
                                     "unchanged_timestamp": 0}
        self._train_motion_classes = {
            "learned_berth_correction": 0,
            "connected_leg_transition": 0,
            "backwards_movement": 0,
            "unexplained_discontinuity": 0,
        }
        self._train_motion_recent: deque[dict] = deque(maxlen=100)
        self._write_counter = 0
        self._drawn_writes = 0
        self._drawn_counts = {"over_0_5km": 0, "over_2km": 0, "over_5km": 0, "backwards": 0}
        self._drawn_recent: deque[dict] = deque(maxlen=200)
        self._stale_train_writes = 0
        self._revision = 0

    @property
    def revision(self) -> int:
        """Monotonic change marker used to avoid resending unchanged map snapshots."""
        with self._lock:
            return self._revision

    def _touch_unlocked(self) -> None:
        self._revision += 1

    def export_shared_snapshot(self) -> dict:
        """Return a detached, JSON-ready snapshot for another process.

        This is the explicit boundary between feed ingestion and read-only web
        workers.  Copying happens under one lock so a consumer never observes
        half of a source replacement.
        """
        with self._lock:
            return {
                "revision": self._revision,
                "vehicles": [row.model_dump(mode="json", exclude_none=True) for row in self._vehicles.values()],
                "events": [row.model_dump(mode="json", exclude_none=True) for row in self._events.values()],
                "sources": [row.model_dump(mode="json", exclude_none=True) for row in self._sources.values()],
            }

    def replace_shared_snapshot(self, payload: dict) -> None:
        """Atomically install a validated snapshot received from ingestion."""
        vehicles = [Vehicle.model_validate(row) for row in payload.get("vehicles", [])]
        events = [Event.model_validate(row) for row in payload.get("events", [])]
        sources = [SourceStatus.model_validate(row) for row in payload.get("sources", [])]
        with self._lock:
            self._vehicles = _VehicleRows(vehicles)
            self._events = {row.id: row for row in events}
            self._events_changed += 1
            self._sources = {row.name: row for row in sources}
            self._train_uid_index = {}
            self._train_headcode_index = {}
            for row in vehicles:
                self._index_unlocked(row)
            self._revision = max(self._revision + 1, int(payload.get("revision", 0)))

    def _index_unlocked(self, vehicle: Vehicle) -> None:
        if vehicle.type != 'train':
            return
        if vehicle.train_uid:
            self._train_uid_index.setdefault(str(vehicle.train_uid).strip(), set()).add(vehicle.id)
        code = (vehicle.headcode or '').strip().upper()
        if code:
            self._train_headcode_index.setdefault(code, set()).add(vehicle.id)

    def _unindex_unlocked(self, vehicle: Vehicle) -> None:
        if vehicle.type != 'train':
            return
        if vehicle.train_uid:
            uid = str(vehicle.train_uid).strip()
            self._train_uid_index.get(uid, set()).discard(vehicle.id)
            if not self._train_uid_index.get(uid):
                self._train_uid_index.pop(uid, None)
        code = (vehicle.headcode or '').strip().upper()
        if code:
            self._train_headcode_index.get(code, set()).discard(vehicle.id)
            if not self._train_headcode_index.get(code):
                self._train_headcode_index.pop(code, None)

    def upsert(self, vehicle: Vehicle, *, owned: bool = False) -> None:
        """Store a vehicle report.

        ``owned`` hands over an object the caller built for this write and
        never changes again (the bus feed parses thousands every poll): it is
        stored as it is. The deep copy otherwise taken was a steady share of
        the server's CPU.
        """
        stored = apply_cool_classification(vehicle if owned else deepcopy(vehicle))
        with self._lock:
            previous=self._vehicles.get(vehicle.id)
            if previous is not None and stored.type == 'train' and stored.last_updated < previous.last_updated:
                return
            if (previous is not None and stored.type == 'train' and stored._state_write is not None
                    and stored._state_write != previous._state_write and stored.last_updated <= previous.last_updated):
                # A copy taken before another write, bringing no newer report:
                # writing it back would put the train where it was (seen live
                # as trains bouncing A -> B -> A on the map).
                self._stale_train_writes += 1
                return
            self._write_counter += 1
            stored._state_write = self._write_counter
            vehicle._state_write = self._write_counter   # the writer's copy stays current for its next write
            if stored.type == 'train' and stored.train_uid:
                # One railway service must keep one map identity. TD and TRUST
                # can briefly create separate records before the timetable
                # match is known; once both carry the same UID/service date the
                # visible marker used to flip between ids on every report,
                # which the browser saw as a remove + add (a "blinking" train).
                incumbent = self._duplicate_service_unlocked(stored)
                if incumbent is not None:
                    self._drop_vehicle_unlocked(stored.id)
                    if stored.last_updated < incumbent.last_updated:
                        # The incumbent already holds a newer report for this
                        # service; the late duplicate adds nothing visible.
                        self._touch_unlocked()
                        return
                    stored.id = incumbent.id
                    previous = incumbent
            if stored.type == 'train':
                _carry_delay_history(previous, stored)
                self._observe_train_motion_unlocked(previous, stored)
            if previous is not None:
                self._unindex_unlocked(previous)
            self._vehicles[stored.id] = stored
            self._index_unlocked(stored)
            self._touch_unlocked()

    def patch_train(self, activity_id: str, **fields) -> bool:
        """Change a few fields (platform, delay, formation) on the stored train.

        Enrichment feeds use this rather than writing back a whole copy, so
        they never move a train that has stepped on since the copy was taken.
        """
        with self._lock:
            current = self._vehicles.get(activity_id)
            if current is None:
                return False
            updated = deepcopy(current)
            for name, value in fields.items():
                setattr(updated, name, value)
            self._write_counter += 1
            updated._state_write = self._write_counter
            self._vehicles[activity_id] = updated
            self._touch_unlocked()
        return True

    def _observe_train_motion_unlocked(self, previous: Vehicle | None, stored: Vehicle) -> None:
        if previous is None or previous.type != "train":
            return
        self._observe_drawn_jump_unlocked(previous, stored)
        old_lat = previous.reported_lat if previous.reported_lat is not None else previous.lat
        old_lon = previous.reported_lon if previous.reported_lon is not None else previous.lon
        new_lat = stored.reported_lat if stored.reported_lat is not None else stored.lat
        new_lon = stored.reported_lon if stored.reported_lon is not None else stored.lon
        if None in {old_lat, old_lon, new_lat, new_lon} or (old_lat, old_lon) == (new_lat, new_lon):
            return
        distance = _distance_km(old_lat, old_lon, new_lat, new_lon)
        if distance < 2:
            return
        same_time = stored.last_updated == previous.last_updated
        self._train_motion_counts["over_2km"] += 1
        if distance >= 5:
            self._train_motion_counts["over_5km"] += 1
        if distance >= 10:
            self._train_motion_counts["over_10km"] += 1
        if same_time:
            self._train_motion_counts["unchanged_timestamp"] += 1
        category = _train_motion_class(previous, stored, old_lat, old_lon, new_lat, new_lon)
        self._train_motion_classes[category] += 1
        self._train_motion_recent.append({
            "id": stored.id,
            "headcode": stored.headcode or stored.name,
            "operator": stored.operator,
            "distance_km": round(distance, 2),
            "same_report_timestamp": same_time,
            "classification": category,
            "from_tiploc": previous.rail_tiploc,
            "to_tiploc": stored.rail_tiploc,
            "report_at": stored.last_updated.isoformat(),
        })

    def _observe_drawn_jump_unlocked(self, previous: Vehicle, stored: Vehicle) -> None:
        """How far this write moves the train *as drawn* (what a viewer sees).

        The counters above compare reported_lat, the start of the timetable
        leg: it moves a whole leg (10-20 km) at every ordinary leg rollover
        while the drawn train glides on, so they count jumps nobody sees.
        """
        now = datetime.now(timezone.utc)
        before = _estimated_train_position(previous, now) or (previous.lat, previous.lon)
        after = _estimated_train_position(stored, now) or (stored.lat, stored.lon)
        if None in (*before, *after):
            return
        distance = _distance_km(before[0], before[1], after[0], after[1])
        self._drawn_writes += 1
        if distance < 0.5:
            return
        for limit, key in ((0.5, "over_0_5km"), (2, "over_2km"), (5, "over_5km")):
            if distance >= limit:
                self._drawn_counts[key] += 1
        path = _valid_train_path(previous.estimate_path)
        backwards = False
        if len(path) >= 2:
            from .berth_positions import project
            a, b = project(path, *before), project(path, *after)
            backwards = bool(a and b and a[1] <= 1 and b[1] <= 1 and b[0] < a[0] - 0.02)
        if backwards:
            self._drawn_counts["backwards"] += 1
        self._drawn_recent.append({
            "id": stored.id, "headcode": stored.headcode or stored.name, "operator": stored.operator,
            "distance_km": round(distance, 2), "backwards": backwards,
            "same_report_timestamp": stored.last_updated == previous.last_updated,
            "status": stored.status, "tiploc": stored.rail_tiploc, "at": now.isoformat(timespec="seconds"),
        })

    def movement_quality_report(self, now: datetime | None = None) -> dict:
        """Live jump counters plus gauges for estimates which have stopped."""
        at = now or datetime.now(timezone.utc)
        overdue: list[dict] = []
        stalled: list[dict] = []
        with self._lock:
            trains = list(self._vehicles.of("train"))
            counts = dict(self._train_motion_counts)
            classes = dict(self._train_motion_classes)
            recent = list(self._train_motion_recent)
        for train in trains:
            if _train_finished(train, at) or not train.estimate_due_at:
                continue
            overdue_seconds = (at - train.estimate_due_at).total_seconds()
            if overdue_seconds <= 120:
                continue
            row = {"id": train.id, "headcode": train.headcode or train.name,
                   "operator": train.operator, "overdue_seconds": round(overdue_seconds),
                   "tiploc": train.rail_tiploc, "next_tiploc": train.next_tiploc}
            overdue.append(row)
            if (at - train.last_updated).total_seconds() > 600:
                stalled.append(row)
        return {
            "since_process_start": counts,
            "stale_writes_refused": self._stale_train_writes,
            # Where the train is drawn, before and after each write: the jumps a viewer can see.
            "drawn_jumps": {"writes": self._drawn_writes, **self._drawn_counts,
                            "recent": sorted(self._drawn_recent, key=lambda row: row["distance_km"], reverse=True)[:20]},
            "classification_counts": classes,
            "overdue_estimates": len(overdue),
            "stalled_over_10_minutes": len(stalled),
            "worst_overdue": sorted(overdue, key=lambda row: row["overdue_seconds"], reverse=True)[:20],
            "recent_jumps": sorted(recent, key=lambda row: row["distance_km"], reverse=True)[:20],
            "suspicious_jumps": sorted(
                (row for row in recent if row["classification"] in {"backwards_movement", "unexplained_discontinuity"}),
                key=lambda row: row["distance_km"], reverse=True,
            )[:20],
            "expected_corrections": sorted(
                (row for row in recent if row["classification"] in {"learned_berth_correction", "connected_leg_transition"}),
                key=lambda row: row["distance_km"], reverse=True,
            )[:20],
        }

    def _duplicate_service_unlocked(self, stored: Vehicle) -> Vehicle | None:
        uid = str(stored.train_uid or '').strip()
        for key in sorted(self._train_uid_index.get(uid, set())):
            other = self._vehicles.get(key)
            if (
                other is None or key == stored.id or other.type != 'train'
                or not stored.service_date or other.service_date != stored.service_date
            ):
                continue
            return other
        return None

    def _drop_vehicle_unlocked(self, vehicle_id: str) -> None:
        removed = self._vehicles.pop(vehicle_id, None)
        if removed is not None:
            self._unindex_unlocked(removed)

    def _first_seen_unlocked(self, event: Event) -> None:
        """Keep the moment an event first appeared across every refresh of its feed."""
        previous = self._events.get(event.id)
        event.first_seen = (previous.first_seen if previous is not None and previous.first_seen else None) \
            or event.first_seen or datetime.now(timezone.utc)

    def upsert_event(self, event: Event) -> None:
        stored = apply_cool_classification(deepcopy(event))
        with self._lock:
            self._first_seen_unlocked(stored)
            self._events[event.id] = stored
            self._events_changed += 1
            self._touch_unlocked()

    def replace_events_for_source(self, source: str, events: list[Event]) -> None:
        """Replace one source's snapshot atomically so cleared incidents disappear."""
        classified = [apply_cool_classification(deepcopy(event)) for event in events]
        with self._lock:
            current_ids = {k for k, e in self._events.items() if e.source == source}
            incoming_ids = {e.id for e in classified}
            for old_id in current_ids - incoming_ids:
                self._events.pop(old_id, None)
            for event in classified:
                self._first_seen_unlocked(event)
                self._events[event.id] = event
            self._events_changed += 1
            self._touch_unlocked()

    def live_buses(self) -> list[Vehicle]:
        """The buses heard from in the last five minutes, uncopied: read them, never change them.

        A stop board looked up each departure's bus with ``all()``, which
        copies every live vehicle (~50,000 rows); a dozen calls per board
        took 30-50 seconds and much of the memory.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
        with self._lock:
            return [v for v in self._vehicles.of("bus") if v.last_updated >= cutoff]

    def get(self, activity_id: str) -> Vehicle | Event | None:
        with self._lock:
            item = self._vehicles.get(activity_id) or self._events.get(activity_id)
            copy = deepcopy(item) if item is not None else None
        return apply_cool_classification(copy) if copy is not None else None

    def get_event(self, event_id: str) -> Event | None:
        with self._lock:
            item = self._events.get(event_id)
            copy = deepcopy(item) if item is not None else None
        if copy is not None and _is_traffic_event(copy):
            copy.impact = describe_road_event(copy, datetime.now(timezone.utc))
        return apply_cool_classification(copy) if copy is not None else None

    def find_train_by_headcode(self, headcode: str, lat: float | None = None, lon: float | None = None) -> Vehicle | None:
        headcode = (headcode or "").strip().upper()
        if not headcode:
            return None
        with self._lock:
            # Indexed: this runs for every Train Describer step, and a scan
            # of every bus and train per message starved the feed thread.
            candidates = [
                self._vehicles[key] for key in self._train_headcode_index.get(headcode, ())
                if key in self._vehicles
            ]
            if not candidates:
                return None
            if lat is not None and lon is not None:
                candidates.sort(key=lambda v: _distance_km(v.lat, v.lon, lat, lon))
            else:
                candidates.sort(key=lambda v: v.last_updated, reverse=True)
            copy = deepcopy(candidates[0])
        return apply_cool_classification(copy)

    def _train_for_uid_unlocked(self, uid: str, service_date: str | None = None) -> Vehicle | None:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=TRAIN_LIVE_REPORT_MINUTES)
        candidates = [self._vehicles[key] for key in self._train_uid_index.get(uid, set()) if key in self._vehicles]
        candidates = [item for item in candidates if (item.last_updated >= cutoff or _train_has_current_projection(item, now))
                      and (service_date is None or item.service_date == service_date)]
        return max(candidates, key=lambda item: item.last_updated, default=None)

    def find_train_by_uid(self, train_uid: str, service_date: str | None = None) -> Vehicle | None:
        uid=str(train_uid or '').strip()
        if not uid:
            return None
        with self._lock:
            item=self._train_for_uid_unlocked(uid, service_date)
            copy=deepcopy(item) if item is not None else None
        return apply_cool_classification(copy) if copy is not None else None

    def trains_by_uids(self, train_uids: set[str]) -> dict[str, Vehicle]:
        wanted={str(uid).strip() for uid in train_uids if str(uid).strip()}
        if not wanted:
            return {}
        with self._lock:
            found={}
            for uid in wanted:
                item=self._train_for_uid_unlocked(uid)
                if item is not None:
                    found[uid]=deepcopy(item)
        return found

    def trains_by_services(self, services: set[tuple[str, str]]) -> dict[tuple[str, str], Vehicle]:
        with self._lock:
            found = {}
            for uid, service_date in services:
                item = self._train_for_uid_unlocked(uid, service_date)
                if item is not None:
                    found[(uid, service_date)] = deepcopy(item)
            return found

    def _superseded_td_copy_unlocked(self, stored: Vehicle) -> bool:
        """A TD-only copy (no timetable match) of a train now reported elsewhere.

        Seen live: 1C98 shown as "Train describer • SOUTH JUNCTION", 7 minutes
        old, while the matched 1C98 had moved on. Headcodes are reused around
        the country, so only a matched train with the same headcode within
        150 km that reported more recently replaces it.
        """
        if stored.train_uid or not str(stored.id).startswith("td:"):
            return False
        code = str(stored.headcode or stored.name or "").strip().upper()
        for key in self._train_headcode_index.get(code, ()):
            other = self._vehicles.get(key)
            if (other is not None and other.id != stored.id and other.train_uid
                    and other.last_updated > stored.last_updated
                    and _distance_km(other.lat, other.lon, stored.lat, stored.lon) <= 150):
                return True
        return False

    def all(
        self,
        max_age_minutes: int = 45,
        bbox: tuple[float, float, float, float] | None = None,
        train_bbox: tuple[float, float, float, float] | None = None,
        include_trains: bool = True,
        train_limit: int | None = None,
        cool_trains_only: bool = False,
        include_buses: bool = True,
        bus_limit: int | None = None,
        include_vessels: bool = True,
        vessel_limit: int | None = None,
        train_priority_ids: set[str] | frozenset[str] | None = None,
    ) -> list[Vehicle]:
        """The live vehicles worth showing: the stored ones, to read and never
        to change (the feeds replace a vehicle rather than change it, so one
        in hand stays as it was). Copying them took 80 ms for the country."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=max_age_minutes)
        bus_cutoff = now - timedelta(minutes=5)
        vessel_cutoff = now - timedelta(minutes=10)
        # Aircraft report every few seconds; one not heard from for five
        # minutes has landed or left coverage and must not be shown airborne.
        aircraft_cutoff = now - timedelta(minutes=AIRCRAFT_VISIBLE_MINUTES)
        cool_cutoff = now - timedelta(minutes=60)
        restored_cutoff = now - timedelta(minutes=RESTORED_SNAPSHOT_MINUTES)
        train_box = train_bbox if train_bbox is not None else bbox

        with self._lock:
            regular_refs: list[Vehicle] = []
            train_refs: list[Vehicle] = []
            bus_refs: list[Vehicle] = []
            vessel_refs: list[Vehicle] = []
            for stored in chain.from_iterable(
                    self._vehicles.near(kind, train_box if kind == "train" else bbox) for kind in self._vehicles.by_type
                    if (include_trains or kind != "train") and (include_buses or kind != "bus")):
                if stored.type == "train":
                    # A train is drawn part way to its next timing point, so
                    # one reported off the screen can be on it, if its path is.
                    if train_box and not (_inside(stored.lat, stored.lon, train_box)
                                          or _crosses(stored.estimate_path, train_box)):
                        continue
                    if (
                        (stored.last_updated < cutoff and not _train_has_current_projection(stored, now))
                        or (cool_trains_only and not stored.cool_candidate)
                    ):
                        continue
                    uid = str(stored.train_uid or "").strip()
                    if uid and len(self._train_uid_index.get(uid, ())) > 1:
                        current = self._train_for_uid_unlocked(uid, stored.service_date)
                        if current is not None and current.id != stored.id:
                            continue
                    if _train_finished(stored, now):
                        continue
                    if self._superseded_td_copy_unlocked(stored):
                        continue
                    if stored.restored_snapshot and stored.last_updated < restored_cutoff:
                        # A warm-start row that no live report has replaced is
                        # not a live train: it has usually finished its journey
                        # during the restart. Do not show it for 45-90 minutes.
                        continue
                elif stored.type == "bus":
                    if stored.last_updated < bus_cutoff:
                        continue
                elif stored.type in {"vessel", "sar"} and stored.source == "AISStream":
                    if not include_vessels or stored.last_updated < vessel_cutoff:
                        continue
                elif stored.type in {"aircraft", "sar"}:
                    if stored.last_updated < aircraft_cutoff:
                        continue
                elif stored.last_updated < cutoff:
                    continue

                effective_bbox = train_bbox if stored.type == "train" and train_bbox is not None else bbox
                if not _inside(stored.lat, stored.lon, effective_bbox):
                    # Only walk the estimate path when the confirmed point is
                    # off-screen; doing it for every train on every call was
                    # a fifth of this function's cost.
                    try:
                        visible_position = _estimated_train_position(stored, now) if stored.type == "train" else None
                    except Exception as error:  # noqa: BLE001 - counted, never raised
                        self.estimate_errors += 1
                        self.estimate_error = f"{type(error).__name__}: {error} ({stored.id})"[:300]
                        visible_position = None
                    if not (visible_position and _inside(visible_position[0], visible_position[1], effective_bbox)):
                        continue

                if stored.type == "train":
                    train_refs.append(stored)
                elif stored.type == "bus":
                    bus_refs.append(stored)
                elif stored.type in {"vessel", "sar"} and stored.source == "AISStream":
                    vessel_refs.append(stored)
                else:
                    regular_refs.append(stored)

            # Apply high-volume limits before copying/classifying records.  The
            # old order deep-copied every visible bus and only then discarded
            # most of them, which made each browser update needlessly costly.
            # When more trains are eligible than the stream cap, ordering by
            # report time alone reshuffles the selection on every TD step: a
            # train that has not reported for a few seconds falls below the
            # cut, is removed from the browser, then returns on its next step.
            # Trains already on this viewer's map (and the one being watched)
            # keep their place while they remain eligible.
            priority = train_priority_ids or ()
            train_refs.sort(key=lambda x: (x.id in priority, x.last_updated), reverse=True)
            bus_refs.sort(key=lambda x: x.last_updated, reverse=True)
            vessel_refs.sort(key=lambda x: x.last_updated, reverse=True)
            if train_limit is not None:
                train_refs = train_refs[:train_limit]
            if bus_limit is not None:
                bus_refs = bus_refs[:bus_limit]
            if vessel_limit is not None:
                vessel_refs = vessel_refs[:vessel_limit]
            result = [*regular_refs, *train_refs, *bus_refs, *vessel_refs]

        for index, v in enumerate(result):
            # TRUST is a reporting-point feed, not GPS. Never draw a train on
            # a straight geometric chord between reports: that can cut across
            # fields/towns instead of following the railway. Rail stays at the
            # last confirmed mapped report until the next real movement.
            if (
                v.type != "train"
                and v.reported_lat is not None and v.reported_lon is not None
                and v.next_lat is not None and v.next_lon is not None
                and v.estimate_started_at and v.estimate_due_at
                and v.estimate_due_at > v.estimate_started_at
            ):
                total = (v.estimate_due_at - v.estimate_started_at).total_seconds()
                elapsed = (now - v.estimate_started_at).total_seconds()
                fraction = max(0.0, min(0.97, elapsed / total))
                v = result[index] = v.model_copy()
                v.lat = v.reported_lat + (v.next_lat - v.reported_lat) * fraction
                v.lon = v.reported_lon + (v.next_lon - v.reported_lon) * fraction
                if fraction > 0.02:
                    v.position_method = "estimated"
                    v.position_label = f"Estimated between confirmed reports • {v.position_label}"

            # Classification is stored at ingest. Re-run it only when a former
            # candidate has just aged out; re-scoring thousands of unchanged
            # buses on every frame was pure overhead.
            if v.cool_candidate and v.last_updated < cool_cutoff:
                v = result[index] = v.model_copy()
                apply_cool_classification(v, now=now)
        return result

    def trains_where(self, predicate) -> list[Vehicle]:
        """Copy only the trains a maintenance pass actually needs to change.

        ``predicate`` is evaluated on stored rows under the lock and must be
        cheap and side-effect free. This replaces copying every train once a
        second just to find the handful whose timetable leg has elapsed.
        """
        with self._lock:
            return [
                deepcopy(item) for item in self._vehicles.of("train") if predicate(item)
            ]

    def all_events(self, bbox: tuple[float, float, float, float] | None = None,
                   exclude_types: set[str] | frozenset[str] = frozenset()) -> list[Event]:
        """The events worth showing, latest first: one set of rows, made afresh
        every few seconds and shared by everyone. To read, never to change."""
        with self._lock:
            made_for, made_at, shown = self._events_shown
            if self._events_changed != made_for or time.monotonic() - made_at > EVENTS_SHOWN_SECONDS:
                shown = self._worth_showing([deepcopy(e) for e in self._events.values()])
                self._events_shown = (self._events_changed, time.monotonic(), shown)
        return [e for e in shown if e.type not in exclude_types and _inside(e.lat, e.lon, bbox)]

    @staticmethod
    def _worth_showing(rows: list[Event]) -> list[Event]:
        now = datetime.now(timezone.utc)
        cool_cutoff = now - timedelta(minutes=60)
        kept = []
        for row in rows:
            if row.cool_candidate and row.last_updated < cool_cutoff:
                apply_cool_classification(row, now=now)
            if _is_traffic_event(row):
                # Roadworks and incidents are shown only while they matter:
                # happening now (or starting within hours) and restricting
                # traffic. Long-running works with nothing in the way, and
                # closures for another month, are not map markers.
                row.impact = describe_road_event(row, now)
                if not row.impact["worth_showing"]:
                    continue
            kept.append(row)
        kept.sort(key=lambda x: x.last_updated, reverse=True)
        return kept

    def all_activities(
        self,
        bbox: tuple[float, float, float, float] | None = None,
        include_trains: bool = True,
        train_limit: int | None = None,
        cool_trains_only: bool = False,
        include_buses: bool = True,
        bus_limit: int | None = None,
        include_vessels: bool = True,
        vessel_limit: int | None = None,
    ) -> list[Vehicle | Event]:
        return self.all(
            bbox=bbox, include_trains=include_trains, train_limit=train_limit,
            cool_trains_only=cool_trains_only,
            include_buses=include_buses, bus_limit=bus_limit,
            include_vessels=include_vessels, vessel_limit=vessel_limit,
        ) + self.all_events(bbox)

    def cool_candidates(self, limit: int = 25, category: str | None = None) -> list[Vehicle | Event]:
        """Return a small national priority list without copying routine traffic."""
        now = datetime.now(timezone.utc)
        vehicle_cutoff = now - timedelta(minutes=45)
        event_cutoff = now - timedelta(minutes=60)
        wanted = (category or "").strip().lower()
        with self._lock:
            candidates: list[Vehicle | Event] = [
                vehicle for vehicle in self._vehicles.values()
                if vehicle.cool_candidate
                and vehicle.last_updated >= vehicle_cutoff
                and not _train_finished(vehicle, now)
                and (not wanted or str(vehicle.cool_category or "").lower() == wanted)
            ]
            candidates.extend(
                event for event in self._events.values()
                if event.cool_candidate
                and event.last_updated >= event_cutoff
                and (not wanted or str(event.cool_category or "").lower() == wanted)
            )
            candidates.sort(
                key=lambda item: (int(item.cool_score or 0), item.last_updated),
                reverse=True,
            )
            candidates = one_per_train(candidates)
            return deepcopy(candidates[:max(1, min(int(limit), 50))])

    def set_tracking_count(self, activity_id: str, count: int) -> None:
        """Update the live viewer count for an activity without changing its source timestamp."""
        with self._lock:
            item = self._vehicles.get(activity_id) or self._events.get(activity_id)
            if item is not None:
                new_count = max(0, int(count))
                if item.tracking_count != new_count:
                    item.tracking_count = new_count
                    self._events_changed += item.kind == "event"
                    self._touch_unlocked()

    def remove(self, vehicle_id: str) -> None:
        with self._lock:
            if vehicle_id in self._vehicles:
                self._drop_vehicle_unlocked(vehicle_id)
                self._touch_unlocked()

    # A row built from signalling alone ("td:<area>:<headcode>") is replaced
    # by a new row in each signalling area a train enters, and the map stops
    # showing one after 45 minutes. Kept for the trains' three hours, they
    # doubled the live rows over the morning rush (24,000 to 50,000) and took
    # the server past 2 GB.
    TD_ONLY_RETENTION = timedelta(minutes=45)

    def prune_stale(self, *, now: datetime | None = None, tight: bool = False) -> int:
        """Remove expired vehicle identities using source-appropriate retention.

        Normal map queries already hide stale rows. This maintenance path also
        releases them from memory so a public single-process service does not
        grow forever as vehicle identifiers change through the day.
        """
        current = now or datetime.now(timezone.utc)
        self.rail_notes.prune()
        retention = {
            "bus": timedelta(minutes=15),
            "aircraft": timedelta(minutes=30),
            "sar": timedelta(minutes=30),
            "vessel": timedelta(minutes=30),
            "train": timedelta(hours=3),
        }
        if tight:
            # Memory is short: keep only what the map can still show.
            retention = {kind: min(keep, timedelta(minutes=45)) for kind, keep in retention.items()}
        removed = 0
        with self._lock:
            for activity_id, vehicle in list(self._vehicles.items()):
                keep_for = retention.get(vehicle.type, timedelta(minutes=45) if tight else timedelta(hours=3))
                if vehicle.type == "train" and not vehicle.train_uid and str(activity_id).startswith("td:"):
                    keep_for = min(keep_for, self.TD_ONLY_RETENTION)
                if vehicle.last_updated >= current - keep_for:
                    continue
                self._drop_vehicle_unlocked(activity_id)
                removed += 1
            if removed:
                self._touch_unlocked()
        return removed

    def set_source(self, status: SourceStatus) -> None:
        with self._lock:
            self._sources[status.name] = deepcopy(status)
            self._touch_unlocked()

    def source(self, name: str) -> SourceStatus | None:
        with self._lock:
            item = self._sources.get(name)
            return deepcopy(item) if item is not None else None

    def sources(self) -> list[SourceStatus]:
        with self._lock:
            return deepcopy(list(self._sources.values()))

    def add_unmapped(self, item: dict) -> None:
        with self._lock:
            self._unmapped.appendleft(deepcopy(item))

    def unmapped(self) -> list[dict]:
        with self._lock:
            return deepcopy(list(self._unmapped))

    def count_type(self, type_name: str, max_age_minutes: int | None = None) -> int:
        now = datetime.now(timezone.utc)
        with self._lock:
            vehicles = [v for v in self._vehicles.of(type_name) if not _train_finished(v, now)]
            if max_age_minutes is not None:
                cutoff = now - timedelta(minutes=max_age_minutes)
                vehicles = [
                    v for v in vehicles
                    if v.last_updated >= cutoff
                    or (v.type == "train" and _train_has_current_projection(v, now))
                ]
            return len(vehicles) + sum(e.type == type_name for e in self._events.values())

    def type_counts(self, max_age_minutes: dict[str, int] | None = None) -> dict[str, int]:
        """Count every activity type in one pass, with optional vehicle freshness limits."""
        now = datetime.now(timezone.utc)
        ages = max_age_minutes or {}
        cutoffs = {type_name: now - timedelta(minutes=minutes) for type_name, minutes in ages.items()}
        counts: dict[str, int] = {}
        with self._lock:
            for kind, rows in self._vehicles.by_type.items():
                cutoff = cutoffs.get(kind)
                if kind == "train":
                    count = sum(1 for train in rows.values() if not _train_finished(train, now) and (
                        cutoff is None or train.last_updated >= cutoff or _train_has_current_projection(train, now)))
                else:
                    count = len(rows) if cutoff is None else sum(1 for row in rows.values() if row.last_updated >= cutoff)
                if count:
                    counts[kind] = count
            # Match count_type: event counts are snapshots and are not affected
            # by a vehicle freshness limit supplied for the same type.
            for event in self._events.values():
                counts[event.type] = counts.get(event.type, 0) + 1
        return counts

    def summary(self) -> dict:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=TRAIN_LIVE_REPORT_MINUTES)
        bus_cutoff = now - timedelta(minutes=5)
        vessel_cutoff = now - timedelta(minutes=10)
        # Aircraft report every few seconds; one not heard from for ten
        # minutes has landed or left coverage and must not be shown airborne.
        aircraft_cutoff = now - timedelta(minutes=AIRCRAFT_VISIBLE_MINUTES)
        cool_cutoff = now - timedelta(minutes=60)
        keys = {"train", "bus", "vessel", "sar", "aircraft", "satellite", "gritter", "rescue", "road", "incident", "flood", "weather", "earthquake", "river", "tide", "wave", "grid", "airquality", "bike", "space", "outage", "camera", "other"}
        by_type = {key: 0 for key in keys}
        visible = moving = tracking = interesting = cool = events_total = 0
        moving_types = {"train", "bus", "vessel", "sar", "aircraft", "satellite", "gritter"}

        # Summary figures do not need model copies, route interpolation, or a
        # second Cool classification pass.  With a national BODS snapshot that
        # removed tens of thousands of deep copies from every WebSocket tick.
        with self._lock:
            for vehicle in self._vehicles.values():
                if _train_finished(vehicle, now):
                    continue
                if vehicle.type == "bus":
                    if vehicle.last_updated < bus_cutoff:
                        continue
                elif vehicle.type in {"vessel", "sar"} and vehicle.source == "AISStream":
                    if vehicle.last_updated < vessel_cutoff:
                        continue
                elif vehicle.type in {"aircraft", "sar"}:
                    if vehicle.last_updated < aircraft_cutoff:
                        continue
                elif vehicle.last_updated < cutoff and not (
                    vehicle.type == "train" and _train_has_current_projection(vehicle, now)
                ):
                    continue
                visible += 1
                if vehicle.type in moving_types:
                    moving += 1
                tracking += vehicle.tracking_count
                interesting += int(vehicle.interesting)
                cool += int(bool(vehicle.cool_candidate and vehicle.last_updated >= cool_cutoff))
                if vehicle.type in by_type:
                    by_type[vehicle.type] += 1

            for event in self._events.values():
                events_total += 1
                visible += 1
                tracking += event.tracking_count
                interesting += int(event.interesting)
                cool += int(bool(event.cool_candidate and event.last_updated >= cool_cutoff))
                if event.type in by_type:
                    by_type[event.type] += 1

        return {
            "visible": visible,
            "moving": moving,
            "tracking": tracking,
            "interesting": interesting,
            "cool": cool,
            "events": events_total,
            "by_type": by_type,
        }


state = LiveState()
