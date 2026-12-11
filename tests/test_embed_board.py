"""The live departures board other websites embed: the backlink widget."""
from dataclasses import replace
from datetime import datetime

from app import main
from app.embed_pages import clamp_rows, clean_theme, embed_board, snippet
from app.visits import embed_reload
from tests.test_seo_pages import FakePlaces, _client

RUGBY = {"name": "Rugby", "crs": "RUG", "path": "/station/rugby-rug"}


def test_the_board_is_small_self_contained_and_refreshes_itself():
    board = FakePlaces().rail_board("RUG", 12)
    html = embed_board("https://activityradar.uk", RUGBY, board, rows=3, theme="dark", now=datetime(2026, 12, 11, 17, 12))
    assert html.count("<tr>") == 3                                  # rows=3
    assert "Birmingham New Street" in html and ("8 min late" in html or "Expected 17:24" in html)
    assert "Cancelled" in html and 'class="s bad"' in html
    assert '<meta http-equiv="refresh" content="60">' in html and '<meta name="robots" content="noindex">' in html
    assert '<body class="dark">' in html and "<script" not in html
    assert 'href="https://activityradar.uk/station/rugby-rug" target="_blank"' in html
    assert "Departures are loading" in embed_board("https://x", RUGBY, None)
    assert "No departures from Rugby" in embed_board("https://x", RUGBY, {"departures": []})
    assert (clamp_rows("40"), clamp_rows("1"), clamp_rows("x"), clean_theme("neon"), clean_theme("AUTO")) == (10, 3, 6, "light", "auto")


def test_the_code_to_copy_has_a_plain_link_outside_the_frame():
    """A link inside an iframe counts for the framed page; the one that helps search is outside it."""
    code = snippet("https://activityradar.uk", RUGBY)
    frame, link = code.split("</iframe>")
    assert 'src="https://activityradar.uk/embed/station/rugby-rug"' in frame and 'loading="lazy"' in frame
    assert '<a href="https://activityradar.uk/station/rugby-rug">Rugby live train times</a> from Activity Radar' in link
    assert "nofollow" not in link
    assert 'src="https://activityradar.uk/embed/station/rugby-rug?rows=8&amp;theme=auto"' in snippet(
        "https://activityradar.uk", RUGBY, rows=8, theme="auto")


def test_only_the_board_may_be_framed_by_other_sites(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "settings", replace(main.settings, public_deployment=True))
    board = client.get("/embed/station/rugby-rug?rows=4")
    assert board.status_code == 200 and "Rugby departures" in board.text
    assert "x-frame-options" not in board.headers
    assert "frame-ancestors *" in board.headers["content-security-policy"]
    assert "noindex" in board.headers["x-robots-tag"]
    page = client.get("/station/rugby-rug")
    assert page.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    # The station page offers the code.
    assert "Put live Rugby departures on your website" in page.text and "&lt;iframe src=" in page.text
    moved = client.get("/embed/station/rug", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"].startswith("/embed/station/rugby-rug?rows=6")
    assert client.get("/embed/station/nowhere-zzz").status_code == 404
    widgets = client.get("/widgets")
    assert widgets.status_code == 200 and "Live train departures for your website" in widgets.text


def test_a_board_reloading_itself_is_not_a_new_visit():
    assert embed_reload("/embed/station/rugby-rug", "", "activityradar.uk")
    assert embed_reload("/embed/station/rugby-rug", "https://activityradar.uk/embed/station/rugby-rug", "activityradar.uk")
    assert not embed_reload("/embed/station/rugby-rug", "https://www.rugbyobserver.co.uk/", "activityradar.uk")
    assert not embed_reload("/station/rugby-rug", "", "activityradar.uk")
