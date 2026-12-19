"""The last few minutes of where each train and plane has been, for the TV's
light trails: a fading streak behind everything that moves, so the map reads
as the country flowing rather than dots ticking along. A plane's points carry
its height too, for the card's journey: climbing or coming down.

Kept in memory only (a restart starts the trails again) and small: a point
every half minute for six minutes, for trains and planes (not the ~11,000
buses), about 4,000 vehicles at most.
"""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone

STEP_SECONDS = 30          # at most one point per vehicle this often
KEEP_SECONDS = 6 * 60      # how far back a trail goes
POINTS = KEEP_SECONDS // STEP_SECONDS + 1
MOVED_DEGREES = 0.0004     # about 40 m: closer than that is standing still, not a new point


class TrailBook:
    def __init__(self) -> None:
        self._points: dict[str, deque] = {}
        self._last_record = 0.0

    def __len__(self) -> int:
        return len(self._points)

    def record(self, items, now: float | None = None) -> None:
        """Add where each train and plane is now. Called every few seconds;
        does the work at most once per STEP_SECONDS."""
        now = time.time() if now is None else now
        if now - self._last_record < STEP_SECONDS - 1:
            return
        self._last_record = now
        from .tv import plane_now
        moment = datetime.fromtimestamp(now, timezone.utc)
        for item in items:
            if item.type not in {"train", "aircraft", "sar"} or item.lat is None or item.lon is None:
                continue
            lat, lon = item.lat, item.lon
            if item.type != "train":
                # A plane is drawn where it should be by now, carried on from its
                # last report (tv.plane_now): its trail must lead there, not stop
                # at the report and leave a gap the TV would not draw across.
                at = plane_now(item, moment)
                if at is None:
                    continue
                lat, lon = at
            trail = self._points.get(item.id)
            if trail is None:
                trail = self._points[item.id] = deque(maxlen=POINTS)
            alt = getattr(item, "altitude_ft", None)
            alt = round(alt) if isinstance(alt, (int, float)) and item.type != "train" else None
            if trail and abs(trail[-1][1] - lat) < MOVED_DEGREES and abs(trail[-1][2] - lon) < MOVED_DEGREES:
                trail[-1] = (now, trail[-1][1], trail[-1][2], alt)   # still there: keep it fresh, no new point
                continue
            trail.append((now, round(lat, 4), round(lon, 4), alt))
        cutoff = now - KEEP_SECONDS
        for key in [k for k, t in self._points.items() if not t or t[-1][0] < cutoff]:
            del self._points[key]

    def trail(self, item_id: str, now: float | None = None) -> list[float]:
        """Where a vehicle has been, oldest first, flattened [lat, lon, lat, lon, ...]."""
        trail = self._points.get(item_id)
        if not trail:
            return []
        cutoff = (time.time() if now is None else now) - KEEP_SECONDS
        out: list[float] = []
        for when, lat, lon, *_ in trail:
            if when >= cutoff:
                out += [lat, lon]
        return out

    def heights(self, item_id: str, now: float | None = None) -> list[int]:
        """A plane's height in feet at each point of its trail, oldest first."""
        cutoff = (time.time() if now is None else now) - KEEP_SECONDS
        return [p[3] for p in self._points.get(item_id) or () if p[0] >= cutoff and len(p) > 3 and p[3] is not None]


trails = TrailBook()
