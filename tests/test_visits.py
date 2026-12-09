"""Cookieless visit counts (app/visits.py) and the /stats page."""
from datetime import date

from app.visits import VisitCounter, counted, page_kind, referrer_site

PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
DESKTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def test_only_people_loading_pages_are_counted() -> None:
    assert counted("GET", "/", 200, "text/html; charset=utf-8", PHONE)
    assert counted("GET", "/station/hinckley-hnk", 200, "text/html", DESKTOP)
    assert not counted("GET", "/api/places", 200, "text/html", PHONE)
    assert not counted("GET", "/static/app.js", 200, "text/javascript", PHONE)
    assert not counted("GET", "/", 200, "text/html", "Mozilla/5.0 (compatible; Googlebot/2.1)")
    assert not counted("GET", "/", 200, "text/html", "Twitterbot/1.0")
    assert not counted("GET", "/", 404, "text/html", PHONE)
    assert not counted("HEAD", "/", 200, "text/html", PHONE)
    assert not counted("GET", "/", 200, "text/html", "")


def test_pages_sites_and_kinds_are_named_plainly() -> None:
    assert page_kind("/station/hinckley-hnk") == "/station/*"
    assert page_kind("/") == "/"
    assert page_kind("/about") == "/about"
    assert referrer_site("https://t.co/abc", "activityradar.uk") == "x.com (Twitter)"
    assert referrer_site("https://www.google.co.uk/", "activityradar.uk") == "google.co.uk"
    assert referrer_site("https://activityradar.uk/station/x", "activityradar.uk") is None
    assert referrer_site("", "activityradar.uk") is None


def test_visitors_are_counted_once_a_day_and_nothing_about_them_is_stored(tmp_path) -> None:
    day = [date(2026, 12, 9)]
    counter = VisitCounter(tmp_path / "visits.sqlite", today=lambda: day[0])
    for path in ("/", "/station/hinckley-hnk", "/station/leicester-lei"):
        counter.record(path=path, ip="203.0.113.7", user_agent=PHONE, referer="https://t.co/x", country="GB",
                       own_host="activityradar.uk")
    counter.record(path="/", ip="198.51.100.2", user_agent=DESKTOP, country="IE", own_host="activityradar.uk")
    report = counter.report()
    assert report["days"] == [{"day": "2026-12-09", "views": 4, "visitors": 2}]
    assert dict(report["kinds"])["/station/*"] == 2
    assert dict(report["referrers"])["x.com (Twitter)"] == 3
    assert dict(report["countries"]) == {"GB": 3, "IE": 1}
    assert dict(report["devices"]) == {"Phone or tablet": 3, "Computer": 1}
    raw = (tmp_path / "visits.sqlite").read_bytes()
    assert b"203.0.113.7" not in raw and b"iPhone" not in raw

    # A restart the same day carries on from the stored totals.
    again = VisitCounter(tmp_path / "visits.sqlite", today=lambda: day[0])
    again.record(path="/", ip="192.0.2.9", user_agent=DESKTOP, own_host="activityradar.uk")
    assert again.report()["days"][0] == {"day": "2026-12-09", "views": 5, "visitors": 3}

    # The next day starts afresh: the same person counts again.
    day[0] = date(2026, 12, 10)
    again.record(path="/", ip="192.0.2.9", user_agent=DESKTOP, own_host="activityradar.uk")
    rows = again.report()["days"]
    assert rows[0] == {"day": "2026-12-10", "views": 1, "visitors": 1}
    assert again.report()["views"] == 6


def test_stats_page_needs_the_token_and_counts_page_loads(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import main
    from app.visits import VisitCounter
    monkeypatch.setattr(main, "_visit_counter", VisitCounter(tmp_path / "v.sqlite"))
    client = TestClient(main.app)
    from dataclasses import replace
    monkeypatch.setattr(main, "settings", replace(main.settings, stats_token=""))
    assert client.get("/stats?key=").status_code == 404
    monkeypatch.setattr(main, "settings", replace(main.settings, stats_token="s3cret-token"))
    assert client.get("/stats?key=wrong").status_code == 404
    client.get("/about", headers={"user-agent": PHONE})
    page = client.get("/stats?key=s3cret-token", headers={"user-agent": PHONE})
    assert page.status_code == 200 and "Visits" in page.text and page.headers["x-robots-tag"] == "noindex"
    data = client.get("/stats?key=s3cret-token&format=json").json()
    assert data["views"] >= 1 and dict(data["kinds"]).get("/about") == 1
    assert "Disallow: /stats" in client.get("/robots.txt").text
