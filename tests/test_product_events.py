"""Every usage event the page sends is one the server accepts.

The page counted 29 kinds of event the server turned away with a 400, so
each showed as an error in the browser and the count was lost.
"""
import re
from pathlib import Path

from app.product import ALLOWED_EVENTS, ProductAnalytics

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def _sent_events() -> set[str]:
    js = APP_JS.read_text(encoding="utf-8")
    names: set[str] = set()
    for match in re.finditer(r"\btrackProduct\(", js):
        depth, arg = 0, ""
        for ch in js[match.end():match.end() + 200]:          # the first argument only
            if ch in "([":
                depth += 1
            elif ch in ")]":
                if depth == 0:
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                break
            arg += ch
        # A name, not the comparison it is chosen by ("choice?.outcome==='accepted'?...").
        names |= {n for n in re.findall(r"'([a-z_]+)'", arg) if "_" in n or n in {"app_open"}}
    return names


def test_every_event_the_page_sends_is_accepted():
    sent = _sent_events()
    assert len(sent) > 40                                     # the scan found them
    assert sorted(sent - ALLOWED_EVENTS) == []


def test_unknown_events_are_still_refused(tmp_path):
    analytics = ProductAnalytics(tmp_path / "p.sqlite3", enabled=True)
    assert analytics.record("s1", "journey_planned", "car")
    assert not analytics.record("s1", "made_up_event", "")
