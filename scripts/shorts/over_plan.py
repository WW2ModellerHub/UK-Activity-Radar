#!/usr/bin/env python3
"""An hour of real planes for the `over` Short (night.html): how many pass within 5 miles of each town.

    python3 scripts/shorts/over_plan.py scripts/shorts/recordings/new-years-eve-planes.ndjson.xz [--town Leeds York]

The recording is made by planes-log.js. Writes over-planes.json: when it was, every plane's path as [seconds, lon, lat, feet, ...], and when
each plane first came near, for the busiest towns and the ones the film names. --town prints a town's count, for replies. Police, rescue and military flights are left out altogether.
"""
import collections, datetime, json, lzma, math, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
MILES, SKIP = 5.0, re.compile(r"^(UKP|HLE|NPAS|HEMS|LIFE|RESCU|SRG|COAST|CG\d|RRR|ASCOT|TARTN|RCH|CFC|GAF|FAF|IAM|BAF\d|NATO)")
CITIES = ["Plymouth", "Glasgow", "Edinburgh", "Cardiff", "Leeds", "Liverpool", "Manchester", "Bristol", "Birmingham", "London", "Belfast", "Newcastle upon Tyne", "Norwich", "Aberdeen", "Southampton"]
towns = json.load(open(os.path.join(HERE, "santa-route.json")))


def read(name):
    with (lzma.open(name, "rt") if name.endswith("xz") else open(name)) as f:
        rows = [json.loads(line) for line in f]
    start, paths = rows[0]["t"], collections.defaultdict(list)
    for r in rows:
        for call, la, lo, _, feet, knots in r["rows"]:
            if call and not SKIP.match(call) and (feet or 0) > 300 and (knots or 0) > 50:
                paths[call].append((round((r["t"] - start) / 1000), lo, la, feet))
    return rows, paths


def flat(lo, la):
    return lo * 69.17 * math.cos(la * math.pi / 180), la * 69.05


def pieces(p):
    """Cut a path where the plane was lost or its place jumped."""
    out, now = [], [p[0]]
    for a, b in zip(p, p[1:]):
        (x, y), (u, v) = flat(a[1], a[2]), flat(b[1], a[2])
        far = math.hypot(u - x, (b[2] - a[2]) * 69.05)
        if b[0] - a[0] > 90 or far > 0.2 * (b[0] - a[0]) + 0.6:      # 0.2 miles a second is 720 mph
            out.append(now); now = []
        now.append(b)
    return [q for q in out + [now] if len(q) > 3 and q[-1][0] - q[0][0] >= 40]


def smooth(p, wide=22):
    """The map's guesses between reports make a path wobble: even it out over about a minute."""
    out = []
    for i, q in enumerate(p):
        near = [r for r in p[max(0, i - 6): i + 7]]
        w = [math.exp(-((r[0] - q[0]) / wide) ** 2) for r in near]
        edge = min(i, len(p) - 1 - i) < 2
        out.append(q if edge else (q[0], *(sum(a * r[n] for a, r in zip(w, near)) / sum(w) for n in (1, 2, 3))))
    return out


def simple(p, slack=0.05):
    """The fewest points that keep the shape, the height and the timing (miles)."""
    keep, todo = {0, len(p) - 1}, [(0, len(p) - 1)]
    while todo:
        i, j = todo.pop()
        a, b, worst, at = p[i], p[j], 0, None
        for k in range(i + 1, j):
            u = (p[k][0] - a[0]) / (b[0] - a[0])
            x, y = flat(p[k][1], p[k][2]); m, n = flat(a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u)
            off = math.hypot(x - m, y - n) + abs(p[k][3] - a[3] - (b[3] - a[3]) * u) / 6000
            if off > worst: worst, at = off, k
        if worst > slack: keep.add(at); todo += [(i, at), (at, j)]
    return [p[k] for k in sorted(keep)]


def over(paths, lo, la):
    """When each plane first comes within 5 miles, in seconds."""
    c = math.cos(la * math.pi / 180) * 69.17
    first = (next((q[0] for q in p if ((q[1] - lo) * c) ** 2 + ((q[2] - la) * 69.05) ** 2 <= MILES ** 2), None) for p in paths.values())
    return sorted(t for t in first if t is not None)


if __name__ == "__main__":
    rows, paths = read(sys.argv[1])
    if "--town" in sys.argv:
        for name in sys.argv[sys.argv.index("--town") + 1:]:
            for t in [t for t in towns if t[0].lower() == name.lower()]: print(t[0], t[2], t[1], len(over(paths, t[1], t[2])))
        sys.exit()
    # The busiest: only towns near where many planes went need counting.
    cell = collections.defaultdict(set)
    for call, p in paths.items():
        for q in p: cell[(int(q[1] * 5 + 100), int(q[2] * 8))].add(call)
    likely = sorted(towns, key=lambda t: -max(len(cell.get((int(t[1] * 5 + 100) + i, int(t[2] * 8) + j), ())) for i in (-1, 0, 1) for j in (-1, 0, 1)))[:500]
    top = sorted(([t[0], t[1], t[2], over(paths, t[1], t[2])] for t in likely), key=lambda t: -len(t[3]))[:12]
    named = [[t[0], t[1], t[2], over(paths, t[1], t[2])] for n in CITIES for t in towns if t[0] == n]
    lines = [[v for q in simple(smooth(s)) for v in (q[0], round(q[1], 4), round(q[2], 4), round(q[3], -1))] for p in paths.values() for s in pieces(p)]
    at = lambda r: datetime.datetime.fromtimestamp(r["t"] / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    json.dump({"from": at(rows[0]), "to": at(rows[-1]), "seconds": round((rows[-1]["t"] - rows[0]["t"]) / 1000), "planes": len(paths), "miles": MILES, "top": top, "named": named, "seen": sorted(p[0][0] for p in paths.values()), "paths": lines}, open(os.path.join(HERE, "over-planes.json"), "w"), separators=(",", ":"))
    print(at(rows[0]), at(rows[-1]), len(paths), "planes", len(lines), "paths", sum(len(l) for l in lines) // 4, "points"); print("top", [(t[0], len(t[3])) for t in top]); print("named", [(t[0], len(t[3])) for t in named])
