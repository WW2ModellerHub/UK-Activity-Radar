#!/usr/bin/env python3
"""Where every plane over the UK would land, for the `land` Short (ten-films.js).

    python3 scripts/shorts/land_plan.py SNAPSHOT.json [more.json ...] [--rush] [--peak=630 --wide]

A snapshot is /api/tv/positions?w=-11&s=49&e=3&n=61&kinds=a saved as DD-HHMM.json
(December 2026, UK time). Of several, the one with the most planes is used. Writes land-planes.json.
--peak=N makes a busier sky than any one snapshot: the fullest, plus planes from the others that had since landed or left, up to N. The film then says it is from our
live map. --wide keeps every plane on the map, over Ireland, the sea and the near Continent too, as the site's own count does.
Recordings from planes-log.js (.ndjson.xz) can fill in the last few.
Our own estimate: each plane goes to whichever main airport can take it soonest, one landing every
2 minutes on each runway; small slow planes go to a small field near by. Helicopters are left out.
"""
import collections, json, lzma, math, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
GAP, NEAR_MILES = 2.0, 12
AIRPORTS = [  # name, lon, lat, runways that can land planes at once
    ("Heathrow", -0.4543, 51.4700, 2), ("Gatwick", -0.1821, 51.1537, 1), ("Stansted", 0.2350, 51.8850, 1), ("Luton", -0.3717, 51.8747, 1),
    ("London City", 0.0553, 51.5053, 1), ("Southend", 0.6956, 51.5714, 1), ("Birmingham", -1.7480, 52.4539, 1), ("East Midlands", -1.3278, 52.8311, 1),
    ("Manchester", -2.2750, 53.3537, 2), ("Liverpool", -2.8497, 53.3336, 1), ("Leeds Bradford", -1.6606, 53.8659, 1), ("Newcastle", -1.6917, 55.0375, 1),
    ("Teesside", -1.4294, 54.5092, 1), ("Humberside", -0.3508, 53.5744, 1), ("Norwich", 1.2828, 52.6758, 1), ("Bristol", -2.7191, 51.3827, 1),
    ("Cardiff", -3.3433, 51.3967, 1), ("Exeter", -3.4139, 50.7344, 1), ("Newquay", -4.9954, 50.4406, 1), ("Southampton", -1.3568, 50.9503, 1),
    ("Bournemouth", -1.8425, 50.7800, 1), ("Edinburgh", -3.3725, 55.9500, 1), ("Glasgow", -4.4331, 55.8719, 1), ("Prestwick", -4.5867, 55.5094, 1),
    ("Aberdeen", -2.1978, 57.2019, 1), ("Inverness", -4.0475, 57.5425, 1), ("Belfast Intl", -6.2158, 54.6575, 1), ("Belfast City", -5.8725, 54.6181, 1)]
HELICOPTERS = re.compile(r"(NHZ|HKS|ULR|HLE|UKP|BND)")
UK = json.load(open(os.path.join(HERE, "../../prototypes/above-you/uk.json")))["uk"]
COAST = [p for ring in UK for p in ring[::4]]


def miles(a, b):
    r = math.pi / 180
    x = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 7917.5 * math.asin(math.sqrt(x))


def on_land(lo, la):
    inside = False
    for ring in UK:
        for a, b in zip(ring, ring[-1:] + ring[:-1]):
            if (a[1] > la) != (b[1] > la) and lo < (b[0] - a[0]) * (la - a[1]) / (b[1] - a[1]) + a[0]:
                inside = not inside
    return inside


def flying(rows):
    return [r for r in rows if (r[6] or 0) > 400 and (r[7] or 0) > 50 and not HELICOPTERS.match(r[5])]


def recorded(path):
    first = {}
    for line in lzma.open(path, "rt"):
        for call, la, lo, heading, feet, knots in json.loads(line)["rows"]:
            first.setdefault(call, ["a", la, lo, heading, "", call, feet, knots, 0])
    return flying(first.values())


def over_uk(rows):
    """Rows in the air over the UK or within 12 miles of it: [_, lat, lon, heading, _, callsign, feet, knots, _]."""
    return [r for r in flying(rows) if (on_land(r[2], r[1]) or min(miles((r[2], r[1]), p) for p in COAST) <= NEAR_MILES)]


def big(r):
    return r[6] > 24000 or r[7] > 380


def nearest(r):
    return min((miles((r[2], r[1]), a[1:3]), i) for i, a in enumerate(AIRPORTS))


def plan(planes):
    small = [r for r in planes if r[7] < 170 and r[6] < 9000 and nearest(r)[0] > 9]
    jobs = []
    for r in (r for r in planes if r not in small):
        speed = min(max(r[7], 110), 300) * 1.15078 / 60
        times = [(max(miles((r[2], r[1]), a[1:3]) / speed, r[6] / 2500) + 2, i) for i, a in enumerate(AIRPORTS) if not (a[0] == "London City" and big(r))]
        jobs.append((min(times)[0], r, times))
    free, out = collections.defaultdict(float), []
    for _, r, times in sorted(jobs, key=lambda j: j[0]):
        lands, i, k, there = min((max(there, free[i, k]), i, k, there) for there, i in times for k in range(AIRPORTS[i][3]))
        free[i, k] = lands + GAP
        out.append([r[2], r[1], r[3], int(big(r)), i, AIRPORTS[i][1], AIRPORTS[i][2], round(there, 2), round(lands, 2)])
    for n, r in enumerate(small):
        away, i = nearest(r)
        part, m = min(1, 7 / away), round(3.2 + (n * 0.618 % 1) * 3.4, 2)
        out.append([r[2], r[1], r[3], 0, -1, round(r[2] + (AIRPORTS[i][1] - r[2]) * part, 3), round(r[1] + (AIRPORTS[i][2] - r[1]) * part, 3), m, m])
    return sorted(out, key=lambda p: p[8])


if __name__ == "__main__":
    found, spare = [], []
    for name in (a for a in sys.argv[1:] if not a.startswith("--")):
        try:
            if name.endswith(".xz"):
                spare += recorded(name)
                continue
            found.append(((flying if "--wide" in sys.argv else over_uk)(json.load(open(name))["rows"]), os.path.basename(name)[:-5]))
        except (ValueError, KeyError) as error:
            print(name, "skipped:", type(error).__name__)
    print(" ".join(f"{at}={len(p)}" for p, at in found))
    planes, at = max(found, key=lambda f: len(f[0]))
    peak = next((int(a[7:]) for a in sys.argv if a.startswith("--peak=")), 0)
    if peak:
        seen, planes = {r[5] for r in planes}, list(planes)
        for other in [f[0] for f in sorted(found, key=lambda f: f[1])] + [spare]:
            for r in other:
                if len(planes) < peak and r[5] not in seen:
                    seen.add(r[5])
                    planes.append(r)
        if len(planes) < peak:
            sys.exit(f"only {len(planes)} different planes in these snapshots")
    done = plan(planes)
    landed = collections.Counter(p[4] for p in done)
    json.dump({"at": f"2026-12-{at[:2]}T{at[3:5]}:{at[5:7]}Z", "rush": "--rush" in sys.argv, "peak": peak, "airports": [[*a[:3], landed[i]] for i, a in enumerate(AIRPORTS)], "planes": done},
              open(os.path.join(HERE, "land-planes.json"), "w"), separators=(",", ":"))
    last = done[-1]
    print(at, len(done), "planes,", landed[-1], "small; last", AIRPORTS[last[4]][0], last[8], "waited", round(last[8] - last[7], 1), "| top", [(AIRPORTS[i][0], n) for i, n in landed.most_common(5) if i >= 0])
