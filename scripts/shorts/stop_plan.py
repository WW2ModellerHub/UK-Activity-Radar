#!/usr/bin/env python3
"""Every passenger train in Britain on Christmas Eve 2026, for the `stop` Short (ten-films.js).

    python3 scripts/shorts/stop_plan.py

From our own recordings in recordings/. Writes stop-trains.json:
  trains  every one on our map at 4:52pm, moving or at a platform: [lon, lat] in thousandths, every 5 minutes for the 50 minutes before, oldest first
  night   the same every 10 minutes from 6pm until there are none: [minute of the day, count, lon, lat, lon, lat, ...] in hundredths
  most    the moving train furthest from any station: [index, miles, station]
  cities  [name, lon, lat, trains nearest to it]
1,459 of the 2,418 were moving (more than 0.3 miles within six minutes either way); the rest were waiting to leave or had just arrived.
A train is shown at its last reported point, so never say how many were between stations.
"""
import collections, json, lzma, math, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
STATIONS = json.load(open(os.path.join(HERE, "stations.json")))["stations"]  # name, lat, lon
CITIES = [("London", -0.12, 51.51), ("Brighton", -0.14, 50.83), ("Ashford", 0.87, 51.14), ("Southampton", -1.41, 50.91), ("Reading", -0.97, 51.46), ("Exeter", -3.53, 50.73),
          ("Plymouth", -4.14, 50.38), ("Bristol", -2.58, 51.45), ("Cardiff", -3.18, 51.48), ("Swansea", -3.94, 51.62), ("Birmingham", -1.90, 52.48), ("Cambridge", 0.14, 52.19),
          ("Norwich", 1.31, 52.63), ("Nottingham", -1.15, 52.95), ("Shrewsbury", -2.75, 52.71), ("Liverpool", -2.98, 53.41), ("Manchester", -2.24, 53.48), ("Sheffield", -1.46, 53.38),
          ("Leeds", -1.55, 53.80), ("York", -1.09, 53.96), ("Carlisle", -2.93, 54.89), ("Newcastle", -1.62, 54.97), ("Edinburgh", -3.19, 55.95), ("Glasgow", -4.25, 55.86),
          ("Aberdeen", -2.10, 57.14), ("Inverness", -4.22, 57.48)]


def miles(a, b):
    r = math.pi / 180
    x = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 7917.5 * math.asin(math.sqrt(x))


def frames():
    """[(seconds, {headcode: [(lon, lat), ...]})] for passenger trains, every 30 seconds."""
    out = []
    for name in sorted(os.listdir(os.path.join(HERE, "recordings"))):
        if name.startswith("christmas-eve-"):
            for line in lzma.open(os.path.join(HERE, "recordings", name), "rt"):
                d, by = json.loads(line), collections.defaultdict(list)
                for code, la, lo, _ in d["rows"]:
                    if len(code) == 4 and code[0] in "129" and code[1].isalpha():
                        by[code].append((lo, la))
                out.append((d["t"] / 1000, by))
    return sorted(out, key=lambda f: f[0])


ALL = frames()


def at(seconds):
    return min(ALL, key=lambda f: abs(f[0] - seconds))[1]


def same(code, where, by, within):
    return min(((miles(where, q), q) for q in by.get(code, ()) if miles(where, q) < within), default=None)


def everyone(seconds):
    return [(code, p) for code, places in at(seconds).items() for p in places]


def moving(seconds):
    now, near = at(seconds), (at(seconds - 360), at(seconds + 360))
    return [(code, p) for code, places in now.items() for p in places
            if max([m[0] for m in (same(code, p, by, 16) for by in near) if m] or [0]) > 0.3]


if __name__ == "__main__":
    noon = time.mktime(time.strptime("2026-12-24 12:00 UTC", "%Y-%m-%d %H:%M %Z")) - time.timezone
    stop = noon + 4 * 3600 + 52 * 60 + 50
    trains, stuck, going = [], everyone(stop), set(moving(stop))
    past = [at(stop - 300 * k) for k in range(1, 11)]
    for code, p in stuck:
        path = [p]
        for by in past:
            hit = same(code, path[-1], by, 12)
            path.append(hit[1] if hit else path[-1])
        trains.append([round(v * 1000) for q in reversed(path) for v in q])
    far = [(min((miles(p, (s[2], s[1])), s[0]) for s in STATIONS if abs(s[1] - p[1]) < 0.6), i) for i, (code, p) in enumerate(stuck) if (code, p) in going]
    (away, station), most = max(far)
    night = []
    for minute in range(18 * 60, 27 * 60, 10):
        up = everyone(noon - 12 * 3600 + minute * 60) if noon - 12 * 3600 + minute * 60 < ALL[-1][0] else []
        night.append([minute, len(up)] + [v for q in sorted({(round(p[0] * 100), round(p[1] * 100)) for _, p in up}) for v in q])
        if not up:
            break
    near = collections.Counter(min(range(len(CITIES)), key=lambda i: miles(p, CITIES[i][1:])) for _, p in stuck)
    json.dump({"trains": trains, "night": night, "most": [most, round(away, 1), station], "cities": [[*c, near[i]] for i, c in enumerate(CITIES)]},
              open(os.path.join(HERE, "stop-trains.json"), "w"), separators=(",", ":"))
    print(len(trains), "moving; most stranded", stuck[most], round(away, 1), station)
    print([(f"{n[0] // 60 % 24}:{n[0] % 60:02d}", n[1]) for n in night])
    print([(c[0], near[i]) for i, c in enumerate(CITIES)], os.path.getsize(os.path.join(HERE, "stop-trains.json")))
