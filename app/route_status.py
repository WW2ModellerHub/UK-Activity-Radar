"""Is a route really running today? What the timetable cannot say.

A route page is built from the published timetable. Two things can make it
wrong on the day without any change there:

* National Rail says the line is closed, or buses replace trains, in a
  notice at either station ("Buses replace trains between Southampton
  Central and Bournemouth");
* the trains are cancelled in the live feed.

This picks both up so the page says so itself, rather than waiting for
someone to notice that it promises trains that will not run.
"""
from __future__ import annotations

import re
from datetime import date

from .rail_incidents import mentions

# Words a notice uses when trains do not run between two places.
_CLOSED = re.compile(
    r"\b(?:bus(?:es)?|coach(?:es)?|taxis?)\b[^.]{0,80}?\breplac"
    r"|\breplacement (?:bus|coach|road transport)"
    r"|\b(?:line|lines|route|railway)\s+(?:is|are|will be|has been|have been)\s+(?:closed|blocked)"
    r"|\bclosed? (?:to trains|between)\b"
    r"|\bno trains?\b[^.]{0,40}\b(?:run|running|between|will)"
    r"|\b(?:all )?(?:lines|services|trains) (?:are |is )?(?:suspended|cancelled) between\b",
    re.I,
)
_SUFFIX = re.compile(r"\s+(?:Central|Parkway|Airport Parkway|International|Interchange|Main|Junction|Town|City|"
                     r"Station|Low Level|High Level|Lime Street|Piccadilly|Victoria|New Street|Temple Meads)$", re.I)


# A station with no trains at all: "There are no train services at this
# station on Sunday 6 December because of engineering work." It names no
# other station, and it is filed as a station message, not a train service one.
_STATION_SHUT = re.compile(r"\bno (?:train )?services? (?:at|from|to|call(?:ing)? at) this station\b"
                           r"|\bthis station (?:is|will be) closed\b|\bno trains? (?:at|call at|will call at) this station\b", re.I)
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_DATE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? (" + "|".join(_MONTHS) + r")\b", re.I)


def _for_today(text: str, today: date | None) -> bool:
    """A notice that names dates counts only on one of them (advance notices name later days)."""
    if today is None:
        return True
    days = [(int(d), _MONTHS.index(m.lower()) + 1) for d, m in _DATE.findall(text)]
    return not days or (today.day, today.month) in days


def says_closed(text: str | None) -> bool:
    return bool(_CLOSED.search(str(text or "")))


def _names(name: str) -> list[str]:
    """A station's name, and its town without "Central" or "Parkway" when that is still clear."""
    names = [name]
    short = _SUFFIX.sub("", name).strip()
    if short != name and len(short) >= 5 and short.casefold() not in {"london", "north", "south", "east", "west"}:
        names.append(short)
    return names


def route_notices(fname: str, tname: str, at_from: list[dict] | None, at_to: list[dict] | None,
                  today: date | None = None) -> list[dict]:
    """Official notices at either end that affect trains between them, closures first.

    A train-service notice counts when it names the other end; any notice
    that says the station has no trains today counts for every route from it.
    [{"text", "link", "closed": bool, "at": station name}]
    """
    out, seen = [], set()
    for items, here, other in ((at_from, fname, tname), (at_to, tname, fname)):
        for item in items or []:
            text = str(item.get("text") or "").strip()
            if not text or text in seen:
                continue
            if _STATION_SHUT.search(text):
                if _for_today(text, today):
                    seen.add(text)
                    # "this station" reads wrongly on a page about two stations.
                    named = re.sub(r"\bthis station\b", here, text, flags=re.I)
                    out.append({"text": named, "link": item.get("link"), "closed": True, "at": here})
                continue
            if str(item.get("category") or "") != "Train service" or not mentions(text, _names(other)):
                continue
            seen.add(text)
            out.append({"text": text, "link": item.get("link"), "closed": says_closed(text), "at": here})
    out.sort(key=lambda row: not row["closed"])
    return out


def with_cancellations(trains: list[dict], note_for, day: str) -> list[dict]:
    """Copies of the day's direct trains, marked "cancelled" or "part_cancelled" from the live feed.

    ``note_for(train_uid, day)`` is RailServiceNotes.get. A train cut short
    somewhere may still run between these two stations, so it is only
    flagged, not counted as gone.
    """
    out = []
    for train in trains:
        row = dict(train)
        try:
            note = note_for(train.get("train_uid"), day) if train.get("train_uid") else None
        except Exception:
            note = None
        cancelled = (note or {}).get("cancelled")
        if cancelled:
            row["cancelled" if cancelled.get("scope") != "part" else "part_cancelled"] = True
        out.append(row)
    return out
