from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from app.social_buffer import build_text, candidates, tick

NOW = datetime(2026, 12, 5, 18, 30, tzinfo=timezone.utc)
def row(**kw):
    return {"id":"train:1Z18","type":"train","category":"rail",
            "subtype":"special-passenger","name":"1Z18","score":90,
            "first_seen":(NOW-timedelta(minutes=20)).isoformat(),
            "last_seen":NOW.isoformat(), **kw}

def test_source_labels():
    assert "Special passenger working" in build_text(row(), "2026-12-05")
    assert build_text(row(category="air", subtype="military-transport"), "2026-12-05") is None
    assert len(build_text(row(name="x"*500), "2026-12-05")) <= 280

def test_freshness_and_score():
    assert candidates([row()], NOW)
    assert not candidates([row(score=20)], NOW)
    assert not candidates([row(last_seen=(NOW-timedelta(hours=1)).isoformat())], NOW)

def test_dedup(tmp_path):
    class History:
        def sightings_on(self, day):
            return [row()]
    with patch("app.social_buffer.submit", return_value="post-id") as submit:
        for _ in range(2):
            tick(History(), tmp_path / "social.sqlite", "fake", "channel", "draft", NOW)
        assert submit.call_count == 1
