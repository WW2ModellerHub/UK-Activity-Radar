"""Breaking news on the TV, checked before it goes out.

A breaking scene (an emergency squawk, a severe flood or weather warning, a
steam train on the move) and a breaking alert in the news bar (a serious rail
incident) go on air only once they have been seen in two live readings at
least ``CONFIRM_SECONDS`` apart. One reading can be a glitch: a transponder
set to 7700 by mistake for a moment, a notice published and pulled. Until it
is confirmed a breaking scene is held back altogether, not shown quietly, and
an alert stays an ordinary line in the news bar. A confirmed scene's card says
how it was checked.
"""
from __future__ import annotations

CONFIRM_SECONDS = 45      # seen again at least this long after first: confirmed
FORGET_SECONDS = 900      # not seen for this long: forgotten, and checked afresh if it comes back


def _gap(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 90:
        return f"{seconds} seconds"
    return f"{round(seconds / 60)} minutes"


class BreakingWatch:
    """Remembers when each breaking story was first and last seen."""

    def __init__(self, confirm: float = CONFIRM_SECONDS, forget: float = FORGET_SECONDS) -> None:
        self.confirm, self.forget = confirm, forget
        self._seen: dict[str, list] = {}           # key -> [first seen, last seen, readings]

    def _saw(self, key: str, clock: float) -> list:
        entry = self._seen.get(key)
        if entry is None or clock - entry[1] > self.forget:
            entry = self._seen[key] = [clock, clock, 1]
        elif clock > entry[1]:
            entry[1] = clock
            entry[2] += 1
        return entry

    def _confirmed(self, entry: list) -> bool:
        return entry[2] >= 2 and entry[1] - entry[0] >= self.confirm

    def _tidy(self, clock: float) -> None:
        for key in [k for k, e in self._seen.items() if clock - e[1] > self.forget]:
            del self._seen[key]

    def scenes(self, found: list[dict], clock: float) -> list[dict]:
        """The scenes with every unconfirmed breaking one held back, and each
        confirmed one saying how it was checked."""
        out = []
        for scene in found:
            if not scene.get("breaking"):
                out.append(scene)
                continue
            entry = self._saw(f"scene:{scene['key']}", clock)
            if not self._confirmed(entry):
                continue
            checked = f"Checked: seen in {entry[2]} live readings over {_gap(entry[1] - entry[0])}"
            source = scene.get("source") or ""
            out.append({**scene, "checked": checked, "source": f"{source} · {checked}" if source else checked})
        self._tidy(clock)
        return out

    def news(self, items: list[dict], clock: float) -> list[dict]:
        """The news bar with each breaking alert kept an ordinary line until confirmed."""
        out = []
        for item in items:
            if item.get("alert") and not self._confirmed(self._saw(f"news:{item.get('text')}", clock)):
                item = {k: v for k, v in item.items() if k != "alert"}
            out.append(item)
        return out


# --- what counts as breaking ------------------------------------------------
#
# Each detector looks for something that really happened, from more than one
# reading, before the watch above checks it again. Diversions are left out on
# purpose: a flight's destination comes from a callsign's usual route, which
# is too often wrong to say a plane has diverted.

from collections import deque
from datetime import datetime

GO_AROUND_LOW_FEET = 1500       # came down below this above the airfield...
GO_AROUND_NEAR_KM = 10          # ...this close to it, on approach
GO_AROUND_CLIMB_FEET = 500      # then climbed at least this far back up
GO_AROUND_STEP_FEET = 1200      # neighbouring readings closer than this: a real track, not one bad altitude
TRACK_SECONDS = 600
QUIET_MINUTES = 20              # no movement at a busy airport for this long
QUIET_BUSY = 15                 # movements in the 40 minutes before: it was busy
QUIET_ELSEWHERE = 5             # movements at the other airports meanwhile: the feed itself is fine
PUNCTUALITY_DROP = 8            # points down on half an hour before
PUNCTUALITY_BELOW = 80
VERY_LATE_MINUTES = 120

GO_AROUND_FACT = ("A go-around is routine and safe: the crew abandon the landing and climb away to come round "
                  "and try again, often because the runway is not yet clear or the approach is not quite right.")


class GoArounds:
    """Planes near the big airports, a reading at a time: one that came down
    on the approach and then climbed away again instead of landing."""

    def __init__(self) -> None:
        self.tracks: dict[str, deque] = {}

    def observe(self, aircraft: list, clock: float) -> None:
        from .tv import AIRPORTS, _km
        for a in aircraft:
            alt, speed = getattr(a, "altitude_ft", None), getattr(a, "speed", None)
            if not alt or getattr(a, "type", "") != "aircraft" or str(getattr(a, "aircraft_category", "") or "").upper() == "A7":
                continue                              # on the ground, a rescue flight, a helicopter
            near = min(((_km(a.lat, a.lon, p["lat"], p["lon"]), p) for p in AIRPORTS), key=lambda x: x[0])
            if near[0] > 15:
                continue
            seen = getattr(a, "last_updated", None)
            report = seen.timestamp() if seen else clock
            track = self.tracks.setdefault(a.id, deque(maxlen=40))
            if track and track[-1][1] >= report:
                continue                              # the same report again: no new reading
            # (when read, the report's own time, feet above the airfield, km from it, speed, airport, report time if known)
            track.append((clock, report, alt - near[1].get("feet", 0), round(near[0], 1), speed or 0, near[1]["place"],
                          seen.timestamp() if seen else None))
        for key in [k for k, t in self.tracks.items() if clock - t[-1][0] > TRACK_SECONDS]:
            del self.tracks[key]
        for track in self.tracks.values():
            while track and clock - track[0][0] > TRACK_SECONDS:
                track.popleft()

    def _went_around(self, track) -> tuple | None:
        points = list(track)
        if len(points) < 4:
            return None
        low_i = min(range(len(points)), key=lambda i: points[i][2])
        low = points[low_i]
        if not 0 < low_i < len(points) - 1:
            return None                               # it must have come down to it and gone up from it
        _, _, low_ft, km, speed, place, _ = low
        if low_ft > GO_AROUND_LOW_FEET or low_ft < 50 or km > GO_AROUND_NEAR_KM or speed < 90:
            return None
        before, after = points[:low_i], points[low_i + 1:]
        if abs(before[-1][2] - low_ft) > GO_AROUND_STEP_FEET or abs(after[0][2] - low_ft) > GO_AROUND_STEP_FEET:
            return None                               # one altitude far out of line with its neighbours
        came_down = max(p[2] for p in before) >= low_ft + 300
        climbed = after[-1][2] >= low_ft + GO_AROUND_CLIMB_FEET and (len(after) < 2 or after[-1][2] >= after[-2][2])
        return (low, after[-1]) if came_down and climbed else None

    def scenes(self, aircraft: list, now: datetime) -> list[dict]:
        from .tv import AIRPORTS, _plane_name
        found = []
        by_id = {a.id: a for a in aircraft}
        for key, track in self.tracks.items():
            went = self._went_around(track)
            item = by_id.get(key)
            if not went or item is None:
                continue
            low, last = went
            place = low[5]
            airport = next(p for p in AIRPORTS if p["place"] == place)
            name = _plane_name(item)
            callsign = (item.name or "").strip()
            low_at = f"At {datetime.fromtimestamp(low[6], now.tzinfo):%H:%M}" if low[6] and now.tzinfo else ""
            found.append({
                "key": f"goaround:{key}:{int(low[1]) // 600}", "kind": "planes", "place": place,
                "lat": item.lat, "lon": item.lon, "zoom": 10.4, "anchor": {"lat": airport["lat"], "lon": airport["lon"], "place": place},
                "layers": "a", "follow": item.id, "photo": item.id, "kicker": "Go-around",
                "why": f"Go-around at {place}: {callsign or name} climbed away instead of landing".replace("  ", " "),
                "stats": [{"value": f"{round(low[2], -1):,.0f} ft", "label": "lowest on the approach", "tone": "late"},
                          {"value": f"{round(last[2], -2):,.0f} ft", "label": "now, climbing", "tone": ""},
                          {"value": callsign or "–", "label": "callsign"}],
                "list_title": "What happened",
                "list": [{"main": f"Came down to {round(low[2], -1):,.0f} ft, {low[3]:g} km from {place}",
                          "sub": low_at, "value": "", "tone": ""},
                         {"main": "Then climbed away to come round again", "sub": name[:1].upper() + name[1:], "value": "", "tone": ""}],
                "fact": GO_AROUND_FACT, "source": "Aircraft positions from ADS-B",
                "score": 85, "breaking": f"Go-around at {place}", "link": f"/live/{item.id}",
            })
        return found


def quiet_airports(seen: dict, begun: float | None, clock: float, now: datetime) -> list[dict]:
    """A busy airport with nothing landing or taking off for 20 minutes, in
    the day, while the others carry on (so it is the airport, not the feed).
    ``seen``: AirportTraffic's movements, aircraft -> (clock, airport, way)."""
    from .tv import AIRPORTS, _n
    if begun is None or clock - begun < 3600 or not 7 <= now.hour < 22:
        return []
    quiet_from = clock - QUIET_MINUTES * 60
    found = []
    for airport in AIRPORTS:
        here = [at for at, place, _ in seen.values() if place == airport["place"]]
        before = [at for at in here if quiet_from - 40 * 60 <= at < quiet_from]
        recent = [at for at in here if at >= quiet_from]
        elsewhere = sum(1 for at, place, _ in seen.values() if place != airport["place"] and at >= quiet_from)
        if recent or len(before) < QUIET_BUSY or elsewhere < QUIET_ELSEWHERE:
            continue
        last = max(here)
        gone = round((clock - last) / 60)
        last_at = now.timestamp() - (clock - last)
        found.append({
            "key": f"quiet:{airport['place']}:{int(last)}", "kind": "airport", "place": airport["place"],
            "lat": airport["lat"], "lon": airport["lon"], "zoom": airport["zoom"], "layers": "a",
            "kicker": "Airport gone quiet", "why": f"Nothing has landed at or taken off from {airport['place']} for {gone} minutes",
            "stats": [{"value": f"{gone} min", "label": "since the last movement", "tone": "bad"},
                      {"value": _n(len(before)), "label": "movements in the 40 minutes before"},
                      {"value": _n(elsewhere), "label": "at the other big airports meanwhile", "tone": "good"}],
            "list_title": "What we know",
            "list": [{"main": f"Last plane in or out at {datetime.fromtimestamp(last_at, now.tzinfo):%H:%M}", "sub": "Seen by ADS-B",
                      "value": "", "tone": ""},
                     {"main": "The airport and airlines will say why", "sub": "Often a runway check, the weather or a fault",
                      "value": "", "tone": ""}],
            "source": "Arrivals and departures counted from ADS-B", "score": 80,
            "breaking": f"Nothing moving at {airport['place']}",
        })
    return found


def punctuality_drop(samples: list[dict], now: datetime) -> dict | None:
    """Trains across Britain suddenly running late: the last two five-minute
    readings both well down on half an hour before each."""
    from .tv import GB
    if not 6 <= now.hour < 23 or len(samples) < 8:
        return None

    def back(i: int) -> dict | None:            # the reading about half an hour before samples[i]
        at = datetime.fromisoformat(samples[i]["t"])
        older = [s for s in samples[:i] if 25 * 60 <= (at - datetime.fromisoformat(s["t"])).total_seconds() <= 40 * 60]
        return min(older, key=lambda s: abs((at - datetime.fromisoformat(s["t"])).total_seconds() - 1800)) if older else None
    latest, previous = samples[-1], samples[-2]
    if (now - datetime.fromisoformat(latest["t"])).total_seconds() > 15 * 60 or (latest.get("trains") or 0) < 300:
        return None
    pairs = [(s, back(i)) for i, s in ((len(samples) - 1, latest), (len(samples) - 2, previous))]
    if any(b is None or b["on_time"] - s["on_time"] < PUNCTUALITY_DROP for s, b in pairs) or latest["on_time"] >= PUNCTUALITY_BELOW:
        return None
    then = pairs[0][1]
    return {
        **GB, "key": f"punctuality:{now:%Y%m%d%H}", "kind": "late", "layers": "t", "card": True,
        "kicker": "Punctuality falling",
        "why": f"Trains across Britain are running late: {round(latest['on_time'])}% on time, down from {round(then['on_time'])}% half an hour ago",
        "stats": [{"value": f"{round(latest['on_time'])}%", "label": "on time now", "tone": "bad" if latest["on_time"] < 70 else "late"},
                  {"value": f"{round(then['on_time'])}%", "label": f"at {datetime.fromisoformat(then['t']):%H:%M}"},
                  {"value": f"{round(latest['trains']):,}", "label": "trains running"}],
        "list_title": "", "list": [], "source": "Network Rail's live running, every five minutes",
        "score": 80, "breaking": "Punctuality falling",
    }


def very_late_train(trains: list, now: datetime) -> dict | None:
    """The latest passenger train in Britain when it is two hours or more
    late, live: one an hour at most."""
    from .tv import _lateness, _nearest_place, _route, passenger
    from .rail_league import place as tidy

    def fresh(t) -> bool:
        seen = getattr(t, "last_updated", None)
        return seen is not None and (now - seen).total_seconds() <= 15 * 60
    late = [t for t in trains if isinstance(t.delay_minutes, (int, float)) and VERY_LATE_MINUTES <= t.delay_minutes <= 600
            and passenger(t.headcode) and not getattr(t, "cancelled_at", None) and fresh(t) and t.lat is not None]
    if not late:
        return None
    item = max(late, key=lambda t: t.delay_minutes)
    minutes = round(item.delay_minutes)
    hours = f"{minutes // 60} hour{'s' if minutes >= 120 else ''}" + (f" {minutes % 60} min" if minutes % 60 else "")
    route = _route(item)
    late_text, tone = _lateness(item.delay_minutes)
    return {
        "key": f"verylate:{now:%Y%m%d%H}", "kind": "late", "place": _nearest_place(item.lat, item.lon).removeprefix("over "),
        "lat": item.lat, "lon": item.lon, "zoom": 11.0, "layers": "t", "follow": item.id,
        "kicker": "Very late train", "why": f"{item.headcode or 'A train'} {route or ''} is running {hours} late".replace("  ", " "),
        "stats": [{"value": item.headcode or "–", "label": "headcode"}, {"value": late_text, "label": "running", "tone": tone},
                  {"value": tidy(item.next_location or "") or "–", "label": "next"}],
        "list_title": "About this train", "list": [{"main": item.operator or "", "sub": "", "value": "", "tone": ""}] if item.operator else [],
        "source": "Network Rail's live running", "score": 75, "breaking": "Very late train", "link": f"/live/{item.id}",
    }
