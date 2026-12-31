from __future__ import annotations

import io
import re
import struct
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Iterable, Iterator
from xml.etree import ElementTree as ET

import requests

from .. import bus_interest
from ..error_safety import public_error
from ..geo import flat_km as _km
from ..models import SourceStatus, Vehicle


# Long-distance coach operators publishing live positions to BODS, by NOC.
# Megabus and FlixBus do not publish there (checked November 2026).
COACH_OPERATORS = {
    "NATX": {"name": "National Express", "book": "/go/national-express"},
}

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _first_text(node: ET.Element, name: str) -> str | None:
    for child in node.iter():
        if _local(child.tag) == name and child.text:
            text = child.text.strip()
            if text:
                return text
    return None


def _parse_float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _parse_time(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        clean = value.strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(clean)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _display_place_name(value: str | None) -> str | None:
    """Turn common machine-style SIRI place labels into readable names."""
    text = str(value or "").strip()
    if not text:
        return None
    # "&" arrives as "_": M_S is M&S and B_Q is B&Q (one capital letter on
    # each side). Otherwise "_s" at a word end is an apostrophe s
    # (St_Margaret_s is St Margaret's).
    text = re.sub(r"(?<![A-Za-z])([A-Z])_([A-Za-z])(?![A-Za-z])", lambda m: f"{m.group(1)}&{m.group(2).upper()}", text)
    text = re.sub(r"(?<=[a-z]{2})_s(?=_|$)", "'s", text)
    text = re.sub(r"[_\s]+", " ", text).strip()
    return text or None


def _journey_reference(node: ET.Element) -> str | None:
    # Publishers do not all use the same SIRI profile. DatedVehicleJourneyRef
    # is frequently the value that corresponds to a BODS GTFS trip_id.
    return (
        _first_text(node, "DatedVehicleJourneyRef")
        or _first_text(node, "VehicleJourneyRef")
        or _first_text(node, "JourneyRef")
    )


def parse_siri_vm(xml_bytes: bytes) -> list[Vehicle]:
    """Parse one SIRI-VM document into common Vehicle objects."""
    root = ET.fromstring(xml_bytes)
    out: list[Vehicle] = []

    for activity in root.iter():
        if _local(activity.tag) != "VehicleActivity":
            continue

        recorded_at = _parse_time(_first_text(activity, "RecordedAtTime"))
        item_id = _first_text(activity, "ItemIdentifier") or ""

        journey = None
        for child in activity.iter():
            if _local(child.tag) == "MonitoredVehicleJourney":
                journey = child
                break
        if journey is None:
            continue

        lat = _parse_float(_first_text(journey, "Latitude"))
        lon = _parse_float(_first_text(journey, "Longitude"))
        if lat is None or lon is None or not (49.0 <= lat <= 61.5 and -9.5 <= lon <= 3.5):
            continue

        operator = _first_text(journey, "OperatorRef") or "Unknown operator"
        line = _first_text(journey, "PublishedLineName") or _first_text(journey, "LineRef") or "Bus"
        journey_ref = _journey_reference(journey)
        vehicle_ref = _first_text(journey, "VehicleRef") or item_id or journey_ref or "unknown"
        origin = _display_place_name(_first_text(journey, "OriginName"))
        destination = _display_place_name(_first_text(journey, "DestinationName"))
        bearing = _parse_float(_first_text(journey, "Bearing"))
        velocity = _parse_float(_first_text(journey, "Velocity"))
        occupancy = _first_text(journey, "Occupancy")
        # SIRI-VM publishers often include a MonitoredCall/OnwardCall StopPointRef.
        # Preserve the first published stop reference so a clicked stop can focus
        # a bus that is actually reporting that stop as current/next, rather than
        # merely a geographically nearby vehicle.
        next_stop_ref = _first_text(journey, "StopPointRef") or None

        subtitle = " → ".join(x for x in (origin, destination) if x)
        if not subtitle:
            subtitle = f"Route {line} • {operator}"
        coach = COACH_OPERATORS.get(operator.upper())

        out.append(Vehicle(
            id=f"bus:{operator}:{vehicle_ref}",
            type="bus",
            # Coaches arrive in the same bus feed; name them as what they are.
            name=f"{coach['name']} {line}" if coach else f"Bus {line}",
            subtitle=subtitle,
            lat=lat,
            lon=lon,
            operator=operator,
            route=line,
            origin=origin,
            destination=destination,
            status="Live GPS",
            speed=velocity,
            speed_unit="m/s" if velocity is not None else None,
            position_method="gps",
            position_label="Live GPS from DfT BODS",
            source="DfT Bus Open Data Service",
            source_id=item_id or vehicle_ref,
            vehicle_ref=vehicle_ref,
            journey_ref=journey_ref,
            bearing=bearing,
            occupancy=occupancy,
            next_location=next_stop_ref,
            last_updated=recorded_at,
        ))

    return out



def _prediction_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def parse_siri_stop_predictions(xml_bytes: bytes) -> list[dict]:
    """Extract stop-specific arrival/departure predictions when publishers include them.

    BODS requires SIRI-VM vehicle locations. Some publishers additionally include
    MonitoredCall / OnwardCall expected times; those are useful for a genuine
    stop countdown. Absence is normal; the UI only focuses a live vehicle when
    the feed identifies the clicked stop as that vehicle's current/next stop.
    It never presents an arbitrary nearby bus as due.
    """
    root = ET.fromstring(xml_bytes)
    out: list[dict] = []
    now = datetime.now(timezone.utc)
    for activity in root.iter():
        if _local(activity.tag) != "VehicleActivity":
            continue
        journey = next((c for c in activity.iter() if _local(c.tag) == "MonitoredVehicleJourney"), None)
        if journey is None:
            continue
        route = _first_text(journey, "PublishedLineName") or _first_text(journey, "LineRef")
        destination = _display_place_name(_first_text(journey, "DestinationName"))
        operator = _first_text(journey, "OperatorRef")
        vehicle_ref = _first_text(journey, "VehicleRef")
        journey_ref = _journey_reference(journey)
        for call in journey.iter():
            if _local(call.tag) not in {"MonitoredCall", "OnwardCall"}:
                continue
            stop_ref = _first_text(call, "StopPointRef")
            if not stop_ref:
                continue
            aimed = (_prediction_time(_first_text(call, "AimedArrivalTime")) or
                     _prediction_time(_first_text(call, "AimedDepartureTime")))
            predicted = (_prediction_time(_first_text(call, "ExpectedArrivalTime")) or
                         _prediction_time(_first_text(call, "ExpectedDepartureTime")))
            expected = predicted or aimed
            if expected is None or expected < now - timedelta(minutes=2) or expected > now + timedelta(hours=3):
                continue
            delay_minutes = None
            if predicted is not None and aimed is not None:
                delay_minutes = round((predicted - aimed).total_seconds() / 60)
            if predicted is not None:
                if delay_minutes is None:
                    status = "Live prediction"
                elif delay_minutes > 0:
                    status = f"Live • {delay_minutes} min late"
                elif delay_minutes < 0:
                    status = f"Live • {abs(delay_minutes)} min early"
                else:
                    status = "Live • on time"
            else:
                status = "Scheduled"
            out.append({
                "stop_ref": stop_ref, "route": route, "destination": destination,
                "operator": operator, "vehicle_ref": vehicle_ref, "journey_ref": journey_ref,
                "expected": expected.isoformat(),
                "aimed": aimed.isoformat() if aimed is not None else None,
                "delay_minutes": delay_minutes,
                "prediction_confidence": "operator_live" if predicted is not None else "timetable_only",
                "status": status,
                "minutes": max(0, int((expected-now).total_seconds()//60)),
            })
    return out


def parse_siri_predictions_from_payload(payload: bytes, content_type: str = "") -> list[dict]:
    ct=(content_type or "").lower()
    if payload[:4] == b"PK\x03\x04" or "zip" in ct:
        archive=zipfile.ZipFile(io.BytesIO(payload)); out=[]
        for name in archive.namelist():
            if name.endswith('/') or not name.lower().endswith((".xml", ".siri")):
                continue
            try: out.extend(parse_siri_stop_predictions(archive.read(name)))
            except Exception: continue
        return out
    stripped=payload.lstrip()
    if stripped.startswith(b"<") or "xml" in ct:
        try: return parse_siri_stop_predictions(payload)
        except Exception: return []
    return []

# --- Minimal GTFS-Realtime protobuf reader ---------------------------------
# BODS' documented /api/v1/gtfsrtdatafeed/ endpoint returns a protobuf FeedMessage.
# Keeping a tiny reader here avoids exposing the API key in the browser and avoids
# depending on generated GTFS bindings just to extract vehicle positions.


def _read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        value |= (b & 0x7F) << shift
        if not (b & 0x80):
            return value, offset
        shift += 7
        if shift > 70:
            raise ValueError("protobuf varint is too long")
    raise ValueError("truncated protobuf varint")


def _protobuf_fields(data: bytes) -> Iterator[tuple[int, int, object]]:
    i = 0
    while i < len(data):
        key, i = _read_varint(data, i)
        field_no, wire = key >> 3, key & 7
        if field_no <= 0:
            raise ValueError("invalid protobuf field number")
        if wire == 0:
            value, i = _read_varint(data, i)
            yield field_no, wire, value
        elif wire == 1:
            if i + 8 > len(data):
                raise ValueError("truncated protobuf fixed64")
            yield field_no, wire, data[i:i + 8]
            i += 8
        elif wire == 2:
            length, i = _read_varint(data, i)
            end = i + length
            if end > len(data):
                raise ValueError("truncated protobuf bytes")
            yield field_no, wire, data[i:end]
            i = end
        elif wire == 5:
            if i + 4 > len(data):
                raise ValueError("truncated protobuf fixed32")
            yield field_no, wire, data[i:i + 4]
            i += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")


def _p_string(value: object) -> str | None:
    if not isinstance(value, (bytes, bytearray)):
        return None
    try:
        text = bytes(value).decode("utf-8", errors="replace").strip()
        return text or None
    except Exception:
        return None


def _parse_trip_descriptor(data: bytes) -> dict:
    out: dict[str, object] = {}
    for field, wire, value in _protobuf_fields(data):
        if wire == 2 and field == 1:
            out["trip_id"] = _p_string(value)
        elif wire == 2 and field == 2:
            out["start_time"] = _p_string(value)
        elif wire == 2 and field == 3:
            out["start_date"] = _p_string(value)
        elif wire == 2 and field == 5:
            out["route_id"] = _p_string(value)
        elif wire == 0 and field == 6:
            out["direction_id"] = int(value)
    return out


def _parse_vehicle_descriptor(data: bytes) -> dict:
    out: dict[str, object] = {}
    for field, wire, value in _protobuf_fields(data):
        if wire != 2:
            continue
        if field == 1:
            out["id"] = _p_string(value)
        elif field == 2:
            out["label"] = _p_string(value)
        elif field == 3:
            out["license_plate"] = _p_string(value)
    return out


def _parse_position(data: bytes) -> dict:
    out: dict[str, float] = {}
    for field, wire, value in _protobuf_fields(data):
        if wire == 5 and isinstance(value, (bytes, bytearray)):
            number = struct.unpack("<f", bytes(value))[0]
            if field == 1:
                out["lat"] = float(number)
            elif field == 2:
                out["lon"] = float(number)
            elif field == 3:
                out["bearing"] = float(number)
            elif field == 5:
                out["speed"] = float(number)
    return out


def _occupancy_name(value: int | None) -> str | None:
    names = {
        0: "EMPTY",
        1: "MANY_SEATS_AVAILABLE",
        2: "FEW_SEATS_AVAILABLE",
        3: "STANDING_ROOM_ONLY",
        4: "CRUSHED_STANDING_ROOM_ONLY",
        5: "FULL",
        6: "NOT_ACCEPTING_PASSENGERS",
        7: "NO_DATA_AVAILABLE",
        8: "NOT_BOARDABLE",
    }
    return names.get(value) if value is not None else None


def _parse_vehicle_position(data: bytes) -> dict:
    out: dict[str, object] = {}
    for field, wire, value in _protobuf_fields(data):
        if field == 1 and wire == 2:
            out["trip"] = _parse_trip_descriptor(bytes(value))
        elif field == 2 and wire == 2:
            out["position"] = _parse_position(bytes(value))
        elif field == 5 and wire == 0:
            out["timestamp"] = int(value)
        elif field == 7 and wire == 2:
            out["stop_id"] = _p_string(value)
        elif field == 8 and wire == 2:
            out["vehicle"] = _parse_vehicle_descriptor(bytes(value))
        elif field == 9 and wire == 0:
            out["occupancy"] = int(value)
    return out


def parse_gtfsrt_payload(payload: bytes) -> list[Vehicle]:
    """Parse BODS GTFS-RT FeedMessage vehicle positions.

    The uploaded BODS AVL OpenAPI contract documents `/api/v1/gtfsrtdatafeed/`
    as the endpoint returning all vehicles in GTFS-RT protobuf format.
    """
    latest: dict[str, Vehicle] = {}
    for field, wire, value in _protobuf_fields(payload):
        if field != 2 or wire != 2:
            continue  # FeedMessage.entity
        entity_id: str | None = None
        vehicle_pos: dict | None = None
        for ef, ew, ev in _protobuf_fields(bytes(value)):
            if ef == 1 and ew == 2:
                entity_id = _p_string(ev)
            elif ef == 4 and ew == 2:
                vehicle_pos = _parse_vehicle_position(bytes(ev))
        if not vehicle_pos:
            continue

        position = vehicle_pos.get("position") if isinstance(vehicle_pos.get("position"), dict) else {}
        lat = position.get("lat")
        lon = position.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        if not (49.0 <= float(lat) <= 61.5 and -9.5 <= float(lon) <= 3.5):
            continue

        trip = vehicle_pos.get("trip") if isinstance(vehicle_pos.get("trip"), dict) else {}
        desc = vehicle_pos.get("vehicle") if isinstance(vehicle_pos.get("vehicle"), dict) else {}
        route = str(trip.get("route_id") or "").strip() or None
        trip_id = str(trip.get("trip_id") or "").strip() or None
        vehicle_ref = str(desc.get("id") or desc.get("label") or entity_id or trip_id or "unknown").strip()
        label = str(desc.get("label") or "").strip() or None
        stamp = vehicle_pos.get("timestamp")
        try:
            recorded_at = datetime.fromtimestamp(int(stamp), tz=timezone.utc) if stamp else datetime.now(timezone.utc)
        except (TypeError, ValueError, OSError):
            recorded_at = datetime.now(timezone.utc)

        bus_name = f"Bus {route}" if route else (label or "Bus")
        subtitle_bits = []
        if label and label != vehicle_ref:
            subtitle_bits.append(label)
        # Not the trip id: "Trip VJe088e715bc03…" means nothing to anyone, and
        # it showed on buses whose destination had not been looked up yet.
        subtitle = " • ".join(subtitle_bits) or "DfT BODS GTFS-RT"

        bus = Vehicle(
            id=f"bus:{vehicle_ref}",
            type="bus",
            name=bus_name,
            subtitle=subtitle,
            lat=float(lat),
            lon=float(lon),
            route=route,
            status="Live GPS",
            speed=position.get("speed") if isinstance(position.get("speed"), (int, float)) else None,
            speed_unit="m/s" if isinstance(position.get("speed"), (int, float)) else None,
            position_method="gps",
            position_label="Live GPS from DfT BODS GTFS-RT",
            source="DfT Bus Open Data Service",
            source_id=entity_id or vehicle_ref,
            vehicle_ref=vehicle_ref,
            journey_ref=trip_id,
            bearing=position.get("bearing") if isinstance(position.get("bearing"), (int, float)) else None,
            occupancy=_occupancy_name(vehicle_pos.get("occupancy") if isinstance(vehicle_pos.get("occupancy"), int) else None),
            next_location=str(vehicle_pos.get("stop_id") or "").strip() or None,
            last_updated=recorded_at,
        )
        # The same bus listed twice is one bus: keep the newer. Two far apart
        # are two buses: GTFS-RT names no operator, and operators reuse fleet
        # numbers (a 4555 in Hinckley, another in Liverpool). Keeping only one
        # made the two take turns on the map and swap routes in the panel.
        same = latest.setdefault(bus.id, [])
        for index, old in enumerate(same):
            if _km(old.lat, old.lon, bus.lat, bus.lon) <= SAME_BUS_KM:
                if bus.last_updated >= old.last_updated:
                    same[index] = bus
                break
        else:
            same.append(bus)

    out: list[Vehicle] = []
    for buses in latest.values():
        for number, bus in enumerate(buses[1:], start=2):
            bus.id = f"{bus.id}~{number}"          # for now: SharedFleetNumbers keeps each one's own
        out.extend(buses)
    return out


def parse_bods_payload(payload: bytes, content_type: str = "") -> list[Vehicle]:
    """Parse BODS GTFS-RT, public bulk ZIP, or raw SIRI-VM."""
    ct = (content_type or "").lower()
    if payload[:4] == b"PK\x03\x04" or "zip" in ct:
        archive = zipfile.ZipFile(io.BytesIO(payload))
        candidates: Iterable[tuple[str, bytes]] = (
            (name, archive.read(name))
            for name in archive.namelist()
            if not name.endswith("/") and name.lower().endswith((".xml", ".siri"))
        )
        latest: dict[str, Vehicle] = {}
        for _, xml_bytes in candidates:
            try:
                for vehicle in parse_siri_vm(xml_bytes):
                    old = latest.get(vehicle.id)
                    if old is None or vehicle.last_updated >= old.last_updated:
                        latest[vehicle.id] = vehicle
            except (ET.ParseError, UnicodeError, ValueError):
                continue
        return list(latest.values())

    stripped = payload.lstrip()
    if stripped.startswith(b"<") or "xml" in ct:
        return parse_siri_vm(payload)

    # BODS GTFS-RT advertises application/bin or application/protobuf. In
    # practice proxies can return octet-stream, so treat any non-XML payload as
    # protobuf and let the parser validate it.
    return parse_gtfsrt_payload(payload)


IDLE_POLL_SECONDS = 60

# Buses that GTFS-RT sends with no trip have no route: the map can only say
# "Bus". BODS' SIRI-VM feed still carries the operator's own line and
# destination for most of them, so ask it for one small area at a time.
SIRI_FILL_SECONDS = 20          # at most one area look-up this often
SIRI_FILL_CELL = 0.5            # degrees: an area is a half-degree square
SIRI_FILL_KEEP = 12 * 60        # how long a looked-up route is trusted
SIRI_FILL_AREA_AGAIN = 6 * 60   # an area is not asked again sooner than this
SIRI_FILL_NEAR_KM = 10.0        # a looked-up bus must be near the live one
SIRI_FILL_TAP_AGAIN = 60        # a tapped bus's area: asked again no sooner than this
SIRI_FILL_TAP_WAIT = 6.0        # how long a tapped bus's panel waits for its area's answer


SAME_BUS_KM = 5.0               # one fleet number listed twice this close together: one bus
SHARED_MATCH_KM = 40.0          # a bus with a shared fleet number keeps its id if it is this near where it was
SHARED_KEEP = 30 * 60           # ... and the id is held for it this long while it is out of the feed


class SharedFleetNumbers:
    """Buses that share a fleet number each keep their own id, poll after poll.

    GTFS-RT ids are "bus:{fleet number}". When two buses have the same number,
    the one that had "bus:4555" keeps it and the other is "bus:4555~2", each
    recognised by where it was last: so neither swaps ids, routes or panels
    with the other, and one followed on the map stays the one followed.
    """

    def __init__(self) -> None:
        self._where: dict[str, dict[str, tuple[float, float, float]]] = {}   # fleet number -> id -> (lat, lon, when)

    def assign(self, vehicles: Iterable[Vehicle], previous=None, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        groups: dict[str, list[Vehicle]] = {}
        for vehicle in vehicles:
            ref = vehicle.vehicle_ref
            if vehicle.type == "bus" and ref and re.sub(r"~\d+$", "", vehicle.id) == f"bus:{ref}":
                groups.setdefault(ref, []).append(vehicle)
        for ref, group in groups.items():
            known = self._where.get(ref)
            if len(group) == 1 and not known:
                continue                                   # the usual case: one bus with this number
            plain = f"bus:{ref}"
            if not known:
                # First seen shared: the bus that had the plain id (where it last was) keeps it.
                held = previous(plain) if previous else None
                known = {plain: (held.lat, held.lon, now)} if getattr(held, "lat", None) is not None else {}
            known = {key: where for key, where in known.items() if now - where[2] < SHARED_KEEP}
            pairs = sorted((_km(bus.lat, bus.lon, where[0], where[1]), index, key)
                           for index, bus in enumerate(group) for key, where in known.items())
            given: dict[int, str] = {}
            for km, index, key in pairs:
                if km <= SHARED_MATCH_KM and index not in given and key not in given.values():
                    given[index] = key
            taken = set(known) | set(given.values())     # a bus missing a poll or two keeps its id held
            for index in range(len(group)):
                if index not in given:
                    number = 1
                    while (key := plain if number == 1 else f"{plain}~{number}") in taken:
                        number += 1
                    given[index] = key
                    taken.add(key)
            for index, bus in enumerate(group):
                bus.id = given[index]
                known[bus.id] = (bus.lat, bus.lon, now)
            self._where[ref] = known
        # Numbers no longer shared (the other bus long gone) go back to the usual case.
        for ref in list(self._where):
            live = {key: where for key, where in self._where[ref].items() if now - where[2] < SHARED_KEEP}
            if not live or set(live) == {f"bus:{ref}"}:
                del self._where[ref]
            else:
                self._where[ref] = live

    @property
    def shared(self) -> int:
        return len(self._where)


def same_ids_as_gtfs(vehicles: Iterable[Vehicle], gtfs_ids: set[str] = frozenset()) -> None:
    """SIRI-VM names a bus "bus:{operator}:{fleet number}", GTFS-RT "bus:{fleet
    number}". Standing in for GTFS-RT, SIRI-VM's buses take GTFS-RT's ids, so
    the same bus is one marker whichever feed sent it (shared fleet numbers are
    then told apart by SharedFleetNumbers, as GTFS-RT's are). Where the two
    feeds write the number differently ("YH75RUW" and "3105_-_YH75_RUW") the
    one GTFS-RT id that shares a fleet number or registration is used."""
    index: dict[str, set[str]] | None = None
    taken: set[str] = set()
    for vehicle in vehicles:
        ref = vehicle.vehicle_ref
        if vehicle.type != "bus" or not ref or ref == "unknown":
            continue
        plain = f"bus:{ref}"
        chosen = plain
        if gtfs_ids and plain not in gtfs_ids:
            if index is None:
                index = {}
                for gtfs_id in gtfs_ids:
                    if gtfs_id.startswith("bus:"):
                        for key in vehicle_ref_keys(re.sub(r"~\d+$", "", gtfs_id[4:])):
                            index.setdefault(key, set()).add(gtfs_id)
            hits = {gtfs_id for key in vehicle_ref_keys(ref) for gtfs_id in index.get(key, ())}
            if len(hits) == 1 and next(iter(hits)) not in taken:
                chosen = next(iter(hits))
        vehicle.id = chosen
        taken.add(chosen)


def vehicle_ref_keys(ref: str | None) -> set[str]:
    """Ways one bus is named across feeds: "3105_-_YH75_RUW" -> itself, 3105, YH75RUW."""
    text = str(ref or "").upper()
    parts = [text, *re.split(r"_-_|\s+-\s+|\s*/\s*", text)]
    keys = {re.sub(r"[^A-Z0-9]", "", part) for part in parts}
    return {key for key in keys if key}


class RouteFill:
    """Route, destination and origin from SIRI-VM for buses GTFS-RT left without one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._known: dict[str, dict] = {}     # vehicle ref key -> what SIRI said
        self._asked: dict[tuple, float] = {}  # area -> when it was last asked
        self.stats = {"asked": 0, "learned": 0, "filled": 0, "failed": 0, "tapped": 0}

    @staticmethod
    def cell_of(lat: float, lon: float) -> tuple[float, float]:
        import math
        return (math.floor(lat / SIRI_FILL_CELL) * SIRI_FILL_CELL,
                math.floor(lon / SIRI_FILL_CELL) * SIRI_FILL_CELL)

    @staticmethod
    def box_of(cell: tuple[float, float]) -> str:
        lat, lon = cell
        return f"{lon:g},{lat:g},{lon + SIRI_FILL_CELL:g},{lat + SIRI_FILL_CELL:g}"

    @classmethod
    def cells_in_view(cls, areas: Iterable[tuple]) -> set[tuple[float, float]]:
        """The areas under the maps people have open: every one a small map
        covers, or for a wide one just the area at its middle."""
        import math
        cells: set[tuple[float, float]] = set()
        for west, south, east, north in areas:
            rows = range(math.floor(south / SIRI_FILL_CELL), math.floor(north / SIRI_FILL_CELL) + 1)
            cols = range(math.floor(west / SIRI_FILL_CELL), math.floor(east / SIRI_FILL_CELL) + 1)
            if len(rows) * len(cols) <= 4:
                cells.update((r * SIRI_FILL_CELL, c * SIRI_FILL_CELL) for r in rows for c in cols)
            else:
                cells.add(cls.cell_of((south + north) / 2, (west + east) / 2))
        return cells

    def next_area(self, vehicles: Iterable[Vehicle], now: float | None = None,
                  areas: Iterable[tuple] = ()) -> tuple[float, float] | None:
        """The area with the most route-less buses not already known, if one is
        due: one on someone's screen before any other. (By count alone, the
        biggest cities won every turn and a town like Hinckley never had one.)"""
        now = time.monotonic() if now is None else now
        counts: dict[tuple, int] = {}
        for vehicle in vehicles:
            if vehicle.route or self.lookup(vehicle, count=False):
                continue
            cell = self.cell_of(vehicle.lat, vehicle.lon)
            counts[cell] = counts.get(cell, 0) + 1
        seen = self.cells_in_view(areas)
        due = [(cell in seen, n, cell) for cell, n in counts.items() if now - self._asked.get(cell, -1e9) >= SIRI_FILL_AREA_AGAIN]
        if not due:
            return None
        return max(due)[2]

    def asked_within(self, cell: tuple[float, float], seconds: float, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            return now - self._asked.get(cell, -1e9) < seconds

    def learn(self, cell: tuple[float, float], siri: list[Vehicle], now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._asked[cell] = now
            learned = self._store_unlocked(siri, now)
        self.stats["asked"] += 1
        self.stats["learned"] += learned
        return learned

    def learn_all(self, siri: list[Vehicle], now: float | None = None) -> int:
        """Every route in a national SIRI-VM download (the feed used when
        GTFS-RT fails): the GTFS-RT polls after it keep the buses' routes, and
        no area with a bus in it needs asking for a while."""
        now = time.monotonic() if now is None else now
        with self._lock:
            for bus in siri:
                self._asked[self.cell_of(bus.lat, bus.lon)] = now
            learned = self._store_unlocked(siri, now)
        self.stats["learned"] += learned
        return learned

    def _store_unlocked(self, siri: list[Vehicle], now: float) -> int:
        learned = 0
        for bus in siri:
            if not bus.route or bus.route == "Bus":
                continue
            # The journey reference too: without one the timetable cannot
            # match the bus to its trip, and its panel has no stops.
            row = {"route": bus.route, "destination": bus.destination, "origin": bus.origin,
                   "operator": bus.operator if bus.operator not in (None, "Unknown operator") else None,
                   "journey_ref": bus.journey_ref, "lat": bus.lat, "lon": bus.lon, "at": now}
            for key in vehicle_ref_keys(bus.vehicle_ref):
                self._known[key] = row
            learned += 1
        # Forget what is too old to trust, and areas long since asked.
        self._known = {k: v for k, v in self._known.items() if now - v["at"] < SIRI_FILL_KEEP}
        self._asked = {k: t for k, t in self._asked.items() if now - t < SIRI_FILL_KEEP}
        return learned

    def lookup(self, vehicle: Vehicle, now: float | None = None, count: bool = True) -> dict | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            for key in sorted(vehicle_ref_keys(vehicle.vehicle_ref), key=len, reverse=True):
                row = self._known.get(key)
                if (row and now - row["at"] < SIRI_FILL_KEEP
                        and _km(vehicle.lat, vehicle.lon, row["lat"], row["lon"]) <= SIRI_FILL_NEAR_KM):
                    return row
        return None

    @staticmethod
    def fill(vehicle: Vehicle, row: dict) -> None:
        vehicle.route = row["route"]
        vehicle.name = f"Bus {row['route']}"
        vehicle.destination = vehicle.destination or row["destination"]
        vehicle.origin = vehicle.origin or row["origin"]
        vehicle.operator = vehicle.operator or row["operator"]
        vehicle.journey_ref = vehicle.journey_ref or row.get("journey_ref")
        if vehicle.destination and not vehicle.subtitle.startswith("To ") and "→" not in vehicle.subtitle:
            vehicle.subtitle = f"To {vehicle.destination}"

    def apply(self, vehicles: Iterable[Vehicle], now: float | None = None) -> int:
        """Give route-less buses the route SIRI-VM reported for them."""
        filled = 0
        for vehicle in vehicles:
            if vehicle.route:
                continue
            row = self.lookup(vehicle, now)
            if not row:
                continue
            self.fill(vehicle, row)
            filled += 1
        self.stats["filled"] += filled
        return filled


def _trip_key(vehicle: Vehicle) -> tuple:
    return vehicle.journey_ref, round(vehicle.lat), round(vehicle.lon)


@lru_cache(maxsize=20000)
def _letters(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _town_key(vehicle: Vehicle, stop: str) -> tuple:
    """One look-up per stop name and area (about 10 km), shared by every bus
    going there: "Nuneaton Bus Station" is found once, not per route."""
    return _letters(stop), round(vehicle.lat, 1), round(vehicle.lon, 1)


class BODSCollector:
    def __init__(self, settings, state):
        self.settings = settings
        self.state = state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "UKActivityRadar/0.8 (BODS consumer)"})
        self._messages_seen = 0
        self._stop_predictions: dict[str, list[dict]] = {}
        self._prediction_lock = threading.RLock()
        self._api_refused_until = 0.0
        self.last_api_error: str | None = None     # why the live API was passed over, kept for the status line
        self._towns_by_destination: dict = {}
        self._trip_labels: dict = {}
        self._learner: threading.Thread | None = None
        self.route_fill = RouteFill()
        self.fleet_numbers = SharedFleetNumbers()
        self._filler: threading.Thread | None = None
        self._fill_at = 0.0
        self._fill_lock = threading.Lock()
        # Buses the last GTFS-RT poll sent with no route: (id, lat, lon).
        self._routeless: list[tuple[str, float, float]] = []
        # The ids each feed published last, so a bus is never on the map twice.
        self._feed_ids: dict[str, set[str]] = {"gtfs": set(), "siri": set()}
        self._last_gtfs_ids: set[str] = set()
        # How often GTFS-RT failed and SIRI-VM stood in, and why it last did.
        self.feed_stats: dict = {"gtfs_polls": 0, "siri_fallbacks": 0, "last_gtfs_error": None}

    @property
    def url(self) -> str:
        if self.settings.bods_api_key:
            return self.settings.bods_api_url
        return self.settings.bods_bulk_url

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="bods-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def _fetch(self) -> tuple[bytes, str, str]:
        """Fetch live buses, preferring GTFS-RT but falling back to bulk SIRI-VM.

        Older UK Activity Radar builds accidentally persisted BODS' metadata
        endpoint in .env. ``settings.bods_api_url`` repairs that automatically.
        If BODS still rejects an API key, the public bulk snapshot is attempted
        so a key/config problem does not unnecessarily remove all buses.
        """
        api_error: Exception | None = None
        # After BODS refuses the key's feeds (403), go straight to the public
        # bulk snapshot for 30 minutes rather than being refused every poll.
        if self.settings.bods_api_key and time.monotonic() >= self._api_refused_until:
            try:
                response = self._session.get(
                    self.settings.bods_api_url,
                    params=self._live_params(),
                    headers={"Accept": "application/x-protobuf, application/octet-stream, */*"},
                    timeout=(10, 60),
                )
                if response.status_code in {401, 403}:
                    raise PermissionError(
                        f"BODS GTFS-RT returned HTTP {response.status_code}; trying the free bulk SIRI-VM snapshot instead."
                    )
                response.raise_for_status()
                return response.content, response.headers.get("content-type", ""), "gtfs-rt"
            except Exception as exc:
                api_error = exc
                self.feed_stats["last_gtfs_error"] = public_error(exc, self.settings.bods_api_key)[:160]

            # GTFS-RT and SIRI-VM are separate BODS products. An outage in the
            # matched feed must not force us onto the legacy download page.
            try:
                return self._fetch_siri()
            except Exception as exc:
                if "403" in str(api_error) and "403" in str(exc):
                    self._api_refused_until = time.monotonic() + 1800
                self.last_api_error = (f"GTFS-RT: {public_error(api_error, self.settings.bods_api_key)}; "
                                       f"SIRI-VM: {public_error(exc, self.settings.bods_api_key)}")[:240]
                api_error = RuntimeError(
                    f"GTFS-RT failed ({public_error(api_error, self.settings.bods_api_key)}); "
                    f"SIRI-VM failed ({public_error(exc, self.settings.bods_api_key)})"
                )

        try:
            response = self._session.get(
                self.settings.bods_bulk_url,
                headers={"Accept": "application/zip, application/xml, */*"},
                timeout=(10, 90),
            )
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "html" in content_type.lower() or response.content.lstrip().lower().startswith(b"<!doctype html"):
                raise RuntimeError("BODS bulk endpoint returned an HTML page instead of bus data")
            return response.content, content_type, "bulk-siri"
        except Exception as bulk_exc:
            if api_error is not None:
                raise RuntimeError(
                    f"GTFS-RT failed ({public_error(api_error, self.settings.bods_api_key)}); "
                    f"bulk fallback also failed ({public_error(bulk_exc)})"
                ) from bulk_exc
            raise

    def _live_params(self) -> dict:
        """The key, and the area: BODS refuses an unfiltered national request (403)."""
        params = {"api_key": self.settings.bods_api_key}
        box = str(getattr(self.settings, "bods_bounding_box", "") or "").strip()
        if box:
            params["boundingBox"] = box
        return params

    def _fetch_siri(self) -> tuple[bytes, str, str]:
        """Fetch BODS' independent national SIRI-VM representation.

        GTFS-RT is normally smaller and remains the primary feed. BODS can,
        however, return a successful but empty GTFS-RT snapshot while its raw
        SIRI-VM aggregation is still populated. Keeping this second official
        representation prevents a partial BODS incident from blanking entire
        cities such as Birmingham.
        """
        if not self.settings.bods_api_key:
            raise RuntimeError("BODS SIRI-VM fallback needs an API key")
        response = self._session.get(
            getattr(
                self.settings,
                "bods_siri_url",
                "https://data.bus-data.dft.gov.uk/api/v1/datafeed/",
            ),
            params=self._live_params(),
            headers={"Accept": "application/xml, text/xml, */*"},
            timeout=(10, 90),
        )
        response.raise_for_status()
        return response.content, response.headers.get("content-type", ""), "siri-vm"

    # Set by the app: vehicle -> {"route", "destination", "via", "operator"} from the timetable.
    trip_label = None
    # Set by the app: vehicle -> the town of its destination stop, or None.
    destination_town = None
    TOWN_LOOKUPS_PER_POLL = 300

    LABEL_LOOKUPS_PER_POLL = 3000
    route_name = None          # set by the app: GTFS route id -> route number

    def label_from_timetable(self, vehicles: list[Vehicle], *, lookups: bool = True) -> None:
        """Route number, destination, via and towns for live buses.

        GTFS-RT gives a route id ("17345") and no destination; the timetable
        trip gives "4", "Leicester" and "via Blaby", and the stops' towns say
        which "Bus Station". With lookups=False only what is already known is
        applied: the poll never waits on a timetable or the town look-ups,
        which run afterwards in the background (`learn_in_background`).
        """
        from ..bus_towns import with_town
        trip_budget, town_budget = self.LABEL_LOOKUPS_PER_POLL, self.TOWN_LOOKUPS_PER_POLL
        trips, towns = self._trip_labels, self._towns_by_destination

        looked = 0

        def pause() -> None:
            # Background look-ups give way to people opening buses (one CPU).
            nonlocal looked
            looked += 1
            if lookups:
                time.sleep(0.004)

        def label_of(vehicle: Vehicle):
            nonlocal trip_budget
            key = _trip_key(vehicle)
            if key not in trips:
                if not lookups or self.trip_label is None or trip_budget <= 0:
                    return None
                trip_budget -= 1
                pause()
                try:
                    trips[key] = self.trip_label(vehicle)
                except Exception:
                    trips[key] = None
                if len(trips) > 80000:
                    trips.clear()
            return trips.get(key)

        def town_of(vehicle: Vehicle, stop: str | None) -> str | None:
            nonlocal town_budget
            if not stop or not vehicle.route:
                return None
            key = _town_key(vehicle, stop)
            if key not in towns:
                if not lookups or self.destination_town is None or town_budget <= 0:
                    return None
                town_budget -= 1
                pause()
                try:
                    towns[key] = self.destination_town(vehicle, stop)
                except Exception:
                    towns[key] = None
                if len(towns) > 80000:
                    towns.clear()
            return towns.get(key)

        for vehicle in vehicles:
            # The route number straight away, from the timetables' route list.
            if self.route_name is not None and vehicle.route and vehicle.position_label == "Live GPS from DfT BODS GTFS-RT":
                try:
                    short = self.route_name(vehicle.route)
                except Exception:
                    short = None
                if short and short != vehicle.route:
                    vehicle.route = short
                    vehicle.name = f"Bus {short}"
            if vehicle.journey_ref and not (vehicle.destination and vehicle.via):
                label = label_of(vehicle)
                if label:
                    if label.get("route") and (not vehicle.route or vehicle.position_label == "Live GPS from DfT BODS GTFS-RT"):
                        vehicle.route = label["route"]
                        vehicle.name = f"Bus {label['route']}"
                    vehicle.destination = vehicle.destination or label.get("destination")
                    vehicle.via = vehicle.via or label.get("via")
                    if vehicle.destination and (vehicle.subtitle.startswith("Trip ") or " • Trip " in vehicle.subtitle
                                                or vehicle.subtitle == "DfT BODS GTFS-RT"):
                        vehicle.subtitle = f"To {vehicle.destination}" + (f" via {vehicle.via}" if vehicle.via else "")
            if not vehicle.destination:
                continue
            town = town_of(vehicle, vehicle.destination)
            if town:
                vehicle.destination_town = town
            start = town_of(vehicle, vehicle.origin)
            if vehicle.origin and vehicle.subtitle == f"{vehicle.origin} → {vehicle.destination}" and (town or start):
                # "Nuneaton Bus Station → Co-operative Store, Nuneaton": which bus station, both ends.
                vehicle.subtitle = f"{with_town(vehicle.origin, start) or vehicle.origin} → {with_town(vehicle.destination, town) or vehicle.destination}"

    def fill_routes_in_background(self, vehicles: list[Vehicle]) -> None:
        """Ask SIRI-VM, one area at a time, for buses GTFS-RT sent with no route."""
        if not self.settings.bods_api_key or (self._filler and self._filler.is_alive()):
            return
        now = time.monotonic()
        if now - self._fill_at < SIRI_FILL_SECONDS:
            return
        cell = self.route_fill.next_area(vehicles, now, bus_interest.areas())
        if cell is None:
            return
        self._fill_at = now
        self._filler = threading.Thread(target=self._fill_area, args=(cell,), name="bods-route-fill", daemon=True)
        self._filler.start()

    def fill_for(self, vehicle: Vehicle, wait: float = SIRI_FILL_TAP_WAIT) -> Vehicle:
        """A bus someone has tapped that the feed sent with no route: its area
        is asked now, not when its turn comes, so its panel can show its route
        and stops. Gives back the bus with what was found (and stores it)."""
        if vehicle.type != "bus" or vehicle.route or not self.settings.bods_api_key:
            return vehicle
        row = self.route_fill.lookup(vehicle)
        if row is None:
            cell = RouteFill.cell_of(vehicle.lat, vehicle.lon)
            if not self.route_fill.asked_within(cell, SIRI_FILL_TAP_AGAIN):
                self.route_fill.stats["tapped"] += 1
                asker = threading.Thread(target=self._fill_area, args=(cell,), name="bods-route-tap", daemon=True)
                asker.start()
                asker.join(wait)
                row = self.route_fill.lookup(vehicle)
        if row is None:
            return vehicle
        filled = vehicle.model_copy()
        RouteFill.fill(filled, row)
        self.state.upsert(filled, owned=True)
        return filled

    def _fill_area(self, cell: tuple[float, float]) -> None:
        # One area asked at a time: a tapped bus's area waits for the one in hand.
        with self._fill_lock:
            if self.route_fill.asked_within(cell, 15):
                return                          # just answered (a tap and its turn together)
            self._ask_area(cell)

    def _ask_area(self, cell: tuple[float, float]) -> None:
        try:
            response = self._session.get(
                getattr(self.settings, "bods_siri_url", "https://data.bus-data.dft.gov.uk/api/v1/datafeed/"),
                params={"api_key": self.settings.bods_api_key, "boundingBox": RouteFill.box_of(cell)},
                headers={"Accept": "application/xml, text/xml, */*"},
                timeout=(10, 30),
            )
            response.raise_for_status()
            payload = response.content
            siri = parse_bods_payload(payload, response.headers.get("content-type", ""))
            self.route_fill.learn(cell, siri)
            self._fill_live(cell)
        except Exception:
            # Not asked again for a while: a failing area must not be retried every poll.
            self.route_fill.learn(cell, [])
            self.route_fill.stats["failed"] += 1

    def _fill_live(self, cell: tuple[float, float]) -> int:
        """The buses on the map in an area just asked get their routes now, not
        at the next poll: someone opening the map over Hinckley saw "Bus" on
        every bus until then."""
        get = getattr(self.state, "get", None)
        if get is None:
            return 0
        filled = 0
        for vehicle_id, lat, lon in list(self._routeless):
            if RouteFill.cell_of(lat, lon) != cell:
                continue
            vehicle = get(vehicle_id)
            if vehicle is None or vehicle.type != "bus" or vehicle.route:
                continue
            row = self.route_fill.lookup(vehicle)
            if row is None:
                continue
            RouteFill.fill(vehicle, row)
            self.state.upsert(vehicle, owned=True)
            filled += 1
        self.route_fill.stats["filled"] += filled
        return filled

    def _drop_the_other_feeds_buses(self, fresh: list[Vehicle], feed: str) -> int:
        """When the feed changes (GTFS-RT fails and SIRI-VM stands in, or GTFS-RT
        is back), a bus the other feed published under another id is removed:
        it was on the map twice, one marker under the other, for the 15
        minutes a bus is kept."""
        ids = {vehicle.id for vehicle in fresh}
        other = "siri" if feed == "gtfs" else "gtfs"
        gone = self._feed_ids[other] - ids
        remove = getattr(self.state, "remove", None)
        if remove is not None:
            for vehicle_id in gone:
                remove(vehicle_id)
        self._feed_ids[other] = set()
        self._feed_ids[feed] = ids
        if feed == "gtfs":
            self._last_gtfs_ids = ids
        return len(gone)

    def _something_to_learn(self, vehicle: Vehicle) -> bool:
        if vehicle.journey_ref and not (vehicle.destination and vehicle.via) and _trip_key(vehicle) not in self._trip_labels:
            return True
        return bool(vehicle.route and any(stop and _town_key(vehicle, stop) not in self._towns_by_destination
                                          for stop in (vehicle.destination, vehicle.origin)))

    def learn_in_background(self, vehicles: list[Vehicle]) -> None:
        """Look up labels and towns for buses not yet known, off the poll thread."""
        if (self.trip_label is None and self.destination_town is None) or (self._learner and self._learner.is_alive()):
            return
        # Only the buses with something to learn, each copied as it is reached:
        # a copy of the whole fleet was held for as long as the look-ups took.
        unknown = [vehicle for vehicle in vehicles if self._something_to_learn(vehicle)]
        if not unknown:
            return
        copies = (vehicle.model_copy() for vehicle in unknown)
        self._learner = threading.Thread(target=self.label_from_timetable, args=(copies,), name="bods-labels", daemon=True)
        self._learner.start()

    def _last_error(self) -> str:
        source = self.state.source("bods")
        return str(getattr(source, "message", "") or "")

    def retry_after(self, failures: int, error: str = "") -> float:
        """Seconds before trying again after `failures` failed polls in a row.

        Each failed poll tries GTFS-RT, then the national SIRI-VM feed, then
        the bulk archive (tens of MB). Repeating that every 15 s while BODS
        refuses us (403) keeps the refusal going, so back off: 30 s doubling
        to 15 min, and at least 5 min once BODS has said 403.
        """
        wait = min(900.0, 30.0 * 2 ** max(0, failures - 1))
        if "403" in error:
            wait = max(wait, 300.0)
        return wait

    def _update_predictions(self, rows: list[dict]) -> None:
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            ref = str(row.get("stop_ref") or "").strip()
            if not ref:
                continue
            grouped.setdefault(ref, []).append(row)
        for values in grouped.values():
            values.sort(key=lambda x: x.get("expected") or "")
        with self._prediction_lock:
            self._stop_predictions = grouped

    def predictions_for_stop(self, stop_ref: str, limit: int = 10) -> list[dict]:
        ref = str(stop_ref or "").strip()
        if not ref:
            return []
        now = datetime.now(timezone.utc)
        with self._prediction_lock:
            rows = [dict(x) for x in self._stop_predictions.get(ref, [])]
        out=[]
        for row in rows:
            try:
                expected=datetime.fromisoformat(str(row.get("expected")).replace("Z","+00:00"))
                if expected.tzinfo is None: expected=expected.replace(tzinfo=timezone.utc)
                if expected < now - timedelta(minutes=2): continue
                row["minutes"]=max(0,int((expected-now).total_seconds()//60))
            except Exception:
                pass
            out.append(row)
        return out[:max(1,min(50,int(limit)))]

    def _run(self) -> None:
        source_mode = "gtfs-rt" if self.settings.bods_api_key else "bulk-siri"
        source_label = "BODS GTFS-RT API" if self.settings.bods_api_key else "BODS public bulk SIRI-VM"
        self.state.set_source(SourceStatus(
            name="bods", enabled=True, connected=False, mode="connecting",
            message=f"Connecting to {source_label}…",
        ))

        last_mode = source_mode
        failures = 0
        while not self._stop.is_set():
            started = time.monotonic()
            failed = False
            try:
                payload, content_type, used_mode = self._fetch()
                last_mode = used_mode
                if used_mode in {"gtfs-rt", "siri-vm"}:
                    self.last_api_error = None
                vehicles = parse_bods_payload(payload, content_type)
                # A national feed with zero vehicles is not a credible quiet
                # period. Try BODS' raw SIRI-VM API before publishing an empty
                # snapshot or leaving old regional clusters on the map.
                if not vehicles and used_mode == "gtfs-rt":
                    self.feed_stats["last_gtfs_error"] = "GTFS-RT sent no buses"
                    payload, content_type, used_mode = self._fetch_siri()
                    vehicles = parse_bods_payload(payload, content_type)
                    if not vehicles:
                        raise RuntimeError("BODS returned empty GTFS-RT and SIRI-VM snapshots")
                predictions = parse_siri_predictions_from_payload(payload, content_type)
                # An empty successful snapshot must clear predictions removed
                # upstream (for example after a journey cancellation).
                self._update_predictions(predictions)
                now = datetime.now(timezone.utc)
                fresh = [v for v in vehicles if (now - v.last_updated).total_seconds() <= self.settings.bods_max_age_seconds]
                if used_mode == "gtfs-rt":
                    self.feed_stats["gtfs_polls"] += 1
                else:
                    if used_mode == "siri-vm":
                        self.feed_stats["siri_fallbacks"] += 1
                    # The routes it carries, for the GTFS-RT polls after it.
                    self.route_fill.learn_all(fresh)
                    same_ids_as_gtfs(fresh, self._last_gtfs_ids)
                self.fleet_numbers.assign(fresh, getattr(self.state, "get", None))
                # Only what is already known: publishing buses never waits on look-ups.
                self.label_from_timetable(fresh, lookups=False)
                # Route numbers SIRI-VM gave for buses GTFS-RT sent without one.
                if used_mode == "gtfs-rt":
                    self.route_fill.apply(fresh)
                    self._routeless = [(v.id, v.lat, v.lon) for v in fresh if not v.route]
                for vehicle in fresh:
                    # Parsed fresh this poll; the learner below works on its own copies.
                    self.state.upsert(vehicle, owned=True)
                self._drop_the_other_feeds_buses(fresh, "gtfs" if used_mode == "gtfs-rt" else "siri")
                self.learn_in_background(fresh)
                if used_mode == "gtfs-rt" and bus_interest.watched():
                    self.fill_routes_in_background(fresh)

                self._messages_seen += len(fresh)
                stale = len(vehicles) - len(fresh)
                mb = len(payload) / 1024 / 1024
                if not vehicles:
                    self.state.set_source(SourceStatus(
                        name="bods", enabled=True, connected=True, mode="ready",
                        message=f"BODS source verified but no current bus positions were parsed • {mb:.2f} MB response",
                        last_message_at=now,
                        messages_seen=self._messages_seen,
                    ))
                else:
                    self.state.set_source(SourceStatus(
                        name="bods", enabled=True, connected=True, mode="live" if fresh else "ready",
                        message=(
                            f"Live GPS • {len(fresh):,} current buses • "
                            f"{'GTFS-RT API' if used_mode == 'gtfs-rt' else 'SIRI-VM API fallback' if used_mode == 'siri-vm' else 'bulk SIRI-VM fallback'}"
                            + (f" (GTFS-RT: {self.feed_stats['last_gtfs_error']})" if used_mode == "siri-vm" and self.feed_stats["last_gtfs_error"] else "")
                            + f" • {mb:.1f} MB • poll {self.settings.bods_poll_seconds if used_mode == 'gtfs-rt' else max(60, self.settings.bods_poll_seconds)}s"
                            + (f" • {stale:,} stale ignored" if stale else "")
                            # Why the live API was not used: refused key, outage, timeout.
                            + (f" • API: {self.last_api_error}" if used_mode == "bulk-siri" and self.last_api_error else "")
                        ),
                        last_message_at=now,
                        messages_seen=self._messages_seen,
                        movements_mapped=len(fresh),
                        movements_unmapped=0,
                    ))
            except Exception as exc:
                failed = True
                failures += 1
                previous = self.state.source("bods")
                self.state.set_source(SourceStatus(
                    name="bods", enabled=True, connected=False, mode="error",
                    message=f"BODS error: {public_error(exc, self.settings.bods_api_key)}",
                    messages_seen=previous.messages_seen if previous else self._messages_seen,
                    movements_mapped=previous.movements_mapped if previous else 0,
                ))

            # Let go of this poll's download and parsed buses before waiting:
            # held through the wait they were ~24,000 Vehicles (half of them
            # stale) and 3.7 MB of protobuf, beside the live ones in state.
            payload = vehicles = fresh = predictions = None
            elapsed = time.monotonic() - started
            # Avoid downloading the national bulk SIRI archive every 15s when
            # an installation has no BODS key. GTFS-RT remains genuinely live.
            poll_seconds = self.settings.bods_poll_seconds if last_mode == "gtfs-rt" else max(60, self.settings.bods_poll_seconds)
            if not bus_interest.watched():
                # Nobody looking at buses: once a minute (3.6 MB a poll) is plenty.
                poll_seconds = max(poll_seconds, IDLE_POLL_SECONDS)
                bus_interest.stats["polls_idle"] += 1
            else:
                bus_interest.stats["polls_full"] += 1
            wait = max(5.0, poll_seconds - elapsed)
            if failed:
                wait = self.retry_after(failures, str(exc_text) if (exc_text := self._last_error()) else "")
            else:
                failures = 0
            self._stop.wait(wait)
