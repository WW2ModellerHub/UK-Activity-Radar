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


LATE_MINUTES = 3              # late enough to show expected times and stop folding
CHANGE_MINUTES = 5            # needed to change trains


def live_times(journey: dict) -> dict:
    """Expected times from the trains' live delays: ``expected_departs``/``expected_arrives``, ``delay_minutes``.

    The journeys were planned from the timetable; a train 37 minutes late
    was shown leaving at its booked time, ahead of the on-time one after it.
    A change the delay makes too tight is flagged ``connection_at_risk``.
    """
    rides = _rides(journey)
    if not rides:
        return journey
    for key in ("expected_departs", "expected_arrives", "delay_minutes", "connection_at_risk"):
        journey.pop(key, None)
    if any(leg.get("cancelled") for leg in rides):
        journey["cancelled"] = True
    first, last = rides[0], rides[-1]
    late_first = int(first.get("delay_minutes") or 0)
    late_last = int(last.get("delay_minutes") or 0)
    if late_first >= LATE_MINUTES or late_last >= LATE_MINUTES:
        journey["expected_departs"] = (datetime.fromisoformat(journey["departs"]) + timedelta(minutes=max(0, late_first))).isoformat()
        journey["expected_arrives"] = (datetime.fromisoformat(journey["arrives"]) + timedelta(minutes=max(0, late_last))).isoformat()
        journey["delay_minutes"] = max(late_first, late_last)
    for earlier, later in zip(rides, rides[1:]):
        late = int(earlier.get("delay_minutes") or 0)
        if late and earlier.get("arrives") and later.get("departs"):
            reaches = datetime.fromisoformat(earlier["arrives"]) + timedelta(minutes=late)
            leaves = datetime.fromisoformat(later["departs"]) + timedelta(minutes=int(later.get("delay_minutes") or 0))
            if reaches + timedelta(minutes=CHANGE_MINUTES) > leaves:
                journey["connection_at_risk"] = later.get("origin") or later.get("from") or True
    return journey


def _expected(journey: dict, key: str) -> datetime:
    return datetime.fromisoformat(journey.get(f"expected_{key}") or journey[key])


def _late(journey: dict) -> bool:
    return bool(journey.get("cancelled") or journey.get("connection_at_risk")
                or int(journey.get("delay_minutes") or 0) >= LATE_MINUTES)


def tidy(journeys: list[dict], options: int) -> list[dict]:
    when = lambda value: datetime.fromisoformat(value)
    for journey in journeys:
        live_times(journey)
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
        # A late or cancelled journey is not "the same again": shown on its own.
        key = signature(journey) if not _late(journey) else None
        if key and key in first_of:
            first_of[key].setdefault("also_at", []).append(journey["departs"])
            continue
        if key:
            first_of[key] = journey
        out.append(journey)
    for journey in out:
        if journey.get("also_at"):
            journey["also_at"] = journey["also_at"][:3]
    out = out[:options]
    # The best current arrival remains first, with later departures available
    # in the scrollable list in the app.
    out.sort(key=lambda j: (bool(j.get("cancelled")), _expected(j, "arrives"), _expected(j, "departs")))
    if out:
        # "Next" only when the best one is also the first to leave.
        out[0]["first_to_leave"] = all(_expected(out[0], "departs") <= _expected(j, "departs") for j in out if not j.get("cancelled"))
    return out
