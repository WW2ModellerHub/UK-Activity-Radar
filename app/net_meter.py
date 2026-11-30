"""How much each outside service is downloaded, since start-up.

Render charges for bandwidth over the plan's allowance. This counts every
response fetched with ``requests`` (all the polled feeds, timetable
downloads and look-ups) by host, so /api/health shows which feed costs most.
Streamed downloads are counted by their declared length.
"""
from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit

import requests

_lock = threading.Lock()
_by_host: dict[str, list[int]] = {}       # host -> [bytes, requests]
_started = time.monotonic()
_installed = False


def record(url: str, size: int) -> None:
    host = urlsplit(url or "").hostname or "?"
    with _lock:
        row = _by_host.setdefault(host, [0, 0])
        row[0] += max(0, int(size))
        row[1] += 1


def _size(response: requests.Response, stream: bool) -> int:
    if not stream and response._content is not False:       # body already read
        return len(response._content or b"")
    try:
        return int(response.headers.get("content-length") or 0)
    except ValueError:
        return 0


def install() -> None:
    """Wrap requests.Session.send once; never raises into a request."""
    global _installed
    if _installed:
        return
    _installed = True
    original = requests.Session.send

    def send(self, request, **kwargs):
        response = original(self, request, **kwargs)
        try:
            record(request.url, _size(response, bool(kwargs.get("stream"))))
        except Exception:
            pass
        return response
    requests.Session.send = send


def summary(top: int = 12) -> dict:
    with _lock:
        rows = sorted(_by_host.items(), key=lambda item: -item[1][0])
    hours = max(1 / 60, (time.monotonic() - _started) / 3600)
    total = sum(size for size, _ in _by_host.values())
    return {
        "mb": round(total / 1e6, 1),
        "mb_per_day": round(total / 1e6 / hours * 24),
        "top": [{"host": host, "mb": round(size / 1e6, 2), "requests": count,
                 "mb_per_day": round(size / 1e6 / hours * 24, 1)} for host, (size, count) in rows[:top]],
    }
