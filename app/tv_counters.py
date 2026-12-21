"""Running totals for the TV, ticking every second: the miles Britain's
trains have run since five this morning, and about how many rail journeys
that is.

The miles are measured: each train's move from one reported place to the
next, added up. A move is timed by the train's own report times, not by when
the screen looked: many trains report every few minutes, so between looks
they seem to stand still and then move a few miles at once. A move faster
than any train in Britain can go is a jump in the data (a train matched to
the wrong place, then put right), not a journey, and is left out.

The journeys are an estimate, and the screen says so: the passenger trains'
miles times how many journeys a mile of passenger train carries across
Britain, from the Office of Rail and Road's figures (July to September 2026:
473 million journeys, 140.9 million passenger train kilometres; Tables 1220
and 1243). Busy rush-hour trains carry more and late-night ones fewer, so
it is right over a day, not minute by minute.

The totals are kept in a small file, so a restart carries on from them.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

JOURNEYS_PER_TRAIN_KM = 473 / 140.9
MILES_PER_KM = 0.621371
MAX_KMH = 240               # faster than any train in Britain (HS1 runs at 225 km/h): a jump, not a move
MIN_KM = 0.05               # less than this is the same place read twice
MAX_GAP_SECONDS = 600       # a longer gap between looks (the server was down): that move is not counted
MAX_MOVE_SECONDS = 1800     # two reports further apart than this: the train's path between them is unknown
DAY_STARTS = 5              # the railway's day, from five in the morning
RATE_SECONDS = 300          # the ticking speed follows the last five minutes or so
SAVE_EVERY = 60
_LONDON = ZoneInfo("Europe/London")


def _km(lat1, lon1, lat2, lon2) -> float:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return 6371.0 * math.hypot(dlat, dlon)


def railway_day(now: datetime) -> tuple[str, datetime]:
    """The railway day a moment belongs to, and when it began (05:00 London)."""
    local = now.astimezone(_LONDON) if now.tzinfo else now.replace(tzinfo=_LONDON)
    start = local.replace(hour=DAY_STARTS, minute=0, second=0, microsecond=0)
    if local < start:
        start -= timedelta(days=1)
    return start.date().isoformat(), start


class DayCounters:
    def __init__(self, path=None) -> None:
        self.path = path
        self.day: str | None = None
        self.since: datetime | None = None
        self.km = 0.0
        self.passenger_km = 0.0
        self.rate_km = 0.0               # km a second, all trains
        self.rate_passenger_km = 0.0     # km a second, passenger trains
        # Each train's last counted place: lat, lon, its report time and
        # when the screen saw it there.
        self.last: dict[str, tuple[float, float, float, float]] = {}
        self.looked: float | None = None
        self.looks = 0                   # looks measured so far, for the ticking speed
        self.saved = 0.0
        if path is not None:
            try:
                kept = json.loads(path.read_text(encoding="utf-8"))
                self.day, self.since = kept["day"], datetime.fromisoformat(kept["since"])
                self.km, self.passenger_km = float(kept["km"]), float(kept["passenger_km"])
            except (OSError, ValueError, KeyError, TypeError):
                self.day = None

    def observe(self, now: datetime, trains: list) -> None:
        from .tv import passenger
        day, start = railway_day(now)
        if day != self.day:
            # A new day: from five o'clock if it began while the screen was
            # running, or from now for a first start, which the screen says.
            fresh = ((self.looked is not None and start.timestamp() - self.looked < MAX_GAP_SECONDS)
                     or (now - start).total_seconds() < 900)
            self.day, self.since = day, start if fresh else now.astimezone(_LONDON)
            self.km = self.passenger_km = 0.0
        t = now.timestamp()
        moved = moved_passenger = 0.0
        seen: dict[str, tuple[float, float, float, float]] = {}
        for train in trains:
            if getattr(train, "cancelled_at", None) or getattr(train, "terminated_at", None):
                continue
            reported = getattr(train, "last_updated", None)
            at = reported.timestamp() if isinstance(reported, datetime) else t
            here = (train.lat, train.lon, at, t)
            before = self.last.get(train.id)
            if before is None:
                seen[train.id] = here
                continue
            km = _km(before[0], before[1], train.lat, train.lon)
            if km < MIN_KM:
                # Still in the same place: keep where it was, timed by its
                # latest report there.
                seen[train.id] = (before[0], before[1], max(before[2], at), t)
                continue
            seen[train.id] = here
            gap = at - before[2] if at > before[2] else t - before[3]
            if gap <= 0 or gap > MAX_MOVE_SECONDS or km / (gap / 3600) > MAX_KMH:
                continue
            moved += km
            if passenger(getattr(train, "headcode", None)):
                moved_passenger += km
        self.km += moved
        self.passenger_km += moved_passenger
        if self.looked is not None and 0 < t - self.looked <= MAX_GAP_SECONDS:
            # An average of every look until five minutes' worth, then the
            # last five minutes or so: no slow climb from nothing at start.
            self.looks += 1
            share = max(min(1.0, (t - self.looked) / RATE_SECONDS), 1 / self.looks)
            self.rate_km += share * (moved / (t - self.looked) - self.rate_km)
            self.rate_passenger_km += share * (moved_passenger / (t - self.looked) - self.rate_passenger_km)
        self.last, self.looked = seen, t
        if self.path is not None and t - self.saved >= SAVE_EVERY:
            self.saved = t
            try:
                self.path.write_text(json.dumps({"day": self.day, "since": self.since.isoformat(timespec="minutes"),
                                                 "km": round(self.km, 2), "passenger_km": round(self.passenger_km, 2)}),
                                     encoding="utf-8")
            except OSError:
                pass

    def widget(self, now: datetime) -> dict:
        """The two totals, with how fast each is going up, for the screen to
        tick on between snapshots; and since when they count."""
        if self.since is None:
            return {"at": round(now.timestamp()), "since": "", "rows": []}
        _, start = railway_day(now)
        local = self.since.astimezone(_LONDON) if self.since.tzinfo else self.since
        since = "5am" if local <= start + timedelta(minutes=15) else local.strftime("%H:%M")
        return {"at": round(now.timestamp()), "since": since, "rows": [
            {"key": "miles", "label": "Miles run by trains", "value": round(self.km * MILES_PER_KM),
             "per_second": round(self.rate_km * MILES_PER_KM, 3)},
            {"key": "journeys", "label": "Rail journeys", "estimate": True,
             "value": round(self.passenger_km * JOURNEYS_PER_TRAIN_KM),
             "per_second": round(self.rate_passenger_km * JOURNEYS_PER_TRAIN_KM, 3)},
        ]}
