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


class _Photo:
    """A stand-in for the Commons thumbnail download."""

    def __init__(self):
        buffer = BytesIO()
        Image.new("RGB", (600, 400), (40, 90, 160)).save(buffer, "JPEG")
        data = buffer.getvalue()
        self.raw = type("Raw", (), {"read": lambda _self, size=-1, decode_content=False: data[:size] if size >= 0 else data})()

    def raise_for_status(self):
        pass


def _plane(**extra):
    from datetime import datetime, timezone

    from app.models import Vehicle
    return Vehicle(id="aircraft:896180", type="aircraft", name="UAE1", lat=51.5, lon=-0.9, aircraft_model="Airbus A380-800",
                   operator="Emirates", source="ADS-B", last_updated=datetime.now(timezone.utc), **extra)


def test_a_plane_card_gets_a_commons_photo_of_its_type_and_says_it_is_an_example(monkeypatch):
    from app import main
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: {"ok": True, "thumbnail_url": "https://upload.example/a380.jpg", "artist": "A Person",
                                                                   "license": "CC BY-SA 2.0", "match_kind": "type_reference"})
    monkeypatch.setattr(main.media_lookup._session, "get", lambda *a, **k: _Photo())
    monkeypatch.setattr(main.planespotters_photos, "lookup", lambda *a, **k: (_ for _ in ()).throw(AssertionError("never Planespotters")))
    photo, credit = main._share_photo(_plane())
    assert photo is not None and photo.size == (600, 400)
    assert credit == "Example of the type, not this aircraft\nPhoto: A Person · CC BY-SA 2.0 · Commons"


def test_a_photo_of_the_exact_plane_carries_only_its_credit(monkeypatch):
    from app import main
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: {"ok": True, "thumbnail_url": "https://upload.example/a6-eua.jpg", "artist": "A Person from Dubai, UAE",
                                                                   "license": "CC BY 4.0", "title": "Emirates A6-EUA at Heathrow"})
    monkeypatch.setattr(main.media_lookup._session, "get", lambda *a, **k: _Photo())
    assert main._share_photo(_plane(vehicle_ref="A6-EUA"))[1] == "Photo: A Person · CC BY 4.0 · Commons"
    # Found by type alone (no registration in the photo): labelled an example.
    assert main._share_photo(_plane())[1].startswith("Example of the type, not this aircraft\n")


def test_search_and_rescue_cards_stay_without_a_photo(monkeypatch):
    from app import main
    from app.models import Vehicle
    called = []
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: called.append(item) or {"ok": True, "thumbnail_url": "x"})
    rescue = Vehicle(id="sar:43c6f1", type="sar", name="RESCUE 100", lat=52.6, lon=-1.4)
    assert main._share_photo(rescue) == (None, "") and not called


def test_a_plane_card_names_a_real_airline_but_not_a_category():
    assert card_lines({"type": "aircraft", "name": "UAE1", "aircraft_model": "Airbus A380-800", "operator": "Emirates"})["details"] == "Emirates Airbus A380-800"
    assert card_lines({"type": "aircraft", "name": "JAKE27", "aircraft_model": "Boeing RC-135 Rivet Joint",
                       "operator": "Military / special-interest aircraft"})["details"] == "Boeing RC-135 Rivet Joint"


def test_an_example_photo_gets_a_two_line_label_on_the_card():
    photo = Image.new("RGB", (800, 500), (200, 30, 30))
    data = render({"type": "aircraft", "name": "UAE1", "aircraft_model": "Airbus A380-800"}, photo,
                  "Example of the type, not this aircraft\nPhoto: A Person · CC BY-SA 2.0 · Wikimedia Commons")
    card = Image.open(BytesIO(data))
    # The label band is taller than a one-line credit: dark at 96 px from the foot.
    assert sum(card.getpixel((900, 630 - 40 - 90))) < sum(card.getpixel((900, 630 - 40 - 130)))


def test_a_card_asks_for_a_sharper_photo_and_falls_back_when_there_is_none(monkeypatch):
    from app import main
    asked = []

    def get(url, **_):
        asked.append(url)
        if "/960px-" in url:
            return type("Missing", (), {"status_code": 400})()
        return _Photo()
    monkeypatch.setattr(main.media_lookup, "lookup", lambda item: {"ok": True, "license": "CC BY 4.0", "match_kind": "type_reference",
                                                                   "thumbnail_url": "https://upload.wikimedia.org/thumb/a/ab/A380.jpg/500px-A380.jpg"})
    monkeypatch.setattr(main.media_lookup._session, "get", get)
    assert main._share_photo(_plane())[0] is not None
    assert [u.rsplit("/", 1)[1] for u in asked] == ["960px-A380.jpg", "500px-A380.jpg"]


def test_a_card_for_a_post_is_16_by_9_so_x_does_not_crop_its_sides():
    from app.share_card import for_post
    png = render(TRAIN)
    post = Image.open(BytesIO(for_post(png)))
    assert post.size == (1200, 675) and post.format == "PNG"
    jpeg = render(TRAIN, Image.new("RGB", (800, 500), (200, 30, 30)), "Photo: A Person · CC BY 4.0 · Commons")
    assert Image.open(BytesIO(for_post(jpeg))).format == "JPEG"
    # The card itself is untouched in the middle: the photo's red is where it was, 22 px lower.
    assert Image.open(BytesIO(for_post(jpeg))).getpixel((900, 322))[0] > 150


def test_airport_codes_stay_codes_and_are_swapped_for_names_when_the_route_is_known(monkeypatch):
    assert card_lines({"type": "aircraft", "name": "EZY72GD", "origin": "BFS", "destination": "BHX"})["line"] == "BFS → BHX"
    from app import main
    monkeypatch.setattr(main, "bus_towns_service", None)
    monkeypatch.setattr(main.flight_route_lookup, "lookup", lambda *a, **k: {"origin": {"name": "Belfast"}, "destination": {"name": "Birmingham"}})
    payload = main._share_payload_for(_plane(origin="BFS", destination="BHX"))
    assert (payload["origin"], payload["destination"]) == ("Belfast", "Birmingham")


def test_a_wide_photo_is_shown_whole_so_the_nose_and_tail_stay_on_the_card():
    # A side-on plane: red nose at the far left, blue tail at the far right.
    photo = Image.new("RGB", (1200, 800), (128, 128, 128))
    photo.paste((220, 20, 20), (0, 300, 40, 500))
    photo.paste((20, 20, 220), (1160, 300, 1200, 500))
    card = Image.open(BytesIO(render({"type": "aircraft", "name": "EZY72GD"}, photo, "Photo: A Person · CC BY 4.0 · Commons")))
    row = [card.getpixel((x, 300)) for x in range(600, 1160)]
    assert any(r > 150 and b < 90 for r, g, b in row[:30])      # the nose, at the left of the panel
    assert any(b > 150 and r < 90 for r, g, b in row[-30:])     # the tail, at the right


def test_an_example_photo_prefers_one_aircraft_flying_to_a_row_of_tails(monkeypatch):
    from app.media import WikimediaLookup

    def page(n, title, description):
        return {"pageid": n, "title": f"File:{title}.jpg", "imageinfo": [{
            "url": f"https://upload.example/{n}.jpg", "thumburl": f"https://upload.example/500px-{n}.jpg", "width": 1200, "height": 800,
            "extmetadata": {"LicenseShortName": {"value": "Public domain"}, "ImageDescription": {"value": description},
                            "Artist": {"value": "A Person"}}}]}

    class Reply:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return {"query": {"pages": [
                page(1, "C-17 Globemaster III tails on the flight line", "Boeing C-17 Globemaster III aircraft parked in a row"),
                page(2, "C-17 Globemaster III in flight", "A Boeing C-17 Globemaster III flying over the base"),
            ]}}
    lookup = WikimediaLookup("https://example.invalid", enabled=True)
    monkeypatch.setattr(lookup._session, "get", lambda *a, **k: Reply())
    found = lookup.reference("aircraft", None, "Boeing C-17 Globemaster III", "RCH244")
    assert found["ok"] and found["title"].endswith("in flight")


def test_an_exact_photo_search_also_prefers_one_aircraft_flying(monkeypatch):
    from datetime import datetime, timezone

    from app.media import WikimediaLookup
    from app.models import Vehicle
    lookup = WikimediaLookup("https://commons.example/api", enabled=False)
    plane = Vehicle(id="aircraft:ae49c2", type="aircraft", name="RCH244", lat=54.6, lon=-6.0,
                    aircraft_model="Boeing C-17 Globemaster III", aircraft_type_code="C17",
                    source="ADS-B", last_updated=datetime.now(timezone.utc))
    query = "Boeing C-17 Globemaster III aircraft"
    tails = lookup._candidate_score(query, "C-17 Globemaster III tails lined up on the flight line.jpg", {}, plane)
    flying = lookup._candidate_score(query, "Boeing C-17 Globemaster III aircraft in flight.jpg", {}, plane)
    assert flying > tails
