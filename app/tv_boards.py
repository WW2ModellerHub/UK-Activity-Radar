"""TV scenes drawn as a station's split-flap board: the next departures from
one of Britain's big stations, and the train companies' league for the day.

Both are cards: the screen flies to the station (or stays on the country) and
the board takes the wide card on the right.
"""
from __future__ import annotations

from datetime import datetime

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
DEST_CELLS = 17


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


def board_scene(station: tuple, board: dict | None, calling: list[str] | None = None) -> dict | None:
    """A station's next departures as a flap board, or None if nothing is due."""
    from .seo_pages import tidy_name
    crs, name, lat, lon = station
    rows = []
    for row in [r for r in (board or {}).get("departures") or [] if int(r.get("minutes") or 0) >= 0][:ROWS]:
        status, tone = _status(row)
        dest = tidy_name(row.get("destination") or "")
        if not dest:
            continue
        rows.append({"time": _clock(row.get("scheduled")), "dest": _fit(dest),
                     "plat": str(row.get("platform") or "")[:3].upper(), "status": status, "tone": tone,
                     "operator": row.get("operator_name") or "", "_row": row})
    if len(rows) < 4:
        return None
    late = sum(1 for r in rows if r["tone"] in {"late", "bad"})
    first = rows[0].get("_row") or {}
    for r in rows:
        r.pop("_row", None)
    line = ""
    if calling:
        stops = ", ".join(calling[:-1]) + (f" and {calling[-1]}" if len(calling) > 1 else calling[0])
        line = (f"The {rows[0]['time']} {_short(first.get('operator_name') or '')} service to {tidy_name(first.get('destination') or '')}"
                f" calls at {stops}").replace("  ", " ")
    return {
        "key": f"board:{crs}", "kind": "board", "place": name, "lat": lat, "lon": lon, "zoom": 13.2, "layers": "t",
        "kicker": "Departures", "why": name, "stats": [], "list_title": "", "list": [],
        "board": {"title": name, "rows": rows, "calling": line, "late": late},
        "crs": crs, "station": name, "card": True, "wide": True, "score": 24,
    }


_ABBREV = [("INTERNATIONAL", "INTL"), ("PARKWAY", "PKWY"), ("JUNCTION", "JN"), ("CENTRAL", "CEN"),
           ("STREET", "ST"), ("PICCADILLY", "PICC"), ("TEMPLE MEADS", "T MEADS"), ("AIRPORT", "AIRPT"), ("TERMINAL", "T"), (" AND ", " & ")]


def _fit(name: str, cells: int = DEST_CELLS) -> str:
    """A destination in the board's cells, shortened the way station boards
    do it, and never cut in the middle of a word."""
    text = name.upper()
    if len(text) > cells and " WITH " in text:                # "Glenrothes with Thornton": the first name is the place
        text = text.split(" WITH ")[0]
    for long, short in _ABBREV:
        if len(text) <= cells:
            break
        text = text.replace(long, short)
    if len(text) > cells:
        text = text[:cells + 1].rsplit(" ", 1)[0] if " " in text[:cells + 1] else text[:cells]
    return text.strip(" &")


def league_scene(today: list[dict], before: dict[str, int] | None = None) -> dict | None:
    """The train companies ranked by trains on time so far today. ``before``
    maps an operator to its rank an hour ago, for the arrows."""
    rows = [r for r in today if r.get("trains")]
    if len(rows) < 5:
        return None
    for r in rows:
        r["share"] = 100 * (r["on_time"] or 0) / r["trains"]
    rows.sort(key=lambda r: (-r["share"], -r["trains"]))
    shown = []
    for rank, r in enumerate(rows[:ROWS], 1):
        then = (before or {}).get(r["operator"])
        shown.append({"rank": rank, "operator": _short(r["operator"]).upper()[:DEST_CELLS],
                      "share": f"{r['share']:.1f}%", "trains": f"{r['trains']:,}",
                      "move": "" if then is None or then == rank else ("up" if then > rank else "down"),
                      "tone": "good" if r["share"] >= 85 else "late" if r["share"] >= 70 else "bad"})
    best, worst = rows[0], rows[-1]
    line = (f"{_short(best['operator'])} lead today with {best['share']:.1f}% of {best['trains']:,} trains on time;"
            f" {_short(worst['operator'])} are last of {len(rows)} on {worst['share']:.1f}%")
    return {
        "key": "data:league", "kind": "data", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
        "layers": "t", "stay": True, "kicker": "The numbers", "why": "Punctuality league today", "stats": [],
        "list_title": "", "list": [],
        "board": {"title": "Punctuality league", "sub": "today", "league": shown, "calling": line},
        "card": True, "wide": True, "score": 21,
    }


def ranks(today: list[dict]) -> dict[str, int]:
    rows = sorted((r for r in today if r.get("trains")), key=lambda r: (-(r["on_time"] or 0) / r["trains"], -r["trains"]))
    return {r["operator"]: n for n, r in enumerate(rows, 1)}


_SHORT = {"London North Eastern Railway": "LNER", "Govia Thameslink Railway": "Thameslink", "Great Western Railway": "Great Western",
          "South Western Railway": "South Western", "West Midlands Trains": "West Midlands", "TransPennine Express": "TransPennine",
          "Avanti West Coast": "Avanti", "East Midlands Railway": "East Midlands", "Transport for Wales": "TfW Rail",
          "London Overground": "Overground", "Southeastern": "Southeastern", "CrossCountry": "CrossCountry"}


def _short(name: str) -> str:
    return _SHORT.get(name, name)
