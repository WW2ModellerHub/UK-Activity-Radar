"""Guesses from the YouTube chat for the "Which town is this?" photos.

Off until youtube.txt, in this folder, holds two lines:

    key = a YouTube Data API key
    video = the live stream's link or id

The file is read again every minute, so a new stream only needs its link
changed. The key goes to YouTube in a header and is never shown or logged.

YouTube allows a Google project 10,000 units a day. A read of the chat costs 5, and there
are two a question, so a full day is about 7,000. This stops itself at 8,000,
or at the number on an optional "units = 2000" line if the project is shared with
another program. The photos carry on without the chat.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

API = "https://www.googleapis.com/youtube/v3/"
UNITS = 8000
LOOK_AGAIN = 300            # how often to check the video is still live
SAME_PAGE = 120             # one page runs the quiz; another may take over after this long
NAMES = 5
_LINK = re.compile(r"(https?:|www\.|\.(com|co\.uk|net|org|io|ly|gg|tv)\b)", re.I)
# YouTube's own chat filters do the real work: this is a second net for names.
_BLOCKED = re.compile(r"(fuck|shit|cunt|wank|twat|bastard|bollock|nigg|fagg|retard|rape|nazi|hitler)", re.I)


def video_id(text: str) -> str:
    found = re.search(r"(?:v=|youtu\.be/|/live/|/video/|^)([\w-]{11})(?![\w-])", text.strip())
    return found.group(1) if found else ""


def settings(text: str) -> dict:
    pairs = dict(re.findall(r"^\s*(\w+)\s*=\s*(.*?)\s*$", text, re.M))
    pairs = {name.lower(): value.strip("\"'") for name, value in pairs.items()}
    units = pairs.get("units", "")
    return {"key": pairs.get("key", ""), "video": video_id(pairs.get("video", "")), "units": int(units) if units.isdigit() else UNITS}


def guess(text: str, options: list[str]) -> int | None:
    """Which option a message picks: a lone letter, or one town's name. None for ordinary chat."""
    text = " ".join(str(text or "").casefold().split())
    named = [i for i, town in enumerate(options)
             if re.search(rf"\b{re.escape(re.split(r' upon |-on-', town.casefold())[0])}\b", text)]
    if named:
        return named[0] if len(named) == 1 else None
    letter = re.fullmatch(r"(?:(?:it'?s|its|i think|is it|answer|definitely|got to be)\s+)?[!(\"']*([a-c])[)\"'.!?]*", text)
    return "abc".index(letter.group(1)) if letter else None


def name_for_screen(text: str) -> str:
    """A viewer's name fit to show, or nothing."""
    text = "".join(c for c in " ".join(str(text or "").split()).lstrip("@") if c.isprintable())
    if not text or _LINK.search(text) or _BLOCKED.search(re.sub(r"[\W_]", "", text)):
        return ""
    return text if len(text) <= 22 else text[:21].rstrip() + "…"


class Chat:
    def __init__(self, config, scores, say, get=None, now=time.time) -> None:
        self.config, self.file, self.say, self.now = config, scores, say, now
        self._get = get or self._ask
        self._lock = threading.Lock()
        self.key = self.video = ""
        self.units, self.used, self.day = UNITS, 0, ""
        self.chat_id = self.token = None
        self.read_config_at = self.looked_at = -1e9
        self.offset = 0.0               # YouTube's clock less this computer's
        self.messages: dict[str, dict] = {}
        self.page, self.page_at = "", -1e9
        self.scored, self.result = None, {}
        self.told = ""
        self.scores = self._load()

    # --- today's scores, kept across a restart and dropped the next day
    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.now()))

    def _load(self) -> dict:
        try:
            saved = json.loads(self.file.read_text(encoding="utf-8"))
            if saved["day"] == self._today():
                self.used, self.day = int(saved["used"]), str(saved["quota_day"])
                return {"day": saved["day"], "people": dict(saved["people"])}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {"day": self._today(), "people": {}}

    def _save(self) -> None:
        try:
            self.file.parent.mkdir(exist_ok=True)
            self.file.write_text(json.dumps({**self.scores, "used": self.used, "quota_day": self.day}), encoding="utf-8")
        except OSError:
            pass                        # the scores just do not survive a restart

    def tell(self, text: str) -> None:
        if text != self.told:
            self.told = text
            self.say(text)

    # --- YouTube
    def _ask(self, path: str, params: dict) -> tuple[dict, str]:
        request = urllib.request.Request(API + path + "?" + urllib.parse.urlencode(params), headers={"X-Goog-Api-Key": self.key})
        with urllib.request.urlopen(request, timeout=10) as reply:
            return json.loads(reply.read()), reply.headers.get("Date", "")

    def _call(self, path: str, params: dict, cost: int) -> dict | None:
        day = datetime.fromtimestamp(self.now(), timezone.utc) - timedelta(hours=8)     # allowances start again at midnight Pacific
        if day.strftime("%Y-%m-%d") != self.day:
            self.day, self.used = day.strftime("%Y-%m-%d"), 0
        if self.used + cost > self.units:
            self.tell("Chat: today's YouTube allowance is used up. The photos carry on without the chat until about 8 am.")
            return None
        self.used += cost
        try:
            body, date = self._get(path, params)
        except urllib.error.HTTPError as error:
            try:
                reason = json.loads(error.read())["error"]["errors"][0]["reason"]
            except (ValueError, KeyError, IndexError, TypeError, OSError, AttributeError):
                reason = ""
            if reason in ("quotaExceeded", "dailyLimitExceeded"):
                self.used = self.units
            self.chat_id = self.token = None
            self.tell(f"Chat: YouTube answered {error.code}{' ' + reason if reason else ''}. " + (
                "Check the key in youtube.txt." if error.code in (400, 401, 403) and "uota" not in reason else "Trying again later."))
            return None
        except (OSError, ValueError):
            self.tell("Chat: could not reach YouTube. Trying again later.")
            return None
        try:
            self.offset = parsedate_to_datetime(date).timestamp() - self.now()
        except (TypeError, ValueError):
            pass
        return body

    def _connect(self) -> bool:
        now = self.now()
        if now - self.read_config_at >= 60:
            self.read_config_at = now
            try:
                found = settings(self.config.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                found = settings("")
            if (found["key"], found["video"]) != (self.key, self.video):
                self.key, self.video = found["key"], found["video"]
                self.chat_id, self.token, self.looked_at = None, None, -1e9
            self.units = found["units"]
        if not self.key or not self.video:
            self.tell("Chat guessing is off. README.md says how to turn it on." if not self.key else "Chat: youtube.txt needs the stream's link on its video line.")
            return False
        if now - self.looked_at >= LOOK_AGAIN:
            self.looked_at = now
            body = self._call("videos", {"part": "liveStreamingDetails", "id": self.video}, 1)
            if body is None:
                return self.chat_id is not None
            items = body.get("items") or [{}]
            chat = (items[0].get("liveStreamingDetails") or {}).get("activeLiveChatId")
            if chat != self.chat_id:
                self.chat_id, self.token = chat, None
            self.tell("Chat guessing is on." if chat else "Chat: that video is not live, or its chat is turned off. Checking again every 5 minutes.")
        return self.chat_id is not None

    def _read(self) -> bool:
        params = {"part": "snippet,authorDetails", "liveChatId": self.chat_id, "maxResults": 2000}
        if self.token:
            params["pageToken"] = self.token
        body = self._call("liveChat/messages", params, 5)
        if body is None:
            return False
        self.token = body.get("nextPageToken") or self.token
        for item in body.get("items") or []:
            snippet, author = item.get("snippet") or {}, item.get("authorDetails") or {}
            kind = snippet.get("type")
            if kind == "messageDeletedEvent":
                self.messages.pop((snippet.get("messageDeletedDetails") or {}).get("deletedMessageId"), None)
            elif kind == "userBannedEvent":
                who = ((snippet.get("userBannedDetails") or {}).get("bannedUserDetails") or {}).get("channelId")
                self.messages = {i: m for i, m in self.messages.items() if m["who"] != who}
                self.scores["people"].pop(who, None)
            elif kind in ("textMessageEvent", "superChatEvent") and author.get("channelId"):
                try:
                    at = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00")).timestamp()
                except (KeyError, ValueError):
                    continue
                text = (snippet.get("textMessageDetails") or {}).get("messageText") or snippet.get("displayMessage")
                self.messages[item.get("id")] = {"who": author["channelId"], "name": author.get("displayName"), "text": text, "at": at}
        return True

    # --- the quiz
    def quiz(self, page: str, phase: str, start: float, end: float, answer: int, options: list[str]) -> dict:
        """What the page shows about the chat. start and end are this computer's clock, in seconds."""
        with self._lock:
            now = self.now()
            if page != self.page and now - self.page_at < SAME_PAGE:
                return {"on": False}    # a second copy of the page must not score the same viewers twice
            self.page, self.page_at = page, now
            if phase == "end" and self.scored == start:
                return self.result
            if not self._connect():
                return {"on": False}
            if phase == "start":
                return {"on": True}
            if phase == "mid" and self.used > self.units * 0.7:
                return {"on": True}     # running low: keep what is left for the answers
            if not self._read():
                return {"on": False}
            low, high = start + self.offset - 1, end + self.offset
            self.messages = {i: m for i, m in self.messages.items() if m["at"] >= low}
            picks: dict[str, tuple[int, str]] = {}      # each viewer's first guess is the one that counts
            for m in sorted(self.messages.values(), key=lambda m: m["at"]):
                pick = guess(m["text"], options)
                if pick is not None and m["at"] <= high and m["who"] not in picks:
                    picks[m["who"]] = pick, name_for_screen(m["name"])
            count = Counter(pick for pick, _ in picks.values())
            result = {"on": True, "guesses": [count[i] for i in range(len(options))]}
            if phase == "end":
                result.update(self._score(picks, answer))
                self.scored, self.result = start, result
            return result

    def _score(self, picks: dict, answer: int) -> dict:
        if self.scores["day"] != self._today():
            self.scores = {"day": self._today(), "people": {}}
        people = self.scores["people"]
        right = [(who, name) for who, (pick, name) in picks.items() if pick == answer]
        for who, name in right:
            people[who] = [name, people.get(who, ["", 0])[1] + 1]
        self._save()
        names = [name for _, name in right if name][:NAMES]
        best = sorted((p for p in people.values() if p[0]), key=lambda p: -p[1])[:3]
        return {"right": names, "more": len(right) - len(names), "best": best}
