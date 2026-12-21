"""The TV's national numbers, the news bar's sky lines, and the !london tour."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.tv import AirportTraffic, DayHistory, sky_news, sky_widget
from app.tv_national import about, next_touchdown, people_on_board
from app.tv_requests import LONDON_AIRPORTS, request_scene
from app.youtube_live import TOUR_SHOWN, YouTubeLive, command
from tests.test_tv import _vehicle
from tests.test_tv_live_extras import Clock, FakeYouTube, _message

NOW = datetime(2026, 12, 19, 14, 0, tzinfo=ZoneInfo("Europe/London"))


def _jet(i, **kw):
    return _vehicle(**({"id": f"a{i}", "type": "aircraft", "name": f"EZY{i}", "aircraft_type_code": "A320",
                        "altitude_ft": 30000, "lat": 52.0, "lon": -1.0} | kw))


def test_people_on_board_from_seats_leaving_out_freight_military_and_the_ground():
    up = [_jet(1), _jet(2, aircraft_type_code="B77W"),
          _jet(3, name="FDX5182", aircraft_type_code="B77L"),               # freight
          _jet(4, cool_subtype="military-transport"),                       # military
          _jet(5, altitude_ft=0),                                           # on the ground
          _jet(6, aircraft_type_code="GLF6")]                               # a business jet: not counted
    assert people_on_board(up) == round((180 + 360) * 0.8)
    assert about(432) == "about 400" and about(41_480) == "about 41,000"


def test_the_next_touchdown_is_the_soonest_at_any_big_airport():
    heathrow = _jet(1, name="BAW117", lat=51.47, lon=-0.30, altitude_ft=2500, speed=160, heading=270, vertical_rate_fpm=-700)
    manchester = _jet(2, name="EZY22", lat=53.354, lon=-2.20, altitude_ft=2000, speed=150, heading=270, vertical_rate_fpm=-700)
    found = next_touchdown([heathrow, manchester], NOW)
    assert found["callsign"] == "EZY22" and found["airport"] == "Manchester" and found["in"] == "1 min"
    assert 0 < found["at"] - NOW.timestamp() < 2 * 60
    assert next_touchdown([_jet(3)], NOW) is None


def test_landings_today_count_on_reset_at_midnight_and_survive_a_restart(tmp_path):
    landing = _jet(1, lat=51.47, lon=-0.40, altitude_ft=1500, vertical_rate_fpm=-700)
    leaving = _jet(2, lat=51.46, lon=-0.50, altitude_ft=2500, vertical_rate_fpm=1800)
    traffic = AirportTraffic(landed=40, day=NOW.date())                    # 40 already today, before a restart
    traffic.observe([landing, leaving], NOW, 0)
    traffic.observe([landing], NOW, 30)                                      # the same one, counted once
    assert traffic.landed == 41
    traffic.observe([_jet(3, lat=51.47, lon=-0.40, altitude_ft=1500, vertical_rate_fpm=-700)], NOW + timedelta(hours=11), 4000)
    assert traffic.landed == 1                                               # a new day
    history = DayHistory(tmp_path / "tv-history.json")
    history.add(NOW, 88, 1200, 400, landed=41)
    history.add(NOW + timedelta(minutes=10), 87, 1200, 400, landed=44)
    assert DayHistory(tmp_path / "tv-history.json").landed_today(NOW + timedelta(minutes=12)) == 44
    assert DayHistory(tmp_path / "tv-history.json").landed_today(NOW + timedelta(days=1)) == 0


def test_the_sky_panel_puts_the_national_numbers_first():
    sky = {"up": 640, "highest": {"model_name": "Gulfstream G650", "altitude_ft": 49000},
           "fastest": {"model_name": "Boeing 787-9", "speed_kt": 640}}
    rows = sky_widget(sky, {"next": {"callsign": "EZY22", "airport": "Manchester", "at": 1234, "in": "5 min"},
                            "landed": 1043, "people": 41480})["rows"]
    assert rows == [{"label": "Next touchdown", "value": "5 min", "detail": "EZY22 at Manchester", "at": 1234},
                    {"label": "Landed today", "value": "1,043", "detail": "at six big airports, since midnight"},
                    {"label": "People on board", "value": "about 41,000", "detail": "estimated from each airliner's seats"},
                    # then the highest and fastest: the panel has room for five, and drops what does not fit
                    {"label": "Highest", "value": "49,000 ft", "detail": "Gulfstream G650"},
                    {"label": "Fastest", "value": "640 kt", "detail": "Boeing 787-9"}]
    # Nothing to count yet: the highest and fastest, as before.
    assert [r["label"] for r in sky_widget(sky, {"next": None, "landed": 0, "people": 0})["rows"]] == ["Highest", "Fastest"]


def test_the_news_bar_tags_the_highest_the_fastest_the_longest_and_the_chat():
    sky = {"highest": {"name": "N1GS", "model": "Gulfstream G650", "model_name": "Gulfstream G650", "altitude_ft": 49000,
                       "region": "Scotland"},
           "fastest": {"name": "VIR3", "model": "Boeing 787-9", "model_name": "Boeing 787-9", "speed_kt": 640,
                       "region": "Southern Britain"}}
    longest = {"callsign": "SIA322", "from": {"name": "Singapore Changi"}, "to": {"name": "London Heathrow"},
               "flown_mi": 6500, "to_go_mi": 260}
    items = sky_news(sky, longest, live=True)
    assert [i["tag"] for i in items] == ["HIGHEST", "FASTEST", "LONG-HAUL", "CHAT"]
    assert items[0]["text"] == "N1GS, a Gulfstream G650, at 49,000 ft over Scotland"
    assert "640 knots over the ground (about 736 mph)" in items[1]["text"]
    assert items[2]["text"] == "SIA322, Singapore Changi to London Heathrow: 6,760 miles, 260 still to go"
    assert "!london" in items[3]["text"]
    assert [i["tag"] for i in sky_news({})] == []
    coded = sky_news({"fastest": {"name": "N795CP", "model": "GA6C", "model_name": None, "speed_kt": 544}})
    assert coded[0]["text"].startswith("N795CP, at 544 knots")                   # no bare type code


def test_london_is_a_tour_of_five_airports_kept_long_enough_to_show():
    assert command("!london") == ("london", "") and command("!airports") == ("london", "")
    plane = _jet(1, name="EZY9", lat=51.89, lon=0.20, altitude_ft=2000)     # coming in to Stansted
    stops = request_scene({"id": "m7", "what": "london", "value": "", "name": "Ava"}, trains=[], aircraft=[plane],
                          find_place=lambda text: [], board=lambda crs: None, now=NOW)
    assert [s["key"] for s in stops] == ["request:m7", "request:m7:2", "request:m7:3", "request:m7:4", "request:m7:5"]
    assert [s["place"] for s in stops] == [a["place"] for a in LONDON_AIRPORTS]
    assert stops[1]["kicker"] == "London's airports · 2 of 5 · Gatwick"
    assert all(s["request"] and s["asked_by"] == "Ava" for s in stops)
    assert stops[3]["count"] == 1                                            # Stansted's one
    assert request_scene({"id": "m8", "what": "london", "value": "", "name": "Ava"}, trains=[], aircraft=[],
                         find_place=lambda text: [], board=lambda crs: None, now=NOW) is None     # no aircraft feed
    fake, clock = FakeYouTube(), Clock()
    yt = YouTubeLive("key", video_id="vid1", fetch=fake, clock=clock)
    yt.step()
    fake.pages.append([_message(1, "!london", name="Ava")])
    clock.t += 80
    yt.step()
    yt.served("m1")
    clock.t += TOUR_SHOWN - 10                                                # five stops take a while: still queued
    assert [r["what"] for r in yt.requests()] == ["london"]
    clock.t += 20
    assert yt.requests() == []


def test_how_the_trains_have_run_today_starts_this_morning(tmp_path):
    # The whole 24 hours started the chart yesterday, and its best and worst
    # were a few trains at two in the morning.
    london = ZoneInfo("Europe/London")
    history = DayHistory(tmp_path / "tv-history.json")
    for hour in (7, 12, 23):
        history.add(datetime(2026, 12, 19, hour, 0, tzinfo=london), 90, 900, 400)
    history.add(datetime(2026, 12, 20, 2, 10, tzinfo=london), 70, 40, 30)
    # Before five, the railway's day is still yesterday's.
    small_hours = history.today(datetime(2026, 12, 20, 3, 0, tzinfo=ZoneInfo("UTC")))
    assert [s["t"][11:16] for s in small_hours] == ["07:00", "12:00", "23:00", "02:10"]
    for hour, minute in ((4, 55), (5, 0), (6, 30)):
        history.add(datetime(2026, 12, 20, hour, minute, tzinfo=london), 80, 300, 100)
    today = history.today(datetime(2026, 12, 20, 7, 30, tzinfo=london))
    assert [s["t"] for s in today] == ["2026-12-20T05:00+00:00", "2026-12-20T06:30+00:00"]
