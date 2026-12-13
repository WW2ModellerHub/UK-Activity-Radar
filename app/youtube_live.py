"""YouTube Live for the TV screen: how many are watching, and the chat.

One background poller for the whole server, however many screens there are,
paced to stay inside YouTube Data API's free 10,000 units a day:

* the live video's details (1 unit) every minute: viewers, and the chat's id;
* the chat (5 units) every 75 seconds, from where the last call left off;
* only with no live video known, a search of the channel for one (100 units)
  every 30 minutes.

That is under 7,500 units for a day spent live. The key is only ever sent to
YouTube; errors keep the status code, never the address (which holds the key).
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

API = "https://www.googleapis.com/youtube/v3"
VIDEO_EVERY = 60
CHAT_EVERY = 75
SEARCH_EVERY = 1800
KEEP = 8                  # chat messages held for the screen
_LINK = re.compile(r"(https?://\S+|www\.\S+|\S+\.(com|co\.uk|net|org|io|ly|gg|tv)\S*)", re.I)
# A short list of words never shown on the stream. YouTube's own filters (hold
# potentially inappropriate messages, blocked words) do the real work.
_BLOCKED = re.compile(r"\b(fuck\w*|shit\w*|cunt\w*|wank\w*|twat\w*|bastard\w*|bollock\w*|nigg\w*|fag\w*|retard\w*)\b", re.I)


def clean(text: str, limit: int = 140) -> str | None:
    """Chat text fit for the screen: no links, no blocked words, not too long; None to skip it."""
    text = " ".join(str(text or "").split())
    if not text or _LINK.search(text) or _BLOCKED.search(text):
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class YouTubeLive:
    def __init__(self, api_key: str, video_id: str = "", channel_id: str = "", chat_on_screen: bool = True,
                 fetch=None, clock=time.monotonic) -> None:
        self.api_key, self.channel_id, self.chat_on_screen = api_key, channel_id, chat_on_screen
        self.fixed_video = video_id
        self.video_id = video_id or None
        self.chat_id: str | None = None
        self.live = False
        self.viewers: int | None = None
        self.chat: deque[dict] = deque(maxlen=KEEP)
        self.page_token: str | None = None
        self.error: str | None = None
        self._fetch = fetch or self._get
        self._clock = clock
        self._next = {"video": 0.0, "chat": 0.0, "search": 0.0}
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.api_key and (self.fixed_video or self.channel_id))

    def _get(self, path: str, params: dict) -> dict:
        import requests
        response = requests.get(f"{API}/{path}", params={**params, "key": self.api_key}, timeout=15)
        if response.status_code != 200:
            raise RuntimeError(f"YouTube {path} answered {response.status_code}")
        return response.json()

    # --- one round of polling; the thread calls this every few seconds
    def step(self) -> None:
        now = self._clock()
        try:
            if not self.video_id and self.channel_id and now >= self._next["search"]:
                self._next["search"] = now + SEARCH_EVERY
                self._find_live_video()
            if self.video_id and now >= self._next["video"]:
                self._next["video"] = now + VIDEO_EVERY
                self._read_video()
            if self.chat_on_screen and self.chat_id and now >= self._next["chat"]:
                self._next["chat"] = now + CHAT_EVERY
                self._read_chat()
            self.error = None
        except Exception as exc:                      # the class name and status only: the URL holds the key
            self.error = str(exc)[:120] if isinstance(exc, RuntimeError) else type(exc).__name__

    def _find_live_video(self) -> None:
        found = self._fetch("search", {"part": "id", "channelId": self.channel_id, "eventType": "live", "type": "video", "maxResults": 1})
        items = found.get("items") or []
        video = ((items[0] if items else {}).get("id") or {}).get("videoId")
        if video:
            self.video_id = video

    def _read_video(self) -> None:
        found = self._fetch("videos", {"part": "liveStreamingDetails", "id": self.video_id})
        items = found.get("items") or []
        details = (items[0] if items else {}).get("liveStreamingDetails") or {}
        ended = not items or bool(details.get("actualEndTime")) or not details.get("actualStartTime")
        with self._lock:
            self.live = not ended
            viewers = details.get("concurrentViewers")
            self.viewers = int(viewers) if self.live and str(viewers or "").isdigit() else None
            chat = details.get("activeLiveChatId") if self.live else None
            if chat != self.chat_id:
                self.chat_id, self.page_token = chat, None
                self.chat.clear()
            if ended and not self.fixed_video:          # the stream is over: look for the next one
                self.video_id = None
                self._next["search"] = self._clock() + 60

    def _read_chat(self) -> None:
        params = {"part": "snippet,authorDetails", "liveChatId": self.chat_id, "maxResults": 200}
        first = self.page_token is None
        if self.page_token:
            params["pageToken"] = self.page_token
        found = self._fetch("liveChat/messages", params)
        with self._lock:
            self.page_token = found.get("nextPageToken") or self.page_token
            for item in found.get("items") or []:
                snippet, author = item.get("snippet") or {}, item.get("authorDetails") or {}
                kind = snippet.get("type")
                if kind == "messageDeletedEvent":        # a moderator took it down: so does the screen
                    gone = (snippet.get("messageDeletedDetails") or {}).get("deletedMessageId")
                    kept = [m for m in self.chat if m["id"] != gone]
                    self.chat.clear()
                    self.chat.extend(kept)
                    continue
                if kind == "userBannedEvent":
                    banned = ((snippet.get("userBannedDetails") or {}).get("bannedUserDetails") or {}).get("channelId")
                    kept = [m for m in self.chat if m.get("author") != banned]
                    self.chat.clear()
                    self.chat.extend(kept)
                    continue
                if kind not in {"textMessageEvent", "superChatEvent"}:
                    continue
                text = clean(snippet.get("displayMessage"))
                name = clean(author.get("displayName"), 40)
                if not text or not name:
                    continue
                self.chat.append({"id": item.get("id"), "name": name, "text": text, "author": author.get("channelId"),
                                  "at": snippet.get("publishedAt"), "super": kind == "superChatEvent",
                                  "first": first})
            if first:                                    # messages from before the screen started are history, not news
                for m in self.chat:
                    m["first"] = True

    def snapshot(self) -> dict:
        with self._lock:
            return {"configured": self.configured, "live": self.live, "viewers": self.viewers,
                    "chat": [{"id": m["id"], "name": m["name"], "text": m["text"], "super": m["super"]}
                             for m in self.chat if not m.get("first")] if self.chat_on_screen else [],
                    "error": self.error}

    def run_forever(self, every: float = 5.0) -> None:
        while True:
            self.step()
            time.sleep(every)
