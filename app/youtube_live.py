"""YouTube Live for the TV screen: how many are watching, and the chat.

One background poller for the whole server, however many screens there are,
paced to stay inside YouTube Data API's free 10,000 units a day:

* the live video's details (1 unit) every minute: viewers, and the chat's id;
* the chat (5 units) every 75 seconds, from where the last call left off;
* only with no live video known, a search of the channel for one (100 units)
  every 30 minutes.

That is under 7,500 units for a day spent live. The key is only ever sent to
YouTube; errors keep the status code, never the address (which holds the key).

A dual-format broadcast (the landscape stream and a vertical one for the Shorts
feed, at once) can be two live videos on the channel. Both are found (the
uploads checked every 5 minutes, 2 units; up to 6 with none on), their viewers added up, and if they
have a chat each, both chats read, taking turns: each is read half as often, so
the day's quota stays the same. A different programme live on the same channel
(the satellite map) is not the other half of this one: a stream with one of
``skip_titles`` in its title is left alone, its chat and viewers with it.

Viewers steer the screen from the chat: ``!show Leeds``, ``!train 1Q15``,
``!board York``, ``!plane BAW117``, and with nothing more to type ``!steam``,
``!rare``, ``!weather`` (or ``!weather Leeds``) and ``!race``. Each becomes a
request the screen shows next (``requests()``), one per person every few
minutes, at most a few waiting. Once on screen it gives up its place in the
queue; one that finds nothing (``missed()``) gives it up at once, and the screen
says so, so the viewer is never left wondering.

Kind words about the stream ("love this", "brilliant") get a thank-you on
screen by name (``thanks()``), at most one a viewer every two hours.

With a ``poster`` (the channel's OAuth sign-in) and an ``announcer``, the
channel also says in its own chat what the screen has found worth a look, with
the command that follows it, and, when no viewer's request is waiting, puts
that command on screen as its own request: the screen follows it next, and
viewers see how a command works. Only while live with someone watching; a
refusal (403: chat closed, sign-in withdrawn) pauses it for an hour.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

API = "https://www.googleapis.com/youtube/v3"
VIDEO_EVERY = 60
CHAT_EVERY = 75
SEARCH_EVERY = 300        # no stream on: look for one this often (2 quota units a look)
# Just after a stream ends it is usually restarting (OBS crashed, the encoder
# reconnected as a new video): look every two minutes for a while.
RESTART_SEARCH_EVERY = 120
RESTART_WINDOW = 1800
UPLOAD_PAGES = 3          # how far back to look for a live stream: 50 uploads a page
KEEP = 8                  # chat messages held for the screen
_LINK = re.compile(r"(https?://\S+|www\.\S+|\S+\.(com|co\.uk|net|org|io|ly|gg|tv)\S*)", re.I)
# A short list of words never shown on the stream. YouTube's own filters (hold
# potentially inappropriate messages, blocked words) do the real work.
_BLOCKED = re.compile(r"\b(fuck\w*|shit\w*|cunt\w*|wank\w*|twat\w*|bastard\w*|bollock\w*|nigg\w*|fag\w*|retard\w*)\b", re.I)


# Chat commands: the word after "!", then what to show (a place, a headcode, a station, a callsign).
COMMANDS = {"show": "show", "go": "show", "fly": "show", "map": "show", "train": "train", "follow": "train",
            "board": "board", "departures": "board", "plane": "plane", "flight": "plane",
            "delay": "delay", "delays": "delay", "late": "delay", "why": "delay",
            "steam": "steam", "rare": "rare", "weather": "weather", "rain": "weather", "race": "race",
            "london": "london", "airports": "london"}
# Commands that need nothing after them; !weather and !race can name a place too.
BARE = {"steam", "rare", "weather", "race", "london"}
TAKES_A_PLACE = {"weather", "race"}
_COMMAND = re.compile(r"^!([a-z]+)(?:\s+(.{2,60}))?$", re.I)
PER_PERSON = 180          # seconds between one viewer's requests
HOLD = 600                # a request is kept this long for the screen to show it
# Once its scene is in the feed, every screen has it on within about three
# minutes (a request goes on next, after the ones before it, 44 seconds each):
# then it gives up its place in the queue, so three requests never block the
# chat for ten minutes.
SHOWN = 300
MOST_WAITING = 3          # more than this and the newest wait their turn in the chat
MISSED_SHOWN = 90         # how long the screen says a request found nothing
# A tour (!london) is several scenes one after another: kept in the feed long
# enough for all of them to be shown, behind the requests before it.
TOURS = {"london"}
TOUR_SHOWN = 600
POST_EVERY = 60           # how often a line is looked for (the announcer paces the lines themselves)
POST_REFUSED = 3600       # a 403 (chat closed, sign-in withdrawn, too many): wait this long
POST_FAILED = 600         # any other failure

# Kind words in the chat ("love this!", "brilliant stream") get a thank-you on
# screen, by name: once per viewer every two hours, one at a time. Anything
# that could be unkind or sarcastic ("not great", "boring", a question) is left.
_KIND = re.compile(r"\b(love|loving|loved|lovely|great|brilliant|amazing|awesome|fantastic|excellent|superb|"
                   r"wonderful|beautiful|cool|fab|fabulous|epic|genius|addictive|relaxing|mesmeri[sz]ing|"
                   r"thanks|thank you|cheers|well done|good job|keep it up|nice one|top stuff)\b", re.I)
_UNKIND = re.compile(r"\b(not|never|no|hate|hated|boring|rubbish|worst|bad|awful|terrible|crap|useless|wrong|broken|"
                     r"scam|fake|stop|lag|laggy|meh)\b|n't\b|\bnt\b", re.I)
THANK_EACH = 2 * 3600     # a viewer is thanked at most this often
THANK_GAP = 90            # and the screen thanks someone at most this often
THANK_SHOWN = 180         # a thank-you stays in the snapshot this long, for every screen to show it once


def kind_words(text: str) -> bool:
    """Is this chat message kind words about the stream, to thank someone for?"""
    text = " ".join(str(text or "").split())
    return bool(text) and not text.startswith("!") and "?" not in text and bool(_KIND.search(text)) and not _UNKIND.search(text)


def command(text: str) -> tuple[str, str] | None:
    """("show", "Leeds") from "!show Leeds", ("steam", "") from "!steam", or
    None if it is not a command."""
    found = _COMMAND.match(" ".join(str(text or "").split()))
    if not found or found.group(1).lower() not in COMMANDS:
        return None
    what = COMMANDS[found.group(1).lower()]
    value = (found.group(2) or "").strip(" .,!?\"'")
    if what in BARE:
        return what, value if what in TAKES_A_PLACE and len(value) >= 2 else ""
    return (what, value) if len(value) >= 2 else None


def clean(text: str, limit: int = 140) -> str | None:
    """Chat text fit for the screen: no links, no blocked words, not too long; None to skip it."""
    text = " ".join(str(text or "").split())
    if not text or _LINK.search(text) or _BLOCKED.search(text):
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class YouTubeLive:
    def __init__(self, api_key: str, video_id: str = "", channel_id: str = "", chat_on_screen: bool = True,
                 fetch=None, clock=time.monotonic, poster=None, announcer=None, skip_titles=()) -> None:
        self.api_key, self.channel_id, self.chat_on_screen = api_key, channel_id, chat_on_screen
        self.skip_titles = tuple(t.strip().lower() for t in skip_titles if t.strip())
        self.fixed_video = video_id
        self.video_id = video_id or None
        # A second live video at the same time: the vertical half of a dual-format broadcast.
        self.partner_id: str | None = None
        self.chat_id: str | None = None             # the main video's chat
        self.chat_ids: list[str] = []               # every live chat, the main one first (often just the one)
        self._chat_state: dict[str, dict] = {}      # per chat: where the last read left off
        self._turn = 0
        self.live = False
        self.viewers: int | None = None
        self.chat: deque[dict] = deque(maxlen=KEEP)
        self.page_token: str | None = None
        self.error: str | None = None
        self._fetch = fetch or self._get
        self._clock = clock
        self._next = {"video": 0.0, "chat": 0.0, "search": 0.0, "partner": 0.0, "post": 0.0}
        self._ended_at: float | None = None
        self._lock = threading.Lock()
        self._requests: deque[dict] = deque()
        self._asked_at: dict[str, float] = {}
        self._missed: deque[dict] = deque()
        self._thanks: deque[dict] = deque()
        self._thanked_at: dict[str, float] = {}
        self.poster, self.announcer = poster, announcer
        self._own: deque[str] = deque(maxlen=50)     # our own lines' ids: never read back as a viewer's
        self.post_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.api_key and (self.fixed_video or self.channel_id))

    @property
    def posting(self) -> bool:
        return bool(self.poster is not None and self.announcer is not None and getattr(self.poster, "configured", True))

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
                restarting = self._ended_at is not None and now - self._ended_at < RESTART_WINDOW
                self._next["search"] = now + (RESTART_SEARCH_EVERY if restarting else SEARCH_EVERY)
                self._find_live_video()
            if self.video_id and now >= self._next["video"]:
                self._next["video"] = now + VIDEO_EVERY
                self._read_video()
            # While live, a look for a second stream alongside (the vertical one).
            if self.live and self.video_id and self.channel_id.startswith("UC") and now >= self._next["partner"]:
                self._next["partner"] = now + SEARCH_EVERY
                self._find_partner()
            if self.chat_on_screen and self.chat_ids and now >= self._next["chat"]:
                self._next["chat"] = now + CHAT_EVERY
                self._read_chat()
            self.error = None
        except Exception as exc:                      # the class name and status only: the URL holds the key
            self.error = str(exc)[:120] if isinstance(exc, RuntimeError) else type(exc).__name__
        if self.posting and self.live and self.chat_id and self.viewers != 0 and now >= self._next["post"]:
            self._next["post"] = now + POST_EVERY
            self._announce(now)

    def _announce(self, now: float) -> None:
        """The announcer's next line, if one is due, said in the main chat; and
        its command put on screen when no viewer is waiting."""
        try:
            line = self.announcer.due()
            if not line:
                return
            message_id = self.poster.post(self.chat_id, line["text"])
            self.announcer.posted(line)
            self.post_error = None
        except Exception as exc:                      # the status only: never a token
            status = getattr(exc, "status", None)
            self._next["post"] = now + (POST_REFUSED if status == 403 else POST_FAILED)
            self.post_error = str(exc)[:120] if isinstance(exc, RuntimeError) else type(exc).__name__
            return
        with self._lock:
            if message_id:
                self._own.append(message_id)
            self._expire(now)
            if line.get("what") and not self._requests:
                from .chat_announce import OWN_NAME
                self._requests.append({"id": f"own-{message_id or int(now)}", "name": OWN_NAME, "what": line["what"],
                                       "value": line.get("value") or "", "at": now, "served": None, "keep": SHOWN, "own": True})

    def _live_uploads(self) -> list[str]:
        """The channel's uploads that are live now, newest first, other
        programmes left out (2 quota units a page of 50).

        A stream is listed by the day it started, so every Short posted since
        is ahead of it. With only the newest 5 looked at, a day of seven
        Shorts hid a running stream from a server that had just restarted: no
        chat commands and no viewers on screen."""
        uploads, token = "UU" + self.channel_id[2:], None
        for _ in range(UPLOAD_PAGES):
            listed = self._fetch("playlistItems", {"part": "contentDetails", "playlistId": uploads, "maxResults": 50,
                                                   **({"pageToken": token} if token else {})})
            ids = [((i.get("contentDetails") or {}).get("videoId")) for i in listed.get("items") or []]
            ids = [i for i in ids if i]
            if not ids:
                return []
            found = self._fetch("videos", {"part": "liveStreamingDetails,snippet", "id": ",".join(ids)})
            live = []
            for item in found.get("items") or []:
                details, title = item.get("liveStreamingDetails") or {}, str((item.get("snippet") or {}).get("title") or "").lower()
                if (details.get("actualStartTime") and not details.get("actualEndTime") and item.get("id")
                        and not any(word in title for word in self.skip_titles)):
                    live.append(item["id"])
            token = listed.get("nextPageToken")
            if live or not token:
                return live
        return []

    def _find_live_video(self) -> None:
        """The channel's live video: its newest uploads, checked for one that is
        live now (2 quota units, and a new stream shows at once), else a search
        (100 units, and slow to list a stream that has just started)."""
        if self.channel_id.startswith("UC"):
            live = self._live_uploads()
            if live:
                self.video_id = live[0]
                self.partner_id = live[1] if len(live) > 1 else None
                self._next["partner"] = self._clock() + SEARCH_EVERY     # both were just looked for
            return
        found = self._fetch("search", {"part": "id", "channelId": self.channel_id, "eventType": "live", "type": "video", "maxResults": 1})
        items = found.get("items") or []
        video = ((items[0] if items else {}).get("id") or {}).get("videoId")
        if video:
            self.video_id = video

    def _find_partner(self) -> None:
        """Another video live alongside the main one (the vertical stream of a
        dual-format broadcast), or None once it has gone."""
        others = [v for v in self._live_uploads() if v != self.video_id]
        with self._lock:
            self.partner_id = others[0] if others else None

    def _read_video(self) -> None:
        ids = [self.video_id] + ([self.partner_id] if self.partner_id else [])
        found = self._fetch("videos", {"part": "liveStreamingDetails", "id": ",".join(ids)})
        by_id = {item.get("id"): item for item in found.get("items") or []}
        items = found.get("items") or []
        main = by_id.get(self.video_id) or (items[0] if len(ids) == 1 and items else None)
        on = lambda d: bool(d.get("actualStartTime")) and not d.get("actualEndTime")   # noqa: E731
        details = (main or {}).get("liveStreamingDetails") or {}
        ended = main is None or not on(details)
        partner = ((by_id.get(self.partner_id) or {}).get("liveStreamingDetails") or {}) if self.partner_id else {}
        partner_on = bool(self.partner_id) and on(partner)
        with self._lock:
            self.live = not ended
            if not partner_on:
                self.partner_id = None
            # Watching either version is watching: the two add up.
            counts = [d.get("concurrentViewers") for d in ([details] + ([partner] if partner_on else []))]
            known = [int(v) for v in counts if str(v or "").isdigit()]
            self.viewers = sum(known) if self.live and str(details.get("concurrentViewers") or "").isdigit() else None
            chat = details.get("activeLiveChatId") if self.live else None
            if chat != self.chat_id:
                self.chat_id, self.page_token = chat, None
                self.chat.clear()
            # Every live chat, the main one first; one shared chat is read once.
            chats = [c for c in [chat, partner.get("activeLiveChatId") if self.live and partner_on else None] if c]
            chats = list(dict.fromkeys(chats))
            self._chat_state = {c: self._chat_state.get(c, {"token": None}) for c in chats}
            self.chat_ids = chats
            # The stream is over: look for the next one. A video set by hand is
            # looked past too when the channel is known: a restarted stream is a
            # new video, and the old one would stay "ended" for good.
            if ended and (not self.fixed_video or self.channel_id):
                self.video_id = None
                self._ended_at = self._clock()
                self._next["search"] = self._ended_at + 60

    def _read_chat(self) -> None:
        # Two chats take turns, so together they cost what one did.
        chat_id = self.chat_ids[self._turn % len(self.chat_ids)]
        self._turn += 1
        state = self._chat_state.setdefault(chat_id, {"token": None})
        params = {"part": "snippet,authorDetails", "liveChatId": chat_id, "maxResults": 200}
        first = state["token"] is None
        if state["token"]:
            params["pageToken"] = state["token"]
        found = self._fetch("liveChat/messages", params)
        with self._lock:
            state["token"] = found.get("nextPageToken") or state["token"]
            if chat_id == self.chat_id:
                self.page_token = state["token"]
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
                if kind not in {"textMessageEvent", "superChatEvent"} or item.get("id") in self._own:
                    continue
                text = clean(snippet.get("displayMessage"))
                name = clean(author.get("displayName"), 40)
                if not text or not name:
                    continue
                self.chat.append({"id": item.get("id"), "name": name, "text": text, "author": author.get("channelId"),
                                  "at": snippet.get("publishedAt"), "super": kind == "superChatEvent",
                                  "first": first, "chat": chat_id})
                if not first and (asked := command(text)):
                    self._request(item.get("id"), author.get("channelId") or name, name, *asked)
                elif not first and kind_words(text):
                    self._thank(item.get("id"), author.get("channelId") or name, name)
            if first:                                    # messages from before the screen started are history, not news
                for m in self.chat:
                    if m.get("chat", chat_id) == chat_id:
                        m["first"] = True

    def _request(self, message_id, who: str, name: str, what: str, value: str) -> bool:
        """Take a chat command as a request, unless this viewer asked very
        recently, the same thing is already waiting, or the queue is full."""
        now = self._clock()
        self._expire(now)
        if now - self._asked_at.get(who, -PER_PERSON) < PER_PERSON or len(self._requests) >= MOST_WAITING:
            return False
        if any(r["what"] == what and r["value"].casefold() == value.casefold() for r in self._requests):
            return False
        self._asked_at[who] = now
        self._requests.append({"id": str(message_id), "name": name, "what": what, "value": value, "at": now, "served": None,
                               "keep": TOUR_SHOWN if what in TOURS else SHOWN})
        return True

    def _thank(self, message_id, who: str, name: str) -> bool:
        """Kind words: a thank-you for the screen, unless this viewer was
        thanked lately or someone else was thanked a moment ago."""
        now = self._clock()
        self._expire(now)
        if now - self._thanked_at.get(who, -THANK_EACH) < THANK_EACH:
            return False
        if self._thanks and now - self._thanks[-1]["at"] < THANK_GAP:
            return False
        self._thanked_at[who] = now
        self._thanks.append({"id": str(message_id), "name": name, "at": now})
        return True

    def _expire(self, now: float) -> None:
        kept = [r for r in self._requests
                if now - r["at"] <= HOLD and (r["served"] is None or now - r["served"] <= r.get("keep", SHOWN))]
        if len(kept) != len(self._requests):
            self._requests = deque(kept)
        while self._missed and now - self._missed[0]["at"] > MISSED_SHOWN:
            self._missed.popleft()
        for who in [w for w, at in self._asked_at.items() if now - at > PER_PERSON]:
            del self._asked_at[who]
        while self._thanks and now - self._thanks[0]["at"] > THANK_SHOWN:
            self._thanks.popleft()
        for who in [w for w, at in self._thanked_at.items() if now - at > THANK_EACH]:
            del self._thanked_at[who]

    def thanks(self) -> list[dict]:
        """Viewers to thank on screen for kind words in the chat, lately."""
        with self._lock:
            self._expire(self._clock())
            return [{"id": t["id"], "name": t["name"]} for t in self._thanks] if self.live and self.chat_on_screen else []

    def served(self, request_id: str) -> None:
        """Its scene is in the screen's feed: it gives up its place once shown."""
        with self._lock:
            for r in self._requests:
                if r["id"] == request_id and r["served"] is None:
                    r["served"] = self._clock()

    def miss(self, request_id: str, note: str) -> None:
        """It found nothing: off the queue at once, and the screen says why for a minute or so."""
        with self._lock:
            gone = next((r for r in self._requests if r["id"] == request_id), None)
            if gone is None:
                return
            self._requests.remove(gone)
            self._missed.append({"id": gone["id"], "name": gone["name"], "what": gone["what"], "value": gone["value"],
                                 "note": note, "at": self._clock()})

    def missed(self) -> list[dict]:
        """Requests that found nothing, lately, with what to say about each."""
        with self._lock:
            self._expire(self._clock())
            return [{k: r[k] for k in ("id", "name", "what", "value", "note")} for r in self._missed] if self.live else []

    def requests(self) -> list[dict]:
        """Viewers' requests from the chat, oldest first, while the stream is live."""
        with self._lock:
            self._expire(self._clock())
            return [{**{k: r[k] for k in ("id", "name", "what", "value")}, **({"own": True} if r.get("own") else {})}
                    for r in self._requests] if self.live else []

    def snapshot(self) -> dict:
        thanks = self.thanks()
        with self._lock:
            return {"configured": self.configured, "live": self.live, "viewers": self.viewers,
                    "chat": [{"id": m["id"], "name": m["name"], "text": m["text"], "super": m["super"]}
                             for m in self.chat if not m.get("first")] if self.chat_on_screen else [],
                    "thanks": thanks, "error": self.error, "posting": self.posting,
                    "posted_today": self.announcer.today() if self.announcer is not None else 0,
                    "post_error": self.post_error}

    def run_forever(self, every: float = 5.0) -> None:
        while True:
            self.step()
            time.sleep(every)
