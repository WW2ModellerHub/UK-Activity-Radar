"""Pages for the timetable change tracker: every operator, then one operator in detail."""
from __future__ import annotations

from datetime import date
from html import escape

from .seo_pages import _breadcrumbs, _shell, slug

KINDS = {"weekday": "a weekday", "saturday": "a Saturday", "sunday": "a Sunday"}


def _day(value: str | None) -> str:
    return date.fromisoformat(value).strftime("%a %-d %b") if value else "–"


def _signed(n: int) -> str:
    return f"+{n:,}" if n > 0 else f"{n:,}" if n < 0 else "no change"


def _pct(row: dict) -> str:
    return "" if row.get("percent") is None or not row.get("change") else f" ({'+' if row['percent'] > 0 else ''}{row['percent']}%)"


def _mins(n: int | None) -> str:
    if n is None:
        return "–"
    return f"{n // 60}h {n % 60:02d}m" if n >= 60 else f"{n} min"


def _kind_links(base: str, kind: str) -> str:
    return '<p class="card-jumps">' + " · ".join(
        f"<strong>{label.split(' ')[1].capitalize()}</strong>" if k == kind else f'<a href="{base}?day={k}">{label.split(" ")[1].capitalize()}</a>'
        for k, label in KINDS.items()) + "</p>"


def _booked_note(change: date, today: date, after_day: str | None) -> str:
    if after_day and date.fromisoformat(after_day) > today:
        return (f"<p class=\"source\">The new timetable is shown as booked today. We look again every day until "
                f"{escape(_day(after_day))}, and keep what actually ran.</p>")
    return ""


def national_page(origin: str, change: date, kind: str, rows: list[dict], today: date) -> str:
    when = change.strftime("%A %-d %B %Y")
    path = "/timetable-change"
    if rows:
        gained = [r for r in rows if r["change"] > 0]
        lost = [r for r in rows if r["change"] < 0]
        total_before = sum(r["before"] for r in rows)
        total_after = sum(r["after"] for r in rows)
        if today < change:
            lede = (f"The new timetable starts on <strong>{escape(when)}</strong>. On {escape(KINDS[kind])} it is booked to run "
                    f"<strong>{total_after:,}</strong> passenger trains, against <strong>{total_before:,}</strong> now "
                    f"({escape(_signed(total_after - total_before))}). {len(gained)} operator{'s' if len(gained) != 1 else ''} "
                    f"plan to add trains, {len(lost)} to run fewer.")
        else:
            lede = (f"Since {escape(when)}, Britain's timetable on {escape(KINDS[kind])} has gone from <strong>{total_before:,}</strong> to "
                    f"<strong>{total_after:,}</strong> passenger trains ({escape(_signed(total_after - total_before))}). "
                    f"{len(gained)} operator{'s' if len(gained) != 1 else ''} added trains, {len(lost)} cut them.")
        table = "".join(
            f'<tr><td><a href="{path}/{escape(slug(r["operator"]))}?day={kind}">{escape(r["operator"])}</a></td>'
            f'<td class=time>{r["before"]:,}</td><td class=time>{r["after"]:,}</td>'
            f'<td>{escape(_signed(r["change"]))}{escape(_pct(r))}</td></tr>' for r in rows)
        body_table = (f'<table class="board route-table"><thead><tr><th>Operator</th><th>{"Now" if today < change else "Before"}</th><th>{"Booked" if today < change else "After"}</th><th>Change</th></tr></thead>'
                      f'<tbody>{table}</tbody></table>')
        after_day = max((r["after_day"] for r in rows if r.get("after_day")), default=None)
    else:
        lede = ("We have started keeping each day's timetable. The comparison appears here once there are "
                f"days of this kind on both sides of {escape(when)}.")
        body_table, after_day = "", None
    body = f"""<p class="eyebrow">Timetable change tracker</p>
<h1>The {escape(change.strftime('%-d %B %Y'))} timetable change{" (coming)" if today < change else ""}</h1>
<p class="lede">{lede}</p>
{_kind_links(path, kind)}
<p>{"Before" if today >= change else "Now"} and {"after" if today >= change else "as booked from the change"}: each operator is compared on its fullest day of this kind either side, so a day of engineering works does not read as a cut. {"Once the new timetable starts we check whether the new trains really run" if today < change else "We check whether the new trains really run"}: punctuality and cancellations are on each operator's page.</p>
{body_table}
{_booked_note(change, today, after_day)}
<p class="source">From Network Rail's published timetable, kept day by day by UK Activity Radar. Passenger trains only; replacement buses are counted separately.</p>"""
    canonical = origin + path
    return _shell(title=f"Timetable change {change.strftime('%-d %B %Y')}: which operators add and cut trains",
                  description=f"How the {change.strftime('%-d %B %Y')} railway timetable changes trains for every British operator, and whether the new trains run.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "WebPage", "name": "Timetable change tracker", "url": canonical},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Timetable change", path)])]})


def operator_page(origin: str, change: date, kind: str, detail: dict, served: dict | None, today: date) -> str:
    op = detail["operator"]
    path = f"/timetable-change/{slug(op)}"
    coming = today < change
    facts = [f"{detail['before']:,} → {detail['after']:,} trains on {KINDS[kind]}" + (" (booked)" if coming else ""),
             f"{_signed(detail['change'])} trains{_pct(detail)}",
             f"{detail['stations_gained']} stations gain trains, {detail['stations_lost']} lose them"]
    if detail["new_direct"]:
        facts.append(f"{len(detail['new_direct'])} new direct routes")
    chips = "".join(f"<li>{escape(f)}</li>" for f in facts)

    def route_rows(rows, limit=20):
        return "".join(
            f'<tr><td>{escape(r["from_name"])} to {escape(r["to_name"])}</td><td class=time>{r["before"]}</td>'
            f'<td class=time>{r["after"]}</td><td>{escape(_signed(r["change"]))}</td></tr>' for r in rows[:limit])
    then, later = ("Now", "Booked") if coming else ("Before", "After")
    head = f'<thead><tr><th>Route</th><th>{then}</th><th>{later}</th><th>Change</th></tr></thead>'
    changed = [r for r in detail["routes"] if r["change"]]
    sections = []
    if changed:
        sections.append(f'<h2>Trains a day, by route</h2><table class="board route-table">{head}<tbody>{route_rows(changed)}</tbody></table>')
    if detail["new_direct"]:
        sections.append(f'<h2>{"Booked new direct trains" if coming else "New direct trains"}</h2><table class="board route-table">{head}<tbody>{route_rows(detail["new_direct"], 15)}</tbody></table>')
    if detail["lost_direct"]:
        sections.append(f'<h2>{"Direct trains due to stop" if coming else "Direct trains that stopped"}</h2><table class="board route-table">{head}<tbody>{route_rows(detail["lost_direct"], 15)}</tbody></table>')
    for title, rows in (("Faster journeys", detail["faster"]), ("Slower journeys", detail["slower"])):
        if rows:
            body_rows = "".join(
                f'<tr><td>{escape(r["from_name"])} to {escape(r["to_name"])}</td><td class=took>{_mins(r["typical_before"])}</td>'
                f'<td class=took>{_mins(r["typical_after"])}</td><td>{_mins(abs(r["typical_after"] - r["typical_before"]))} {"quicker" if r["typical_after"] < r["typical_before"] else "longer"}</td></tr>'
                for r in rows[:10])
            sections.append(f'<h2>{title}</h2><p>Typical journey time, direct trains.</p><table class="board route-table"><thead><tr><th>Route</th><th>{then}</th><th>{later}</th><th>Change</th></tr></thead><tbody>{body_rows}</tbody></table>')
    hours = [s for s in detail["stations"] if s["before"] and s["after"] and (s["first_before"] != s["first_after"] or s["last_before"] != s["last_after"])]
    if hours:
        body_rows = "".join(
            f'<tr><td>{escape(s["name"])}</td><td>{escape(s["first_before"] or "–")} → {escape(s["first_after"] or "–")}</td>'
            f'<td>{escape(s["last_before"] or "–")} → {escape(s["last_after"] or "–")}</td></tr>' for s in hours[:20])
        sections.append(f'<h2>First and last trains</h2><table class="board route-table"><thead><tr><th>Station</th><th>First train</th><th>Last train</th></tr></thead><tbody>{body_rows}</tbody></table>')
    stations = [s for s in detail["stations"] if s["change"]]
    if stations:
        body_rows = "".join(
            f'<tr><td>{escape(s["name"])}</td><td class=time>{s["before"]}</td><td class=time>{s["after"]}</td><td>{escape(_signed(s["change"]))}</td></tr>'
            for s in stations[:20])
        sections.append(f'<h2>Departures by station</h2><table class="board route-table"><thead><tr><th>Station</th><th>{then}</th><th>{later}</th><th>Change</th></tr></thead><tbody>{body_rows}</tbody></table>')
    served = served or {}
    before, after = served.get("before"), served.get("after")
    if coming and before:
        delivered = (f'<section class="engineering"><h2>Will it deliver?</h2>'
                     f'<p>The new timetable starts on {escape(change.strftime("%A %-d %B"))}. From then we follow every train and compare with the last four weeks: '
                     f'<strong>{before["on_time"]}%</strong> on time (under 5 minutes late) and <strong>{before["cancelled"]}%</strong> cancelled, '
                     f'from {before["trains"]:,} {escape(op)} trains followed.</p></section>')
    elif before or after:
        def cell(s, key):
            return f"{s[key]}%" if s else "–"
        delivered = (f'<section class="engineering"><h2>Does it deliver?</h2>'
                     f'<table class="board route-table"><thead><tr><th></th><th>Before the change</th><th>Since the change</th></tr></thead><tbody>'
                     f'<tr><td>On time (under 5 min late)</td><td>{cell(before, "on_time")}</td><td>{cell(after, "on_time")}</td></tr>'
                     f'<tr><td>Cancelled</td><td>{cell(before, "cancelled")}</td><td>{cell(after, "cancelled")}</td></tr>'
                     f'<tr><td>Trains followed</td><td>{(before or {}).get("trains", 0):,}</td><td>{(after or {}).get("trains", 0):,}</td></tr>'
                     f'</tbody></table><p>From the trains UK Activity Radar followed: the last four weeks before {escape(change.strftime("%-d %B"))}, and every day since.</p></section>')
    else:
        delivered = ""
    if coming:
        lede = (f"{escape(op)}'s new timetable starts on <strong>{escape(change.strftime('%A %-d %B'))}</strong>. On {escape(KINDS[kind])} it is booked to run "
                f"<strong>{detail['after']:,}</strong> trains, against <strong>{detail['before']:,}</strong> now: {escape(_signed(detail['change']))}{escape(_pct(detail))}. "
                f"Compared: {escape(_day(detail['before_day']))} (now) and {escape(_day(detail['after_day']))} (as booked).")
    else:
        lede = (f"On {escape(KINDS[kind])}, {escape(op)} has gone from <strong>{detail['before']:,}</strong> to <strong>{detail['after']:,}</strong> trains "
                f"since {escape(change.strftime('%-d %B'))}: {escape(_signed(detail['change']))}{escape(_pct(detail))}. "
                f"Compared: {escape(_day(detail['before_day']))} and {escape(_day(detail['after_day']))}.")
    if max(detail.get("days_before", 1), detail.get("days_after", 1)) > 1:
        lede += (f" Stations and routes are compared on their typical day ({detail.get('days_before', 1)} days kept before,"
                 f" {detail.get('days_after', 1)} after), so one day's engineering work does not show as a change.")
    body = f"""<p class="eyebrow">Timetable change · {escape(change.strftime('%-d %B %Y'))}</p>
<h1>{escape(op)}: the {"coming" if coming else "new"} timetable</h1>
<p class="lede">{lede}</p>
<ul class="station-facts">{chips}</ul>
{_kind_links(path, kind)}
{delivered}
{''.join(sections)}
{_booked_note(change, today, detail.get('after_day'))}
<p>All operators: <a href="/timetable-change?day={kind}">the {escape(change.strftime('%-d %B'))} timetable change</a>.</p>
<p class="source">From Network Rail's published timetable, kept day by day by UK Activity Radar. Routes touching Britain's 150 busiest stations, with at least four trains a day on one side. Passenger trains only.</p>"""
    canonical = origin + path
    return _shell(title=f"{op} new timetable {change.strftime('%B %Y')}: trains added, cut and faster",
                  description=f"{op}'s {change.strftime('%-d %B %Y')} timetable: {detail['before']:,} to {detail['after']:,} trains a day, routes gaining and losing trains, journey times, and whether it runs on time.",
                  canonical=canonical, body=body,
                  json_ld={"@context": "https://schema.org", "@graph": [
                      {"@type": "WebPage", "name": f"{op} timetable change", "url": canonical},
                      _breadcrumbs(origin, canonical, [("Home", "/"), ("Timetable change", "/timetable-change"), (op, path)])]})
