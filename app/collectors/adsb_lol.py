from __future__ import annotations

import re
import threading
from math import asin, ceil, cos, radians, sin, sqrt
from datetime import datetime, timedelta, timezone

import requests

from ..error_safety import public_error
from ..models import SourceStatus, Vehicle


# Conservative patterns aimed at UK public-service/SAR aviation. This is not a
# general aircraft tracker; the map should only surface obviously relevant
# callsigns rather than mislabel ordinary flights.
_CALLSIGN_PATTERNS = (
    re.compile(r"^CG\d{2,4}$"),
    re.compile(r"^COASTG?U?ARD"),
    re.compile(r"^BRITISHRESCUE"),
    re.compile(r"^RESCUE"),
    re.compile(r"^SAR\d*"),
    re.compile(r"^HELIMED"),
    re.compile(r"^AIRAMB"),
    # Current HM Coastguard/Bristow operational callsigns are commonly seen
    # as SRD/SRG + digits on ADS-B rather than literal RESCUE callsigns.
    re.compile(r"^SR[DG]\d"),
)

_COASTGUARD_REG = re.compile(r"^G-(?:MCG|RES|UAS)[A-Z]$", re.I)

_INTERESTING_CALLSIGN = re.compile(r"^(?:RRR|RFR|ASCOT|NATO|BAF|VAMP|TARTN|CNV|IAM|MMF|DUKE|JIGSAW|RCH|QID|NOH|RRR)\w*", re.I)

# Common ICAO aircraft designators seen in UK SAR/HEMS/public-service flying.
# ADSB.lol normally supplies the designator in ``t``; keeping a small local map
# makes the card useful immediately, while licensed reference imagery can
# provide a fuller/airframe-specific model where available.
_TYPE_NAMES = {
    "S92": "Sikorsky S-92",
    "AW18": "Leonardo AW189",
    "A169": "Leonardo AW169",
    "EC35": "Airbus H135 / EC135",
    "EC45": "Airbus H145 / EC145",
    "AS65": "Airbus AS365 Dauphin",
    "S76": "Sikorsky S-76",
    "B412": "Bell 412",
    "B429": "Bell 429",
    "B407": "Bell 407",
    "EC30": "Airbus H130 / EC130",
    "EC55": "Airbus H155 / EC155",
    "P68": "Vulcanair P.68",
    "DA42": "Diamond DA42",
    "PC12": "Pilatus PC-12",
    # Military types that are commonly visible over the UK.  These are ICAO
    # designators, not guesses from the callsign.
    "AH64": "Boeing AH-64 Apache",
    "H64": "Boeing AH-64 Apache",
    "H47": "Boeing CH-47 Chinook",
    "EUFI": "Eurofighter Typhoon",
    "F35": "Lockheed Martin F-35 Lightning II",
    "A400": "Airbus A400M Atlas",
    "C17": "Boeing C-17 Globemaster III",
    "K35R": "Boeing KC-135R Stratotanker",
    "C30J": "Lockheed Martin C-130J Hercules",
    "C130": "Lockheed Martin C-130 Hercules",
    "TEX2": "Beechcraft T-6 Texan II",
    "E50P": "Embraer Phenom 100",
    "HAWK": "BAE Systems Hawk",
    "P8": "Boeing P-8 Poseidon",
    "R135": "Boeing RC-135 Rivet Joint",
    "E3TF": "Boeing E-3 Sentry AWACS",
    "E3CF": "Boeing E-3 Sentry AWACS",
    "V22": "Bell Boeing V-22 Osprey",
    "A159": "Leonardo AW159 Wildcat",
    "EH10": "Leonardo Merlin / EH101",
    "AS32": "Airbus Puma / AS332",
    # Common passenger aircraft. These codes are ICAO type designators
    # published by ADS-B, so resolving them is deterministic rather than an
    # inference from the callsign.
    "B38M": "Boeing 737 MAX 8",
    "B39M": "Boeing 737 MAX 9",
    "B37M": "Boeing 737 MAX 7",
    "B738": "Boeing 737-800",
    "B737": "Boeing 737-700",
    "A20N": "Airbus A320neo",
    "A21N": "Airbus A321neo",
    "A319": "Airbus A319",
    "A320": "Airbus A320",
    "A321": "Airbus A321",
    "E190": "Embraer E190",
    "E195": "Embraer E195",
    "AT76": "ATR 72-600",
    "DH8D": "De Havilland Canada Dash 8-400",
    "A318": "Airbus A318",
    "E170": "Embraer E170",
    "E75L": "Embraer E175",
    "E75S": "Embraer E175",
    "E290": "Embraer E190-E2",
    "E295": "Embraer E195-E2",
    "BCS1": "Airbus A220-100",
    "BCS3": "Airbus A220-300",
    "CRJ9": "Bombardier CRJ900",
    "AT75": "ATR 72-500",
    "AT45": "ATR 42-500",
    "B752": "Boeing 757-200",
    "B763": "Boeing 767-300",
    "B764": "Boeing 767-400",
    "B772": "Boeing 777-200",
    "B77L": "Boeing 777-200LR",
    "B77W": "Boeing 777-300ER",
    "B788": "Boeing 787-8",
    "B789": "Boeing 787-9",
    "B78X": "Boeing 787-10",
    "B744": "Boeing 747-400",
    "B748": "Boeing 747-8",
    "A332": "Airbus A330-200",
    "A333": "Airbus A330-300",
    "A338": "Airbus A330-800neo",
    "A339": "Airbus A330-900neo",
    "A359": "Airbus A350-900",
    "A35K": "Airbus A350-1000",
    "A388": "Airbus A380",
    "A306": "Airbus A300-600",
    "A3ST": "Airbus Beluga",
    "A337": "Airbus BelugaXL",
    # Business jets, often the most interesting thing overhead at night.
    "GLF5": "Gulfstream G550",
    "GLF6": "Gulfstream G650",
    "GL5T": "Bombardier Global 5000",
    "GLEX": "Bombardier Global Express",
    "GL7T": "Bombardier Global 7500",
    "CL35": "Bombardier Challenger 350",
    "CL60": "Bombardier Challenger 600",
    "C68A": "Cessna Citation Latitude",
    "C56X": "Cessna Citation Excel",
    "FA7X": "Dassault Falcon 7X",
    "FA8X": "Dassault Falcon 8X",
    "F900": "Dassault Falcon 900",
    "PC24": "Pilatus PC-24",
    "LJ45": "Learjet 45",
}

_AIRLINE_CALLSIGNS = {
    "RYR": "Ryanair", "EZY": "easyJet", "BAW": "British Airways",
    "SHT": "British Airways", "LOG": "Loganair", "EXS": "Jet2",
    "TOM": "TUI Airways", "VIR": "Virgin Atlantic", "WZZ": "Wizz Air",
    "EIN": "Aer Lingus", "KLM": "KLM", "AFR": "Air France",
    "DLH": "Lufthansa", "UAL": "United Airlines", "AAL": "American Airlines",
}

_AIRCRAFT_CATEGORIES = {
    "A1": "Light aircraft", "A2": "Small aircraft", "A3": "Large aircraft",
    "A4": "High-vortex aircraft", "A5": "Heavy aircraft", "A6": "High-performance aircraft",
    "A7": "Helicopter / rotorcraft", "B1": "Glider", "B2": "Balloon / airship",
    "B3": "Skydiving aircraft", "B4": "Ultralight aircraft", "B6": "Uncrewed aircraft",
    "B7": "Space vehicle", "C1": "Emergency vehicle", "C2": "Airport service vehicle",
    "C3": "Fixed obstruction", "C4": "Obstruction cluster", "C5": "Line obstruction",
}

_SQUAWK_EMERGENCIES = {
    "7500": "Unlawful interference alert",
    "7600": "Radio failure alert",
    "7700": "General emergency alert",
}

# A provider may retain an aircraft after its final position report. Do not
# put that historical coordinate back onto a map presented as live.
AIRCRAFT_REPORT_MAX_AGE_SECONDS = 180


def _callsign(row: dict) -> str:
    """What it calls itself. A transponder with none set sends "@@@@@@@@": that is no name."""
    text = str(row.get("flight") or row.get("callsign") or "").strip()
    return text if any(ch.isalnum() for ch in text) else ""


def _position_age_seconds(row: dict) -> float:
    return max(0.0, _num(row.get("seen_pos")) or 0.0)

_FRIENDLY_AIRFRAME_PATTERNS = (
    (re.compile(r"\b(?:AH-?64|H64|APACHE)\b", re.I), "Boeing AH-64 Apache"),
    (re.compile(r"\b(?:CH-?47|H47|CHINOOK)\b", re.I), "Boeing CH-47 Chinook"),
    (re.compile(r"\b(?:EUROFIGHTER|TYPHOON|EUFI)\b", re.I), "Eurofighter Typhoon"),
    (re.compile(r"\b(?:F-?35|LIGHTNING II)\b", re.I), "Lockheed Martin F-35 Lightning II"),
    (re.compile(r"\b(?:A400M?|ATLAS)\b", re.I), "Airbus A400M Atlas"),
    (re.compile(r"\b(?:C-?17|GLOBEMASTER)\b", re.I), "Boeing C-17 Globemaster III"),
    (re.compile(r"\b(?:C-?130J?|HERCULES|C30J)\b", re.I), "Lockheed Martin C-130 Hercules"),
    (re.compile(r"\b(?:E-?3|SENTRY|AWACS)\b", re.I), "Boeing E-3 Sentry AWACS"),
    (re.compile(r"\b(?:P-?8|POSEIDON)\b", re.I), "Boeing P-8 Poseidon"),
    (re.compile(r"\b(?:RC-?135|RIVET JOINT|R135)\b", re.I), "Boeing RC-135 Rivet Joint"),
    (re.compile(r"\b(?:V-?22|OSPREY)\b", re.I), "Bell Boeing V-22 Osprey"),
    (re.compile(r"\b(?:AW159|WILDCAT|A159)\b", re.I), "Leonardo AW159 Wildcat"),
    (re.compile(r"\b(?:MERLIN|EH-?101|EH10)\b", re.I), "Leonardo Merlin / EH101"),
    (re.compile(r"\bHAWK\b", re.I), "BAE Systems Hawk"),
)


def _type_name(code: str | None) -> str | None:
    value = str(code or "").strip().upper()
    return _TYPE_NAMES.get(value)


def _airframe_identity(row: dict) -> tuple[str | None, str | None]:
    """Return the ICAO designator and the provider's airframe description.

    In readsb/ADSB.lol payloads ``t`` is the ICAO aircraft designator, while
    ``type`` describes how the address was received (for example
    ``adsb_icao``).  Treating the latter as an airframe type discarded the
    useful ``desc`` field and left real special aircraft unclassified.
    """
    designator = str(row.get("t") or "").strip().upper() or None
    description = str(row.get("desc") or "").strip() or None
    context = " ".join(str(row.get(key) or "") for key in ("t", "desc", "ownOp", "flight", "callsign"))
    for pattern, friendly_name in _FRIENDLY_AIRFRAME_PATTERNS:
        if pattern.search(context):
            # Keep a provider description when it is already more specific
            # (for example "EUROFIGHTER TYPHOON FGR4").  The friendly name is
            # the fallback for terse designator-only records such as H47.
            return designator, description if description and pattern.search(description) else friendly_name
    if designator == "A332" and re.search(r"ROYAL AIR FORCE|VOYAGER|KC[23]", context, re.I):
        return designator, "Airbus Voyager KC2/KC3 tanker"
    return designator, _type_name(designator) or description


def _aircraft_operator(callsign: str | None, provider_owner: str | None) -> str | None:
    owner = str(provider_owner or "").strip()
    if owner:
        return owner
    prefix = re.sub(r"[^A-Z0-9]", "", str(callsign or "").upper())[:3]
    return _AIRLINE_CALLSIGNS.get(prefix)


def _aircraft_details(row: dict) -> dict:
    """Normalise useful readsb/FlyItaly telemetry without inventing values."""
    squawk = str(row.get("squawk") or row.get("sqk") or "").strip() or None
    raw_emergency = str(row.get("emergency") or "").strip()
    emergency = _SQUAWK_EMERGENCIES.get(squawk or "")
    if not emergency and raw_emergency and raw_emergency.lower() not in {"none", "no", "0"}:
        emergency = raw_emergency.replace("_", " ").strip().title()
    category_code = str(row.get("category") or "").strip().upper()
    dbflags = int(_num(row.get("dbFlags")) or 0)
    flags = [label for bit, label in ((1, "Military"), (2, "Notable"), (4, "PIA"), (8, "LADD")) if dbflags & bit]
    position_code = str(row.get("type") or "").strip().lower()
    position_source = {
        "adsb_icao": "ADS-B", "adsb_icao_nt": "ADS-B", "adsr_icao": "ADS-R",
        "tisb_icao": "TIS-B", "mlat": "MLAT", "mode_s": "Mode S",
    }.get(position_code, position_code.upper().replace("_", " ") if position_code else None)
    route = row.get("route") if isinstance(row.get("route"), dict) else {}
    origin = route.get("from_iata") or route.get("from")
    destination = route.get("to_iata") or route.get("to")
    route_count = _num(route.get("count"))
    nav_modes = row.get("nav_modes") if isinstance(row.get("nav_modes"), list) else None
    return {
        "origin": str(origin).strip().upper() if origin else None,
        "destination": str(destination).strip().upper() if destination else None,
        "aircraft_category": _AIRCRAFT_CATEGORIES.get(category_code, category_code or None),
        "squawk": squawk,
        "emergency": emergency,
        "vertical_rate_fpm": _num(row.get("baro_rate") if row.get("baro_rate") is not None else row.get("geom_rate")),
        "indicated_airspeed_kt": _num(row.get("ias")),
        "true_airspeed_kt": _num(row.get("tas")),
        "mach": _num(row.get("mach")),
        "heading": _num(row.get("true_heading") if row.get("true_heading") is not None else row.get("mag_heading")),
        "selected_altitude_ft": _num(row.get("nav_altitude_mcp") if row.get("nav_altitude_mcp") is not None else row.get("nav_altitude_fms")),
        "selected_heading": _num(row.get("nav_heading")),
        "navigation_modes": ([str(mode).strip().lower() for mode in nav_modes if str(mode).strip()] or None) if nav_modes is not None else None,
        "wind_direction": _num(row.get("wd")),
        "wind_speed_kt": _num(row.get("ws")),
        "outside_air_temp_c": _num(row.get("oat")),
        "roll_deg": _num(row.get("roll")),
        "aircraft_route_count": int(route_count) if route_count is not None else None,
        "aircraft_route_last_day": str(route.get("last_day") or "").strip() or None,
        "position_source": position_source,
        "aircraft_flags": flags or None,
    }


def _aircraft_status(row: dict, details: dict) -> str:
    if details.get("emergency"):
        return str(details["emergency"])
    if str(row.get("alt_baro") or "").strip().lower() == "ground":
        return "On ground"
    return "Airborne"

# Big and rare airliners spotters travel for (ICAO designators): A380, 747s,
# Dreamlifter, An-124, Belugas, Il-76, 777-9, four-engined A340s, MD-11.
RARE_AIRLINER_TYPES = frozenset({
    "A388", "B741", "B742", "B743", "B744", "B748", "B74S", "BLCF", "A124", "A3ST", "A337",
    "IL76", "B779", "A342", "A343", "A345", "A346", "MD11",
})


def _is_interesting_aircraft(row: dict) -> bool:
    if str(row.get("t") or "").strip().upper() in RARE_AIRLINER_TYPES:
        return True
    call = str(row.get("flight") or row.get("callsign") or "").strip().upper().replace(" ", "")
    dbflags = _num(row.get("dbFlags")) or 0
    # ADSB.lol/readsb convention: bit 0 marks military. Callsign fallback catches
    # common military/special-flight identities without turning this into a general plane tracker.
    return bool((int(dbflags) & 1) or (call and _INTERESTING_CALLSIGN.search(call)))

def parse_interesting_aircraft_response(
    payload: dict, *, now: datetime | None = None, source_name: str = "ADSB.lol"
) -> tuple[list[Vehicle], int]:
    now = now or datetime.now(timezone.utc)
    aircraft = payload.get("ac") or payload.get("aircraft") or []
    out: dict[str, Vehicle] = {}
    total = 0
    if not isinstance(aircraft, list):
        return [], 0
    offsets = _pressure_offsets(aircraft)
    for row in aircraft:
        if not isinstance(row, dict):
            continue
        total += 1
        callsign = _callsign(row)
        reg = str(row.get("r") or row.get("reg") or "").strip() or None
        if _is_public_service(callsign, reg) or not _is_interesting_aircraft(row):
            continue
        lat, lon = _num(row.get("lat")), _num(row.get("lon"))
        if lat is None or lon is None or not (48.0 <= lat <= 62.5 and -13.5 <= lon <= 5.0):
            continue
        seen_pos = _position_age_seconds(row)
        if seen_pos > AIRCRAFT_REPORT_MAX_AGE_SECONDS:
            continue
        updated = now - timedelta(seconds=seen_pos)
        hex_id = str(row.get("hex") or row.get("icao") or callsign or "unknown").strip().lower()
        model, model_name = _airframe_identity(row)
        owner = _aircraft_operator(callsign, row.get("ownOp"))
        details = _aircraft_details(row)
        gs = _num(row.get("gs")); track = _num(row.get("track"))
        altitude_ft = _altitude_ft(row, offsets)
        bits = [x for x in (reg, model_name or model, f"{altitude_ft:.0f} ft" if altitude_ft is not None else None) if x]
        v = Vehicle(
            id=f"aircraft:{hex_id}", type="aircraft", name=callsign or reg or f"Special aircraft {hex_id.upper()}",
            subtitle=" • ".join(bits) or "Military / special-interest aircraft", lat=lat, lon=lon,
            operator=owner or "Military / special-interest aircraft", status=_aircraft_status(row, details), speed=gs, speed_unit="kt" if gs is not None else None,
            position_method="gps", position_label=f"ADS-B / MLAT position from {source_name}", source=source_name, source_id=hex_id,
            vehicle_ref=reg, aircraft_type_code=model, aircraft_model=model_name, altitude_ft=altitude_ft,
            identity_label=model_name or model or reg,
            identity_confidence="type" if (model_name or model) else ("exact" if reg else "unresolved"),
            identity_explanation=("Aircraft type published by the live ADS-B feed." if (model_name or model) else ("Registration published by the live ADS-B feed; aircraft type is unresolved." if reg else "The live feed did not publish an aircraft type or registration.")),
            bearing=track, interesting=True, last_updated=updated,
            **details,
        )
        old = out.get(v.id)
        if old is None or v.last_updated >= old.last_updated:
            out[v.id] = v
    return list(out.values()), total


def _is_public_service(callsign: str | None, registration: str | None) -> bool:
    call = (callsign or "").strip().upper().replace(" ", "")
    reg = (registration or "").strip().upper()
    return bool((call and any(p.search(call) for p in _CALLSIGN_PATTERNS)) or _COASTGUARD_REG.match(reg))


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# Sea level above the WGS84 ellipsoid, in metres (EGM96 geoid, public domain),
# on a 1° grid over the British Isles: rows 49°N to 61°N, columns 11°W to 3°E.
# ADS-B geometric altitude is GPS height above the ellipsoid, and sea level
# here sits 41 to 60 m (135 to 200 ft) above it.
_GEOID_M = (
    (58.2, 57.6, 56.0, 55.0, 53.9, 52.8, 51.7, 50.8, 50.4, 49.1, 48.3, 47.0, 45.5, 44.6, 44.7),
    (59.1, 58.4, 57.6, 56.1, 54.9, 53.8, 52.9, 52.0, 50.2, 48.0, 46.2, 45.0, 45.0, 44.9, 44.6),
    (59.5, 59.0, 57.8, 56.1, 54.8, 54.5, 54.0, 52.9, 50.6, 48.1, 46.1, 45.3, 44.9, 44.4, 44.7),
    (59.4, 58.4, 57.8, 56.5, 55.7, 54.5, 54.0, 53.9, 51.9, 49.2, 47.8, 46.3, 45.4, 44.5, 44.1),
    (60.0, 58.5, 57.5, 56.9, 55.9, 55.8, 54.6, 54.6, 52.8, 50.8, 48.5, 46.4, 45.0, 44.1, 42.9),
    (59.4, 58.8, 58.2, 57.5, 56.9, 56.3, 55.3, 53.9, 52.6, 51.1, 48.1, 45.8, 44.0, 42.7, 41.4),
    (56.1, 57.9, 58.4, 57.6, 57.2, 55.8, 55.1, 54.4, 53.0, 50.9, 48.3, 46.2, 44.4, 43.0, 42.5),
    (55.8, 56.8, 57.8, 58.1, 57.1, 55.8, 55.0, 54.0, 52.2, 50.0, 48.1, 46.7, 45.2, 44.6, 43.8),
    (55.9, 55.8, 57.7, 58.1, 57.0, 55.6, 54.9, 53.7, 52.3, 50.1, 48.5, 47.3, 46.4, 45.5, 44.2),
    (55.6, 55.7, 58.1, 57.3, 57.1, 55.9, 55.2, 52.8, 50.3, 49.0, 48.6, 47.8, 47.1, 45.8, 44.7),
    (55.5, 56.2, 55.3, 55.4, 56.5, 55.9, 54.5, 53.6, 52.5, 50.5, 48.5, 46.9, 46.7, 46.0, 45.0),
    (56.6, 55.5, 55.6, 55.6, 55.4, 55.4, 54.2, 53.7, 52.9, 51.0, 49.2, 48.2, 47.4, 46.8, 45.4),
    (58.8, 58.2, 58.1, 57.0, 56.6, 55.4, 53.2, 51.7, 50.7, 51.0, 50.6, 49.5, 47.7, 47.0, 46.0),
)


def _sea_level_ft(lat: float, lon: float) -> float:
    """Height of sea level above the GPS ellipsoid here, in feet."""
    y = min(max(lat - 49.0, 0.0), 12.0)
    x = min(max(lon + 11.0, 0.0), 14.0)
    r, c = min(int(y), 11), min(int(x), 13)
    fy, fx = y - r, x - c
    g = _GEOID_M
    top = g[r][c] + (g[r][c + 1] - g[r][c]) * fx
    bottom = g[r + 1][c] + (g[r + 1][c + 1] - g[r + 1][c]) * fx
    return (top + (bottom - top) * fy) * 3.28084


# Near the ground a plane's height is shown above the sea, as pilots fly it
# there (QNH). Higher up it stays the standard-pressure altitude, the flight
# levels every tracker shows. Between the two it blends, so nothing jumps.
TRUE_ALTITUDE_BELOW_FT = 5000
FLIGHT_LEVELS_ABOVE_FT = 8000
# Planes low enough that the gap between their pressure and GPS heights is
# the day's air pressure, not the temperature of the air above.
PRESSURE_SAMPLE_BELOW_FT = 6000
# Air pressure moves pressure altitude by 1,500 ft at most (960 to 1,050 hPa);
# a bigger gap is a bad GPS height.
PRESSURE_OFFSET_LIMIT_FT = 2000


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _own_pressure_offset(row: dict) -> float | None:
    baro, geom = _num(row.get("alt_baro")), _num(row.get("alt_geom"))
    lat, lon = _num(row.get("lat")), _num(row.get("lon"))
    if baro is None or geom is None or lat is None or lon is None:
        return None
    offset = baro - (geom - _sea_level_ft(lat, lon))
    return offset if abs(offset) <= PRESSURE_OFFSET_LIMIT_FT else None


def _pressure_offsets(aircraft: list):
    """How far pressure altitude reads above the true height near each plane.

    On a low-pressure day pressure altitude reads high: at 990 hPa a plane
    rolling down Heathrow's runway reads about 700 ft. The gap is the same for
    every plane in the same air, so it is taken from the low planes nearby
    that send a GPS height too (the middle of them, so one bad GPS height
    cannot skew it), and then corrects the planes that only send pressure
    altitude, such as those placed by multilateration, as well.
    """
    cells: dict[tuple[int, int], list[float]] = {}
    for row in aircraft:
        if not isinstance(row, dict):
            continue
        baro = _num(row.get("alt_baro"))
        offset = _own_pressure_offset(row) if baro is not None and baro <= PRESSURE_SAMPLE_BELOW_FT else None
        if offset is not None:
            cells.setdefault((int(_num(row["lat"]) // 1), int(_num(row["lon"]) // 1)), []).append(offset)
    everywhere = [o for offsets in cells.values() for o in offsets]
    overall = _median(everywhere) if len(everywhere) >= 3 else None
    nearby: dict[tuple[int, int], float | None] = {}

    def near(row: dict) -> float | None:
        lat, lon = _num(row.get("lat")), _num(row.get("lon"))
        if lat is not None and lon is not None:
            cell = (int(lat // 1), int(lon // 1))
            if cell not in nearby:
                around = [o for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in cells.get((cell[0] + dy, cell[1] + dx), ())]
                nearby[cell] = _median(around) if len(around) >= 3 else None
            if nearby[cell] is not None:
                return nearby[cell]
        own = _own_pressure_offset(row)
        return own if own is not None else overall

    return near


def _altitude_ft(row: dict, offsets=None) -> float | None:
    """A plane's height in feet; None on the ground or when none was sent.

    readsb sends alt_baro as a number or "ground". 0 is a real reading (a
    runway near sea level, or Birmingham on a high-pressure day), so it must
    not fall through to the geometric altitude, as `alt_baro or alt_geom` did.
    Below 8,000 ft it is corrected for the day's air pressure (see
    _pressure_offsets), fully below 5,000 ft.
    """
    baro = row.get("alt_baro")
    if isinstance(baro, str) and baro.strip().lower() == "ground":
        return None
    value = _num(baro)
    if value is None:
        geom, lat, lon = _num(row.get("alt_geom")), _num(row.get("lat")), _num(row.get("lon"))
        if geom is None or lat is None or lon is None:
            return geom
        return float(max(0, round(geom - _sea_level_ft(lat, lon))))
    if value >= FLIGHT_LEVELS_ABOVE_FT:
        return value
    offset = (offsets or _own_pressure_offset)(row)
    if offset is None:
        return value
    share = min(1.0, (FLIGHT_LEVELS_ABOVE_FT - value) / (FLIGHT_LEVELS_ABOVE_FT - TRUE_ALTITUDE_BELOW_FT))
    return float(max(0, round(value - share * offset)))


def parse_adsb_response(
    payload: dict, *, now: datetime | None = None, source_name: str = "ADSB.lol"
) -> tuple[list[Vehicle], int]:
    now = now or datetime.now(timezone.utc)
    aircraft = payload.get("ac") or payload.get("aircraft") or []
    out: dict[str, Vehicle] = {}
    total = 0
    if not isinstance(aircraft, list):
        return [], 0
    offsets = _pressure_offsets(aircraft)
    for row in aircraft:
        if not isinstance(row, dict):
            continue
        total += 1
        callsign = _callsign(row)
        reg = str(row.get("r") or row.get("reg") or "").strip() or None
        if not _is_public_service(callsign, reg):
            continue
        lat, lon = _num(row.get("lat")), _num(row.get("lon"))
        if lat is None or lon is None or not (48.0 <= lat <= 62.5 and -13.5 <= lon <= 5.0):
            continue
        seen_pos = _position_age_seconds(row)
        if seen_pos > AIRCRAFT_REPORT_MAX_AGE_SECONDS:
            continue
        updated = now - timedelta(seconds=seen_pos)
        hex_id = str(row.get("hex") or row.get("icao") or callsign or "unknown").strip().lower()
        model, model_name = _airframe_identity(row)
        owner = _aircraft_operator(callsign, row.get("ownOp"))
        details = _aircraft_details(row)
        gs = _num(row.get("gs"))
        track = _num(row.get("track"))
        altitude_ft = _altitude_ft(row, offsets)
        bits = [x for x in (reg, model_name or model, f"{altitude_ft:.0f} ft" if altitude_ft is not None else None) if x]
        subtitle = " • ".join(bits) or "Public-service aircraft"
        is_coastguard = bool(reg and _COASTGUARD_REG.match(reg)) or callsign.upper().replace(" ", "").startswith(("SRD", "SRG", "BRITISHRESCUE", "RESCUE", "CG"))
        display_name = (f"HM Coastguard {reg}" if is_coastguard and reg else (callsign or reg or f"SAR {hex_id.upper()}"))
        v = Vehicle(
            id=f"sar:{hex_id}",
            type="sar",
            name=display_name,
            subtitle=subtitle,
            lat=lat,
            lon=lon,
            operator="HM Coastguard" if is_coastguard else (owner or ("UK HEMS / public-service aircraft" if "HELIMED" in callsign.upper() else "Public-service/SAR aircraft")),
            status=_aircraft_status(row, details),
            speed=gs,
            speed_unit="kt" if gs is not None else None,
            position_method="gps",
            position_label=f"ADS-B / MLAT position from {source_name}",
            source=source_name,
            source_id=hex_id,
            vehicle_ref=reg,
            aircraft_type_code=model,
            aircraft_model=model_name,
            identity_label=model_name or model or reg,
            identity_confidence="type" if (model_name or model) else ("exact" if reg else "unresolved"),
            identity_explanation=("Aircraft type published by the live ADS-B feed." if (model_name or model) else ("Registration published by the live ADS-B feed; aircraft type is unresolved." if reg else "The live feed did not publish an aircraft type or registration.")),
            altitude_ft=altitude_ft,
            bearing=track,
            interesting=True,
            last_updated=updated,
            **details,
        )
        old = out.get(v.id)
        if old is None or v.last_updated >= old.last_updated:
            out[v.id] = v
    return list(out.values()), total


def parse_nearby_aircraft_response(
    payload: dict, *, now: datetime | None = None, source_name: str = "ADSB.lol"
) -> tuple[list[Vehicle], int]:
    """Parse every positioned aircraft for the explicit nearby-aircraft tool.

    The background collector remains deliberately limited to military, rescue
    and other special-interest traffic.  A user asking "what is above me?" is
    different: the useful answer includes ordinary commercial aircraft too.
    """
    now = now or datetime.now(timezone.utc)
    aircraft = payload.get("ac") or payload.get("aircraft") or []
    out: dict[str, Vehicle] = {}
    total = 0
    if not isinstance(aircraft, list):
        return [], 0
    offsets = _pressure_offsets(aircraft)
    for row in aircraft:
        if not isinstance(row, dict):
            continue
        total += 1
        lat, lon = _num(row.get("lat")), _num(row.get("lon"))
        if lat is None or lon is None or not (48.0 <= lat <= 62.5 and -13.5 <= lon <= 5.0):
            continue
        callsign = _callsign(row)
        reg = str(row.get("r") or row.get("reg") or "").strip() or None
        hex_id = str(row.get("hex") or row.get("icao") or callsign or reg or "").strip().lower()
        if not hex_id:
            continue
        model, model_name = _airframe_identity(row)
        owner = _aircraft_operator(callsign, row.get("ownOp"))
        details = _aircraft_details(row)
        seen_pos = _position_age_seconds(row)
        if seen_pos > AIRCRAFT_REPORT_MAX_AGE_SECONDS:
            continue
        updated = now - timedelta(seconds=seen_pos)
        altitude = _altitude_ft(row, offsets)
        identity = callsign or reg or f"Aircraft {hex_id.upper()}"
        facts = [value for value in (reg, model_name or model, owner) if value]
        out[f"aircraft:{hex_id}"] = Vehicle(
            id=f"aircraft:{hex_id}", type="aircraft", name=identity,
            subtitle=" • ".join(facts) or "Nearby live aircraft",
            lat=lat, lon=lon, operator=owner, status=_aircraft_status(row, details),
            speed=_num(row.get("gs")), speed_unit="kt",
            position_method="gps", position_label=f"Nearby ADS-B / MLAT position from {source_name}",
            source=source_name, source_id=hex_id, vehicle_ref=reg,
            aircraft_type_code=model, aircraft_model=model_name,
            identity_label=model_name or model or reg,
            identity_confidence="type" if (model_name or model) else ("exact" if reg else "unresolved"),
            identity_explanation=("Aircraft type published by the live ADS-B feed." if (model_name or model) else ("Registration published by the live ADS-B feed; aircraft type is unresolved." if reg else "The live feed did not publish an aircraft type or registration.")),
            altitude_ft=altitude, bearing=_num(row.get("track")),
            interesting=_is_interesting_aircraft(row), last_updated=updated,
            **details,
        )
    return list(out.values()), total


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_km = 6371.0088
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    return 2 * radius_km * asin(sqrt(a))


class ADSBLolSARCollector:
    """Low-rate UK SAR/special-aircraft collector.

    ADSB.lol's public point API can legitimately return HTTP 429 when several
    large point queries are fired back-to-back. Older Radar builds queried all
    four UK coverage circles every minute, creating a burst. This collector
    intentionally polls ONE region per interval, rotates around the country,
    caches the other recent regions, and honours Retry-After on 429 responses.
    """

    def __init__(self, settings, state):
        self.settings = settings
        self.state = state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "UKActivityRadar/1.4.0 (open ADS-B consumer)"})
        self._seen = 0
        self._point_index = 0
        self._region_cache: dict[
            int,
            tuple[list[Vehicle], list[Vehicle], list[Vehicle], int, datetime, str],
        ] = {}
        self._nearby_lock = threading.Lock()
        self._nearby_cache: dict[
            tuple[float, float, int], tuple[datetime, list[Vehicle], int, str]
        ] = {}
        self._nearby_inflight: dict[tuple[float, float, int], threading.Event] = {}
        self._provider_lock = threading.Lock()
        self._provider_cooldown_until: dict[str, datetime] = {}

    def _point_providers(self) -> list[tuple[str, str, dict[str, str]]]:
        """Return providers in preference order without exposing credentials.

        FlyItalyADSB is enabled only when its server-side key exists. Its Free
        plan explicitly permits commercial product use and carries enough
        quota for a cached public lookup. ADSB.lol remains the open ODbL
        fallback; an optional key is sent when configured.
        """
        providers: list[tuple[str, str, dict[str, str]]] = []
        fly_key = str(getattr(self.settings, "flyitaly_adsb_api_key", "") or "").strip()
        if fly_key:
            providers.append((
                "FlyItalyADSB",
                str(self.settings.flyitaly_adsb_base_url).rstrip("/"),
                {"X-Api-Key": fly_key},
            ))
        lol_headers: dict[str, str] = {}
        lol_key = str(getattr(self.settings, "adsb_lol_api_key", "") or "").strip()
        if lol_key:
            lol_headers["x-api-key"] = lol_key
        lol_base = str(self.settings.adsb_lol_base_url).rstrip("/")
        if not lol_base.endswith("/v2"):
            lol_base = f"{lol_base}/v2"
        providers.append(("ADSB.lol", lol_base, lol_headers))
        return providers

    def _fetch_point_payload(
        self,
        lat: float,
        lon: float,
        radius_nm: int,
        *,
        timeout,
        fallback_after_timeout: bool = True,
    ) -> tuple[dict, str]:
        last_error: Exception | None = None
        for source_name, base_url, headers in self._point_providers():
            now = datetime.now(timezone.utc)
            with self._provider_lock:
                cooldown_until = self._provider_cooldown_until.get(source_name)
            if cooldown_until is not None and cooldown_until > now:
                remaining = max(1, round((cooldown_until - now).total_seconds()))
                last_error = requests.HTTPError(
                    f"{source_name} is cooling down after a rate limit ({remaining}s remaining)"
                )
                continue
            # FlyItaly's native v2 response adds observed routes and uses a
            # kilometre radius. Keep the ADSBx-compatible /point path for an
            # explicitly configured compatibility URL and for ADSB.lol.
            if source_name == "FlyItalyADSB" and "/api/aircraft/v2" not in base_url:
                radius_km = max(1, ceil(radius_nm * 1.852))
                url = f"{base_url}/lat/{lat}/lon/{lon}/dist/{radius_km}?with=route"
            else:
                url = f"{base_url}/point/{lat}/{lon}/{radius_nm}"
            try:
                response = self._session.get(url, timeout=timeout, headers=headers or None)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError(f"{source_name} returned an invalid payload")
                with self._provider_lock:
                    self._provider_cooldown_until.pop(source_name, None)
                return payload, source_name
            except requests.Timeout:
                # An interactive lookup has a strict browser deadline. Trying
                # a second provider after a full timeout would guarantee that
                # the browser gives up before the server can return its useful
                # retained fallback. Background refreshes may still fail over.
                if not fallback_after_timeout:
                    raise
                last_error = requests.Timeout(f"{source_name} timed out")
            except requests.HTTPError as exc:
                response = getattr(exc, "response", None)
                if getattr(response, "status_code", None) == 429:
                    delay = self._retry_after_seconds(exc, 900)
                    with self._provider_lock:
                        self._provider_cooldown_until[source_name] = (
                            datetime.now(timezone.utc) + timedelta(seconds=delay)
                        )
                last_error = exc
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise RuntimeError("No aircraft point provider is configured")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="adsb-sar", daemon=True)
        self._thread.start()

    # The map shows every aircraft when the whole UK is re-read at least this often.
    ALL_AIRCRAFT_MAX_CYCLE_SECONDS = 240

    def shows_all_aircraft(self) -> bool:
        cycle = len(self.settings.adsb_sar_points) * max(1, int(self.settings.adsb_sar_poll_seconds))
        return bool(getattr(self.settings, "all_aircraft_enabled", True)) and cycle <= self.ALL_AIRCRAFT_MAX_CYCLE_SECONDS

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def _fetch_region(
        self, index: int
    ) -> tuple[list[Vehicle], list[Vehicle], list[Vehicle], int, str]:
        lat, lon, radius = self.settings.adsb_sar_points[index]
        payload, source_name = self._fetch_point_payload(lat, lon, radius, timeout=20)
        nearby, count = parse_nearby_aircraft_response(payload, source_name=source_name)
        rows, _ = parse_adsb_response(payload, source_name=source_name)
        special, _ = parse_interesting_aircraft_response(payload, source_name=source_name)
        if not self.settings.interesting_aircraft_enabled:
            special = []
        return nearby, rows, special, count, source_name

    def fetch_nearby(
        self, lat: float, lon: float, radius_nm: int
    ) -> tuple[list[Vehicle], int, str]:
        """Fetch one small, cached point query for an explicit user request."""
        radius_nm = max(5, min(50, int(radius_nm)))
        key = (round(float(lat), 2), round(float(lon), 2), radius_nm)
        now = datetime.now(timezone.utc)
        with self._nearby_lock:
            cached = self._nearby_cache.get(key)
            # The explicit above-me tool is a live interaction, not the broad
            # low-rate national collector.  A short shared cache keeps public
            # API traffic bounded while allowing aircraft to reconcile often
            # enough for the browser's between-report motion to stay honest.
            if cached and (now - cached[0]).total_seconds() < 30:
                return cached[1], cached[2], cached[3]
            inflight = self._nearby_inflight.get(key)
            if inflight is None:
                inflight = threading.Event()
                self._nearby_inflight[key] = inflight
                owns_request = True
            else:
                owns_request = False
        # Coalesce identical first-load requests without holding the cache lock
        # over network I/O. Followers wait only as long as the provider timeout
        # and then use the completed shared result.
        if not owns_request:
            inflight.wait(timeout=6.25)
            with self._nearby_lock:
                shared = self._nearby_cache.get(key)
            if shared and (datetime.now(timezone.utc) - shared[0]).total_seconds() < 180:
                return shared[1], shared[2], shared[3]
            raise requests.Timeout("Nearby aircraft request is still refreshing")
        # Never hold the cache lock across an internet request. One slow point
        # lookup previously queued every other visitor behind it, which made
        # "Planes overhead" appear frozen under even modest use.
        try:
            try:
                payload, source_name = self._fetch_point_payload(
                    lat,
                    lon,
                    radius_nm,
                    timeout=(2, 3.5),
                    fallback_after_timeout=False,
                )
                rows, checked = parse_nearby_aircraft_response(
                    payload, now=now, source_name=source_name
                )
            except Exception:
                # A recent successful answer is more useful than an empty map
                # during a brief rate limit or timeout. The API route separately
                # falls back to the broad retained UK aircraft feed when this is a
                # visitor's first lookup and no point cache exists yet.
                if cached and (now - cached[0]).total_seconds() < 180:
                    return cached[1], cached[2], cached[3]
                raise
            with self._nearby_lock:
                # Only military, rescue and notable aircraft join the shared map.
                # Everyday light aircraft and airliners found for one visitor's
                # "planes above me" are returned to that visitor only; storing
                # them filled everyone's Aircraft layer with ordinary traffic that
                # then went stale.
                for row in rows:
                    if row.interesting or row.type == "sar" or self.shows_all_aircraft():
                        self.state.upsert(row)
                self._nearby_cache[key] = (now, rows, checked, source_name)
                if len(self._nearby_cache) > 40:
                    oldest = min(self._nearby_cache, key=lambda item: self._nearby_cache[item][0])
                    self._nearby_cache.pop(oldest, None)
            return rows, checked, source_name
        finally:
            with self._nearby_lock:
                current = self._nearby_inflight.pop(key, None)
                if current is not None:
                    current.set()

    def retained_nearby(
        self, lat: float, lon: float, radius_miles: float, *, max_age_minutes: int | None = None
    ) -> tuple[list[Vehicle], str | None]:
        """Return ordinary aircraft retained by the rotating UK snapshots.

        The state store intentionally receives only SAR and special aircraft,
        otherwise the default map becomes an all-aircraft firehose. The point
        cache kept here can still answer an above-me request during a short
        provider outage or rate limit without exposing those rows globally.
        """
        # Ordinary aircraft travel too far to present a broad regional sample
        # as an "above me" position for long. SAR/special state has its own
        # longer continuity window; this fallback is deliberately capped at
        # two minutes so it is better to show no plane than one many miles off.
        ordinary_max_age = 2 if max_age_minutes is None else max(0, max_age_minutes)
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=ordinary_max_age)
        radius_km = max(5.0, float(radius_miles)) * 1.609344
        combined: dict[str, Vehicle] = {}
        sources: set[str] = set()
        # The collector thread replaces one region while API threads may read
        # the retained fallback. Copy the tiny four-region dictionary first so
        # a concurrent refresh cannot invalidate iteration.
        region_snapshots = list(self._region_cache.items())
        for region_index, (nearby, _rows, _special, _total, fetched_at, source_name) in region_snapshots:
            if fetched_at < cutoff:
                continue
            # A fresh regional response is authoritative even when there are
            # no aircraft inside the requested circle.  Report coverage as
            # long as the smaller circle sits wholly inside this provider
            # snapshot; otherwise callers cannot distinguish a valid empty
            # result from an unprimed cache and needlessly wait on the network.
            try:
                region_lat, region_lon, region_radius_nm = self.settings.adsb_sar_points[region_index]
                fully_covered = (
                    _haversine_km(lat, lon, float(region_lat), float(region_lon)) + radius_km
                    <= float(region_radius_nm) * 1.852
                )
            except (IndexError, TypeError, ValueError):
                fully_covered = False
            if fully_covered:
                sources.add(source_name)
            for row in nearby:
                if _haversine_km(lat, lon, float(row.lat), float(row.lon)) > radius_km:
                    continue
                old = combined.get(row.id)
                if old is None or row.last_updated >= old.last_updated:
                    combined[row.id] = row
        rows = sorted(
            combined.values(),
            key=lambda row: _haversine_km(lat, lon, float(row.lat), float(row.lon)),
        )
        source = next(iter(sources)) if len(sources) == 1 else ("Retained aircraft feeds" if sources else None)
        return rows, source

    def _region_max_age_minutes(self) -> int:
        rotation_minutes = (
            max(1, len(self.settings.adsb_sar_points))
            * max(10, int(self.settings.adsb_sar_poll_seconds))
            / 60
        )
        return max(10, ceil(rotation_minutes * 1.5))

    def _cached_snapshot(
        self, *, max_age_minutes: int | None = None
    ) -> tuple[list[Vehicle], list[Vehicle], int]:
        cutoff = datetime.now(timezone.utc) - timedelta(
            minutes=max_age_minutes or self._region_max_age_minutes()
        )
        combined: dict[str, Vehicle] = {}
        interesting: dict[str, Vehicle] = {}
        checked = 0
        expired: list[int] = []
        region_snapshots = list(self._region_cache.items())
        for idx, (_nearby, rows, special, total, fetched_at, _source_name) in region_snapshots:
            if fetched_at < cutoff:
                expired.append(idx)
                continue
            checked += total
            for v in rows:
                old = combined.get(v.id)
                if old is None or v.last_updated >= old.last_updated:
                    combined[v.id] = v
            for v in special:
                old = interesting.get(v.id)
                if old is None or v.last_updated >= old.last_updated:
                    interesting[v.id] = v
        for idx in expired:
            self._region_cache.pop(idx, None)
        return list(combined.values()), list(interesting.values()), checked

    def fetch_once(self) -> tuple[list[Vehicle], list[Vehicle], int]:
        """Diagnostic full-UK fetch with deliberate spacing between regions.

        Normal background operation uses one region per cycle; this method is
        retained for manual tests and spaces calls so it does not recreate the
        old four-request burst.
        """
        combined: dict[str, Vehicle] = {}
        interesting: dict[str, Vehicle] = {}
        total = 0
        for index in range(len(self.settings.adsb_sar_points)):
            _nearby, rows, special, count, _source_name = self._fetch_region(index)
            total += count
            for v in rows:
                old = combined.get(v.id)
                if old is None or v.last_updated >= old.last_updated:
                    combined[v.id] = v
            for v in special:
                old = interesting.get(v.id)
                if old is None or v.last_updated >= old.last_updated:
                    interesting[v.id] = v
            if index + 1 < len(self.settings.adsb_sar_points):
                # ADS-B public APIs commonly protect against bursts. Keep the
                # diagnostic path polite too.
                self._stop.wait(1.25)
        return list(combined.values()), list(interesting.values()), total

    @staticmethod
    def _retry_after_seconds(exc: requests.HTTPError, default: int) -> int:
        response = getattr(exc, "response", None)
        raw = response.headers.get("Retry-After") if response is not None else None
        try:
            return max(30, min(86400, int(float(raw))))
        except (TypeError, ValueError):
            return max(300, min(3600, default * 4))

    def _run(self) -> None:
        point_count = max(1, len(self.settings.adsb_sar_points))
        provider_names = " → ".join(name for name, _url, _headers in self._point_providers())
        self.state.set_source(SourceStatus(
            name="adsb_sar", enabled=True, connected=False, mode="connecting",
            message=f"Connecting to {provider_names} • rotating {point_count} UK coverage regions…",
        ))
        while not self._stop.is_set():
            index = self._point_index % point_count
            try:
                nearby, rows, special, total, source_name = self._fetch_region(index)
                fetched_at = datetime.now(timezone.utc)
                self._region_cache[index] = (
                    nearby, rows, special, total, fetched_at, source_name
                )
                self._point_index = (index + 1) % point_count
                vehicles, all_special, checked = self._cached_snapshot()
                # Every aircraft goes on the map (special ones stand out there),
                # as long as each region is refreshed often enough that an
                # ordinary airliner is not left where it was minutes ago.
                everyone = nearby if self.shows_all_aircraft() else []
                for v in [*everyone, *rows, *special]:
                    self.state.upsert(v)
                self._seen += total
                cycle_seconds = point_count * self.settings.adsb_sar_poll_seconds
                cycle_label = f"{cycle_seconds}s" if cycle_seconds < 90 else f"{round(cycle_seconds / 60)} min"
                self.state.set_source(SourceStatus(
                    name="adsb_sar", enabled=True, connected=True,
                    mode="ready" if not vehicles and not all_special else "live",
                    message=(
                        f"{source_name} verified • region {index + 1}/{point_count} refreshed • "
                        f"{checked:,} recent aircraft records checked • "
                        f"{len(vehicles):,} SAR/HEMS + {len(all_special):,} military/special visible • "
                        f"full UK rotation ≈ {cycle_label}"
                    ),
                    last_message_at=fetched_at,
                    messages_seen=self._seen,
                    movements_mapped=len(vehicles) + len(all_special),
                ))
            except requests.HTTPError as exc:
                status = getattr(exc, "response", None)
                code = getattr(status, "status_code", None)
                if code == 429:
                    delay = self._retry_after_seconds(exc, self.settings.adsb_sar_poll_seconds)
                    vehicles, special, _ = self._cached_snapshot()
                    self.state.set_source(SourceStatus(
                        name="adsb_sar", enabled=True, connected=True, mode="waiting",
                        message=(
                            f"Aircraft provider rate limit reached • retaining {len(vehicles) + len(special)} last verified "
                            f"SAR/special positions • retrying region {index + 1}/{point_count} in {delay}s"
                        ),
                        last_message_at=datetime.now(timezone.utc),
                        messages_seen=self._seen,
                        movements_mapped=len(vehicles) + len(special),
                    ))
                    self._stop.wait(delay)
                    continue
                self.state.set_source(SourceStatus(
                    name="adsb_sar", enabled=True, connected=False, mode="error",
                    message=f"Aircraft feed HTTP error: {code or 'unknown'} • {public_error(exc)}",
                ))
            except Exception as exc:
                self.state.set_source(SourceStatus(
                    name="adsb_sar", enabled=True, connected=False, mode="error",
                    message=f"Aircraft feed error: {public_error(exc)}",
                ))
            self._stop.wait(self.settings.adsb_sar_poll_seconds)
