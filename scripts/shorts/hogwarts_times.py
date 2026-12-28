#!/usr/bin/env python3
"""Leave a station at 8am on a normal Tuesday: when does a train get you to Glenfinnan ("Hogwarts")?

    python3 scripts/shorts/hogwarts_times.py Leeds "Milton Keynes"    answers for replies
    python3 scripts/shorts/hogwarts_times.py --film                   writes hogwarts-line.json, the film's 39 routes

hogwarts-trains.json holds the trains it knows: {stations: [[name, lon, lat]], trains: [[uid, station, minute, station, minute ...]]}.
They are the ones between England and Scotland, the Highland line, and the main morning trains that feed them, not the whole
timetable. An early answer is right; check a late one against another route when the town is near a boundary or few trains call.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).parent
DATA = json.loads((HERE / "hogwarts-trains.json").read_text())
NAMES = [s[0] for s in DATA["stations"]]
POINT = {s[0]: s[1:] for s in DATA["stations"]}
GOAL = "GLENFINNAN"
# Between two stations in one city, in minutes. ScotRail says to allow about 30 across Glasgow.
WALKS = [("GLASGOW CENTRAL", "GLASGOW QUEEN STREET", 30), ("LONDON PADDINGTON", "LONDON EUSTON", 40), ("LONDON PADDINGTON", "LONDON KINGS CROSS", 40),
         ("LONDON EUSTON", "LONDON KINGS CROSS", 20), ("LONDON VICTORIA", "LONDON EUSTON", 35), ("LONDON VICTORIA (E)", "LONDON EUSTON", 35),
         ("LONDON VICTORIA", "LONDON KINGS CROSS", 35), ("LONDON WATERLOO", "LONDON EUSTON", 35), ("ST PANCRAS INTERNATIONAL", "LONDON KINGS CROSS", 15),
         ("ST PANCRAS INTERNATIONAL", "LONDON EUSTON", 20), ("WIGAN WALLGATE", "WIGAN NORTH WESTERN", 10), ("BRADFORD INTERCHANGE", "BRADFORD FORSTER SQUARE", 20)]
CHANGE = {"GLASGOW CENTRAL": 15, "GLASGOW QUEEN STREET": 10, "EDINBURGH": 10, "BIRMINGHAM NEW STREET": 12, "LONDON KINGS CROSS": 15, "LONDON EUSTON": 15}
# The timetable gives leaving times where a train goes on; these are when it pulls in at Glenfinnan.
ARRIVES = {529: 528, 661: 657, 771: 770, 1015: 1011, 1365: 1364, 2211: 2210}
FILM = {"Fort William": "FORT WILLIAM", "Mallaig": "MALLAIG", "Glasgow": "GLASGOW QUEEN STREET", "Oban": "OBAN", "Edinburgh": "EDINBURGH", "Aberdeen": "ABERDEEN",
        "Dundee": "DUNDEE", "Stranraer": "STRANRAER", "Ayr": "AYR", "Wick": "WICK", "Newcastle": "NEWCASTLE", "Sunderland": "SUNDERLAND", "York": "YORK",
        "Carlisle": "CARLISLE", "Preston": "PRESTON", "Liverpool": "LIVERPOOL LIME STREET", "Crewe": "CREWE", "Leeds": "LEEDS", "Manchester": "MANCHESTER PICCADILLY",
        "Hull": "HULL", "Sheffield": "SHEFFIELD", "Bradford": "BRADFORD INTERCHANGE", "Nottingham": "NOTTINGHAM", "Birmingham": "BIRMINGHAM NEW STREET",
        "Norwich": "NORWICH", "Cambridge": "CAMBRIDGE", "London": "LONDON EUSTON", "Brighton": "BRIGHTON", "Dover": "DOVER PRIORY", "Portsmouth": "PORTSMOUTH HARBOUR",
        "Southampton": "SOUTHAMPTON CENTRAL", "Weymouth": "WEYMOUTH", "Bristol": "BRISTOL TEMPLE MEADS", "Cardiff": "CARDIFF CENTRAL", "Aberystwyth": "ABERYSTWYTH",
        "Holyhead": "HOLYHEAD", "Exeter": "EXETER ST DAVIDS", "Plymouth": "PLYMOUTH", "Penzance": "PENZANCE"}

walks: dict[str, list] = {}
for one, other, minutes in WALKS:
    walks.setdefault(one, []).append((other, minutes))
    walks.setdefault(other, []).append((one, minutes))
CALLS = {}
for uid, *row in DATA["trains"]:
    for day in (0, 1440):                       # today's trains, and the same again tomorrow
        CALLS[uid, day] = [(NAMES[s], m + day) for s, m in zip(row[::2], row[1::2])]
HOPS = sorted((a[1], b[1], a[0], b[0], train) for train, calls in CALLS.items() for a, b in zip(calls, calls[1:]))


def journey(start: str, leave: int = 480):
    """(arrival minute, [(from, leaves, to, arrives, train)]) for the earliest arrival, or (None, [])."""
    at, ready, boarded, how = {start: leave}, {start: leave}, {}, {}

    def reach(place, minute, by, change):
        if minute < at.get(place, 1e9):
            at[place], how[place], ready[place] = minute, by, min(ready.get(place, 1e9), minute + change)
            return True
        return False

    for place, minutes in walks.get(start, []):
        reach(place, leave + minutes, (start, leave, None), 0)
    for leaves, arrives, a, b, train in HOPS:
        if train not in boarded and ready.get(a, 1e9) > leaves:
            continue
        boarded.setdefault(train, (a, leaves))
        if reach(b, arrives, (*boarded[train], train), CHANGE.get(b, 5)):
            for place, minutes in walks.get(b, []):
                reach(place, arrives + minutes, (b, arrives, None), 0)
    if GOAL not in at:
        return None, []
    legs, place = [], GOAL
    while place != start and len(legs) < 15:
        a, leaves, train = how[place]
        legs.append((a, leaves, place, at[place], train))
        place = a
    return ARRIVES.get(at[GOAL], at[GOAL]), legs[::-1]


def clock(minute: int) -> str:
    hour, rest = divmod(minute % 1440, 60)
    return f"{hour % 12 or 12}:{rest:02d}{'am' if hour < 12 else 'pm'}" + (" TOMORROW" if minute >= 1440 else "")


def film():
    out = {}
    for name, station in FILM.items():
        arrives, legs = journey(station)
        points = [[*POINT[station], 480]]
        for a, leaves, b, ends, train in legs:
            calls = [(a, leaves), (b, ends)] if train is None else [c for c in CALLS[train] if leaves <= c[1] <= ends]
            points += [[*POINT[place], minute] for place, minute in calls]
        points[-1][2] = arrives
        out[name] = {"at": arrives, "pts": points}
    (HERE / "hogwarts-line.json").write_text(json.dumps(out, separators=(",", ":")))
    print(len(out), "towns")


if __name__ == "__main__":
    if sys.argv[1:] == ["--film"]:
        film()
    for want in [a for a in sys.argv[1:] if a != "--film"]:
        hits = [n for n in NAMES if n.startswith(want.upper())] or [n for n in NAMES if want.upper() in n]
        if not hits:
            print(f"{want}: not in the saved trains, look it up")
        for station in hits[:4]:
            arrives, legs = journey(station)
            took = f"{(arrives - 480) // 60} h {(arrives - 480) % 60:02d}" if arrives else ""
            print(f"{station}: {clock(arrives) if arrives else 'no route in the saved trains'} {took}  " + ", ".join(f"{a} {clock(m)}" for a, m, *_ in legs))
