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


def says_closed(text: str | None) -> bool:
    return bool(_CLOSED.search(str(text or "")))


def _names(name: str) -> list[str]:
    """A station's name, and its town without "Central" or "Parkway" when that is still clear."""
    names = [name]
    short = _SUFFIX.sub("", name).strip()
    if short != name and len(short) >= 5 and short.casefold() not in {"london", "north", "south", "east", "west"}:
        names.append(short)
    return names


def route_notices(fname: str, tname: str, at_from: list[dict] | None, at_to: list[dict] | None) -> list[dict]:
    """Official train-service notices at either end that name the other end, closures first.

    [{"text", "link", "closed": bool, "at": station name}]
    """
    out, seen = [], set()
    for items, here, other in ((at_from, fname, tname), (at_to, tname, fname)):
        for item in items or []:
            if str(item.get("category") or "") != "Train service":
                continue
            text = str(item.get("text") or "").strip()
            if not text or text in seen or not mentions(text, _names(other)):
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
