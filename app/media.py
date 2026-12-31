from __future__ import annotations

import html
import json
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import requests

from .media_reference import mentions_all, photo_preference, reference_for, shows_the_outside, tidy_title
from .models import Event, Vehicle

# Specials whose stock is unknown: an operator's everyday train would be a
# misleading picture of a steam railtour.
_NO_REFERENCE_TRAIN_SUBTYPES = {"steam", "railtour-special", "heritage", "royal"}


@dataclass
class _CacheItem:
    expires: float
    value: dict[str, Any]


_BAD_TITLE_WORDS = {
    "wreck", "accident", "crash", "disaster", "montparnasse", "newspaper", "poster",
    "map", "diagram", "icon", "logo", "coat of arms", "drawing", "painting", "stamp",
    "advert", "advertisement", "timetable", "ticket", "brochure", "magazine", "book cover",
}

_GENERIC_STOP_WORDS = {
    "the", "and", "for", "with", "from", "train", "bus", "ship", "vessel", "helicopter",
    "aircraft", "railway", "service", "route", "united", "kingdom", "live",
}

_GENERIC_VESSEL_NAMES = {
    "warship", "french warship", "naval vessel", "military vessel", "ship", "vessel",
    "patrol vessel", "specialist vessel", "unknown vessel",
}


def _why(exc: Exception) -> str:
    """'error: HTTPError 429': the kind of failure and, for HTTP, its status."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"error: {type(exc).__name__}" + (f" {status}" if status else "")


def _commercial_commons_licence(meta: dict[str, Any]) -> tuple[str, str | None] | None:
    """Return a display licence only when commercial reuse is explicit.

    Wikimedia hosts files under many different terms.  A file being on
    Commons is not, by itself, enough evidence for a paid product, so missing,
    non-commercial and no-derivatives metadata all fail closed.
    """
    raw = WikimediaLookup._plain(meta.get("LicenseShortName") or meta.get("UsageTerms"))
    if not raw:
        return None
    normalised = re.sub(r"\s+", " ", raw).strip().casefold()
    if any(marker in normalised for marker in ("noncommercial", "non-commercial", "cc nc", "cc-nc", "by-nc", "no derivatives", "no-derivatives", "cc nd", "cc-nd", "by-nd")):
        return None
    allowed = (
        "public domain" in normalised
        or normalised == "pd"
        or "cc0" in normalised
        or "creative commons attribution" in normalised
        or normalised.startswith("cc by")
        or normalised.startswith("cc-by")
    )
    if not allowed:
        return None
    return raw, WikimediaLookup._plain(meta.get("LicenseUrl"))


# Wikimedia serves thumbnails in standard widths and rounds any other request
# up to the next one: 520 or 640 came back as 960 px, four times the pixels a
# phone panel needs. 500 is a standard width.
THUMB_WIDTH = 500
# Only the picture details this code reads. Commons otherwise sends dozens of
# fields per photo (camera, GPS, every category), most of a slow reply.
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
NOT_A_PLACE_PHOTO = re.compile(r"\b(map|maps|diagram|drawing|painting|plan|plaque|logo|ticket|timetable|poster|stamp|model|toy|"
                               r"postcard|engraving|lithograph|interior)\b", re.I)
META_FIELDS = "LicenseShortName|UsageTerms|LicenseUrl|Artist|Credit|ImageDescription|ObjectName|Categories"
# How long a photo of the exact vehicle may hold up an example that is ready.
EXACT_WAIT_SECONDS = 1.2


def _reference_key(query: str) -> str:
    # "v2": examples chosen before photo_preference are chosen again.
    return f"reference|v2|{query}".casefold()


class WikimediaLookup:
    """Conservative free/no-key Wikimedia Commons image lookup.

    The old matcher accepted the first vaguely relevant Commons result, which is
    how a live TD train could end up with an 1895 railway-crash photograph. This
    version prefers returning *no automatic image* to showing a misleading one.
    It still returns a Commons search URL so the user can browse manually.
    """

    def __init__(self, api_url: str, enabled: bool = True) -> None:
        self.api_url = api_url
        self.enabled = enabled
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "UKActivityRadar/1.4.0 (Wikimedia Commons consumer)"})
        self._cache: dict[str, _CacheItem] = {}
        self._lock = threading.RLock()
        self._disk: Path | None = None
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media")
        # Looking ahead runs on its own single worker, so it can never queue
        # in front of a photo someone has just tapped for.
        self._background = ThreadPoolExecutor(max_workers=1, thread_name_prefix="media-ahead")
        # Searches under way, so a second asker waits for the first answer
        # instead of searching again.
        self._inflight: dict[str, threading.Event] = {}
        self._queued: set[tuple] = set()

    # ---- Keeping example photos across restarts --------------------------
    # Example photos (an operator's train, an airline's type) are the same for
    # everyone and change rarely. Every deploy restarts the server, so they
    # are kept on disk and looked up ahead of time for the common operators.
    def use_disk_cache(self, path: Path) -> None:
        self._disk = Path(path)
        try:
            stored = json.loads(self._disk.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        now = time.time()
        with self._lock:
            for key, row in (stored or {}).items():
                if isinstance(row, dict) and row.get("expires", 0) > now and isinstance(row.get("value"), dict):
                    self._cache.setdefault(key, _CacheItem(row["expires"], row["value"]))

    def _save_disk_cache(self) -> None:
        if self._disk is None:
            return
        with self._lock:
            rows = {k: {"expires": v.expires, "value": v.value} for k, v in self._cache.items()
                    if k.startswith("reference|") and v.value.get("ok")}
        try:
            self._disk.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._disk.with_suffix(".tmp")
            temporary.write_text(json.dumps(rows), encoding="utf-8")
            temporary.replace(self._disk)
        except OSError:
            pass

    def warm(self, plans: list[tuple[str, str | None, str | None]]) -> int:
        """Look up example photos ahead of time; returns how many are ready."""
        ready = 0
        for kind, operator, model in plans:
            try:
                ready += bool(self.reference(kind, operator, model).get("ok"))
            except Exception:
                continue
            time.sleep(1.0)  # gentle on Wikimedia
        self._save_disk_cache()
        return ready

    def prefetch(self, plans: list[tuple[str, str | None, str | None, str | None]], limit: int = 16) -> int:
        """Start looking up example photos in the background; returns how many started.

        Called when a list of planes is sent to a phone, so by the time one is
        tapped its photo is usually ready.
        """
        if not self.enabled:
            return 0
        started = 0
        for plan in dict.fromkeys(plans):
            if started >= limit:
                break
            kind, operator, model, callsign = plan
            search = reference_for(kind, operator, model, callsign)
            if not search:
                continue
            key = _reference_key(search["query"])
            with self._lock:
                hit = self._cache.get(key)
                if (hit and hit.expires > time.time()) or key in self._inflight or plan in self._queued or len(self._queued) > 48:
                    continue
                self._queued.add(plan)
            started += 1

            def run(plan=plan):
                try:
                    self.reference(*plan)
                except Exception:
                    pass
                finally:
                    with self._lock:
                        self._queued.discard(plan)
                    self._save_soon()
            self._background.submit(run)
        return started

    @staticmethod
    def query_for(activity: Vehicle | Event) -> str:
        if isinstance(activity, Event):
            if activity.type == "rescue":
                # A photograph of a station or another launch is not evidence
                # of this launch.  Only an exact event-owned media URL should
                # ever be shown for a live RNLI event, and the launch feed does
                # not currently publish one.
                return ""
            # Event imagery is often historic/generic and can be actively
            # misleading, so only rescue events are auto-matched.
            return ""

        if activity.type == "train":
            # Never use transient headcodes or signalling locations as an image
            # query. Without a real unit/vehicle identity an operator-level train
            # photo would look authoritative while possibly being the wrong stock.
            if (activity.vehicle_ref or "").strip():
                return " ".join(x for x in [activity.operator, activity.vehicle_ref, "train"] if x)
            return ""
        if activity.type == "bus":
            if not (activity.vehicle_ref or "").strip():
                return ""
            return " ".join(x for x in [activity.operator, activity.vehicle_ref, "bus"] if x)
        if activity.type == "vessel":
            name = str(activity.name or "").strip()
            # A provider label such as "French warship" is a category, not an
            # identity.  Search by MMSI only in that case; a generic warship
            # photograph must never look like the exact live vessel.
            identity = None if name.casefold() in _GENERIC_VESSEL_NAMES else name
            return " ".join(x for x in [identity, activity.vehicle_ref, "ship"] if x)
        if activity.type in {"sar", "aircraft"}:
            # Prefer the registration because it can identify the exact
            # airframe.  If ADS-B has only resolved a type, a clearly labelled
            # type-reference image is still useful (Apache vs Chinook, etc.)
            # but must never be presented as a photo of this exact aircraft.
            if (activity.vehicle_ref or "").strip():
                return " ".join(x for x in [activity.vehicle_ref, activity.aircraft_model, "aircraft"] if x)
            if (activity.aircraft_model or "").strip():
                return f"{activity.aircraft_model} aircraft"
            return ""
        return ""

    @staticmethod
    def _plain(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, dict):
            value = value.get("value") or value.get("Value")
        if value is None:
            return None
        text = html.unescape(re.sub(r"<[^>]+>", " ", str(value)))
        text = re.sub(r"\s+", " ", text).strip()
        return text or None

    @staticmethod
    def _tokens(value: str) -> set[str]:
        return {
            t for t in re.findall(r"[a-z0-9]{3,}", value.casefold())
            if t not in _GENERIC_STOP_WORDS
        }

    def _candidate_score(self, query: str, title: str, info: dict[str, Any], activity: Vehicle | Event) -> float:
        lower = title.casefold()
        if any(word in lower for word in _BAD_TITLE_WORDS):
            return -100.0
        # Scanned books and documents are not photos (bus 3149 once got a
        # page of a 15th-century atlas whose text contained "3149").
        if lower.endswith((".pdf", ".djvu", ".tif", ".tiff", ".svg", ".webm", ".ogv", ".ogg")):
            return -100.0

        meta = info.get("extmetadata") or {}
        description = " ".join(filter(None, [
            title,
            self._plain(meta.get("ImageDescription")),
            self._plain(meta.get("ObjectName")),
            self._plain(meta.get("Categories")),
        ]))
        hay = description.casefold()

        if isinstance(activity, Vehicle) and activity.type == "train" and not (activity.vehicle_ref or "").strip():
            return -100.0

        # A bus or train photo must say what it is and carry the fleet number
        # as a number on its own (3149, not 31490 or a date).
        if isinstance(activity, Vehicle) and activity.type in {"bus", "train"}:
            ref = str(activity.vehicle_ref or "").strip().casefold()
            words = ("bus", "coach", "double-decker", "double decker", "single-decker") if activity.type == "bus" else (
                "train", "railway", "locomotive", "multiple unit", "class ", "unit ", "dmu", "emu")
            if not any(word in hay for word in words):
                return -100.0
            if ref and not re.search(rf"(?<![0-9a-z]){re.escape(ref)}(?![0-9a-z])", hay):
                return -100.0

        q_tokens = self._tokens(query)
        overlap = len(q_tokens & self._tokens(description))
        score = overlap * 4.0

        # Strong identifiers matter much more than generic words.
        identifiers = []
        if isinstance(activity, Vehicle):
            if activity.type == "train" and not (activity.vehicle_ref or "").strip():
                # Do not let a live headcode stored in ``name`` turn a subtype
                # reference search into an apparent exact-train match.
                identifiers = []
            else:
                identifiers.extend([activity.vehicle_ref, activity.aircraft_model, activity.aircraft_type_code, activity.operator, activity.name])
        else:
            identifiers.append(activity.name)
        for raw in identifiers:
            raw = (raw or "").strip()
            if len(raw) >= 4 and raw.casefold() in hay:
                score += 10.0

        if isinstance(activity, Vehicle) and activity.type == "vessel":
            name = str(activity.name or "").strip().casefold()
            mmsi = str(activity.vehicle_ref or "").strip().casefold()
            exact_name = bool(name and name not in _GENERIC_VESSEL_NAMES and len(name) >= 5 and name in hay)
            exact_mmsi = bool(mmsi and len(mmsi) >= 7 and mmsi in hay)
            if not (exact_name or exact_mmsi):
                return -100.0

        if isinstance(activity, Vehicle):
            if activity.type == "vessel" and any(x in hay for x in ("ship", "vessel", "boat")):
                score += 2.0
            elif activity.type == "sar" and any(x in hay for x in ("helicopter", "coastguard", "rescue")):
                score += 2.0
            elif activity.type == "aircraft" and any(x in hay for x in ("aircraft", "aeroplane", "fighter", "helicopter")):
                score += 2.0
            elif activity.type == "bus" and "bus" in hay:
                score += 2.0
            elif activity.type == "train" and any(x in hay for x in ("train", "railway", "locomotive", "multiple unit")):
                score += 2.0
            # One aircraft or train on the move, not a row of tails or a cockpit.
            if activity.type in {"aircraft", "sar", "train"}:
                score += photo_preference(description)

        return score

    def lookup(self, activity: Vehicle | Event) -> dict[str, Any]:
        wants_example = (
            isinstance(activity, Vehicle) and self.enabled
            and not (activity.type == "train" and str(activity.cool_subtype or "") in _NO_REFERENCE_TRAIN_SUBTYPES)
        )
        if not wants_example:
            return self._lookup_exact(activity)

        def example() -> dict[str, Any]:
            try:
                return self.reference(activity.type, activity.operator, activity.aircraft_model, activity.name,
                                      route=activity.route if activity.type == "bus" else None)
            except Exception:
                return {"ok": False}
        # The exact vehicle and the example are looked up side by side, not
        # one after the other: a miss on the first no longer doubles the wait.
        exact_future = self._pool.submit(self._lookup_exact, activity)
        found = example()
        if found.get("ok"):
            # An example is ready: wait only briefly for the exact vehicle.
            # A slow search carries on and is remembered for next time.
            try:
                exact = exact_future.result(timeout=EXACT_WAIT_SECONDS)
            except FutureTimeout:
                self._save_soon()
                return found
            except Exception:
                exact = {"ok": False}
            # Only a photo of this very aircraft or train beats the example: a
            # type photo from the exact search skips the one-vehicle, in-flight
            # preference (a C-17 once got a row of tails).
            if exact.get("ok") and exact.get("match_kind") != "type_reference":
                return exact
            self._save_soon()
            return found
        return exact_future.result()

    def _save_soon(self) -> None:
        # Writing the file for every new example is cheap but needless; once a
        # minute is plenty.
        now = time.time()
        if now - getattr(self, "_saved_at", 0) > 60:
            self._saved_at = now
            self._pool.submit(self._save_disk_cache)

    def reference(self, kind: str, operator: str | None = None, model: str | None = None,
                  callsign: str | None = None, route: str | None = None) -> dict[str, Any]:
        """An example photo of this operator's vehicles or this aircraft type."""
        plan = reference_for(kind, operator, model, callsign, route)
        if not self.enabled or not plan:
            return {"ok": False, "reason": "no_reference" if self.enabled else "disabled"}
        steps, step = [], plan
        while step:  # the plan, then each fallback in turn
            steps.append(step)
            step = step.get("fallback")
        value: dict[str, Any] = {"ok": False}
        for step in steps:
            key = _reference_key(step["query"])
            cached = self._cached_or_claim(key)
            if cached is not None:
                value = cached
                if value.get("ok"):
                    return value
                continue
            try:
                value = self._search_reference(step)
            except Exception:
                self._release(key)
                raise
            with self._lock:
                self._cache[key] = _CacheItem(time.time() + (24 * 3600 if value.get("ok") else 3 * 3600), value)
            self._release(key)
            if value.get("ok"):
                return value
        return value

    def place(self, query: str, require: list, article: str | None = None) -> dict[str, Any]:
        """An openly licensed photo of a named landmark, kept for a day: the
        lead photo of its Wikipedia article, else the best Commons search hit."""
        if not self.enabled:
            return {"ok": False, "reason": "disabled"}
        key = "place:" + _reference_key(article or query)
        cached = self._cached_or_claim(key)
        if cached is not None:
            return cached
        # Each step on its own: Wikipedia refusing still leaves the Commons search.
        reasons, value = [], {"ok": False}
        for step in ([lambda: self._article_photo(article)] if article else []) + [lambda: self._search_place(query, require)]:
            try:
                value = step()
            except Exception as exc:
                value = {"ok": False, "reason": _why(exc), "error": True}
            if value.get("ok"):
                break
            reasons.append(value.get("reason") or "no_photo")
        if not value.get("ok"):
            value = {"ok": False, "reason": " / ".join(reasons), "error": value.get("error", False)}
        # A photo is kept for a day, a miss for three hours, and an error ten
        # minutes: soon enough to try again, never a request every scene.
        keep = 24 * 3600 if value.get("ok") else 600 if value.get("error") else 3 * 3600
        with self._lock:
            self._cache[key] = _CacheItem(time.time() + keep, value)
        self._release(key)
        return value

    def _article_photo(self, article: str) -> dict[str, Any]:
        """The photo at the top of a Wikipedia article: chosen by people to show
        the place itself. Its licence is checked on Commons like any other."""
        response = self._session.get(WIKIPEDIA_API, timeout=(1.25, 3.0), params={
            "action": "query", "prop": "pageimages", "piprop": "name", "titles": article,
            "redirects": 1, "format": "json", "formatversion": 2})
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or []
        name = pages[0].get("pageimage") if pages else None
        if not name:
            return {"ok": False, "reason": "no_article_photo"}
        response = self._session.get(self.api_url, timeout=(1.25, 3.0), params={
            "action": "query", "titles": f"File:{name}", "prop": "imageinfo", "iiprop": "url|extmetadata|size",
            "iiextmetadatafilter": META_FIELDS, "iiurlwidth": THUMB_WIDTH, "format": "json", "formatversion": 2})
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or []
        infos = (pages[0].get("imageinfo") or []) if pages else []
        if not infos:                      # a non-free picture kept on Wikipedia, not Commons
            return {"ok": False, "reason": "article_photo_not_on_commons"}
        return self._payload(article, 0.0, pages[0], infos[0], name.rsplit(".", 1)[0].replace("_", " "))

    def _search_place(self, query: str, require: list) -> dict[str, Any]:
        """Search Commons for the landmark. The vehicle filters do not fit a
        place (a viaduct photo may well mention a sign or a window): only maps,
        drawings, plaques and the like are left out, by title and description."""
        best = None
        for page, info, title in self._search(query, limit=12):
            meta = info.get("extmetadata") or {}
            said = f"{title} {self._plain(meta.get('ImageDescription')) or ''}"
            if NOT_A_PLACE_PHOTO.search(said):
                continue
            if not mentions_all(" ".join(filter(None, [said, self._plain(meta.get("Categories"))])), require):
                continue
            score = len(self._tokens(query) & self._tokens(title)) * 4
            width, height = info.get("width") or 0, info.get("height") or 0
            if width and height and width >= height:
                score += 2
            if best is None or score > best[0]:
                best = (score, page, info, title)
        if not best:
            return {"ok": False, "query": query, "reason": "no_confident_match"}
        return self._payload(query, 0.0, best[1], best[2], best[3])

    def _cached_or_claim(self, key: str) -> dict[str, Any] | None:
        """The cached answer; else wait for a search already under way; else claim it."""
        while True:
            with self._lock:
                hit = self._cache.get(key)
                if hit and hit.expires > time.time():
                    return hit.value
                waiting = self._inflight.get(key)
                if waiting is None:
                    self._inflight[key] = threading.Event()
                    return None
            if not waiting.wait(timeout=3.0):
                return {"ok": False, "reason": "lookup_slow"}
            with self._lock:
                hit = self._cache.get(key)
                if hit and hit.expires > time.time():
                    return hit.value
            # The other search failed without an answer: try again ourselves.

    def _release(self, key: str) -> None:
        with self._lock:
            done = self._inflight.pop(key, None)
        if done is not None:
            done.set()

    def _search_reference(self, step: dict[str, Any]) -> dict[str, Any]:
        value = {"ok": False, "query": step["query"], "reason": "no_confident_match",
                 "search_url": f"https://commons.wikimedia.org/w/index.php?search={quote(step['query'])}"}
        best = None
        for page, info, title in self._search(step["query"], limit=12):
            meta = info.get("extmetadata") or {}
            text = " ".join(filter(None, [title, self._plain(meta.get("ImageDescription")),
                                          self._plain(meta.get("ObjectName")), self._plain(meta.get("Categories"))]))
            if any(word in text.casefold() for word in _BAD_TITLE_WORDS) or not mentions_all(text, step["require"]):
                continue
            if any(word in text.casefold() for word in step.get("exclude") or ()):
                continue
            if not shows_the_outside(f"{title} {self._plain(meta.get('ImageDescription')) or ''}"):
                continue
            # Prefer photos named for exactly this (title words), then wide ones.
            score = len(self._tokens(step["query"]) & self._tokens(title)) * 4 + photo_preference(text)
            width, height = info.get("width") or 0, info.get("height") or 0
            if width and height and width >= height:
                score += 2
            if best is None or score > best[0]:
                best = (score, page, info, title)
        if best:
            _, page, info, title = best
            value = self._payload(step["query"], 0.0, page, info, title)
            if value.get("ok"):
                value.update({"match_kind": "type_reference", "reference_label": step["label"]})
        return value

    def _search(self, query: str, limit: int = 8) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
        params = {
            "action": "query", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": 6, "gsrlimit": limit, "prop": "imageinfo",
            "iiprop": "url|extmetadata|size", "iiextmetadatafilter": META_FIELDS, "iiurlwidth": THUMB_WIDTH, "format": "json", "formatversion": 2,
        }
        response = self._session.get(self.api_url, params=params, timeout=(1.25, 3.0))
        if getattr(response, "status_code", 200) == 429:
            # Commons limits bursts; one short wait usually clears it.
            try:
                wait = min(float(response.headers.get("Retry-After") or 1), 1.5)
            except (TypeError, ValueError):
                wait = 1.0
            time.sleep(max(wait, 0.3))
            response = self._session.get(self.api_url, params=params, timeout=(1.25, 3.0))
        response.raise_for_status()
        out = []
        for page in (response.json().get("query") or {}).get("pages") or []:
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            if _commercial_commons_licence(info.get("extmetadata") or {}) is None:
                continue
            if not (info.get("thumburl") or info.get("url")):
                continue
            out.append((page, info, str(page.get("title") or "").replace("File:", "").strip()))
        return out

    def _payload(self, query: str, score: float, page: dict[str, Any], info: dict[str, Any], title: str) -> dict[str, Any]:
        meta = info.get("extmetadata") or {}
        licence = _commercial_commons_licence(meta)
        if licence is None:
            return {"ok": False, "query": query, "reason": "commercial_licence_unavailable"}
        licence_name, licence_url = licence
        page_id = page.get("pageid")
        return {
            "ok": True,
            "query": query,
            "confidence": round(score, 1),
            "title": tidy_title(title),
            "thumbnail_url": info.get("thumburl") or info.get("url"),
            "original_url": info.get("url"),
            "page_url": f"https://commons.wikimedia.org/?curid={page_id}" if page_id else info.get("descriptionurl"),
            "artist": self._plain(meta.get("Artist")),
            "credit": self._plain(meta.get("Credit")),
            "license": licence_name,
            "license_url": licence_url,
            "search_url": f"https://commons.wikimedia.org/w/index.php?search={quote(query)}",
            "source": "Wikimedia Commons",
        }

    def _lookup_exact(self, activity: Vehicle | Event) -> dict[str, Any]:
        query = self.query_for(activity).strip()
        if not self.enabled or not query:
            suppress_fallback = (
                (isinstance(activity, Event) and activity.type == "rescue")
                or (
                    isinstance(activity, Vehicle)
                    and activity.type == "train"
                    and not (activity.vehicle_ref or "").strip()
                )
            )
            fallback_query = "" if suppress_fallback else " ".join(
                x for x in [getattr(activity, "name", None), getattr(activity, "operator", None), getattr(activity, "type", None)] if x
            ).strip()
            return {
                "ok": False,
                "query": query or fallback_query,
                "search_url": f"https://commons.wikimedia.org/w/index.php?search={quote(fallback_query)}" if fallback_query else None,
                "reason": "event_specific_media_unavailable" if isinstance(activity, Event) and activity.type == "rescue" else ("insufficient_identity" if self.enabled else "disabled"),
            }

        key = f"{getattr(activity, 'id', '')}|{query}".casefold()
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit.expires > time.time():
                return hit.value

        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": 6,
            # Eight strong candidates are enough for the conservative matcher
            # and noticeably reduce Commons response and metadata time.
            "gsrlimit": 8,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiextmetadatafilter": META_FIELDS,
            "iiurlwidth": THUMB_WIDTH,
            "format": "json",
            "formatversion": 2,
        }
        response = self._session.get(self.api_url, params=params, timeout=(1.25, 3.0))
        response.raise_for_status()
        pages = ((response.json().get("query") or {}).get("pages") or [])

        ranked: list[tuple[float, dict[str, Any], dict[str, Any], str]] = []
        for page in pages:
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            licence = _commercial_commons_licence(info.get("extmetadata") or {})
            if licence is None:
                continue
            thumb = info.get("thumburl") or info.get("url")
            if not thumb:
                continue
            title = str(page.get("title") or "").replace("File:", "").strip()
            ranked.append((self._candidate_score(query, title, info, activity), page, info, title))

        ranked.sort(key=lambda row: row[0], reverse=True)
        chosen = ranked[0] if ranked and ranked[0][0] >= 8.0 else None

        if chosen is None:
            value = {
                "ok": False,
                "query": query,
                "search_url": f"https://commons.wikimedia.org/w/index.php?search={quote(query)}",
                "reason": "no_confident_match",
            }
        else:
            score, page, info, title = chosen
            meta = info.get("extmetadata") or {}
            licence = _commercial_commons_licence(meta)
            if licence is None:  # Defensive: ranked candidates already filter this.
                return {"ok": False, "query": query, "reason": "commercial_licence_unavailable"}
            licence_name, licence_url = licence
            page_id = page.get("pageid")
            page_url = f"https://commons.wikimedia.org/?curid={page_id}" if page_id else info.get("descriptionurl")
            value = {
                "ok": True,
                "query": query,
                "confidence": round(score, 1),
                "title": title,
                "thumbnail_url": info.get("thumburl") or info.get("url"),
                "original_url": info.get("url"),
                "page_url": page_url,
                "artist": self._plain(meta.get("Artist")),
                "credit": self._plain(meta.get("Credit")),
                "license": licence_name,
                "license_url": licence_url,
                "search_url": f"https://commons.wikimedia.org/w/index.php?search={quote(query)}",
                "source": "Wikimedia Commons",
            }
            if isinstance(activity, Vehicle) and activity.type in {"sar", "aircraft"}:
                registration = str(activity.vehicle_ref or "").strip().casefold()
                metadata_text = " ".join(filter(None, [title, self._plain((info.get("extmetadata") or {}).get("ImageDescription"))])).casefold()
                value["match_kind"] = "exact_airframe" if registration and registration in metadata_text else "type_reference"
            elif isinstance(activity, Vehicle) and activity.type == "train":
                vehicle_ref = str(activity.vehicle_ref or "").strip().casefold()
                metadata_text = " ".join(filter(None, [
                    title,
                    self._plain((info.get("extmetadata") or {}).get("ImageDescription")),
                    self._plain((info.get("extmetadata") or {}).get("ObjectName")),
                ])).casefold()
                value["match_kind"] = "exact_vehicle" if vehicle_ref and vehicle_ref in metadata_text else "type_reference"
            elif isinstance(activity, Vehicle) and activity.type == "vessel":
                value["match_kind"] = "exact_vessel"

        with self._lock:
            self._cache[key] = _CacheItem(time.time() + 6 * 3600, value)
        return value


def wrong_livery(item, found: dict) -> bool:
    """A military aircraft is a civil airliner's type in air-force colours:
    an RAF Voyager is an A330 but a Thomas Cook A330 is no picture of it.
    For those, only a photo of the very airframe."""
    if found.get("match_kind") == "exact_airframe":
        return False
    from .tv import _flag
    return _flag(item) == "m"
