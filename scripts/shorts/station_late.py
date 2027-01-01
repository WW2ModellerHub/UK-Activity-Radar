#!/usr/bin/env python3
"""How late are the trains at a station? For replies under the `worst` Short.   python3 station_late.py "Stoke" ["York" ...]

station-lateness.json: [name, % over 3 minutes late, % cancelled], worst first, from ORR table 3130a (13 four-week periods to December 2026; Open Government Licence v3.0).
"""
import json
import pathlib
import sys

ROWS = json.loads((pathlib.Path(__file__).parent / "station-lateness.json").read_text())
for want in sys.argv[1:]:
    hits = [(i, r) for i, r in enumerate(ROWS, 1) if want.lower() in r[0].lower()]
    print("\n".join(f"{n}: {late:.0f}% late, {canc:.0f}% cancelled, {i:,} worst of {len(ROWS):,}" for i, (n, late, canc) in hits) or f"{want}: not in the list")
