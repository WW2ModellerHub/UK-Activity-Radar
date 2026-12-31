"""Viewers steering the TV from the live chat: the commands with nothing to
type after them (!steam, !rare, !weather, !race), a queue that frees its places
once a request is on screen, and the screen's "From the chat" list."""
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import tv_server
from app.tv_requests import help_scene, missed_note, request_scene
from app.youtube_live import MISSED_SHOWN, SHOWN, YouTubeLive, command
from tests.test_tv import _vehicle
from tests.test_tv_live_extras import Clock, FakeYouTube, _message

LONDON = ZoneInfo("Europe/London")
NOW = datetime(2026, 12, 15, 14, 0, tzinfo=LONDON)
LEEDS = [{"name": "Leeds", "kind": "town", "lat": 53.8, "lon": -1.55}]


def _train(**kw):
    base = dict(id="t1", headcode="1A01", lat=53.52, lon=-1.13, delay_minutes=2, operator="LNER",
                origin="LEEDS", destination="KINGS CROSS", next_location="DONCASTER")
    return _vehicle(**(base | kw))


def _args(**kw):
    base = dict(trains=[], aircraft=[], board=lambda crs: None, now=NOW,
                find_place=lambda text: LEEDS if text.lower() == "leeds" else [])
    return base | kw


def _ask(what, value="", i="m1", name="Ava"):
    return {"id": i, "name": name, "what": what, "value": value}


def test_the_new_commands_need_nothing_after_them_and_weather_and_race_can_name_a_place():
    assert command("!steam") == ("steam", "") and command("!STEAM please") == ("steam", "")
    assert command("!rare") == ("rare", "") and command("!rain") == ("weather", "")
    assert command("!weather") == ("weather", "") and command("!weather Leeds!") == ("weather", "Leeds")
    assert command("!race") == ("race", "") and command("!race York") == ("race", "York")
    # The ones that name something still need it.
    assert command("!show") is None and command("!board") is None and command("!plane") is None


def test_a_shown_request_gives_up_its_place_and_one_that_finds_nothing_leaves_at_once():
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    yt.step()                                                        # the backlog: history, not requests
    fake.pages.append([_message(1, "!show Leeds", name="Ava"), _message(2, "!plane XYZ999", name="Raj"),
                       _message(3, "!steam", name="Mo")])
    clock.t = 1080
    yt.step()
    assert [(r["what"], r["value"]) for r in yt.requests()] == [("show", "Leeds"), ("plane", "XYZ999"), ("steam", "")]
    # The screen has scenes for Leeds and steam; nothing is flying as XYZ999.
    yt.served("m1")
    yt.served("m3")
    yt.miss("m2", "XYZ999 isn't flying over Britain right now")
    assert [r["id"] for r in yt.requests()] == ["m1", "m3"]
    assert yt.missed() == [{"id": "m2", "name": "Raj", "what": "plane", "value": "XYZ999",
                            "note": "XYZ999 isn't flying over Britain right now"}]
    # Its place is free at once: the next viewer is taken (the queue was full before).
    fake.pages.append([_message(4, "!rare", name="Lu")])
    clock.t = 1160
    yt.step()
    assert [r["id"] for r in yt.requests()] == ["m1", "m3", "m4"]
    clock.t = 1080 + MISSED_SHOWN + 1                                # the "sorry" note has had its minute
    assert yt.missed() == [] and [r["id"] for r in yt.requests()] == ["m1", "m3", "m4"]
    clock.t = 1080 + SHOWN + 1                                       # every screen has shown the served ones
    assert [r["id"] for r in yt.requests()] == ["m4"]
    yt.served("nobody")                                              # an unknown id changes nothing
    yt.miss("nobody", "x")
    assert [r["id"] for r in yt.requests()] == ["m4"] and yt.missed() == []


def test_steam_follows_a_steam_train_or_says_what_is_booked_later():
    steam = _train(id="s1", headcode="1Z67", cool_subtype="steam", cool_score=90, origin="CARNFORTH", destination="YORK")
    scene = request_scene(_ask("steam"), **_args(trains=[_train(), steam]))
    assert scene["follow"] == "s1" and scene["kicker"] == "You asked · Steam" and scene["asked_by"] == "Ava"
    assert scene["key"] == "request:m1" and scene["request"]
    booked = [{"uid": "C12345", "headcode": "1Z86", "operator": "West Coast Railways", "kind": "railtour", "departs": "16:10",
               "arrives": "21:40", "origin": "Carnforth", "destination": "York",
               "calls": [{"name": "Carnforth", "lat": 54.13, "lon": -2.77}]}]
    later = request_scene(_ask("steam"), **_args(trains=[_train()], specials=booked))
    assert later["kicker"] == "You asked · No steam moving now · Specials today"
    assert request_scene(_ask("steam"), **_args(trains=[_train()])) is None


def test_rare_picks_the_rarest_thing_moving():
    test_train = _train(id="q1", headcode="1Q15", origin="DERBY RTC", destination="HEATON")
    steam = _train(id="s1", headcode="1Z67", cool_subtype="steam", cool_score=90, origin="CARNFORTH", destination="YORK")
    jet = _vehicle(id="a1", type="aircraft", name="RRR123", lat=53.0, lon=-1.0, altitude_ft=20000, speed=400,
                   aircraft_model="Boeing C-17 Globemaster III", cool_subtype="military-transport", cool_score=10)
    assert request_scene(_ask("rare"), **_args(trains=[test_train, steam], aircraft=[jet]))["follow"] == "s1"
    only_test = request_scene(_ask("rare"), **_args(trains=[test_train], aircraft=[jet]))
    assert only_test["follow"] == "q1" and only_test["kicker"] == "You asked · Rare · Test train"
    assert request_scene(_ask("rare"), **_args(aircraft=[jet]))["follow"] == "a1"
    assert request_scene(_ask("rare"), **_args(trains=[_train()])) is None


def test_weather_at_a_place_and_across_britain():
    wind = SimpleNamespace(id="w1", type="weather", severity="Amber", name="Amber • Wind", lat=53.9, lon=-1.6,
                           subtitle="Strong winds may bring disruption to travel")
    far = SimpleNamespace(id="w2", type="weather", severity="Yellow", name="Yellow • Snow", lat=57.5, lon=-4.2, subtitle="Snow")

    def rain_near(lat, lon, km):
        return {"max_mm_h": 3.2, "share": 0.4} if abs(lat - 53.8) < 0.1 else {"max_mm_h": 0.0, "share": 0.0}
    args = _args(rain_near=rain_near, warnings=[wind, far], temperature=lambda lat, lon: {"place": "Leeds", "temp_c": 6})
    leeds = request_scene(_ask("weather", "Leeds"), **args)
    assert leeds["kicker"] == "You asked · Weather in Leeds" and leeds["rain"] and leeds["kind"] == "rain"
    assert leeds["why"] == "Rain around Leeds: up to 3.2 mm an hour, 6°C"
    assert [s["value"] for s in leeds["stats"]] == ["6°C", "3.2 mm/h", "40%"]
    assert [r["main"] for r in leeds["list"]] == ["Amber warning: wind"]          # the snow in the Highlands is not Leeds's
    britain = request_scene(_ask("weather"), **args)
    assert britain["kicker"] == "You asked · Weather across Britain" and britain["why"].startswith("Raining in 1 of ")
    assert [r["main"] for r in britain["list"]][:3] == ["Amber warning: wind", "Yellow warning: snow", "Leeds"]
    dry = request_scene(_ask("weather", "Leeds"), **_args(rain_near=lambda lat, lon, km: {"max_mm_h": 0.0, "share": 0.0}))
    assert dry["why"] == "Dry over Leeds right now" and [s["label"] for s in dry["stats"]] == ["heaviest rain within 20 km", "of the area wet", "sunset"]
    assert request_scene(_ask("weather", "Paris"), **args) is None


def test_race_from_the_place_named_or_the_one_on_now():
    def race(a, b, lat, lon):
        return {"key": f"race:{a}-{b}", "kind": "race", "place": a, "lat": lat, "lon": lon, "zoom": 9.0,
                "anchor": {"place": b}, "kicker": "Train vs car", "why": f"Leave {a} now for {b}", "stats": [], "list": [],
                "list_title": "", "score": 42}
    races = [race("Manchester Piccadilly", "Liverpool Lime Street", 53.48, -2.23), race("Leeds", "York", 53.79, -1.55)]
    assert request_scene(_ask("race", "York"), **_args(races=races))["key"] == "request:m1"
    assert request_scene(_ask("race", "York"), **_args(races=races))["why"] == "Leave Leeds now for York"   # to York counts too
    assert request_scene(_ask("race", "leeds"), **_args(races=races))["kicker"] == "You asked · Train vs car"
    assert request_scene(_ask("race"), **_args(races=races))["why"].startswith("Leave Manchester")
    assert request_scene(_ask("race", "Cardiff"), **_args(races=races)) is None
    assert request_scene(_ask("race"), **_args()) is None


def test_every_request_that_finds_nothing_has_something_kind_to_say():
    for what, value in (("show", "Paris"), ("train", "1q15"), ("board", "Leeds"), ("plane", "baw117"), ("delay", "Paris"),
                        ("steam", ""), ("rare", ""), ("weather", "Paris"), ("race", ""), ("race", "Cardiff")):
        note = missed_note({"what": what, "value": value})
        assert note and "{" not in note and len(note) <= 60, (what, note)
    assert missed_note({"what": "plane", "value": "baw117"}) == "BAW117 isn't flying over Britain right now"
    card = help_scene()
    assert any(r["main"].startswith("!steam") for r in card["list"]) and len(card["list"]) <= 7


class Live:
    live, chat_on_screen = True, True

    def __init__(self, asked):
        self.asked, self.served_ids, self.misses = asked, [], []

    def requests(self):
        missed = {m[0] for m in self.misses}
        return [r for r in self.asked if r["id"] not in missed]

    def served(self, request_id):
        self.served_ids.append(request_id)

    def miss(self, request_id, note):
        self.misses.append((request_id, note))

    def missed(self):
        return [{**next(r for r in self.asked if r["id"] == i), "note": note} for i, note in self.misses]


def test_the_feed_marks_requests_served_drops_the_ones_that_find_nothing_and_lists_both(monkeypatch):
    live = Live([_ask("train", "1A01", "m1", "Ava"), _ask("plane", "XYZ999", "m2", "Raj")])
    monkeypatch.setattr(tv_server, "tv_youtube", live)
    monkeypatch.setattr(tv_server, "_tv_request_scenes", {})
    found = tv_server._tv_chat_scenes([_train()], [], lambda crs: None, NOW)
    assert [s["key"] for s in found] == ["request:m1", "chat:help"]
    assert live.served_ids == ["m1"] and live.misses == [("m2", "XYZ999 isn't flying over Britain right now")]
    assert "m2" not in tv_server._tv_request_scenes
    assert tv_server._tv_asks() == [
        {"key": "request:m1", "name": "Ava", "ask": "!train 1A01"},
        {"key": "missed:m2", "name": "Raj", "ask": "!plane XYZ999", "note": "XYZ999 isn't flying over Britain right now"}]
    # A bare command reads as typed.
    live.asked.append(_ask("steam", "", "m3", "Mo"))
    tv_server._tv_request_scenes["m3"] = {"key": "request:m3"}
    assert tv_server._tv_asks()[1] == {"key": "request:m3", "name": "Mo", "ask": "!steam"}
