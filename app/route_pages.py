"""Direct train route pages: "Hinckley to Leicester trains".

Every direct train between two stations today from the published timetable:
when it leaves and arrives, how long it takes and who runs it, with the first
and last train, the typical journey time and a link to buy tickets.
"""
from __future__ import annotations

from datetime import datetime
from html import escape
from math import asin, cos, radians, sin, sqrt
from statistics import median
from zoneinfo import ZoneInfo

from .seo_pages import _breadcrumbs, _shell, slug

LONDON = ZoneInfo("Europe/London")


def route_path(from_station: dict, to_station: dict) -> str:
    return f"/trains/{slug(from_station['name'])}-to-{slug(to_station['name'])}"


def resolve(pair: str, stations: list[dict]) -> tuple[dict, dict] | None:
    """Both stations from "hinckley-to-leicester"; station slugs may themselves hold "-to-"."""
    by_slug: dict[str, dict] = {}
    for station in stations:
        by_slug.setdefault(slug(station["name"]), station)
    text = str(pair or "").lower()
    start = 0
    while (index := text.find("-to-", start)) != -1:
        left, right = by_slug.get(text[:index]), by_slug.get(text[index + 4:])
        if left and right and left["crs"] != right["crs"]:
            return left, right
        start = index + 1
    return None


def _miles(a: dict, b: dict) -> float:
    p1, p2 = radians(a["lat"]), radians(b["lat"])
    h = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(b["lon"] - a["lon"]) / 2) ** 2
    return 2 * 3958.8 * asin(sqrt(h))


def _took(minutes: int) -> str:
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes} min"


def _faq(fname: str, tname: str, trains: list[dict], fares: list[dict] | None = None, reliability: dict | None = None) -> list[dict]:
    """Questions people ask about a route, answered from today's timetable and the fares data."""
    fare_rows = []
    if fares:
        walk_up = [f for f in fares if not f.get("advance")] or fares
        cheapest = min(walk_up, key=lambda f: f["pence"])
        listed = ", ".join(f"{f['name']} {_money(f['pence'])}" for f in walk_up[:4])
        advance = next((f for f in fares if f.get("advance")), None)
        extra = f" Advance tickets for one booked train from {_money(advance['pence'])}." if advance else ""
        fare_rows.append((f"How much is the train from {fname} to {tname}?",
                          f"From {_money(cheapest['pence'])} ({cheapest['name']}, adult, standard class, bought on the day). {listed}.{extra}"))
    if not trains:
        return [{"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in fare_rows]}] if fare_rows else []
    durations = [t["minutes"] for t in trains]
    operators = sorted({t["operator"] for t in trains if t.get("operator")})
    rows = [
        (f"How long is the train from {fname} to {tname}?",
         f"Typically {_took(round(median(durations)))}; the fastest direct train takes {_took(min(durations))}."),
        (f"How many direct trains are there from {fname} to {tname}?",
         f"{len(trains)} direct trains today, the first at {trains[0]['depart']} and the last at {trains[-1]['depart']}."),
    ]
    if operators:
        rows.append((f"Who runs trains from {fname} to {tname}?", f"{', '.join(operators)}."))
    if reliability:
        rows.append((f"Are trains from {fname} to {tname} on time?", reliability_text(fname, tname, reliability)))
    rows = fare_rows + rows
    return [{"@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in rows]}]


def _in_ten(share: float) -> int:
    return max(0, min(10, round(share * 10)))


def _hours(hours: list[int]) -> str:
    return " and ".join(f"{h:02d}:00–{(h + 1) % 24:02d}:00" for h in hours)


def reliability_text(fname: str, tname: str, rel: dict | None) -> str:
    """One plain sentence on how the route has run, for the FAQ answer."""
    if not rel:
        return ""
    text = (f"Over the last {rel['days']} days, {round(rel['share'] * 100)}% of the {rel['runs']} direct train runs the radar saw "
            f"were on time or under 5 minutes late")
    text += f", and {rel['cancelled']} were cancelled." if rel["cancelled"] else ", with none cancelled."
    if rel.get("worst_hours"):
        text += f" Delays were most common on trains leaving {_hours(rel['worst_hours'])}."
    return text


def reliability_html(fname: str, tname: str, rel: dict | None) -> str:
    if not rel:
        return ""
    pct = round(rel["share"] * 100)
    late = rel["runs"] - rel["on_time"] - rel["cancelled"]
    worst = (f"<li>Delays most common on trains leaving <strong>{escape(_hours(rel['worst_hours']))}</strong></li>"
             if rel.get("worst_hours") else "")
    return (f'<section class="route-reliability"><h2>How reliable is this route?</h2>'
            f'<p class="lede"><strong>{_in_ten(rel["share"])} in 10</strong> direct trains from {escape(fname)} to {escape(tname)} '
            f'were on time or under 5 minutes late over the last {rel["days"]} days.</p>'
            f'<ul class="station-facts"><li>{pct}% on time ({rel["on_time"]} of {rel["runs"]} runs)</li>'
            f'<li>{late} late by 5 min or more</li><li>{rel["cancelled"]} cancelled</li>{worst}</ul>'
            f'<p class="source">Counted from the live running the radar recorded for each timetabled train on this route. '
            f'Lateness is the latest the radar saw for that train on the day.</p></section>')


def _lower_first(text: str) -> str:
    """"Buses replace trains ..." reads on after "National Rail says"; a full stop ends it."""
    text = text.strip()
    if text[:1].isupper() and not text[1:2].isupper():
        text = text[0].lower() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _money(pence: int) -> str:
    return f"£{pence / 100:.2f}"


def fares_html(fname: str, tname: str, fares: list[dict] | None) -> str:
    """The walk-up fares table for a route page."""
    if not fares:
        return ""
    card = any("railcard_pence" in fare for fare in fares)

    def row(fare: dict) -> str:
        notes = [fare["route"]] if fare.get("route") else []
        if fare.get("advance"):
            notes.insert(0, "one booked train, from")
        small = "<small>" + escape(" · ".join(notes)) + "</small>" if notes else ""
        with_card = escape(_money(fare["railcard_pence"])) if "railcard_pence" in fare else "—"
        return (f'<tr><td>{escape(fare["name"])}{small}</td><td class=time>{escape(_money(fare["pence"]))}</td>'
                + (f'<td class=time>{with_card}</td>' if card else "") + "</tr>")
    rows = "".join(row(fare) for fare in fares)
    head = "<th>Ticket</th><th>Adult</th>" + ("<th>With a Railcard</th>" if card else "")
    return (f'<h2>{escape(fname)} to {escape(tname)} train fares</h2>'
            f'<table class="board route-table fares-table"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>'
            f'<p class="source">Fares for one adult in standard class, from the official rail fares data. Off-peak tickets are only valid at quieter times. '
            f'Advance tickets are for one booked train and sell out; the lowest price is shown. Railcard prices are with a 16-25, 26-30 or Senior Railcard '
            f'(a third off); minimum fares can apply at peak times. Pick your railcard in the journey planner for exact prices.</p>')


def related_html(related) -> str:
    """Other busy direct routes from either end, so each route page is reached
    from its neighbours and not only from one station page."""
    groups = [(heading, rows) for heading, rows in related if rows]
    if not groups:
        return ""
    return "".join(
        f'<h2>{escape(heading)}</h2><ul class="links">' + "".join(
            f'<li><a href="{escape(path)}">{escape(label)} trains</a>{f" <small>{n} direct a day</small>" if n else ""}</li>'
            for label, path, n in rows) + "</ul>"
        for heading, rows in groups)


def route_page(origin: str, frm: dict, to: dict, data: dict | None, trainline_affiliate_url: str = "",
               now: datetime | None = None, engineering_days: list[str] | None = None, fares: list[dict] | None = None,
               related=(), notices: list[dict] | None = None, reliability: dict | None = None) -> str:
    timetable = (data or {}).get("trains") or []
    # Rail replacement buses are in the timetable too: never count them as trains.
    trains = [t for t in timetable if not t.get("bus")]
    buses = [t for t in timetable if t.get("bus")]
    now = now or datetime.now(LONDON)
    clock_now = now.strftime("%H:%M")
    fname, tname = frm["name"], to["name"]
    miles = _miles(frm, to)
    if trains:
        durations = [t["minutes"] for t in trains]
        fastest, typical = min(durations), round(median(durations))
        upcoming = [t for t in trains if t["depart"] >= clock_now]
        running = [t for t in upcoming if not t.get("cancelled")]
        cancelled = [t for t in trains if t.get("cancelled")]
        facts = [f"{len(trains)} direct train{'s' if len(trains) != 1 else ''} today"
                 + (f", {len(cancelled)} cancelled" if cancelled else ""),
                 f"typically {_took(typical)}" + (f", fastest {_took(fastest)}" if fastest < typical else ""),
                 f"first {trains[0]['depart']}, last {trains[-1]['depart']}",
                 f"about {miles:.0f} miles apart"]
        nxt = running[0] if running else None
        lede = (f"The next direct train leaves {escape(fname)} at <strong>{escape(nxt['depart'])}</strong> and arrives at "
                f"{escape(tname)} at {escape(nxt['arrive'])}." if nxt else
                "<strong>Every direct train still to run today is cancelled.</strong>" if upcoming else
                f"The last direct train today has left; the first tomorrow is usually around {escape(trains[0]['depart'])}.")
        def rows(selection: list[dict], gone: bool = False) -> str:
            return "".join(
                '<tr{}><td class=time>{}</td><td class=time>{}</td><td class=took>{}</td><td>{}<small>{}</small></td></tr>'.format(
                    ' class="gone"' if gone or t.get("cancelled") else "", escape(t["depart"]), escape(t["arrive"]), escape(_took(t["minutes"])),
                    escape(t.get("operator") or ""),
                    "Cancelled" if t.get("cancelled") else "Part cancelled: check before you travel" if t.get("part_cancelled") else
                    escape("non-stop" if not t.get("stops_between") else f"{t['stops_between']} stop{'s' if t['stops_between'] != 1 else ''} between"))
                for t in selection)
        head = '<thead><tr><th>Leaves</th><th>Arrives</th><th>Takes</th><th>Train</th></tr></thead>'
        earlier = [t for t in trains if t["depart"] < clock_now]
        # The trains still to come first; the ones that have gone fold away.
        table = (f'<table class="board route-table">{head}<tbody>{rows(upcoming)}</tbody></table>' if upcoming
                 else "<p>No more direct trains today.</p>")
        if earlier:
            table += (f'<details class="route-earlier"><summary>Earlier today ({len(earlier)})</summary>'
                      f'<table class="board route-table">{head}<tbody>{rows(earlier, gone=True)}</tbody></table></details>')
        operators = sorted({t["operator"] for t in trains if t.get("operator")})
        chips = "".join(f"<li>{escape(f)}</li>" for f in facts)
    elif buses:
        upcoming = [t for t in buses if t["depart"] >= clock_now]
        nxt = upcoming[0] if upcoming else None
        lede = (f"No direct trains today: <strong>rail replacement buses</strong> run instead. "
                + (f"The next bus leaves {escape(fname)} at <strong>{escape(nxt['depart'])}</strong> and is due at "
                   f"{escape(tname)} at {escape(nxt['arrive'])}." if nxt else "The last replacement bus today has left."))
        chips = "".join(f"<li>{escape(f)}</li>" for f in [
            f"{len(buses)} replacement bus{'es' if len(buses) != 1 else ''} today",
            f"first {buses[0]['depart']}, last {buses[-1]['depart']}",
            f"typically {_took(round(median(t['minutes'] for t in buses)))} by bus"])
        table, operators = "", []
    else:
        lede = f"There are no direct trains from {escape(fname)} to {escape(tname)} in today's timetable."
        table, operators, chips = "", [], ""
    # National Rail's own word beats the timetable: a closure notice leads the page.
    notices = notices or []
    closed = next((n for n in notices if n.get("closed")), None)
    if closed and trains:
        lede = (f"<strong>Check before you travel:</strong> National Rail says {escape(_lower_first(closed['text']))} "
                f"The trains below are the booked timetable and may not run.")
        chips = "<li>Disrupted today</li>" + chips
    notice_html = ""
    if notices:
        items = "".join(
            f'<li><strong>{escape(n["at"])}:</strong> {escape(n["text"])}'
            + (f' <a href="{escape(n["link"], quote=True)}" rel="nofollow noopener" target="_blank">National Rail</a>' if str(n.get("link") or "").startswith("https://") else "")
            + "</li>" for n in notices[:4])
        notice_html = (f'<section class="engineering"><h2>National Rail notices for this route</h2><ul>{items}</ul>'
                       f'<p>Where replacement buses leave: <a href="{escape(frm["path"])}">{escape(fname)} station page</a>.</p></section>')
    bus_table = ""
    if buses:
        bus_rows = "".join(
            '<tr{}><td class=time>{}</td><td class=time>{}</td><td class=took>{}</td><td>Rail replacement bus<small>{}</small></td></tr>'.format(
                ' class="gone"' if t["depart"] < clock_now else "", escape(t["depart"]), escape(t["arrive"]),
                escape(_took(t["minutes"])), escape(t.get("operator") or ""))
            for t in buses)
        bus_table = (f'<section class="engineering"><h2>Replacement buses today</h2>'
                     f'<p>Buses replace {"some " if trains else ""}trains between {escape(fname)} and {escape(tname)}. '
                     f'See the <a href="{escape(frm["path"])}">{escape(fname)} station page</a> for where the buses leave.</p>'
                     f'<table class="board route-table"><thead><tr><th>Leaves</th><th>Arrives</th><th>Takes</th><th>Bus</th></tr></thead>'
                     f'<tbody>{bus_rows}</tbody></table></section>')
    affiliate_url = str(trainline_affiliate_url or "").strip()
    tickets = (f'<a class="button secondary" href="{escape(affiliate_url, quote=True)}" target="_blank" rel="sponsored nofollow noopener">'
               f'Check tickets on Trainline</a><small class="affiliate-note">Affiliate link · UK Activity Radar may earn a commission if you book.</small>'
               if affiliate_url.startswith("https://") else "")
    back = route_path(to, frm)
    works = ""
    if engineering_days:
        from .seo_pages import _day_label
        days = ", ".join(_day_label(day) for day in engineering_days[:4])
        works = (f'<section class="engineering"><h2>Engineering works</h2><p>Replacement buses run between {escape(fname)} '
                 f'and {escape(tname)} on {escape(days)}. Some or all trains may not run; check before you travel.</p></section>')
    body = f"""<p class="eyebrow">Direct trains · {escape(frm['crs'])} to {escape(to['crs'])}</p>
<h1>{escape(fname)} to {escape(tname)} trains</h1>
<p class="lede">{lede}</p>
{f'<ul class="station-facts">{chips}</ul>' if chips else ''}
{notice_html}
{works}
{bus_table}
<p class="station-actions"><a class="button" href="/?place=rail-station:{escape(frm['crs'])}">Live departures from {escape(fname)}</a>{tickets}</p>
{f'<h2>{"Booked direct trains today" if closed else "Every direct train today"}</h2>{table}' if table else ''}
{reliability_html(fname, tname, reliability) if trains else ''}
{fares_html(fname, tname, fares)}
{f"<p>Run by {escape(', '.join(operators))}.</p>" if operators else ''}
<p>Going the other way? See <a href="{escape(back)}">{escape(tname)} to {escape(fname)} trains</a>. Station pages: <a href="{escape(frm['path'])}">{escape(fname)}</a> and <a href="{escape(to['path'])}">{escape(tname)}</a>.</p>
{related_html(related)}
<p class="source">From the published Network Rail timetable for {escape(now.strftime('%A %-d %B'))}. Times can change: check before you travel. Live running and delays are on the <a href="/?place=rail-station:{escape(frm['crs'])}">live map</a>.</p>"""
    canonical = origin + route_path(frm, to)
    summary = (f"{len(trains)} direct trains today, typically {_took(round(median([t['minutes'] for t in trains])))}"
               if trains else "Direct trains")
    cheapest = min(fares, key=lambda f: f["pence"]) if fares else None        # Advance counts: "fares from"
    fare_text = f", fares from {_money(cheapest['pence'])}" if cheapest else ""
    # What the timetable sites do not say: how the route has actually run.
    on_time_text = (f" {_in_ten(reliability['share'])} in 10 on time this week."
                    if reliability and trains and reliability.get("days", 0) <= 7 else "")
    return _shell(
        title=f"{fname} to {tname} trains: times{', fares' if fares else ''} and journey time | UK Activity Radar",
        description=(f"Rail replacement buses run instead of trains from {fname} to {tname} today: every bus time, and where they leave."
                     if (buses and not trains) or closed else
                     f"{summary} from {fname} to {tname}{fare_text}.{on_time_text} First and last train, every departure and arrival time, and live running."),
        canonical=canonical, body=body,
        json_ld={"@context": "https://schema.org", "@graph": [
            {"@type": "WebPage", "name": f"{fname} to {tname} trains", "url": canonical},
            *_faq(fname, tname, trains, fares, reliability if trains else None),
            _breadcrumbs(origin, canonical, [("Home", "/"), ("Stations", "/stations"), (fname, frm["path"]),
                                             (f"to {tname}", route_path(frm, to))])]})
