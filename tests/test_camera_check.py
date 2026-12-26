"""TfL camera pictures that are no picture: smeared, the grey "in use" card,
or a lens covered in raindrops (Vauxhall Cross on the TV, 22 December).

The thresholds were set on 223 real central London pictures from that
morning: these four kinds caught all 18 bad ones and none of the 205 good.
Here the pictures are drawn, so the tests carry no TfL images.
"""
import io
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.camera_check import CameraLooks, fault
from app.tv_traffic import traffic_scenes

rng = np.random.default_rng(7)


def _jpeg(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return out.getvalue()


def _street() -> Image.Image:
    """A London junction: sky, buildings with windows, a road with lines, cars."""
    picture = Image.new("RGB", (352, 288), (170, 190, 215))
    draw = ImageDraw.Draw(picture)
    draw.polygon([(0, 288), (352, 288), (230, 120), (120, 120)], fill=(90, 92, 96))
    for x0, h, colour in [(0, 150, (150, 120, 100)), (40, 110, (120, 110, 105)), (250, 160, (160, 150, 140)), (300, 130, (110, 100, 90))]:
        draw.rectangle([x0, 180 - h, x0 + 50, 200], fill=colour)
        for wy in range(190 - h, 195, 14):
            for wx in range(x0 + 5, x0 + 45, 12):
                draw.rectangle([wx, wy, wx + 6, wy + 8], fill=(60, 60, 70))
    for y in range(140, 288, 22):
        draw.line([(176, y), (176 + (y - 120) // 10, y + 10)], fill=(230, 230, 230), width=3)
    for cx, cy in [(150, 200), (210, 170), (100, 250)]:
        draw.rectangle([cx, cy, cx + 30, cy + 18], fill=(200, 30, 40))
    noisy = np.asarray(picture, np.float32) + rng.normal(0, 3, (288, 352, 3))
    return Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8))


def _smeared() -> Image.Image:
    """From a row down, that row again and again: vertical stripes."""
    rows = np.asarray(_street()).copy()
    rows[150:] = rows[150]
    return Image.fromarray(rows)


def _in_use() -> Image.Image:
    picture = Image.new("RGB", (352, 288), (128, 128, 128))
    ImageDraw.Draw(picture).text((60, 120), "Camera 00001.02253 in use keeping London moving", fill="white")
    return picture


def _raindrops() -> Image.Image:
    """Drops on the lens, each a dark rim, a light middle and a glint, over a blur."""
    shade = np.asarray(Image.new("L", (352, 288), 150).filter(ImageFilter.GaussianBlur(30)), np.float32).copy()
    yy, xx = np.mgrid[0:288, 0:352]
    for _ in range(700):
        cx, cy, r = rng.integers(0, 352), rng.integers(0, 288), rng.integers(4, 12)
        shade[(xx - cx) ** 2 + (yy - cy) ** 2 <= r * r] = 95
        shade[(xx - cx) ** 2 + (yy - cy) ** 2 <= (r - 2) ** 2] = 175
        shade[(xx - cx + r // 3) ** 2 + (yy - cy + r // 3) ** 2 <= 4] = 250
    return Image.fromarray(shade.astype(np.uint8)).convert("RGB")


def test_each_kind_of_broken_picture_is_told_from_a_real_one():
    assert fault(_jpeg(_street())) is None
    assert fault(_jpeg(_smeared())) == "smeared"
    assert fault(_jpeg(_in_use())) == "blank"
    assert fault(_jpeg(_raindrops())) == "drops"
    assert fault(b"<html>Access denied</html>") == "unreadable"


PICTURES = {"good": _jpeg(_street()), "drops": _jpeg(_raindrops()), "smeared": _jpeg(_smeared())}


def _camera(id, name, picture, lat=51.5, lon=-0.12):
    return {"id": id, "name": name, "lat": lat, "lon": lon, "available": True, "image_url": f"https://cams.test/{picture}.jpg"}


def _looks(clock=lambda: 0.0):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return PICTURES[url.rsplit("/", 1)[1][:-4]]
    return CameraLooks(fetch=fetch, clock=clock, run=lambda work: None), fetched


def test_a_camera_is_shown_only_once_its_picture_has_been_looked_at_and_is_fine():
    now = [0.0]
    looks, fetched = _looks(lambda: now[0])
    good, wet = _camera("a", "Trafalgar Square", "good"), _camera("b", "Vauxhall Cross", "drops")
    assert looks(good) is None and looks(wet) is None              # asked for, not back yet: not shown
    looks._look("a", good["image_url"])
    looks._look("b", wet["image_url"])
    assert looks(good) is True and looks(wet) is False and looks.why(wet) == "drops"
    assert looks.faulty(wet) and not looks.faulty(good)
    assert fetched == [good["image_url"], wet["image_url"]]
    assert looks(good) is True and len(fetched) == 2                # fresh: not fetched again
    now[0] = 400                                                    # a new picture by now: looked at again,
    looks._run = lambda work: work()                                # the last word kept meanwhile
    assert looks(wet) is False and len(fetched) == 3


def test_a_picture_that_cannot_be_fetched_is_not_shown():
    def fetch(url):
        raise OSError("timed out")
    looks = CameraLooks(fetch=fetch, run=lambda work: work())
    assert looks(_camera("a", "Trafalgar Square", "good")) is False


def test_the_tv_passes_over_a_famous_camera_with_raindrops_on_its_lens():
    noon = datetime(2026, 12, 22, 12, 0, tzinfo=ZoneInfo("Europe/London"))
    wet = _camera("JamCams_00001.04256", "Vauxhall Cross", "drops")
    smeared = _camera("JamCams_00001.06593", "A4 Knightsbridge by Albert Gate", "smeared")
    fine = _camera("JamCams_00001.08750", "Hyde Park Corner/Park Lane", "good")
    looks = CameraLooks(fetch=lambda url: PICTURES[url.rsplit("/", 1)[1][:-4]], run=lambda work: work())
    shown = [s for s in traffic_scenes([], [wet, smeared, fine], noon, looks) if s["kind"] == "camera"]
    assert [s["camera"]["name"] for s in shown] == ["Hyde Park Corner/Park Lane"]
    # Not looked at yet (the first build after a restart): no camera rather than an unseen one.
    waiting = CameraLooks(fetch=lambda url: PICTURES["good"], run=lambda work: None)
    assert [s for s in traffic_scenes([], [wet, fine], noon, waiting) if s["kind"] == "camera"] == []
    # Without a looker (as before), the turn's famous camera.
    assert [s["kind"] for s in traffic_scenes([], [fine], noon)] == ["camera"]
