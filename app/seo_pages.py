"""Readable pages for search engines and people: one per station, one per
train operator, and an index of each.

People search "Rugby departures", "Avanti delays today". A map that draws
itself in the browser gives a search engine nothing to read, so these pages
are written on the server with the live facts in them, and link into the
live map.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
_SUFFIX = re.compile(r"\s+(rail(way)?\s+station|station)$", re.I)
_SMALL = {"and", "of", "on", "upon", "the", "in", "by", "le", "la", "de"}
_KEEP_UPPER = {"DLR", "UK", "LUL", "II"}


def tidy_name(name: str) -> str:
    """'Rugby Rail Station' -> 'Rugby'; 'LONDON EUSTON' -> 'London Euston'."""
    text = _SUFFIX.sub("", str(name or "").strip())
    if text.isupper() or text.islower():
        words = []
        for index, word in enumerate(text.split()):
            low = word.lower()
            if word.upper() in _KEEP_UPPER:
                words.append(word.upper())
            elif index and low in _SMALL:
                words.append(low)
            else:
                parts = low.split("-")
                words.append("-".join(part if i and part in _SMALL else part[:1].upper() + part[1:] for i, part in enumerate(parts)))
        text = " ".join(words)
    return text.replace("Intl", "International").strip()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower().replace("&", " and ")).strip("-")


def station_path(name: str, crs: str) -> str:
    return f"/station/{slug(name)}-{crs.lower()}"


def operator_path(name: str) -> str:
    return f"/operator/{slug(name)}"


def crs_from_path(value: str) -> str | None:
    match = re.fullmatch(r"[a-z0-9-]*?-?([a-z]{3})", str(value or "").lower())
    return match.group(1).upper() if match else None


def directory(places: list[dict]) -> list[dict]:
    """One row per station: name, CRS code, position, path. Sorted by name."""
    seen: dict[str, dict] = {}
    for place in places:
        crs = str(place.get("crs") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", crs):
            continue
        name = tidy_name(place.get("name") or crs)
        try:
            lat, lon = float(place["lat"]), float(place["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        # NaPTAN names ("Rugby Rail Station") read better than timetable ones.
        current = seen.get(crs)
        if current is None or ("station" in str(place.get("name", "")).lower() and not current["naptan"]):
            seen[crs] = {"crs": crs, "name": name, "lat": lat, "lon": lon, "path": station_path(name, crs),
                         "naptan": "station" in str(place.get("name", "")).lower()}
    return sorted(seen.values(), key=lambda row: (row["name"].lower(), row["crs"]))


def _now_clock() -> str:
    return datetime.now(LONDON).strftime("%H:%M")


def _clock(value) -> str:
    text = str(value or "")
    if "T" in text:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(LONDON).strftime("%H:%M")
        except ValueError:
            return ""
    return text[:5]


def _json_for_script(value: dict) -> str:
    """Serialize JSON-LD without turning data into HTML entities.

    Script contents are raw text in HTML, so ``html.escape`` corrupts names
    such as "A & B" into the literal value "A &amp; B". Escaping the handful
    of characters that can end or confuse a script element keeps the JSON
    valid and preserves the original value after parsing.
    """
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _breadcrumbs(origin: str, canonical: str, items: list[tuple[str, str]]) -> dict:
    return {
        "@type": "BreadcrumbList",
        "@id": f"{canonical}#breadcrumb",
        "itemListElement": [
            {"@type": "ListItem", "position": index, "name": name, "item": origin + path}
            for index, (name, path) in enumerate(items, start=1)
        ],
    }


_SEO_CSS: str | None = None


def _seo_css() -> str:
    """The page stylesheet, inlined: one fewer request before the page can draw.

    Lighthouse flagged the external stylesheet as render-blocking on every
    content page; at under 7 KB it costs less inline than a round trip.
    """
    global _SEO_CSS
    if _SEO_CSS is None:
        from pathlib import Path
        try:
            _SEO_CSS = (Path(__file__).resolve().parent / "static" / "seo.css").read_text(encoding="utf-8")
        except OSError:
            _SEO_CSS = ""
    return _SEO_CSS.replace("</", "<\\/")


# The hub pages one level under the home page, and what their breadcrumb says.
HUB_NAMES = {"/stations": "Stations", "/towns": "Towns", "/journeys": "Journeys", "/buses": "Buses", "/fleet": "Bus fleets",
             "/airports": "Airports", "/operators": "Train operators", "/railway-lines": "Railway lines"}


def _with_hub_breadcrumb(canonical: str, json_ld: dict | None) -> dict | None:
    """A hub page (Stations, Towns…) gets Home › Hub, like every page under it."""
    site = re.match(r"https?://[^/]+", canonical)
    path = canonical[site.end():] if site else canonical
    if not json_ld or "@graph" in json_ld or path not in HUB_NAMES:
        return json_ld
    page = {key: value for key, value in json_ld.items() if key != "@context"}
    return {"@context": json_ld.get("@context", "https://schema.org"),
            "@graph": [page, _breadcrumbs(site.group(0) if site else "", canonical, [("Home", "/"), (HUB_NAMES[path], path)])]}


BRAND_SUFFIX = " | UK Activity Radar"
TITLE_ROOM = 62


def search_title(title: str) -> str:
    """The title without the brand when the brand would push it past what search results show.

    Long templated titles ("Bus 38A Witham Allectus Way – Halstead Ramsey School
    timetable and live buses | Stephensons of Essex | UK Activity Radar", 120
    characters) were cut off mid-way, and Google rewrites titles it cuts.
    """
    if len(title) > TITLE_ROOM and title.endswith(BRAND_SUFFIX):
        return title[: -len(BRAND_SUFFIX)]
    return title


def _live_card(url: str) -> str:
    """A live card's address, new each minute.

    X keeps a link's card for days: posting /sky-now at 20:31 showed the
    picture it had fetched at 21:26 another day. With the minute in the
    picture's address (and in the link shared, see live_link), each post
    gets the picture of its own moment.
    """
    return f"{url}?at={time.strftime('%Y%m%d%H%M', time.gmtime())}"


def live_link(url: str) -> str:
    """The link to share for a live page: the same page, an address of its own this minute."""
    return _live_card(url)


def _shell(*, title: str, description: str, canonical: str, body: str, json_ld: dict | None = None,
           index: bool = True, image: str | None = None) -> str:
    title = search_title(title)
    site = re.match(r"https?://[^/]+", canonical).group(0) if re.match(r"https?://[^/]+", canonical) else ""
    json_ld = _with_hub_breadcrumb(canonical, json_ld)
    ld = f'<script type="application/ld+json">{_json_for_script(json_ld)}</script>' if json_ld else ""
    return f"""<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><meta name="description" content="{escape(description, quote=True)}">
<link rel="canonical" href="{escape(canonical, quote=True)}"><meta name="robots" content="{'index,follow,max-image-preview:large' if index else 'noindex,follow'}">
<meta property="og:type" content="website"><meta property="og:site_name" content="UK Activity Radar">
<meta property="og:title" content="{escape(title, quote=True)}"><meta property="og:description" content="{escape(description, quote=True)}">
<meta property="og:url" content="{escape(canonical, quote=True)}"><meta property="og:image" content="{escape(image or site + '/card.png', quote=True)}">
<meta name="twitter:card" content="summary_large_image"><meta name="theme-color" content="#ffffff">
<link rel="icon" href="/favicon.ico" sizes="48x48"><link rel="icon" href="/static/brand/logo.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><style>{_seo_css()}</style>{ld}</head>
<body><header class="top"><a class="brand" href="/"><img src="/static/brand/logo.svg" width="32" height="32" alt="">UK Activity Radar</a><nav><a href="/">Live map</a><a href="/towns">Towns</a><a href="/journeys">Journeys</a><a href="/stations">Stations</a><a href="/operators">Operators</a><a href="/railway-lines">Lines</a><a href="/buses">Buses</a><a href="/airports">Airports</a><a href="/discover-archive">Finds</a><a href="/military-aircraft-tracker">Aircraft</a><a href="/guides">Guides</a></nav></header>
<main>{body}</main>
<footer><a href="/">Live map</a> · <a href="/live" target="_blank" rel="noopener">▶ Watch live on YouTube</a> · <a href="/stations">All stations</a> · <a href="/operators">Train operators</a> · <a href="/military-aircraft-tracker">Aircraft trackers</a> · <a href="/guides">Tracking guides</a> · <a href="/about">About</a> · <a href="/data-licences">Data licences</a> · <a href="https://x.com/ActivityRadarUK" target="_blank" rel="noopener me">Follow @ActivityRadarUK on X ↗</a><p>Times and delays from Network Rail open data. Contains information of Network Rail Infrastructure Limited.</p></footer>
</body></html>"""


def _status(row: dict) -> tuple[str, str]:
    if row.get("cancelled") or "cancel" in str(row.get("status", "")).lower():
        return "Cancelled", "bad"
    delay = row.get("delay_minutes")
    if isinstance(delay, (int, float)) and delay >= 1:
        expected = _clock(row.get("expected"))
        text = f"Expected {expected}" if expected and expected != _clock(row.get("scheduled")) else f"{round(delay)} min late"
        # The railway counts up to five minutes as on time; so do we.
        return text, ("bad" if delay >= 15 else "late" if delay >= 5 else "good")
    if isinstance(delay, (int, float)):
        return "On time", "good"
    return "Scheduled", ""


_USAGE: dict | None = None


def station_usage(crs: str) -> dict | None:
    """Official yearly passenger numbers for a station (ORR table 1415), bundled."""
    global _USAGE
    if _USAGE is None:
        import json
        from pathlib import Path
        try:
            _USAGE = json.loads((Path(__file__).resolve().parent / "assets" / "station_usage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _USAGE = {"stations": {}}
    row = (_USAGE.get("stations") or {}).get(str(crs or "").upper())
    return {**row, "latest": _USAGE.get("latest"), "ranked": _USAGE.get("ranked")} if row else None


def _people(value: int) -> str:
    return f"{value / 1_000_000:.1f} million" if value >= 1_000_000 else f"{value:,}"


def _day_label(day: str) -> str:
    from datetime import date
    try:
        return date.fromisoformat(day).strftime("%A %-d %B")
    except ValueError:
        return day


def replacement_stops_html(name: str, stops: list[dict]) -> str:
    """Where rail replacement buses leave from (Rail Data Marketplace), each place once."""
    seen, items = set(), []
    for stop in stops or []:
        text = stop.get("description") or ""
        if not text or text in seen:
            continue
        seen.add(text)
        where = f"/?lat={stop['lat']}&lon={stop['lon']}&zoom=18"
        items.append(f'<li>{escape(text)} <a href="{escape(where)}">Show on the map</a></li>')
    if not items:
        return ""
    return (f'<section class="replacement-stops"><h2>Rail replacement buses at {escape(name)}</h2>'
            f'<p>When buses replace trains, they leave from here:</p><ul>{"".join(items[:4])}</ul>'
            '<p class="source">Rail replacement stop locations from the Rail Delivery Group (Rail Data Marketplace).</p></section>')


def _works_link(crs: str | None, days: list[dict]) -> str:
    """'All the works around here today' (or this weekend): the area page."""
    if not crs:
        return ""
    from datetime import date as _date, datetime as _datetime

    from .engineering_works import weekend_days
    from .timeutils import london_tz
    today = _datetime.now(london_tz()).date()
    booked = {str(d.get("day")) for d in days}
    if today.isoformat() in booked:
        return f'<p><a class="button secondary" href="/engineering-today/{escape(crs.lower())}">See all the works around here today</a></p>'
    if booked & {d.isoformat() for d in weekend_days(today)}:
        return f'<p><a class="button secondary" href="/engineering-weekend/{escape(crs.lower())}">See all the works around here this weekend</a></p>'
    return ""


def engineering_html(name: str, days: list[dict], stops: list[dict] | None = None, crs: str | None = None) -> str:
    """Engineering works: the days this week when buses replace trains here."""
    if not days:
        return replacement_stops_html(name, stops or [])
    items = "".join(
        "<li><strong>{}</strong>: {} replacement bus{}{}{}</li>".format(
            escape(_day_label(d["day"])), d["buses"], "es" if d["buses"] != 1 else "",
            f", {escape(d['first'])} to {escape(d['last'])}" if d.get("first") and d.get("last") else "",
            f", serving {escape(', '.join(tidy_name(p) for p in d.get('between', [])[:4]))}" if d.get("between") else "")
        for d in days[:7])
    return (f'<section class="engineering"><h2>Engineering works at {escape(name)}</h2>'
            f'<p>Buses replace some trains on these days, from the published timetable:</p><ul>{items}</ul>'
            '<p class="source">Check with the train company before you travel.</p>' + _works_link(crs, days) + '</section>'
            + replacement_stops_html(name, stops or []))


def station_notices_html(name: str, notices: list[dict]) -> str:
    """Official disruption messages now (National Rail, via the Rail Data Marketplace)."""
    if not notices:
        return ""
    items = "".join(
        f'<li class="notice-{escape(n["severity"].lower())}"><b>{escape(n["category"])}</b> {escape(n["text"])}'
        + (f' <a href="{escape(n["link"])}" rel="noopener">More</a>' if n.get("link") else "") + "</li>"
        for n in notices)
    return (f'<section class="station-notices"><h2>Disruption at {escape(name)} now</h2><ul>{items}</ul>'
            '<p class="source">From National Rail (Rail Data Marketplace).</p></section>')


def station_knowledge_html(name: str, knowledge) -> str:
    """Facilities from the National Rail Knowledgebase: what a traveller asks before going."""
    from .station_knowledge import facts, replacement_bus_note
    station = knowledge.get("station") if isinstance(knowledge, dict) and "station" in knowledge else knowledge
    rows = facts(station)
    if not rows:
        return ""
    items = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>" for label, value in rows)
    bus = replacement_bus_note(station)
    bus_html = f'<p><strong>Replacement buses:</strong> {escape(bus)}</p>' if bus else ""
    return (f'<section class="station-knowledge"><h2>At {escape(name)} station</h2><dl class="station-kb">{items}</dl>{bus_html}'
            '<p class="source">Station information from the National Rail Knowledgebase (Rail Data Marketplace).</p></section>')


def station_facts_html(crs: str, name: str, facts: dict, paths: dict[str, str]) -> tuple[str, str]:
    """Quick facts as chips, then where the station's trains go direct today.

    Built only from data we hold: the timetable (direct destinations and
    trains a day), ORR station usage (how busy) and NaPTAN (bus stops close
    by). Staffing, step-free access and parking need the station
    knowledgebase feed and are added when it is connected.
    """
    direct = facts.get("direct") or {}
    destinations = direct.get("destinations") or []
    usage = station_usage(crs) or {}
    chips = []
    if destinations:
        chips.append(f"{len(destinations):,} direct destination{'s' if len(destinations) != 1 else ''}")
    if direct.get("trains"):
        chips.append(f"{direct['trains']:,} departure{'s' if direct['trains'] != 1 else ''} today")
    if usage.get("rank"):
        chips.append(f"{usage['rank']:,}{_ordinal(usage['rank'])} busiest in Britain")
    if facts.get("bus_stops"):
        chips.append(f"{facts['bus_stops']} bus stop{'s' if facts['bus_stops'] != 1 else ''} within 400 m")
    works = engineering_html(name, facts.get("engineering") or [], facts.get("replacement_stops") or [], crs)
    works = station_notices_html(name, facts.get("notices") or []) + station_knowledge_html(name, facts.get("knowledge")) + works
    if not chips:
        return works, ""
    chip_html = "".join(f"<li>{escape(chip)}</li>" for chip in chips)
    rows = "".join(
        "<li>{}<small>{} train{} today</small></li>".format(
            f'<a href="{escape(paths[d["crs"]])}">{escape(tidy_name(d["name"]))}</a>' if d["crs"] in paths else escape(tidy_name(d["name"])),
            d["trains"], "s" if d["trains"] != 1 else "")
        for d in destinations[:40])
    more = f"<p>And {len(destinations) - 40} more stations.</p>" if len(destinations) > 40 else ""
    section = (f'<h2>Direct trains from {escape(name)}</h2><p>Stations you can reach from {escape(name)} today without changing, '
               f'with how many trains go there.</p><ul class="links direct-list">{rows}</ul>{more}') if rows else ""
    return f'<ul class="station-facts" aria-label="{escape(name)} at a glance">{chip_html}</ul>{works}', section


_FOOTFALL: dict | None = None
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def station_footfall_html(crs: str, name: str) -> str:
    """Busiest days at Network Rail's managed stations: people entering the concourse, by day of the week."""
    global _FOOTFALL
    if _FOOTFALL is None:
        import json
        from pathlib import Path
        try:
            _FOOTFALL = json.loads((Path(__file__).resolve().parent / "assets" / "station_footfall.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _FOOTFALL = {"stations": {}}
    row = (_FOOTFALL.get("stations") or {}).get(str(crs or "").upper())
    if not row or len(row.get("weekday") or []) != 7:
        return ""
    week = row["weekday"]
    top = max(week) or 1
    busiest, quietest = _WEEKDAYS[week.index(max(week))], _WEEKDAYS[week.index(min(week))]
    year = _FOOTFALL.get("year")
    bars = "".join(
        f'<li><span>{day[:3]}</span><i style="width:{max(2, round(value * 100 / top))}%"></i><b>{value:,}</b></li>'
        for day, value in zip(_WEEKDAYS, week))
    peak = ""
    if row.get("busiest_day") and row.get("busiest"):
        from datetime import date
        try:
            peak = f" Its busiest day of {year} was {date.fromisoformat(row['busiest_day']).strftime('%A %-d %B')}, with {row['busiest']:,} people."
        except ValueError:
            peak = ""
    return f"""<h2>Busiest days at {escape(name)}</h2>
<p>{escape(busiest)}s are busiest and {escape(quietest)}s quietest: on average {max(week):,} and {min(week):,} people came into the station each day in {year}.{escape(peak)}</p>
<ul class="usage-bars" aria-label="People entering the station by day of the week">{bars}</ul>
<p class="source">Source: Network Rail daily concourse footfall, {year} (Rail Data Marketplace). Counts people entering the concourse.</p>"""


def station_usage_html(crs: str, name: str) -> str:
    row = station_usage(crs)
    footfall = station_footfall_html(crs, name)
    if not row:
        return footfall
    years = list(row["usage"].items())
    latest_year, latest = years[-1]
    lines = [f"About <strong>{_people(latest)}</strong> passenger entries and exits in {escape(latest_year)}"
             + (f", the {row['rank']:,}{_ordinal(row['rank'])} busiest of {row['ranked']:,} stations in Great Britain." if row.get("rank") else ".")]
    if len(years) > 1 and years[-2][1]:
        change = (latest - years[-2][1]) * 100 / years[-2][1]
        lines.append(f"{'Up' if change >= 0 else 'Down'} {abs(change):.0f}% on {escape(years[-2][0])}.")
    pre = row["usage"].get("2019-20")
    if pre:
        lines.append(f"{round(latest * 100 / pre)}% of its level before the pandemic (2019-20).")
    if row.get("interchanges"):
        lines.append(f"About {_people(row['interchanges'])} people change trains here a year.")
    top = max(value for _, value in years) or 1
    bars = "".join(
        f'<li><span>{escape(year)}</span><i style="width:{max(2, round(value * 100 / top))}%"></i><b>{_people(value)}</b></li>'
        for year, value in years)
    where = ", ".join(x for x in (row.get("district"), row.get("region")) if x)
    return f"""<h2>How busy is {escape(name)}?</h2>
<p>{" ".join(lines)}{f" In {escape(where)}." if where else ""}</p>
<ul class="usage-bars" aria-label="Passenger entries and exits by year">{bars}</ul>
<p class="source">Source: Office of Rail and Road, Estimates of station usage (table 1415), financial years April to March. Open Government Licence v3.0.</p>""" + footfall


def _ordinal(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _fare_note(row: dict) -> str:
    """ · from £12.00: the cheapest walk-up single to where the train is going."""
    fare = row.get("fare") or {}
    return f" · from £{fare['pence'] / 100:.2f}" if fare.get("pence") else ""


def station_page(
    origin: str,
    station: dict,
    board: dict | None,
    nearby: list[dict],
    operator_rows: list[dict],
    trainline_affiliate_url: str = "",
    facts: dict | None = None,
    paths: dict[str, str] | None = None,
    popular: list[dict] | None = None,
) -> str:
    name, crs = station["name"], station["crs"]
    facts_chips, direct_section = station_facts_html(crs, name, facts or {}, paths or {})
    departures = [row for row in (board or {}).get("departures") or [] if int(row.get("minutes") or 0) >= -2][:12]
    rows, late, cancelled, known = [], 0, 0, 0
    operators: list[str] = []
    destinations: list[str] = []
    platforms: set[str] = set()
    for row in departures:
        status, tone = _status(row)
        known += tone in {"good", "late", "bad"}
        late += tone in {"late", "bad"} and status != "Cancelled"
        cancelled += status == "Cancelled"
        operator = row.get("operator_name") or ""
        if operator and operator not in operators:
            operators.append(operator)
        platform = row.get("platform") or (f"usually {row['usual_platform']['platform']}" if row.get("usual_platform") else "")
        destination = tidy_name(row.get("destination") or "")
        if destination and destination not in destinations:
            destinations.append(destination)
        if platform:
            platforms.add(str(platform))
        rows.append(
            f"<tr><td class=time>{escape(_clock(row.get('scheduled')))}</td>"
            f"<td><strong>{escape(tidy_name(row.get('destination') or ''))}</strong><small>{escape(operator)}{_fare_note(row)}</small></td>"
            f"<td>{escape(str(platform))}</td><td class=\"status {tone}\">{escape(status)}</td></tr>"
        )
    if board is None:
        # The light version, served while the server is busy: no board, and
        # no claim that nothing is due.
        summary = f"Live departures, platforms and delays for {escape(name)} are on the live map."
    elif not departures:
        summary = f"No departures are due from {escape(name)} in the next few hours."
    else:
        parts = [f"{known - late - cancelled} of the next {len(departures)} trains are on time or within 5 minutes"] if known else []
        if late:
            parts.append(f"{late} running late")
        if cancelled:
            parts.append(f"{cancelled} cancelled")
        summary = (", ".join(parts) or f"The next {len(departures)} departures") + f" (at {_now_clock()})."
    status_by_name = {row["operator"]: row for row in operator_rows}
    operator_links = "".join(
        f'<li><a href="{escape(operator_path(op))}">{escape(op)}</a> <span class="pill {escape(status_by_name[op]["status"])}">{escape(status_by_name[op]["label"])}</span></li>'
        if op in status_by_name else f"<li>{escape(op)}</li>"
        for op in operators
    )
    nearby_links = "".join(f'<li><a href="{escape(s["path"])}">{escape(s["name"])}</a></li>' for s in nearby)
    table = (f'<table class="board"><thead><tr><th>Due</th><th>Going to</th><th>Plat.</th><th>Status</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
             if rows else "")
    on_time = max(0, known - late - cancelled)
    on_time_percent = round(on_time * 100 / known) if known else None
    snapshot = ""
    if departures:
        segments = ""
        if known:
            segment_rows = (("good", on_time, "On time or within 5 minutes"), ("late", late, "More than 5 minutes late"), ("bad", cancelled, "Cancelled"))
            segments = "".join(
                f'<i class="{tone}" style="width:{count * 100 / known:.2f}%" title="{escape(label)}: {count}"></i>'
                for tone, count, label in segment_rows if count
            )
        status_summary = f"{on_time} on time or within 5 minutes, {late} late and {cancelled} cancelled"
        direct = "".join(f"<span>{escape(value)}</span>" for value in destinations[:6])
        snapshot = f'''<section class="station-snapshot" aria-labelledby="snapshot-title"><h2 id="snapshot-title">Live station snapshot</h2>
<div class="stat-grid"><div><strong>{len(departures)}</strong><span>departures loaded</span></div><div><strong>{len(destinations)}</strong><span>destinations</span></div><div><strong>{str(on_time_percent) + '%' if on_time_percent is not None else '—'}</strong><span>on time within 5 min</span></div><div><strong>{len(platforms)}</strong><span>platforms shown</span></div></div>
{f'<div class="status-chart" role="img" aria-label="{escape(status_summary)}">{segments}</div><p class="chart-summary">{escape(status_summary)}.</p>' if known else ''}
{f'<p class="direct-now"><b>Direct destinations in this live snapshot</b>{direct}</p>' if direct else ''}</section>'''
    affiliate_url = str(trainline_affiliate_url or "").strip()
    affiliate = ""
    if affiliate_url.startswith("https://"):
        affiliate = f'<a class="button secondary" href="{escape(affiliate_url, quote=True)}" target="_blank" rel="sponsored nofollow noopener">Check tickets on Trainline</a><small class="affiliate-note">Affiliate link · UK Activity Radar may earn a commission if you book.</small>'
    # The busiest direct routes from here, each with its own timetable page.
    popular_html = ""
    if popular:
        items = "".join(f'<li><a href="{escape(row["path"])}">{escape(name)} to {escape(row["name"])} trains</a> '
                        f'<small>{int(row["trains"])} direct a day</small></li>' for row in popular)
        popular_html = f'<h2>Popular train routes from {escape(name)}</h2><ul class="links">{items}</ul>'
    body = f"""<p class="eyebrow">Live train times · {escape(crs)}</p>
<h1>{escape(name)} train times and live departures</h1>
<p class="lede">{summary}</p>
<p class="station-actions"><a class="button" href="/?place=rail-station:{escape(crs)}">See them moving on the live map</a>{affiliate}</p>
{facts_chips}
{snapshot}
{table}
{_specials_html(name, (facts or {}).get("specials"))}
{f'<h2>Operators at {escape(name)}</h2><ul class="links">{operator_links}</ul>' if operator_links else ''}
{direct_section}
{popular_html}
{_embed_offer(origin, station)}
{station_usage_html(crs, name)}
<h2>About this page</h2><p>Departures from {escape(name)} ({escape(crs)}) for the next few hours, from the published timetable with live running from Network Rail where the train can be matched. Delays update every minute on the <a href="/?place=rail-station:{escape(crs)}">live map</a>, where you can also save the station, follow a train and get alerts when it is late, cancelled or changes platform. Read <a href="/guides/how-live-train-positions-work">how UK live train positions are estimated between railway reports</a>.</p>
{f'<h2>Stations near {escape(name)}</h2><ul class="links">{nearby_links}</ul>' if nearby_links else ''}"""
    canonical = origin + station["path"]
    return _shell(
        title=f"{name} train times: live departures and delays | UK Activity Radar",
        description=f"Live departures from {name} ({crs}): the next trains, platforms and delays right now, and every train near {name} on a live map.",
        canonical=canonical, body=body,
        json_ld={"@context": "https://schema.org", "@graph": [
            {"@type": "TrainStation", "@id": f"{canonical}#station", "name": f"{name} station",
             "identifier": crs, "url": canonical,
             "geo": {"@type": "GeoCoordinates", "latitude": round(station["lat"], 4), "longitude": round(station["lon"], 4)}},
            _breadcrumbs(origin, canonical, [("Home", "/"), ("Stations", "/stations"), (name, station["path"])]),
        ]},
    )


def _embed_offer(origin: str, station: dict) -> str:
    from .embed_pages import embed_section
    return embed_section(origin, station)


def _specials_html(name: str, specials: list[dict] | None) -> str:
    """Railtours and charters booked through or near the station today (see rail_specials)."""
    if not specials:
        return ""
    from .rail_specials import describe
    items = "".join(
        f'<li><strong>{escape(s["near"]["time"])}</strong> {escape(s["origin"])} to {escape(s["destination"])} '
        f'<small>{escape(describe(s, steam_live=bool(s.get("steam"))))} · '
        f'{"passes" if s["near"]["passes"] else "calls at"} {escape(s["near"]["name"])}</small></li>'
        for s in specials[:6])
    return (f'<h2>Steam and specials near {escape(name)} today</h2><ul class="links">{items}</ul>'
            '<p><small>Booked times from the timetable; they can change on the day. '
            '<a href="/steam-today">Every special today</a>.</small></p>')


def station_letter_path(letter: str) -> str:
    return f"/stations/{str(letter).strip().lower()}"


def stations_index(origin: str, stations: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for station in stations:
        letter = station["name"][:1].upper()
        if re.fullmatch(r"[A-Z]", letter):
            groups.setdefault(letter, []).append(station)
    letters = "".join(
        f'<a href="{station_letter_path(letter)}" aria-label="Stations beginning with {escape(letter)}">{escape(letter)}</a>'
        for letter in sorted(groups)
    )
    cards = "".join(
        f'<li><a href="{station_letter_path(letter)}"><strong>{escape(letter)}</strong><span>{len(rows):,} stations</span></a></li>'
        for letter, rows in sorted(groups.items())
    )
    body = f"""<p class="eyebrow">Live train times</p><h1>UK railway stations</h1>
<p class="lede">Live departures, platforms and delays for {len(stations):,} stations in Great Britain.</p>
<p>Choose a letter to find a station. Each station page shows its live departure board, current delays, operators and nearby stations.</p>
<nav class="letters" aria-label="Stations A to Z">{letters}</nav><ul class="hub-grid">{cards}</ul>"""
    canonical = origin + "/stations"
    return _shell(title="Live departures for every UK railway station | UK Activity Radar",
                  description="Live departures, platforms and delays for every railway station in Great Britain, with the trains on a live map.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@type": "CollectionPage", "name": "UK railway stations",
                           "url": canonical, "description": f"Live departure pages for {len(stations):,} railway stations in Great Britain."})


def stations_letter_page(origin: str, letter: str, stations: list[dict]) -> str:
    wanted = str(letter).upper()
    rows = [station for station in stations if station["name"][:1].upper() == wanted]
    links = "".join(f'<li><a href="{escape(row["path"])}">{escape(row["name"])}</a> <span>{escape(row["crs"])}</span></li>' for row in rows)
    all_letters = sorted({station["name"][:1].upper() for station in stations
                          if re.fullmatch(r"[A-Z]", station["name"][:1].upper())})
    letters = "".join(f'<a href="{station_letter_path(item)}">{escape(item)}</a>' for item in all_letters)
    canonical = origin + station_letter_path(wanted)
    body = f"""<p class="eyebrow">Station directory</p><h1>UK railway stations beginning with {escape(wanted)}</h1>
<p class="lede">Live departures, platforms and delays for {len(rows):,} stations beginning with {escape(wanted)}.</p>
<nav class="letters" aria-label="Stations A to Z">{letters}</nav><ul class="station-directory">{links}</ul>
<p><a href="/stations">Return to all UK railway stations</a>.</p>"""
    return _shell(title=f"UK railway stations beginning with {wanted} | Live departures",
                  description=f"Find live departures, platforms and delays for UK railway stations beginning with {wanted}.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "CollectionPage", "name": f"UK railway stations beginning with {wanted}", "url": canonical},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Stations", "/stations"), (wanted, station_letter_path(wanted))]),
                  ]})


def _operator_summary(row: dict) -> str:
    if row["status"] == "unknown":
        return f"Too few {row['operator']} trains are reporting right now to judge."
    text = f"{row['late']} of {row['running']} trains running are 5 or more minutes late"
    if row["late"]:
        text += f", by about {row['average_delay']} minutes on average"
    if row["cancelled"]:
        text += f"; {row['cancelled']} cancelled"
    return text + f" (at {_now_clock()})."


# Our operator names to ORR's. Thameslink, Southern, Great Northern and
# Gatwick Express are reported together as Govia Thameslink Railway.
_ORR_OPERATOR = {"LNER": "London North Eastern Railway", "Northern": "Northern Trains",
                 "Transport for Wales": "TfW Rail", "Lumo": "Lumo (East Coast)",
                 "Thameslink": "Greater Thameslink Railway", "Southern": "Greater Thameslink Railway",
                 "Great Northern": "Greater Thameslink Railway", "Gatwick Express": "Greater Thameslink Railway"}
_PERFORMANCE: dict | None = None


def operator_performance(name: str) -> tuple[str, list[dict], list[dict]] | None:
    """(ORR name, the operator's last 13 periods, Great Britain's) from ORR tables 3138 and 3124."""
    global _PERFORMANCE
    if _PERFORMANCE is None:
        import json
        from pathlib import Path
        try:
            _PERFORMANCE = json.loads((Path(__file__).resolve().parent / "assets" / "operator_performance.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _PERFORMANCE = {"operators": {}}
    rows = _PERFORMANCE.get("operators") or {}
    orr = _ORR_OPERATOR.get(name, name)
    if orr not in rows:
        return None
    return orr, rows[orr], rows.get("Great Britain") or []


def operator_performance_html(name: str) -> str:
    found = operator_performance(name)
    if not found:
        return ""
    orr, periods, britain = found
    last = periods[-1]
    gb = next((p for p in reversed(britain) if p["period"] == last["period"]), None)
    facts = [f"<strong>{last['on_time']:.0f}%</strong> of station stops on time (to the minute)"]
    if last.get("within_3") is not None:
        facts.append(f"{last['within_3']:.0f}% within 3 minutes")
    if last.get("cancelled") is not None:
        facts.append(f"{last['cancelled']:.1f}% of trains cancelled")
    compare = f" Great Britain overall: {gb['on_time']:.0f}% on time, {gb['cancelled']:.1f}% cancelled." if gb and gb.get("cancelled") is not None else ""
    year = f" Over the last year: {last['on_time_year']:.0f}% on time." if last.get("on_time_year") else ""
    shared = f" Figures are for {escape(orr)}, which includes {escape(name)}." if orr != name else ""
    bars = "".join(
        f'<li><span>{escape(p["period"])}</span><i style="width:{max(2, round(p["on_time"]))}%"></i><b>{p["on_time"]:.0f}%</b></li>'
        for p in periods)
    return f"""<h2>Official punctuality</h2>
<p>In railway period {escape(last['period'])}: {", ".join(facts)}.{compare}{year}{shared}</p>
<ul class="usage-bars" aria-label="Share of station stops on time, by four-week railway period">{bars}</ul>
<p class="source">Source: Office of Rail and Road, tables 3138 and 3124. "On time" means arriving within 59 seconds of the timetable at each recorded station stop. Railway periods are four weeks long. Open Government Licence v3.0.</p>"""


def operator_page(origin: str, row: dict) -> str:
    worst = "".join(
        "<tr><td><strong>{}</strong>{}</td><td class=\"status {}\">{}</td></tr>".format(
            escape(t["name"]),
            f"<small>to {escape(tidy_name(t['destination']))}</small>" if t.get("destination") else "",
            "bad" if t.get("cancelled") else "late",
            "Cancelled" if t.get("cancelled") else f"{t['delay_minutes']} min late",
        )
        for t in row.get("worst") or []
    )
    name = row["operator"]
    body = f"""<p class="eyebrow">Live service status</p>
<h1>{escape(name)} today</h1>
<p class="status-big {escape(row['status'])}">{escape(row['label'])}</p>
<p class="lede">{escape(_operator_summary(row))}</p>
<p><a class="button" href="/">See {escape(name)} trains on the live map</a></p>
{f'<h2>Most delayed right now</h2><table class="board"><tbody>{worst}</tbody></table>' if worst else ''}
{operator_performance_html(name)}
<h2>About this page</h2><p>How {escape(name)} trains are running now, worked out from every {escape(name)} train reporting to Network Rail: the share running five or more minutes late, how late, and cancellations. It updates through the day. See <a href="/operators">all train operators</a> or learn <a href="/guides/how-live-train-positions-work">how live train positions work between railway reports</a>.</p>"""
    canonical = origin + operator_path(name)
    return _shell(title=f"{name} delays and service status today | UK Activity Radar",
                  description=f"Is {name} running on time? Live status for {name} trains right now: delays, cancellations and the most delayed services.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "WebPage", "name": f"{name} delays and service status today", "url": canonical,
                       "description": f"Live status for {name} trains, including delays and cancellations."},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Train operators", "/operators"),
                                                       (name, operator_path(name))]),
                  ]})


def rail_now_page(facts: dict, origin: str) -> str:
    """UK rail right now: the worst and best operator, biggest delay, worst stretch."""
    def operator_link(name: str) -> str:
        return f'<a href="{escape(operator_path(name))}">{escape(name)}</a>'

    rows = []
    worst, best = facts.get("worst_operator"), facts.get("best_operator")
    biggest, stretch, cancelled = facts.get("biggest_delay"), facts.get("worst_stretch"), facts.get("most_cancelled")
    if worst:
        rows.append(("Worst operator", f"{operator_link(worst['operator'])}<small>{worst['late']} of {worst['running']} trains late "
                     f"({worst['percent_late']}%), late trains about {worst['average_delay']} min behind</small>", "bad"))
    if biggest:
        to = f" to {escape(biggest['destination'])}" if biggest.get("destination") else ""
        rows.append(("Biggest delay", f"<strong>{escape(str(biggest['train']))}</strong>{to}<small>{escape(biggest['operator'])} · "
                     f"{biggest['minutes']} min late</small>", "bad"))
    if stretch:
        rows.append(("Worst stretch of line", f"<strong>{escape(stretch['from'])} – {escape(stretch['to'])}</strong>"
                     f"<small>{stretch['late']} trains late, about {stretch['average_delay']} min on average</small>", "late"))
    if cancelled:
        rows.append(("Most cancellations", f"{operator_link(cancelled['operator'])}<small>{cancelled['cancelled']} cancelled</small>", "bad"))
    if best:
        rows.append(("Best operator", f"{operator_link(best['operator'])}<small>{'all ' + str(best['running']) + ' trains on time' if not best['late'] else str(best['late']) + ' of ' + str(best['running']) + ' trains late'}</small>", "good"))
    table = "".join(f'<tr><th>{escape(label)}</th><td class="status {tone}">{html}</td></tr>' for label, html, tone in rows)
    clock = facts.get("clock") or _now_clock()
    on_time = facts.get("percent_on_time")
    lede = (f"At {clock}, {on_time}% of the {facts['running']:,} passenger trains reporting are on time "
            f"(within five minutes), {facts['late']:,} are late" + (f" and {facts['cancelled']:,} cancelled." if facts.get("cancelled") else ".")
            ) if on_time is not None else "No trains are reporting right now."
    body = f"""<p class="eyebrow">Live, updated every minute</p><h1>UK train delays and cancellations right now</h1>
<p class="lede">{escape(lede)}</p>
{f'<table class="board rail-now"><tbody>{table}</tbody></table>' if table else ''}
<p><a class="button" href="/?view=line-status">See every operator and train on the live map</a></p>
<h2>About this page</h2><p>Worked out from every passenger train reporting to Network Rail at this moment. A train is late at five or more minutes behind, as the railway counts it. Operators need at least ten trains running to be ranked worst, and twenty to be ranked best, so one late train out of three doesn't top the table. See <a href="/operators">every operator's status</a> and the <a href="/operators/league-table">official punctuality league table</a>.</p>"""
    canonical = origin + "/rail-now"
    return _shell(title="UK train delays and cancellations right now | Live",
                  description=f"Live at {clock}: which UK train operator is running worst, the biggest delay and the worst stretch of line right now.",
                  canonical=canonical, body=body, image=_live_card(origin + "/rail-now/card.png"),
                  json_ld={"@context": "https://schema.org", "@type": "WebPage", "name": "UK train delays right now", "url": canonical})


def sky_now_page(facts: dict, origin: str) -> str:
    """UK sky right now: aircraft up, the star, military, highest, fastest, busiest airline."""
    from .sky_league import describe
    rows = []
    star, highest, fastest, busiest = facts.get("star"), facts.get("highest"), facts.get("fastest"), facts.get("busiest_airline")
    if star:
        rows.append(("Star of the sky", f"<strong>{escape(describe(star))}</strong><small>over {escape(star['region'])}"
                     f"{' · ' + escape(star['operator']) if star.get('operator') else ''}</small>", "good"))
    if facts.get("military"):
        rows.append(("Military", f"<strong>{facts['military']} aircraft up</strong><small>fast jets, tankers, transports, helicopters and more</small>", "late"))
    if highest:
        rows.append(("Highest", f"<strong>{escape(describe(highest))}</strong><small>{highest['altitude_ft']:,} ft</small>", "good"))
    if fastest:
        rows.append(("Fastest", f"<strong>{escape(describe(fastest))}</strong><small>{fastest['speed_kt']} knots over the ground</small>", "good"))
    if busiest:
        rows.append(("Busiest airline", f"<strong>{escape(busiest['operator'])}</strong><small>{busiest['count']} aircraft up</small>", "good"))
    if facts.get("rescue"):
        rows.append(("Rescue and air ambulance", f"<strong>{facts['rescue']} up</strong><small>counted only; never shown here</small>", "late"))
    table = "".join(f'<tr><th>{escape(label)}</th><td class="status {tone}">{html}</td></tr>' for label, html, tone in rows)
    clock = facts.get("clock") or _now_clock()
    lede = (f"At {clock}, {facts['up']:,} aircraft are flying over the UK and nearby"
            + (f", {facts['military']} of them military" if facts.get("military") else "") + "."
            ) if facts.get("up") else "No aircraft are reporting right now."
    body = f"""<p class="eyebrow">Live, updated every minute</p><h1>What's flying over the UK right now</h1>
<p class="lede">{escape(lede)}</p>
{f'<table class="board rail-now"><tbody>{table}</tbody></table>' if table else ''}
<p><a class="button" href="/?view=aircraft-near-me">See the planes above you on the live map</a></p>
<h2>About this page</h2><p>Worked out from the aircraft broadcasting their position (ADS-B) over the UK and nearby in the last three minutes. Aircraft are named with only a broad area, never a position, and rescue and air-ambulance flights are only counted. See the <a href="/military-aircraft-tracker">military aircraft tracker</a> and <a href="/airports">UK airports</a>.</p>"""
    canonical = origin + "/sky-now"
    return _shell(title="What's flying over the UK right now: live aircraft",
                  description=f"Live at {clock}: how many aircraft are over the UK, the most interesting one, military flights, the highest and the fastest.",
                  canonical=canonical, body=body, image=_live_card(origin + "/sky-now/card.png"),
                  json_ld={"@context": "https://schema.org", "@type": "WebPage", "name": "What's flying over the UK right now", "url": canonical})


_NOW_LINKS = (("/uk-now", "The UK right now"), ("/rail-now", "Trains"), ("/sky-now", "Planes"),
              ("/roads-now", "Roads"), ("/floods-now", "Floods"), ("/weather-now", "Weather"),
              ("/steam-today", "Steam and specials"), ("/engineering-today", "Engineering works"),
              ("/did-you-know", "Did you know?"))


def _now_links(here: str) -> str:
    return " · ".join(f'<a href="{path}">{escape(name)}</a>' for path, name in _NOW_LINKS if path != here)


def now_page(board: dict, origin: str, image: bool = True) -> str:
    """A "right now" board from uk_now as a page worth linking to."""
    from .uk_now import TOPICS
    topic = {**TOPICS[board["topic"]], **{k: board[k] for k in ("title", "heading") if board.get(k)}}
    rows = "".join(
        f'<tr><th>{escape(r["label"].title())}</th><td class="status {escape(r["tone"])}"><strong>'
        + (f'<a href="{escape(r["href"], quote=True)}">{escape(r["headline"])}</a>' if r.get("href") else escape(r["headline"]))
        + '</strong>'
        + (f"<small>{escape(r['detail'])}</small>" if r["detail"] else "") + "</td></tr>"
        for r in board.get("list") or board["rows"])
    body = f"""<p class="eyebrow">Live, updated every minute</p><h1>{escape(topic["heading"])}</h1>
<p class="lede">{escape(board["lede"])}</p>
{f'<table class="board rail-now"><tbody>{rows}</tbody></table>' if rows else ''}
<p><a class="button" href="/">See it on the live map</a></p>
{f'<p class="source">Source: {escape(board["source"])}.</p>' if board.get("source") else ''}
<h2>About this page</h2><p>{escape(topic["about"])}</p><p>More right now: {_now_links(board["path"])}.</p>"""
    canonical = origin + board["path"]
    return _shell(title=topic["title"], description=board["lede"][:300], canonical=canonical, body=body,
                  image=_live_card(origin + board["path"] + "/card.png") if image else None,
                  json_ld={"@context": "https://schema.org", "@type": "WebPage", "name": topic["heading"], "url": canonical})


CARD_SECTIONS = (("now", "Right now"), ("didyouknow", "Did you know?"), ("engineering", "Engineering works today"),
                 ("weekend", "Engineering works this weekend"))


def _engineering_finder(q: str = "", when: str = "today") -> str:
    options = "".join(f'<option value="{v}"{" selected" if v == when else ""}>{label}</option>'
                      for v, label in (("today", "Today"), ("weekend", "This weekend")))
    return f"""<form class="card-finder" action="/cards/engineering" method="get">
<label for="works-q"><strong>Find engineering works at a station</strong> <small>Type the station from the notice you are replying to</small></label>
<div><input id="works-q" name="q" value="{escape(q, quote=True)}" placeholder="e.g. Eastleigh" autocomplete="off">
<select name="when" aria-label="When">{options}</select><button class="button" type="submit">Find</button></div></form>"""


def cards_page(cards: list[dict], origin: str, *, heading: str = "Live share cards", lede: str | None = None,
               q: str = "", when: str = "today", extra: str = "") -> str:
    """Every live share card on one page, each with its post written: for
    whoever runs the social accounts. Not for search.

    Cards carry a ``section`` ("now", "engineering", "weekend"); each section
    has a heading the jump links at the top go to."""
    import time
    from urllib.parse import quote
    stamp = int(time.time())
    items, current = [], None
    present = []
    for card in cards:
        section = card.get("section") or "now"
        if section != current:
            current = section
            present.append(section)
            label = dict(CARD_SECTIONS).get(section, section)
            items.append(f'<h2 class="card-section" id="{escape(section, quote=True)}">{escape(label)}</h2>')
        link = live_link(origin + card["path"])
        intent = f"https://x.com/intent/post?text={quote(card['post'])}&url={quote(link)}"
        # A fresh address each time, so no cache anywhere shows an older moment.
        picture = f"{card['path']}/card.png?fit=post&at={stamp}"
        more = (f'<label class="follow-up">Follow-up reply<textarea readonly rows="6">{escape(card["more"])}</textarea></label>'
                f'<p class="card-actions"><button type="button" class="button" data-copy-more>Copy follow-up</button></p>'
                if card.get("more") else "")
        items.append(f"""<section class="share-card" data-card="{escape(picture, quote=True)}" data-link="{escape(link, quote=True)}">
<h3>{escape(card["title"])}</h3>
<a href="{escape(picture, quote=True)}"><img src="{escape(picture, quote=True)}" width="1200" height="675" loading="lazy" alt="{escape(card['title'], quote=True)} card"></a>
<textarea readonly rows="10" aria-label="Post for {escape(card['title'], quote=True)}">{escape(card["post"])} {escape(link)}</textarea>
<p class="card-actions"><button type="button" class="button" data-share hidden>Share picture and words</button>
<button type="button" class="button" data-copy>Copy words</button>
<a class="button" href="{escape(intent, quote=True)}" target="_blank" rel="noopener" data-x>Post on X</a>
<a class="button" href="{escape(picture, quote=True)}" download>Download picture</a></p>{more}</section>""")
    jumps = " · ".join(f'<a href="#{key}">{escape(label)}</a>' for key, label in CARD_SECTIONS if key in present)
    body = f"""<p class="eyebrow">For posting</p><h1>{escape(heading)}</h1>
<p class="lede">{escape(lede or "Every card as it is right now, with its post written. On a phone, Share hands the app the picture and the words together; on a computer, download the picture and attach it to the post. Cards refresh every two minutes.")}</p>
{_engineering_finder(q, when)}
{f'<p class="card-jumps">Jump to: {jumps}</p>' if len(present) > 1 else ''}
{extra}{''.join(items)}<script src="/static/cards.js?v=3" defer></script>"""
    return _shell(title=f"{heading} | UK Activity Radar", description="Live share cards with posts written, for social media.",
                  canonical=origin + "/cards", body=body, index=False)


def operators_index(origin: str, rows: list[dict]) -> str:
    items = "".join(
        f'<li><a href="{escape(operator_path(r["operator"]))}">{escape(r["operator"])}</a> <span class="pill {escape(r["status"])}">{escape(r["label"])}</span></li>'
        for r in sorted(rows, key=lambda r: r["operator"].lower())
    )
    body = f"""<p class="eyebrow">Live service status</p><h1>UK train operators today</h1>
<p class="lede">How every passenger train operator is running right now (at {_now_clock()}). See <a href="/rail-now">UK train delays right now</a>: the worst operator, the biggest delay and the worst stretch of line. Or the <a href="/operators/league-table">official punctuality league table</a>.</p><ul class="links">{items}</ul>"""
    canonical = origin + "/operators"
    return _shell(title="UK train operators: live delays and status today | UK Activity Radar",
                  description="Live service status for every UK train operator: which are running well and which have delays or cancellations right now.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@type": "CollectionPage",
                           "name": "UK train operators: live service status", "url": canonical})


_GUIDES = {
    "how-live-train-positions-work": {
        "title": "How live UK train positions work | UK Activity Radar",
        "description": "How live train maps estimate a train between railway reports, why markers can pause or jump, and how to judge position freshness.",
        "eyebrow": "Train tracking explained",
        "heading": "How live UK train positions work",
        "lede": "A railway map can look like GPS, but most UK passenger-train positions are reconstructed from railway movement reports and the timetable. Understanding that difference makes the map much more useful.",
        "sections": [
            ("A report, not a continuous GPS dot", [
                "The railway records events when a train reaches or passes recognised locations. Those events can include a station arrival or departure, a timing point or a signalling location. A feed publishes the latest report with the train identity and its planned journey.",
                "That means the newest confirmed fact is usually that the train passed a known railway point at a particular time. It is not normally a fresh latitude and longitude every second.",
            ]),
            ("What happens between reports", [
                "UK Activity Radar matches the service to its published calling and timing points, then follows mapped railway geometry between them. The marker can move smoothly along that route while waiting for the next confirmed railway report. This is an estimate of progress, not a claim that the train transmitted that exact position.",
                "When a new report arrives, the estimate is corrected against the confirmed location. A good live map makes that correction gently where possible and labels the age of the underlying report.",
            ]),
            ("Why a train may pause, jump or disappear", [
                "Reports can arrive late, out of order or with a gap of several minutes. A service may be activated in the timetable before its first movement, change identity, be diverted, divide into two portions or finish without a final report. The route may also be unavailable for a service that cannot be matched confidently.",
                "When the evidence is weak, the honest behaviour is to show a stale or estimated state instead of inventing precision. A sudden correction often means a delayed railway report has arrived, not that the physical train jumped.",
            ]),
            ("How to read the map", [
                "Check the last railway report time, the next reporting point and whether the position is labelled confirmed or estimated. Open the route to see the published stops and the railway path used by the estimate. Station departure boards are useful for the latest expected time, platform and cancellation information.",
                "For a journey decision, always allow for feed delay and confirm important changes with the train operator or station information. The radar is an independent view of open data and is not a safety-critical railway system.",
            ]),
        ],
    },
    "how-ads-b-aircraft-tracking-works": {
        "title": "How ADS-B aircraft tracking works in the UK | UK Activity Radar",
        "description": "Learn how ADS-B aircraft trackers receive positions, why coverage varies, and why military or rescue aircraft may be missing or delayed.",
        "eyebrow": "Aircraft tracking explained",
        "heading": "How ADS-B aircraft tracking works in the UK",
        "lede": "Many aircraft broadcast useful flight data by radio. A live tracker turns those broadcasts into map positions, but coverage and identification are never complete.",
        "sections": [
            ("What ADS-B broadcasts", [
                "An equipped aircraft can broadcast its identity, position, altitude, speed and direction. Ground receivers hear those radio messages and a data network combines them into a live feed. The map can update whenever a newer message for that aircraft arrives.",
                "The callsign is an operational label and may not be the registration or public flight number. Aircraft type information is matched from published identifiers where available.",
            ]),
            ("Why coverage changes", [
                "Reception depends on line of sight between the aircraft and a receiver. Low-flying helicopters can drop behind terrain or buildings, while high-altitude aircraft are usually heard over a much wider area. Receiver outages, network delay and incomplete aircraft metadata can also create gaps.",
                "Not every aircraft transmits a usable public position. Some messages are filtered by a provider, some aircraft use other surveillance methods, and military activity may be absent, anonymous or deliberately limited. No marker should be taken as proof that the sky is otherwise empty.",
            ]),
            ("Smooth movement versus fresh evidence", [
                "A renderer can interpolate between two received positions so an icon moves smoothly rather than stepping across the map. That visual movement does not create new flight data. The last-update age still tells you how fresh the real observation is.",
                "When a new report differs from the estimate, the marker must converge on the received position. Good tracking balances smooth animation with a clear indication of stale or uncertain data.",
            ]),
            ("Aircraft icons and identification", [
                "UK Activity Radar uses the available type code and aircraft metadata to choose different symbols for helicopters, airliners, propeller aircraft, fast jets and large transports. If the metadata is missing or ambiguous, a generic symbol is safer than guessing a specific aircraft.",
                "Use the detail panel to check the callsign, registration, type, altitude, speed, heading and report age. For emergency or safety decisions, rely on official sources rather than a public tracking website.",
            ]),
        ],
    },
}


def guide_slugs() -> tuple[str, ...]:
    return tuple(_GUIDES)


def guides_index(origin: str) -> str:
    items = "".join(
        f'<li><a href="/guides/{escape(slug)}"><strong>{escape(guide["heading"])}</strong>'
        f'<span>{escape(guide["description"])}</span></a></li>'
        for slug, guide in _GUIDES.items()
    )
    canonical = origin + "/guides"
    trackers = "".join(
        f'<li><a href="{path}"><strong>{title}</strong><span>{description}</span></a></li>'
        for path, title, description in (
            ("/military-aircraft-tracker", "UK military aircraft tracker", "See military and special aircraft broadcasting a public position."),
            ("/helicopter-tracker", "UK helicopter tracker", "Find helicopters visible in the live aircraft feed."),
            ("/police-helicopter-tracker", "Police helicopter tracker", "Understand circling flights and public tracking limits."),
            ("/air-ambulance-tracker", "Air ambulance tracker", "Follow identified emergency medical helicopters."),
            ("/what-plane-is-above-me", "What plane is above me?", "Use your location to identify nearby aircraft."),
        )
    )
    body = f"""<p class="eyebrow">How the radar works</p><h1>Live tracking guides</h1>
<p class="lede">Plain-English guides to the data behind live trains and aircraft, including what is confirmed, what is estimated and why coverage can change.</p>
<ul class="guide-list">{items}</ul><h2>Live aircraft trackers</h2><ul class="guide-list">{trackers}</ul>"""
    return _shell(title="Live train and aircraft tracking guides | UK Activity Radar",
                  description="Understand how live UK train positions and ADS-B aircraft tracking work, including estimates, delays and coverage gaps.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@type": "CollectionPage",
                           "name": "Live tracking guides", "url": canonical})


def guide_page(origin: str, slug: str) -> str:
    guide = _GUIDES[slug]
    canonical = f"{origin}/guides/{slug}"
    sections = "".join(
        f'<section><h2>{escape(heading)}</h2>{"".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)}</section>'
        for heading, paragraphs in guide["sections"]
    )
    related = (
        '<aside class="related"><h2>Try the live aircraft tools</h2><p><a href="/what-plane-is-above-me">Identify a plane above you</a>, '
        '<a href="/helicopter-tracker">track UK helicopters</a> or open the '
        '<a href="/military-aircraft-tracker">military aircraft tracker</a>.</p></aside>'
        if slug == "how-ads-b-aircraft-tracking-works"
        else '<aside class="related"><h2>See the data on the map</h2><p>Browse <a href="/stations">live station departures</a> or open the <a href="/">live UK train map</a>.</p></aside>'
    )
    body = f"""<article class="guide"><p class="eyebrow">{escape(guide['eyebrow'])}</p>
<h1>{escape(guide['heading'])}</h1><p class="lede">{escape(guide['lede'])}</p>{sections}
{related}<p class="guide-cta"><a class="button" href="/">Open the live UK map</a></p></article>"""
    return _shell(title=guide["title"], description=guide["description"], canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "Article", "headline": guide["heading"], "description": guide["description"],
                       "mainEntityOfPage": canonical, "author": {"@type": "Organization", "name": "UK Activity Radar"},
                       "publisher": {"@type": "Organization", "name": "UK Activity Radar", "url": origin, "sameAs": ["https://x.com/ActivityRadarUK"]}},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Guides", "/guides"),
                                                       (guide["heading"], f"/guides/{slug}")]),
                  ]})


def operators_league(origin: str) -> str:
    """Every operator ranked by the latest official punctuality (ORR)."""
    operator_performance("Great Britain")   # loads the figures
    rows = []
    for name, periods in ((_PERFORMANCE or {}).get("operators") or {}).items():
        if name in {"Great Britain", "England and Wales", "Scotland"} or not periods:
            continue
        last = periods[-1]
        if last.get("on_time") is None:
            continue
        rows.append((name, last))
    rows.sort(key=lambda row: -row[1]["on_time"])
    gb = ((_PERFORMANCE or {}).get("operators") or {}).get("Great Britain", [{}])[-1]
    period = rows[0][1]["period"] if rows else ""
    body_rows = "".join(
        "<tr><td>{}</td><td><strong>{}</strong></td><td>{:.0f}%</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            i, escape(name), last["on_time"],
            f"{last['within_3']:.0f}%" if last.get("within_3") is not None else "—",
            f"{last['cancelled']:.1f}%" if last.get("cancelled") is not None else "—",
            f"{last['on_time_year']:.0f}%" if last.get("on_time_year") is not None else "—")
        for i, (name, last) in enumerate(rows, 1))
    best, worst = (rows[0][0], rows[-1][0]) if rows else ("", "")
    body = f"""<p class="eyebrow">Official figures · railway period {escape(period)}</p>
<h1>UK train operators ranked by punctuality</h1>
<p class="lede">Most punctual: <strong>{escape(best)}</strong>. Least punctual: <strong>{escape(worst)}</strong>. Great Britain overall: {gb.get('on_time', 0):.0f}% of station stops on time and {gb.get('cancelled', 0):.1f}% of trains cancelled.</p>
<table class="board league"><thead><tr><th>#</th><th>Operator</th><th>On time</th><th>Within 3 min</th><th>Cancelled</th><th>Last year</th></tr></thead><tbody>{body_rows}</tbody></table>
<p class="source">Source: Office of Rail and Road, tables 3138 and 3124, latest four-week railway period. "On time" means within 59 seconds of the timetable at each recorded station stop; "Last year" is the moving annual average. Open Government Licence v3.0. See <a href="/operators">how each operator is running right now</a>.</p>"""
    canonical = origin + "/operators/league-table"
    return _shell(title="Most and least punctual UK train operators: league table | UK Activity Radar",
                  description=f"Every UK train operator ranked by official punctuality and cancellations for railway period {period}: most punctual {best}, least punctual {worst}.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "WebPage", "name": "UK train operators ranked by punctuality", "url": canonical},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Train operators", "/operators"), ("League table", "/operators/league-table")])]})
