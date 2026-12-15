"""'Did you know?' cards: true, surprising facts from the data behind the map.

Each fact is a board (the shape uk_now uses, so one card renderer and one
page serve them all) with its own address, /did-you-know/{key}. Facts come
from three places, and each says which:

- official station passenger numbers (ORR, bundled, yearly);
- today's timetable (special trains, engineering buses, busiest routes);
- the live map (planes, trains).

A fact is left out when its data is missing, never guessed.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date

from .uk_now import fit_post

TAGS = "#DidYouKnow #UKRail"
SKY_TAGS = "#DidYouKnow #avgeek"
ORR = "Office of Rail and Road station usage"


def _name(name: str) -> str:
    """'Heathrow Terminal 5 (Rail Station Only)' -> 'Heathrow Terminal 5'."""
    return re.sub(r"\s*\((?:rail station only|main line|national rail)\)", "", str(name or ""), flags=re.I).strip()


def _people(n: float) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f} billion"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} million"
    if n >= 10_000:
        return f"{round(n / 1000):,},000"
    return f"{round(n):,}"


def _row(label: str, headline: str, detail: str = "", tone: str = "good") -> dict:
    return {"label": label, "headline": headline, "detail": detail, "tone": tone}


def _fact(key: str, *, big: str, big_label: str, small: str, rows: list[dict], head: str, parts: list[str],
          title: str, source: str, tags: str = TAGS) -> dict:
    return {"topic": "didyouknow", "key": key, "clock": "", "eyebrow": "DID YOU KNOW?", "big": big, "big_label": big_label,
            "small": small, "empty": "", "rows": rows[:4], "list": rows,
            "post": fit_post("💡 Did you know? " + head, [(n, p) for n, p in enumerate(parts, 1)], tags),
            "lede": head.rstrip(".") + ".", "path": f"/did-you-know/{key}", "title": f"Did you know? {title}",
            "heading": f"Did you know? {title}", "source": source}


# --- Official station numbers ----------------------------------------------

def station_facts(usage: dict, today: date) -> list[dict]:
    stations = usage.get("stations") or {}
    year = usage.get("latest")
    if not stations or not year:
        return []
    rows = [(row["usage"].get(year) or 0, crs, row) for crs, row in stations.items()]
    used = sorted((r for r in rows if r[0] > 0), key=lambda r: -r[0])
    if len(used) < 20:
        return []
    facts = []
    total = sum(r[0] for r in used)
    count = int(usage.get("ranked") or len(used))

    # The busiest.
    n, top_crs, top = used[0]
    facts.append(_fact(
        "busiest-station", big=_people(n), big_label="entries and exits a year", small=f"{_name(top['name'])} · {year}",
        rows=[_row(f"{i}. {_people(v)}", _name(r["name"]), r["region"], "good") for i, (v, _, r) in enumerate(used[:4], 1)],
        head=f"{_name(top['name'])} is Britain's busiest station: {_people(n)} entries and exits in {year}",
        parts=[f"That's about {_people(n / 365)} a day", "Next: " + ", ".join(f"{_name(r['name'])} ({_people(v)})" for v, _, r in used[1:3])],
        title=f"{_name(top['name'])} is Britain's busiest station", source=ORR))
    facts[-1]["crs"] = top_crs

    # The quietest.
    quiet = list(reversed(used[-4:]))
    n, low_crs, low = quiet[0]
    per_week = n / 52
    facts.append(_fact(
        "quietest-station", big=f"{n:,}", big_label="passengers a year", small=f"{_name(low['name'])} · {year}",
        rows=[_row(f"{v:,} A YEAR", _name(r["name"]), r["region"], "late") for v, _, r in quiet],
        head=f"Britain's quietest station is {_name(low['name'])}: just {n:,} entries and exits in {year}",
        parts=[f"That's {'fewer than ' + str(int(per_week) + 1) if per_week < 10 else 'about ' + str(round(per_week))} a week",
               "Next quietest: " + ", ".join(f"{_name(r['name'])} ({v:,})" for v, _, r in quiet[1:3])],
        title=f"{_name(low['name'])} is Britain's quietest station", source=ORR))
    facts[-1]["crs"] = low_crs

    # Growth and fall since before the pandemic, among stations with a million passengers then.
    before = "2019-20"
    changes = sorted(((r[0] / r[2]["usage"][before], r) for r in used if (r[2]["usage"].get(before) or 0) >= 1_000_000),
                     key=lambda c: -c[0])
    if len(changes) >= 8:
        ratio, (n, row_crs, row) = changes[0]
        facts.append(_fact(
            "fastest-growing", big=f"+{round((ratio - 1) * 100):,}%", big_label=f"since {before}", small=_name(row["name"]),
            rows=[_row(f"+{round((c - 1) * 100):,}%", _name(r['name']), f"{_people(r['usage'][before])} → {_people(v)}", "good")
                  for c, (v, _, r) in changes[:4]],
            head=f"{_name(row['name'])} is Britain's fastest-growing big station: {_people(row['usage'][before])} passengers in {before}, "
                 f"{_people(n)} in {year}",
            parts=["Also growing fast: " + ", ".join(f"{_name(r['name'])} (+{round((c - 1) * 100)}%)" for c, (_, _, r) in changes[1:3])],
            title=f"{_name(row['name'])} is Britain's fastest-growing big station", source=ORR))
        facts[-1]["crs"] = row_crs
        ratio, (n, row_crs, row) = changes[-1]
        falls = list(reversed(changes[-4:]))
        facts.append(_fact(
            "biggest-fall", big=f"−{round((1 - ratio) * 100)}%", big_label=f"since {before}", small=_name(row["name"]),
            rows=[_row(f"−{round((1 - c) * 100)}%", _name(r['name']), f"{_people(r['usage'][before])} → {_people(v)}", "late")
                  for c, (v, _, r) in falls],
            head=f"{_name(row['name'])} has lost a bigger share of its passengers than any other big station since {before}: "
                 f"{_people(row['usage'][before])} then, {_people(n)} in {year}",
            parts=["Also down: " + ", ".join(f"{_name(r['name'])} (−{round((1 - c) * 100)}%)" for c, (_, _, r) in falls[1:3])],
            title=f"{_name(row['name'])} has lost the most passengers since {before}", source=ORR))
        facts[-1]["crs"] = row_crs

    # Changing trains.
    swaps = sorted(((r[2].get("interchanges") or 0, r) for r in used), key=lambda c: -c[0])
    if swaps and swaps[0][0]:
        n, (_, swap_crs, row) = swaps[0]
        facts.append(_fact(
            "busiest-interchange", big=_people(n), big_label="changes of train a year", small=f"{_name(row['name'])} · {year}",
            rows=[_row(f"{i}. {_people(v)}", _name(r["name"]), "changes of train", "good") for i, (v, (_, _, r)) in enumerate(swaps[:4], 1)],
            head=f"More people change trains at {_name(row['name'])} than anywhere else in Britain: {_people(n)} times in {year}",
            parts=[f"That's about {_people(n / 365)} a day", "Next: " + ", ".join(f"{_name(r['name'])} ({_people(v)})" for v, (_, _, r) in swaps[1:3])],
            title=f"More people change trains at {_name(row['name'])} than anywhere else", source=ORR))
        facts[-1]["crs"] = swap_crs          # the TV goes to the station, not the whole country

    # How lopsided the network is.
    top10 = sum(r[0] for r in used[:10])
    half, running = 0, 0
    for half, r in enumerate(used, 1):
        running += r[0]
        if running >= total / 2:
            break
    facts.append(_fact(
        "half-of-all-journeys", big=f"{half:,}", big_label=f"of {count:,} stations", small=f"see half of all passengers · {year}",
        rows=[_row("STATIONS", f"{count:,}", "in Great Britain"), _row("ENTRIES AND EXITS", f"{_people(total)}", year),
              _row("TOP 10 STATIONS", f"{top10 * 100 / total:.0f}% of the total", ""),
              _row(f"HALF OF THEM", f"under {_people(used[len(used) // 2][0])} a year", "")],
        head=f"Half of all the passengers going in and out of Britain's {count:,} stations do so at just {half:,} of them",
        parts=[f"The 10 busiest alone see {top10 * 100 / total:.0f}%", f"Altogether: {_people(total)} entries and exits in {year}"],
        title=f"Half of all rail passengers use just {half} stations", source=ORR))

    # The busiest in each nation, and a card each for Scotland and Wales.
    def nation(row):
        return row["region"] if row["region"] in {"Scotland", "Wales"} else "England"
    leaders = {}
    for v, _, r in used:
        leaders.setdefault(nation(r), []).append((v, r))
    if {"England", "Scotland", "Wales"} <= set(leaders):
        tops = [(place, leaders[place][0]) for place in ("England", "Scotland", "Wales")]
        facts.append(_fact(
            "busiest-per-nation", big="3", big_label="nations, three busiest stations", small=year,
            rows=[_row(place.upper(), _name(r["name"]), f"{_people(v)} a year") for place, (v, r) in tops],
            head="The busiest station in each nation: " + "; ".join(f"{place}, {_name(r['name'])} ({_people(v)})" for place, (v, r) in tops),
            parts=[f"{_name(tops[1][1][1]['name'])} sees about {_people(tops[1][1][0] / 365)} a day, "
                   f"{_name(tops[2][1][1]['name'])} about {_people(tops[2][1][0] / 365)}"],
            title="The busiest station in England, Scotland and Wales", source=ORR))
        for place in ("Scotland", "Wales"):
            ranked = leaders[place]
            v, r = ranked[0]
            facts.append(_fact(
                f"busiest-in-{place.lower()}", big=_people(v), big_label="entries and exits a year", small=f"{_name(r['name'])} · {year}",
                rows=[_row(f"{i}. {_people(n)}", _name(x["name"]), x.get("district") or "") for i, (n, x) in enumerate(ranked[:4], 1)],
                head=f"{_name(r['name'])} is the busiest station in {place}: {_people(v)} entries and exits in {year}",
                parts=[f"That's about {_people(v / 365)} a day",
                       "Next: " + ", ".join(f"{_name(x['name'])} ({_people(n)})" for n, x in ranked[1:3])],
                title=f"{_name(r['name'])} is the busiest station in {place}", source=ORR,
                tags="#DidYouKnow #ScotRail" if place == "Scotland" else "#DidYouKnow #TrainsInWales"))

    # Station of the day: a different one each day, from the 1,500 busiest.
    pool = used[:1500]
    pick = int(hashlib.sha256(today.isoformat().encode()).hexdigest(), 16) % len(pool)
    n, crs, row = pool[pick]
    rank = row.get("rank") or pick + 1
    then = row["usage"].get(before)
    change = f"{'up' if n >= then else 'down'} {abs(round((n - then) * 100 / then))}% on {before}" if then else ""
    facts.append(_fact(
        "station-of-the-day", big=f"{rank:,}{_ordinal(rank)}", big_label=f"busiest of {count:,}",
        small=f"{_name(row['name'])} · {row['region']}",
        rows=[_row("PASSENGERS", f"{_people(n)} a year", year), _row("EVERY DAY", f"about {_people(n / 365)}", ""),
              *([_row("SINCE BEFORE THE PANDEMIC", change.split(' on ')[0].capitalize(), f"on {before}", "good" if n >= then else "late")] if change else []),
              _row("WHERE", _name(row["name"]), f"{row.get('district') or ''}, {row['region']}".strip(", "))],
        head=f"{_name(row['name'])} is Britain's {rank:,}{_ordinal(rank)} busiest station, with {_people(n)} entries and exits in {year}",
        parts=[f"About {_people(n / 365)} a day", *([change[0].upper() + change[1:]] if change else [])],
        title=f"{_name(row['name'])}, station of the day", source=ORR))
    facts[-1]["station"] = crs
    return facts


def _ordinal(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


# --- Live and today ----------------------------------------------------------

def _hours(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if h else f"{m} min"


def live_facts(*, sky: dict | None, rail: dict | None, routes: list[dict] | None, steam: dict | None,
               engineering: dict | None, longest: list[dict] | None = None) -> list[dict]:
    facts = []
    if longest:
        top = longest[0]
        # A sleeper is the longest by time; the longest daytime train is a fact too.
        day = next((t for t in longest if "sleeper" not in str(t.get("operator") or "").lower()
                    and t["depart"] >= "05:00" and t["depart"] <= t["arrive"]), None)
        parts = [f"It calls at {top['stops']} stations" + (f", run by {top['operator']}" if top.get("operator") else "")]
        if day and day is not top:
            parts.insert(0, f"Longest by day: {day['origin']} to {day['destination']}, {_hours(day['minutes'])}")
        facts.append(_fact(
            "longest-journey", big=_hours(top["minutes"]), big_label="the longest train journey today", small=f"{top['depart']} to {top['arrive']}",
            rows=[_row(_hours(t["minutes"]).upper(), f"{t['origin']} to {t['destination']}",
                       " · ".join(x for x in (t.get("operator"), f"{t['depart']}–{t['arrive']}") if x)) for t in longest[:4]],
            head=f"The longest train journey you can make in Britain today without changing is {top['origin']} to {top['destination']}: "
                 f"{_hours(top['minutes'])}, leaving at {top['depart']}",
            parts=parts, title=f"The longest train journey today: {top['origin']} to {top['destination']}", source="Network Rail timetable"))
    sky = sky or {}
    high, fast = sky.get("highest"), sky.get("fastest")
    if high and high.get("altitude_ft"):
        ft = high["altitude_ft"]
        what = high.get("model_name") or "a plane"
        facts.append(_fact(
            "highest-plane", big=f"{ft:,} ft", big_label="the highest plane over the UK now", small=f"{ft / 5280:.1f} miles up",
            rows=[_row("FLIGHT", high["name"], what), _row("HEIGHT", f"{ft / 5280:.1f} miles", f"{ft * 0.3048 / 1000:.1f} km"),
                  _row("EVEREST", f"{ft / 29032:.1f} times its height", ""),
                  *([_row("FASTEST NOW", fast["name"], f"{round(fast['speed_kt'] * 1.15078):,} mph")] if fast and fast.get("speed_kt") else [])],
            head=f"The highest plane over the UK right now is {high['name']} at {ft:,} ft, {ft / 5280:.1f} miles up",
            parts=[f"That's {ft / 29032:.1f} times the height of Everest",
                   *([f"The fastest, {fast['name']}, is doing {round(fast['speed_kt'] * 1.15078):,} mph over the ground"]
                     if fast and fast.get("speed_kt") else [])],
            title="How high the highest plane over the UK is right now", source="Live aircraft positions (ADS-B)", tags=SKY_TAGS))
    if sky.get("busiest_airline") and sky.get("up"):
        airline = sky["busiest_airline"]
        share = airline["count"] * 100 / sky["up"]
        facts.append(_fact(
            "busiest-airline", big=f"{share:.0f}%", big_label="of planes over the UK now", small=airline["operator"],
            rows=[_row("AIRLINE", airline["operator"], f"{airline['count']} in the air"), _row("ALL AIRCRAFT", f"{sky['up']:,}", "in the air now"),
                  *([_row("MILITARY", f"{sky['military']}", "aircraft now", "late")] if sky.get("military") else [])],
            head=f"Right now about 1 in {max(1, round(sky['up'] / airline['count']))} planes over the UK is {airline['operator']}: "
                 f"{airline['count']} of {sky['up']:,}",
            parts=[], title="Which airline fills the UK sky right now", source="Live aircraft positions (ADS-B)", tags=SKY_TAGS))
    rail = rail or {}
    if rail.get("running") and rail.get("percent_on_time") is not None:
        facts.append(_fact(
            "trains-now", big=f"{rail['running']:,}", big_label="trains running right now", small=f"{rail.get('percent_on_time', '?')}% on time",
            rows=[*([_row("BEST", rail["best_operator"]["operator"], f"{rail['best_operator']['running']} running, all on time")]
                    if (rail.get("best_operator") or {}).get("late") == 0 else []),
                  *([_row("BIGGEST DELAY", f"{rail['biggest_delay']['train']} to {rail['biggest_delay']['destination']}",
                          f"{rail['biggest_delay']['minutes']} min late", "bad")] if rail.get("biggest_delay") else [])],
            head=f"There are {rail['running']:,} trains running on Britain's railways right now, and {rail.get('percent_on_time', '?')}% are on time",
            parts=[], title="How many trains are running right now", source="Network Rail live train running"))
    if routes:
        # Counted one way, from the day's timetable the planner holds.
        top = routes[0]
        facts.append(_fact(
            "busiest-route", big=f"{top['trains']:,}", big_label="trains a day, one way", small="between two stations",
            rows=[_row(f"{r['trains']:,} A DAY", f"{r['a']} to {r['b']}", "") for r in routes[:4]],
            head=f"More trains run from {top['a']} to {top['b']} than between any other two stations in Britain: "
                 f"{top['trains']:,} a day",
            parts=["Next: " + ", ".join(f"{r['a']} to {r['b']} ({r['trains']:,})" for r in routes[1:3])],
            title=f"The most trains between two stations: {top['a']} to {top['b']}", source="Network Rail timetable"))
    if engineering and engineering.get("big") and engineering["big"] != "0":
        top = (engineering.get("areas") or [None])[0]
        facts.append(_fact(
            "engineering-buses", big=engineering["big"], big_label="replacement buses today", small=engineering.get("small", ""),
            rows=[_row(f"{a['buses']:,} BUSES", a["name"], ", ".join(a["operators"][:2])) for a in (engineering.get("areas") or [])[:4]],
            head=f"{engineering['big']} buses are booked to replace trains on Britain's railways today",
            parts=[f"The most: {top['name']}, {top['buses']:,} buses"] if top else [],
            title="How many buses replace trains today", source="Network Rail timetable"))
    if steam and steam.get("big") and steam["big"] != "0":
        facts.append(_fact(
            "special-trains", big=steam["big"], big_label="special trains booked today", small=steam.get("small", ""),
            rows=steam.get("rows") or [],
            head=f"{steam['big']} railtours and charter trains are booked on the main line today, often steam-hauled",
            parts=[], title="How many special trains run today", source="Network Rail timetable"))
    return facts
