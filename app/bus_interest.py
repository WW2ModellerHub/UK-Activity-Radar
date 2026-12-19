"""Whether anyone is looking at buses right now, and where.

The national live bus feed is 3.6 MB a poll; every 15 seconds that is about
20 GB a day. With nobody watching buses (no map with buses on, no bus board
or bus plan in the last two minutes) it is polled once a minute instead,
which still keeps boards, bus history and live matching current.

Where people have buses on screen is kept too: route look-ups for buses the
feed sent without a route go to those places first.
"""
from __future__ import annotations

import threading
import time

WATCHING_SECONDS = 120.0
AREAS_MAX = 50
_last = 0.0
_lock = threading.Lock()
_areas: dict[tuple[float, float, float, float], float] = {}   # (west, south, east, north) -> when last on screen
# Which kind of interest kept the feed at full rate, and how many polls ran
# each way: shown in /api/health so a full-rate feed can be explained.
stats = {"map": 0, "board": 0, "plan": 0, "polls_full": 0, "polls_idle": 0}


def note(source: str = "map", bbox=None) -> None:
    """Someone has buses on the map (over ``bbox``), a bus board open or a bus plan."""
    global _last
    _last = time.monotonic()
    stats[source] = stats.get(source, 0) + 1
    if not bbox:
        return
    try:
        area = tuple(round(float(v), 2) for v in bbox)
    except (TypeError, ValueError):
        return
    if len(area) != 4:
        return
    with _lock:
        _areas[area] = _last
        if len(_areas) > AREAS_MAX:
            for old in sorted(_areas, key=_areas.get)[:len(_areas) - AREAS_MAX]:
                del _areas[old]


def areas(now: float | None = None) -> list[tuple[float, float, float, float]]:
    """The map areas people have had buses on screen in the last two minutes."""
    now = time.monotonic() if now is None else now
    with _lock:
        return [area for area, at in _areas.items() if now - at < WATCHING_SECONDS]


def watched() -> bool:
    return _last > 0 and time.monotonic() - _last < WATCHING_SECONDS
