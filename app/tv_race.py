"""Train vs car, right now, for the TV screen.

Leave one big station now for another: when does the next train get you
there (with its live delay), and when would a car leaving now? A background
job plans one pair at a time, a few minutes apart, so the screen always has a
recent race without the rail planner running on every refresh.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

# Station to station: (from, crs, lat, lon), (to, crs, lat, lon).
PAIRS = [
    (("London", "EUS", 51.5282, -0.1337), ("Manchester", "MAN", 53.4774, -2.2309)),
    (("London", "KGX", 51.5320, -0.1233), ("Leeds", "LDS", 53.7950, -1.5476)),
    (("London", "EUS", 51.5282, -0.1337), ("Birmingham", "BHM", 52.4778, -1.8990)),
    (("Edinburgh", "EDB", 55.9521, -3.1890), ("Glasgow", "GLC", 55.8597, -4.2577)),
    (("London", "PAD", 51.5165, -0.1765), ("Bristol", "BRI", 51.4491, -2.5813)),
    (("Leeds", "LDS", 53.7950, -1.5476), ("Manchester", "MAN", 53.4774, -2.2309)),
    (("London", "KGX", 51.5320, -0.1233), ("York", "YRK", 53.9580, -1.0930)),
    (("Birmingham", "BHM", 52.4778, -1.8990), ("Manchester", "MAN", 53.4774, -2.2309)),
    (("London", "KGX", 51.5320, -0.1233), ("Edinburgh", "EDB", 55.9521, -3.1890)),
    (("Cardiff", "CDF", 51.4760, -3.1792), ("Bristol", "BRI", 51.4491, -2.5813)),
    (("Newcastle", "NCL", 54.9683, -1.6174), ("York", "YRK", 53.9580, -1.0930)),
    (("London", "STP", 51.5310, -0.1263), ("Sheffield", "SHF", 53.3782, -1.4623)),
]
FRESH_MINUTES = 25          # an older race is not "right now" any more
NEXT_TRAIN_WITHIN = 90      # at night the next train is tomorrow: no race


def via_text(instructions: list) -> str:
    """The main roads of a drive, in order: "via M62" or "via M1 and A1(M)"."""
    total = sum(float(step.get("distance_meters") or 0) for step in instructions)
    if not total:
        return ""
    roads: dict[str, list] = {}
    for order, step in enumerate(instructions):
        numbers = step.get("road_numbers") or []
        if numbers:
            row = roads.setdefault(numbers[0], [order, 0.0])
            row[1] += float(step.get("distance_meters") or 0)
    main = sorted((r for r in roads.items() if r[1][1] >= total * 0.15), key=lambda r: -r[1][1])[:2]
    main.sort(key=lambda r: r[1][0])
    return "via " + " and ".join(name for name, _ in main) if main else ""


def _clock(when: datetime) -> str:
    from .timeutils import london_tz
    return when.astimezone(london_tz()).strftime("%H:%M")


def _minutes_text(minutes: float) -> str:
    minutes = round(minutes)
    hours, rest = divmod(minutes, 60)
    return f"{hours} hr {rest} min" if hours and rest else f"{hours} hr" if hours else f"{rest} min"


def race(pair, train_plan, car_plan, now: datetime) -> dict | None:
    """One race. ``train_plan(from_crs, to_crs)`` gives the rail planner's
    answer, ``car_plan(lat, lon, lat, lon, from, to)`` the road router's."""
    (a, a_crs, a_lat, a_lon), (b, b_crs, b_lat, b_lon) = pair
    journeys = (train_plan(a_crs, b_crs) or {}).get("journeys") or []
    drive = ((car_plan(a_lat, a_lon, b_lat, b_lon, a, b) or {}).get("itineraries") or [None])[0]
    if not journeys or not drive:
        return None
    best = None
    for journey in journeys:                      # the first to get there, with its live delay
        legs = [leg for leg in journey.get("legs") or [] if leg.get("mode", "train") == "train"]
        if not legs or any(leg.get("cancelled") for leg in legs):
            continue
        leaves = datetime.fromisoformat(legs[0]["departs"]) + timedelta(minutes=int(legs[0].get("delay_minutes") or 0))
        arrives = datetime.fromisoformat(legs[-1]["arrives"]) + timedelta(minutes=max(0, int(legs[-1].get("delay_minutes") or 0)))
        if leaves < now - timedelta(minutes=1):
            continue
        if best is None or arrives < best["arrives"]:
            best = {"leaves": leaves, "arrives": arrives, "changes": int(journey.get("changes") or 0),
                    "late": int(legs[0].get("delay_minutes") or 0), "operator": legs[0].get("operator") or "",
                    "path": [p for leg in legs for p in leg.get("path") or []]}
    if best is None or best["leaves"] > now + timedelta(minutes=NEXT_TRAIN_WITHIN):
        return None
    car_arrives = now + timedelta(seconds=int(drive["duration_seconds"]))
    points = drive.get("geometry") or []
    step = max(1, len(points) // 80)
    return {
        "from": a, "to": b, "from_crs": a_crs, "to_crs": b_crs, "at": now.isoformat(),
        "from_at": [a_lat, a_lon], "to_at": [b_lat, b_lon],
        "train": {"leaves": best["leaves"].isoformat(), "arrives": best["arrives"].isoformat(),
                  "minutes": round((best["arrives"] - best["leaves"]).total_seconds() / 60),
                  "changes": best["changes"], "late": best["late"], "operator": best["operator"],
                  "path": best["path"][:: max(1, len(best["path"]) // 60)]},
        "car": {"arrives": car_arrives.isoformat(), "minutes": round(int(drive["duration_seconds"]) / 60),
                "km": round(float(drive.get("distance_meters") or 0) / 1000), "via": via_text(drive.get("instructions") or []),
                "busy": int(drive.get("traffic_delay_seconds") or 0) >= 60,
                "path": [[round(float(p["lat"]), 4), round(float(p["lon"]), 4)] for p in points[::step]]},
    }


def race_scene(result: dict, now: datetime) -> dict:
    train, car = result["train"], result["car"]
    # "Leave now" is now, not when the race was planned (up to FRESH_MINUTES
    # ago): the train's times are on the clock, the car's run from leaving.
    # At 21:47 a Birmingham-Manchester car "leaving now" said 22:55 (planned
    # at 21:21), and "Car by 38 min" when it was 13.
    drive = datetime.fromisoformat(car["arrives"]) - datetime.fromisoformat(result["at"])
    t_arr, c_arr = datetime.fromisoformat(train["arrives"]), now + drive
    gap = round(abs((c_arr - t_arr).total_seconds()) / 60)
    winner = "Train" if t_arr < c_arr else "Car"
    verdict = "Dead heat" if gap < 3 else f"{winner} by {_minutes_text(gap)}"
    a, b = result["from"], result["to"]
    late = f", running {train['late']} min late" if train["late"] >= 5 else ""
    changes = "direct" if not train["changes"] else f"{train['changes']} change{'s' if train['changes'] > 1 else ''}"
    return {
        "key": f"race:{result['from_crs']}-{result['to_crs']}", "kind": "race", "place": a,
        "lat": result["from_at"][0], "lon": result["from_at"][1], "zoom": 9.0,
        "anchor": {"lat": result["to_at"][0], "lon": result["to_at"][1], "place": b},
        "layers": "t", "kicker": "Train vs car",
        "why": f"Leave {a} now for {b}: {verdict.lower() if verdict == 'Dead heat' else verdict}",
        "stats": [{"value": _clock(t_arr), "label": f"by train ({_minutes_text(train['minutes'])})",
                   "tone": "good" if winner == "Train" and gap >= 3 else ""},
                  {"value": _clock(c_arr), "label": f"by car ({_minutes_text(car['minutes'])})",
                   "tone": "good" if winner == "Car" and gap >= 3 else ""},
                  {"value": verdict, "label": "first there", "tone": ""}],
        "list_title": "The two ways",
        "list": [{"main": f"Train: the {_clock(datetime.fromisoformat(train['leaves']))} from {a}",
                  "sub": f"{train['operator']} · {changes}{late}".strip(" ·"), "value": _clock(t_arr), "tone": "late" if late else ""},
                 {"main": f"Car: leave now, {car['km']} km {car['via']}".strip(),
                  "sub": "Typical speeds" + (" with rush-hour traffic" if car["busy"] else "") + "; live closures avoided",
                  "value": _clock(c_arr), "tone": ""}],
        "lines": [{"points": car["path"], "colour": "#e0301e"}, {"points": train["path"], "colour": "#129b55"}],
        "link": f"/?from={a}&to={b}&mode=train",
        "source": "Network Rail timetable and live running · road times from OpenStreetMap",
        "score": 42,
    }


class RaceBoard:
    """The latest race for each pair, planned one pair at a time in the background."""

    def __init__(self) -> None:
        self._results: dict[str, dict] = {}
        self._turn = 0
        self._lock = threading.Lock()
        self.error: str | None = None

    def step(self, train_plan, car_plan, now: datetime | None = None) -> dict | None:
        now = now or datetime.now(timezone.utc)
        pair = PAIRS[self._turn % len(PAIRS)]
        self._turn += 1
        result = race(pair, train_plan, car_plan, now)
        with self._lock:
            key = f"{pair[0][1]}-{pair[1][1]}"
            if result:
                self._results[key] = result
            else:
                self._results.pop(key, None)
        return result

    def scenes(self, now: datetime) -> list[dict]:
        with self._lock:
            results = list(self._results.values())
        # Still "right now", and its train not gone: a later one is the race then.
        fresh = [r for r in results if now - datetime.fromisoformat(r["at"]) <= timedelta(minutes=FRESH_MINUTES)
                 and datetime.fromisoformat(r["train"]["leaves"]) >= now - timedelta(minutes=1)]
        return [race_scene(r, now) for r in fresh]
