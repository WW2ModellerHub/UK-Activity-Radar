"""Opt-in, draft-first social publishing from archived Discover sightings."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
from pathlib import Path
import sqlite3

import requests

from .db import connect

log = logging.getLogger(__name__)
ENDPOINT = "https://api.buffer.com"
MUTATION = """mutation CreateRadarPost($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess { post { id } }
    ... on MutationError { message }
  }
}"""
LABELS = {
    ("rail", "steam"): "Steam railway sighting",
    ("rail", "railtour-special"): "Special railway working",
    ("rail", "special-passenger"): "Special passenger working",
    ("rail", "test-measurement"): "Railway measurement working",
}
def build_text(row: dict, day: str) -> str | None:
    """Use only source-labelled rail sightings; do not infer locomotive or route."""
    label = LABELS.get((row.get("category"), row.get("subtype")))
    if not label or row.get("type") != "train":
        return None
    name = " ".join(str(row.get("name") or "").split())[:90]
    if not name or not row.get("id"):
        return None
    return (f"{label}: {name}. Recorded by ActivityRadar on {day}. "
            f"Explore unusual UK railway activity: https://activityradar.uk/discover/{day} "
            "#UKRail #Trainspotting")

def candidates(rows: list[dict], now: datetime, score: int = 80) -> list[dict]:
    out = []
    for row in rows:
        if not build_text(row, now.date().isoformat()):
            continue
        try:
            first = datetime.fromisoformat(row["first_seen"])
            last = datetime.fromisoformat(row["last_seen"])
            if not (now - timedelta(minutes=45) <= last <= now
                    and now - timedelta(hours=2) <= first <= last
                    and int(row.get("score") or 0) >= score):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        out.append(row)
    return sorted(out, key=lambda r: int(r["score"]), reverse=True)

def buffer_request(key: str, query: str, variables: dict) -> dict:
    response = requests.post(ENDPOINT, headers={"Authorization": f"Bearer {key}"},
        json={"query": query, "variables": variables}, timeout=15)
    if not response.ok:
        raise RuntimeError(f"Buffer HTTP {response.status_code}")
    data = response.json()
    if data.get("errors"):
        error = data["errors"][0]
        message = str(error.get("message", "unknown GraphQL error"))
        # Only report a bounded classification, not arbitrary response bodies.
        low = message.lower()
        label = next((s for s in ("unauthorized", "not authorized", "forbidden",
            "authentication", "permission", "channel not found", "invalid",
            "required", "unknown argument", "cannot query", "rate limit")
            if s in low), "other")
        raise RuntimeError("Buffer GraphQL rejection: " + label)
    return data.get("data") or {}

def submit(key: str, channel: str, text: str, mode: str) -> str:
    result = buffer_request(key, MUTATION, {"input": {
        "channelId": channel, "text": text, "schedulingType": "automatic",
        "mode": "addToQueue", "saveToDraft": mode == "draft",
        "assets": [], "needsApproval": False, "aiAssisted": True
    }}).get("createPost") or {}
    post_id = (result.get("post") or {}).get("id")
    if not post_id:
        msg = str(result.get("message", "")).lower()
        label = next((s for s in ("channel not found", "permission", "limit",
            "too long", "invalid", "approval", "disconnected", "locked")
            if s in msg), "other")
        raise RuntimeError("Buffer mutation rejected: " + label)
    return str(post_id)

def find_existing_post(key: str, channel: str, text: str) -> str | None:
    """Verify target and search all post statuses before retrying an ambiguous write."""
    account = buffer_request(key, """query CheckRadarChannel($id: ChannelId!) {
        channel(input: {id: $id}) { id organizationId service isDisconnected isLocked }
    }""", {"id": channel}).get("channel") or {}
    if account.get("id") != channel or account.get("service") != "twitter":
        raise RuntimeError("Buffer channel is not the configured X account")
    if account.get("isDisconnected") or account.get("isLocked"):
        raise RuntimeError("Buffer channel disconnected or locked")
    cursor = None
    for _ in range(20):
        result = buffer_request(key, """query FindRadarDraft($input: PostsInput!, $after: String) {
            posts(first: 100, after: $after, input: $input) {
                edges { node { id text } }
                pageInfo { hasNextPage endCursor }
            }
        }""", {"input": {"organizationId": account["organizationId"], "filter": {
            "channelIds": [channel], "status": ["draft", "needs_approval", "scheduled",
                "sending", "sent", "error"]}}, "after": cursor}).get("posts")
        if not isinstance(result, dict):
            raise RuntimeError("Buffer post lookup unavailable")
        for edge in result.get("edges", []):
            node = edge.get("node") or {}
            if node.get("text", "").strip() == text and node.get("id"):
                return str(node["id"])
        page = result.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            return None
        cursor = page.get("endCursor")
        if not cursor:
            break
    raise RuntimeError("Buffer duplicate check incomplete")

def safe_failure(exc: Exception) -> str:
    if isinstance(exc, RuntimeError) and str(exc).startswith("Buffer "):
        return str(exc)
    return type(exc).__name__


def tick(history, db_path: Path, key: str, channel: str, mode: str,
         now: datetime, limit: int = 5) -> None:
    day = now.date().isoformat()
    # Separate persistent ledger. Reserve before sending to avoid duplicates after
    # a crash or an ambiguous HTTP response. Reservations count against the cap.
    with connect(db_path, timeout=10) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS social_posts (
            day TEXT NOT NULL, item_id TEXT NOT NULL, status TEXT NOT NULL,
            post_id TEXT, PRIMARY KEY (day, item_id))""")
        count = db.execute("SELECT COUNT(*) FROM social_posts WHERE day=?", (day,)).fetchone()[0]
        if count >= limit:
            return
        for row in candidates(history.sightings_on(day), now):
            item_id = str(row["id"])
            cur = db.execute("INSERT OR IGNORE INTO social_posts VALUES (?, ?, 'reserved', NULL)",
                             (day, item_id))
            db.commit()
            if not cur.rowcount:
                continue
            try:
                post_id = submit(key, channel, build_text(row, day), mode)
                db.execute("UPDATE social_posts SET status=?, post_id=? WHERE day=? AND item_id=?",
                           (mode, post_id, day, item_id))
                db.commit()
                log.info("Buffer post created in %s mode", mode)
            except Exception:
                db.execute("UPDATE social_posts SET status='unconfirmed' WHERE day=? AND item_id=?",
                           (day, item_id))
                db.commit()
                log.warning("Buffer submission unconfirmed; inspect Buffer before retrying")
            # Limit to one submission attempt each poll.
            break

def manual_draft(db_path: Path, key: str, channel: str, text: str) -> None:
    """Submit one explicitly configured promotional draft, once per channel/text."""
    text = text.strip()
    if not text or len(text) > 280:
        log.warning("Buffer manual draft rejected: empty or too long")
        return
    fingerprint = hashlib.sha256((channel + "\n" + text).encode("utf-8")).hexdigest()
    with connect(db_path, timeout=10) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS manual_drafts (
            fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, post_id TEXT)""")
        cur = db.execute("INSERT OR IGNORE INTO manual_drafts VALUES (?, 'reserved', NULL)",
                         (fingerprint,))
        db.commit()
        retry = False
        if not cur.rowcount:
            prior = db.execute("SELECT status FROM manual_drafts WHERE fingerprint=?",
                               (fingerprint,)).fetchone()
            if not prior or prior[0] != "unconfirmed":
                log.info("Buffer manual draft already attempted")
                return
            # Never retry a possibly accepted write without checking Buffer first.
            try:
                existing = find_existing_post(key, channel, text)
            except Exception as exc:
                log.warning("Buffer draft verification failed: %s", safe_failure(exc))
                return
            if existing:
                db.execute("UPDATE manual_drafts SET status='draft', post_id=? WHERE fingerprint=?",
                           (existing, fingerprint))
                db.commit()
                log.info("Buffer existing post verified: %s", existing)
                return
            cur = db.execute("UPDATE manual_drafts SET status='retry_reserved' WHERE fingerprint=? AND status='unconfirmed'",
                             (fingerprint,))
            db.commit()
            if not cur.rowcount:
                return
            retry = True
        try:
            post_id = submit(key, channel, text, "draft")
            db.execute("UPDATE manual_drafts SET status='draft', post_id=? WHERE fingerprint=?",
                       (post_id, fingerprint))
            db.commit()
            log.info("Buffer manual draft created: %s", post_id)
        except Exception as exc:
            db.execute("UPDATE manual_drafts SET status=? WHERE fingerprint=?",
                       ("retry_unconfirmed" if retry else "unconfirmed", fingerprint))
            db.commit()
            log.warning("Buffer manual draft unconfirmed: %s", safe_failure(exc))


async def run(history, data_dir: Path) -> None:
    mode = os.getenv("BUFFER_SOCIAL_MODE", "off").lower()
    key = os.getenv("BUFFER_API_KEY", "").strip()
    channel = os.getenv("BUFFER_CHANNEL_ID", "").strip()
    if (mode == "draft" and key and channel
            and os.getenv("DEMO_MODE", "").lower() != "true"):
        text = os.getenv("BUFFER_MANUAL_DRAFT_TEXT", "").strip()
        if text:
            try:
                await asyncio.to_thread(manual_draft, data_dir / "social_posts.sqlite",
                                        key, channel, text)
            except Exception:
                log.warning("Buffer manual draft setup failed")
    if (mode not in {"draft", "queue"} or not key or not channel
            or os.getenv("BUFFER_RAIL_REUSE_CONFIRMED", "").lower() != "true"):
        log.info("Buffer social publishing inactive")
        return
    if os.getenv("DEMO_MODE", "").lower() == "true":
        return
    while True:
        try:
            await asyncio.sleep(600)
            await asyncio.to_thread(tick, history, data_dir / "social_posts.sqlite",
                                    key, channel, mode, datetime.now(timezone.utc))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("Buffer publishing cycle failed")
