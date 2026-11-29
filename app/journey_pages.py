"""Town to town journey pages: "Hinckley to Coventry by bus and train".

People search "bus from Hinckley to Coventry" or "how to get from Nuneaton
to Leicester". Each page carries real journeys from our own planner (the
BODS bus timetables and the Network Rail timetable, with the walks between
them) for a weekday morning: when to leave, when you arrive, which buses and
trains, and how many changes, plus the best way by bus alone. Every journey
is from the published timetables; nothing is made up.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape

from .seo_pages import _breadcrumbs, _shell, slug
from .town_pages import TOWNS, km, town_path

JOURNEY_KM = 50        # towns further apart than this are not paired (the train route pages cover them)
LEAVE_AT = (8, 0)      # a weekday morning


def journey_path(a: str, b: str) -> str:
    return f"/journeys/{slug(a)}-to-{slug(b)}"


def town_pairs(stations_by_crs: dict[str, dict]) -> list[tuple[tuple, tuple]]:
    """Every ordered pair of towns within JOURNEY_KM, by their main stations."""
    out = []
    for a in TOWNS:
        for b in TOWNS:
            sa, sb = stations_by_crs.get(a[1]), stations_by_crs.get(b[1])
            if a is b or sa is None or sb is None:
                continue
            if km(sa["lat"], sa["lon"], sb["lat"], sb["lon"]) <= JOURNEY_KM:
                out.append((a, b))
    return out


def resolve(pair: str) -> tuple[tuple, tuple] | None:
    by_slug = {slug(t[0]): t for t in TOWNS}
    text = str(pair or "").lower()
    start = 0
    while (index := text.find("-to-", start)) != -1:
        a, b = by_slug.get(text[:index]), by_slug.get(text[index + 4:])
        if a and b and a is not b:
            return a, b
        start = index + 1
    return None


def next_weekday(today: date) -> date:
    day = today + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _clock(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


def _took(minutes: int) -> str:
    minutes = int(minutes or 0)
    return f"{minutes // 60} hr {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _how(journey: dict) -> str:
    rides = []
    for leg in journey.get("legs") or []:
        if leg.get("mode") == "bus":
            rides.append(f"Bus {leg['route']}" if leg.get("route") else "Bus")
        elif leg.get("mode") == "train":
            rides.append("Train")
    return " → ".join(rides) or "Walk"


def _fare(journey: dict) -> str:
    tickets = (journey.get("fares") or {}).get("tickets") or []
    if not tickets:
        return ""
    cheapest = min(tickets, key=lambda t: t["pence"])
    return f"<small>Train fare from £{cheapest['pence'] / 100:.2f} ({escape(cheapest['name'])})</small>"


def _steps(journey: dict) -> str:
    rows = []
    for leg in journey.get("legs") or []:
        if leg.get("mode") == "walk":
            rows.append(f"Walk {int(leg.get('minutes') or 1)} min to {escape(leg.get('to') or '')}")
        else:
            what = (f"Bus {leg['route']}" if leg.get("route") else "Bus") if leg.get("mode") == "bus" else (leg.get("operator") or "Train")
            towards = f" towards {leg['towards']}" if leg.get("towards") else ""
            rows.append(f"{escape(_clock(leg.get('departs')))} {escape(what)}{escape(towards)} from {escape(leg.get('from') or '')}, "
                        f"get off at {escape(leg.get('to') or '')} {escape(_clock(leg.get('arrives')))}")
    return "".join(f"<li>{row}</li>" for row in rows)


def journey_page(origin: str, a: tuple, b: tuple, sa: dict, sb: dict, on: date,
                 transit: dict | None, buses: dict | None, train_path: str | None = None) -> str:
    name_a, name_b = a[0], b[0]
    miles = km(sa["lat"], sa["lon"], sb["lat"], sb["lon"]) / 1.609
    journeys = [j for j in (transit or {}).get("journeys") or [] if j.get("type") != "Walk"]
    bus_only = [j for j in (buses or {}).get("journeys") or [] if j.get("type") == "Bus"]
    day = on.strftime("%A")
    if journeys:
        best = min(journeys, key=lambda j: (j["arrives"], -int(j.get("duration_minutes") or 0)))
        changes = int(best.get("changes") or 0)
        lede = (f"Leaving {escape(name_a)} after 8am on a weekday, the quickest way is <strong>{escape(_how(best))}</strong>: "
                f"leave at {escape(_clock(best['departs']))} and arrive in {escape(name_b)} at {escape(_clock(best['arrives']))}, "
                f"{escape(_took(best.get('duration_minutes')))} door to door, "
                f"{'direct' if not changes else str(changes) + ' change' + ('s' if changes > 1 else '')}.")
    else:
        lede = f"No bus or train journey from {escape(name_a)} to {escape(name_b)} was found for a weekday morning."
    if bus_only:
        quick = min(bus_only, key=lambda j: j["arrives"])
        bus_text = (f"By bus alone: {_how(quick)}, leaving {_clock(quick['departs'])}, "
                    f"arriving {_clock(quick['arrives'])} ({_took(quick.get('duration_minutes'))}).")
    else:
        bus_text = f"There is no bus-only journey from {name_a} to {name_b} on a weekday morning: use the train for part of the way."
    bus_line = escape(bus_text)

    def table(rows: list[dict]) -> str:
        body = "".join(
            f"<tr><td class=time>{escape(_clock(j['departs']))}</td><td class=time>{escape(_clock(j['arrives']))}</td>"
            f"<td class=took>{escape(_took(j.get('duration_minutes')))}</td><td><strong>{escape(_how(j))}</strong>{_fare(j)}"
            f"<details><summary>Steps</summary><ol>{_steps(j)}</ol></details></td></tr>" for j in rows)
        return (f'<table class="board route-table"><thead><tr><th>Leave</th><th>Arrive</th><th>Takes</th><th>How</th></tr></thead>'
                f"<tbody>{body}</tbody></table>")

    plan_link = f"/?from={escape(name_a, quote=True)}&amp;to={escape(name_b, quote=True)}&amp;mode=transit"
    back = journey_path(name_b, name_a)
    train = f' Direct trains: <a href="{escape(train_path)}">{escape(name_a)} to {escape(name_b)} trains</a>.' if train_path else ""
    body = f"""<p class="eyebrow">Bus and train · {escape(a[2])} to {escape(b[2])}</p>
<h1>{escape(name_a)} to {escape(name_b)} by bus and train</h1>
<p class="lede">{lede}</p>
<ul class="station-facts"><li>about {miles:.0f} miles apart</li><li>{len(journeys)} way{'s' if len(journeys) != 1 else ''} after 8am</li><li>timetables for {escape(day)} {escape(on.strftime('%-d %B'))}</li></ul>
<p class="station-actions"><a class="button" href="{plan_link}">Plan it for now, with live buses</a></p>
{f'<h2>Journeys on a weekday morning</h2>{table(journeys)}' if journeys else ''}
<h2>By bus only</h2><p>{bus_line}</p>
{table(bus_only) if bus_only else ''}
<p>Going the other way? See <a href="{escape(back)}">{escape(name_b)} to {escape(name_a)}</a>.{train} What is moving in each town now: <a href="{escape(town_path(name_a))}">{escape(name_a)}</a> and <a href="{escape(town_path(name_b))}">{escape(name_b)}</a>.</p>
<p class="source">Planned from the published bus timetables (Bus Open Data Service) and the Network Rail timetable, between the towns' main stations, with walks between stops. Times are for {escape(day)}; the live map's planner works from your own address at any time and shows buses running late.</p>"""
    canonical = origin + journey_path(name_a, name_b)
    summary = (f"Quickest: {_how(best)}, {_took(best.get('duration_minutes'))}" if journeys else "Bus and train journeys")
    faq = []
    if journeys:
        faq.append((f"How long does it take to get from {name_a} to {name_b}?",
                    f"About {_took(best.get('duration_minutes'))} door to door by {_how(best).lower()} on a weekday morning."))
    faq.append((f"Is there a bus from {name_a} to {name_b}?",
                bus_text))
    return _shell(
        title=f"{name_a} to {name_b} by bus and train: times and journey planner | UK Activity Radar",
        description=f"{summary}. Every way from {name_a} to {name_b} by bus and train on a weekday morning, with times, changes and walks, from the published timetables.",
        canonical=canonical, body=body,
        json_ld={"@context": "https://schema.org", "@graph": [
            {"@type": "WebPage", "name": f"{name_a} to {name_b} by bus and train", "url": canonical},
            {"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": answer}} for q, answer in faq]},
            _breadcrumbs(origin, canonical, [("Home", "/"), ("Journeys", "/journeys"), (name_a, town_path(name_a)),
                                             (f"to {name_b}", journey_path(name_a, name_b))])]})


def journeys_index(origin: str, pairs: list[tuple[tuple, tuple]]) -> str:
    by_town: dict[str, list[str]] = {}
    for a, b in pairs:
        by_town.setdefault(a[0], []).append(b[0])
    sections = "".join(
        f"<h2>From {escape(town)}</h2><ul class=\"links\">"
        + "".join(f'<li><a href="{escape(journey_path(town, other))}">{escape(town)} to {escape(other)}</a></li>' for other in sorted(others))
        + "</ul>" for town, others in sorted(by_town.items()))
    canonical = origin + "/journeys"
    return _shell(
        title="Bus and train journeys between UK towns | UK Activity Radar",
        description="How to get between nearby UK towns by bus and train: times, changes and the quickest way, from the published timetables.",
        canonical=canonical,
        body=f"<h1>Bus and train journeys between towns</h1><p class=\"lede\">The quickest ways between nearby towns by bus, train or both, from the published timetables.</p>{sections}",
        json_ld={"@context": "https://schema.org", "@type": "CollectionPage", "name": "Bus and train journeys", "url": canonical})
