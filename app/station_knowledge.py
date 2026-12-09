"""Plain facts from the National Rail Knowledgebase station feed (Rail Data Marketplace).

The feed is long and nested (accessibility, staffing, ticket office hours,
toilets, lifts, parking...). This keeps what a traveller asks before going:
can I get to the platform, is anyone there, can I buy a ticket, is there a
toilet, can I park or leave a bike. Only facts the feed states are shown.
"""
from __future__ import annotations

import html
import re
from datetime import datetime

_TAGS = re.compile(r"<[^>]+>")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def plain(value) -> str | None:
    """HTML notes -> one line of text."""
    if value is None:
        return None
    text = html.unescape(_TAGS.sub(" ", str(value)))
    text = " ".join(text.split())
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text or None


def _get(data, *path):
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def hours_on(opening_times, day: str) -> str | None:
    """'05:20–22:30', '24 hours' or 'Closed' for one day, from the feed's opening times."""
    for block in opening_times or []:
        if not isinstance(block, dict) or day not in (block.get("daysOfTheWeek") or []):
            continue
        status = str(block.get("openingStatus") or "")
        if "24" in status:
            return "24 hours"
        if "closed" in status.lower():
            return "Closed"
        periods = [p for p in block.get("openPeriod") or [] if isinstance(p, dict)]
        spans = [f"{str(p.get('startTime') or '')[:5]}–{str(p.get('endTime') or '')[:5]}" for p in periods
                 if p.get("startTime") and p.get("endTime")]
        if spans:
            return ", ".join(spans)
    return None


def _step_free(station: dict) -> tuple[str, str] | None:
    category = str(_get(station, "stationAccessibility", "stepFreeCategory", "category") or "").strip()
    if not category:
        return None
    letter = category[:1].upper()
    meaning = {"A": "Step-free to all platforms", "B": "Step-free to some platforms, or with help",
               "C": "Not step-free"}.get(letter)
    text = category.split(",", 1)[-1].strip() if "," in category else category
    return ("Step-free access", meaning or text[:1].upper() + text[1:])


def facts(station: dict | None, today: datetime | None = None) -> list[tuple[str, str]]:
    """[(label, value)] in the order a traveller asks, only what the feed states."""
    if not isinstance(station, dict):
        return []
    day = (today or datetime.now()).strftime("%A")
    out: list[tuple[str, str]] = []
    step = _step_free(station)
    if step:
        out.append(step)
    staffing = str(station.get("staffingLevel") or "").strip()
    staff_hours = hours_on(_get(station, "staffAssistance", "staffHelp", "openingTimes"), day)
    if staffing:
        out.append(("Staff", staffing + (f" · today {staff_hours}" if staff_hours and staff_hours != "24 hours" else "")))
    office = _get(station, "ticketBuying", "ticketOffice") or {}
    if office.get("available"):
        hours = hours_on(office.get("openingTimes"), day)
        out.append(("Ticket office", f"Open today {hours}" if hours and hours != "Closed" else "Closed today" if hours == "Closed" else "Yes"))
    elif office.get("available") is False:
        out.append(("Ticket office", "None"))
    if _get(station, "ticketBuying", "ticketMachinesAvailable"):
        out.append(("Ticket machines", "Yes"))
    toilets = _get(station, "toiletsAndChanging", "toilets") or {}
    if toilets.get("available"):
        extras = [x for x, flag in (("accessible", toilets.get("accessibleToiletsAvailable")),
                                    ("baby changing", toilets.get("babyChangingAvailable")),
                                    ("Changing Places", toilets.get("changingPlacesToiletsAvailable"))) if flag]
        out.append(("Toilets", "Yes" + (f", including {', '.join(extras)}" if extras else "")))
    elif toilets.get("available") is False:
        out.append(("Toilets", "None"))
    lifts = station.get("lifts") or {}
    if lifts.get("available"):
        count = len([x for x in lifts.get("liftsInfo") or [] if isinstance(x, dict)])
        out.append(("Lifts", f"{count} lift{'s' if count != 1 else ''}" if count else "Yes"))
    if _get(station, "stationAccessibility", "wheelchairsAvailable"):
        out.append(("Wheelchairs", "Available to borrow"))
    if _get(station, "stationAccessibility", "trainRamp", "available"):
        out.append(("Boarding ramp", "Kept at the station"))
    parks = station.get("carParks") or {}
    if parks.get("parkingSpacesAvailable"):
        spaces, accessible = parks.get("numberOfSpaces"), parks.get("numberOfAccessibleSpaces")
        value = f"{spaces:,} spaces" if isinstance(spaces, int) and spaces else "Yes"
        if isinstance(accessible, int) and accessible:
            value += f" ({accessible} accessible)"
        out.append(("Car park", value))
    cycling = station.get("cycling") or {}
    if cycling.get("cycleStorageAvailable"):
        spaces = _get(cycling, "spaces", "numberOfSpaces")
        out.append(("Cycle parking", f"{spaces:,} spaces" + (", sheltered" if cycling.get("sheltered") else "")
                    if isinstance(spaces, int) and spaces else "Yes"))
    if _get(station, "transportLinks", "taxi", "available"):
        out.append(("Taxis", "Taxi rank"))
    if _get(station, "stationFacilities", "wifi", "available"):
        out.append(("Wi-Fi", "Yes"))
    if _get(station, "stationFacilities", "refreshments", "available"):
        out.append(("Food and drink", plain(_get(station, "stationFacilities", "refreshments", "notes")) or "Yes"))
    if _get(station, "loungesAndWaiting", "waitingFacility", "available"):
        out.append(("Waiting room", "Yes"))
    helpline = plain(_get(station, "staffAssistance", "helpline", "operatorContactDetails", "note"))
    if helpline and re.search(r"\d{4}", helpline):
        out.append(("Help line", helpline))
    return out


def replacement_bus_note(station: dict | None) -> str | None:
    """Where replacement buses go from, in the station's own words."""
    if not isinstance(station, dict) or not _get(station, "transportLinks", "replacementBus", "available"):
        return None
    return plain(_get(station, "transportLinks", "replacementBus", "notes"))


def operator(station: dict | None) -> str | None:
    return str(_get(station, "stationOperator", "name") or "").strip() or None if isinstance(station, dict) else None


_SEVERITY = {"severe": 3, "major": 2, "minor": 1, "normal": 0}
_LINK = re.compile(r"""href=["']([^"']+)["']""")


# "Trains between Ely and Cambridge may be delayed", tagged "#Cambridge".
_BETWEEN = re.compile(r"\bbetween ([A-Z][\w'&.-]*(?: [A-Z][\w'&.-]*)*) and ([A-Z][\w'&.-]*(?: [A-Z][\w'&.-]*)*)")
_AT = re.compile(r"\b(?:at|from|to) ([A-Z][\w'&.-]*(?: [A-Z][\w'&.-]*)*)")
_TAG = re.compile(r"#([A-Za-z][\w-]*)")
ELSEWHERE_KM = 50.0


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    import math
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


def _about_elsewhere(text: str, description, here: dict | None, locate) -> bool:
    """A train service message that only names places far from this station.

    National Rail attaches an operator's messages to every station it serves:
    Hinckley showed "Trains between Ely and Cambridge may be delayed" because
    CrossCountry calls at both. Kept when it names this station, or anywhere
    within ELSEWHERE_KM, or when none of its places can be found.
    """
    if not here or locate is None or here.get("lat") is None:
        return False
    name = str(here.get("name") or "").strip().lower()
    if name and name in text.lower():
        return False
    places: list[str] = [p.replace("-", " ") for p in _TAG.findall(str(description or ""))]
    for match in _BETWEEN.finditer(text):
        places += [match.group(1), match.group(2)]
    if not places:
        places = [m.group(1) for m in _AT.finditer(text)]
    point = (float(here["lat"]), float(here["lon"]))
    found = [spot for spot in (locate(place) for place in places) if spot]
    return bool(found) and all(_km(point, spot) > ELSEWHERE_KM for spot in found)


def disruption_items(payload, here: dict | None = None, locate=None) -> list[dict]:
    """Official disruption messages for a station (Disruptions Experience API), plain text.

    [{"category": "Train service", "severity": "Minor", "text": "...", "link": url|None}],
    worst first. Train service problems come before station facilities (a
    broken lift), and the same message is shown once. With ``here`` (the
    station's name, lat, lon) and ``locate`` (place name -> (lat, lon) or
    None), train service messages about somewhere far away are left out.
    """
    if not isinstance(payload, dict):
        return []
    rows, seen = [], set()
    for group in payload.get("incidents") or []:
        for item in (group or {}).get("disruptions") or [] if isinstance(group, dict) else []:
            if isinstance(item, dict):
                rows.append(("Train service", item.get("severity") or item.get("priority") or "Minor",
                             item.get("summary") or item.get("header") or item.get("description"), item))
    for group in payload.get("station_messages") or []:
        for item in (group or {}).get("stationDisruptions") or [] if isinstance(group, dict) else []:
            if isinstance(item, dict):
                rows.append((item.get("category") or "Station", item.get("severity") or "Normal", item.get("summary"), item))
    out = []
    for category, severity, raw, item in rows:
        text = plain(raw)
        if not text or text in seen:
            continue
        seen.add(text)
        if category == "Train service" and _about_elsewhere(text, item.get("description"), here, locate):
            continue
        text = re.sub(r"\s*Latest information can be found in the Disruptions area of the\s*National Rail website\.?", "", text).strip()
        # "More details and the full impact to your journey can be found in the
        # Disruptions area of the National Rail website.": the link says that.
        text = re.sub(r"\s*More details(?: and the full impact to your journey)? can be found (?:in|on) the Disruptions area of the\s*National Rail website\.?", "", text, flags=re.I).strip()
        text = re.sub(r"\s+([.,;:])", r"\1", text)
        text = re.sub(r"\.(?:\s*\.)+", ".", text)
        link = next((url for url in _LINK.findall(str(raw or "")) if url.startswith("https://")), None)
        out.append({"category": str(category), "severity": str(severity), "text": text, "link": link})
    out.sort(key=lambda row: (row["category"] != "Train service", -_SEVERITY.get(row["severity"].lower(), 0)))
    return out[:6]
