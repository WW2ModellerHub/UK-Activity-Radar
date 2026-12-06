"""Rail engineering works: where buses replace trains today or this weekend.

Read from the published timetable (bus schedules of category BR, "bus
replacing trains for engineering work", indexed per day and station in
``replacement_calls``). Buses that share a station on the same days are one
area of works, named after its busiest stations, the way National Rail names
them ("Eastleigh, Southampton Central and Bournemouth").

Each area has its own card and post, written to answer an official notice
with the detail it leaves out: how many buses, when, which stations, which
train companies, the busiest route and where the buses leave from.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from datetime import date, timedelta

from .train_identity import ATOC_OPERATOR_NAMES

TAGS = "#engineeringworks #railreplacement"
REPLY_TAGS = "#railreplacement"


def _tidy(name: str | None) -> str:
    from .rail_league import place
    return place(name or "")


def _clock(value: str | None) -> str | None:
    text = str(value or "")
    return f"{text[:2]}:{text[2:4]}" if len(text) >= 4 and text[:4].isdigit() else None


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def weekend_days(today: date) -> list[date]:
    """This weekend: Saturday and Sunday ahead, or what is left of it."""
    if today.weekday() == 6:
        return [today]
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    return [saturday, saturday + timedelta(days=1)]


def day_words(days: list[date]) -> str:
    def one(d: date) -> str:
        return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"
    return one(days[0]) if len(days) == 1 else f"{one(days[0])} to {one(days[-1])}"


def areas_on(store, days: list[date]) -> list[dict]:
    """Every area of works on ``days``, the most buses first."""
    wanted = [d.isoformat() for d in days]
    marks = ",".join("?" for _ in wanted)
    try:
        with store._connect() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='replacement_calls'").fetchone():
                return []
            calls = conn.execute(
                f"""SELECT r.day, r.schedule_id, r.tiploc, r.clock, s.atoc_code, s.origin_name, s.destination_name
                    FROM replacement_calls r JOIN schedules s ON s.id=r.schedule_id
                    WHERE r.day IN ({marks})""", wanted).fetchall()
            codes = sorted({row[2] for row in calls})
            stations: dict[str, tuple] = {}
            for i in range(0, len(codes), 500):
                batch = codes[i:i + 500]
                for tiploc, crs, name, lat, lon in conn.execute(
                        f"SELECT tiploc, crs, description, lat, lon FROM tiplocs WHERE tiploc IN ({','.join('?' for _ in batch)})", batch):
                    if crs and str(crs).strip():
                        stations[tiploc] = (str(crs).strip().upper(), _tidy(name), lat, lon)
    except sqlite3.Error:
        return []
    # Buses that share two stations (a stretch of line) are one area of works.
    # Sharing only one is not enough: a busy station can sit at the edge of
    # two separate works.
    parent: dict[int, int] = {}

    def root(x: int) -> int:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    routes: dict[int, list[tuple[str, str]]] = {}
    for _, schedule_id, tiploc, clock, *_ in calls:
        station = stations.get(tiploc)
        if station:
            routes.setdefault(schedule_id, []).append((clock or "", station[0]))
    first_at: dict[object, int] = {}
    for schedule_id, stops in routes.items():
        root(schedule_id)
        served = sorted({crs for _, crs in stops})
        links = {frozenset((a, b)) for i, a in enumerate(served) for b in served[i + 1:]} or {frozenset(served)}
        for link in links:
            if link in first_at:
                parent[root(schedule_id)] = root(first_at[link])
            else:
                first_at[link] = schedule_id
    groups: dict[int, dict] = {}
    for day, schedule_id, tiploc, clock, atoc, origin, destination in calls:
        group = groups.setdefault(root(schedule_id), {
            "buses": set(), "stations": Counter(), "names": {}, "points": {}, "times": [], "operators": Counter(),
            "routes": Counter(), "days": set(), "seen": set()})
        bus = (day, schedule_id)
        group["days"].add(day)
        station = stations.get(tiploc)
        if station:
            crs, name, lat, lon = station
            group["stations"][crs] += 1
            group["names"][crs] = name
            if lat is not None and lon is not None:
                group["points"][crs] = (float(lat), float(lon))
        if clock := _clock(clock):
            group["times"].append(clock)
        if bus not in group["buses"]:
            group["buses"].add(bus)
            operator = ATOC_OPERATOR_NAMES.get(str(atoc or "").strip().upper())
            if operator:
                group["operators"][operator] += 1
            if origin and destination and origin != destination:
                a, b = sorted((_tidy(origin), _tidy(destination)))
                group["routes"][(a, b)] += 1
    areas = []
    for group in groups.values():
        if not group["stations"]:
            continue
        busiest = [crs for crs, _ in group["stations"].most_common()]
        names = [group["names"][crs] for crs in busiest]
        times = sorted(group["times"])
        point = next((group["points"][c] for c in busiest if c in group["points"]), None)
        areas.append({
            "key": busiest[0].lower(), "name": _and(names[:3]), "buses": len(group["buses"]),
            "stations": [{"crs": crs, "name": group["names"][crs]} for crs in busiest],
            "first": times[0] if times else None, "last": times[-1] if times else None,
            "operators": [name for name, _ in group["operators"].most_common()],
            "routes": [{"between": list(pair), "buses": n} for pair, n in group["routes"].most_common(3)],
            "days": sorted(group["days"]), "lat": point[0] if point else None, "lon": point[1] if point else None,
        })
    areas.sort(key=lambda a: (-a["buses"], a["name"]))
    return areas


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _when(area: dict) -> str:
    first, last = area.get("first"), area.get("last")
    if not first or not last or first == last:
        return ""
    return "all day" if first <= "00:30" and last >= "23:30" else f"{first} to {last}"


_BOILERPLATE = re.compile(
    r"^(?:rail\s+)?replacement\s+(?:bus(?:es)?|coach(?:es)?)(?:\s*(?:/|and|or)\s*coach(?:es)?)?\s+(?:services?\s+)?"
    r"(?:during\s+engineering\s+works?\s+)?(?:will\s+)?(?:depart|leave|operate|run|call|stop)s?\s+(?:from\s+)?", re.I)


def _short_stop(text: str, room: int = 120) -> str:
    """Where the buses leave, without the words every note starts with, and
    only its first part when long."""
    text = " ".join(str(text or "").split()).rstrip(".")
    text = (_BOILERPLATE.sub("", text) or text).split(". ")[0]
    # 'the Station forecourt' -> 'the station forecourt' (a name stays: 'Station Road')
    text = re.sub(r"\b(the|of the|at the)\s+Station\b(?!\s+(?:Road|Street|Approach|Square|Hill|Lane|Parade|Way))",
                  lambda m: m.group(1) + " station", text)
    if len(text) <= room:
        return text
    cut = max(text.rfind(mark, 0, room) for mark in (".", ";", ",", " ("))
    return text[:cut].rstrip() if cut > 30 else text[:room - 1].rstrip() + "…"


def _days_of(area: dict, days: list[date]) -> str:
    if len(days) == 1:
        return ""
    on = [d for d in days if d.isoformat() in area["days"]]
    return "both days" if len(on) == len(days) else ", ".join(d.strftime("%A") for d in on) + " only"


def national_board(areas: list[dict], clock: str, days: list[date], *, topic: str, path: str) -> dict:
    """Every area of works, for the national card and post."""
    from .uk_now import fit_post
    when = day_words(days)
    label = "today" if topic == "engineering" else "this weekend"
    buses = sum(a["buses"] for a in areas)
    rows, parts = [], []
    for n, area in enumerate(areas):
        companies = _and(area["operators"][:2]) if area["operators"] else ""
        detail = " · ".join(x for x in (_plural(area["buses"], "bus", "buses"), _when(area) or _days_of(area, days)) if x)
        if n < 4:
            rows.append({"label": (companies or "Replacement buses").upper(), "headline": area["name"], "detail": detail,
                         "tone": "bad" if area["buses"] >= 100 else "late"})
        parts.append((1 + n, f"{area['name']}: {_plural(area['buses'], 'bus', 'buses')}" + (f", {companies}" if companies else "")))
    if areas:
        head = (f"🚧 Rail engineering {label} ({when}): buses replace trains in {_plural(len(areas), 'area', 'areas')}, "
                f"{buses:,} replacement buses booked")
    else:
        head = f"🚧 Rail engineering {label} ({when}): no replacement buses booked"
    stations = sum(len(a["stations"]) for a in areas)
    small = " · ".join(x for x in (_plural(len(areas), "area", "areas") if areas else "", _plural(stations, "station", "stations") if stations else "") if x)
    lede = f"{head.split(': ', 1)[1].capitalize()}, {when}." if areas else f"No replacement buses are booked {label}."
    board = {"topic": topic, "clock": clock, "eyebrow": f"ENGINEERING · {when.upper()}", "big": f"{buses:,}",
             "big_label": "replacement buses" + (" today" if label == "today" else " this weekend"), "small": small,
             "empty": "No engineering works", "rows": rows, "post": fit_post(head, parts, TAGS), "lede": lede, "path": path}
    board["list"] = [{"label": (" · ".join(a["operators"][:2]) or "Replacement buses").upper(), "headline": a["name"],
                      "detail": " · ".join(x for x in (_plural(a["buses"], "bus", "buses"), _when(a), _days_of(a, days),
                                                       "stations: " + ", ".join(s["name"] for s in a["stations"][:10])) if x),
                      "tone": "late", "href": f"{path}/{a['key']}"} for a in areas]
    return board


def area_board(area: dict, clock: str, days: list[date], *, topic: str, path: str, stops: dict[str, list[dict]] | None = None) -> dict:
    """One area in detail: the card and post to answer an official notice with."""
    from .uk_now import fit_post
    when = day_words(days)
    stops = stops or {}
    # Where the buses leave from, at the busiest station that publishes it.
    catch = next(((s["name"], _short_stop(stop["description"])) for s in area["stations"]
                  for stop in stops.get(s["crs"], []) if stop.get("description")), None)
    rows = [{"label": f"{len(area['stations'])} STATIONS", "headline": " and ".join(s["name"] for s in area["stations"][:2]),
             "detail": f"and {len(area['stations']) - 2} more" if len(area["stations"]) > 2 else "", "tone": "late"}]
    if area["routes"]:
        route = area["routes"][0]
        rows.append({"label": "BUSIEST ROUTE", "headline": " to ".join(route["between"]),
                     "detail": _plural(route["buses"], "bus", "buses"), "tone": "late"})
    if area["operators"]:
        rows.append({"label": "TRAIN COMPANIES", "headline": _and(area["operators"][:2]),
                     "detail": f"and {len(area['operators']) - 2} more" if len(area["operators"]) > 2 else "", "tone": "good"})
    if catch:
        rows.append({"label": f"BUSES LEAVE · {catch[0].upper()}", "headline": catch[1][:1].upper() + catch[1][1:], "detail": "", "tone": "good"})
    timing = _when(area)
    on_days = _days_of(area, days)
    # A reply: the notice already names the area, so the post leads with the numbers.
    head = (f"🚌 {when}: {_plural(area['buses'], 'replacement bus', 'replacement buses')}"
            + (f", {timing}" if timing else "") + (f", {on_days}" if on_days else ""))
    # Least important (highest number) dropped first until it fits on X.
    # Where to catch the bus is what a notice never says: it goes first.
    parts = [(2, "Calling at " + ", ".join(s["name"] for s in area["stations"][:4])
              + (f" and {len(area['stations']) - 4} more" if len(area["stations"]) > 4 else ""))]
    if catch:
        parts.insert(0, (1, f"At {catch[0]}, buses leave from {catch[1].rstrip('.')}"))
    if area["operators"]:
        parts.append((3, "Trains affected: " + _and(area["operators"][:3])))
    if area["routes"]:
        parts.append((4, "Busiest: " + "; ".join(f"{' to '.join(r['between'])}, {_plural(r['buses'], 'bus', 'buses')}"
                                                  for r in area["routes"][:1])))
    parts.sort(key=lambda p: p[0])
    post = fit_post(head, parts, REPLY_TAGS)
    # A second reply, for the thread: whatever the first had no room for.
    left = [p for p in parts if p[1] not in post]
    more = fit_post("🚌 More detail", sorted(left), REPLY_TAGS) if left else ""
    small = " · ".join(x for x in (timing, _days_of(area, days)) if x)
    return {"topic": topic, "clock": clock, "eyebrow": f"ENGINEERING · {when.upper()}", "big": f"{area['buses']:,}",
            "big_label": "replacement buses", "small": small, "empty": "", "rows": rows[:4],
            "post": post, "more": more, "path": f"{path}/{area['key']}",
            "lede": f"Buses replace trains around {area['name']} ({when}): {_plural(area['buses'], 'bus', 'buses')}"
                    + (f", {timing}" if timing else "") + ".",
            "title": f"Rail replacement buses: {area['name']} ({when})", "heading": f"Buses replace trains: {area['name']}",
            "list": [{"label": s["crs"], "headline": s["name"], "detail": "", "tone": "late", "href": None} for s in area["stations"]]}
