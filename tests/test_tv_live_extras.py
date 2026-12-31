"""The TV screen before launch: landings at Heathrow, night mode and YouTube Live."""
from dataclasses import replace
from types import SimpleNamespace
from datetime import datetime
from zoneinfo import ZoneInfo

from app import main, tv_server
from app.tv import is_night
from app.tv_landings import AIRPORTS, arrivals, landing_scene
from app.youtube_live import YouTubeLive, clean
from tests.test_seo_pages import _client
from tests.test_tv import _build, _vehicle

LONDON = ZoneInfo("Europe/London")
NOW = datetime(2026, 12, 13, 14, 0, tzinfo=LONDON)
HEATHROW = AIRPORTS[0]


def _plane(i, **kw):
    base = dict(id=f"a{i}", type="aircraft", name=f"BAW{i}", heading=270, altitude_ft=2000 + i * 600, speed=160,
                vertical_rate_fpm=-700, lat=HEATHROW["lat"], lon=HEATHROW["lon"] + 0.08 * (i + 1),
                aircraft_model="Airbus A320", origin="Madrid")
    return _vehicle(**(base | kw))


def _lining_up(n=4):
    return [_plane(i) for i in range(n)]


def test_aircraft_lined_up_from_the_east_land_west_soonest_first():
    others = [_plane(10, vertical_rate_fpm=1800, heading=90),          # taking off
              _plane(11, heading=90, vertical_rate_fpm=0),              # flying away, not bound here
              _plane(12, altitude_ft=0, speed=12),                      # on the ground
              _plane(13, altitude_ft=14000)]                            # still up in the stack
    scene = landing_scene(HEATHROW, _lining_up() + others, NOW)
    assert scene["kicker"] == "Landing at Heathrow" and scene["why"] == "4 aircraft lining up to land at Heathrow"
    assert [r["main"] for r in scene["list"]] == ["BAW0  Airbus A320", "BAW1  Airbus A320", "BAW2  Airbus A320", "BAW3  Airbus A320"]
    assert scene["list"][0]["sub"] == "From Madrid"
    assert scene["stats"][2] == {"value": "27L and 27R", "label": "runway in use"}
    # 0.08 degrees of longitude is about 5.5 km: just over a minute at 160 knots
    first = scene["list"][0]
    assert first["value"] == "1 min" and 55 < first["at"] - NOW.timestamp() < 80
    assert scene["stats"][0]["at"] == first["at"]
    assert scene["anchor"]["lon"] == _lining_up()[3].lon                     # the furthest one is in the picture


def test_a_flight_plan_counts_even_when_still_turning_in():
    turning = _plane(5, heading=0, destination="London Heathrow", lon=HEATHROW["lon"] + 0.3)
    found = arrivals(HEATHROW, [turning])
    assert len(found) == 1 and found[0][0] > found[0][2] / (160 * 1.852 / 60)   # padded for the turns


def test_landing_the_other_way_and_too_few_to_show():
    from_west = [_plane(i, heading=90, lon=HEATHROW["lon"] - 0.08 * (i + 1)) for i in range(3)]
    assert landing_scene(HEATHROW, from_west, NOW)["stats"][2]["value"] == "09L and 09R"
    assert landing_scene(HEATHROW, _lining_up(2), NOW) is None


def test_the_landing_scene_reaches_the_screen_with_a_link():
    found = _build(aircraft=_lining_up(), now=NOW)
    scene = next(s for s in found if s["kind"] == "landings")
    assert scene["link"].endswith("layer=aircraft") and scene["layers"] == "a"


def test_night_follows_the_sun():
    assert is_night(datetime(2026, 12, 13, 18, 0, tzinfo=LONDON))
    assert is_night(datetime(2026, 12, 13, 6, 0, tzinfo=LONDON))
    assert not is_night(datetime(2026, 12, 13, 12, 0, tzinfo=LONDON))
    assert not is_night(datetime(2026, 12, 13, 23, 0))                     # no zone: day, never a guess


def test_the_map_offers_a_night_style(monkeypatch):
    monkeypatch.setattr(main, "settings", replace(main.settings, mapbox_public_token="pk.test"))
    config = main._map_browser_config()
    assert "mapbox/dark-v11" in config["night_tile_url"] and "mapbox/light-v11" in config["tile_url"]
    monkeypatch.setattr(main, "settings", replace(main.settings, mapbox_public_token=""))
    assert main._map_browser_config()["night_tile_url"] is None


# --- YouTube Live ----------------------------------------------------------

def _message(i, text="Great stream", kind="textMessageEvent", name="Sam"):
    return {"id": f"m{i}", "snippet": {"type": kind, "displayMessage": text, "publishedAt": "2026-12-13T14:00:00Z"},
            "authorDetails": {"displayName": name, "channelId": f"UC{i}"}}


class FakeYouTube:
    def __init__(self):
        self.calls = []
        self.live = True
        self.viewers = "123"
        self.pages = [[_message(0, "from before the screen started")]]

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        if path == "search":
            return {"items": [{"id": {"videoId": "vid1"}}]}
        if path == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": "vid1"}}]}
        if path == "videos":
            details = {"actualStartTime": "2026-12-13T13:00:00Z", "concurrentViewers": self.viewers, "activeLiveChatId": "chat1"}
            if not self.live:
                details["actualEndTime"] = "2026-12-13T15:00:00Z"
            return {"items": [{"id": params["id"].split(",")[0], "liveStreamingDetails": details}]}
        items = self.pages.pop(0) if self.pages else []
        return {"items": items, "nextPageToken": f"p{len(self.calls)}"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_viewers_and_chat_with_the_backlog_and_bad_messages_left_out():
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    yt.step()
    snap = yt.snapshot()
    assert snap["live"] and snap["viewers"] == 123 and snap["chat"] == []          # history, not news
    fake.pages.append([_message(1, "Hello from Leeds!"), _message(2, "visit www.spam.example now"),
                       _message(3, "what the fuck"), _message(4, "Thanks!", kind="superChatEvent", name="Jo")])
    clock.t += 80
    yt.step()
    chat = yt.snapshot()["chat"]
    assert [(m["name"], m["text"], m["super"]) for m in chat] == [("Sam", "Hello from Leeds!", False), ("Jo", "Thanks!", True)]
    assert fake.calls[-1][1]["pageToken"]                                             # carries on from the last call
    # A moderator deletes a message: it leaves the screen.
    fake.pages.append([{"id": "d", "snippet": {"type": "messageDeletedEvent", "messageDeletedDetails": {"deletedMessageId": "m1"}}}])
    clock.t += 80
    yt.step()
    assert [m["id"] for m in yt.snapshot()["chat"]] == ["m4"]


def test_polling_stays_inside_the_free_quota():
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    for _ in range(12):                      # a minute of five-second rounds
        yt.step()
        clock.t += 5
    assert [p for p, _ in fake.calls].count("videos") == 1 and [p for p, _ in fake.calls].count("liveChat/messages") == 1
    # a day of it: 1,440 video reads (1 unit) and 1,152 chat reads (5 units)
    assert 24 * 3600 / 60 * 1 + 24 * 3600 / 75 * 5 < 10_000


def test_a_channel_finds_its_live_video_and_looks_again_when_it_ends():
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=clock)
    assert yt.configured
    yt.step()
    assert yt.video_id == "vid1" and yt.snapshot()["live"]
    fake.live = False
    clock.t += 61
    yt.step()
    snap = yt.snapshot()
    assert not snap["live"] and snap["viewers"] is None and yt.video_id is None


def test_errors_never_carry_the_key():
    def broken(path, params):
        raise ConnectionError(f"https://www.googleapis.com/youtube/v3/{path}?key={params.get('key', 'secret-key')}")
    yt = YouTubeLive("secret-key", video_id="vid1", fetch=broken)
    yt.step()
    assert yt.snapshot()["error"] == "ConnectionError" and "secret" not in str(yt.snapshot())


def test_not_set_up_and_chat_turned_off(monkeypatch):
    assert not YouTubeLive("", video_id="vid1").configured and not YouTubeLive("key").configured
    fake = FakeYouTube()
    yt = YouTubeLive("key", video_id="vid1", chat_on_screen=False, fetch=fake)
    yt.step()
    assert yt.snapshot()["viewers"] == 123 and "liveChat/messages" not in [p for p, _ in fake.calls]
    client = _client(monkeypatch)
    monkeypatch.setattr(tv_server, "tv_youtube", YouTubeLive(""))
    body = client.get("/api/tv/youtube").json()
    assert body == {"configured": False, "live": False, "viewers": None, "chat": [], "thanks": [], "error": None,
                    "posting": False, "posted_today": 0, "post_error": None}


def test_clean_text():
    assert clean("  hello   there ") == "hello there"
    assert clean("see https://x.co") is None and clean("") is None
    assert clean("a" * 200).endswith("…") and len(clean("a" * 200)) == 140


def test_the_arrivals_view_tags_each_plane_and_draws_the_final_approach():
    scene = landing_scene(HEATHROW, _lining_up(), NOW)
    assert [m["label"] for m in scene["marks"]] == ["BAW0 · 1 min", "BAW1 · 2 min", "BAW2 · 3 min", "BAW3 · 4 min"]
    assert {m["tone"] for m in scene["marks"]} == {"air"}
    line = scene["lines"][0]
    assert line["label"] == "Landing on runway 27L and 27R" and line["points"][0] == [HEATHROW["lat"], HEATHROW["lon"]]
    assert line["points"][1][1] > HEATHROW["lon"]                    # landing westbound: the approach is to the east


# --- viewers steer the screen from the chat ----------------------------------

def test_chat_commands_become_requests_one_per_person_a_few_at_a_time():
    from app.youtube_live import HOLD, PER_PERSON, command
    assert command("!show Leeds") == ("show", "Leeds") and command("!GO  SW1A 1AA") == ("show", "SW1A 1AA")
    assert command("!train 1Q15") == ("train", "1Q15") and command("!plane baw117!") == ("plane", "baw117")
    assert command("!board") is None and command("!dance now") is None and command("say !show Leeds") is None
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    fake.pages = [[_message(0, "!show Bath")]]                 # before the screen started: history, not a request
    yt.step()
    assert yt.requests() == []
    fake.pages.append([_message(1, "!show Leeds", name="Sam"), _message(1, "!train 1Q15", name="Sam"),   # same viewer twice
                       _message(2, "!show leeds", name="Jo"),                                            # already waiting
                       _message(3, "!board York", name="Al"), _message(4, "!plane BAW117", name="Mo"),
                       _message(5, "!show Bath", name="Ed")])                                            # queue full
    clock.t += 80
    yt.step()
    assert [(r["name"], r["what"], r["value"]) for r in yt.requests()] == [
        ("Sam", "show", "Leeds"), ("Al", "board", "York"), ("Mo", "plane", "BAW117")]
    assert "!show Leeds" in [m["text"] for m in yt.snapshot()["chat"]]                  # still shown as chat
    clock.t += HOLD + 1                                        # not shown in ten minutes: gone
    assert yt.requests() == [] and PER_PERSON < HOLD
    fake.live = False
    fake.pages.append([_message(6, "!show Bath", name="Ed")])
    clock.t += 80
    yt.step()
    assert yt.requests() == []                                 # nothing taken once the stream is over


def test_a_set_video_that_ended_gives_way_to_the_channels_new_stream():
    fake, clock = FakeYouTube(), Clock()
    fake.live = False
    yt = YouTubeLive("key", video_id="old", channel_id="UCchannel", fetch=fake, clock=clock)
    yt.step()
    assert yt.video_id is None and not yt.snapshot()["live"]
    fake.live = True
    clock.t += 61
    yt.step()                                                  # the channel's search finds the restarted stream
    assert yt.video_id == "vid1" and yt.snapshot()["live"]
    # Without a channel to search, the set video is kept.
    alone = YouTubeLive("key", video_id="old", fetch=FakeYouTube(), clock=Clock())
    alone._fetch.live = False
    alone.step()
    assert alone.video_id == "old"


def _train(**kw):
    base = dict(id="t1", type="train", lat=53.52, lon=-1.13, delay_minutes=4, headcode="1Q15", name=None, cancelled_at=None,
                operator="Network Rail", origin="DERBY RTC", destination="HEATON", next_location="DONCASTER",
                cool_subtype=None, cool_score=0, last_updated=None)
    return SimpleNamespace(**(base | kw))


def test_each_kind_of_request_becomes_its_scene_with_who_asked():
    from app.tv_requests import help_scene, request_scene
    places = {"leeds": [{"name": "Leeds", "kind": "town", "lat": 53.8, "lon": -1.55}],
              "york": [{"name": "York", "kind": "station", "crs": "YRK", "lat": 53.958, "lon": -1.093}],
              "paris": [{"name": "Paris", "kind": "town", "lat": 48.85, "lon": 2.35}]}
    departures = {"departures": [{"minutes": i, "scheduled": f"2026-12-15T10:{10 + i:02d}", "destination": "London Kings Cross",
                                  "delay_minutes": 0, "operator_name": "LNER"} for i in range(6)]}
    args = dict(trains=[_train()], aircraft=[], find_place=lambda text: places.get(text.lower(), []),
                board=lambda crs: departures if crs == "YRK" else None)
    show = request_scene({"id": "m1", "name": "Sam", "what": "show", "value": "Leeds"}, **args)
    assert show["key"] == "request:m1" and show["request"] and show["asked_by"] == "Sam" and show["news"]
    assert show["kicker"] == "You asked · Leeds" and (show["lat"], show["lon"]) == (53.8, -1.55)
    train = request_scene({"id": "m2", "name": "Jo", "what": "train", "value": "1q15"}, **args)
    assert train["follow"] == "t1" and train["stats"][0]["value"] == "1Q15" and "Derby" in train["why"]
    board = request_scene({"id": "m3", "name": "Al", "what": "board", "value": "York"}, **args)
    assert board["kind"] == "board" and board["kicker"] == "You asked · York" and len(board["list"]) >= 4
    # Nothing to show: no scene, and nothing goes wrong on screen.
    for what, value in (("show", "Paris"), ("show", "Nowhere"), ("train", "9Z99"), ("train", "hello"),
                        ("plane", "BAW117"), ("board", "Leeds"), ("dance", "now")):
        assert request_scene({"id": "x", "name": "Ed", "what": what, "value": value}, **args) is None, (what, value)
    card = help_scene()
    assert card["card"] and [r["main"] for r in card["list"][:4]] == ["!show Leeds", "!train 1Q15", "!board York", "!plane BAW117"]


def test_the_tv_feed_carries_requests_and_the_how_to_card_while_live(monkeypatch):
    class Live:
        live, chat_on_screen = True, True

        def requests(self):
            return [{"id": "m9", "name": "Sam", "what": "train", "value": "1Q15"}]

        def served(self, request_id):
            pass
    monkeypatch.setattr(tv_server, "tv_youtube", Live())
    monkeypatch.setattr(tv_server, "_tv_request_scenes", {})
    found = tv_server._tv_chat_scenes([_train()], [], lambda crs: None, datetime(2026, 12, 15, 10, 0))
    assert [s["key"] for s in found] == ["request:m9", "chat:help"] and all(s.get("link") and s.get("sun") is not None for s in found)
    Live.live = False
    Live.requests = lambda self: []
    assert tv_server._tv_chat_scenes([], [], lambda crs: None, datetime(2026, 12, 15, 10, 0)) == []


def test_delay_request_shows_the_late_trains_and_national_rails_reason():
    from app.tv_requests import request_scene
    from app.youtube_live import command
    assert command("!delay Blantyre") == ("delay", "Blantyre") and command("!why Leeds") == ("delay", "Leeds")
    assert command("What's causing the delays around Blantyre?") is None          # a command, not any question
    town = [{"name": "Blantyre", "kind": "station", "crs": "BLT", "lat": 55.797, "lon": -4.087}]
    trains = [_train(id="a", headcode="2N14", lat=55.80, lon=-4.09, delay_minutes=18, operator="ScotRail",
                     destination="MOTHERWELL", next_location="HAMILTON CENTRAL"),
              _train(id="b", headcode="2L40", lat=55.81, lon=-4.10, delay_minutes=7, operator="ScotRail"),
              _train(id="c", headcode="2K20", lat=55.79, lon=-4.08, delay_minutes=0, operator="ScotRail"),
              _train(id="d", headcode="1S01", lat=51.5, lon=-0.1, delay_minutes=40)]       # London: not around Blantyre
    asked = []

    def notices(crs):
        asked.append(crs)
        return {"BLT": [{"category": "Train service", "text": "A fault with the signalling system between Newton and Hamilton means trains may be delayed."},
                        {"category": "Station", "text": "The lift is out of order."}],
                "HMC": [{"category": "Train service", "text": "A fault with the signalling system between Newton and Hamilton means trains may be delayed."}]}.get(crs, [])
    args = dict(trains=trains, aircraft=[], find_place=lambda text: town if text.lower() == "blantyre" else [],
                board=lambda crs: None, stations_near=lambda lat, lon: [("BLT", 0.1), ("HMC", 2.0)], notices=notices)
    scene = request_scene({"id": "m5", "name": "Jo", "what": "delay", "value": "Blantyre"}, **args)
    assert scene["kicker"] == "You asked · Delays around Blantyre" and scene["asked_by"] == "Jo" and scene["card"]
    assert scene["why"].startswith("A fault with the signalling system") and "National Rail" in scene["source"]
    assert asked == ["BLT", "HMC"]                                                 # the place's station, then the nearest
    assert [r["value"] for r in scene["list"]] == ["+18 min", "+7 min"] and "next Hamilton" in scene["list"][0]["sub"]
    assert scene["stats"][0]["value"] == "2" and scene["stats"][1]["value"] == "+18 min"
    # No notice: it says so plainly, and a notices failure never stops the scene.
    quiet = request_scene({"id": "m6", "name": "Al", "what": "delay", "value": "Blantyre"},
                          **{**args, "notices": lambda crs: (_ for _ in ()).throw(RuntimeError("down"))})
    assert quiet["why"] == "2 trains running late, and no incident reported by National Rail" and not quiet["source"]
    calm = request_scene({"id": "m7", "name": "Ed", "what": "delay", "value": "Blantyre"},
                         **{**args, "trains": trains[2:3], "notices": None})
    assert calm["why"] == "No delays around Blantyre right now: the trains are running to time"
    assert request_scene({"id": "m8", "name": "Ed", "what": "delay", "value": "Paris"}, **args) is None


def test_after_a_stream_ends_the_channel_is_searched_every_few_minutes_then_half_hourly():
    from app.youtube_live import RESTART_SEARCH_EVERY, RESTART_WINDOW, SEARCH_EVERY
    fake, clock = FakeYouTube(), Clock()
    fake.live = False
    found = {"id": None}
    real = fake.__call__

    def fetch(path, params):
        if path == "playlistItems":
            fake.calls.append(("search", dict(params)))
            return {"items": [{"contentDetails": {"videoId": found["id"]}}] if found["id"] else []}
        return real(path, params)
    yt = YouTubeLive("key", video_id="old", channel_id="UCchannel", fetch=fetch, clock=clock)
    yt.step()                                              # the set video has ended
    searches = lambda: sum(1 for p, _ in fake.calls if p == "search")
    clock.t += 61
    yt.step()                                              # first look: OBS not back yet
    clock.t += RESTART_SEARCH_EVERY - 1
    yt.step()
    assert searches() == 1
    found["id"], fake.live = "new1", True
    clock.t += 2
    yt.step()                                              # five minutes on: the new stream is found
    assert searches() == 2 and yt.video_id == "new1" and yt.snapshot()["live"]
    # Long after an end with nothing found, back to half-hourly.
    quiet, qclock = FakeYouTube(), Clock()
    quiet.live = False
    q = YouTubeLive("key", video_id="old", channel_id="UCchannel", fetch=lambda p, a: {"items": []} if p == "playlistItems" else quiet(p, a), clock=qclock)
    q.step()
    qclock.t += RESTART_WINDOW + 61
    q.step()
    assert q._next["search"] - qclock.t == SEARCH_EVERY


class BusyChannel:
    """Newest first: some Shorts, then what else is on the channel."""

    def __init__(self, shorts, streams):
        self.ids = [f"short{i}" for i in range(shorts)] + list(streams)
        self.streams, self.calls = streams, []

    def __call__(self, path, params):
        self.calls.append(path)
        if path == "playlistItems":
            at = int(params.get("pageToken") or 0)
            page = self.ids[at:at + params["maxResults"]]
            more = at + len(page) < len(self.ids)
            return {"items": [{"contentDetails": {"videoId": v}} for v in page], **({"nextPageToken": str(at + len(page))} if more else {})}
        if path == "videos":
            asked = params["id"].split(",")
            assert len(asked) <= 50                                              # YouTube's limit for one call
            return {"items": [{"id": v, "snippet": {"title": self.streams.get(v, "26 planes land at Gatwick")},
                               **({"liveStreamingDetails": {"actualStartTime": "x", "concurrentViewers": "7", "activeLiveChatId": f"chat-{v}"}}
                                  if v in self.streams else {})} for v in asked]}
        return {"items": []}


def test_a_running_stream_is_found_however_many_shorts_were_posted_since():
    for shorts in (0, 7, 49, 120):
        fake, clock = BusyChannel(shorts, {"trains": "Every Train in the UK, Live on One Map"}), Clock()
        yt = YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=clock)
        yt.step()
        assert yt.video_id == "trains" and yt.snapshot()["live"] and yt.snapshot()["viewers"] == 7, shorts
    # Nothing on: it stops looking after a few pages, whatever the channel's size.
    fake = BusyChannel(400, {})
    YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=Clock()).step()
    assert len(fake.calls) == 6


def test_another_programme_live_on_the_channel_is_left_alone():
    both = {"space": "LIVE Satellite Map: See What's Flying Over the UK Right Now", "trains": "Every Train in the UK, Live on One Map"}
    fake, clock = BusyChannel(7, both), Clock()
    yt = YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=clock, skip_titles=("satellite",))
    yt.step()
    clock.t += 400
    yt.step()                                                                    # and the look for a second half
    assert yt.video_id == "trains" and yt.partner_id is None and yt.chat_ids == ["chat-trains"] and yt.snapshot()["viewers"] == 7
    # Only the other one is on: this screen has no stream.
    alone = YouTubeLive("key", channel_id="UCchannel", fetch=BusyChannel(7, {"space": both["space"]}), clock=Clock(), skip_titles=("satellite",))
    alone.step()
    assert alone.video_id is None and not alone.snapshot()["live"]
    assert "satellite" in tv_server.tv_youtube.skip_titles


class DualFormat:
    """A channel live in landscape and vertical at once (a dual-format
    broadcast): two live videos, one shared chat or a chat each."""

    def __init__(self, shared_chat: bool):
        self.shared, self.calls, self.pages = shared_chat, [], {"chatL": [], "chatV": []}
        self.vertical_on = True

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        if path == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": v}} for v in ("land", "vert", "old")]}
        if path == "videos":
            items = []
            for vid in params["id"].split(","):
                if vid == "old":
                    items.append({"id": vid, "liveStreamingDetails": {"actualStartTime": "x", "actualEndTime": "y"}})
                elif vid == "land" or (vid == "vert" and self.vertical_on):
                    chat = "chatL" if vid == "land" or self.shared else "chatV"
                    items.append({"id": vid, "liveStreamingDetails": {"actualStartTime": "2026-12-19T09:00:00Z",
                                  "concurrentViewers": "5" if vid == "land" else "7", "activeLiveChatId": chat}})
                else:
                    items.append({"id": vid, "liveStreamingDetails": {"actualStartTime": "x", "actualEndTime": "y"}})
            return {"items": items}
        chat = params["liveChatId"]
        items = self.pages[chat].pop(0) if self.pages[chat] else []
        return {"items": items, "nextPageToken": f"{chat}-{len(self.calls)}"}


def test_a_dual_format_broadcast_counts_both_streams_and_reads_one_shared_chat_once():
    fake, clock = DualFormat(shared_chat=True), Clock()
    yt = YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=clock)
    yt.step()
    assert (yt.video_id, yt.partner_id) == ("land", "vert")
    assert yt.snapshot()["viewers"] == 12                       # 5 watching landscape + 7 in the Shorts feed
    assert yt.chat_ids == ["chatL"]                              # one chat between them: read once
    for _ in range(4):
        clock.t += 80
        yt.step()
    chats = [p["liveChatId"] for path, p in fake.calls if path == "liveChat/messages"]
    assert set(chats) == {"chatL"}


def test_two_chats_take_turns_and_commands_from_either_are_taken():
    fake, clock = DualFormat(shared_chat=False), Clock()
    yt = YouTubeLive("key", channel_id="UCchannel", fetch=fake, clock=clock)
    yt.step()                                                    # reads the landscape chat's backlog
    assert yt.chat_ids == ["chatL", "chatV"]
    clock.t += 80
    yt.step()                                                    # then the vertical one's backlog
    fake.pages["chatV"].append([_message(1, "!show Leeds", name="Ava")])
    fake.pages["chatL"].append([_message(2, "!plane BAW117", name="Raj")])
    for _ in range(2):
        clock.t += 80
        yt.step()
    chats = [p["liveChatId"] for path, p in fake.calls if path == "liveChat/messages"]
    assert chats == ["chatL", "chatV", "chatL", "chatV"]        # turns: the day's quota is what one chat cost
    asked = {(r["name"], r["what"], r["value"]) for r in yt.requests()}
    assert asked == {("Ava", "show", "Leeds"), ("Raj", "plane", "BAW117")}
    assert {m["name"] for m in yt.snapshot()["chat"]} == {"Ava", "Raj"}
    # The vertical stream stops: its chat and viewers drop out at the next look.
    fake.vertical_on = False
    clock.t += 301
    yt.step()
    assert yt.partner_id is None and yt.chat_ids == ["chatL"] and yt.snapshot()["viewers"] == 5


# --- kind words get a thank-you; the approach seen from the side --------------

def test_kind_words_are_told_apart_from_unkind_questions_and_commands():
    from app.youtube_live import kind_words
    for text in ["Love this channel!", "brilliant stream", "So relaxing to watch", "Thank you for this", "great work, keep it up",
                 "Mesmerising"]:
        assert kind_words(text), text
    for text in ["not great tonight", "boring", "is this live?", "!show Leeds", "this isn't working", "no thanks",
                 "Hello from Leeds", "", None]:
        assert not kind_words(text), text


def test_kind_words_are_thanked_by_name_once_a_viewer_and_one_at_a_time():
    from app.youtube_live import THANK_EACH, THANK_GAP, THANK_SHOWN
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    fake.pages = [[_message(0, "love this")]]                    # before the screen started: not thanked
    yt.step()
    assert yt.snapshot()["thanks"] == []
    fake.pages.append([_message(1, "Love this!", name="Ava"), _message(2, "brilliant stream", name="Raj"),   # one at a time
                       _message(3, "boring", name="Mo")])
    clock.t += 80
    yt.step()
    assert yt.snapshot()["thanks"] == [{"id": "m1", "name": "Ava"}]
    fake.pages.append([_message(1, "Still loving it", name="Ava"), _message(4, "Amazing", name="Jo")])
    clock.t += THANK_GAP + 1
    yt.step()
    assert [t["name"] for t in yt.snapshot()["thanks"]] == ["Ava", "Jo"]     # Ava was thanked lately: not again
    clock.t += THANK_SHOWN + 1
    assert yt.snapshot()["thanks"] == []                                  # shown, then gone
    fake.pages.append([_message(1, "Love it", name="Ava")])
    clock.t = clock.t - THANK_SHOWN + THANK_EACH + 10
    yt.step()
    assert [t["name"] for t in yt.snapshot()["thanks"]] == ["Ava"]        # two hours on: thanked again
    fake.live = False
    clock.t += 80
    yt.step()
    assert yt.snapshot()["thanks"] == []                                  # nothing once the stream is over


def test_the_landing_scene_shows_the_last_few_miles_from_the_side():
    far = _plane(9, lon=HEATHROW["lon"] + 0.6, altitude_ft=7000)            # 40 km out: on the map, not in the side view
    scene = landing_scene(HEATHROW, _lining_up() + [far], NOW)
    assert scene["chart"] == "approach" and scene["profile"]["runway"] == "27L and 27R"
    planes = scene["profile"]["planes"]
    assert [p["name"] for p in planes] == ["BAW0", "BAW1", "BAW2", "BAW3"]
    assert [p["ft"] for p in planes] == [2000, 2600, 3200, 3800]
    assert all(0 < p["km"] <= 30 for p in planes) and planes[0]["km"] < planes[-1]["km"]
    assert [p["at"] for p in planes] == [r["at"] for r in scene["list"][:4]]
    # One as close but in a holding stack beside the airport (pointing in, 15 km
    # north): in the queue, but not drawn on the way down to the runway.
    stack = _plane(5, name="SHT3A", lat=HEATHROW["lat"] + 0.135, lon=HEATHROW["lon"] - 0.02, heading=170, altitude_ft=3000)
    scene = landing_scene(HEATHROW, _lining_up() + [stack], NOW)
    assert any(r["main"].startswith("SHT3A") for r in scene["list"])
    assert "SHT3A" not in [p["name"] for p in scene["profile"]["planes"]]
    # Nobody yet in the last 30 km: no side view, the card's usual chart.
    out = [_plane(i, lon=HEATHROW["lon"] + 0.5 + 0.05 * i, altitude_ft=6000) for i in range(3)]
    assert "chart" not in landing_scene(HEATHROW, out, NOW)
