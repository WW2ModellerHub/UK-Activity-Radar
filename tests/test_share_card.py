from io import BytesIO

from PIL import Image

from app.share_card import card_lines, render


TRAIN = {"type": "train", "name": "1S57", "origin": "London Euston", "destination": "Glasgow Central",
         "near": "Near Stafford", "train_class": "Class 390 Pendolino", "operator": "Avanti West Coast", "delay_minutes": 6}


def test_a_train_card_says_what_the_train_is_and_where():
    lines = card_lines(TRAIN)
    assert lines["line"] == "London Euston → Glasgow Central"
    assert lines["where"] == "Near Stafford"
    assert lines["details"].startswith("Class 390 Pendolino")
    assert lines["running"] == ("6 min late", "late")


def test_a_card_with_a_photo_is_a_jpeg_of_the_right_size():
    photo = Image.new("RGB", (800, 500), (200, 30, 30))
    data = render(TRAIN, photo, "Photo: Jane Smith · CC BY-SA 4.0 · Wikimedia Commons")
    assert data[:2] == b"\xff\xd8"
    card = Image.open(BytesIO(data))
    assert card.size == (1200, 630)
    red = card.getpixel((900, 300))
    assert red[0] > 150 and red[1] < 90          # the photo fills the right-hand side


def test_a_card_without_a_photo_stays_a_png():
    data = render({"type": "aircraft", "name": "RAZOR11", "aircraft_model": "Eurofighter Typhoon", "altitude_ft": 18000, "near": "Near Hinckley"})
    assert data[:4] == b"\x89PNG"


def test_aircraft_photos_are_never_copied_into_a_card(monkeypatch):
    from app import main
    from app.models import Vehicle
    called = []
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: called.append(item) or {"ok": True, "thumbnail_url": "x"})
    plane = Vehicle(id="aircraft:43c6f1", type="aircraft", name="RAZOR11", lat=52.6, lon=-1.4)
    assert main._share_photo(plane) == (None, "") and not called
