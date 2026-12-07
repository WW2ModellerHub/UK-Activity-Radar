"""Preview pictures for shared links (WhatsApp, iMessage, X, Facebook).

A link pasted into a chat shows the picture named in the page's og:image.
This draws a 1200 x 630 card for one live train, bus or aircraft from the
same safe facts as the shared page: what it is, where it is going, whether
it is late, roughly where it is. Never coordinates.
"""
from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).resolve().parent / "static" / "fonts"
WIDTH, HEIGHT = 1200, 630
BACKGROUND = (9, 16, 24)
PANEL = (17, 31, 42)
MINT = (84, 215, 165)
WHITE = (238, 247, 245)
GREY = (150, 172, 182)
TONES = {"late": (230, 160, 40), "bad": (226, 80, 80), "good": (84, 215, 165)}
TYPE_WORDS = {"train": "LIVE TRAIN", "bus": "LIVE BUS", "aircraft": "LIVE AIRCRAFT", "sar": "RESCUE AIRCRAFT"}


@lru_cache(maxsize=16)
def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    name = {"regular": "Inter-Regular.otf", "bold": "Inter-Bold.otf", "black": "Inter-ExtraBold.otf"}[weight]
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:  # never fail a preview for want of a font
        return ImageFont.load_default(size)


def _fit(draw: ImageDraw.ImageDraw, text: str, weight: str, size: int, width: int, smallest: int = 28):
    """The largest font (down to ``smallest``) that fits; then trim with an ellipsis."""
    while size > smallest and draw.textlength(text, font=_font(weight, size)) > width:
        size -= 4
    font = _font(weight, size)
    if draw.textlength(text, font=font) <= width:
        return text, font
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…", font


def _place(text) -> str:
    return " ".join(w if any(c.islower() for c in w) else w.capitalize() for w in str(text or "").split())


def running_text(payload: dict) -> tuple[str, str] | None:
    if payload.get("cancelled"):
        return "Cancelled", "bad"
    delay = payload.get("delay_minutes")
    if delay is None:
        return None
    try:
        minutes = round(float(delay))
    except (TypeError, ValueError):
        return None
    if minutes >= 1:
        return f"{minutes} min late", "bad" if minutes >= 15 else "late"
    if minutes <= -1:
        return f"{-minutes} min early", "good"
    return "On time", "good"


_NOT_AN_OPERATOR = re.compile(r"special[- ]interest|^military\b|unknown|private owner", re.I)


def _feet(value) -> float | None:
    try:
        feet = float(value)
    except (TypeError, ValueError):
        return None
    return feet if feet == feet else None


def card_lines(payload: dict) -> dict:
    """The words on the card, from the shared-page facts."""
    if payload.get("type") in {"aircraft", "sar"}:
        # An airport code stays a code: "BFS", not "Bfs".
        origin, destination = (str(payload.get(end) or "") if re.fullmatch(r"[A-Z]{3,4}", str(payload.get(end) or ""))
                               else _place(payload.get(end)) for end in ("origin", "destination"))
    else:
        origin, destination = _place(payload.get("origin")), _place(payload.get("destination"))
    journey = f"{origin} → {destination}" if origin and destination else (f"To {destination}" if destination else "")
    where = payload.get("near") or payload.get("location") or ""
    details = []
    if payload.get("train_class"):
        details.append(payload["train_class"])
    if payload.get("aircraft_model"):
        # "Emirates Airbus A380-800": the airline when it is a real one, not a
        # category such as "Military / special-interest aircraft".
        airline = str(payload.get("operator") or "")
        real = airline and airline != payload.get("name") and not _NOT_AN_OPERATOR.search(airline)
        details.append(f"{airline} {payload['aircraft_model']}" if real else payload["aircraft_model"])
    feet = _feet(payload.get("altitude_ft"))
    if feet is not None:
        # Barometric heights dip below zero on the ground on a high-pressure
        # day: never print a negative height.
        details.append("Near ground level" if feet < 100 else f"{round(feet):,} ft")
    if payload.get("operator") and payload.get("type") != "aircraft":
        details.append(payload["operator"])
    return {
        "eyebrow": str(payload.get("badge") or TYPE_WORDS.get(payload.get("type"), "LIVE")).upper(),
        "title": str(payload.get("name") or "Live activity"),
        "line": journey or where,
        "where": where if journey else "",
        "details": " · ".join(details),
        "running": running_text(payload),
    }


PHOTO_BOX = (600, 40, WIDTH - 40, HEIGHT - 40)    # the right-hand panel when there is a photo


def _paste_photo(image: Image.Image, photo: Image.Image, credit: str) -> None:
    """The whole photo in the right-hand panel, with its credit across the foot.

    Planes and trains are photographed side on, in wide pictures: filling a
    tall panel cut off the nose and tail. A wide photo is shown whole, across
    the panel, over a blurred, darkened copy of itself; a photo about the
    panel's shape fills it.
    """
    from PIL import ImageEnhance, ImageFilter
    x0, y0, x1, y1 = PHOTO_BOX
    box_w, box_h = x1 - x0, y1 - y0
    photo = photo.convert("RGB")
    band = 0 if not credit else (64 if "\n" not in credit else 96)

    def cover(w: int, h: int) -> Image.Image:
        scale = max(w / photo.width, h / photo.height)
        fitted = photo.resize((max(w, round(photo.width * scale)), max(h, round(photo.height * scale))), Image.LANCZOS)
        left, top = (fitted.width - w) // 2, (fitted.height - h) // 2
        return fitted.crop((left, top, left + w, top + h))

    if photo.width / photo.height <= box_w / box_h * 1.15:
        panel = cover(box_w, box_h)
    else:
        panel = cover(box_w // 4, box_h // 4).filter(ImageFilter.GaussianBlur(6)).resize((box_w, box_h), Image.BILINEAR)
        panel = ImageEnhance.Brightness(panel).enhance(0.45)
        shown_h = min(box_h - band, round(box_w * photo.height / photo.width))
        shown = photo.resize((box_w, shown_h), Image.LANCZOS) if shown_h == round(box_w * photo.height / photo.width) \
            else cover(box_w, shown_h)
        panel.paste(shown, (0, max(0, (box_h - band - shown_h) // 2)))
    mask = Image.new("L", (box_w, box_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, box_w, box_h), radius=36, fill=255)
    image.paste(panel, (x0, y0), mask)
    if credit:
        # One line ("Photo: who · licence"), or two when the photo is an
        # example of the type: what it shows, then who took it.
        lines = [line for line in credit.split("\n") if line.strip()][:2]
        band = 64 if len(lines) == 1 else 96
        shade = Image.new("RGBA", (box_w, band), (0, 0, 0, 160))
        image.paste(shade, (x0, y1 - band), Image.composite(shade, Image.new("RGBA", shade.size, (0, 0, 0, 0)),
                                                           mask.crop((0, box_h - band, box_w, box_h))))
        draw = ImageDraw.Draw(image)
        for number, line in enumerate(lines):
            weight = "bold" if len(lines) == 2 and number == 0 else "regular"
            text, font = _fit(draw, line, weight, 20, box_w - 40, smallest=14)
            draw.text((x0 + 20, y1 - band + 32 + number * 34), text, font=font, fill=WHITE, anchor="lm")


def render(payload: dict | None, photo: Image.Image | None = None, credit: str = "") -> bytes:
    """PNG bytes (JPEG with a photo). With no payload, the site's own card.

    A photo (trains: an openly licensed Commons picture of the class) fills
    the right-hand side, with its author and licence on it.
    """
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    # A soft glow top left, like the app.
    for radius in range(520, 0, -20):
        shade = int(9 + 30 * (1 - radius / 520))
        draw.ellipse((-radius + 120, -radius + 40, radius + 120, radius + 40), fill=(9, shade, shade + 8))
    draw.rounded_rectangle((40, 40, WIDTH - 40, HEIGHT - 40), radius=36, fill=PANEL)
    # Brand.
    draw.rounded_rectangle((84, 82, 148, 146), radius=16, fill=MINT)
    draw.text((116, 114), "R", font=_font("black", 38), fill=BACKGROUND, anchor="mm")
    draw.text((168, 114), "UK Activity Radar", font=_font("bold", 32), fill=WHITE, anchor="lm")
    left, width = 84, WIDTH - 168
    if not payload:
        title, font = _fit(draw, "Live UK trains, buses, aircraft and roads", "black", 74, width)
        draw.text((left, 260), title, font=font, fill=WHITE)
        draw.text((left, 372), "One live map. Delays, platforms, rain radar and the unusual.", font=_font("regular", 36), fill=GREY)
        draw.text((left, 500), "See what is moving near you", font=_font("bold", 34), fill=MINT)
        return _png(image)
    lines = card_lines(payload)
    if photo is not None:
        _paste_photo(image, photo, credit)
        draw = ImageDraw.Draw(image)
        width = PHOTO_BOX[0] - 40 - left
    draw.text((left, 196), lines["eyebrow"], font=_font("bold", 30), fill=MINT)
    title, font = _fit(draw, lines["title"], "black", 112 if photo is None else 84, width, smallest=48)
    draw.text((left, 236), title, font=font, fill=WHITE)
    y = 380
    if lines["line"]:
        text, font = _fit(draw, lines["line"], "bold", 46, width, smallest=30)
        draw.text((left, y), text, font=font, fill=WHITE)
        y += 64
    small = " · ".join(x for x in (lines["where"], lines["details"]) if x)
    if small:
        text, font = _fit(draw, small, "regular", 34, width, smallest=24)
        draw.text((left, y), text, font=font, fill=GREY)
    if lines["running"]:
        words, tone = lines["running"]
        chip = _font("bold", 34)
        chip_width = int(draw.textlength(words, font=chip)) + 48
        draw.rounded_rectangle((left, 498, left + chip_width, 556), radius=29, fill=TONES[tone])
        draw.text((left + chip_width / 2, 527), words, font=chip, fill=BACKGROUND, anchor="mm")
    if photo is None:
        draw.text((WIDTH - 84, 527), "Live now · tap to follow", font=_font("bold", 30), fill=MINT, anchor="rm")
        return _png(image)
    return _jpeg(image)


def _jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=86, optimize=True)
    return buffer.getvalue()


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def league_rows(facts: dict) -> list[tuple[str, str, str, str]]:
    """(label, headline, detail, tone) for each fact there is something to say about."""
    rows = []
    worst, best = facts.get("worst_operator"), facts.get("best_operator")
    biggest, stretch, cancelled = facts.get("biggest_delay"), facts.get("worst_stretch"), facts.get("most_cancelled")
    if worst:
        rows.append(("WORST OPERATOR", worst["operator"], f"{worst['late']} of {worst['running']} late", "bad"))
    if biggest:
        to = f" to {biggest['destination']}" if biggest.get("destination") else ""
        rows.append(("BIGGEST DELAY", f"{biggest['train']}{to}", f"{biggest['minutes']} min late", "bad"))
    if stretch:
        rows.append(("WORST STRETCH", f"{stretch['from']} – {stretch['to']}", f"{stretch['late']} trains late", "late"))
    if cancelled:
        rows.append(("MOST CANCELLED", cancelled["operator"], f"{cancelled['cancelled']} cancelled", "bad"))
    if best:
        rows.append(("BEST OPERATOR", best["operator"], f"all {best['running']} on time" if not best["late"] else f"{best['late']} of {best['running']} late", "good"))
    return rows[:4]


def render_league(facts: dict) -> bytes:
    """'UK rail at 19:10': the big on-time figure and up to four rows, as a PNG."""
    on_time = facts.get("percent_on_time")
    return _render_board(
        f"UK RAIL AT {facts.get('clock') or ''}".strip(),
        f"{on_time}%" if on_time is not None else None, "of trains on time",
        f"{facts.get('late', 0):,} of {facts.get('running', 0):,} late", "No trains reporting",
        "activityradar.uk/rail-now", league_rows(facts))


def _more_military(facts: dict) -> bool:
    """Worth its own line: not when the only military aircraft is the star."""
    star = facts.get("star") or {}
    return facts.get("military", 0) > (1 if star.get("military") else 0)


def sky_rows(facts: dict) -> list[tuple[str, str, str, str]]:
    """(label, headline, detail, tone) for the sky card: what each aircraft
    is leads, its callsign goes with the label ("HIGHEST · VAJ96V")."""
    def what(plane: dict) -> str:
        return plane.get("model_name") or plane["name"]    # a name, never a bare code like "GLEX"

    def label(word: str, plane: dict) -> str:
        return f"{word} · {plane['name']}" if what(plane) != plane["name"] else word
    rows = []
    star = facts.get("star")
    if star:
        rows.append((label("STAR OF THE SKY", star), what(star), star.get("badge") or "", "good"))
    if _more_military(facts):
        rows.append(("MILITARY", f"{facts['military']} aircraft in the air", "", "late"))
    highest = facts.get("highest")
    if highest:
        rows.append((label("HIGHEST", highest), what(highest), f"{highest['altitude_ft']:,} ft", "good"))
    fastest = facts.get("fastest")
    if fastest and len(rows) < 4:
        rows.append((label("FASTEST", fastest), what(fastest), f"{fastest['speed_kt']} kt", "good"))
    busiest = facts.get("busiest_airline")
    if busiest and len(rows) < 4:
        rows.append(("BUSIEST AIRLINE", busiest["operator"], f"{busiest['count']} in the air", "good"))
    return rows[:4]


def render_sky(facts: dict) -> bytes:
    """'UK sky at 19:40': aircraft up, and up to four rows, as a PNG."""
    small = " · ".join(x for x in (
        f"{facts['rescue']} rescue flight{'s' if facts['rescue'] != 1 else ''}" if facts.get("rescue") else "",
        f"{facts['rare']} rare jet{'s' if facts['rare'] != 1 else ''}" if facts.get("rare") else "") if x)
    return _render_board(
        f"UK SKY AT {facts.get('clock') or ''}".strip(),
        f"{facts.get('up', 0):,}" if facts.get("up") else None, "aircraft in the air",
        small, "No aircraft reporting", "activityradar.uk/sky-now", sky_rows(facts))


def render_board(board: dict) -> bytes:
    """Any "right now" board from uk_now (roads, floods, weather, the UK) as a PNG."""
    rows = [(r["label"], r["headline"], r["detail"], r["tone"]) for r in board.get("rows") or []]
    return _render_board(board["eyebrow"], board.get("big"), board["big_label"], board.get("small") or "",
                         board["empty"], f"activityradar.uk{board['path']}", rows)


def _render_board(eyebrow: str, big: str | None, big_label: str, small: str, empty: str, url: str,
                  rows: list[tuple[str, str, str, str]]) -> bytes:
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((40, 40, WIDTH - 40, HEIGHT - 40), radius=36, fill=PANEL)
    draw.rounded_rectangle((84, 82, 148, 146), radius=16, fill=MINT)
    draw.text((116, 114), "R", font=_font("black", 38), fill=BACKGROUND, anchor="mm")
    draw.text((168, 114), "UK Activity Radar", font=_font("bold", 32), fill=WHITE, anchor="lm")
    # Never under the rows: a long eyebrow shrinks to the left column.
    eyebrow_text, eyebrow_font = _fit(draw, eyebrow, "bold", 30, 360, smallest=20)
    draw.text((84, 200), eyebrow_text, font=eyebrow_font, fill=MINT, anchor="lm")
    if big is None:
        draw.text((84, 300), empty, font=_font("black", 44), fill=WHITE, anchor="lm")
    else:
        text, font = _fit(draw, big, "black", 120, 360, smallest=72)
        draw.text((84, 300), text, font=font, fill=WHITE, anchor="lm")
        label_text, label_font = _fit(draw, big_label, "bold", 34, 360, smallest=24)
        draw.text((84, 392), label_text, font=label_font, fill=GREY, anchor="lm")
        if small:
            text, font = _fit(draw, small, "regular", 30, 360, smallest=20)
            draw.text((84, 440), text, font=font, fill=GREY, anchor="lm")
    draw.text((84, 548), url, font=_font("bold", 26), fill=MINT, anchor="lm")
    left, right, top = 470, WIDTH - 84, 92
    step = 112 if len(rows) >= 4 else 130
    for number, (label, headline, detail, tone) in enumerate(rows):
        y = top + number * step
        draw.rounded_rectangle((left, y, right, y + step - 14), radius=20, fill=(24, 42, 56))
        draw.rounded_rectangle((left, y, left + 10, y + step - 14), radius=5, fill=TONES[tone])
        draw.text((left + 30, y + 26), label, font=_font("bold", 20), fill=TONES[tone], anchor="lm")
        room = right - left - 54
        if detail:
            detail_text, detail_font = _fit(draw, detail, "bold", 24, room - draw.textlength(label, font=_font("bold", 20)) - 40, smallest=16)
            draw.text((right - 24, y + 26), detail_text, font=detail_font, fill=WHITE, anchor="rm")
        text, font = _fit(draw, headline, "bold", 38, room, smallest=24)
        draw.text((left + 30, y + 66), text, font=font, fill=WHITE, anchor="lm")
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


POST_HEIGHT = 675   # 1200 x 675 is 16:9


def for_post(data: bytes) -> bytes:
    """The card as a picture attached to a post: 16:9, so X shows all of it.

    X shows a single attached picture at up to 16:9 in the timeline and crops
    anything wider from the sides; the 1200 x 630 link-preview shape (1.91:1)
    lost the edges of its words. The same card, with a band above and below.
    """
    card = Image.open(io.BytesIO(data)).convert("RGB")
    canvas = Image.new("RGB", (WIDTH, POST_HEIGHT), BACKGROUND)
    canvas.paste(card, (0, (POST_HEIGHT - card.height) // 2))
    buffer = io.BytesIO()
    if data[:2] == b"\xff\xd8":
        canvas.save(buffer, "JPEG", quality=86, optimize=True)
    else:
        canvas.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()
