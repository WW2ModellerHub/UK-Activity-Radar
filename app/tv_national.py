"""Britain's sky in three numbers, for the TV's "In the sky" panel: about how
many people are up there, the next plane to touch down, and how many have
landed today at the big airports.

People on board is an estimate, and says so: each airliner's usual seats (by
its type) times a typical load. Cargo, military and private aircraft count
for nothing.
"""
from __future__ import annotations

from datetime import datetime

# Usual seats by ICAO type, as flown by the airlines seen over Britain.
SEATS = {
    "A318": 107, "A319": 144, "A19N": 150, "A320": 180, "A20N": 186, "A321": 220, "A21N": 220,
    "A332": 280, "A333": 300, "A338": 260, "A339": 290, "A343": 290, "A346": 350, "A359": 320, "A35K": 360, "A388": 500,
    "B712": 117, "B733": 148, "B734": 168, "B737": 149, "B738": 189, "B739": 180, "B37M": 160, "B38M": 189, "B39M": 193,
    "B744": 380, "B748": 410, "B752": 200, "B753": 250, "B762": 220, "B763": 260, "B764": 300,
    "B772": 320, "B77L": 320, "B773": 380, "B77W": 360, "B788": 240, "B789": 290, "B78X": 320,
    "E170": 76, "E175": 88, "E190": 100, "E195": 120, "E290": 110, "E295": 134, "BCS1": 110, "BCS3": 145,
    "CRJ7": 70, "CRJ9": 88, "CRJX": 100, "AT72": 70, "AT75": 70, "AT76": 72, "DH8D": 78, "DH8C": 50,
    "SF34": 34, "J328": 32, "D328": 32, "SB20": 50, "C919": 160,
}
LOAD = 0.8                  # a typical share of seats taken
# Airlines flying freight only, by callsign: their aircraft carry no passengers.
CARGO = ("FDX", "UPS", "DHK", "DHX", "BCS", "CLX", "GTI", "ABW", "CKS", "BOX", "MPH", "TAY", "SWN", "NPT", "AHK",
         "CAO", "ABR", "LCO", "CLU", "GEC")


def people_on_board(aircraft: list) -> int:
    """About how many people are in the air, from airliners' seats; 0 when none known."""
    from .tv import _flag
    seats = 0
    for a in aircraft:
        if getattr(a, "type", "") != "aircraft" or _flag(a) == "m":
            continue
        if str(getattr(a, "name", "") or "").upper().startswith(CARGO):
            continue
        alt = getattr(a, "altitude_ft", None)
        if not isinstance(alt, (int, float)) or alt <= 0:
            continue                               # on the ground: boarding, or just arrived
        seats += SEATS.get(str(getattr(a, "aircraft_type_code", "") or "").upper(), 0)
    return round(seats * LOAD)


def about(n: int) -> str:
    """'about 41,000': rounded as an estimate should be."""
    step = 1000 if n >= 10000 else 100
    return f"about {round(n / step) * step:,}"


def next_touchdown(aircraft: list, now: datetime) -> dict | None:
    """The next plane to land at one of the big airports: {callsign, airport, at}."""
    from .tv import AIRPORTS
    from .tv_landings import AIRPORTS as NAMED, arrivals
    names = {a["place"]: a["names"] for a in NAMED}
    best = None
    for airport in AIRPORTS:
        found = arrivals({**airport, "names": names.get(airport["place"], ())}, aircraft, now)
        found = [f for f in found if str(getattr(f[1], "name", "") or "").strip()]
        if found and (best is None or found[0][0] < best[0]):
            best = (found[0][0], found[0][1], airport["place"].removesuffix(" Airport"))
    if best is None:
        return None
    minutes, plane, place = best
    return {"callsign": str(plane.name).strip(), "airport": place, "at": round(now.timestamp() + minutes * 60),
            "in": f"{max(1, round(minutes))} min"}
