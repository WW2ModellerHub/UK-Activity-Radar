"""TV cards: the next departures from one of Britain's big stations, and the
train companies' league for the day so far."""
from __future__ import annotations

import re
import time
from datetime import datetime

HEADCODE = re.compile(r"\d[A-Z]\d{2}")

# The big stations the board tours, a different one every ten minutes.
STATIONS = [
    ("EUS", "London Euston", 51.5282, -0.1337),
    ("KGX", "London King's Cross", 51.5308, -0.1238),
    ("PAD", "London Paddington", 51.5154, -0.1755),
    ("WAT", "London Waterloo", 51.5031, -0.1132),
    ("LST", "London Liverpool Street", 51.5178, -0.0817),
    ("VIC", "London Victoria", 51.4952, -0.1441),
    ("BHM", "Birmingham New Street", 52.4778, -1.8990),
    ("MAN", "Manchester Piccadilly", 53.4774, -2.2309),
    ("LDS", "Leeds", 53.7955, -1.5479),
    ("YRK", "York", 53.9580, -1.0931),
    ("NCL", "Newcastle", 54.9683, -1.6174),
    ("EDB", "Edinburgh Waverley", 55.9521, -3.1893),
    ("GLC", "Glasgow Central", 55.8590, -4.2580),
    ("BRI", "Bristol Temple Meads", 51.4491, -2.5813),
    ("CDF", "Cardiff Central", 51.4752, -3.1791),
    ("LIV", "Liverpool Lime Street", 53.4074, -2.9777),
    ("SHF", "Sheffield", 53.3783, -1.4622),
    ("NOT", "Nottingham", 52.9470, -1.1465),
]
ROWS = 7


def stations_now(now: datetime, count: int = 2) -> list[tuple]:
    turn = now.hour * 6 + now.minute // 10 + now.timetuple().tm_yday * 5
    return [STATIONS[(turn + i * 7) % len(STATIONS)] for i in range(count)]


def _clock(value) -> str:
    text = str(value or "")
    if "T" in text:
        text = text.split("T", 1)[1]
    return text[:5]


def _status(row: dict) -> tuple[str, str]:
    """Words for the right-hand flaps and their colour."""
    if row.get("cancelled") or str(row.get("status") or "") == "Cancelled":
        return "CANCELLED", "bad"
    delay = row.get("delay_minutes")
    if isinstance(delay, (int, float)) and delay >= 1:
        expected = _clock(row.get("expected"))
        return (f"EXP {expected}" if expected else f"{round(delay)} LATE"), ("bad" if delay >= 15 else "late")
    if isinstance(delay, (int, float)):
        return "ON TIME", "good"
    return "SCHEDULED", "dim"                     # no live report yet: say so, never guess "on time"


def _due_in(row: dict) -> int:
    """Minutes until the train actually goes: a late train still at its
    platform is on the board, not dropped at its booked time."""
    delay = row.get("delay_minutes")
    return int(row.get("minutes") or 0) + (round(delay) if isinstance(delay, (int, float)) and delay > 0 else 0)


def _same(a: str, b: str) -> bool:
    key = lambda x: "".join(ch for ch in x.lower().replace("'", "") if ch.isalnum())
    return key(a) == key(b)


def leaves_at(row: dict, at: float) -> int:
    """When the train goes, in Unix seconds, for a board read at ``at``: the
    screen drops a train once it has gone and counts down to the next, so a
    card shown a while after its board was read never lists a train that has
    already left."""
    return round(at + _due_in(row) * 60)


def board_scene(station: tuple, board: dict | None, calling: list[str] | None = None,
                at: float | None = None) -> dict | None:
    """A station's next departures as a card like every other one, or None if
    hardly anything is due. The first train's stops go under its row; the
    trains' headcodes match the tags on the moving trains on the map.
    ``at``: when the board was read (Unix seconds; now if not given)."""
    from .seo_pages import tidy_name
    at = (board or {}).get("read_at") or time.time() if at is None else at
    crs, name, lat, lon = station
    rows, codes, first = [], [], None
    for row in [r for r in (board or {}).get("departures") or [] if _due_in(r) >= 0][:ROWS]:
        status, tone = _status(row)
        dest = tidy_name(row.get("destination") or "")
        if not dest:
            continue
        first = first or (row, dest)
        clock = _clock(row.get("expected")) if status.startswith("EXP") else _clock(row.get("scheduled"))
        words = {"ON TIME": "On time", "CANCELLED": "Cancelled", "SCHEDULED": ""}.get(status, status.replace("EXP", "Expected"))
        code = str(row.get("headcode") or "")
        code = code if HEADCODE.fullmatch(code) else ""
        if code:
            codes.append(code)
        sub = " · ".join(x for x in (code, f"Platform {row['platform']}" if row.get("platform") else "", words,
                                      _short(row.get("operator_name") or "")) if x)
        item = {"main": f"{_clock(row.get('scheduled'))}  {dest}", "sub": sub, "value": clock if tone in {"late", "bad"} else "",
                "tone": "" if tone in {"good", "dim"} else tone, "leaves": leaves_at(row, at)}
        if status != "CANCELLED":
            item["next"] = _next_stat(row, dest)["label"]   # the countdown's words, when this train is the next to go
        rows.append(item)
    if len(rows) < 4:
        return None
    # A train's last stop is its destination, already on the row: "calls at"
    # only for the places in between.
    stops = [s for s in calling or [] if not _same(s, first[1])]
    if stops:
        rows[0]["sub"] = " · ".join(x for x in (rows[0]["sub"], "calls at " + ", ".join(stops[:6]) + ("…" if len(stops) > 6 else "")) if x)
    due = len(rows)
    late = sum(1 for r in rows if r["tone"] in {"late", "bad"})
    soonest = _next_stat(first[0], first[1])
    if _status(first[0])[0] != "CANCELLED":
        soonest["leaves"] = leaves_at(first[0], at)
    stats = [soonest,
             {"value": str(late), "label": f"of the next {due} running late", "tone": "late" if late else "good"}]
    arriving = next((r for r in (board or {}).get("arrivals") or [] if _due_in(r) >= 0 and r.get("origin")), None)
    if arriving:
        stats.append({"value": _clock(arriving.get("expected")) if _due_in(arriving) != int(arriving.get("minutes") or 0)
                      else _clock(arriving.get("scheduled")),
                      "label": f"next arrival, from {tidy_name(arriving['origin'])}"})
    return {
        "key": f"board:{crs}", "kind": "board", "place": name, "lat": lat, "lon": lon, "zoom": 11.8, "layers": "t",
        "kicker": "Departures", "why": f"Next trains from {name}",   # the name once: a long label drops under the QR code
        "stats": stats, "headcodes": codes,
        "list_title": "Departures", "list": rows, "crs": crs, "station": name, "card": True, "score": 24,
    }


def _next_stat(row: dict, dest: str) -> dict:
    wait = _due_in(row)
    where = f", platform {row['platform']}" if row.get("platform") else ""
    if _status(row)[0] == "CANCELLED":
        return {"value": "Cancelled", "label": f"next train, to {dest}", "tone": "bad"}
    return {"value": "Due" if wait <= 0 else f"{wait} min", "label": f"to {dest}{where}"}


def league_scene(today: list[dict], before: dict[str, int] | None = None) -> dict | None:
    """The train companies ranked by trains on time so far today. ``before``
    maps an operator to its rank an hour ago, to say who has moved."""
    rows = [r for r in today if r.get("trains")]
    if len(rows) < 5:
        return None
    for r in rows:
        r["share"] = 100 * (r["on_time"] or 0) / r["trains"]
    rows.sort(key=lambda r: (-r["share"], -r["trains"]))
    shown = []
    for rank, r in enumerate(rows[:ROWS], 1):
        then = (before or {}).get(r["operator"])
        move = "" if then is None or then == rank else (f"▲ up {then - rank}" if then > rank else f"▼ down {rank - then}")
        shown.append({"main": f"{rank}. {_short(r['operator'])}", "sub": " · ".join(x for x in (f"{r['trains']:,} trains", move) if x),
                      "value": f"{r['share']:.1f}%", "tone": "good" if r["share"] >= 85 else "late" if r["share"] >= 70 else "bad"})
    best, worst = rows[0], rows[-1]
    return {
        "key": "data:league", "kind": "data", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
        "layers": "t", "stay": True, "kicker": "League table · today",
        "why": f"{_short(best['operator'])} lead today with {best['share']:.1f}% of trains on time",
        "stats": [{"value": f"{best['share']:.1f}%", "label": _short(best["operator"]), "tone": "good"},
                  {"value": f"{worst['share']:.1f}%", "label": f"{_short(worst['operator'])}, last of {len(rows)}",
                   "tone": "bad" if worst["share"] < 70 else "late"}],
        "list_title": "Trains on time so far today", "list": shown, "card": True, "score": 21,
    }


def ranks(today: list[dict]) -> dict[str, int]:
    rows = sorted((r for r in today if r.get("trains")), key=lambda r: (-(r["on_time"] or 0) / r["trains"], -r["trains"]))
    return {r["operator"]: n for n, r in enumerate(rows, 1)}


_SHORT = {"London North Eastern Railway": "LNER", "Govia Thameslink Railway": "Thameslink", "Great Western Railway": "Great Western",
          "South Western Railway": "South Western", "West Midlands Trains": "West Midlands", "TransPennine Express": "TransPennine",
          "Avanti West Coast": "Avanti", "East Midlands Railway": "East Midlands", "Transport for Wales": "TfW Rail",
          "Southeastern": "Southeastern", "CrossCountry": "CrossCountry"}   # "London Overground" stays whole: "Overground" alone is no name


def _short(name: str) -> str:
    return _SHORT.get(name, name)


class BoardLookups:
    """Station boards for the TV builds: each station read at most once every
    ``fresh`` seconds, and no more than ``budget`` seconds of reading in one
    build. Past that the last copy (or nothing) is used: one slow board, 53
    seconds on a bad morning, held up every scene on screen with it.

    Call ``start()`` at the top of each build, then call it with a CRS. A
    board comes back with ``read_at``: when it was read (Unix seconds), which
    its "minutes" count from."""

    def __init__(self, read, fresh: float = 120.0, budget: float = 20.0, keep: float = 900.0,
                 clock=time.monotonic, wall=time.time) -> None:
        self.read, self.fresh, self.budget, self.keep, self.clock, self.wall = read, fresh, budget, keep, clock, wall
        self.held: dict[str, tuple[float, dict | None]] = {}
        self.spent = 0.0

    def start(self) -> None:
        self.spent = 0.0
        now = self.clock()
        for crs in [c for c, (t, _) in self.held.items() if now - t > self.keep]:
            del self.held[crs]

    def __call__(self, crs: str) -> dict | None:
        if not crs:
            return None
        held = self.held.get(crs)
        begun = self.clock()
        if held and begun - held[0] < self.fresh:
            return held[1]
        if self.spent >= self.budget:
            return held[1] if held else None
        read_at = self.wall()
        try:
            board = self.read(crs)
        except Exception:
            board = None
        if isinstance(board, dict):
            board = {**board, "read_at": read_at}
        done = self.clock()
        self.spent += done - begun
        self.held[crs] = (done, board)
        return board
