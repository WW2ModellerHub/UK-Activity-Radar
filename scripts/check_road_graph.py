"""Plan a few known journeys on a freshly built road graph and fail the
build if any is missing or far from what the roads should give.

    python scripts/check_road_graph.py road-graph
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.road_router import RoadRouter  # noqa: E402

# (from, to, lat/lon pairs, sensible driving km range)
JOURNEYS = [
    ("Leeds", "York", (53.7957, -1.5479), (53.9590, -1.0815), (35, 55)),
    ("London (Trafalgar Sq)", "Manchester (Piccadilly)", (51.5080, -0.1281), (53.4774, -2.2309), (300, 360)),
    ("Bristol", "Cardiff", (51.4545, -2.5879), (51.4816, -3.1791), (60, 80)),
    ("Edinburgh", "Glasgow", (55.9533, -3.1883), (55.8642, -4.2518), (70, 95)),
    ("Penzance", "Inverness", (50.1186, -5.5372), (57.4778, -4.2247), (1000, 1250)),
]


def main(folder: str) -> int:
    router = RoadRouter(Path(folder), download=False)
    if router.graph is None:
        print("graph did not open:", router.error)
        return 1
    print(router.graph.meta)
    failed = 0
    for a, b, origin, destination, (low, high) in JOURNEYS:
        t = time.time()
        plan = router.plan(*origin, *destination)
        took = time.time() - t
        if not plan["itineraries"]:
            print(f"FAIL {a} -> {b}: no route ({took:.1f}s)")
            failed += 1
            continue
        best = plan["itineraries"][0]
        km, minutes = best["distance_meters"] / 1000, best["duration_seconds"] / 60
        roads = [s["road_numbers"][0] for s in best["instructions"] if s["road_numbers"]]
        ok = low <= km <= high
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {a} -> {b}: {km:.0f} km, {minutes:.0f} min, {len(plan['itineraries'])} option(s), "
              f"via {' '.join(dict.fromkeys(roads))[:120]} ({took:.1f}s)")
    failed += check_places(router)
    return 1 if failed else 0


# (point, the town it is in) and (typed, a town the answer should be in)
TOWNS = [((53.7997, -1.5492), "Leeds"), ((52.5390, -1.3720), "Hinckley"), ((51.5014, -0.1419), "London"),
         ((55.8609, -4.2514), "Glasgow")]
STREETS = [("downing street", "London"), ("castle street, hinckley", "Hinckley"),
           ("leicester royal infirmary", "Leicester"), ("wembley stadium", ("London", "Wembley"))]


def check_places(router) -> int:
    places = router.places
    if places is None:
        print("FAIL towns and streets index did not open")
        return 1
    failed = 0
    for (lat, lon), town in TOWNS:
        got = places.town_at(lat, lon)
        ok = got == town
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} town at {lat},{lon}: {got} (expected {town})")
    for typed, town in STREETS:
        rows = places.streets(typed)
        ok = any(r["town"] in ((town,) if isinstance(town, str) else town) for r in rows)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {typed!r}: " + "; ".join(f"{r['name']}, {r['town']} ({r['kind'] or 'street'})" for r in rows[:4]))
    print(f"places {places.places.lat.size:,}, streets and venues {places.count:,}")
    return failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "road-graph"))
