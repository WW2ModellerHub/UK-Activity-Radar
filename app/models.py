from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, TypeAlias

from pydantic import BaseModel, Field, PrivateAttr

ActivityType = Literal["train", "bus", "vessel", "sar", "aircraft", "rescue", "road", "roadfeature", "incident", "flood", "weather", "earthquake", "river", "tide", "wave", "grid", "airquality", "bike", "space", "satellite", "outage", "gritter", "camera", "other"]
PositionMethod = Literal["gps", "network_report", "estimated", "static", "demo"]
CoolCategory = Literal["air", "rail", "sea", "rescue"]
IdentityConfidence = Literal["exact", "type", "unresolved"]


class _FieldsNotTracked(set):
    """One shared, always-empty stand-in for pydantic's per-row "fields set".

    Pydantic keeps a set of the field names given to each model; nothing here
    reads it (no exclude_unset), and across ~22,000 live vehicles it cost
    ~30 MB. Adds are ignored and copies return the same object.
    """
    __slots__ = ()

    def add(self, _value) -> None: pass
    def update(self, *_values) -> None: pass
    def __copy__(self): return self
    def __deepcopy__(self, _memo): return self
    def __reduce__(self): return (_fields_not_tracked, ())


def _fields_not_tracked() -> "_FieldsNotTracked":
    return FIELDS_NOT_TRACKED


FIELDS_NOT_TRACKED = _FieldsNotTracked()


class Vehicle(BaseModel):
    # Which stored write a copy was taken from (LiveState). Never serialised.
    _state_write: int | None = PrivateAttr(default=None)
    kind: Literal["vehicle"] = "vehicle"
    id: str
    type: ActivityType
    name: str
    subtitle: str = ""
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    operator: str | None = None
    route: str | None = None
    origin: str | None = None
    destination: str | None = None
    headcode: str | None = None
    train_uid: str | None = None
    service_date: str | None = None
    schedule_id: int | None = None
    rail_event_type: str | None = None
    rail_tiploc: str | None = None
    rail_stanox: str | None = None
    train_category: str | None = None
    power_type: str | None = None
    timing_load: str | None = None
    booked_speed: str | None = None
    operating_characteristics: str | None = None
    vehicle_ref: str | None = None
    # Exact unit/vehicle identifiers supplied by the passenger allocation and
    # consist feed. The first item is also exposed as ``vehicle_ref`` for the
    # established rolling-stock reference lookup.
    formation: list[str] | None = None
    journey_ref: str | None = None
    aircraft_type_code: str | None = None
    aircraft_model: str | None = None
    aircraft_category: str | None = None
    squawk: str | None = None
    emergency: str | None = None
    vertical_rate_fpm: float | None = None
    indicated_airspeed_kt: float | None = None
    true_airspeed_kt: float | None = None
    mach: float | None = None
    heading: float | None = None
    selected_altitude_ft: float | None = None
    selected_heading: float | None = None
    navigation_modes: list[str] | None = None
    wind_direction: float | None = None
    wind_speed_kt: float | None = None
    outside_air_temp_c: float | None = None
    roll_deg: float | None = None
    aircraft_route_count: int | None = None
    aircraft_route_last_day: str | None = None
    position_source: str | None = None
    aircraft_flags: list[str] | None = None
    identity_label: str | None = None
    identity_confidence: IdentityConfidence = "unresolved"
    identity_explanation: str | None = None
    altitude_ft: float | None = None
    bearing: float | None = None
    occupancy: str | None = None
    next_location: str | None = None
    next_tiploc: str | None = None
    status: str = "Unknown"
    speed: float | None = None
    speed_unit: str | None = None
    delay_minutes: int | None = None
    position_method: PositionMethod = "estimated"
    position_label: str = "Estimated"
    source: str = "unknown"
    source_id: str | None = None
    tracking_count: int = 0
    interesting: bool = False
    # Server-owned Cool classification. These fields are deliberately additive:
    # older clients may keep using ``interesting`` while newer clients can use a
    # single, explainable priority score instead of duplicating keyword rules.
    cool_category: CoolCategory | None = None
    cool_subtype: str | None = None
    cool_score: int = Field(default=0, ge=0, le=100)
    cool_explanation: str | None = None
    cool_badge: str | None = None
    cool_theme: str | None = None
    cool_icon: str | None = None
    cool_candidate: bool = False
    # True only for a short-lived warm-start row loaded from disk.  It must not
    # be presented as a current live observation until a broker message has
    # replaced it.
    restored_snapshot: bool = False
    # When the railway reported this service finished (TRUST termination, or
    # a matched train reaching its timetabled destination). Later berth steps
    # for the same stock must not bring a finished service back onto the map.
    terminated_at: datetime | None = None
    # When TRUST cancelled the service. It stays visible, struck through,
    # for a few minutes and then leaves the map.
    cancelled_at: datetime | None = None
    # Recent lateness readings, oldest first: {"at", "tiploc", "delay"}.
    # Shows where a delay built up. Kept short (see LiveState.upsert).
    delay_history: list[dict] | None = None
    # The platform reported at the last railway report, and the one booked
    # there; they differ when the train was moved to another platform.
    platform: str | None = None
    booked_platform: str | None = None
    last_updated: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # Optional next-report metadata retained for context. ``next_tiploc`` lets
    # an unresolved Train Describer berth continue onto the following
    # published timing leg without guessing a new geographic location.
    # ``estimate_path`` is
    # built from mapped railway timing points when they are available, allowing
    # the browser to animate between sparse TRUST reports without drawing a
    # single chord across towns or fields.
    via: str | None = None             # a bus's "via" place, from its route name
    destination_town: str | None = None  # the town of a bus's destination stop ("Hinckley")
    reported_lat: float | None = None
    reported_lon: float | None = None
    next_lat: float | None = None
    next_lon: float | None = None
    estimate_path: list[list[float]] | None = None
    estimate_started_at: datetime | None = None
    estimate_due_at: datetime | None = None
    # Seconds of the leg spent speeding up from a stand and braking to a stop (running_profile).
    estimate_accel_s: float = 0.0
    estimate_brake_s: float = 0.0
    # [first lat, first lon, last lat, last lon, share, until epoch ms]: on the leg
    # with these ends, not drawn past `share` of the way until `until` (the next
    # signal berth, learned). Ignored on any other leg or after `until`.
    estimate_cap: list[float] | None = None

    def model_post_init(self, _context) -> None:
        object.__setattr__(self, "__pydantic_fields_set__", FIELDS_NOT_TRACKED)
        # Only what this vehicle has is kept: a bus fills about 30 of the 92
        # fields, and room for the rest was 3.6 KB a copy, with a copy of every
        # vehicle taken many times a minute. Reading an empty one gives the
        # class's None (EMPTY_FIELDS below).
        object.__setattr__(self, "__dict__", {name: value for name, value in self.__dict__.items() if value is not None})

    def model_dump(self, *, exclude_none: bool = False, **options) -> dict:
        """As pydantic's, with the empty fields as None unless they are left out."""
        row = super().model_dump(exclude_none=exclude_none, **options)
        if exclude_none or options.get("include") or options.get("exclude"):
            return row
        return {name: row.get(name) for name in Vehicle.model_fields}

    def __deepcopy__(self, _memo) -> "Vehicle":
        """A copy with lists of its own. What is in them (path points, delay
        readings) is shared: writers replace those, never change them. Copying
        every point of every path was a third of the rail feed's work."""
        copied = self.__copy__()
        values = copied.__dict__
        for name in VEHICLE_LISTS:
            held = values.get(name)
            if held:
                values[name] = held.copy()
        return copied


VEHICLE_LISTS = tuple(name for name, field in Vehicle.model_fields.items() if "list" in str(field.annotation))
EMPTY_FIELDS = tuple(name for name, field in Vehicle.model_fields.items() if not field.is_required() and field.default is None)
for _name in EMPTY_FIELDS:
    setattr(Vehicle, _name, None)


class Event(BaseModel):
    kind: Literal["event"] = "event"
    id: str
    type: ActivityType
    name: str
    subtitle: str = ""
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    category: str = "Event"
    status: str = "Active"
    severity: str | None = None
    road: str | None = None
    direction: str | None = None
    lanes_closed: str | None = None
    reason: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    position_method: PositionMethod = "static"
    position_label: str = "Official event location"
    source: str = "unknown"
    source_id: str | None = None
    official_url: str | None = None
    # Plain facts for travellers, filled by each source: management, cause,
    # delay, lanes, validity periods, works promoter, public comment.
    details: dict | None = None
    # Computed when read (see road_impact.describe): what / where / impact /
    # when / why and whether it is happening now.
    impact: dict | None = None
    news_query: str | None = None
    social_query: str | None = None
    tracking_count: int = 0
    interesting: bool = True
    cool_category: CoolCategory | None = None
    cool_subtype: str | None = None
    cool_score: int = Field(default=0, ge=0, le=100)
    cool_explanation: str | None = None
    cool_badge: str | None = None
    cool_theme: str | None = None
    cool_icon: str | None = None
    cool_candidate: bool = False
    # When this event first reached the server, so the map can mark what is new.
    first_seen: datetime | None = None
    last_updated: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


Activity: TypeAlias = Vehicle | Event


class SourceStatus(BaseModel):
    name: str
    enabled: bool = False
    connected: bool = False
    mode: str = "off"
    message: str = "Not started"
    last_message_at: datetime | None = None
    messages_seen: int = 0
    movements_mapped: int = 0
    movements_unmapped: int = 0
