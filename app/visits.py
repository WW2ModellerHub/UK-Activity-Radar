"""Cookieless page-visit counts, kept on our own server.

Google Analytics only sees visitors who tap "Allow analytics", which most
people never do, so it showed almost nobody. This counts every page load
instead, the way server logs would, and keeps only daily totals:

* views: pages loaded by people (bots, link previews and API calls left out)
* visitors: distinct (IP address + browser) pairs that day, hashed with a
  random salt held in memory and replaced every day, so a visitor cannot be
  followed from one day to the next and no address is ever written down
* which pages, which sites sent people (the site's name only), which
  countries (Cloudflare's country code) and phone or computer

Nothing is set in the browser. Totals are written to SQLite every minute.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from .db import connect
from .timeutils import london_tz

BOTS = re.compile(
    r"bot|crawl|spider|slurp|preview|monitor|curl|wget|python|httpx|go-http|java/|okhttp|headless|"
    r"lighthouse|pingdom|uptime|facebookexternalhit|embedly|whatsapp|telegram|discord|skype|"
    r"bingpreview|google-inspectiontool|feedfetcher|scrapy|axios|node-fetch|render",
    re.I,
)
SKIP_PREFIXES = ("/api/", "/static/", "/sitemaps/", "/billing/", "/ws", "/tiles/", "/.well-known/")
MAX_KEYS = 400          # per breakdown per day: a scan of random URLs cannot grow it without end
FLUSH_SECONDS = 60.0

# /station/hinckley-hnk -> /station/*: the page kind, with the busiest exact pages kept too.
_GROUPS = ("embed", "station", "train", "trains", "bus", "buses", "line", "lines", "operator", "operators",
           "journey", "journeys", "live", "town", "towns", "airport", "airports", "guide", "guides",
           "fleet", "engineering-today", "engineering-weekend")


def page_kind(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "/"
    if parts[0] in _GROUPS and len(parts) > 1:
        return f"/{parts[0]}/*"
    return "/" + parts[0]


def counted(method: str, path: str, status: int, content_type: str, user_agent: str) -> bool:
    """A person loading a page, not an API call, a file or a robot."""
    if method != "GET" or status != 200 or not content_type.startswith("text/html"):
        return False
    if path.startswith(SKIP_PREFIXES) or path in {"/robots.txt", "/sitemap.xml", "/favicon.ico"}:
        return False
    return bool(user_agent) and not BOTS.search(user_agent)


def embed_reload(path: str, referer: str, own_host: str) -> bool:
    """An embedded departures board reloading itself (every minute), not a new view.

    Only the first load, from the site showing the board, counts: its
    referrer is that site, so the visit report lists who embeds it.
    """
    return path.startswith("/embed/") and referrer_site(referer, own_host) is None


def referrer_site(referer: str, own_host: str) -> str | None:
    host = (urlsplit(referer or "").hostname or "").lower().removeprefix("www.")
    if not host or host == own_host.lower().removeprefix("www."):
        return None
    # t.co is X/Twitter's link wrapper.
    return {"t.co": "x.com (Twitter)", "twitter.com": "x.com (Twitter)", "x.com": "x.com (Twitter)",
            "l.facebook.com": "facebook.com", "m.facebook.com": "facebook.com", "lm.facebook.com": "facebook.com",
            "out.reddit.com": "reddit.com", "old.reddit.com": "reddit.com"}.get(host, host)


def _bump(counter: Counter, key: str | None) -> None:
    if key and (key in counter or len(counter) < MAX_KEYS):
        counter[key] += 1


class VisitCounter:
    def __init__(self, path: Path | str, *, today=None):
        self.path = Path(path)
        self._today = today or (lambda: datetime.now(london_tz()).date())
        self._lock = threading.Lock()
        self._day: date | None = None
        self._salt = b""
        self._seen: set[bytes] = set()
        self._base_visitors = 0
        self._views = 0
        self._breakdowns: dict[str, Counter] = {}
        self._dirty = False
        self._flushed_at = time.monotonic()
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        conn = connect(self.path, timeout=5)
        conn.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, views INTEGER, visitors INTEGER, detail TEXT)")
        return conn

    def _start_day(self, day: date) -> None:
        """A new day: new salt, and today's totals so far (after a restart) carried on."""
        if self._day is not None and self._dirty:
            self._write()
        self._day, self._salt, self._seen = day, secrets.token_bytes(16), set()
        self._views, self._base_visitors, self._dirty = 0, 0, False
        self._breakdowns = {name: Counter() for name in ("pages", "kinds", "referrers", "countries", "devices")}
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT views, visitors, detail FROM days WHERE day=?", (day.isoformat(),)).fetchone()
        except (OSError, sqlite3.Error):
            row = None
        if row:
            # A restart cannot tell today's earlier visitors from new ones; this
            # may count someone twice on a deploy day, never drop them.
            self._views, self._base_visitors = int(row[0] or 0), int(row[1] or 0)
            for name, values in (json.loads(row[2] or "{}") or {}).items():
                if name in self._breakdowns:
                    self._breakdowns[name].update(values)

    def record(self, *, path: str, ip: str, user_agent: str, referer: str = "", country: str = "",
               own_host: str = "") -> None:
        day = self._today()
        with self._lock:
            if day != self._day:
                self._start_day(day)
            self._views += 1
            self._seen.add(hashlib.sha256(self._salt + f"{ip}|{user_agent}".encode()).digest()[:12])
            _bump(self._breakdowns["kinds"], page_kind(path))
            _bump(self._breakdowns["pages"], path[:120])
            _bump(self._breakdowns["referrers"], referrer_site(referer, own_host) or "Direct or unknown")
            code = (country or "").strip().upper()
            _bump(self._breakdowns["countries"], code if re.fullmatch(r"[A-Z]{2}", code) and code != "XX" else "Unknown")
            _bump(self._breakdowns["devices"], "Phone or tablet" if re.search(r"Mobi|Android|iPhone|iPad", user_agent) else "Computer")
            self._dirty = True
            if time.monotonic() - self._flushed_at >= FLUSH_SECONDS:
                self._write()

    def _write(self) -> None:
        self._flushed_at = time.monotonic()
        if self._day is None:
            return
        detail = json.dumps({name: dict(counter) for name, counter in self._breakdowns.items()}, separators=(",", ":"))
        try:
            with self._connect() as conn:
                conn.execute("INSERT OR REPLACE INTO days (day, views, visitors, detail) VALUES (?,?,?,?)",
                             (self._day.isoformat(), self._views, self._base_visitors + len(self._seen), detail))
            self._dirty = False
        except (OSError, sqlite3.Error):
            pass

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._write()

    def report(self, days: int = 30, top: int = 15) -> dict:
        self.flush()
        try:
            with self._connect() as conn:
                rows = conn.execute("SELECT day, views, visitors, detail FROM days ORDER BY day DESC LIMIT ?",
                                    (max(1, min(400, int(days))),)).fetchall()
        except (OSError, sqlite3.Error):
            rows = []
        totals: dict[str, Counter] = {}
        daily = []
        for day, views, visitors, detail in rows:
            daily.append({"day": day, "views": views, "visitors": visitors})
            for name, values in (json.loads(detail or "{}") or {}).items():
                totals.setdefault(name, Counter()).update(values)
        return {
            "days": daily,
            "views": sum(row["views"] for row in daily),
            # Daily visitors added up: someone who came on three days counts three times.
            "visitor_days": sum(row["visitors"] for row in daily),
            **{name: counter.most_common(top) for name, counter in totals.items()},
        }


_COUNTRIES = {"GB": "United Kingdom", "US": "United States", "IE": "Ireland", "DE": "Germany", "FR": "France",
              "NL": "Netherlands", "CA": "Canada", "AU": "Australia", "IN": "India", "ES": "Spain"}


def report_html(report: dict) -> str:
    """A plain page that reads well on a phone."""
    from html import escape

    def table(title: str, rows, label=lambda k: k) -> str:
        if not rows:
            return ""
        body = "".join(f"<tr><td>{escape(str(label(k)))}</td><td>{v:,}</td></tr>" for k, v in rows)
        return f"<h2>{escape(title)}</h2><table>{body}</table>"

    days = report.get("days") or []
    peak = max([row["views"] for row in days] or [1]) or 1
    daily = "".join(
        f"<tr><td>{escape(row['day'])}</td><td>{row['visitors']:,}</td><td>{row['views']:,}</td>"
        f"<td class=bar><span style=\"width:{round(100 * row['views'] / peak)}%\"></span></td></tr>"
        for row in days)
    today = days[0] if days else {"visitors": 0, "views": 0}
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content=noindex><title>Visits</title><style>
:root{{color-scheme:light dark;--line:#8884;--bar:#2f6fde}}
body{{font:15px/1.45 system-ui,sans-serif;margin:0 auto;max-width:720px;padding:16px}}
h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:16px;margin:24px 0 6px}}
.big{{display:flex;gap:24px;margin:12px 0}}.big b{{display:block;font-size:28px}}
table{{width:100%;border-collapse:collapse}}td{{padding:5px 4px;border-bottom:1px solid var(--line)}}
td:not(:first-child){{text-align:right;white-space:nowrap}}td.bar{{width:35%}}
td.bar span{{display:block;height:8px;border-radius:4px;background:var(--bar);margin-left:auto}}
p.note{{color:GrayText;font-size:13px}}</style></head><body>
<h1>Visits</h1><p class=note>Counted on the server: no cookies, no consent needed, robots left out. UK time.</p>
<div class=big><div><b>{today['visitors']:,}</b>visitors today</div><div><b>{today['views']:,}</b>pages today</div>
<div><b>{report.get('views', 0):,}</b>pages, last {len(days)} days</div></div>
<h2>By day</h2><table><tr><td><b>Day</b></td><td><b>Visitors</b></td><td><b>Pages</b></td><td></td></tr>{daily}</table>
{table("Where they came from", report.get("referrers"))}
{table("Kinds of page", report.get("kinds"))}
{table("Top pages", report.get("pages"))}
{table("Countries", report.get("countries"), lambda k: _COUNTRIES.get(k, k))}
{table("Devices", report.get("devices"))}
<p class=note>Visitors are distinct people each day; someone who comes back the next day counts again.</p>
</body></html>"""
