"""The channel's own lines in its live chat: what is worth one, how often, and
the screen following what it says."""
from app.chat_announce import (
    GAP,
    LIMIT,
    OWN_NAME,
    PER_DAY,
    REPEAT,
    SETTLE,
    Announcer,
    ChatPoster,
    PostError,
    pick,
)
from app.tv_requests import request_scene
from app.youtube_live import POST_REFUSED, YouTubeLive
from tests.test_tv import _build, _vehicle
from tests.test_tv_live_extras import Clock, FakeYouTube, _message


def _jumbo(callsign="UAE18", n=1, score=80):
    return _vehicle(id=f"aircraft:{n}", type="aircraft", name=callsign, lat=53.8, lon=-1.55, aircraft_model="Airbus A380",
                    operator="Emirates", altitude_ft=36000, speed=480, cool_score=score)


def _scenes(*planes):
    return _build(aircraft=list(planes))


def test_an_exciting_plane_gets_a_line_with_the_command_that_follows_it():
    found = [p for p in map(pick, _scenes(_jumbo())) if p]
    assert found == [{"subject": "plane:UAE18", "what": "plane", "value": "UAE18", "breaking": False,
                      "text": "✈️ Look up: Airbus A380 over Leeds, 36,000 ft. Type !plane UAE18 to follow it on the map."}]


def test_the_everyday_and_a_viewers_own_request_get_no_line():
    scenes = _scenes(_jumbo())
    plane = next(s for s in scenes if s["kind"] == "planes")
    assert pick({**plane, "request": True}) is None                      # a viewer asked: it's theirs, not news
    assert [s["key"] for s in scenes if pick(s)] == [plane["key"]]       # the overview, the graphs, a fact: nothing


def test_a_long_line_is_cut_in_its_story_never_in_its_command():
    plane = next(s for s in _scenes(_jumbo()) if s["kind"] == "planes")
    line = pick({**plane, "why": "Look up: " + "a very long description " * 20})
    assert len(line["text"]) <= LIMIT and line["text"].endswith("Type !plane UAE18 to follow it on the map.")
    assert "…" in line["text"]


def test_breaking_news_goes_first_and_sooner(tmp_path):
    t = [0.0]
    a = Announcer(tmp_path / "posts.json", clock=lambda: t[0])
    plane = next(s for s in _scenes(_jumbo()) if s["kind"] == "planes")
    news = {"key": "goaround:x", "kind": "planes", "breaking": "Go-around at Heathrow", "why": "BAW117 climbed away",
            "stats": [{"value": "BAW117", "label": "callsign"}], "score": 90}
    a.offer([plane, news])
    t[0] = SETTLE - 1
    assert a.due() is None                                   # just started: the feeds fill first
    t[0] = SETTLE
    first = a.due()
    assert first["breaking"] and first["text"] == "⚠️ Go-around at Heathrow: BAW117 climbed away. Type !plane BAW117 to follow it."
    a.posted(first)
    t[0] += 60
    assert a.due() is None                                   # the plane waits its turn
    t[0] += GAP
    assert a.due()["subject"] == "plane:UAE18"


def test_lines_are_paced_never_repeated_and_capped_a_day_even_across_a_restart(tmp_path):
    t = [0.0]
    path = tmp_path / "posts.json"
    a = Announcer(path, per_day=3, clock=lambda: t[0])
    planes = [next(s for s in _scenes(_jumbo(f"UAE{n}", n)) if s["kind"] == "planes") for n in range(5)]
    a.offer(planes)
    said = []
    for _ in range(12):
        t[0] += GAP
        if line := a.due():
            a.posted(line)
            said.append(line["subject"])
    assert len(said) == 3 and len(set(said)) == 3            # three a day, each plane once
    # A restart (every deploy): the day's lines are remembered.
    again = Announcer(path, per_day=3, clock=lambda: t[0])
    again.offer(planes)
    t[0] += SETTLE
    assert again.today() == 3 and again.due() is None
    # A day on, the count starts again; the same plane only after a while.
    t[0] += 86400
    b = Announcer(path, per_day=3, clock=lambda: t[0])
    b.offer(planes[:1])
    t[0] += SETTLE
    assert b.due()["subject"] == "plane:UAE0"
    b.posted(b.due())
    t[0] += GAP
    assert b.due() is None and REPEAT > GAP
    assert PER_DAY * 50 + 7800 < 10000                       # the day's quota: reading the chat plus the lines


class FakeHttp:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return self.answers.pop(0)


def test_the_poster_signs_in_once_and_again_when_the_sign_in_runs_out():
    http = FakeHttp([(200, {"access_token": "tok1", "expires_in": 3600}), (200, {"id": "msg1"}), (200, {"id": "msg2"}),
                     (401, {}), (200, {"access_token": "tok2", "expires_in": 3600}), (200, {"id": "msg3"})])
    poster = ChatPoster("id", "very-secret", "refresh", post=http, clock=lambda: 0.0)
    assert poster.configured and not ChatPoster("id", "", "refresh").configured
    assert [poster.post("chat1", "hello"), poster.post("chat1", "again")] == ["msg1", "msg2"]
    assert [u for u, _ in http.calls].count("https://oauth2.googleapis.com/token") == 1
    sent = http.calls[1][1]
    assert sent["headers"] == {"Authorization": "Bearer tok1"} and sent["params"] == {"part": "snippet"}
    assert sent["json_body"]["snippet"] == {"liveChatId": "chat1", "type": "textMessageEvent",
                                            "textMessageDetails": {"messageText": "hello"}}
    assert poster.post("chat1", "third") == "msg3"           # a 401: a new sign-in, then the same line
    assert http.calls[-1][1]["headers"] == {"Authorization": "Bearer tok2"}


def test_a_refused_post_says_its_status_and_never_the_secret():
    poster = ChatPoster("id", "very-secret", "refresh-token", post=FakeHttp([(400, {"error": "invalid_grant"})]))
    try:
        poster.post("chat1", "hello")
    except PostError as exc:
        assert exc.status == 400 and "secret" not in str(exc) and "refresh-token" not in str(exc)
    else:
        raise AssertionError("expected a PostError")


class FakePoster:
    configured = True

    def __init__(self):
        self.lines, self.status = [], None

    def post(self, chat_id, text):
        if self.status:
            raise PostError(self.status, "chat post")
        self.lines.append((chat_id, text))
        return f"own{len(self.lines)}"


def _live(tmp_path, **kw):
    fake, clock, poster, wall = FakeYouTube(), Clock(), FakePoster(), [0.0]
    announcer = Announcer(tmp_path / "posts.json", clock=lambda: wall[0])
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock, poster=poster, announcer=announcer)
    announcer.offer(_scenes(_jumbo()))
    wall[0] = SETTLE
    for name, value in kw.items():
        setattr(fake, name, value)
    return yt, fake, clock, poster, wall


def test_while_live_the_channel_says_it_in_the_chat_and_the_screen_follows_it(tmp_path):
    yt, fake, clock, poster, _ = _live(tmp_path)
    yt.step()
    assert poster.lines == [("chat1", "✈️ Look up: Airbus A380 over Leeds, 36,000 ft. Type !plane UAE18 to follow it on the map.")]
    assert yt.requests() == [{"id": "own-own1", "name": OWN_NAME, "what": "plane", "value": "UAE18", "own": True}]
    snap = yt.snapshot()
    assert snap["posting"] and snap["posted_today"] == 1 and snap["post_error"] is None
    # Our own line comes back with the chat: not shown again, never a viewer's command or kind words.
    fake.pages.append([{**_message(9, poster.lines[0][1], name=OWN_NAME), "id": "own1"}, _message(10, "!show Leeds", name="Ann")])
    clock.t += 80
    yt.step()
    assert [m["text"] for m in yt.snapshot()["chat"]] == ["!show Leeds"]
    assert [(r["name"], r["what"]) for r in yt.requests()] == [(OWN_NAME, "plane"), ("Ann", "show")]
    assert len(poster.lines) == 1                            # the next line waits its gap


def test_a_waiting_viewer_comes_first_and_the_line_is_still_said(tmp_path):
    yt, fake, clock, poster, wall = _live(tmp_path)
    fake.pages = [[], [_message(1, "!show York", name="Bo")]]
    wall[0] = 0.0                                            # not settled yet: the chat is read, nothing said
    yt.step()
    clock.t += 80
    yt.step()
    assert poster.lines == [] and [r["name"] for r in yt.requests()] == ["Bo"]
    wall[0] = SETTLE
    clock.t += 80
    yt.step()
    assert len(poster.lines) == 1 and [r["name"] for r in yt.requests()] == ["Bo"]


def test_nothing_is_said_with_nobody_watching_or_once_the_stream_is_over(tmp_path):
    yt, *_, poster, _ = _live(tmp_path, viewers="0")
    yt.step()
    assert poster.lines == []
    yt, *_, poster, _ = _live(tmp_path / "b", live=False)
    yt.step()
    assert poster.lines == [] and yt.requests() == []


def test_a_refusal_pauses_the_lines_for_an_hour(tmp_path):
    yt, _, clock, poster, _ = _live(tmp_path)
    poster.status = 403
    yt.step()
    assert poster.lines == [] and yt.snapshot()["post_error"] == "YouTube chat post answered 403"
    assert yt.snapshot()["live"] and yt.error is None          # the screen's reading carries on
    poster.status = None
    clock.t += POST_REFUSED - 60
    yt.step()
    assert poster.lines == []
    clock.t += 60
    yt.step()
    assert len(poster.lines) == 1 and yt.snapshot()["post_error"] is None


def test_without_a_sign_in_nothing_is_ever_posted():
    yt = YouTubeLive("key", video_id="vid1", fetch=FakeYouTube(), clock=Clock())
    yt.step()
    assert not yt.posting and yt.snapshot()["posting"] is False and yt.snapshot()["posted_today"] == 0
    broken = YouTubeLive("key", video_id="vid1", fetch=FakeYouTube(), clock=Clock(),
                         poster=ChatPoster("", "", ""), announcer=Announcer(None))
    assert not broken.posting


def test_the_channels_pick_on_screen_says_spotted_not_you_asked():
    plane = _jumbo()
    own = request_scene({"id": "own-1", "name": OWN_NAME, "what": "plane", "value": "UAE18", "own": True},
                        trains=[], aircraft=[plane], board=None, find_place=lambda t: [], stations_near=lambda a, b: [])
    asked = request_scene({"id": "m1", "name": "Ann", "what": "plane", "value": "UAE18"},
                          trains=[], aircraft=[plane], board=None, find_place=lambda t: [], stations_near=lambda a, b: [])
    assert own["kicker"] == "Spotted · UAE18" and own["spotted"] and own["asked_by"] == OWN_NAME
    assert asked["kicker"] == "You asked · UAE18" and "spotted" not in asked
