from __future__ import annotations

import json
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from ..config import Settings
from ..models import SourceStatus, Vehicle
from ..berth_positions import BerthPositions
from ..schedule_store import ScheduleStore
from ..state import TRAIN_PROJECTION_MINUTES, LiveState
from ..train_identity import operator_name
from .stomp_client import StompFeed
from .network_rail import _km

# A matched train reported this recently, with no leg, is placed on its timetable.
NO_LEG_MINUTES = 30


def _near_path(lat: float, lon: float, path, km: float) -> bool:
    """Whether a point is within ``km`` of any point of a railway path."""
    for point in path or []:
        try:
            if _km({"lat": lat, "lon": lon}, {"lat": float(point[0]), "lon": float(point[1])}) <= km:
                return True
        except (IndexError, TypeError, ValueError):
            continue
    return False


ARRIVAL_GRACE_S = 90
CAP_SECONDS = 180   # a learned next-berth cap lapses after this: a missed step must not freeze a train


def cap_share(vehicle, at_time) -> float | None:
    """The share of its leg a train may be drawn up to now, if a next-berth cap applies."""
    cap, path = vehicle.estimate_cap, vehicle.estimate_path or []
    if not cap or len(cap) < 6 or len(path) < 2:
        return None
    same_leg = all(abs(a - b) < 1e-4 for a, b in zip(cap[:4], (path[0][0], path[0][1], path[-1][0], path[-1][1])))
    if not same_leg or at_time.timestamp() * 1000 > cap[5]:
        return None
    return float(cap[4])
BERTH_STEPS_FILE = Path(__file__).resolve().parents[1] / "reference" / "berth_steps.csv.gz"
# Column order of the Rail Data Marketplace berth steps file (SMART fields).
BERTH_STEP_COLUMNS = ("TD", "STEPTYPE", "FROMBERTH", "TOBERTH", "STANOX", "STANME", "EVENT",
                      "PLATFORM", "FROMLINE", "BERTHOFFSET", "ROUTE", "TOLINE", "VALIDFROM")
_BERTH_STEP_KEEP = ("TD", "STEPTYPE", "FROMBERTH", "TOBERTH", "STANOX", "STANME", "EVENT", "PLATFORM", "BERTHOFFSET")


def load_berth_steps(path: Path | None = None) -> list[dict]:
    """Berth steps from the bundled file, as SMART-style rows; [] if absent."""
    import csv
    import gzip
    path = path or BERTH_STEPS_FILE
    try:
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
            rows = []
            for values in csv.reader(handle):
                if len(values) < 10 or not values[0].strip() or values[2].strip().upper() == "FROMBERTH":
                    continue
                row = {name: value.strip() for name, value in zip(BERTH_STEP_COLUMNS, values)}
                # Only what TD reads, to keep memory down on the 2 GB server.
                rows.append({name: row[name] for name in _BERTH_STEP_KEEP if row.get(name)})
            return rows
    except (OSError, EOFError, ValueError, UnicodeDecodeError):
        return []


def _not_started(vehicle: Vehicle, starts_at: datetime, place: str) -> None:
    """Reported at its first station before it is booked to go: waiting there, not early."""
    from ..timeutils import london_tz
    vehicle.delay_minutes = None
    vehicle.status = "Not started"
    vehicle.position_method = "estimated"
    vehicle.position_label = f"Due to start from {place} at {starts_at.astimezone(london_tz()):%H:%M}"


_LEG_FIELDS = ("next_lat", "next_lon", "next_location", "next_tiploc", "estimate_path", "estimate_started_at",
               "estimate_due_at", "estimate_accel_s", "estimate_brake_s", "reported_lat", "reported_lon", "position_label")


class TDCollector(StompFeed):
    # Train Describer steps are positional: when processing falls behind, the
    # newest steps matter and a stale backlog may be discarded.
    drop_stale_backlog = True
    backlog_dropped = 0
    PATH_REFRESH_SECONDS = 300.0
    ROLLOVER_RETRY_SECONDS = 30.0
    PLACE_PER_PASS = 25

    def __init__(self, settings: Settings, state: LiveState, station_file: Path, smart_file: Path, schedules: ScheduleStore | None = None) -> None:
        super().__init__(settings, state, name="td", topic=settings.td_topic)
        self.station_file = station_file
        self.smart_file = smart_file
        self.schedules = schedules
        self.stations: dict[str, dict] = {}
        self.exact: dict[tuple[str, str, str], dict] = {}
        self.by_from: dict[tuple[str, str], dict] = {}
        self.by_to: dict[tuple[str, str], dict] = {}
        self._pending: deque[dict] = deque(maxlen=12000)
        self._pending_lock = RLock()
        self._last_path_refresh = float("-inf")
        self._rollover_retry_at: dict[str, tuple[datetime, float]] = {}
        # Onward legs held back until an early arrival step's real arrival time.
        self._pending_arrivals: dict[str, tuple[datetime, dict]] = {}
        # Per train: the last placed report and the unplaced steps since (for learning).
        self._trail: dict[str, dict] = {}
        # Per train: (leg, share along it, time) of its last learned-berth step, for its own pace.
        self._last_place: dict[str, tuple] = {}
        self.reload_references()

    def reload_references(self) -> None:
        try:
            raw = json.loads(self.station_file.read_text(encoding="utf-8"))
            self.stations = raw if isinstance(raw, dict) else {}
        except Exception:
            self.stations = {}
        try:
            rows = json.loads(self.smart_file.read_text(encoding="utf-8"))
            rows = rows if isinstance(rows, list) else []
        except Exception:
            rows = []
        # The newer berth steps (Rail Data Marketplace) replace the older SMART
        # copy outright for every area they cover: steps Network Rail has since
        # deleted (re-signalled areas) must not linger. Areas they do not cover
        # keep the older rows.
        newer = load_berth_steps()
        covered = {str(row.get("TD") or "").strip().upper() for row in newer}
        rows = [row for row in rows if isinstance(row, dict)
                and str(row.get("TD") or row.get("td") or "").strip().upper() not in covered] + newer
        self.exact.clear(); self.by_from.clear(); self.by_to.clear()
        for row in rows:
            if not isinstance(row, dict):
                continue
            td = str(row.get("TD") or row.get("td") or "").strip().upper()
            fr = str(row.get("FROMBERTH") or row.get("fromberth") or "").strip().upper()
            to = str(row.get("TOBERTH") or row.get("toberth") or "").strip().upper()
            if td and fr and to:
                self.exact[(td, fr, to)] = row
            if td and fr:
                self.by_from[(td, fr)] = row
            if td and to:
                self.by_to[(td, to)] = row
        if self.stations and (self.exact or self.by_from or self.by_to):
            self._replay_pending()

    @staticmethod
    def _row_stanox(row: dict | None) -> str:
        if not row:
            return ""
        value = str(row.get("STANOX") or row.get("stanox") or "").strip()
        return value.zfill(5) if value.isdigit() else value

    @staticmethod
    def _message_time(msg: dict) -> datetime:
        try:
            return datetime.fromtimestamp(int(msg.get("time")) / 1000, tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            return datetime.now(timezone.utc)

    @staticmethod
    def _row_offset_seconds(row: dict | None) -> int:
        try:
            # Network Rail SMART defines this as the signed difference from
            # the raw berth event to the corresponding TRUST event time.
            return max(-900, min(900, int(float((row or {}).get("BERTHOFFSET") or 0))))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _row_event_kind(row: dict | None) -> str | None:
        event = str((row or {}).get("EVENT") or "").strip().upper()
        if event in {"A", "C"}:
            return "Arrival"
        if event in {"B", "D"}:
            return "Departure"
        return None

    def _resolve(self, area: str, msg_type: str, fr: str, to: str) -> tuple[dict | None, dict | None, bool]:
        row = None
        fallback = False
        if msg_type == "CA":
            row = self.exact.get((area, fr, to)) or self.by_to.get((area, to))
            # SMART occasionally knows the origin berth but not the berth a CA
            # step moved into.  Suppressing that message entirely makes a live
            # train disappear.  Retain the last mapped berth as an explicitly
            # estimated lower-bound position until a better report arrives.
            if row is None:
                row = self.by_from.get((area, fr))
                fallback = row is not None
        elif msg_type == "CC":
            row = self.by_to.get((area, to))
        stanox = self._row_stanox(row)
        return row, self.stations.get(stanox) if stanox else None, fallback

    def _process_msg(self, msg: dict, status: SourceStatus, *, replay: bool = False) -> bool:
        area = str(msg.get("area_id") or "").strip().upper()
        typ = str(msg.get("msg_type") or "").strip().upper()
        fr = str(msg.get("from") or "").strip().upper()
        to = str(msg.get("to") or "").strip().upper()
        descr = str(msg.get("descr") or "").strip().upper()
        # CB means a description was cancelled out of a berth, not that a train
        # arrived there. Keep the last confirmed report until the next CA/CC.
        if typ == "CB":
            return True
        if typ not in {"CA", "CC"}:
            return True
        event_time = self._message_time(msg)
        row, station, fallback = self._resolve(area, typ, fr, to)
        if not station or not descr:
            # A SMART gap must not make a train blink off the map.  If this is
            # clearly the same TD-area/headcode we already hold, keep the last
            # confirmed position fresh until a mappable berth arrives.
            existing = self.state.find_train_by_headcode(descr) if descr else None
            berth_key = BerthPositions.key(area, to) if (typ == "CA" and to) else None
            learned = self.berths.position(berth_key) if (self.berths is not None and berth_key) else None
            trail = self._trail.get(existing.id) if existing else None
            # The same train: its last report came from this TD area, it made a
            # placed step in this area since (TRUST may have reported it in
            # between), or a learned berth puts this step near it.
            owned = bool(existing and existing.source == "Network Rail TD"
                         and str(existing.source_id or "").startswith(f"{area}:"))
            followed = bool(trail and trail.get("area") == area and event_time >= trail["t"] - timedelta(minutes=5))
            near = bool(existing and learned and existing.lat is not None
                        and _km({"lat": existing.lat, "lon": existing.lon}, {"lat": learned[0], "lon": learned[1]}) <= 15.0)
            # TRUST times can run minutes ahead of TD's: allow for it.
            fresh = bool(existing and event_time >= existing.last_updated - timedelta(minutes=10))
            if existing and (owned or followed or near) and fresh:
                if trail is not None and berth_key:
                    trail["steps"].append((berth_key, event_time))
                    del trail["steps"][:-60]
                advanced = self._advance_schedule_estimate(existing, event_time)
                if learned and self._place_on_leg(existing, learned, event_time, area, to):
                    existing.restored_snapshot = False
                    existing.last_updated = max(existing.last_updated, event_time)
                    existing.status = "TD live"
                    self.state.upsert(existing)
                    if not replay:
                        status.movements_unmapped += 1
                    return True
                existing.restored_snapshot = False
                existing.last_updated = max(existing.last_updated, event_time)
                existing.status = "TD live • next berth unresolved"
                existing.position_method = "estimated"
                existing.position_label = (
                    f"Live TD step • following the matched published railway schedule while {area} "
                    f"{fr or '—'}→{to or '—'} is not in SMART"
                    if advanced or existing.estimate_path else
                    f"Holding the last mapped TD berth while {area} {fr or '—'}→{to or '—'} is unresolved"
                )
                self.state.upsert(existing)
            if not replay:
                status.movements_unmapped += 1
                with self._pending_lock:
                    self._pending.append(dict(msg))
            return False

        if replay and status.movements_unmapped > 0:
            status.movements_unmapped -= 1
        status.movements_mapped += 1
        lat, lon = float(station["lat"]), float(station["lon"])
        location_name = station.get("name") or str((row or {}).get("STANME") or "TD location")
        event_kind = self._row_event_kind(row)
        berth_offset = self._row_offset_seconds(row)
        source_id = f"{area}:{fr if fallback else (to or fr)}"
        schedule = None
        if self.schedules is not None and self.schedules.ready():
            schedule = self._known_schedule(descr, station, self._row_stanox(row), event_time)
        if schedule is None and self.schedules is not None and self.schedules.ready():
            try:
                schedule = self.schedules.lookup_headcode(
                    descr,
                    at_time=event_time,
                    tiploc=station.get("tiploc"),
                    stanox=self._row_stanox(row),
                )
            except Exception:
                schedule = None
        existing = self.state.find_train_by_uid(schedule.train_uid) if schedule else None
        if existing is None:
            existing = self.state.find_train_by_headcode(descr, lat, lon)
        if existing:
            elapsed = (event_time - existing.last_updated).total_seconds()
            distance = _km({"lat": existing.lat, "lon": existing.lon}, station)
            # Headcodes are reused throughout Britain. Only associate a fresh
            # nearby report, allowing up to 240 km/h between confirmed points.
            max_distance = min(100.0, 5.0 + max(0.0, elapsed) / 15.0)
            conflict = bool(schedule and existing.train_uid and existing.train_uid != schedule.train_uid)
            wrong_day = bool(schedule and existing.service_date and schedule.running_date and existing.service_date != schedule.running_date)
            if conflict or wrong_day or elapsed > 1800 or distance > max_distance:
                existing = None
            elif elapsed < 0:
                return True
        if existing:
            self._pending_arrivals.pop(existing.id, None)      # a newer report takes over
            existing.restored_snapshot = False
            preserve_leg = bool(
                not fallback
                and existing.source == "Network Rail TD"
                and existing.source_id == source_id
                and existing.rail_event_type == event_kind
                and existing.rail_stanox == self._row_stanox(row)
                and existing.estimate_started_at
                and existing.estimate_due_at
                and existing.estimate_due_at > event_time
            )
            before = (existing.lat, existing.lon)
            existing.lat = lat; existing.lon = lon
            existing.reported_lat = lat; existing.reported_lon = lon
            # An arrival step comes before the train reaches the platform: SMART
            # gives how long (Hinckley platform 1: 84 s). It must not be drawn
            # there yet.
            arrive_at = (event_time + timedelta(seconds=berth_offset)
                         if event_kind == "Arrival" and berth_offset > 0 and not fallback else None)
            leg_applied = False
            # A berth step at a location the timetable leg cannot start from
            # (a junction with no booked time, an unmatched berth) used to wipe
            # a perfectly good leg and park the train there until the next
            # station. Keep the current leg, if it is still running and this
            # report is on it, until a report gives a better one.
            kept_leg = None
            if (not preserve_leg and existing.estimate_path and existing.estimate_due_at
                    and existing.estimate_due_at > event_time - timedelta(minutes=2)):
                kept_leg = {field: getattr(existing, field) for field in (
                    "next_lat", "next_lon", "estimate_path", "estimate_started_at", "estimate_due_at",
                    "estimate_accel_s", "estimate_brake_s", "next_location", "next_tiploc")}
            if not preserve_leg:
                existing.next_lat = existing.next_lon = None
                existing.estimate_path = None
                existing.estimate_due_at = None
                existing.estimate_started_at = None
                existing.estimate_accel_s = existing.estimate_brake_s = 0.0
                existing.next_location = None
                existing.next_tiploc = None
            existing.last_updated = event_time
            existing.position_method = "estimated" if fallback else "network_report"
            offset_note = f" • corrected {berth_offset:+d}s" if event_kind and berth_offset else ""
            existing.position_label = (
                f"Last mapped TD berth before unresolved step • {area} {fr or '—'}→{to or '—'} • {location_name}"
                if fallback else f"TD {str(event_kind or 'berth').lower()} report{offset_note} • {area} {fr or '—'}→{to or '—'} • {location_name}"
            )
            existing.source = "Network Rail TD"
            existing.source_id = source_id
            existing.rail_event_type = event_kind
            existing.rail_tiploc = station.get("tiploc")
            existing.rail_stanox = self._row_stanox(row)
            if schedule:
                existing.train_uid = schedule.train_uid
                existing.origin = schedule.origin or existing.origin
                existing.destination = schedule.destination or existing.destination
                existing.operator = operator_name(schedule.atoc_code, existing.operator)
                existing.train_category = schedule.train_category
                existing.power_type = schedule.power_type
                existing.timing_load = schedule.timing_load
                existing.booked_speed = schedule.booked_speed
                existing.operating_characteristics = schedule.operating_characteristics
                existing.service_date = schedule.running_date or existing.service_date
                existing.schedule_id = schedule.schedule_id or existing.schedule_id
                leg = self._schedule_leg(
                    schedule.schedule_id, schedule.running_date, station.get("tiploc"), event_time,
                    event_code=(row or {}).get("EVENT"), berth_offset_seconds=berth_offset,
                )
                if leg and (not fallback or event_kind == "Departure") and not preserve_leg:
                    existing.reported_lat = leg["lat"]; existing.reported_lon = leg["lon"]
                    existing.next_lat = leg["next_lat"]; existing.next_lon = leg["next_lon"]
                    existing.next_location = leg["next_name"]
                    existing.next_tiploc = leg.get("next_tiploc")
                    existing.estimate_path = leg["path"]
                    existing.estimate_started_at = leg["started_at"]
                    existing.estimate_due_at = leg["due_at"]
                    existing.estimate_accel_s = float(leg.get("accel_s") or 0)
                    existing.estimate_brake_s = float(leg.get("brake_s") or 0)
                    leg_applied = True
                if leg and leg.get("delay_minutes") is not None and not fallback:
                    # A berth step at a timetabled location is a real report:
                    # its offset from the booked time is the train's lateness.
                    existing.delay_minutes = leg["delay_minutes"]
                if leg and leg.get("waiting_to_start"):
                    _not_started(existing, leg["waiting_to_start"], location_name)
            if kept_leg and existing.estimate_due_at is None and _near_path(lat, lon, kept_leg["estimate_path"], 5.0):
                for field, value in kept_leg.items():
                    setattr(existing, field, value)
                existing.position_method = "estimated"
            if arrive_at and leg_applied and arrive_at > event_time and not preserve_leg:
                # The step fires as the train passes the signal before the
                # platform (Hinckley platform 1: 84 s early). Drawing it at the
                # platform then, with its stop and onward leg starting, put it
                # there a minute and a half before it arrived. It keeps
                # approaching until then; the onward leg waits.
                approach = kept_leg if (kept_leg and kept_leg.get("estimate_path") and _km(
                    {"lat": kept_leg["estimate_path"][-1][0], "lon": kept_leg["estimate_path"][-1][1]}, station) <= 0.8) else None
                close = before[0] is not None and before[1] is not None and _km({"lat": before[0], "lon": before[1]}, station) <= 10.0
                if approach or close:
                    onward = {field: getattr(existing, field) for field in _LEG_FIELDS}
                    for field in _LEG_FIELDS:
                        if field not in ("reported_lat", "reported_lon", "position_label"):
                            setattr(existing, field, None if field not in ("estimate_accel_s", "estimate_brake_s") else 0.0)
                    if approach:
                        for field, value in approach.items():
                            setattr(existing, field, value)
                    self._pending_arrivals[existing.id] = (arrive_at, onward)
                    leg_applied = False
            if arrive_at and not leg_applied and not preserve_leg:
                self._arrive_by(existing, station, event_time, arrive_at, before)
            if self._reached_destination(schedule, station):
                existing.terminated_at = existing.terminated_at or event_time
            self._learn_and_anchor(existing, station, event_time + timedelta(seconds=berth_offset if event_kind else 0), event_kind, area)
            self.state.upsert(existing)
        else:
            leg = self._schedule_leg(
                schedule.schedule_id if schedule else None,
                schedule.running_date if schedule else None,
                station.get("tiploc"), event_time,
                event_code=(row or {}).get("EVENT"), berth_offset_seconds=berth_offset,
            ) if (not fallback or event_kind == "Departure") else None
            self.state.upsert(Vehicle(
                id=f"td:{area}:{descr}", type="train", name=descr,
                subtitle=(
                    f"{schedule.origin} → {schedule.destination}"
                    if schedule and schedule.origin and schedule.destination
                    else f"Train describer • {location_name}"
                ), lat=lat, lon=lon,
                operator=operator_name(schedule.atoc_code) if schedule else None,
                origin=schedule.origin if schedule else None,
                destination=schedule.destination if schedule else None,
                headcode=descr, status="TD live • next berth unresolved" if fallback else "TD live",
                position_method="estimated" if fallback else "network_report",
                train_uid=schedule.train_uid if schedule else None,
                service_date=schedule.running_date if schedule else None,
                schedule_id=schedule.schedule_id if schedule else None,
                rail_event_type=event_kind,
                rail_tiploc=station.get("tiploc"),
                rail_stanox=self._row_stanox(row),
                train_category=schedule.train_category if schedule else None,
                power_type=schedule.power_type if schedule else None,
                timing_load=schedule.timing_load if schedule else None,
                booked_speed=schedule.booked_speed if schedule else None,
                operating_characteristics=schedule.operating_characteristics if schedule else None,
                position_label=(
                    f"Last mapped TD berth before unresolved step • {area} {fr or '—'}→{to or '—'}"
                    if fallback else f"TD {str(event_kind or 'berth').lower()} report"
                    f"{f' • corrected {berth_offset:+d}s' if event_kind and berth_offset else ''}"
                    f" • {area} {fr or '—'}→{to or '—'}"
                ),
                source="Network Rail TD", source_id=source_id, last_updated=event_time,
                reported_lat=leg["lat"] if leg else lat,
                reported_lon=leg["lon"] if leg else lon,
                next_lat=leg["next_lat"] if leg else None,
                next_lon=leg["next_lon"] if leg else None,
                next_location=leg["next_name"] if leg else None,
                next_tiploc=leg.get("next_tiploc") if leg else None,
                estimate_path=leg["path"] if leg else None,
                estimate_started_at=leg["started_at"] if leg else None,
                estimate_due_at=leg["due_at"] if leg else None,
                estimate_accel_s=float(leg.get("accel_s") or 0) if leg else 0.0,
                estimate_brake_s=float(leg.get("brake_s") or 0) if leg else 0.0,
                terminated_at=event_time if self._reached_destination(schedule, station) else None,
                delay_minutes=leg.get("delay_minutes") if leg and not fallback else None,
            ))
            if leg and leg.get("waiting_to_start"):
                created = self.state.get(f"td:{area}:{descr}")
                if created is not None:
                    _not_started(created, leg["waiting_to_start"], location_name)
                    self.state.upsert(created)
        return True

    @staticmethod
    def _reached_destination(schedule, station: dict) -> bool:
        """A matched train reporting at its timetabled destination has finished."""
        destination = str(getattr(schedule, "destination_tiploc", "") or "").strip().upper()
        here = str((station or {}).get("tiploc") or "").strip().upper()
        return bool(destination and here and destination == here)

    def _known_schedule(self, descr: str, station: dict, stanox: str, event_time: datetime):
        """Reuse the timetable identity of a train this describer already tracks.

        The national headcode search costs tens of milliseconds and ran for
        every berth step. A nearby, recent train with the same headcode whose
        matched schedule calls at this location is the same service; only new
        or ambiguous trains need the full search.
        """
        prior = self.state.find_train_by_headcode(descr, float(station["lat"]), float(station["lon"]))
        if not prior or not prior.schedule_id or not prior.train_uid or not prior.service_date:
            return None
        elapsed = (event_time - prior.last_updated).total_seconds()
        if elapsed < 0 or elapsed > 1800:
            return None
        if _km({"lat": prior.lat, "lon": prior.lon}, station) > min(100.0, 5.0 + elapsed / 15.0):
            return None
        codes = {str(station.get("tiploc") or "")} | set(self.schedules.tiplocs_for_stanox(stanox))
        try:
            return self.schedules.schedule_calling_at(prior.schedule_id, prior.service_date, codes)
        except Exception:
            return None

    def _schedule_leg(
        self, schedule_id, running_date, tiploc, observed_at, *,
        event_code=None, berth_offset_seconds=None,
    ):
        if not self.schedules or not self.schedules.ready() or not schedule_id or not running_date:
            return None
        try:
            service_day = datetime.fromisoformat(str(running_date)).date()
            return self.schedules.estimate_leg_from(
                schedule_id, service_day, tiploc, observed_at,
                event_code=event_code, berth_offset_seconds=berth_offset_seconds,
            )
        except (TypeError, ValueError):
            return None

    def _schedule_departure_after_arrival(self, vehicle: Vehicle, observed_at: datetime):
        if not self.schedules or not self.schedules.ready() or not vehicle.schedule_id or not vehicle.service_date:
            return None
        try:
            service_day = datetime.fromisoformat(str(vehicle.service_date)).date()
            return self.schedules.estimate_departure_leg_after_arrival(
                vehicle.schedule_id, service_day, vehicle.next_tiploc or vehicle.rail_tiploc, observed_at,
            )
        except (TypeError, ValueError):
            return None

    def _learn_and_anchor(self, vehicle: Vehicle, station: dict, at_time: datetime, event_kind: str | None,
                          area: str | None = None) -> None:
        """A placed report: learn where the unplaced berths since the last one are, then start again here."""
        tiploc = str(station.get("tiploc") or "").strip().upper()
        trail = self._trail.get(vehicle.id)
        if (self.berths is not None and trail and trail["steps"] and tiploc and trail["tiploc"]
                and trail["tiploc"] != tiploc and vehicle.schedule_id and self.schedules is not None):
            try:
                self._learn(vehicle, trail, tiploc, station, at_time, event_kind)
            except Exception:
                pass
        self._trail[vehicle.id] = {"tiploc": tiploc, "t": at_time, "kind": event_kind, "steps": [], "area": area,
                                   "lat": float(station["lat"]), "lon": float(station["lon"])}
        if len(self._trail) > 8000:
            self._trail.pop(next(iter(self._trail)))

    def _learn(self, vehicle: Vehicle, trail: dict, tiploc: str, station: dict, at_time: datetime, event_kind) -> None:
        from ..berth_positions import path_length, point_at
        from ..running_profile import allowances, distance_fraction, ramps
        duration = (at_time - trail["t"]).total_seconds()
        if not 30 <= duration <= 1200:
            return
        path = [list(p) for p in (self.schedules.route_points(vehicle.schedule_id, trail["tiploc"], tiploc) or [])]
        start, end = [trail["lat"], trail["lon"]], [float(station["lat"]), float(station["lon"])]
        if not path or _km({"lat": path[0][0], "lon": path[0][1]}, {"lat": start[0], "lon": start[1]}) > 0.05:
            path.insert(0, start)
        if _km({"lat": path[-1][0], "lon": path[-1][1]}, {"lat": end[0], "lon": end[1]}) > 0.05:
            path.append(end)
        if len(path) < 2 or not 0.3 <= path_length(path) <= 60:
            return
        accel, brake = ramps(duration, str(trail.get("kind") or "") == "Departure", str(event_kind or "") == "Arrival",
                             allowances(vehicle.power_type, vehicle.timing_load, vehicle.train_category))
        for key, when in trail["steps"]:
            elapsed = (when - trail["t"]).total_seconds()
            if 0 < elapsed < duration:
                lat, lon = point_at(path, distance_fraction(elapsed, duration, accel, brake))
                self.berths.observe(key, lat, lon)

    def _place_on_leg(self, vehicle: Vehicle, learned, at_time: datetime, area: str, berth: str) -> bool:
        """A step into a learned berth: put the train there on its current leg.

        Its pace is its own once it has made two learned steps on this leg
        (distance between them over the time taken), kept within half to
        double the timetable's, so it does not drift from the next step and
        jump there; until then, the timetable's.
        """
        from ..berth_positions import path_length, project
        from ..running_profile import distance_fraction
        path = vehicle.estimate_path or []
        if len(path) < 2 or not vehicle.estimate_started_at or not vehicle.estimate_due_at:
            return False
        found = project(path, learned[0], learned[1])
        total = (vehicle.estimate_due_at - vehicle.estimate_started_at).total_seconds()
        if not found or found[1] > 0.4 or total <= 0:
            return False
        fraction = found[0]
        accel, brake = float(vehicle.estimate_accel_s or 0), float(vehicle.estimate_brake_s or 0)
        length_km = path_length(path)
        # How far off the drawn train was: the correction this step makes.
        drawn = distance_fraction((at_time - vehicle.estimate_started_at).total_seconds(), total, accel, brake)
        cap = cap_share(vehicle, at_time)
        if cap is not None:
            drawn = min(drawn, cap)
        self.berths.note_correction(abs(fraction - drawn) * length_km)
        leg = (round(path[0][0], 4), round(path[0][1], 4), round(path[-1][0], 4), round(path[-1][1], 4))
        key = BerthPositions.key(area, berth)
        last = self._last_place.get(vehicle.id)
        self._last_place[vehicle.id] = (leg, fraction, at_time, key)
        if last and len(last) > 3 and (at_time - last[2]).total_seconds() <= 600:
            self.berths.note_next(last[3], key)
        if len(self._last_place) > 8000:
            self._last_place.pop(next(iter(self._last_place)))
        if last and last[0] == leg:
            moved, seconds = fraction - last[1], (at_time - last[2]).total_seconds()
            if moved > 0.01 and 15 <= seconds <= 900:
                own = moved * length_km / seconds                 # km/s between the two steps
                booked = length_km / total
                total *= booked / max(booked * 0.5, min(booked * 2.0, own))
        low, high = 0.0, total
        for _ in range(40):   # the time on this leg at which the train is that far along
            middle = (low + high) / 2
            if distance_fraction(middle, total, accel, brake) < fraction:
                low = middle
            else:
                high = middle
        vehicle.estimate_started_at = at_time - timedelta(seconds=low)
        vehicle.estimate_due_at = vehicle.estimate_started_at + timedelta(seconds=total)
        # Not past the next signal berth until the train steps into it.
        # The last value is where the section it stepped into starts: the map
        # lights the track from there to the next berth (or the leg's end).
        ends = [path[0][0], path[0][1], path[-1][0], path[-1][1]]
        until = (at_time + timedelta(seconds=CAP_SECONDS)).timestamp() * 1000
        vehicle.estimate_cap = [*ends, 1.0, until, round(fraction, 5)]
        following = self.berths.next_berth(key)
        ahead = self.berths.position(following) if following else None
        if ahead:
            spot = project(path, ahead[0], ahead[1])
            if spot and spot[1] <= 0.4 and spot[0] > fraction + 0.001:
                vehicle.estimate_cap[4] = round(spot[0], 5)
                self.berths.capped += 1
        vehicle.position_method = "estimated"
        vehicle.position_label = f"TD step into learned berth {area} {berth} • placed on the track"
        self.berths.placed_steps += 1
        return True

    @staticmethod
    def _arrive_by(vehicle: Vehicle, station: dict, event_time: datetime, arrive_at: datetime, before) -> None:
        """An arrival step with no fresh approach leg: reach the platform at arrive_at, not now.

        A kept leg that ends at this station is retimed to arrive then (it
        was timed from the booked arrival, which a late-running train misses).
        With no path at all, the train stays where it was drawn until a
        report moves it, rather than jumping to the platform early.
        """
        path = vehicle.estimate_path or []
        if path and len(path) >= 2 and _km({"lat": path[-1][0], "lon": path[-1][1]}, station) <= 0.8:
            vehicle.estimate_due_at = arrive_at
            if not vehicle.estimate_started_at or vehicle.estimate_started_at >= arrive_at:
                vehicle.estimate_started_at = event_time
            vehicle.estimate_brake_s = max(float(vehicle.estimate_brake_s or 0), 30.0)
            vehicle.position_method = "estimated"
            vehicle.position_label = f"Approaching {station.get('name') or 'the station'} • due about {arrive_at:%H:%M:%S} from the TD arrival step"
            return
        if not path:
            lat, lon = before
            if lat is not None and lon is not None and _km({"lat": lat, "lon": lon}, station) <= 10.0:
                vehicle.lat, vehicle.lon = lat, lon
                vehicle.reported_lat, vehicle.reported_lon = lat, lon
                vehicle.position_method = "estimated"
                vehicle.position_label = f"Approaching {station.get('name') or 'the station'} • due about {arrive_at:%H:%M:%S}"

    @staticmethod
    def _apply_estimate_leg(vehicle: Vehicle, leg: dict) -> None:
        vehicle.lat = leg["lat"]
        vehicle.lon = leg["lon"]
        vehicle.reported_lat = leg["lat"]
        vehicle.reported_lon = leg["lon"]
        vehicle.next_lat = leg["next_lat"]
        vehicle.next_lon = leg["next_lon"]
        vehicle.next_location = leg["next_name"]
        vehicle.next_tiploc = leg.get("next_tiploc")
        vehicle.estimate_path = leg["path"]
        vehicle.estimate_started_at = leg["started_at"]
        vehicle.estimate_due_at = leg["due_at"]
        vehicle.estimate_accel_s = float(leg.get("accel_s") or 0)
        vehicle.estimate_brake_s = float(leg.get("brake_s") or 0)

    def _place_on_timetable(self, vehicle: Vehicle, now: datetime) -> bool:
        """Give a matched train with no leg the one its timetable and lateness put it on.

        Only when that leg is near where the train was last reported (30 km),
        so a wrong match or a long-stopped train is not sent across the map.
        """
        if not self.schedules or not self.schedules.ready():
            return False
        try:
            service_day = datetime.fromisoformat(str(vehicle.service_date)).date()
        except (TypeError, ValueError):
            return False
        leg = self.schedules.estimate_leg_at(vehicle.schedule_id, service_day, now, vehicle.delay_minutes or 0)
        if not leg or len(leg.get("path") or []) < 2:
            return False
        here_lat = vehicle.reported_lat if vehicle.reported_lat is not None else vehicle.lat
        here_lon = vehicle.reported_lon if vehicle.reported_lon is not None else vehicle.lon
        if not _near_path(here_lat, here_lon, leg["path"], 30.0):
            return False
        self._apply_estimate_leg(vehicle, leg)
        return True

    def _advance_schedule_estimate(self, vehicle: Vehicle, observed_at: datetime, legs: int = 4) -> bool:
        """Bridge SMART gaps using the already matched service timetable, up to ``legs`` legs on.

        TD remains the liveness signal.  This only advances a train after its
        current mapped leg has elapsed and only along the same identified
        schedule; the next mapped TD/TRUST report replaces the estimate.
        """
        advanced = False
        for step in range(legs):
            due_at = vehicle.estimate_due_at
            next_tiploc = str(vehicle.next_tiploc or "").strip().upper()
            if not due_at or observed_at <= due_at or not next_tiploc:
                break
            # A stop the timetable says it has reached but no report has
            # confirmed: give a late train 90 s before moving it on past it.
            if (step == 0 and (vehicle.estimate_brake_s or 0) > 0 and str(vehicle.rail_event_type or "") != "Arrival"
                    and observed_at <= due_at + timedelta(seconds=ARRIVAL_GRACE_S)):
                break
            leg = (
                self._schedule_departure_after_arrival(vehicle, due_at)
                if step == 0 and str(vehicle.rail_event_type or "").lower() == "arrival"
                else None
            )
            # A place the train only passes has no dwell to wait out: carry on
            # along the timetable (seen at Market Harborough: 1F56 to Sheffield
            # was left parked there because the "after its stop" lookup was empty).
            if leg is None:
                leg = self._schedule_leg(
                    vehicle.schedule_id, vehicle.service_date, next_tiploc, due_at,
                    event_code="D", berth_offset_seconds=0,
                )
            if not leg or leg.get("due_at") <= due_at:
                break
            self._apply_estimate_leg(vehicle, leg)
            advanced = True
        return advanced

    def advance_live_estimates(self, observed_at: datetime | None = None) -> int:
        """Roll elapsed timetable legs forward without waiting for a click.

        TD and TRUST are reporting-point feeds rather than GPS.  A browser can
        animate a known leg locally, but once that leg ends it needs the next
        mapped timetable leg.  Previously that rollover only happened when a
        later (often unmapped) TD message happened to arrive, so ordinary map
        markers could sit at a station for several minutes and then jump.  Run
        this small maintenance pass independently of viewers and only publish
        rows whose identified schedule genuinely advanced.
        """
        now = observed_at or datetime.now(timezone.utc)
        tick = time.monotonic()
        # Trains whose early arrival step has now come true: at the platform, onward leg from here.
        for vehicle_id, (arrive_at, onward) in list(self._pending_arrivals.items()):
            if arrive_at > now:
                continue
            self._pending_arrivals.pop(vehicle_id, None)
            vehicle = self.state.get(vehicle_id)
            if vehicle is None:
                continue
            for field, value in onward.items():
                setattr(vehicle, field, value)
            if onward.get("reported_lat") is not None:
                vehicle.lat, vehicle.lon = onward["reported_lat"], onward["reported_lon"]
            vehicle.position_method = "network_report"
            self.state.upsert(vehicle)
        # Geometry can improve after a deploy or reference sync, so current
        # legs are re-checked - but occasionally, not for every train every
        # second, which kept one CPU busy and starved the live feed.
        refresh_paths = tick - self._last_path_refresh >= self.PATH_REFRESH_SECONDS
        if refresh_paths:
            self._last_path_refresh = tick
        oldest = now - timedelta(minutes=TRAIN_PROJECTION_MINUTES)
        retry_at = self._rollover_retry_at

        def needs_work(vehicle: Vehicle) -> bool:
            if (
                not vehicle.schedule_id or vehicle.last_updated < oldest
                or vehicle.terminated_at is not None
                or vehicle.cancelled_at is not None
                or str(vehicle.status or "").lower().startswith("terminated")
            ):
                return False
            due_at = vehicle.estimate_due_at
            if not due_at and vehicle.service_date and vehicle.last_updated >= now - timedelta(minutes=NO_LEG_MINUTES):
                held = retry_at.get(vehicle.id)
                return not (held and held[0] is None and held[1] > tick)
            if due_at and vehicle.service_date and now > due_at:
                # A leg with no onward timetable leg is retried sparingly.
                held = retry_at.get(vehicle.id)
                return not (held and held[0] == due_at and held[1] > tick)
            return bool(
                refresh_paths and vehicle.estimate_started_at and due_at
                and vehicle.rail_tiploc and vehicle.next_tiploc
            )

        trains = self.state.trains_where(needs_work)
        if len(retry_at) > 20000:
            retry_at.clear()
        advanced = 0
        placed_attempts = 0
        for vehicle in trains:
            # A deploy can introduce better geometry while a train is already
            # midway through its current leg. Replace that leg immediately;
            # do not wait for the next TD report or for somebody to click it.
            event_type = str(vehicle.rail_event_type or '').strip().lower()
            if (
                refresh_paths
                and vehicle.schedule_id and vehicle.estimate_started_at and vehicle.estimate_due_at
                and vehicle.estimate_due_at > now
                and vehicle.rail_tiploc and vehicle.next_tiploc
                and event_type not in {'arrival'}
            ):
                refreshed_path = self.schedules.route_points(
                    vehicle.schedule_id, vehicle.rail_tiploc, vehicle.next_tiploc,
                )
                if len(refreshed_path) >= 2 and refreshed_path != (vehicle.estimate_path or []):
                    vehicle.estimate_path = refreshed_path
                    self.state.upsert(vehicle)
                    advanced += 1
            if (vehicle.type == "train" and vehicle.schedule_id and vehicle.service_date
                    and not vehicle.estimate_due_at):
                # At most 25 timetable look-ups a pass (one a second): after a
                # restart a thousand leg-less trains are spread over ~40 s.
                if placed_attempts >= self.PLACE_PER_PASS:
                    continue
                placed_attempts += 1
                if self._place_on_timetable(vehicle, now):
                    vehicle.position_method = "estimated"
                    vehicle.position_label = (
                        "Estimated from its timetable and current lateness after the last confirmed "
                        f"{vehicle.source or 'railway'} report"
                    )
                    self.state.upsert(vehicle)
                    retry_at.pop(vehicle.id, None)
                    advanced += 1
                else:
                    retry_at[vehicle.id] = (None, tick + self.ROLLOVER_RETRY_SECONDS)
                continue
            if (
                vehicle.type != "train"
                or not vehicle.schedule_id
                or not vehicle.service_date
                or not vehicle.estimate_due_at
                or now <= vehicle.estimate_due_at
            ):
                continue
            # One leg a pass (a second), so the map is sent every leg and can take
            # the train along all of them: sent only the last of several, it had
            # no track to follow there and the train leapt (31 Dec, St Pancras).
            if self._advance_schedule_estimate(vehicle, now, legs=1):
                # Keep last_updated as the last real railway report.  The new
                # estimate fields change the websocket payload and therefore
                # move every viewer, without pretending this was fresh GPS.
                vehicle.position_method = "estimated"
                vehicle.position_label = (
                    f"Estimated along the matched published railway schedule after the "
                    f"last confirmed {vehicle.source or 'railway'} report"
                )
                self.state.upsert(vehicle)
                retry_at.pop(vehicle.id, None)
                advanced += 1
            else:
                retry_at[vehicle.id] = (vehicle.estimate_due_at, tick + self.ROLLOVER_RETRY_SECONDS)
        return advanced

    def _replay_pending(self) -> None:
        with self._pending_lock:
            pending = list(self._pending)
            self._pending.clear()
        if not pending:
            return
        status = self.state.source(self.name) or SourceStatus(name=self.name, enabled=True, connected=True, mode="live")
        unresolved: list[dict] = []
        for msg in pending:
            if not self._process_msg(msg, status, replay=True):
                unresolved.append(msg)
        with self._pending_lock:
            for msg in unresolved[-self._pending.maxlen:]:
                self._pending.append(msg)
        status.message = f"TD live • {status.messages_seen:,} messages • {status.movements_mapped:,} SMART-mapped steps • {status.movements_unmapped:,} unresolved"
        self.state.set_source(status)

    # The Rail Data Marketplace Kafka copy of this feed (kafka_feed.TDKafkaFeed).
    kafka = None
    # Learned berth positions (berth_positions.BerthPositions), set by main.
    berths = None

    def stomp_superseded(self) -> bool:
        """True while the Kafka copy is delivering: the STOMP copy is then ignored."""
        return bool(self.kafka is not None and self.kafka.live)

    def handle_message(self, payload) -> None:
        via = "Network Rail"
        if isinstance(payload, tuple):
            via, payload = "Rail Data Marketplace", payload[1]
        elif self.stomp_superseded():
            return
        try:
            decoded = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return
        messages = decoded if isinstance(decoded, list) else [decoded]
        status = self.state.source(self.name) or SourceStatus(name=self.name, enabled=True, connected=True, mode="live")
        for wrapper in messages:
            if not isinstance(wrapper, dict):
                continue
            status.messages_seen += 1
            key = next((k for k in ("CA_MSG", "CB_MSG", "CC_MSG") if isinstance(wrapper.get(k), dict)), None)
            if key:
                msg = dict(wrapper[key])
                msg.setdefault("msg_type", key[:2])
            elif str(wrapper.get("msg_type") or "") in {"CA", "CB", "CC"}:
                msg = dict(wrapper)   # an unwrapped step
            else:
                continue
            self._process_msg(msg, status)
        status.last_message_at = datetime.now(timezone.utc)
        status.connected = True
        status.message = f"TD live via {via} • {status.messages_seen:,} messages • {status.movements_mapped:,} SMART-mapped steps • {status.movements_unmapped:,} unresolved"
        if self.backlog_dropped:
            status.message += f" • {self.backlog_dropped:,} stale frames skipped under load"
        self.state.set_source(status)
        if self.berths is not None:
            self.berths.save()
