"""UK rail right now: the worst and best of the live picture, worth sharing.

Built only from what the line status board and the delay map already show:
each operator's live trains (how many are late, by how much) and the
stretches of line where late trains are bunched. Nothing here is stored;
it is the moment it is asked for.
"""
from __future__ import annotations

from .post_layout import post_layout

import re

# Too few trains to judge: one late train out of three is not "the worst".
MIN_TRAINS_FOR_WORST = 10
MIN_TRAINS_FOR_BEST = 20
# A delay longer than this is far more likely a feed error than a train.
MAX_BELIEVABLE_DELAY = 300
# One or two cancellations across Britain is not a headline.
MIN_CANCELLED_TO_MENTION = 3
# X counts a link as 23 characters, plus the space before it.
POST_ROOM = 280 - 24

_ABBREVIATIONS = {"bdg": "Bridge", "jn": "Junction", "jct": "Junction", "pkwy": "Parkway", "parkwy": "Parkway", "rd": "Road",
                  "st": "St", "int": "International", "intl": "International", "cen": "Central", "ctl": "Central",
                  "sdgs": "Sidings", "sdg": "Siding", "yd": "Yard", "dep": "Depot", "lmd": "LMD", "tmd": "TMD", "csd": "CSD",
                  "rtc": "RTC", "cs": "CS", "emd": "EMD", "dbs": "DBS", "gbrf": "GBRf", "drs": "DRS", "nr": "Network Rail"}
# Qualifiers in brackets that only say whose site it is.
_OWNER_NOTE = re.compile(r"\s*\((?:network rail|nr|railtrack)\)", re.I)


def _word(word: str) -> str:
    lead = re.match(r"^\(*", word).group()
    tail = re.search(r"[)\],.]*$", word).group()
    core = word[len(lead):len(word) - len(tail)] if tail else word[len(lead):]
    tail = tail.replace(".", "") if re.fullmatch(r"(?:[A-Za-z]\.)+", core + tail[:1]) else tail
    bare = core.strip(".").casefold()
    if re.fullmatch(r"(?:[A-Za-z]\.){1,}[A-Za-z]?\.?", core) and len(bare.replace(".", "")) >= 2:
        out = core.replace(".", "").upper()                  # "C.S." -> "CS", "R.T.C" -> "RTC"
    elif bare in _ABBREVIATIONS:
        out, tail = _ABBREVIATIONS[bare], tail.replace(".", "")
    elif "&" in core:
        out = core.replace(".", "").upper()                  # "L&NWR", "T&R.S.M.D" -> "T&RSMD"
    elif any(c.islower() for c in core) or len(core) <= 1:
        out = core
    else:
        out = "-".join(part.capitalize() for part in core.split("-"))
    return f"{lead}{out}{tail}"


def place(name) -> str:
    """'SMETHWICK GALTON BDG L.L.' -> 'Smethwick Galton Bridge';
    'CREWE C.S. (L&NWR SITE)' -> 'Crewe CS (L&NWR Site)'; 'DERBY R.T.C.(NETWORK RAIL)' -> 'Derby RTC'."""
    text = _OWNER_NOTE.sub("", str(name or "").strip())
    text = re.sub(r"\s+(?:[LH]\.?\s?L\.?|LL|HL|L\.?\s?T\.?)$", "", text, flags=re.I)
    text = re.sub(r"(?<=\S)\(", " (", text)
    return " ".join(_word(w) for w in text.split())


def _share_late(row: dict) -> float:
    return row["late"] / row["running"] if row.get("running") else 0.0


def league(operators: list[dict], hotspots: list[dict]) -> dict:
    """The headline facts, each None when there is nothing to say."""
    judged = [r for r in operators if (r.get("running") or 0) >= MIN_TRAINS_FOR_WORST]
    running = sum(r.get("running") or 0 for r in operators)
    late = sum(r.get("late") or 0 for r in operators)
    cancelled = sum(r.get("cancelled") or 0 for r in operators)

    def operator_fact(row: dict) -> dict:
        return {"operator": row["operator"], "late": row["late"], "running": row["running"],
                "percent_late": round(100 * _share_late(row)), "average_delay": row.get("average_delay") or 0}

    worst = max(judged, key=lambda r: (_share_late(r), r.get("average_delay") or 0), default=None)
    best_pool = [r for r in operators if (r.get("running") or 0) >= MIN_TRAINS_FOR_BEST and r is not worst]
    best = min(best_pool, key=lambda r: (_share_late(r), r.get("average_delay") or 0, -r["running"]), default=None)

    trains = [dict(t, operator=r["operator"]) for r in operators for t in r.get("worst") or []
              if isinstance(t.get("delay_minutes"), (int, float)) and 0 < t["delay_minutes"] <= MAX_BELIEVABLE_DELAY]
    biggest = max(trains, key=lambda t: t["delay_minutes"], default=None)

    # A stretch needs both ends named: "Peterborough to" says nothing.
    named = [h for h in hotspots or [] if place(h.get("from")) and place(h.get("to")) and place(h.get("from")) != place(h.get("to"))]
    stretch = max(named, key=lambda h: (h.get("late") or 0, h.get("average_delay") or 0), default=None)
    most_cancelled = max((r for r in operators if (r.get("cancelled") or 0) >= MIN_CANCELLED_TO_MENTION),
                         key=lambda r: r["cancelled"], default=None)
    return {
        "running": running,
        "late": late,
        "cancelled": cancelled,
        "percent_on_time": round(100 * (running - late - cancelled) / running) if running else None,
        "worst_operator": operator_fact(worst) if worst and worst.get("late") else None,
        "best_operator": operator_fact(best) if best else None,
        "biggest_delay": {
            "id": biggest["id"], "train": biggest.get("name"), "operator": biggest["operator"],
            "destination": place(biggest.get("destination")) or None, "minutes": round(biggest["delay_minutes"]),
        } if biggest else None,
        "worst_stretch": {
            "from": place(stretch.get("from")), "to": place(stretch.get("to")), "late": stretch.get("late") or 0,
            "average_delay": stretch.get("average_delay") or 0,
        } if stretch and stretch.get("late") else None,
        "most_cancelled": {"operator": most_cancelled["operator"], "cancelled": most_cancelled["cancelled"]} if most_cancelled else None,
    }


def _x_length(text: str) -> int:
    """Length as X counts it: an emoji counts twice."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def _late_words(row: dict) -> str:
    return f"all {row['running']} on time" if not row["late"] else f"{row['late']} of {row['running']} late"


def post_text(facts: dict, clock: str) -> str:
    """The words for a post, short enough for X with the link: the worst
    first and the best last; the least important facts go first if too long."""
    head = f"🚆 UK rail at {clock}"
    if facts.get("percent_on_time") is not None:
        head += f": {facts['percent_on_time']}% of trains on time"
    parts = []   # (importance, words): 1 is kept longest
    worst = facts.get("worst_operator")
    if worst:
        parts.append((1, f"Worst: {worst['operator']}, {worst['late']} of {worst['running']} trains late"))
    biggest = facts.get("biggest_delay")
    if biggest:
        to = f" to {biggest['destination']}" if biggest.get("destination") else ""
        parts.append((2, f"Biggest delay: {biggest['train']}{to}, {biggest['minutes']} min"))
    stretch = facts.get("worst_stretch")
    if stretch:
        parts.append((4, f"Worst stretch: {stretch['from']} – {stretch['to']}, {stretch['late']} late"))
    cancelled = facts.get("most_cancelled")
    if cancelled:
        parts.append((5, f"Most cancelled: {cancelled['operator']}, {cancelled['cancelled']}"))
    best = facts.get("best_operator")
    if best:
        parts.append((3, f"Best: {best['operator']}, {_late_words(best)}"))
    tags = " #UKRail #trainspotting"

    def words(kept):
        return post_layout(head, [text for _, text in kept], tags)
    while parts and _x_length(words(parts)) > POST_ROOM:
        parts.remove(max(parts, key=lambda p: p[0]))
    return words(parts)
