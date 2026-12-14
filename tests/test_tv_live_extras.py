"""The TV screen before launch: landings at Heathrow, night mode and YouTube Live."""
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from app import main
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
        if path == "videos":
            details = {"actualStartTime": "2026-12-13T13:00:00Z", "concurrentViewers": self.viewers, "activeLiveChatId": "chat1"}
            if not self.live:
                details["actualEndTime"] = "2026-12-13T15:00:00Z"
            return {"items": [{"liveStreamingDetails": details}]}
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
    monkeypatch.setattr(main, "tv_youtube", YouTubeLive(""))
    body = client.get("/api/tv/youtube").json()
    assert body == {"configured": False, "live": False, "viewers": None, "chat": [], "error": None}


def test_clean_text():
    assert clean("  hello   there ") == "hello there"
    assert clean("see https://x.co") is None and clean("") is None
    assert clean("a" * 200).endswith("…") and len(clean("a" * 200)) == 140


def test_the_arrivals_view_tags_each_plane_and_draws_the_final_approach():
    scene = landing_scene(HEATHROW, _lining_up(), NOW)
    assert [m["label"] for m in scene["marks"]] == ["BAW0 · 1 min", "BAW1 · 2 min", "BAW2 · 3 min", "BAW3 · 4 min"]
    assert {m["tone"] for m in scene["marks"]} == {"air"}
    line = scene["lines"][0]
    assert line["label"] == "Runway 27L and 27R" and line["points"][0] == [HEATHROW["lat"], HEATHROW["lon"]]
    assert line["points"][1][1] > HEATHROW["lon"]                    # landing westbound: the approach is to the east
