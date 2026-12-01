"""Which timetabled bus journeys are cancelled, from BODS' cancellations.

A cancellation names one journey: its route and each stop with its booked
time. It is matched to a departure board row or a planned bus leg by the
route and a stop the journey calls at within a couple of minutes of the
booked time. Not every bus on the route: one cancelled 158 is not all 158s.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

MATCH_MINUTES = 2


def _route(value) -> str:
    return str(value or "").strip().casefold()


def _when(value) -> datetime | None:
    if isinstance(value, datetime):
        when = value
    else:
        try:
            when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if when.tzinfo is None:
        from .timeutils import london_tz
        when = when.replace(tzinfo=london_tz())
    return when.astimezone(timezone.utc)


class CancelledJourneys:
    def __init__(self, events: Iterable):
        # (route, stop) -> [(booked time, event)]
        self._calls: dict[tuple[str, str], list[tuple[datetime, object]]] = {}
        for event in events:
            details = getattr(event, "details", None) or {}
            if not details.get("cancellation"):
                continue
            route = _route(details.get("line"))
            for ref, at in details.get("calls") or []:
                when = _when(at)
                if route and ref and when:
                    self._calls.setdefault((route, str(ref).strip().casefold()), []).append((when, event))

    def __bool__(self) -> bool:
        return bool(self._calls)

    def at(self, route, stop_refs, when) -> object | None:
        """The cancellation of the journey on ``route`` calling at one of ``stop_refs`` at ``when``, if any."""
        when = _when(when)
        if when is None:
            return None
        for ref in stop_refs or []:
            for booked, event in self._calls.get((_route(route), str(ref or "").strip().casefold()), []):
                if abs(booked - when) <= timedelta(minutes=MATCH_MINUTES):
                    return event
        return None


def mark_board(rows: list[dict], stop_refs, cancelled: CancelledJourneys) -> None:
    """Timetabled board rows of a cancelled journey say so."""
    if not cancelled:
        return
    for row in rows:
        if cancelled.at(row.get("route"), stop_refs, row.get("scheduled")):
            row["status"] = "Cancelled"
            row["cancelled"] = True
            row.pop("live_vehicle_id", None)


def mark_legs(journeys: list[dict], cancelled: CancelledJourneys) -> None:
    """Bus legs of a cancelled journey say so, and their journey goes below the ones that run."""
    if not cancelled:
        return
    for journey in journeys:
        for leg in journey.get("legs") or []:
            if leg.get("mode") != "bus" or not leg.get("_board_stop"):
                continue
            hit = cancelled.at(leg.get("route"), [leg["_board_stop"]], leg.get("departs"))
            if hit is not None:
                leg["cancelled"] = True
                note = {"text": "This bus is cancelled", "kind": "bus", "cancellation": True}
                alerts = leg.setdefault("alerts", [])
                if note not in alerts:
                    alerts.insert(0, note)
                journey["cancelled"] = True
    journeys.sort(key=lambda journey: bool(journey.get("cancelled")))
