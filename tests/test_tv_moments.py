"""The TV's breaking moments, QR links and train-vs-car races."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import tv_server
from app.tv_race import PAIRS, RaceBoard, race, race_scene, via_text
from tests.test_seo_pages import _client
from tests.test_tv import LEEDS, _build, _late_trains_at, _vehicle

NOW = datetime(2026, 12, 12, 18, 5, tzinfo=timezone.utc)


# --- breaking moments --------------------------------------------------------

def test_rare_things_are_breaking_and_everyday_ones_are_not():
    jet = _vehicle(id="jet", type="aircraft", lat=53.0, lon=-0.5, cool_subtype="military-tanker", cool_score=70,
                   aircraft_model="Airbus Voyager", name="TARTN51", altitude_ft=24000, speed=420)
    squawk = _vehicle(id="sq", type="aircraft", lat=51.4, lon=-0.3, emergency="7700", aircraft_model="Boeing 737",
                      name="EZY12", altitude_ft=9000, speed=250)
    rare = _vehicle(id="rare", type="aircraft", lat=51.5, lon=-0.2, cool_score=70, aircraft_model="Airbus A380",
                    name="UAE1", altitude_ft=30000, speed=480)
    severe = SimpleNamespace(id="f1", type="flood", severity="1", name="River Severn at Shrewsbury", lat=52.71, lon=-2.75,
                             details={})
    amber = SimpleNamespace(id="w1", type="weather", severity="Amber", name="Amber • Wind", subtitle="Gusts", lat=55.0, lon=-4.0)
    found = {s["key"]: s for s in _build(aircraft=[jet, squawk, rare], events=[severe, amber])}
    assert found["plane:sq"]["breaking"] == "Emergency squawk"
    assert found["plane:sq"]["urgent"]                                # always cuts straight in
    assert "breaking" not in found["plane:jet"]                      # military jets fly most evenings: the tour
    assert found["flood:f1"]["breaking"] == "Severe flood warning"
    assert found["weather:w1"]["breaking"] == "Amber weather warning"
    assert "breaking" not in found["plane:rare"]                     # rare, but not news
    assert not any(s.get("breaking") for k, s in found.items() if k.startswith(("trains:", "data:", "fact:")))


def test_a_yellow_warning_or_a_flood_alert_is_not_breaking():
    alert = SimpleNamespace(id="f3", type="flood", severity="3", name="Upper Severn", lat=52.6, lon=-2.9, details={})
    yellow = SimpleNamespace(id="w2", type="weather", severity="Yellow", name="Yellow • Rain", subtitle="", lat=55.0, lon=-4.0)
    found = _build(events=[alert, yellow])
    assert not any(s.get("breaking") for s in found)


def test_steam_on_the_move_is_breaking():
    steam = _vehicle(id="st", lat=54.0, lon=-2.8, headcode="1Z86", cool_subtype="steam", cool_score=100,
                     origin="Carnforth", destination="Carlisle", delay_minutes=0)
    top = next(s for s in _build(trains=[steam]) if s["kind"] == "special")
    assert top["breaking"] == "Steam train on the move" and top["link"] == "/live/st"


# --- QR links ----------------------------------------------------------------

def test_every_scene_links_to_the_same_thing_live_on_the_site():
    jet = _vehicle(id="aircraft:43c6f1", type="aircraft", lat=53.0, lon=-0.5, cool_subtype="military-tanker", cool_score=70,
                   aircraft_model="Airbus Voyager", name="TARTN51", altitude_ft=24000, speed=420)
    found = _build(aircraft=[jet], trains=_late_trains_at(LEEDS, 6))
    links = {s["key"]: s["link"] for s in found}
    assert links["plane:aircraft:43c6f1"] == "/live/aircraft:43c6f1"
    leeds = links["trains:Leeds"]
    assert leeds.startswith("/?lat=53.795&lon=-1.548&zoom=") and leeds.endswith("&layer=train")
    assert all(link.startswith("/") for link in links.values())
    assert all(s["link"] == "/" for s in found if s.get("card"))   # a card about all of Britain: the map


def test_the_qr_code_is_an_svg_for_our_own_site_only(monkeypatch):
    client = _client(monkeypatch)
    ok = client.get("/api/tv/qr.svg", params={"path": "/live/aircraft:43c6f1"})
    assert ok.status_code == 200 and ok.headers["content-type"].startswith("image/svg+xml")
    assert b"viewBox" in ok.content and b"<path" in ok.content
    for bad in ("https://example.com/", "javascript:alert(1)", "/a b", "/" + "x" * 300):
        assert client.get("/api/tv/qr.svg", params={"path": bad}).status_code == 400


# --- train vs car ------------------------------------------------------------

def _train(leaves_in, minutes, delay=0, changes=0, cancelled=False):
    leaves = NOW + timedelta(minutes=leaves_in)
    return {"changes": changes, "legs": [{
        "mode": "train", "departs": leaves.isoformat(), "arrives": (leaves + timedelta(minutes=minutes)).isoformat(),
        "delay_minutes": delay, "operator": "Avanti West Coast", "cancelled": cancelled,
        "path": [[51.53, -0.13], [52.5, -1.9], [53.48, -2.23]]}]}


def _drive(minutes):
    return {"itineraries": [{"duration_seconds": minutes * 60, "distance_meters": 320000, "traffic_delay_seconds": 0,
                             "geometry": [{"lat": 51.53, "lon": -0.13}, {"lat": 53.48, "lon": -2.23}],
                             "instructions": [{"road_numbers": ["M6"], "distance_meters": 200000},
                                              {"road_numbers": ["M1"], "distance_meters": 100000},
                                              {"road_numbers": [], "distance_meters": 20000}]}]}


def test_the_train_wins_when_it_gets_there_first_late_running_and_all():
    result = race(PAIRS[0], lambda a, b: {"journeys": [_train(12, 128, delay=6)]}, lambda *a: _drive(231), NOW)
    scene = race_scene(result, NOW)
    assert scene["kicker"] == "Train vs car" and scene["kind"] == "race"
    assert scene["why"] == "Leave London now for Manchester: Train by 1 hr 25 min"
    # Leaves at 18:17 + 6 late = 18:23; arrives 20:25 + 6 late = 20:31 (UK time is UTC in December).
    assert [s["value"] for s in scene["stats"]] == ["20:31", "21:56", "Train by 1 hr 25 min"]
    assert scene["list"][0]["main"] == "Train: the 18:23 from London" and "running 6 min late" in scene["list"][0]["sub"]
    assert scene["list"][1]["main"] == "Car: leave now, 320 km via M6 and M1"
    assert scene["anchor"]["place"] == "Manchester" and len(scene["lines"]) == 2
    assert scene["link"] == "/?from=London&to=Manchester&mode=train"


def test_the_car_wins_when_the_next_train_is_a_long_wait():
    result = race(PAIRS[5], lambda a, b: {"journeys": [_train(80, 55)]}, lambda *a: _drive(60), NOW)
    assert race_scene(result, NOW)["why"] == "Leave Leeds now for Manchester: Car by 1 hr 15 min"


def test_no_race_at_night_or_without_a_train_that_runs():
    assert race(PAIRS[0], lambda a, b: {"journeys": [_train(300, 128)]}, lambda *a: _drive(231), NOW) is None
    assert race(PAIRS[0], lambda a, b: {"journeys": [_train(10, 128, cancelled=True)]}, lambda *a: _drive(231), NOW) is None
    assert race(PAIRS[0], lambda a, b: {"journeys": []}, lambda *a: _drive(231), NOW) is None
    assert race(PAIRS[0], lambda a, b: {"journeys": [_train(10, 128)]}, lambda *a: {"itineraries": []}, NOW) is None


def test_the_board_plans_one_pair_at_a_time_and_forgets_old_races():
    board = RaceBoard()
    asked = []

    def train_plan(a, b):
        asked.append((a, b))
        return {"journeys": [_train(5, 60)]}
    board.step(train_plan, lambda *a: _drive(90), NOW)
    board.step(train_plan, lambda *a: _drive(90), NOW)
    assert asked == [("EUS", "MAN"), ("KGX", "LDS")]
    assert len(board.scenes(NOW + timedelta(minutes=5))) == 2
    assert board.scenes(NOW + timedelta(minutes=40)) == []           # no longer "right now"


def test_a_car_leaving_now_leaves_when_the_card_is_shown():
    """Planned at 21:21 and shown at 21:47, a Birmingham-Manchester car
    "leaving now" still arrived at 22:55 (21:21 + 1 hr 34): "Car by 38 min"
    when, leaving at 21:47, it was 13."""
    result = race(PAIRS[7], lambda a, b: {"journeys": [_train(45, 88)]}, lambda *a: _drive(94), NOW)
    later = NOW + timedelta(minutes=26)
    scene = race_scene(result, later)
    car_at = (later + timedelta(minutes=94)).strftime("%H:%M")
    assert scene["stats"][1]["value"] == car_at and scene["list"][1]["value"] == car_at
    assert scene["why"] == "Leave Birmingham now for Manchester: Car by 13 min"
    # Once its train has gone, the race waits for the next plan.
    board = RaceBoard()
    board.step(lambda a, b: {"journeys": [_train(5, 60)]}, lambda *a: _drive(90), NOW)
    assert len(board.scenes(NOW + timedelta(minutes=5))) == 1
    assert board.scenes(NOW + timedelta(minutes=7)) == []


def test_via_names_the_main_roads_in_order():
    assert via_text(_drive(1)["itineraries"][0]["instructions"]) == "via M6 and M1"
    assert via_text([{"road_numbers": [], "distance_meters": 500}]) == ""


def test_races_reach_the_screen_with_the_other_scenes():
    result = race(PAIRS[0], lambda a, b: {"journeys": [_train(12, 128)]}, lambda *a: _drive(231), NOW)
    found = _build(races=[race_scene(result, NOW)])
    assert any(s["kind"] == "race" for s in found)



def test_a_screen_never_waits_on_a_rebuild(monkeypatch):
    import threading
    import time
    client = _client(monkeypatch)
    started, release = threading.Event(), threading.Event()
    builds = []

    def slow_build(quick=False):
        builds.append(1)
        started.set()
        release.wait(5)
        return {"scenes": [{"key": "new"}]}
    monkeypatch.setattr(tv_server, "_tv_build", slow_build)
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic() - 60, {"scenes": [{"key": "old"}]}))
    begun = time.monotonic()
    first = client.get("/api/tv").json()
    assert first["scenes"][0]["key"] == "old" and time.monotonic() - begun < 2   # answered from the last snapshot
    assert started.wait(2)
    client.get("/api/tv")                                                       # a second screen starts no second build
    release.set()
    for _ in range(50):
        if tv_server._tv_cache[1]["scenes"][0]["key"] == "new":
            break
        time.sleep(0.05)
    assert client.get("/api/tv").json()["scenes"][0]["key"] == "new" and len(builds) == 1


def test_a_failed_rebuild_keeps_the_last_picture(monkeypatch):
    import time
    monkeypatch.setattr(tv_server, "_tv_build", lambda quick=False: 1 / 0)
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic() - 60, {"scenes": [{"key": "old"}]}))
    tv_server._tv_refresh()
    assert tv_server._tv_cache[1]["scenes"][0]["key"] == "old"


def test_a_road_card_without_a_delay_says_what_else_is_near():
    from app.tv_traffic import _incident_scene
    event = SimpleNamespace(id="r1", type="road", road="M1", lat=52.0, lon=-0.4, direction="southbound", source="National Highways",
                            details={}, reason=None)
    other = SimpleNamespace(id="r2", type="road", road="A5", lat=52.05, lon=-0.45, direction=None, source="National Highways",
                            details={}, reason=None)
    plain = {"what": "Lane closure", "where": "M1 southbound within J11", "when": "Until 20:04", "why": None, "note": None,
             "title": "Lane closure · M1", "level": "major", "rank": 2}
    scene = _incident_scene(event, plain, [(event, plain), (other, dict(plain, title="Lane closure · A5"))], [])
    assert scene["stats"][1] == {"value": "1", "label": "more problems within 25 km", "tone": ""}
    assert scene["zoom"] < 12 and not any(r["main"] == "laneClosures" for r in scene["list"])


def test_a_road_closure_draws_the_closed_stretch_and_says_more():
    from app.tv_traffic import _incident_scene
    line = [[52.0, -0.40], [52.01, -0.41], [52.02, -0.42]]
    event = SimpleNamespace(id="r1", type="road", road="M1", lat=52.01, lon=-0.41, direction="southbound", source="National Highways",
                            details={"line": line, "management": "Lane closures", "lanes_closed": 2}, reason=None)
    plain = {"what": "Lane closure", "where": "M1 southbound", "when": "Until 20:04", "why": "Roadworks", "note": None,
             "impact": "2 lanes closed", "title": "Lane closure · M1", "level": "severe", "rank": 2}
    scene = _incident_scene(event, plain, [(event, plain)], [])
    assert scene["lines"][0]["points"] == line
    mains = [r["main"] for r in scene["list"]]
    assert mains[:3] == ["2 lanes closed", "Lane closures", "Roadworks"]
    assert scene["list"][1]["value"].endswith("km")
    event.details = {"line": [[0, 0], ["x", 1]]}                 # junk geometry draws nothing
    assert _incident_scene(event, plain, [(event, plain)], [])["lines"] == []


def test_a_city_s_road_problems_are_highlighted_stretches_not_circles():
    from app.tv_traffic import _city_scene
    line = [[51.50, -0.12], [51.53, -0.13]]
    plain = {"what": "Road closed", "where": "A4", "when": "Now", "why": None, "note": None, "title": "Road closed · A4",
             "level": "severe", "rank": 3}
    with_line = SimpleNamespace(id="a", type="road", road="A4", lat=51.505, lon=-0.125, details={"line": line}, reason=None)
    without = SimpleNamespace(id="b", type="road", road="A3", lat=51.49, lon=-0.14, details={}, reason=None)
    city = {"place": "London", "lat": 51.5, "lon": -0.12, "zoom": 11}
    scene = _city_scene(city, [(with_line, plain), (without, dict(plain, title="Road closed · A3"))], datetime(2026, 12, 14, 12, 0))
    assert scene["lines"] == [{"points": line, "colour": "#d7372f", "label": "A4"}]        # tagged with its road on the map
    assert [(m["lat"], m["lon"]) for m in scene["marks"]] == [(51.49, -0.14)]       # a circle only where there is no stretch


def test_a_short_stretch_is_a_circle_and_only_the_card_s_own_road_is_framed():
    from app.tv_traffic import _incident_scene
    plain = {"what": "Lane closure", "where": "M1 northbound between J8 and J9", "when": "Until 22:00", "why": None, "note": None,
             "title": "Lane closure · M1", "level": "moderate", "rank": 2, "impact": None}
    m1 = SimpleNamespace(id="m1", type="road", road="M1", lat=51.77, lon=-0.43, source="National Highways", direction=None,
                         details={"line": [[51.76, -0.43], [51.80, -0.44]]}, reason=None)
    a1 = SimpleNamespace(id="a1", type="road", road="A1(M)", lat=51.91, lon=-0.21, source="National Highways", direction=None,
                         details={"line": [[51.910, -0.210], [51.913, -0.214]]}, reason=None)    # under half a kilometre
    scene = _incident_scene(m1, plain, [(m1, plain), (a1, dict(plain, title="Lane closure · A1(M)"))], [])
    assert [(l["label"], l.get("own")) for l in scene["lines"]] == [("M1", True)]       # the A1(M) squiggle is not drawn
    assert [(m["label"], m["lat"]) for m in scene["marks"]] == [("", 51.77), ("A1(M)", 51.91)]
    short = _incident_scene(a1, plain, [(a1, plain)], [])
    assert short["lines"] == [] and short["marks"][0]["label"] == "A1(M)"            # its own circle, tagged
    assert short["stats"][1]["value"] == "0.4 km"                                      # still says how much road
