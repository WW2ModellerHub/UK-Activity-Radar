"""UK roads, floods and weather right now, and everything at once: worth sharing.

Each board is built only from what the live map already holds, and has one
shape, so one card, one page and one post maker serve them all:

    {"topic", "clock", "eyebrow", "big", "big_label", "small", "empty",
     "rows": [{"label", "headline", "detail", "tone"}], "post", "lede"}

Like the shared pages, nothing here names a person or a private place: roads,
rivers, counties and broad warnings only.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone

from .post_layout import post_layout
from .road_impact import describe

POST_ROOM = 280 - 24          # X counts a link as 23 characters, plus a space
# A road needs a few problems before it is "the worst road".
MIN_FOR_BUSIEST_ROAD = 3
MIN_FOR_BUSIEST_AREA = 2
# Queues and delays past these are feed errors far more often than traffic.
MAX_BELIEVABLE_DELAY = 600
MAX_BELIEVABLE_QUEUE_M = 60_000
# Not road problems: matrix-sign messages, speed-limit signs, fire calls.
# Incidents once fetched from TomTom ("tomtom:") covered only the parts of the map people were
# looking at, so they would make the national count jump about.
_NOT_ROAD_PROBLEMS = ("nh-vms:", "nh-sma:", "nh-rlf:", "lfb:", "tomtom:")
_FLOOD_LEVELS = {"1": "Severe flood warning", "2": "Flood warning", "3": "Flood alert"}
_COLOURS = ("Red", "Amber", "Yellow")

# Words for each board's page and post.
TOPICS = {
    "roads": {"path": "/roads-now", "title": "UK roads right now: live incidents, closures and queues",
              "heading": "UK road incidents right now", "tags": "#UKtraffic #roadworks",
              "about": "Worked out from National Highways incidents and roadworks on England's motorways and major A roads, and roadworks reported by councils and utilities through Street Manager. Updated every minute."},
    "floods": {"path": "/floods-now", "title": "UK flood warnings right now: live from the Environment Agency",
               "heading": "Flood warnings in force right now", "tags": "#flooding #FloodAlert",
               "about": "Worked out from the Environment Agency's live flood warnings for England. Always check the Environment Agency or your local authority before you travel."},
    "weather": {"path": "/weather-now", "title": "UK weather warnings right now: live Met Office warnings",
                "heading": "UK weather warnings in force right now", "tags": "#UKweather #weatherwarning",
                "about": "Worked out from the Met Office's published severe weather warnings. Always check the Met Office for the full warning before you travel."},
    "uk": {"path": "/uk-now", "title": "The UK right now: live trains, planes, roads, floods and weather",
           "heading": "The UK right now", "tags": "#UKActivityRadar",
           "about": "Every live train, plane, bus, road incident, flood warning and weather warning the map is showing, in one place. Updated every minute."},
    "engineering": {"path": "/engineering-today", "title": "Rail engineering works today: where buses replace trains",
                    "heading": "Where buses replace trains today", "tags": "#engineeringworks #railreplacement",
                    "about": "Worked out from the rail replacement buses published in Network Rail's timetable for engineering works, grouped into areas by the stations they share. Each area has its own page with every station, the train companies affected and where the buses leave from. Check with your train company before you travel."},
    "weekend": {"path": "/engineering-weekend", "title": "Rail engineering works this weekend: where buses replace trains",
                "heading": "Where buses replace trains this weekend", "tags": "#engineeringworks #railreplacement",
                "about": "Worked out from the rail replacement buses published in Network Rail's timetable for this weekend's engineering works, grouped into areas by the stations they share. Check with your train company before you travel."},
    "didyouknow": {"path": "/did-you-know", "title": "Did you know? Facts about Britain's railways and skies",
                   "heading": "Did you know?", "tags": "#DidYouKnow #UKRail",
                   "about": "True facts worked out from the data behind the live map: the Office of Rail and Road's official station passenger numbers, Network Rail's timetable and live train running, and live aircraft positions. The live facts change through the day; the station facts change when new yearly figures come out."},
    "steam": {"path": "/steam-today", "title": "Steam trains and railtours today: specials on the UK main line",
              "heading": "Steam and specials on the main line today", "tags": "#steam #railtour #trainspotting",
              "about": "Every railtour and charter train booked on Network Rail's timetable for today, with where it starts, ends and calls. Most main-line steam runs as one of these; a train is called steam only once it is seen running as steam. Booked times can change on the day."},
}


def _x_length(text: str) -> int:
    """Length as X counts it: an emoji counts twice."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def fit_post(head: str, parts: list[tuple[int, str]], tags: str) -> str:
    """The headline, each fact on its own, then the tags (see post_layout); the
    least important facts (highest number) dropped first until it fits on X with the link."""
    parts = list(parts)

    def words(kept):
        return post_layout(head, [text for _, text in kept], tags)
    while parts and _x_length(words(parts)) > POST_ROOM:
        parts.remove(max(parts, key=lambda p: p[0]))
    return words(parts)


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def _row(label: str, headline: str, detail: str = "", tone: str = "good") -> dict:
    return {"label": label, "headline": headline, "detail": detail, "tone": tone}


def _board(topic: str, clock: str, *, big: int | None, big_label: str, small: str, empty: str,
           rows: list[dict], post: str, lede: str) -> dict:
    return {"topic": topic, "clock": clock, "eyebrow": f"{_EYEBROW[topic]} AT {clock}",
            "big": f"{big:,}" if big is not None else None, "big_label": big_label, "small": small, "empty": empty,
            "rows": rows[:4], "post": post, "lede": lede, "path": TOPICS[topic]["path"]}


_EYEBROW = {"roads": "UK ROADS", "floods": "UK FLOODS", "weather": "UK WEATHER", "uk": "THE UK", "steam": "SPECIALS"}


# --- Roads -----------------------------------------------------------------

def _km(metres: float) -> str:
    km = metres / 1000
    return f"{km:.1f} km" if km < 10 else f"{round(km)} km"


def road_facts(events, now: datetime | None = None) -> dict:
    """The headline facts about the roads, each None when there is nothing to say."""
    now = now or datetime.now(timezone.utc)
    live = []
    for event in events:
        if event.type not in {"road", "incident"} or str(event.id).startswith(_NOT_ROAD_PROBLEMS):
            continue
        details = event.details or {}
        if details.get("bus_disruption"):
            continue
        facts = describe(event, now)
        if facts["active"]:
            live.append((event, facts, details))
    incidents = [row for row in live if row[0].type == "incident"]
    works = [row for row in live if row[0].type == "road" and row[1]["worth_showing"]]

    def delay(row):
        minutes = row[2].get("delay_minutes")
        return minutes if isinstance(minutes, (int, float)) and 0 < minutes <= MAX_BELIEVABLE_DELAY else 0

    def queue(row):
        metres = row[2].get("queue_metres")
        return metres if isinstance(metres, (int, float)) and 0 < metres <= MAX_BELIEVABLE_QUEUE_M else 0

    def place(row):
        event, facts, _ = row
        return {"title": facts["title"], "what": facts["what"], "road": event.road, "where": facts["where"],
                "impact": facts["impact"]}

    def lanes(row):
        value = row[2].get("lanes_closed")
        return value if isinstance(value, int) else 0
    # The worst incident; on a quiet night, the worst closure for works.
    worst = max(incidents or works, key=lambda r: (r[1]["rank"], delay(r), queue(r), lanes(r)), default=None)
    longest_delay = max((r for r in live if delay(r) >= 10), key=delay, default=None)
    longest_queue = max((r for r in live if queue(r) >= 1000), key=queue, default=None)
    roads = Counter(r[0].road for r in incidents + works if r[0].road)
    # Full closures, motorways first, then A roads.
    shut = sorted((r for r in live if r[1]["what"] == "Road closed"),
                  key=lambda r: (not str(r[0].road or "").upper().startswith("M"), not str(r[0].road or "").upper().startswith("A"),
                                 str(r[0].road or "")))
    busiest = roads.most_common(1)[0] if roads else None
    return {
        "incidents": len(incidents),
        "closures": sum(1 for r in live if r[1]["what"] == "Road closed"),
        "crashes": sum(1 for r in incidents if r[1]["what"] == "Crash"),
        "roadworks": len(works),
        "worst": dict(place(worst), incident=worst[0].type == "incident") if worst else None,
        "longest_delay": dict(place(longest_delay), minutes=round(delay(longest_delay))) if longest_delay else None,
        "longest_queue": dict(place(longest_queue), metres=round(queue(longest_queue))) if longest_queue else None,
        "full_closures": [place(r) for r in shut[:3]],
        "busiest_road": {"road": busiest[0], "count": busiest[1]} if busiest and busiest[1] >= MIN_FOR_BUSIEST_ROAD else None,
    }


def roads_board(events, clock: str, now: datetime | None = None) -> dict:
    f = road_facts(events, now)
    rows, parts = [], []
    worst = f["worst"]
    if worst:
        rows.append(_row("WORST INCIDENT" if worst["incident"] else "BIGGEST CLOSURE", worst["title"],
                         worst["impact"] or worst["where"] or "", "bad" if worst["incident"] or worst["what"] == "Road closed" else "late"))
        parts.append((1, f"{'Worst' if worst['incident'] else 'Biggest closure'}: {worst['what'].lower() if worst['what'] != 'Road closed' else 'road closed'}"
                         f"{' on the ' + worst['where'] if worst['where'] else ''}"
                         f"{', ' + worst['impact'].lower().replace(' · ', ', ') if worst['impact'] else ''}"))
    shut = [c for c in f["full_closures"] if not (worst and c["where"] == worst["where"] and c["title"] == worst["title"])]
    if shut:
        first = shut[0]
        rows.append(_row(f"FULLY CLOSED · {first['road'] or 'ROAD'}".upper(), first["where"] or first["title"],
                         f"{_plural(f['closures'], 'road')} fully closed", "bad"))
        parts.append((2, "Fully closed: " + "; ".join(c["where"] or c["title"] for c in shut[:2])))
    delay = f["longest_delay"]
    if delay and worst and delay["where"] == worst["where"] and delay["title"] == worst["title"]:
        delay = None          # the worst incident already says so
    if delay:
        rows.append(_row(f"LONGEST DELAY · {delay['road'] or 'ROAD'}".upper(), f"{delay['minutes']} min", delay["where"] or "", "late"))
        parts.append((3, f"Longest delay: {delay['minutes']} min{' on the ' + delay['road'] if delay['road'] else ''}"))
    queue = f["longest_queue"]
    if queue:
        rows.append(_row(f"LONGEST QUEUE · {queue['road'] or 'ROAD'}".upper(), _km(queue["metres"]),
                         queue["where"] if queue["where"] and queue["where"] != queue["road"] else "", "late"))
        parts.append((4, f"Longest queue: {_km(queue['metres'])}{' on the ' + queue['road'] if queue['road'] else ''}"))
    busiest = f["busiest_road"]
    if busiest:
        rows.append(_row("BUSIEST ROAD", busiest["road"], f"{busiest['count']} closures and incidents", "late"))
        parts.append((5, f"Busiest road: {busiest['road']}, {busiest['count']} closures and incidents"))
    total = f["incidents"] + f["roadworks"]
    head = f"🚗 UK roads at {clock}: {_plural(total, 'closure or incident', 'closures and incidents')} on the main roads"
    if f["closures"]:
        head += f", {_plural(f['closures'], 'road')} fully closed"
    small = " · ".join(x for x in (_plural(f["incidents"], "incident") if f["incidents"] else "",
                                   _plural(f["roadworks"], "roadworks", "roadworks") if f["roadworks"] else "",
                                   _plural(f["closures"], "full closure") if f["closures"] else "",
                                   _plural(f["crashes"], "crash", "crashes") if f["crashes"] else "") if x)
    lede = (f"At {clock}, {_plural(f['incidents'], 'incident')} and {_plural(f['roadworks'], 'set')} of roadworks are "
            f"restricting traffic on the main roads" + (f", {_plural(f['closures'], 'road')} fully closed" if f["closures"] else "") + ".")
    return _board("roads", clock, big=total, big_label="closures and incidents now", small=small,
                  empty="No road incidents", rows=rows, post=fit_post(head, parts, TOPICS["roads"]["tags"]), lede=lede)


# --- Floods ----------------------------------------------------------------

def _flood_place(event) -> dict:
    details = event.details or {}
    return {"name": event.name, "river": details.get("river"), "county": details.get("county"),
            "level": _FLOOD_LEVELS.get(str(event.severity), "Flood warning")}


def flood_facts(events) -> dict:
    floods = [e for e in events if e.type == "flood" and str(e.severity) in _FLOOD_LEVELS]
    by_level = Counter(str(e.severity) for e in floods)
    worst = min(floods, key=lambda e: (int(e.severity), -(e.start_time.timestamp() if e.start_time else 0)), default=None)
    newest = max((e for e in floods if e.start_time), key=lambda e: e.start_time, default=None)
    counties = Counter((e.details or {}).get("county") for e in floods if (e.details or {}).get("county"))
    rivers = Counter((e.details or {}).get("river") for e in floods if (e.details or {}).get("river"))
    county = counties.most_common(1)[0] if counties else None
    river = rivers.most_common(1)[0] if rivers else None
    return {
        "total": len(floods), "severe": by_level["1"], "warnings": by_level["2"], "alerts": by_level["3"],
        "worst": _flood_place(worst) if worst else None,
        "newest": dict(_flood_place(newest), raised=newest.start_time.isoformat()) if newest and newest is not worst else None,
        "busiest_county": {"county": county[0], "count": county[1]} if county and county[1] >= MIN_FOR_BUSIEST_AREA else None,
        "busiest_river": {"river": river[0], "count": river[1]} if river and river[1] >= MIN_FOR_BUSIEST_AREA else None,
    }


def floods_board(events, clock: str) -> dict:
    f = flood_facts(events)
    rows, parts = [], []
    worst = f["worst"]
    if worst:
        rows.append(_row("MOST SERIOUS", worst["name"], worst["level"].lower(), "bad" if worst["level"] != "Flood alert" else "late"))
        parts.append((1, f"Most serious: {worst['level'].lower()}, {worst['name']}"))
    county = f["busiest_county"]
    if county:
        rows.append(_row("COUNTY WITH MOST", county["county"], f"{county['count']} in force", "late"))
        parts.append((2, f"Most in {county['county']}: {county['count']}"))
    river = f["busiest_river"]
    if river:
        rows.append(_row("RIVER WITH MOST", river["river"], f"{river['count']} in force", "late"))
        parts.append((3, f"River with most: {river['river']}, {river['count']}"))
    newest = f["newest"]
    if newest:
        rows.append(_row("LATEST", newest["name"], newest["level"].lower(), "late"))
        parts.append((4, f"Latest: {newest['name']}"))
    in_force = f["severe"] + f["warnings"]
    if f["total"]:
        head = f"🌊 UK floods at {clock}: " + ", ".join(x for x in (
            _plural(f["severe"], "severe flood warning") if f["severe"] else "",
            _plural(f["warnings"], "flood warning") if f["warnings"] else "",
            _plural(f["alerts"], "flood alert") if f["alerts"] else "") if x) + " in force"
    else:
        head = f"🌊 UK floods at {clock}: no flood warnings in force"
    kinds = [x for x in (_plural(f["severe"], "severe") if f["severe"] else "", _plural(f["warnings"], "warning") if f["warnings"] else "",
                         _plural(f["alerts"], "alert") if f["alerts"] else "") if x]
    small = " · ".join(kinds) if len(kinds) > 1 else ("Nothing in force from the Environment Agency" if not kinds else "")
    lede = (f"At {clock}, {head.split(': ', 1)[1]}." if f["total"] else f"At {clock}, there are no flood warnings or alerts in force.")
    return _board("floods", clock, big=f["total"], big_label="flood warnings" if in_force else "flood alerts",
                  small=small, empty="No flood warnings", rows=rows,
                  post=fit_post(head, parts, TOPICS["floods"]["tags"]), lede=lede)


# --- Weather ---------------------------------------------------------------

def _weather_kind(event) -> str:
    """'Amber • Wind' -> 'wind'."""
    name = str(event.name or "")
    kind = name.split("•", 1)[1].strip() if "•" in name else re.sub(r"(?i)\b(red|amber|yellow)\b|warning", "", name).strip()
    return (kind or "severe weather").lower()


def weather_facts(events) -> dict:
    warnings = [e for e in events if e.type == "weather" and str(e.severity).title() in _COLOURS]
    colours = Counter(str(e.severity).title() for e in warnings)
    rank = {c: n for n, c in enumerate(_COLOURS)}
    worst = min(warnings, key=lambda e: (rank[str(e.severity).title()], -(e.end_time.timestamp() if e.end_time else 0)), default=None)
    kinds = Counter(_weather_kind(e) for e in warnings)
    return {
        "total": len(warnings), "red": colours["Red"], "amber": colours["Amber"], "yellow": colours["Yellow"],
        "worst": {"colour": str(worst.severity).title(), "kind": _weather_kind(worst), "headline": worst.subtitle or "",
                  "until": worst.end_time.isoformat() if worst.end_time else None} if worst else None,
        "kinds": [{"kind": k, "count": n} for k, n in kinds.most_common()],
    }


def _until(iso: str | None) -> str:
    if not iso:
        return ""
    from zoneinfo import ZoneInfo
    moment = datetime.fromisoformat(iso).astimezone(ZoneInfo("Europe/London"))
    return f"until {moment.strftime('%a %H:%M')}"


def weather_board(events, clock: str) -> dict:
    f = weather_facts(events)
    rows, parts = [], []
    worst = f["worst"]
    if worst:
        tone = "bad" if worst["colour"] in {"Red", "Amber"} else "late"
        rows.append(_row("MOST SERIOUS", f"{worst['colour']} warning: {worst['kind']}", _until(worst["until"]), tone))
        parts.append((1, f"Most serious: {worst['colour'].lower()} warning for {worst['kind']}"
                         f"{' ' + _until(worst['until']) if worst['until'] else ''}"))
    for n, kind in enumerate(k for k in f["kinds"] if not worst or k["kind"] != worst["kind"] or k["count"] > 1):
        rows.append(_row(kind["kind"].upper(), _plural(kind["count"], "warning"), "", "late"))
        parts.append((2 + n, f"{kind['kind'].capitalize()}: {_plural(kind['count'], 'warning')}"))
    if f["total"]:
        head = f"⚠️ UK weather at {clock}: " + ", ".join(x for x in (
            f"{f['red']} red" if f["red"] else "", f"{f['amber']} amber" if f["amber"] else "",
            f"{f['yellow']} yellow" if f["yellow"] else "") if x) + f" warning{'s' if f['total'] != 1 else ''} in force"
    else:
        head = f"🌤️ UK weather at {clock}: no Met Office weather warnings in force"
    small = " · ".join(x for x in (f"{f['red']} red" if f["red"] else "", f"{f['amber']} amber" if f["amber"] else "",
                                   f"{f['yellow']} yellow" if f["yellow"] else "") if x) or "All clear from the Met Office"
    lede = f"At {clock}, {head.split(': ', 1)[1]}."
    return _board("weather", clock, big=f["total"], big_label="weather warnings in force", small=small,
                  empty="No weather warnings", rows=rows, post=fit_post(head, parts, TOPICS["weather"]["tags"]), lede=lede)


# --- Everything ------------------------------------------------------------

def overview_board(clock: str, *, live_total: int, buses: int, rail: dict, sky: dict, roads: dict,
                   floods: dict, weather: dict) -> dict:
    """Trains, planes, roads, floods and weather in one card. Takes the other
    boards' facts, so the numbers always agree with theirs."""
    rows, parts = [], []
    running = rail.get("running") or 0
    if running:
        on_time = rail.get("percent_on_time")
        rows.append(_row("TRAINS", _plural(running, "train") + " running", f"{on_time}% on time" if on_time is not None else "",
                         "good" if (on_time or 0) >= 80 else "late"))
        parts.append((1, f"{running:,} trains running" + (f", {on_time}% on time" if on_time is not None else "")))
    if sky.get("up"):
        rows.append(_row("PLANES", f"{sky['up']:,} in the air", f"{sky['military']} military" if sky.get("military") else "", "good"))
        parts.append((2, f"{sky['up']:,} aircraft in the air"))
    incidents = roads.get("big") or "0"
    rows.append(_row("ROADS", f"{incidents} closures and incidents", roads.get("small", "").split(" · ")[0] if roads.get("small") else "",
                     "late" if incidents != "0" else "good"))
    parts.append((3, f"{incidents} road closures and incidents"))
    flood_count, weather_count = int(str(floods.get("big") or 0).replace(",", "")), int(str(weather.get("big") or 0).replace(",", ""))
    if weather_count and (weather_count >= flood_count or not flood_count):
        rows.append(_row("WEATHER", _plural(weather_count, "warning"), weather.get("small", ""), "bad"))
    else:
        flood_words = f"{flood_count:,} {floods.get('big_label', 'flood warnings')}" if flood_count else "No flood warnings"
        rows.append(_row("FLOODS", flood_words.replace("1 flood warnings", "1 flood warning").replace("1 flood alerts", "1 flood alert"),
                         floods.get("small", "") if flood_count else "", "bad" if floods.get("big_label") == "flood warnings" and flood_count else
                         ("late" if flood_count else "good")))
    flood_post = f"{flood_count:,} {floods.get('big_label', 'flood warnings')}" if flood_count else "No flood warnings"
    parts.append((4, re.sub(r"^1 (flood \w+?)s$", r"1 \1", flood_post)))
    parts.append((5, f"{_plural(weather_count, 'weather warning')}" if weather_count else "No weather warnings"))
    if buses:
        parts.append((6, f"{buses:,} buses tracked"))
    head = f"🇬🇧 The UK at {clock}: {live_total:,} trains, planes, buses and more live on the map"
    small = " · ".join(x for x in (f"{buses:,} buses" if buses else "",
                                   _plural(weather_count, "weather warning") if weather_count and rows[-1]["label"] != "WEATHER" else "") if x)
    lede = (f"At {clock}, the live map is following {live_total:,} trains, planes, buses and more"
            + (f": {running:,} trains running" if running else "") + (f", {sky['up']:,} aircraft in the air" if sky.get("up") else "")
            + f" and {incidents} road closures and incidents.")
    return _board("uk", clock, big=live_total, big_label="live on the map now", small=small, empty="Nothing reporting",
                  rows=rows, post=fit_post(head, parts, TOPICS["uk"]["tags"]), lede=lede)


# --- Steam and specials ----------------------------------------------------

def _calls_at(special: dict) -> str:
    stops = [c["name"] for c in special.get("calls") or [] if not c.get("passes")][1:-1]
    return " · calls at " + ", ".join(stops[:8]) + (" and more" if len(stops) > 8 else "") if stops else ""


def _short(name: str) -> str:
    """'Kingswear (for Dartmouth)' -> 'Kingswear': the card has one line."""
    return re.sub(r"\s*\(.*?\)", "", name).strip() or name


def _routes(specials: list[dict]) -> list[dict]:
    """Shuttles run the same route many times: one entry per route and
    operator, either way round, in the order the first run sets off."""
    routes: dict[tuple, dict] = {}
    for special in specials:
        key = (frozenset((special["origin"], special["destination"])), special.get("operator"))
        route = routes.setdefault(key, {"first": special, "runs": [], "ways": set()})
        route["runs"].append(special)
        route["ways"].add((special["origin"], special["destination"]))
    return list(routes.values())


def steam_board(specials: list[dict], clock: str, day_words: str, steam_uids: frozenset[str] = frozenset(),
                now: datetime | None = None) -> dict:
    """Today's railtours and charters (see rail_specials), one row per route,
    those still to run first. Empty coaches and engine moves are listed only
    on a day with no tour."""
    from .rail_specials import describe
    tours = [s for s in specials if s["kind"] in {"railtour", "special"}]
    moves = [s for s in specials if s not in tours]
    shown = tours or moves
    routes = _routes(shown)
    if now is not None:
        later = [r for r in routes if any(datetime.fromisoformat(s["ends_at"]) >= now for s in r["runs"])]
        routes = later + [r for r in routes if r not in later]
    rows, parts = [], []
    for n, route in enumerate(routes):
        first = route["first"]
        steam = any(s["uid"] in steam_uids for s in route["runs"])
        back = len(route["ways"]) > 1
        where = f"{_short(first['origin'])} to {_short(first['destination'])}"
        runs = len(route["runs"])
        label = f"{first['departs']} · {first['headcode']}" if runs == 1 else f"From {first['departs']} · {runs} runs"
        detail = " · ".join(x for x in (first.get("operator") or describe(first), "return" if back else "",
                                         "steam now" if steam else "") if x)
        if n < 4:
            rows.append(_row(label.upper(), where, detail, "bad" if steam else "good"))
        parts.append((1 + n, f"{first['departs']} {where}{' and back' if back else ''}"
                      + (f", {first['operator']}" if first.get("operator") else "")
                      + (f" ({runs} runs)" if runs > 1 else "") + (", running as steam" if steam else "")))
    steam_count = sum(1 for s in shown if s["uid"] in steam_uids)
    trains = _plural(len(shown), "special train") + ("" if len(routes) == len(shown) else f" on {_plural(len(routes), 'route')}")
    if tours:
        head = f"🚂 Steam and specials {day_words}: {trains}, often steam-hauled"
    elif moves:
        head = f"🚂 Specials on the main line {day_words}: no railtours, {_plural(len(moves), 'charter move')} booked"
    else:
        head = f"🚂 Steam and specials {day_words}: no railtours booked on the main line"
    small = " · ".join(x for x in (f"{steam_count} running as steam" if steam_count else "",
                                   f"on {_plural(len(routes), 'route')}" if len(routes) != len(shown) else "",
                                   _plural(len(moves), "stock or engine move") if tours and moves else "") if x)
    lede = f"At {clock}, {head.split(': ', 1)[1]}."
    board = _board("steam", clock, big=len(shown), big_label="special trains today" if tours else "charter moves today",
                   small=small, empty="No railtours booked today", rows=rows,
                   post=fit_post(head, parts, TOPICS["steam"]["tags"]), lede=lede)
    # The page lists every train, with its calls; the card has room for four routes.
    board["list"] = [_row(f"{s['departs']} · {s['headcode']}", f"{s['origin']} to {s['destination']}",
                          describe(s, steam_live=s["uid"] in steam_uids) + _calls_at(s),
                          "bad" if s["uid"] in steam_uids else "good")
                     for s in specials]
    return board
