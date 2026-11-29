"""Which journeys to offer, as Google does: few changes, and repeats folded in.

* A journey with more changes is dropped when one with fewer changes arrives
  no later and leaves no more than 20 minutes earlier (148 › 158 › 148 is not
  worth offering next to the direct 148).
* Later departures of the same journey (same buses or trains between the same
  stops) are folded into the first as "Also at 10:16 & 11:16", leaving room
  for journeys that are actually different.
"""
from __future__ import annotations

from datetime import datetime, timedelta

CHANGE_WORTH_MINUTES = 20


def _rides(journey: dict) -> list[dict]:
    return [leg for leg in journey.get("legs") or [] if leg.get("mode", "train") != "walk"]


def signature(journey: dict) -> tuple:
    return tuple((leg.get("mode", "train"), leg.get("route") or leg.get("operator"),
                  leg.get("from") or leg.get("origin"), leg.get("to") or leg.get("destination"))
                 for leg in _rides(journey))


def tidy(journeys: list[dict], options: int) -> list[dict]:
    when = lambda value: datetime.fromisoformat(value)
    rows = sorted(journeys, key=lambda j: (when(j["departs"]), when(j["arrives"])))
    kept = []
    for journey in rows:
        if journey.get("type") != "Walk" and any(
                other is not journey and other.get("type") != "Walk"
                and int(other.get("changes") or 0) < int(journey.get("changes") or 0)
                and when(other["arrives"]) <= when(journey["arrives"])
                and when(other["departs"]) >= when(journey["departs"]) - timedelta(minutes=CHANGE_WORTH_MINUTES)
                for other in rows):
            continue
        kept.append(journey)
    out: list[dict] = []
    first_of: dict[tuple, dict] = {}
    for journey in kept:
        key = signature(journey)
        if key and key in first_of:
            first_of[key].setdefault("also_at", []).append(journey["departs"])
            continue
        if key:
            first_of[key] = journey
        out.append(journey)
    for journey in out:
        if journey.get("also_at"):
            journey["also_at"] = journey["also_at"][:3]
    return out[:options]
