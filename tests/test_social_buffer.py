import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone, timedelta
import sqlite3
from threading import Barrier
from unittest.mock import Mock, patch

import pytest

from app.social_buffer import (
    BufferError, BufferPost, buffer_request, build_text, candidates,
    find_existing_post, manual_draft, run, safe_failure, submit, tick,
)

NOW = datetime(2026, 12, 5, 18, 30, tzinfo=timezone.utc)


def row(**kw):
    return {"id": "train:1Z18", "type": "train", "category": "rail",
            "subtype": "special-passenger", "name": "1Z18", "score": 90,
            "first_seen": (NOW-timedelta(minutes=20)).isoformat(),
            "last_seen": NOW.isoformat(), **kw}


class History:
    def sightings_on(self, day):
        return [row()]


def ledger(db, table):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(f"SELECT status, post_id FROM {table}").fetchall()


@pytest.fixture
def api():
    """Exercise real preflight, mutation and verification with offline responses."""
    account = {"id": "channel", "service": "twitter", "organizationId": "org",
               "isDisconnected": False, "isLocked": False}
    posts = []
    writes = []

    def request(key, query, variables):
        if "CheckRadarChannel" in query:
            return {"channel": account.copy()}
        if "FindRadarDraft" in query:
            assert set(variables["input"]["filter"]["status"]) == {
                "draft", "needs_approval", "scheduled", "sending", "sent", "error"}
            return {"posts": {"edges": [{"node": p.copy()} for p in posts],
                              "pageInfo": {"hasNextPage": False, "endCursor": None}}}
        if "CreateRadarPost" in query:
            value = variables["input"]
            writes.append(value)
            post = {"id": f"post-{len(writes)}", "text": value["text"],
                    "channelId": value["channelId"],
                    "status": "draft" if value["saveToDraft"] else "scheduled"}
            posts.append(post)
            return {"createPost": {"__typename": "PostActionSuccess", "post": {"id": post["id"]}}}
        if "VerifyRadarPost" in query:
            return {"post": next(p.copy() for p in posts if p["id"] == variables["id"])}
        raise AssertionError("Unexpected Buffer query")

    with patch("app.social_buffer.buffer_request", side_effect=request) as mock:
        yield account, posts, writes, mock


def test_source_labels():
    assert "Special passenger working" in build_text(row(), "2026-12-05")
    assert build_text(row(category="air", subtype="military-transport"), "2026-12-05") is None
    assert len(build_text(row(name="x"*500), "2026-12-05")) <= 280


def test_freshness_and_score():
    assert candidates([row()], NOW)
    assert not candidates([row(score=20)], NOW)
    assert not candidates([row(last_seen=(NOW-timedelta(hours=1)).isoformat())], NOW)


def test_dedup(tmp_path, api):
    db = tmp_path / "social.sqlite"
    for _ in range(2):
        tick(History(), db, "fake", "channel", "draft", NOW)
    assert len(api[2]) == 1
    assert ledger(db, "social_posts") == [("draft", "post-1")]


def test_manual_draft_once(tmp_path, api):
    db = tmp_path / "social.sqlite"
    for _ in range(2):
        manual_draft(db, "fake", "channel", "Explore ActivityRadar")
    assert len(api[2]) == 1
    assert ledger(db, "manual_drafts") == [("draft", "post-1")]
    assert "VerifyRadarPost" in api[3].call_args.args[1]


def test_manual_draft_rejects_long_text(tmp_path):
    with patch("app.social_buffer.submit") as create:
        manual_draft(tmp_path / "social.sqlite", "fake", "channel", "x"*281)
        create.assert_not_called()


@pytest.mark.parametrize("status", ["draft", "scheduled", "sending", "sent", "error", "needs_approval"])
def test_manual_first_attempt_adopts_remote_post_without_relabeling(tmp_path, api, status):
    api[1].append({"id": "mcp-existing", "text": "Draft", "channelId": "channel", "status": status})
    db = tmp_path / "social.sqlite"
    manual_draft(db, "fake", "channel", "Draft")
    assert api[2] == []
    assert ledger(db, "manual_drafts") == [(status, "mcp-existing")]


def test_automatic_first_attempt_adopts_remote_post(tmp_path, api):
    api[1].append({"id": "existing", "text": build_text(row(), NOW.date().isoformat()),
                   "channelId": "channel", "status": "sent"})
    db = tmp_path / "social.sqlite"
    tick(History(), db, "fake", "channel", "draft", NOW)
    assert api[2] == []
    assert ledger(db, "social_posts") == [("sent", "existing")]


@pytest.mark.parametrize("fields", [
    {"id": "another-channel"}, {"service": "instagram"}, {"isDisconnected": True},
    {"isLocked": True}, {"isLocked": None}, {"organizationId": None},
])
@pytest.mark.parametrize("automatic", [False, True])
def test_invalid_channel_never_submits(tmp_path, api, fields, automatic):
    api[0].update(fields)
    db = tmp_path / "social.sqlite"
    if automatic:
        tick(History(), db, "fake", "channel", "draft", NOW)
    else:
        manual_draft(db, "fake", "channel", "Draft")
    assert api[2] == []
    assert ledger(db, "social_posts" if automatic else "manual_drafts") == []


def test_manual_ambiguous_write_never_resends_even_if_search_is_empty(tmp_path, api):
    db = tmp_path / "social.sqlite"
    with patch("app.social_buffer.submit", side_effect=TimeoutError) as create:
        for _ in range(3):
            manual_draft(db, "fake", "channel", "Draft")
        assert create.call_count == 1
    assert ledger(db, "manual_drafts") == [("unconfirmed", None)]


@pytest.mark.parametrize("legacy_status", ["unconfirmed", "retry_unconfirmed", "reserved", "retry_reserved"])
def test_manual_reconciles_ambiguous_and_legacy_attempts(tmp_path, api, legacy_status):
    db = tmp_path / "social.sqlite"
    with patch("app.social_buffer.submit", side_effect=TimeoutError):
        manual_draft(db, "fake", "channel", "Draft")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE manual_drafts SET status=?", (legacy_status,))
    api[1].append({"id": "existing", "text": "Draft", "channelId": "channel", "status": "sent"})
    manual_draft(db, "fake", "channel", "Draft")
    assert api[2] == []
    assert ledger(db, "manual_drafts") == [("sent", "existing")]


def test_failed_preflight_can_retry_without_consuming_daily_cap(tmp_path, api):
    db = tmp_path / "social.sqlite"
    api[0]["isDisconnected"] = True
    tick(History(), db, "fake", "channel", "draft", NOW, limit=1)
    assert ledger(db, "social_posts") == []
    api[0]["isDisconnected"] = False
    tick(History(), db, "fake", "channel", "draft", NOW, limit=1)
    assert len(api[2]) == 1


def test_failed_manual_preflight_can_retry(tmp_path, api):
    db = tmp_path / "social.sqlite"
    api[0]["isDisconnected"] = True
    manual_draft(db, "fake", "channel", "Draft")
    assert ledger(db, "manual_drafts") == []
    api[0]["isDisconnected"] = False
    manual_draft(db, "fake", "channel", "Draft")
    assert len(api[2]) == 1


def test_automatic_ambiguous_submission_is_not_retried(tmp_path, api):
    db = tmp_path / "social.sqlite"
    with patch("app.social_buffer.submit", side_effect=TimeoutError) as create:
        for _ in range(3):
            tick(History(), db, "fake", "channel", "draft", NOW)
        assert create.call_count == 1
    assert ledger(db, "social_posts") == [("unconfirmed", None)]


def test_readback_failure_is_not_success_or_permission_to_resend(tmp_path, api, caplog):
    db = tmp_path / "social.sqlite"
    original = api[3].side_effect

    def fail_readback(key, query, variables):
        if "VerifyRadarPost" in query:
            raise TimeoutError("secret-response-body")
        return original(key, query, variables)

    api[3].side_effect = fail_readback
    manual_draft(db, "fake", "channel", "Draft")
    assert ledger(db, "manual_drafts") == [("unconfirmed", None)]
    assert "secret-response-body" not in caplog.text
    # A later read reconciles the accepted post instead of repeating createPost.
    manual_draft(db, "fake", "channel", "Draft")
    assert len(api[2]) == 1
    assert ledger(db, "manual_drafts") == [("draft", "post-1")]


@pytest.mark.parametrize("field,value", [("id", "wrong-id"), ("text", "Other text"),
                                        ("channelId", "other"), ("status", None)])
def test_submit_rejects_mismatched_readback(api, field, value):
    original = api[3].side_effect

    def mismatch(key, query, variables):
        result = original(key, query, variables)
        if "VerifyRadarPost" in query:
            result["post"][field] = value
        return result

    api[3].side_effect = mismatch
    with pytest.raises(BufferError, match="post verification failed"):
        submit("fake", "channel", "Draft", "draft")
    assert len(api[2]) == 1


def test_queue_stores_verified_scheduled_status(tmp_path, api):
    db = tmp_path / "social.sqlite"
    tick(History(), db, "fake", "channel", "queue", NOW)
    assert ledger(db, "social_posts") == [("scheduled", "post-1")]


@pytest.mark.parametrize("result", [
    {"edges": []}, {"pageInfo": {"hasNextPage": False}},
    {"edges": [], "pageInfo": {"hasNextPage": True, "endCursor": None}},
    {"edges": [{"node": {}}], "pageInfo": {"hasNextPage": False}},
])
def test_incomplete_duplicate_lookup_never_submits(tmp_path, api, result):
    original = api[3].side_effect

    def incomplete(key, query, variables):
        return {"posts": result} if "FindRadarDraft" in query else original(key, query, variables)

    api[3].side_effect = incomplete
    manual_draft(tmp_path / "social.sqlite", "fake", "channel", "Draft")
    assert api[2] == []


def test_duplicate_search_checks_later_pages(api):
    original = api[3].side_effect

    def paginated(key, query, variables):
        if "FindRadarDraft" in query:
            if variables["after"] is None:
                return {"posts": {"edges": [], "pageInfo": {"hasNextPage": True, "endCursor": "next"}}}
            assert variables["after"] == "next"
            return {"posts": {"edges": [{"node": {"id": "old", "text": "Draft",
                     "channelId": "channel", "status": "sent"}}], "pageInfo": {"hasNextPage": False}}}
        return original(key, query, variables)

    api[3].side_effect = paginated
    assert find_existing_post("fake", "channel", "Draft") == BufferPost("old", "sent")


def test_daily_cap_is_atomic_across_workers(tmp_path):
    barrier = Barrier(4)
    db = tmp_path / "social.sqlite"

    class ConcurrentHistory:
        def __init__(self, item):
            self.item = item

        def sightings_on(self, day):
            barrier.wait(timeout=10)
            return [row(id=f"train:{self.item}", name=f"Working {self.item}")]

    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit", return_value=BufferPost("post", "draft")) as create:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(tick, ConcurrentHistory(i), db, "fake", "channel", "draft", NOW, 1)
                       for i in range(4)]
            for future in futures:
                future.result(timeout=15)
        assert create.call_count == 1
    assert len(ledger(db, "social_posts")) == 1


@pytest.mark.parametrize("code", ["UNAUTHORIZED", "FORBIDDEN", "NOT_FOUND", "UNEXPECTED", "RATE_LIMIT_EXCEEDED"])
def test_graphql_errors_use_safe_official_codes(code):
    response = Mock(ok=True)
    response.json.return_value = {"errors": [{"message": "secret-response-body",
                                              "extensions": {"code": code}}]}
    with patch("app.social_buffer.requests.post", return_value=response):
        with pytest.raises(BufferError) as exc:
            buffer_request("secret-key", "query", {})
    assert safe_failure(exc.value) == "Buffer GraphQL rejection: " + code


def test_mutation_error_uses_type_without_leaking_message():
    with patch("app.social_buffer.buffer_request", return_value={"createPost": {
        "__typename": "NotFoundError", "message": "secret-response-body"}}):
        with pytest.raises(BufferError, match="Buffer mutation rejected: NotFoundError"):
            submit("fake", "channel", "Draft", "draft")
    assert safe_failure(RuntimeError("Buffer secret-response-body")) == "RuntimeError"


def test_startup_verifies_channel_without_candidates(tmp_path, monkeypatch):
    monkeypatch.setenv("BUFFER_SOCIAL_MODE", "draft")
    monkeypatch.setenv("BUFFER_API_KEY", "fake")
    monkeypatch.setenv("BUFFER_CHANNEL_ID", "channel")
    monkeypatch.delenv("BUFFER_RAIL_REUSE_CONFIRMED", raising=False)
    monkeypatch.delenv("BUFFER_MANUAL_DRAFT_TEXT", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    with patch("app.social_buffer.verify_channel") as verify:
        asyncio.run(run(History(), tmp_path))
    verify.assert_called_once_with("fake", "channel")


def test_identical_text_from_different_items_is_reserved_once(tmp_path):
    barrier = Barrier(4)
    db = tmp_path / "social.sqlite"

    class ConcurrentHistory:
        def __init__(self, item):
            self.item = item

        def sightings_on(self, day):
            barrier.wait(timeout=10)
            return [row(id=f"train:{self.item}")]

    # Simulate a Buffer index that has not caught up with any accepted writes.
    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit", return_value=BufferPost("post", "draft")) as create:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(tick, ConcurrentHistory(i), db, "fake", "channel", "draft", NOW)
                       for i in range(4)]
            for future in futures:
                future.result(timeout=15)
        assert create.call_count == 1
    assert ledger(db, "buffer_content") == [("draft", "post")]
    assert len(ledger(db, "social_posts")) == 1


def test_manual_and_automatic_paths_share_text_reservation(tmp_path):
    db = tmp_path / "social.sqlite"
    barrier = Barrier(2)

    def automatic():
        barrier.wait(timeout=10)
        tick(History(), db, "fake", "channel", "draft", NOW)

    def manual():
        barrier.wait(timeout=10)
        manual_draft(db, "fake", "channel", build_text(row(), NOW.date().isoformat()))

    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit", return_value=BufferPost("post", "draft")) as create:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(automatic), pool.submit(manual)]
            for future in futures:
                future.result(timeout=15)
        assert create.call_count == 1
    assert ledger(db, "buffer_content") == [("draft", "post")]


@pytest.mark.parametrize("status", ["draft", "unconfirmed", "retry_unconfirmed"])
def test_legacy_manual_ledger_backfills_shared_reservation_without_resend(tmp_path, status):
    from app.social_buffer import content_fingerprint

    db = tmp_path / "social.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE manual_drafts (fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, post_id TEXT)")
        conn.execute("INSERT INTO manual_drafts VALUES (?, ?, NULL)",
                     (content_fingerprint("channel", "Draft"), status))
    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit") as create:
        manual_draft(db, "fake", "channel", "Draft")
        create.assert_not_called()
    assert ledger(db, "buffer_content") == [(status, None)]


def test_summer_archive_day_matches_london(tmp_path, api):
    now = datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc)
    history = Mock()
    history.sightings_on.return_value = [row(first_seen=(now-timedelta(minutes=20)).isoformat(),
                                           last_seen=now.isoformat())]
    tick(history, tmp_path / "social.sqlite", "fake", "channel", "draft", now)
    history.sightings_on.assert_called_once_with("2026-07-02")
    assert "/discover/2026-07-02" in api[2][0]["text"]


def test_unexpected_draft_status_is_flagged_and_retained(tmp_path, api, caplog):
    original = api[3].side_effect

    def unexpected_status(key, query, variables):
        result = original(key, query, variables)
        if "VerifyRadarPost" in query:
            result["post"]["status"] = "scheduled"
        return result

    api[3].side_effect = unexpected_status
    db = tmp_path / "social.sqlite"
    manual_draft(db, "fake", "channel", "Draft")
    assert "requested draft returned status scheduled" in caplog.text
    assert ledger(db, "manual_drafts") == [("scheduled", "post-1")]


def test_tick_imports_legacy_manual_fingerprints_before_submitting(tmp_path):
    from app.social_buffer import content_fingerprint

    db = tmp_path / "social.sqlite"
    text = build_text(row(), NOW.date().isoformat())
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE manual_drafts (fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, post_id TEXT)")
        conn.execute("INSERT INTO manual_drafts VALUES (?, 'unconfirmed', NULL)",
                     (content_fingerprint("channel", text),))
    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit") as create:
        tick(History(), db, "fake", "channel", "draft", NOW)
        create.assert_not_called()
    assert ledger(db, "social_posts") == []
    assert ledger(db, "buffer_content") == [("unconfirmed", None)]


def test_tick_seeds_legacy_social_fingerprints_before_candidate_sort(tmp_path):
    db = tmp_path / "social.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE social_posts (day TEXT, item_id TEXT, status TEXT,
            post_id TEXT, PRIMARY KEY(day, item_id))""")
        conn.execute("INSERT INTO social_posts VALUES (?, ?, 'unconfirmed', NULL)",
                     (NOW.date().isoformat(), "train:old"))
    history = Mock()
    # Both candidates render the same text; the new higher-score one sorts first.
    history.sightings_on.return_value = [row(id="train:new", score=95), row(id="train:old")]
    with patch("app.social_buffer.find_existing_post", return_value=None), \
            patch("app.social_buffer.submit") as create:
        tick(history, db, "fake", "channel", "draft", NOW)
        create.assert_not_called()
    assert ledger(db, "social_posts") == [("unconfirmed", None)]
    assert ledger(db, "buffer_content") == [("unconfirmed", None)]
