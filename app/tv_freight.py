"""Freight on the move, for the TV's left column: the freight trains running
now, where each is going and how far along its journey it is.

How far along is measured on the train's own timetable: its timing points
in order, joined up, and where the train is on that line. It is a straight
line between timing points, not every curve of the track, which is close
enough for "62% of the way".
"""
from __future__ import annotations

import math
from collections.abc import Callable

FAR_KM = 25            # further than this from its own timetabled way: a wrong match, no share given


def _xy(lat: float, lon: float, lat0: float) -> tuple[float, float]:
    return lon * 111.32 * math.cos(math.radians(lat0)), lat * 110.57


def along(path: list[list[float]], lat: float, lon: float) -> tuple[float, float] | None:
    """(share of the way, 0 to 1; route length in km) for a point on a
    route of [lat, lon] points, from the nearest stretch; None for a route of
    one point or a point far from it."""
    if len(path) < 2:
        return None
    lat0 = sum(p[0] for p in path) / len(path)
    pts = [_xy(p[0], p[1], lat0) for p in path]
    px, py = _xy(lat, lon, lat0)
    total, best = 0.0, None
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (length * length)))
        gap = math.hypot(ax + t * dx - px, ay + t * dy - py)
        if best is None or gap < best[0]:
            best = (gap, total + t * length)
        total += length
    if total <= 0 or best is None or best[0] > FAR_KM:
        return None
    return best[1] / total, total


def freight_widget(trains: list, path_of: Callable[[object], list[list[float]]], limit: int = 5) -> dict:
    """{"moving": how many freight trains are running, "rows": the longest
    journeys under way, each {"headcode", "from", "to", "along" (per cent),
    "operator"}}. ``path_of(train)`` gives the train's timetabled way."""
    from .rail_league import place as tidy
    from .tv import _operator, rare_working
    freight = [t for t in trains if rare_working(t) == "freight" and not getattr(t, "cancelled_at", None)
               and not getattr(t, "terminated_at", None)]
    rows = []
    for t in freight:
        origin, destination = tidy(t.origin or ""), tidy(t.destination or "")
        if not origin or not destination or origin == destination:
            continue
        found = along(path_of(t), t.lat, t.lon)
        if found is None:
            continue
        share, km = found
        rows.append((km, {"headcode": t.headcode or "", "from": origin, "to": destination,
                          "along": max(1, min(99, round(100 * share))), "operator": _operator(t.operator),
                          "miles": round(km * 0.621371)}))
    rows.sort(key=lambda r: (-r[0], r[1]["headcode"]))     # the longest journeys first: a steady list, build to build
    return {"moving": len(freight), "rows": [r for _, r in rows[:limit]]}
