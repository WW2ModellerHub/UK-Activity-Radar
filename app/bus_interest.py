"""Whether anyone is looking at buses right now.

The national live bus feed is 3.6 MB a poll; every 15 seconds that is about
20 GB a day. With nobody watching buses (no map with buses on, no bus board
or bus plan in the last two minutes) it is polled once a minute instead,
which still keeps boards, bus history and live matching current.
"""
from __future__ import annotations

import time

WATCHING_SECONDS = 120.0
_last = 0.0
# Which kind of interest kept the feed at full rate, and how many polls ran
# each way: shown in /api/health so a full-rate feed can be explained.
stats = {"map": 0, "board": 0, "plan": 0, "polls_full": 0, "polls_idle": 0}


def note(source: str = "map") -> None:
    """Someone has buses on the map, a bus board open or a bus plan."""
    global _last
    _last = time.monotonic()
    stats[source] = stats.get(source, 0) + 1


def watched() -> bool:
    return _last > 0 and time.monotonic() - _last < WATCHING_SECONDS
