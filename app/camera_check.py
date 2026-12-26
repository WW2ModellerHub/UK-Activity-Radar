"""Is a London traffic camera's picture worth putting on the TV?

TfL's JamCam pictures are often no picture at all. One morning in December,
of 223 cameras in central London:

* seven showed TfL's grey card ("Camera ... in use keeping London moving"),
* ten were smeared: from some row down, the frame is that row again and
  again, vertical stripes of colour where the road should be,
* and Vauxhall Cross, a famous junction the TV shows by name, was a lens
  covered in raindrops.

The screen loads the picture straight from TfL, so the server looks first:
each camera the TV is about to show is fetched in the background (a picture
is about 20 KB) and only one whose latest picture is fine is shown.
"""
from __future__ import annotations

import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import numpy as np
import requests
from PIL import Image

LOOK_EVERY = 300          # TfL puts up a new picture every few minutes
WAITING_AT_MOST = 12      # pictures being fetched at once; more are asked for again next build
MAX_BYTES = 1_000_000

BLANK_SHARE = 0.6         # this much of the frame in one shade of grey: TfL's card, or black
SMEARED_SHARE = 0.02      # a real scene has under 0.01 of these streaks; a smeared one 0.035 and up
DROPS_DETAIL = 30         # raindrops on the lens: fine detail everywhere (Vauxhall Cross 46, scenes 4-40) ...
DROPS_SHAPE = 0.28        # ... with no large shapes behind it (0.22; real scenes 0.38 and up)


def _middle(grey: Image.Image) -> Image.Image:
    """The picture between TfL's caption strips (time and logo above, name below)."""
    w, h = grey.size
    return grey.crop((0, int(h * 0.1), w, int(h * 0.92)))


def _streaks(a: np.ndarray, run: int = 6) -> float:
    """The share of the frame smeared into vertical stripes: unchanged down a
    run of rows, yet different from the column beside it. Sky and smooth
    road are unchanged downwards too, but the same as their neighbours."""
    down = np.abs(np.diff(a, axis=0))
    rows = down.shape[0] - run + 1
    if rows <= 0:
        return 0.0
    still = np.ones((rows, down.shape[1]), bool)
    for k in range(run):
        still &= down[k:k + rows] < 1.0
    across = np.zeros_like(still)
    across[:, :-1] = np.abs(np.diff(a, axis=1))[:rows] > 3
    return float((still & across).mean())


def fault(data: bytes) -> str | None:
    """What is wrong with a camera's picture ("blank", "smeared", "drops",
    "unreadable"), or None when it is worth showing."""
    try:
        picture = Image.open(io.BytesIO(data))
        picture.load()
        middle = _middle(picture.convert("L"))
    except Exception:
        return "unreadable"
    a = np.asarray(middle, dtype=np.float32)
    if a.shape[0] < 24 or a.shape[1] < 24:
        return "unreadable"
    shades = np.bincount((a // 4).astype(np.int64).ravel(), minlength=64)
    if shades.max() / a.size > BLANK_SHARE:
        return "blank"
    if _streaks(a) > SMEARED_SHARE:
        return "smeared"
    detail = float(np.abs(a[1:-1, 1:-1] * 4 - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]).mean())
    coarse = np.asarray(middle.resize((16, 12), Image.BOX), dtype=np.float32)
    shapes = float((np.abs(np.diff(coarse, axis=1)).mean() + np.abs(np.diff(coarse, axis=0)).mean()) / 2)
    if detail > DROPS_DETAIL and shapes / detail < DROPS_SHAPE:
        return "drops"
    return None


OLD_SECONDS = 30 * 60     # a camera that has sent nothing for half an hour is not live


def _too_old(last_modified: str | None, now: datetime | None = None) -> bool:
    try:
        sent = parsedate_to_datetime(last_modified or "")
    except (TypeError, ValueError):
        return False                       # it does not say: take it as it is
    return ((now or datetime.now(timezone.utc)) - sent).total_seconds() > OLD_SECONDS


def _fetch(url: str) -> bytes:
    response = requests.get(url, timeout=(4, 8))
    response.raise_for_status()
    if _too_old(response.headers.get("Last-Modified")):
        raise ValueError("an old picture")
    data = response.content
    if len(data) > MAX_BYTES:
        raise ValueError("picture too big")
    return data


class CameraLooks:
    """``looks(camera)``: True when its latest picture is fine to show, False
    when it is not, None when not looked at yet (it is fetched in the
    background, for a later build). The TV's build never waits on TfL."""

    def __init__(self, fetch=_fetch, clock=time.monotonic, run=None) -> None:
        self._fetch, self._clock = fetch, clock
        self._seen: dict[str, tuple[float, str | None]] = {}
        self._asked: set[str] = set()
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None
        self._run = run           # tests: run the look at once

    @staticmethod
    def _key(camera: dict) -> str:
        return str(camera.get("id") or camera.get("image_url") or "")

    def faulty(self, camera: dict) -> bool:
        """Its last picture was no good (never fetches)."""
        with self._lock:
            got = self._seen.get(self._key(camera))
        return bool(got and got[1])

    def why(self, camera: dict) -> str | None:
        with self._lock:
            got = self._seen.get(self._key(camera))
        return got[1] if got else None

    def __call__(self, camera: dict) -> bool | None:
        key, url = self._key(camera), camera.get("image_url")
        if not key or not url:
            return False
        with self._lock:
            got = self._seen.get(key)
            fresh = got is not None and self._clock() - got[0] < LOOK_EVERY
            ask = not fresh and key not in self._asked and len(self._asked) < WAITING_AT_MOST
            if ask:
                self._asked.add(key)
        if ask:
            self._submit(key, url)
            with self._lock:
                got = self._seen.get(key)
        return None if got is None else got[1] is None

    def _submit(self, key: str, url: str) -> None:
        if self._run is not None:
            self._run(lambda: self._look(key, url))
            return
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tv-cameras")
        self._pool.submit(self._look, key, url)

    def _look(self, key: str, url: str) -> None:
        try:
            found = fault(self._fetch(url))
        except Exception:
            found = "unreachable"
        with self._lock:
            if len(self._seen) > 2000:
                self._seen.clear()
            self._seen[key] = (self._clock(), found)
            self._asked.discard(key)
