"""London live: a part of London through its traffic cameras, in daylight, on /tv."""
from datetime import datetime, timedelta, timezone

from app.camera_check import _too_old
from app.cameras import TrafficCameraService
from app.tv import _km
from app.tv_london import APART_KM, AREAS, EVERY_SECONDS, SHOW, TOUR, london_scene
from tests.test_tv import _build

NOON = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)           # central London's turn


def _camera(name, lat, lon, **kw):
    return {"id": name, "name": name, "lat": lat, "lon": lon, "available": True,
            "image_url": f"https://cams.test/{name}.jpg", "video_url": f"https://cams.test/{name}.mp4", **kw}


def _london():
    """A camera at every place on the tour."""
    return [_camera(name, lat, lon) for places in AREAS.values() for name, lat, lon in places]


def _names(scene):
    return [c["name"] for c in scene["cameras"]]


def test_six_cameras_each_numbered_as_its_pin_on_the_map():
    scene = london_scene(_london(), NOON)
    assert scene["kind"] == "london" and scene["why"] == "Live cameras around central London"
    assert len(scene["cameras"]) == SHOW and [m["pin"] for m in scene["marks"]] == [1, 2, 3, 4, 5, 6]
    for camera, mark in zip(scene["cameras"], scene["marks"]):
        assert (camera["lat"], camera["lon"]) == (mark["lat"], mark["lon"])
    first = scene["cameras"][0]
    assert first["url"].endswith(".jpg") and first["video"].endswith(".mp4")
    assert "Powered by TfL Open Data" in scene["source"]
    assert scene["seconds"] > 34                                      # six pictures: longer on screen than one


def test_a_new_part_of_london_every_quarter_of_an_hour_and_new_places_next_time_round():
    at = [NOON + timedelta(seconds=EVERY_SECONDS * i) for i in range(len(TOUR) + 1)]
    found = [london_scene(_london(), t) for t in at[:3]] + [london_scene(_london(), at[3])]
    assert [s["place"] for s in found] == list(TOUR[:4])
    assert len({s["key"] for s in found}) == 4                        # each a story of its own, so the screen shows it soon
    again = found[3]                                                   # central London again
    assert again["place"] == found[0]["place"] and set(_names(again)) != set(_names(found[0]))
    assert london_scene(_london(), NOON + timedelta(minutes=14))["key"] == found[0]["key"]      # the same all its turn


def test_only_in_daylight_and_only_with_enough_pictures():
    assert london_scene(_london(), datetime(2026, 12, 22, 17, 30, tzinfo=timezone.utc)) is None       # dark at 17:30 in December
    assert london_scene(_london(), datetime(2026, 6, 22, 17, 30, tzinfo=timezone.utc)) is not None    # not in June
    central = [_camera(n, lat, lon) for n, lat, lon in AREAS["Central London"]]
    assert london_scene(central[:3], NOON) is None
    assert len(london_scene(central[:5], NOON)["cameras"]) == 4       # full rows, no gap
    assert london_scene([], NOON) is None


def test_a_bad_picture_gives_way_to_a_camera_close_by_but_never_to_one_somewhere_else():
    name, lat, lon = AREAS["Central London"][0]
    others = [c for c in _london() if c["name"] != name]
    bad, close, far = _camera("bad", lat, lon), _camera("close", lat + 0.0012, lon), _camera("far", lat + 0.0032, lon)   # 130 m, 360 m
    look = lambda c: c["id"] != "bad"
    assert _names(london_scene([bad, close, far, *others], NOON, look))[0] == name
    assert london_scene([bad, close, far, *others], NOON, look)["cameras"][0]["url"].endswith("close.jpg")
    assert name not in _names(london_scene([bad, far, *others], NOON, look))
    # One not looked at yet is waited for; none looked at yet, no story yet.
    assert name not in _names(london_scene([bad, close, *others], NOON, lambda c: None if c["id"] == "bad" else True))
    assert london_scene(_london(), NOON, lambda c: None) is None


def test_no_two_cameras_look_at_the_same_junction():
    for i in range(len(TOUR) * 2):
        cams = london_scene(_london(), datetime(2026, 6, 22, 9, 0, tzinfo=timezone.utc) + timedelta(seconds=EVERY_SECONDS * i))["cameras"]
        assert all(_km(a["lat"], a["lon"], b["lat"], b["lon"]) >= APART_KM for n, a in enumerate(cams) for b in cams[:n])


def test_the_tv_tour_has_it_with_every_camera_to_choose_from():
    scene = next(s for s in _build(cameras=_london(), now=NOON) if s["kind"] == "london")
    assert scene["link"].startswith("/?lat=51.")
    service = TrafficCameraService("https://tfl.test", "")
    service._cameras, service._expires = [_camera(str(n), 51.5, -0.1) for n in range(880)], 9e12
    assert len(service.every()) == 880


def test_a_camera_that_has_sent_nothing_for_half_an_hour_is_not_live():
    assert _too_old("Tue, 22 Dec 2026 11:20:00 GMT", NOON)
    assert not _too_old("Tue, 22 Dec 2026 11:55:00 GMT", NOON)
    assert not _too_old(None, NOON) and not _too_old("nonsense", NOON)
