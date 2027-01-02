"""The /tv live stream: its page, the tour of scenes it plays, and what it asks for while playing."""
from __future__ import annotations

import asyncio
import functools
import hashlib
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import anyio
import anyio.to_thread
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import main as site  # its services are set at start-up: always read as site.name (import app.main first)
from . import memory as _memory
from .chat_announce import Announcer, ChatPoster
from .config import settings
from .flight_routes import track_of
from .geo import box_around
from .media import wrong_livery
from .youtube_live import YouTubeLive

router = APIRouter()


TV_PAGE_FILES = ("tv.html", "tv.js", "tv.css")


def _tv_page_build() -> str:
    """Which version of the screen this server has: a short hash of its page,
    script and style, worked out again only when one of them changes. A
    screen that was loaded with another one reloads itself (tv.js)."""
    stamp = tuple((name, (path := site.STATIC_DIR / name).stat().st_mtime_ns, path.stat().st_size) for name in TV_PAGE_FILES)
    return _tv_page_hash(stamp)


@functools.lru_cache(maxsize=4)
def _tv_page_hash(stamp: tuple) -> str:
    digest = hashlib.sha1()
    for name, *_ in stamp:
        digest.update((site.STATIC_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


# The TV stream's own worker threads: however busy the rest of the site is, its
# page and its data never wait behind it. (Its photos, fetched from elsewhere
# and sometimes slow, are not in this lane: they must not hold it up either.)
_tv_lane = anyio.CapacityLimiter(6)


def _in_tv_lane(endpoint):
    @functools.wraps(endpoint)
    async def run(*args, **kwargs):
        return await anyio.to_thread.run_sync(functools.partial(endpoint, *args, **kwargs), limiter=_tv_lane)
    return run


@router.get("/tv", include_in_schema=False)
@_in_tv_lane
def tv_page():
    """A 1920x1080 screen made to be streamed live (see app/tv.py), stamped
    with its version. Never kept by a cache without asking again: a screen
    reloading itself after a deploy must get the new page, not the old one."""
    html = (site.STATIC_DIR / "tv.html").read_text(encoding="utf-8")
    html = html.replace('<meta name="tv-build" content="">', f'<meta name="tv-build" content="{_tv_page_build()}">', 1)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


_tv_cache: tuple[float, dict] = (-1e9, {})
_tv_building = threading.Lock()
TV_FRESH_SECONDS = 25
# A snapshot is only built when a screen asks. Left unasked overnight, the
# first screen in the morning was answered with one five hours old (the dark
# night look and 22 trains at noon): older than this, it waits for a new one.
TV_STALE_SECONDS = 240
TV_KEEP_WARM_SECONDS = 180       # with no screen open, one build this often keeps the day's graphs whole
TV_HISTORY_AFTER_SECONDS = 300   # after a restart the live feeds take minutes to fill: no samples until then
# ... and sometimes longer: 22 trains at 100% on time at 06:45, after five
# minutes, stretched the day's graph across five empty hours. A sample waits
# for the trains feed to fill, or for half an hour (a quiet night).
TV_HISTORY_MIN_TRAINS = 200
TV_HISTORY_COLD_SECONDS = 1800


def _tv_history_ready(trains: int, up_for: float) -> bool:
    """Is the live feed warm enough for a sample of the day's graph?"""
    return up_for > TV_HISTORY_AFTER_SECONDS and (trains >= TV_HISTORY_MIN_TRAINS or up_for > TV_HISTORY_COLD_SECONDS)
_tv_started = time.monotonic()
TV_WARM_VEHICLES = 300       # the start-up build waits for this many trains, planes and buses (or two minutes)


def _tv_refresh(quick: bool = False) -> None:
    """Build one snapshot; only one build runs at a time, however many screens ask.
    ``quick``: leave out the parts that are slow on a cold start (today's
    specials, the station boards, the facts), for a first snapshot in seconds."""
    global _tv_cache
    lock = _tv_building                          # the lock taken is the one let go, whatever happens meanwhile
    if not lock.acquire(blocking=False):
        return
    try:
        _tv_cache = (time.monotonic(), _tv_build(quick=quick))
    except Exception as exc:                     # keep showing the last snapshot; the next poll tries again
        _tv_cache = (time.monotonic() - TV_FRESH_SECONDS + 5, {**_tv_cache[1], "error": f"{type(exc).__name__}"})
    finally:
        lock.release()


async def _tv_keep_warm_loop() -> None:
    """A snapshot every few minutes even with no screen open: the day's
    graphs had a hole from 06:45 to noon, and the first screen back an old picture."""
    while True:
        await asyncio.sleep(60)
        if time.monotonic() - _tv_cache[0] > TV_KEEP_WARM_SECONDS and not _tv_building.locked():
            await asyncio.to_thread(_tv_refresh, bool(not _tv_cache[1]))


@router.get("/api/tv")
@_in_tv_lane
def tv_snapshot(request: Request):
    """Where the TV screen goes next and why. Answers at once with the last
    snapshot and builds the next one in the background, so a screen never waits
    on the build (which reads every live feed and can take many seconds)."""
    site._enforce_public_budget(request, site.tile_request_budget)
    if not _tv_cache[1] or time.monotonic() - _tv_cache[0] > TV_STALE_SECONDS:
        # Nothing yet, or so old it would show the wrong picture: wait for a quick build.
        with _tv_building:
            pass
        if not _tv_cache[1] or time.monotonic() - _tv_cache[0] > TV_STALE_SECONDS:
            _tv_refresh(quick=True)
            first = _tv_cache[1]
            threading.Thread(target=_tv_refresh, name="tv-build", daemon=True).start()
            return {**first, "build": _tv_page_build()}
    elif time.monotonic() - _tv_cache[0] > TV_FRESH_SECONDS and not _tv_building.locked():
        threading.Thread(target=_tv_refresh, name="tv-build", daemon=True).start()
    # The screen's version on this server: a screen loaded with another reloads itself.
    return {**_tv_cache[1], "build": _tv_page_build()}


def _with_stations(facts: list[dict]) -> list[dict]:
    """Station facts with where the station is, so the screen can go there."""
    where = {row["crs"]: row for row in site._stations()} if any(f.get("crs") for f in facts) else {}
    return [{**f, "lat": where[f["crs"]]["lat"], "lon": where[f["crs"]]["lon"], "station": where[f["crs"]]["name"]}
            if f.get("crs") in where else f for f in facts]


_tv_history = None
_tv_airports = None
_tv_watch = None
_tv_go_arounds = None
_tv_weather = None
_tv_races = None
_tv_counters = None
_tv_freight_paths: dict[int, list] = {}
TV_FREIGHT_LOOKUPS = 25          # timetables looked up per build: the rest come in the next few builds
RACE_EVERY_SECONDS = 240         # one train-vs-car pair planned every four minutes


# A big station's board takes seconds to work out: once every two minutes is
# plenty for a card that shows for half a minute.
BOARD_FRESH_SECONDS = 120
_tv_board_cache: dict[str, tuple[float, dict | None]] = {}
_tv_boards_read = None


def _tv_board_lookups():
    """The station boards the TV build reads: each at most every two minutes,
    and at most 20 seconds of reading a build (the rest wait for the next)."""
    global _tv_boards_read
    if _tv_boards_read is None:
        from .tv_boards import BoardLookups

        def read(crs: str):
            return site.smart_places.rail_board(crs, 8) if site.smart_places is not None else None
        _tv_boards_read = BoardLookups(read, fresh=BOARD_FRESH_SECONDS)
    return _tv_boards_read
_tv_league_ranks: list[tuple[float, dict]] = []     # (monotonic time, operator -> rank), for the league's arrows


def _tv_boards(board, now: datetime) -> list[dict]:
    """Flap-board cards: two big stations' departures and the day's league."""
    from .tv_boards import board_scene, league_scene, ranks, stations_now
    found = []
    for station in stations_now(now):
        held = _tv_board_cache.get(station[0])
        if held and time.monotonic() - held[0] < BOARD_FRESH_SECONDS:
            if held[1]:
                found.append(held[1])
            continue
        try:
            rows = board(station[0])
            first = next((r for r in (rows or {}).get("departures") or [] if int(r.get("minutes") or 0) >= 0), None)
            calling = site.smart_places.calling_after(first.get("schedule_id"), station[0]) if first and site.smart_places else []
            scene = board_scene(station, rows, calling)
        except Exception:
            scene = None
        _tv_board_cache[station[0]] = (time.monotonic(), scene)
        if scene:
            found.append(scene)
    if site.history_store is not None:
        try:
            today = site.history_store.operators_on()
        except Exception:
            today = []
        tick = time.monotonic()
        _tv_league_ranks.append((tick, ranks(today)))
        del _tv_league_ranks[:-200]
        then = [r for t, r in _tv_league_ranks if tick - t >= 3000]
        scene = league_scene(today, then[-1] if then else None)
        if scene:
            found.append(scene)
    return found


def _tv_race_loop() -> None:
    """Plan the TV's train-vs-car races in the background, one pair at a time,
    taking the planner's one slot so it never runs beside a journey page."""
    global _tv_races
    from .tv_race import RaceBoard
    _tv_races = RaceBoard()

    def train_plan(a, b):
        return site.rail_planner.plan({a: 0.0}, {b: 0.0}, None, options=3)

    def car_plan(lat1, lon1, lat2, lon2, a, b):
        return site.road_journey_planner.plan(lat1, lon1, lat2, lon2, "car", from_name=a, to_name=b)
    while True:
        time.sleep(RACE_EVERY_SECONDS)
        if not site.road_journey_planner.configured or not site._planner_build_slots.acquire(timeout=30):
            continue
        try:
            _tv_races.step(train_plan, car_plan)
        except Exception as exc:                # kept for /api/tv's "race_error"; the next pair still runs
            _tv_races.error = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            site._planner_build_slots.release()


tv_chat_poster = ChatPoster(settings.youtube_client_id, settings.youtube_client_secret, settings.youtube_refresh_token)
tv_announcer = Announcer(site.DATA_DIR / "youtube-posts.json", per_day=settings.youtube_chat_posts_per_day) if tv_chat_poster.configured else None
tv_youtube = YouTubeLive(settings.youtube_api_key, settings.youtube_video_id, settings.youtube_channel_id,
                         settings.youtube_chat_on_screen, poster=tv_chat_poster if tv_announcer else None, announcer=tv_announcer,
                         skip_titles=settings.youtube_skip_titles.split(","))


@router.get("/live", include_in_schema=False)
def watch_live():
    """'Watch live on YouTube': the stream now if one is running, else the channel's live page."""
    video = tv_youtube.video_id or settings.youtube_video_id
    if video and re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        target = f"https://www.youtube.com/watch?v={video}"
    elif settings.youtube_channel_id and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", settings.youtube_channel_id):
        target = f"https://www.youtube.com/channel/{settings.youtube_channel_id}/live"
    else:
        target = "/tv"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/api/tv/youtube", include_in_schema=False)
@_in_tv_lane
def tv_youtube_now(request: Request):
    """The stream's viewers and chat for the TV screen (polled from YouTube by one server thread)."""
    site._enforce_public_budget(request, site.tile_request_budget)
    return JSONResponse(tv_youtube.snapshot(), headers={"Cache-Control": "no-store"})


_TV_QR_PATH = re.compile(r"^/[A-Za-z0-9/:?&=._%-]{0,200}$")


@router.get("/api/tv/qr.svg", include_in_schema=False)
@_in_tv_lane
def tv_qr(request: Request, path: str = "/"):
    """A QR code for the TV screen: a phone scans it to open this scene live.
    Only our own site's paths, so the screen cannot be made to point elsewhere."""
    site._enforce_public_budget(request, site.tile_request_budget)
    if not _TV_QR_PATH.match(path):
        raise HTTPException(status_code=400, detail="Not a page on this site")
    return Response(_tv_qr_svg(path), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@functools.lru_cache(maxsize=256)
def _tv_qr_svg(path: str) -> bytes:
    import io

    import segno
    base = settings.public_base_url or "https://activityradar.uk"
    out = io.BytesIO()
    segno.make(base + path, error="m").save(out, kind="svg", scale=1, border=1, omitsize=True, dark="#0f1a2a", light="#ffffff", xmldecl=False)
    return out.getvalue()


# Chat requests made into scenes, by message: worked out once (a place lookup
# can take a second), kept while the request waits to be shown.
_tv_request_scenes: dict[str, dict | None] = {}


def _tv_rail_notices(crs: str) -> list[dict]:
    """National Rail's notices for one station, for a viewer's !delay request."""
    if not site.rdm.status().get("disruptions"):
        return []
    from .station_knowledge import disruption_items
    row = site.rail_planner.stations.get(crs) or {}
    here = {"name": row.get("name"), "lat": row["lat"], "lon": row["lon"]} if row.get("lat") is not None else None

    def locate(name: str):
        spot = next(iter(site._place_suggester().suggest(name, limit=1)), None)
        return (float(spot["lat"]), float(spot["lon"])) if spot and spot.get("lat") is not None else None
    # A notice about somewhere far away (a station list can carry one) is left out.
    return disruption_items(site.rdm.station_disruptions(crs), here=here, locate=locate if here else None)


def _tv_temperature(lat: float, lon: float) -> dict | None:
    """The last temperature at the big city near a spot (within 40 km), for a !weather request."""
    from .tv import PLACES, _km
    city = min(PLACES, key=lambda p: _km(lat, lon, p["lat"], p["lon"]))
    if _tv_weather is None or _km(lat, lon, city["lat"], city["lon"]) > 40:
        return None
    temp = _tv_weather.get(city["place"])
    return {"place": city["place"], "temp_c": temp["temp_c"]} if temp else None


def _tv_chat_scenes(trains: list, aircraft: list, board, now: datetime, *, specials: list = (), races: list = (),
                    events: list = ()) -> list[dict]:
    """Viewers' requests from the live chat, and while the stream is live, the
    card that says how to make one. A request that finds nothing leaves the
    queue at once, with a note for the screen (``_tv_asks``)."""
    from .tv import scene_link, sun_line
    from .tv_requests import help_scene, missed_note, request_scene
    from .youtube_live import TOURS
    asked = tv_youtube.requests()
    waiting = {r["id"] for r in asked}
    for gone in [k for k in _tv_request_scenes if k not in waiting]:
        del _tv_request_scenes[gone]
    found = []
    for request in asked:
        if request["id"] not in _tv_request_scenes or request["what"] in TOURS:   # a tour's stops stay up to date
            try:
                _tv_request_scenes[request["id"]] = request_scene(
                    request, trains=trains, aircraft=aircraft, board=board,
                    find_place=lambda text: site._place_suggester().suggest(text, limit=5),
                    stations_near=lambda lat, lon: site.rail_planner.stations_near(lat, lon, limit=3),
                    notices=_tv_rail_notices, specials=specials, races=races,
                    rain_near=site.rain_radar.rain_near, warnings=[e for e in events if e.type == "weather"],
                    temperature=_tv_temperature, now=now)
            except Exception:
                _tv_request_scenes[request["id"]] = None
        if made := _tv_request_scenes[request["id"]]:
            tv_youtube.served(request["id"])
            found += made if isinstance(made, list) else [made]       # a tour: its stops, in order
        else:
            tv_youtube.miss(request["id"], missed_note(request))
            del _tv_request_scenes[request["id"]]
    if tv_youtube.live and tv_youtube.chat_on_screen:
        found.append(help_scene())
    for scene in found:
        scene.setdefault("link", scene_link(scene))
        scene.setdefault("sun", sun_line(scene["lat"], scene["lon"], now))
    return found


def _tv_asks() -> list[dict]:
    """The chat's requests for the screen's "From the chat" list: each one
    waiting (its scene's key, so a screen knows when it has shown it), and
    for a minute or so, each that found nothing and why."""
    def said(r: dict) -> str:
        return f"!{r['what']} {r['value']}".strip()
    rows = [{"key": f"request:{r['id']}", "name": r["name"], "ask": said(r)}
            for r in tv_youtube.requests() if _tv_request_scenes.get(r["id"])]
    rows += [{"key": f"missed:{r['id']}", "name": r["name"], "ask": said(r), "note": r["note"]} for r in tv_youtube.missed()]
    return rows


def _tv_breaking_now(trains: list, aircraft: list, now: datetime, clock: float) -> list[dict]:
    """Breaking news found in the live data: a go-around, a busy airport gone
    quiet, punctuality falling across Britain, a train two hours late. Each
    detector on its own: one that fails leaves the others, and the feed, be."""
    global _tv_go_arounds
    from .tv import NEWS, scene_link, sun_line
    from .tv_breaking import GoArounds, punctuality_drop, quiet_airports, very_late_train
    if _tv_go_arounds is None:
        _tv_go_arounds = GoArounds()
    found = []
    for detect in (lambda: (_tv_go_arounds.observe(aircraft, clock), _tv_go_arounds.scenes(aircraft, now))[1],
                   lambda: quiet_airports(_tv_airports.seen, _tv_airports.begun, clock, now),
                   lambda: [punctuality_drop(_tv_history.recent(now, hours=2), now)],
                   lambda: [very_late_train(trains, now)]):
        try:
            found += [s for s in detect() if s]
        except Exception:
            continue
    for scene in found:
        scene["news"] = scene["score"] >= NEWS
        scene.setdefault("link", scene_link(scene))
        scene.setdefault("sun", sun_line(scene["lat"], scene["lon"], now))
    return found


def _tv_warm(wait: float = 120, every: float = 5) -> None:
    """At start-up: a quick snapshot first, then the full one, before any
    screen asks. After a deploy the first full build took over a minute and a
    half (cold databases), and the screens waited on it. It waits (up to two
    minutes) for the live feeds' first trains, so the first picture is not an
    empty country."""
    waited = 0.0
    while waited < wait and len(site.state.all(max_age_minutes=20, include_vessels=False)) < TV_WARM_VEHICLES:
        time.sleep(every)
        waited += every
    try:
        if not _tv_cache[1]:
            _tv_refresh(quick=True)
        _tv_refresh()
    except Exception:
        pass


def _tv_freight_path(budget: list[int]):
    """A freight train's timetabled way, for how far along it is: each
    timetable looked up once, a few per build, never holding the build up."""
    def path_of(train) -> list:
        sid = getattr(train, "schedule_id", None)
        if not sid:
            return []
        if sid not in _tv_freight_paths:
            if budget[0] <= 0:
                return []
            budget[0] -= 1
            if len(_tv_freight_paths) > 4000:
                _tv_freight_paths.clear()
            try:
                _tv_freight_paths[sid] = site.schedules.timing_point_path(sid)
            except Exception:
                _tv_freight_paths[sid] = []
        return _tv_freight_paths[sid]
    return path_of


def _tv_scene_weather(scene: dict) -> None:
    """The weather where the map is, for the screen's header: the nearest big
    city's temperature (within 40 km) and, from the radar, rain there now."""
    from .tv import PLACES, _km
    city = min(PLACES, key=lambda p: _km(scene["lat"], scene["lon"], p["lat"], p["lon"]))
    if _km(scene["lat"], scene["lon"], city["lat"], city["lon"]) > 40 or not (temp := _tv_weather.get(city["place"])):
        return
    scene["temp"] = f"{city['place']} {temp['temp_c']}°C"
    rain = None
    try:
        near = site.rain_radar.rain_near(city["lat"], city["lon"], km=5)
    except Exception:
        near = None
    if near and near.get("share", 0) >= 0.3:
        mm = near.get("max_mm_h") or 0
        rain = "Heavy rain" if mm >= 10 else "Rain" if mm >= 2.5 else "Light rain" if mm >= 0.5 else None
    scene["weather"] = {"place": city["place"], "temp_c": temp["temp_c"], **({"rain": rain} if rain else {})}


def _tv_build(quick: bool = False) -> dict:
    global _tv_history, _tv_airports, _tv_weather, _tv_watch, _tv_counters
    from zoneinfo import ZoneInfo

    from .city_weather import CityWeather
    from .tv import (PLACES, AirportTraffic, DayHistory, delays_widget, headlines, is_night, news, operator_bars,
                     operator_share, scenes, sky_news, sky_widget, stations_widget, weather_widget)
    from .tv_breaking import BreakingWatch
    from .tv_counters import DayCounters
    from .tv_freight import freight_widget
    if _tv_history is None:
        _tv_history = DayHistory(site.DATA_DIR / "tv-history.json")
    if _tv_counters is None:
        _tv_counters = DayCounters(site.DATA_DIR / "tv-counters.json")
    if _tv_weather is None:
        _tv_weather = CityWeather(PLACES)
    timings: dict[str, int] = {}
    mark = [time.perf_counter()]

    def took(part: str) -> None:                 # how long each part of the build took, for /api/tv's "timings_ms"
        at = time.perf_counter()
        timings[part] = round((at - mark[0]) * 1000)
        mark[0] = at
    now = datetime.now(ZoneInfo("Europe/London"))
    if _tv_airports is None:                     # landings today carry on through a restart
        _tv_airports = AirportTraffic(landed=_tv_history.landed_today(now), day=now.date())
    rail = site._rail_now()
    took("rail")
    sky = site._sky_now()
    took("sky")
    vehicles = site.state.all(max_age_minutes=20, include_vessels=False)
    aircraft = [v for v in vehicles if v.type in {"aircraft", "sar"}
                and (v.last_updated is None or (datetime.now(timezone.utc) - v.last_updated).total_seconds() < 180)]

    board = _tv_board_lookups()
    board.start()
    events = site.state.all_events()
    took("vehicles")
    trains = site._live_trains()
    took("trains")
    try:
        specials = [] if quick else site._specials_today()
    except Exception:
        specials = []
    took("specials")
    try:
        facts = [] if quick else site._did_you_know()
    except Exception:
        facts = []
    took("facts")
    status_rows = site._operator_rows()
    operators = operator_bars(status_rows)
    _tv_counters.observe(now, trains)
    took("operators")
    try:                                          # London's TfL cameras, for the traffic scenes
        cameras = site.traffic_cameras.every()
    except Exception:
        cameras = []
    took("cameras")
    boards = [] if quick else _tv_boards(board, now)
    took("boards")
    found = scenes(trains=trains, aircraft=aircraft, buses=[v for v in vehicles if v.type == "bus"],
                   events=events, rail=rail, sky=sky, rain_near=site.rain_radar.rain_near, board=None if quick else board, now=now,
                   specials=specials, facts=_with_stations([f for f in facts if f.get("lede")]), operators=operators,
                   airports=_tv_airports.widget(now), cameras=cameras, camera_look=site.tv_camera_looks,
                   races=_tv_races.scenes(datetime.now(timezone.utc)) if _tv_races is not None else [], boards=boards)
    took("scenes")
    found += _tv_chat_scenes(trains, aircraft, board, now, specials=specials, events=events,
                             races=_tv_races.scenes(datetime.now(timezone.utc)) if _tv_races is not None else [])
    took("requests")
    for scene in found:                          # the weather where the map is, when a station near it reports
        _tv_scene_weather(scene)
    if not quick:
        _tv_journeys(found, aircraft)
    took("journeys")
    if not quick and _tv_history_ready(rail.get("running") or 0, time.monotonic() - _tv_started):
        # Not a start-up build: 22 trains at 100% on time, before the feeds filled, sat in the day's graph.
        _tv_history.add(now, rail.get("percent_on_time"), rail.get("running") or 0, sky.get("up") or 0, landed=_tv_airports.landed)
    if len(_tv_history.today(now)) < 6:                     # a graph needs half an hour of the day first
        found = [s for s in found if s["key"] != "data:today"]
    clock = time.monotonic()
    _tv_airports.observe(aircraft, now, clock)
    found += _tv_breaking_now(trains, aircraft, now, clock)
    if _tv_watch is None:
        _tv_watch = BreakingWatch()
    found = _tv_watch.scenes(found, clock)                  # nothing breaking goes out until seen twice
    if tv_announcer is not None and not quick:              # what's worth a line in the live chat
        tv_announcer.offer(found)
    widgets = {"punctuality": {"now": rail.get("percent_on_time"), "history": _tv_history.recent(now),
                               "today": _tv_history.today(now)},
               "operators": operators, "sky": sky_widget(sky, _tv_national(aircraft, now)),
               "weather": weather_widget(events, site.rain_radar.rain_near,
                                         _tv_weather.get if _tv_weather is not None else None),
               "delays": delays_widget(trains, limit=5), "stations": stations_widget(trains, limit=8),
               "airports": _tv_airports.widget(now), "share": operator_share(status_rows),
               "freight": freight_widget(trains, _tv_freight_path([TV_FREIGHT_LOOKUPS])),
               "counters": _tv_counters.widget(now)}
    took("widgets")
    return {"at": now.isoformat(timespec="seconds"), "night": is_night(now), "scenes": found, "timings_ms": timings,
            "widgets": widgets, "asks": _tv_asks(),
            "headlines": headlines(rail, sky, site._now("uk")),
            "news": _tv_watch.news(news(rail, sky, site._now("uk"), _tv_rail_news())
                                   + sky_news(sky, None if quick else _tv_longest(aircraft),
                                              live=tv_youtube.live and tv_youtube.chat_on_screen), clock),
            "national": {"trains": rail.get("running") or 0, "on_time": rail.get("percent_on_time"),
                         "aircraft": sky.get("up") or 0, "military": sky.get("military") or 0}}


_tv_route_pool = None
_tv_route_asked: dict[str, float] = {}


def _tv_route(item) -> dict | None:
    """A plane's route for the TV card, from what the route lookup has lately
    found. One not looked up yet is fetched in the background for the next
    build: the TV's feed never waits on the route services."""
    global _tv_route_pool

    from .flight_routes import airline_callsign
    known, route = site.flight_route_lookup.peek(item.name, item)
    if known:
        return route
    code, clock = airline_callsign(item.name), time.monotonic()
    if code is None or clock - _tv_route_asked.get(code, -1e9) < 60:
        return None
    if len(_tv_route_asked) > 2000:
        _tv_route_asked.clear()
    _tv_route_asked[code] = clock
    if _tv_route_pool is None:
        _tv_route_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tv-routes")
    lat, lon = item.lat, item.lon

    def look() -> None:
        try:
            site.flight_route_lookup.lookup(code, lat, lon, item)
        except Exception:
            pass
    _tv_route_pool.submit(look)
    return None


def _tv_journeys(found: list, aircraft: list) -> None:
    """A plane's card says how far along its journey it is: from, to, miles
    flown and to go (in place of the card's own From / To line)."""
    from .tv_journey import journey
    from .tv_trails import trails
    by_id = {a.id: a for a in aircraft if a.type == "aircraft" and str(a.cool_category or "").lower() != "rescue"}
    for scene in found:
        item = by_id.get(scene.get("follow")) if scene.get("kind") == "planes" else None
        if item is None or not item.name or scene.get("chart"):
            continue
        try:
            found_journey = journey(item.lat, item.lon, _tv_route(item), item.name, trails.heights(item.id),
                                    track=track_of(item), rate=getattr(item, "vertical_rate_fpm", None))
        except Exception:
            found_journey = None
        if found_journey:
            speed = getattr(item, "speed", None)
            found_journey["speed_kt"] = round(speed) if isinstance(speed, (int, float)) else None   # for "lands about"
            scene["journey"], scene["chart"] = found_journey, "journey"
            scene["list"] = [r for r in scene.get("list") or []
                             if not (str(r.get("main", "")).startswith("From ") or str(r.get("sub", "")).startswith("To "))]


def _tv_national(aircraft: list, now: datetime) -> dict:
    """The "In the sky" panel's numbers: the next touchdown, landings today, people on board."""
    from .tv_national import next_touchdown, people_on_board
    out = {"landed": _tv_airports.landed if _tv_airports is not None else 0}
    for key, work in (("next", lambda: next_touchdown(aircraft, now)), ("people", lambda: people_on_board(aircraft))):
        try:
            out[key] = work()
        except Exception:
            out[key] = None
    return out


LONG_HAUL_MILES = 1500


def _tv_longest(aircraft: list) -> dict | None:
    """The longest flight over Britain right now, of those whose routes are
    known: the highest few airliners (long-haul cruise) are looked up in the
    background, so there is usually one to tell."""
    from .tv_journey import journey
    try:
        airliners = [a for a in aircraft if a.type == "aircraft" and a.name and str(a.cool_category or "").lower() != "rescue"]
        for a in sorted((a for a in airliners if isinstance(a.altitude_ft, (int, float))), key=lambda a: -a.altitude_ft)[:6]:
            _tv_route(a)
        best = None
        for a in airliners:
            known, route = site.flight_route_lookup.peek(a.name, a)
            found = journey(a.lat, a.lon, route, a.name, track=track_of(a), rate=a.vertical_rate_fpm) if known and route else None
            if found and found["flown_mi"] + found["to_go_mi"] >= LONG_HAUL_MILES and (
                    best is None or found["flown_mi"] + found["to_go_mi"] > best["flown_mi"] + best["to_go_mi"]):
                best = found
        return best
    except Exception:
        return None


_tv_positions: dict[tuple, tuple[float, list]] = {}
_tv_rail_news_cache: tuple[float, list] = (-1e9, [])


def _tv_rail_news() -> list[dict]:
    """National Rail's incident notices for the TV's news bar, every two minutes."""
    global _tv_rail_news_cache
    at, items = _tv_rail_news_cache
    if time.monotonic() - at < 120:
        return items
    items = []
    if site.rdm.status().get("disruptions"):
        try:
            from .rail_incidents import describe
            from .tv import rail_news
            items = rail_news(site.rdm.service_indicators(), lambda ident: describe(site.rdm.incident(ident)))
        except Exception:
            items = []
    _tv_rail_news_cache = (time.monotonic(), items)
    return items


@router.get("/api/tv/photo/{activity_id:path}")
def tv_photo(request: Request, activity_id: str):
    """An openly licensed Commons photo of this aircraft, or of its type, with
    its credit. Not Planespotters: those may only be shown as linked thumbnails."""
    site._enforce_public_budget(request, site.lookup_request_budget)
    item = site.state.get(activity_id)
    if item is None or item.type not in {"aircraft", "sar"}:
        return {"ok": False}
    try:
        found = site.media_lookup.lookup(item)
    except Exception:
        return {"ok": False}
    if not found.get("ok") or not str(found.get("thumbnail_url") or "").startswith("https://"):
        return {"ok": False}
    if wrong_livery(item, found):
        return {"ok": False}
    who = re.sub(r"\s+", " ", str(found.get("artist") or "")).strip()[:60]
    return {"ok": True, "url": found["thumbnail_url"], "type_photo": found.get("match_kind") == "type_reference",
            "credit": " · ".join(x for x in (f"Photo: {who}" if who else "Photo", found.get("license"), "Wikimedia Commons") if x)}


@router.get("/api/tv/place-photo/{key}")
def tv_place_photo(request: Request, key: str):
    """An openly licensed Commons photo of the landmark a 'Did you know?' card is about."""
    site._enforce_public_budget(request, site.lookup_request_budget)
    from .tv_facts import PHOTOS
    if key not in PHOTOS:
        return {"ok": False}
    try:
        found = site.media_lookup.place(*PHOTOS[key])
    except Exception as exc:
        return {"ok": False, "reason": f"error: {type(exc).__name__}"}
    if not found.get("ok") or not str(found.get("thumbnail_url") or "").startswith("https://"):
        return {"ok": False, "reason": found.get("reason") or "no_photo"}   # says why, so it can be checked
    who = re.sub(r"\s+", " ", str(found.get("artist") or "")).strip()[:60]
    return {"ok": True, "url": found["thumbnail_url"],
            "credit": " · ".join(x for x in (f"Photo: {who}" if who else "Photo", found.get("license"), "Wikimedia Commons") if x)}


@router.get("/api/tv/positions")
@_in_tv_lane
def tv_positions(request: Request, w: float, s: float, e: float, n: float, kinds: str = "ta", trails: int = 0,
                 landing: str = ""):
    """Trains, aircraft or buses in the TV map's view, rounded so viewers share a copy.

    ``trails=1`` adds where each train and plane has been in the last few
    minutes, as a last element of its row (a flat [lat, lon, ...] list,
    oldest first), for the TV's light trails. Only for a view smaller than a
    region: the whole country's trails would be a large answer nobody can see.

    On the map-tile budget, not the lookup one: a screen asks every few
    seconds, the answer is cached, and a refusal leaves the stream's map bare."""
    site._enforce_public_budget(request, site.tile_request_budget)
    from .tv import positions
    kinds = "".join(sorted(set(kinds) & {"t", "a", "b"})) or "ta"
    box = (math.floor(w * 2) / 2, math.floor(s * 2) / 2, math.ceil(e * 2) / 2, math.ceil(n * 2) / 2)
    if not (-12 <= box[0] < box[2] <= 6 and 48 <= box[1] < box[3] <= 62):
        raise HTTPException(status_code=400, detail="Outside the UK")
    trails = 1 if trails and (box[2] - box[0]) * (box[3] - box[1]) <= 60 else 0
    key = (*box, kinds, trails)
    hit = _tv_positions.get(key)
    if hit is None or time.monotonic() - hit[0] > 8:
        # A buses-only view of the country shows every bus, not the newest 4,000.
        items = site.state.all(max_age_minutes=20, bbox=box, include_trains="t" in kinds, include_buses="b" in kinds,
                          include_vessels=False, bus_limit=12000 if kinds == "b" else 4000)
        # Planes are carried on from their last report to where they are now
        # (tv.plane_now), so a region read a few minutes ago keeps its sky.
        if trails:
            from .tv_trails import trails as book
            hit = (time.monotonic(), positions(items, box, kinds, trails=book))
        else:
            hit = (time.monotonic(), positions(items, box, kinds))
        _memory.bound_cache(_tv_positions, 40, 60, time.monotonic())
        _tv_positions[key] = hit
    return {"box": box, "rows": hit[1], **({"story": _tv_landing_now(landing)} if landing else {})}


_tv_landings_now: dict[str, tuple[float, dict | None]] = {}


def _tv_landing_now(place: str) -> dict | None:
    """The landing queue at one airport as it is now, for the screen showing it.

    The story comes with the last build of the TV's tour, up to two minutes
    old: Heathrow's queue has moved on by then, and a plane that joined it
    since was on the map but not in the list or the side view."""
    from .tv_landings import AIRPORTS, WITHIN_KM, landing_scenes
    airport = next((a for a in AIRPORTS if a["place"] == place), None)
    if airport is None:
        return None
    hit = _tv_landings_now.get(place)
    if hit is None or time.monotonic() - hit[0] > 5:
        near = site.state.all(max_age_minutes=3, include_trains=False, include_buses=False, include_vessels=False,
                         bbox=box_around(airport["lat"], airport["lon"], WITHIN_KM + 6))
        planes = [v for v in near if v.type in {"aircraft", "sar"}]
        story = next((s for s in landing_scenes(planes, datetime.now(timezone.utc), least=1) if s["place"] == place), None)
        hit = _tv_landings_now[place] = (time.monotonic(), story)
    return hit[1]
