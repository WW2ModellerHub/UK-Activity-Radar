"""Opt-in, draft-first social publishing from archived Discover sightings."""
from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)
LONDON = ZoneInfo("Europe/London")
ENDPOINT = "https://api.buffer.com"
MUTATION = """mutation CreateRadarPost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id } }
    ... on MutationError { message }
  }
}"""
POST_STATUSES = ("draft", "needs_approval", "scheduled", "sending", "sent", "error")
GRAPHQL_CODES = {"UNAUTHORIZED", "FORBIDDEN", "NOT_FOUND", "UNEXPECTED",
                 "RATE_LIMIT_EXCEEDED", "BAD_USER_INPUT", "GRAPHQL_VALIDATION_FAILED"}
MUTATION_ERRORS = {"NotFoundError", "UnauthorizedError", "UnexpectedError",
                   "RestProxyError", "LimitReachedError", "InvalidInputError"}


class BufferError(RuntimeError):
    """An error whose message contains only our bounded, secret-free diagnosis."""


@dataclass(frozen=True)
class BufferPost:
    id: str
    status: str


def error_label(message: str) -> str:
    low = message.lower()
    return next((label for label in ("unauthorized", "not authorized", "forbidden",
        "authentication", "permission", "channel not found", "disconnected",
        "locked", "rate limit", "limit", "too long", "invalid", "required",
        "unknown argument", "cannot query", "approval") if label in low), "other")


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
        raise BufferError(f"Buffer HTTP {response.status_code}")
    data = response.json()
    if not isinstance(data, dict):
        raise BufferError("Buffer response unavailable")
    if data.get("errors"):
        error = data["errors"][0]
        code = (error.get("extensions") or {}).get("code")
        label = code if code in GRAPHQL_CODES else error_label(str(error.get("message", "")))
        raise BufferError("Buffer GraphQL rejection: " + label)
    return data.get("data") or {}


def verified_post(post: dict, channel: str, text: str) -> BufferPost:
    if (not isinstance(post, dict) or not post.get("id")
            or post.get("channelId") != channel or not isinstance(post.get("text"), str)
            or post["text"].strip() != text.strip()
            or post.get("status") not in POST_STATUSES):
        raise BufferError("Buffer post verification failed")
    return BufferPost(str(post["id"]), post["status"])


def submit(key: str, channel: str, text: str, mode: str) -> BufferPost:
    if mode not in {"draft", "queue"}:
        raise BufferError("Buffer invalid publishing mode")
    result = buffer_request(key, MUTATION, {"input": {
        "channelId": channel, "text": text, "schedulingType": "automatic",
        "mode": "addToQueue", "saveToDraft": mode == "draft",
        "assets": [], "needsApproval": False, "aiAssisted": True
    }}).get("createPost") or {}
    post_id = (result.get("post") or {}).get("id")
    if result.get("__typename") != "PostActionSuccess" or not post_id:
        kind = result.get("__typename")
        label = kind if kind in MUTATION_ERRORS else error_label(str(result.get("message", "")))
        raise BufferError("Buffer mutation rejected: " + label)
    # A mutation ID alone is not verification. Never repeat the mutation if this
    # read fails: the caller keeps the durable unconfirmed reservation.
    post = buffer_request(key, """query VerifyRadarPost($id: PostId!) {
        post(input: {id: $id}) { id text channelId status }
    }""", {"id": post_id}).get("post") or {}
    if post.get("id") != post_id:
        raise BufferError("Buffer post verification failed")
    verified = verified_post(post, channel, text)
    if mode == "draft" and verified.status != "draft":
        log.warning("Buffer requested draft returned status %s", verified.status)
    return verified


def verify_channel(key: str, channel: str) -> dict:
    """Fail closed when the configured channel cannot accept X posts."""
    account = buffer_request(key, """query CheckRadarChannel($id: ChannelId!) {
        channel(input: {id: $id}) { id organizationId service isDisconnected isLocked }
    }""", {"id": channel}).get("channel") or {}
    if account.get("id") != channel or account.get("service") != "twitter":
        raise BufferError("Buffer channel is not the configured X account")
    if account.get("isDisconnected") is not False or account.get("isLocked") is not False:
        raise BufferError("Buffer channel disconnected or locked")
    if not account.get("organizationId"):
        raise BufferError("Buffer channel organization unavailable")
    return account


def find_existing_post(key: str, channel: str, text: str) -> BufferPost | None:
    """Validate the target and check every status before any first submission."""
    account = verify_channel(key, channel)
    cursor = None
    for _ in range(20):
        result = buffer_request(key, """query FindRadarDraft($input: PostsInput!, $after: String) {
            posts(first: 100, after: $after, input: $input) {
                edges { node { id text channelId status } }
                pageInfo { hasNextPage endCursor }
            }
        }""", {"input": {"organizationId": account["organizationId"], "filter": {
            "channelIds": [channel], "status": list(POST_STATUSES)}},
            "after": cursor}).get("posts")
        if not isinstance(result, dict) or not isinstance(result.get("edges"), list):
            raise BufferError("Buffer post lookup unavailable")
        for edge in result["edges"]:
            node = edge.get("node") or {}
            if not isinstance(node.get("text"), str):
                raise BufferError("Buffer post lookup unavailable")
            observed = verified_post(node, channel, node["text"])
            if node["text"].strip() == text.strip():
                return observed
        page = result.get("pageInfo") or {}
        if page.get("hasNextPage") is False:
            return None
        if page.get("hasNextPage") is not True:
            break
        cursor = page.get("endCursor")
        if not cursor:
            break
    raise BufferError("Buffer duplicate check incomplete")

def safe_failure(exc: Exception) -> str:
    if isinstance(exc, BufferError):
        return str(exc)
    return type(exc).__name__


def content_fingerprint(channel: str, text: str) -> str:
    return hashlib.sha256((channel + "\n" + text.strip()).encode("utf-8")).hexdigest()


def ensure_content_ledger(db: sqlite3.Connection) -> None:
    # Shared by manual and automatic paths, including distinct discovery IDs
    # that produce identical text. No raw text or credentials are persisted.
    db.execute("""CREATE TABLE IF NOT EXISTS buffer_content (
        fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, post_id TEXT)""")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_drafts'").fetchone():
        db.execute("""INSERT OR IGNORE INTO buffer_content
            SELECT fingerprint, status, post_id FROM manual_drafts""")


def tick(history, db_path: Path, key: str, channel: str, mode: str,
         now: datetime, limit: int = 5) -> None:
    if mode not in {"draft", "queue"}:
        return
    day = now.astimezone(LONDON).date().isoformat()
    # Separate persistent ledger. Reserve before sending to avoid duplicates after
    # a crash or an ambiguous HTTP response. Reservations count against the cap.
    with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS social_posts (
            day TEXT NOT NULL, item_id TEXT NOT NULL, status TEXT NOT NULL,
            post_id TEXT, PRIMARY KEY (day, item_id))""")
        ensure_content_ledger(db)
        db.commit()
        rows = history.sightings_on(day)
        # Legacy automatic rows did not store the text fingerprint. Seed every
        # reconstructable row before sorting: a newer ID may have identical text.
        db.execute("BEGIN IMMEDIATE")
        for row in rows:
            text = build_text(row, day)
            if not text:
                continue
            prior = db.execute("SELECT status, post_id FROM social_posts WHERE day=? AND item_id=?",
                               (day, str(row["id"]))).fetchone()
            if prior:
                db.execute("INSERT OR IGNORE INTO buffer_content VALUES (?, ?, ?)",
                           (content_fingerprint(channel, text), prior[0], prior[1]))
        db.commit()
        for row in candidates(rows, now):
            item_id = str(row["id"])
            text = build_text(row, day)
            fingerprint = content_fingerprint(channel, text)
            # Serialize the cap check and reservation across workers. Commit
            # before network I/O so another poll never waits on Buffer.
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM social_posts WHERE day=?", (day,)).fetchone()[0]
            if count >= limit:
                db.commit()
                return
            cur = db.execute("INSERT OR IGNORE INTO social_posts VALUES (?, ?, 'reserved', NULL)",
                             (day, item_id))
            prior = db.execute("SELECT status, post_id FROM social_posts WHERE day=? AND item_id=?",
                               (day, item_id)).fetchone()
            content = db.execute("INSERT OR IGNORE INTO buffer_content VALUES (?, ?, ?)",
                                 (fingerprint, prior[0], prior[1]))
            if cur.rowcount and not content.rowcount:
                # Another item or the manual path already reserved this text.
                # Roll back this item so duplicate candidates do not use the cap.
                db.rollback()
                continue
            db.commit()
            if not cur.rowcount:
                continue
            write_attempted = False
            try:
                post = find_existing_post(key, channel, text)
                if post is None:
                    write_attempted = True
                    post = submit(key, channel, text, mode)
                db.execute("UPDATE social_posts SET status=?, post_id=? WHERE day=? AND item_id=?",
                           (post.status, post.id, day, item_id))
                db.execute("UPDATE buffer_content SET status=?, post_id=? WHERE fingerprint=?",
                           (post.status, post.id, fingerprint))
                db.commit()
                log.log(logging.WARNING if post.status == "error" else logging.INFO,
                        "Buffer post verified with status %s: %s", post.status, post.id)
            except Exception as exc:
                if write_attempted:
                    db.execute("UPDATE social_posts SET status='unconfirmed' WHERE day=? AND item_id=?",
                               (day, item_id))
                    db.execute("UPDATE buffer_content SET status='unconfirmed' WHERE fingerprint=?",
                               (fingerprint,))
                else:
                    # Only a failed read is safe to retry automatically.
                    db.execute("DELETE FROM social_posts WHERE day=? AND item_id=? AND status='reserved'",
                               (day, item_id))
                    db.execute("DELETE FROM buffer_content WHERE fingerprint=? AND status='reserved'",
                               (fingerprint,))
                db.commit()
                log.warning("Buffer %s: %s", "submission unconfirmed; no automatic resend"
                            if write_attempted else "preflight failed", safe_failure(exc))
            # Limit to one submission attempt each poll.
            break

def manual_draft(db_path: Path, key: str, channel: str, text: str) -> None:
    """Submit one explicitly configured promotional draft, once per channel/text."""
    text = text.strip()
    if not text or len(text) > 280:
        log.warning("Buffer manual draft rejected: empty or too long")
        return
    fingerprint = content_fingerprint(channel, text)
    with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS manual_drafts (
            fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, post_id TEXT)""")
        ensure_content_ledger(db)
        cur = db.execute("INSERT OR IGNORE INTO manual_drafts VALUES (?, 'reserved', NULL)",
                         (fingerprint,))
        prior = db.execute("SELECT status, post_id FROM manual_drafts WHERE fingerprint=?",
                           (fingerprint,)).fetchone()
        content = db.execute("INSERT OR IGNORE INTO buffer_content VALUES (?, ?, ?)",
                             (fingerprint, prior[0], prior[1]))
        db.commit()
        first_attempt = bool(cur.rowcount and content.rowcount)
        if not cur.rowcount:
            if not prior or prior[0] not in {"reserved", "retry_reserved", "unconfirmed", "retry_unconfirmed"}:
                log.info("Buffer manual draft already attempted")
                return
        write_attempted = False
        try:
            post = find_existing_post(key, channel, text)
            if post is None and not first_attempt:
                # A missing search result is not proof of a rejected write:
                # indexing can lag. Reconcile only; never automatically resend.
                log.warning("Buffer manual draft remains unconfirmed; no automatic resend")
                return
            if post is None:
                write_attempted = True
                post = submit(key, channel, text, "draft")
            db.execute("UPDATE manual_drafts SET status=?, post_id=? WHERE fingerprint=?",
                       (post.status, post.id, fingerprint))
            db.execute("UPDATE buffer_content SET status=?, post_id=? WHERE fingerprint=?",
                       (post.status, post.id, fingerprint))
            db.commit()
            log.log(logging.WARNING if post.status == "error" else logging.INFO,
                    "Buffer manual post verified with status %s: %s", post.status, post.id)
        except Exception as exc:
            if write_attempted:
                db.execute("UPDATE manual_drafts SET status='unconfirmed' WHERE fingerprint=?",
                           (fingerprint,))
                db.execute("UPDATE buffer_content SET status='unconfirmed' WHERE fingerprint=?",
                           (fingerprint,))
            elif first_attempt:
                db.execute("DELETE FROM manual_drafts WHERE fingerprint=? AND status='reserved'",
                           (fingerprint,))
                db.execute("DELETE FROM buffer_content WHERE fingerprint=? AND status='reserved'",
                           (fingerprint,))
            db.commit()
            log.warning("Buffer manual %s: %s", "submission unconfirmed; no automatic resend"
                        if write_attempted else "verification failed", safe_failure(exc))


async def run(history, data_dir: Path) -> None:
    mode = os.getenv("BUFFER_SOCIAL_MODE", "off").lower()
    key = os.getenv("BUFFER_API_KEY", "").strip()
    channel = os.getenv("BUFFER_CHANNEL_ID", "").strip()
    if (mode in {"draft", "queue"} and key and channel
            and os.getenv("DEMO_MODE", "").lower() != "true"):
        try:
            await asyncio.to_thread(verify_channel, key, channel)
            log.info("Buffer configured X channel verified")
        except Exception as exc:
            log.warning("Buffer channel verification failed: %s", safe_failure(exc))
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
