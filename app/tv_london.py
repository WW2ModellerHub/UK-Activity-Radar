"""London live: a part of London through its traffic cameras, in daylight.

A few minutes of every hour, the map flies to one part of London and the card
shows six of TfL's traffic cameras there at once, each clip numbered as its
pin on the map. A new part of London every fifteen minutes, central London
twice as often as the rest, and other places there the next time round.

Only cameras whose latest picture has been looked at and is fine are shown
(camera_check): the rest are smeared, a grey card, or raindrops.
"""
from __future__ import annotations

from datetime import datetime

EVERY_SECONDS = 15 * 60      # a new part of London this often
SHOW, LEAST = 6, 4           # cameras on the card; with fewer than LEAST there is no story
REACH_KM = 0.55              # the camera nearest a place, this near, is that place's
STAND_IN_KM = 0.25           # another in its stead must be nearer: Shaftesbury Avenue is not Piccadilly Circus
APART_KM = 0.25              # two cameras nearer than this look at the same junction
TRIES = 3                    # cameras tried at each place before going on to the next
SECONDS = 50                 # six pictures take longer to look at than one story

# Each part's places, the best known first, as (name, lat, lon). Every one has
# a TfL camera within REACH_KM.
AREAS = {
    "Central London": [
        ("Piccadilly Circus", 51.5100, -0.1347), ("Hyde Park Corner", 51.5027, -0.1527), ("Near Tower Bridge", 51.5030, -0.0790),
        ("King's Cross", 51.5308, -0.1230), ("Elephant & Castle", 51.4946, -0.1005), ("Trafalgar Square", 51.5080, -0.1281),
        ("Marble Arch", 51.5131, -0.1589), ("Old Street", 51.5256, -0.0876), ("Vauxhall", 51.4861, -0.1239),
        ("Borough", 51.5045, -0.0905), ("Victoria Embankment", 51.5105, -0.1150), ("Aldgate", 51.5140, -0.0750)],
    "South London": [
        ("Brixton", 51.4627, -0.1147), ("Clapham Common", 51.4618, -0.1384), ("Greenwich", 51.4830, -0.0020),
        ("Peckham", 51.4740, -0.0693), ("Wandsworth", 51.4571, -0.1920), ("Lewisham", 51.4657, -0.0142),
        ("Streatham", 51.4284, -0.1310), ("New Cross", 51.4757, -0.0364), ("Camberwell", 51.4740, -0.0930), ("Tooting", 51.4275, -0.1680)],
    "East London": [
        ("Stratford", 51.5416, -0.0033), ("Canary Wharf", 51.5080, -0.0200), ("Shoreditch", 51.5265, -0.0780),
        ("Bow", 51.5290, -0.0165), ("Dalston", 51.5461, -0.0750), ("Blackwall", 51.5085, -0.0030),
        ("Whitechapel", 51.5194, -0.0600), ("Hackney", 51.5450, -0.0553), ("Mile End", 51.5252, -0.0335)],
    "North London": [
        ("Camden Town", 51.5390, -0.1426), ("Highbury Corner", 51.5460, -0.1038), ("Archway", 51.5655, -0.1348),
        ("Swiss Cottage", 51.5432, -0.1740), ("Finsbury Park", 51.5643, -0.1064), ("Brent Cross", 51.5766, -0.2130),
        ("Holloway", 51.5560, -0.1170), ("Tottenham Hale", 51.5882, -0.0600), ("Wood Green", 51.5975, -0.1097)],
    "West London": [
        ("Hammersmith", 51.4923, -0.2236), ("Shepherd's Bush", 51.5046, -0.2187), ("Earl's Court", 51.4917, -0.1940),
        ("Notting Hill", 51.5090, -0.1963), ("Chiswick", 51.4890, -0.2620), ("Hanger Lane", 51.5302, -0.2933),
        ("Kew Bridge", 51.4880, -0.2880), ("Fulham", 51.4800, -0.1980), ("Ealing", 51.5130, -0.3050)],
}
TOUR = ("Central London", "South London", "East London", "Central London", "North London", "West London")


def _turn(now: datetime) -> tuple[int, str, int]:
    """(which fifteen minutes this is, the part of London, how many times that part has come up)."""
    slot = int(now.timestamp() // EVERY_SECONDS)
    rounds, stop = divmod(slot, len(TOUR))
    area = TOUR[stop]
    return slot, area, rounds * TOUR.count(area) + TOUR[:stop].count(area)


def _camera_at(place: tuple, cameras: list, look) -> dict | None:
    """The nearest camera to a place with a picture worth showing. One not
    looked at yet is waited for (a later build has it), not passed over."""
    from .tv import _km
    _, lat, lon = place
    near = sorted(((_km(lat, lon, c["lat"], c["lon"]), n) for n, c in enumerate(cameras)))
    for tried, (km, n) in enumerate(near[:TRIES]):
        if km > (STAND_IN_KM if tried else REACH_KM):
            return None
        fine = True if look is None else look(cameras[n])
        if fine:
            return cameras[n]
        if fine is None:
            return None
    return None


def london_scene(cameras: list, now: datetime, look=None) -> dict | None:
    """The part of London whose turn it is, through up to six of its cameras;
    None in the dark, or with too few pictures worth showing."""
    from .tv import _km, is_night
    from .tv_traffic import TFL_CREDIT
    if is_night(now, 51.505, -0.11):
        return None
    usable = [c for c in cameras if c.get("available", True) and c.get("image_url") and c.get("lat") and c.get("lon")]
    slot, area, times = _turn(now)
    places = AREAS[area]
    start = times * (SHOW // 2) % len(places)         # half of them new each time this part comes up
    shown: list[tuple[str, dict]] = []
    for place in places[start:] + places[:start]:
        camera = _camera_at(place, usable, look)
        if camera is None or any(_km(camera["lat"], camera["lon"], c["lat"], c["lon"]) < APART_KM for _, c in shown):
            continue
        shown.append((place[0], camera))
        if len(shown) == SHOW:
            break
    if len(shown) < LEAST:
        return None
    shown = shown[: len(shown) // 2 * 2]              # full rows only: two by two, or two by three
    return {
        "key": f"london:{slot}", "kind": "london", "place": area,
        "lat": round(sum(c["lat"] for _, c in shown) / len(shown), 5), "lon": round(sum(c["lon"] for _, c in shown) / len(shown), 5),
        "zoom": 14, "layers": "t", "seconds": SECONDS,
        "kicker": "London live", "why": f"Live cameras around {area[0].lower()}{area[1:]}",
        "stats": [], "list_title": "", "list": [],
        "cameras": [{"name": name, "url": c["image_url"], "video": c.get("video_url") or "", "lat": c["lat"], "lon": c["lon"]}
                    for name, c in shown],
        "marks": [{"lat": c["lat"], "lon": c["lon"], "pin": n} for n, (_, c) in enumerate(shown, 1)],      # named on the card
        "source": f"TfL traffic cameras, a new clip every few minutes. {TFL_CREDIT}",
        "score": 40,
    }
