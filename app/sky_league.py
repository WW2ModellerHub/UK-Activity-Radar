"""UK sky right now: what is up there, worth sharing.

Built from the aircraft the map already tracks. Like the shared pages, it
names aircraft and their broad area only, never a position; rescue and
air-ambulance flights are only ever counted.
"""
from __future__ import annotations

from .post_layout import post_layout

import re
from collections import Counter

from .collectors.adsb_lol import _type_name
from .engagement import _broad_region

# The classifier's military kinds (as in spotter alerts), and those it is
# less sure of: they are military, just not a headline.
MILITARY_SUBTYPES = frozenset({
    "combat-aircraft", "military-transport", "military-tanker", "military-helicopter", "bomber",
    "airborne-surveillance", "intelligence-aircraft", "maritime-patrol", "display-aircraft", "jet-trainer",
    "military-trainer", "military-unresolved",
})
# A reading past these is a feed error far more often than an aircraft.
MAX_BELIEVABLE_ALTITUDE_FT = 66_000
MAX_BELIEVABLE_SPEED_KT = 1_200
# An airline needs a few aircraft up before it is "the busiest".
MIN_FOR_BUSIEST = 3
POST_ROOM = 280 - 24          # X counts a link as 23 characters, plus a space
_NOT_AN_OPERATOR = re.compile(r"special[- ]interest|^military\b|unknown|private owner|^private$", re.I)


def _x_length(text: str) -> int:
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def _airborne(item) -> bool:
    if str(getattr(item, "status", "") or "").lower() == "on ground":
        return False
    altitude = getattr(item, "altitude_ft", None)
    return altitude is None or altitude > 0


def _plane(item) -> dict:
    badge = str(item.cool_badge or "")
    # A name, never a bare type code: "B77W" means nothing to most people.
    name = item.aircraft_model or _type_name(item.aircraft_type_code)
    return {
        "id": item.id, "name": item.name, "model": name or item.aircraft_type_code or None,
        "model_name": name or None,
        "operator": item.operator if item.operator and not _NOT_AN_OPERATOR.search(item.operator) else None,
        "badge": (badge.lower() if badge.isupper() else badge) or None,
        "region": _broad_region(item.lat, item.lon),
        "military": str(item.cool_subtype or "") in MILITARY_SUBTYPES,
    }


def league(items) -> dict:
    """The headline facts about the sky, each None when there is nothing to say."""
    up = [i for i in items if i.type in {"aircraft", "sar"} and _airborne(i)]
    planes = [i for i in up if i.type == "aircraft"]
    military = [i for i in planes if str(i.cool_subtype or "") in MILITARY_SUBTYPES]
    rescue = [i for i in up if i.type == "sar"]
    # The star: the classifier's most interesting aircraft, not the unsure ones.
    stars = [i for i in planes if (i.cool_score or 0) >= 60 and str(i.cool_subtype or "") not in {"military-unresolved", "military-trainer"}]
    star = max(stars, key=lambda i: (i.cool_score or 0, i.altitude_ft or 0), default=None)
    heights = [i for i in planes if i.altitude_ft and 0 < i.altitude_ft <= MAX_BELIEVABLE_ALTITUDE_FT]
    highest = max(heights, key=lambda i: i.altitude_ft, default=None)
    speeds = [i for i in planes if i.speed and (i.speed_unit or "kt") == "kt" and 0 < i.speed <= MAX_BELIEVABLE_SPEED_KT]
    fastest = max(speeds, key=lambda i: i.speed, default=None)
    airlines = Counter(i.operator for i in planes if i.operator and not _NOT_AN_OPERATOR.search(i.operator))
    busiest = airlines.most_common(1)[0] if airlines else None
    rare = sum(1 for i in planes if i.cool_subtype == "rare-airliner")
    return {
        "up": len(up),
        "military": len(military),
        "rescue": len(rescue),
        "rare": rare,
        "star": _plane(star) if star else None,
        "highest": dict(_plane(highest), altitude_ft=round(highest.altitude_ft)) if highest else None,
        "fastest": dict(_plane(fastest), speed_kt=round(fastest.speed)) if fastest else None,
        "busiest_airline": {"operator": busiest[0], "count": busiest[1]} if busiest and busiest[1] >= MIN_FOR_BUSIEST else None,
    }


def _article(word: str) -> str:
    return "an" if (re.match(r"[aeiou]", word, re.I) and not re.match(r"(?:eu|uni|one)", word, re.I)) \
        or re.match(r"[FHLMNRSX](?:[-\d]|$)", word) else "a"


def describe(plane: dict) -> str:
    """'RCH5091, a Boeing C-17 Globemaster III (airlift)'."""
    model = plane.get("model")
    what = f"{_article(model)} {model}" if model else ""
    if what and plane.get("badge"):
        what += f" ({plane['badge']})"
    return ", ".join(x for x in (plane.get("name"), what) if x)


def _short(plane: dict) -> str:
    """'SIA21 (Airbus A350-900)': the callsign, and what it is when that is known by name."""
    return f"{plane['name']} ({plane['model_name']})" if plane.get("model_name") else plane["name"]


def post_text(facts: dict, clock: str) -> str:
    """Words for a post, short enough for X with the link; the least
    important facts go first when it is too long."""
    head = f"✈️ UK sky at {clock}: {facts['up']:,} aircraft in the air"
    parts = []
    star = facts.get("star")
    if star:
        parts.append((1, f"Star of the sky: {describe(star)}, over {star['region']}"))
    # The star alone is not "military: 1" all over again.
    if facts.get("military", 0) > (1 if star and star.get("military") else 0):
        parts.append((2, f"Military aircraft: {facts['military']}"))
    highest = facts.get("highest")
    if highest:
        parts.append((3, f"Highest: {_short(highest)} at {highest['altitude_ft']:,} ft"))
    fastest = facts.get("fastest")
    if fastest:
        parts.append((4, f"Fastest: {_short(fastest)} at {fastest['speed_kt']} kt"))
    busiest = facts.get("busiest_airline")
    if busiest:
        parts.append((5, f"Busiest airline: {busiest['operator']}, {busiest['count']} in the air"))
    if facts.get("rescue"):
        parts.append((6, f"Rescue and air ambulance: {facts['rescue']} in the air"))
    tags = " #avgeek" + (" #MilAviation" if (star and star.get("military")) or facts.get("military", 0) >= 5 else "")

    def words(kept):
        return post_layout(head, [text for _, text in kept], tags)
    while parts and _x_length(words(parts)) > POST_ROOM:
        parts.remove(max(parts, key=lambda p: p[0]))
    return words(parts)
