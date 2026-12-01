"""A free daily taste of Radar+ before it is asked for.

Give before you ask: a free visitor gets one journey plan a day, and a
quarter of an hour of live traffic and of traffic cameras, before the
Radar+ prompt. What has been used today is kept in a signed cookie, so it
cannot be edited; clearing cookies starts the day again, which is fine for
a taste.

The cookie is ``<day>.<state>.<signature>``: the London date, the state as
URL-safe base64 JSON (uses for counted features, the start time in epoch
seconds for timed ones) and an HMAC of both.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime

from .timeutils import london_tz

TASTE_COOKIE = "__Host-radar_taste"
# feature: ("uses", how many a day) or ("minutes", how long once started).
FREE_TASTES = {
    "journey_planner": ("uses", 1),
    "traffic_pro": ("minutes", 15),
    "live_cameras": ("minutes", 15),
}


def _today(now: float | None = None) -> str:
    return datetime.fromtimestamp(now if now is not None else time.time(), london_tz()).strftime("%Y-%m-%d")


def _sign(key: bytes, text: str) -> str:
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def signing_key(*secrets: str) -> bytes | None:
    """A key of its own, derived from a server secret; None without one (no tastes then)."""
    base = next((value for value in secrets if value and len(value) >= 16), "")
    return hashlib.sha256(b"radar-taste:" + base.encode("utf-8")).digest() if base else None


def read(cookie: str | None, key: bytes | None, now: float | None = None) -> dict:
    """Today's state from the cookie; empty if missing, from another day or tampered with."""
    if not cookie or not key:
        return {}
    try:
        day, body, signature = cookie.split(".")
    except ValueError:
        return {}
    if day != _today(now) or not hmac.compare_digest(signature, _sign(key, f"{day}.{body}")):
        return {}
    try:
        state = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        return {}
    return {name: value for name, value in state.items() if name in FREE_TASTES and isinstance(value, (int, float))} \
        if isinstance(state, dict) else {}


def write(state: dict, key: bytes, now: float | None = None) -> str:
    day = _today(now)
    body = base64.urlsafe_b64encode(json.dumps(state, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{day}.{body}.{_sign(key, f'{day}.{body}')}"


def remaining(state: dict, now: float | None = None) -> dict:
    """What is left today: {"journey_planner": {"uses": 1}, "traffic_pro": {"minutes": 15}, …}."""
    now = now if now is not None else time.time()
    out = {}
    for feature, (kind, amount) in FREE_TASTES.items():
        if kind == "uses":
            out[feature] = {"uses": max(0, amount - int(state.get(feature, 0)))}
        else:
            started = state.get(feature)
            left = amount * 60 if started is None else max(0, amount * 60 - (now - float(started)))
            out[feature] = {"minutes": round(left / 60, 1), "started": started is not None}
    return out


def take(state: dict, feature: str, now: float | None = None) -> tuple[bool, dict]:
    """Use the taste of ``feature`` if any is left: (allowed, new state)."""
    if feature not in FREE_TASTES:
        return False, state
    now = now if now is not None else time.time()
    kind, amount = FREE_TASTES[feature]
    state = dict(state)
    if kind == "uses":
        used = int(state.get(feature, 0))
        if used >= amount:
            return False, state
        state[feature] = used + 1
        return True, state
    started = state.get(feature)
    if started is None:
        state[feature] = int(now)
        return True, state
    return now - float(started) < amount * 60, state
