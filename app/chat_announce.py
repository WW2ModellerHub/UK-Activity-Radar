"""@activityRadar in its own live chat: a line about each exciting thing the
screen has found (a test train on the move, an A380 or a military jet, a long
queue to land at Heathrow, steam on the main line, breaking news), with the
command that follows it, so viewers learn the commands by seeing them used.

The channel's pick also goes on screen next, in the "From the chat" list as
its own request (``track``), unless viewers' requests are already waiting:
they always come first.

Paced to stay well inside YouTube's quota (a chat message costs 50 of the
day's 10,000 units, and reading the chat all day takes about 7,800): one line
every 15 minutes at most (5 for breaking news), the same train or plane not
again for 3 hours, and at most ``per_day`` (default 24) in any 24 hours. The
log of what was posted is kept on disk, so a restart (every deploy) neither
repeats a line nor resets the count.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

GAP = 15 * 60                 # between lines
BREAKING_GAP = 5 * 60         # breaking news may follow sooner
REPEAT = 3 * 3600             # the same train, plane or place not again for this long
PER_DAY = 24                  # 1,200 quota units
SETTLE = 10 * 60              # after a start, nothing for this long: the feed fills, the chat is read
LIMIT = 200                   # YouTube's longest chat message
LANDINGS = 9                  # a queue worth a line
RAIN_LATE = 5                 # trains late in the rain worth a line


def _stat(scene: dict, label: str) -> str:
    return str(next((s.get("value") for s in scene.get("stats") or [] if s.get("label") == label), "") or "").strip()


def _count(text: str) -> int:
    digits = re.sub(r"[^\d]", "", str(text or ""))
    return int(digits) if digits else 0


def _fit(head: str, tail: str) -> str:
    """The line, cut down in its first part (never the command) to fit."""
    head = re.sub(r"\s+", " ", head).strip().rstrip(".")
    room = LIMIT - len(tail) - 2
    if len(head) > room:
        head = head[:room - 1].rsplit(" ", 1)[0].rstrip(",:;") + "…"
    return f"{head}. {tail}"


def pick(scene: dict) -> dict | None:
    """What to say about a scene, if it is exciting enough:
    {"subject", "text", "what", "value", "breaking"}; None for the everyday
    (trains late around a city, the buses, a fact)."""
    if scene.get("request") or scene.get("help"):
        return None                  # a viewer's own request, or the card about commands
    why = str(scene.get("why") or "").strip()
    kind = scene.get("kind")
    callsign = _stat(scene, "callsign")
    headcode = _stat(scene, "headcode")
    place = str(scene.get("place") or "").strip()
    if scene.get("breaking"):
        title = str(scene["breaking"]).strip()
        if callsign:
            tail = f"Type !plane {callsign} to follow it."
        elif headcode:
            tail = f"Type !train {headcode} to follow it."
        else:
            tail = "It's on the screen now."
        detail = why if why and why.lower() != title.lower() else ""
        return {"subject": f"breaking:{scene.get('key')}", "text": _fit(f"⚠️ {title}{': ' + detail if detail else ''}", tail),
                "what": None, "value": "", "breaking": True}
    if kind == "planes" and callsign and not callsign.strip("0"):
        return None
    if kind == "planes" and callsign:
        height = _stat(scene, "altitude")
        return {"subject": f"plane:{callsign}", "text": _fit(f"✈️ {why}{', ' + height if height else ''}", f"Type !plane {callsign} to follow it on the map."),
                "what": "plane", "value": callsign, "breaking": False}
    if kind == "rare" and headcode:
        return {"subject": f"train:{headcode}", "text": _fit(f"🚆 {why}", f"Type !train {headcode} to follow it."),
                "what": "train", "value": headcode, "breaking": False}
    if kind == "special" and re.search(r"\bsteam\b", why, re.I):
        return {"subject": f"steam:{headcode or scene.get('key')}", "text": _fit(f"🚂 {why}", "Type !steam to see it."),
                "what": "steam", "value": "", "breaking": False}
    if kind == "landings" and place and _count(_stat(scene, "on the way in")) >= LANDINGS:
        return {"subject": f"landings:{place}", "text": _fit(f"🛬 {why} right now", f"Type !show {place} to watch them come in."),
                "what": "show", "value": place, "breaking": False}
    if kind == "rain" and place and _count(_stat(scene, "trains late")) >= RAIN_LATE:
        late = _count(_stat(scene, "trains late"))
        return {"subject": f"rain:{place}", "text": _fit(f"🌧️ {why}, with {late} trains running late", f"Type !weather {place} for more."),
                "what": "weather", "value": place, "breaking": False}
    return None


OWN_NAME = "UK Activity Radar"    # how the channel's own pick shows in "From the chat"
TOKEN_URL = "https://oauth2.googleapis.com/token"
POST_URL = "https://www.googleapis.com/youtube/v3/liveChat/messages"


class ChatPoster:
    """Posts to a live chat as the channel, with an OAuth refresh token for
    the youtube.force-ssl scope (an API key can only read). The access token
    is fetched when needed and kept until a minute before it runs out.
    Errors carry the status code only: never the token or the secret."""

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, post=None, clock=time.monotonic) -> None:
        self._id, self._secret, self._refresh = client_id, client_secret, refresh_token
        self._post = post or self._http
        self._clock = clock
        self._token: str | None = None
        self._expires = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._id and self._secret and self._refresh)

    @staticmethod
    def _http(url: str, *, data=None, json_body=None, headers=None, params=None) -> tuple[int, dict]:
        import requests
        response = requests.post(url, data=data, json=json_body, headers=headers, params=params, timeout=15)
        try:
            body = response.json()
        except ValueError:
            body = {}
        return response.status_code, body

    def _access(self) -> str:
        if self._token and self._clock() < self._expires:
            return self._token
        status, body = self._post(TOKEN_URL, data={"client_id": self._id, "client_secret": self._secret,
                                                   "refresh_token": self._refresh, "grant_type": "refresh_token"})
        if status != 200 or not body.get("access_token"):
            raise PostError(status, "token")
        self._token = body["access_token"]
        self._expires = self._clock() + max(60, int(body.get("expires_in") or 3600) - 60)
        return self._token

    def post(self, chat_id: str, text: str) -> str:
        """The line in the chat; its message id."""
        message = {"snippet": {"liveChatId": chat_id, "type": "textMessageEvent",
                               "textMessageDetails": {"messageText": text[:LIMIT]}}}
        for attempt in (1, 2):
            status, body = self._post(POST_URL, params={"part": "snippet"}, json_body=message,
                                      headers={"Authorization": f"Bearer {self._access()}"})
            if status == 401 and attempt == 1:       # the token ran out early: a new one, once
                self._token = None
                continue
            if status != 200:
                raise PostError(status, "chat post")
            return str(body.get("id") or "")
        raise PostError(401, "chat post")


class PostError(RuntimeError):
    def __init__(self, status: int, what: str) -> None:
        super().__init__(f"YouTube {what} answered {status}")
        self.status = status


class Announcer:
    """Chooses the next line from the TV's scenes, when one is due."""

    def __init__(self, path: Path | str | None = None, per_day: int = PER_DAY, clock=time.time) -> None:
        self.path = Path(path) if path else None
        self.per_day = max(0, int(per_day))
        self._clock = clock
        self._started = clock()
        self._lock = threading.Lock()
        self._scenes: list[dict] = []
        self.log: list[dict] = []           # [{"at", "subject", "text"}], the last day's
        if self.path:
            try:
                self.log = [e for e in json.loads(self.path.read_text()) if isinstance(e, dict) and "at" in e]
            except (OSError, ValueError):
                self.log = []

    def offer(self, scenes: list[dict]) -> None:
        """The TV's latest scenes (each feed build hands them over)."""
        with self._lock:
            self._scenes = list(scenes or [])

    def due(self) -> dict | None:
        """The line to post now, or None: the best exciting scene not said
        lately, if the gap since the last line has passed and the day's
        allowance isn't used up."""
        now = self._clock()
        with self._lock:
            scenes = list(self._scenes)
        if now - self._started < SETTLE:
            return None
        day = [e for e in self.log if now - e["at"] < 86400]
        if len(day) >= self.per_day:
            return None
        last = max((e["at"] for e in day), default=-1e12)
        said = {e["subject"] for e in day if now - e["at"] < REPEAT}
        found = [p for p in (pick(s) | {"score": s.get("score") or 0} for s in scenes if pick(s)) if p["subject"] not in said]
        found.sort(key=lambda p: (not p["breaking"], -p["score"]))
        for p in found:
            if now - last >= (BREAKING_GAP if p["breaking"] else GAP):
                return p
        return None

    def posted(self, line: dict) -> None:
        """It went out: kept in the log (and on disk), so it isn't said again."""
        now = self._clock()
        self.log = [e for e in self.log if now - e["at"] < 86400] + [{"at": now, "subject": line["subject"], "text": line["text"]}]
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.log))
                tmp.replace(self.path)
            except OSError:
                pass

    def today(self) -> int:
        now = self._clock()
        return sum(1 for e in self.log if now - e["at"] < 86400)
