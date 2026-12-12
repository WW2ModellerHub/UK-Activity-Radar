"""The live TV screen (/tv) made for a 24/7 stream."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

from app import main
from app.tv import AREAS, positions, snapshot, ticker
from tests.test_seo_pages import _client

RAIL = {
    "running": 2400, "late": 300, "cancelled": 12, "percent_on_time": 87,
    "worst_operator": {"operator": "Northern", "late": 80, "running": 300, "percent_late": 27, "average_delay": 9},
    "best_operator": {"operator": "Merseyrail", "late": 1, "running": 60, "percent_late": 2, "average_delay": 1},
    "biggest_delay": {"id": "x", "train": "1A23", "operator": "Avanti West Coast", "destination": "London Euston", "minutes": 74},
    "worst_stretch": {"from": "Leeds", "to": "York", "late": 9, "average_delay": 12},
}
SKY = {"up": 640, "military": 7, "rare": 2, "rescue": 1,
       "star": {"model_name": "Airbus A400M Atlas", "region": "Oxfordshire"},
       "highest": {"model_name": "Gulfstream G650", "altitude_ft": 49000},
       "fastest": {"model_name": "Boeing 777-300ER", "speed_kt": 612},
       "busiest_airline": {"operator": "easyJet", "count": 61}}
UK = {"rows": [{"label": "TRAINS", "headline": "2,400 trains running"},
               {"label": "ROADS", "headline": "41 closures and incidents", "detail": "M25", "tone": "late"},
               {"label": "FLOODS", "headline": "No flood warnings", "detail": "", "tone": "good"}]}
OPERATORS = [
    {"operator": "Northern", "running": 300, "late": 80, "cancelled": 4, "average_delay": 9,
     "worst": [{"name": "2B11", "destination": "Leeds", "delay_minutes": 31}, {"name": "2C00", "cancelled": True}]},
    {"operator": "Avanti West Coast", "running": 40, "late": 5, "cancelled": 0, "average_delay": 6,
     "worst": [{"name": "1A23", "destination": "London Euston", "delay_minutes": 74}]},
    {"operator": "Great Western Railway", "running": 30, "late": 2, "cancelled": 0,
     "worst": [{"name": "5C65", "destination": "LAIRA T.& R.S.M.D.", "delay_minutes": 78},
               {"name": "1C74", "destination": "PLYMOUTH", "delay_minutes": 47}]},
    {"operator": "Tiny Railway", "running": 3, "late": 3, "cancelled": 0, "worst": []},
]


def test_the_snapshot_says_what_the_screen_shows():
    data = snapshot(RAIL, SKY, UK, OPERATORS, datetime(2026, 12, 12, 18, 5))
    assert data["tiles"]["trains"]["big"] == "2,400" and "87% on time" in data["tiles"]["trains"]["detail"]
    assert data["tiles"]["sky"]["big"] == "640" and "7 military" in data["tiles"]["sky"]["detail"]
    # Worst first; a company with too few trains to judge is left out.
    assert [o["operator"] for o in data["operators"]] == ["Northern", "Avanti West Coast", "Great Western Railway"]
    assert data["operators"][0]["on_time"] == 72
    # Biggest delay first; a cancelled train is not "delayed".
    # An empty train going to the depot is not news; names are tidied.
    assert [t["train"] for t in data["delayed"]] == ["1A23", "1C74", "2B11"]
    assert data["delayed"][1]["destination"] == "Plymouth"
    assert data["sky_rows"][0] == {"label": "Star of the sky", "text": "Airbus A400M Atlas", "detail": "Oxfordshire"}
    assert [r["label"] for r in data["disruption"]] == ["ROADS", "FLOODS"]
    assert data["areas"] is AREAS and len(AREAS) >= 8


def test_the_ticker_is_plain_sentences():
    lines = ticker(RAIL, SKY, UK, [{"train": "1A23", "operator": "Avanti West Coast", "destination": "London Euston", "minutes": 74}])
    assert lines[0] == "87% of 2,400 trains are on time or under 5 minutes late."
    assert "Biggest delay: Avanti West Coast 1A23 to London Euston, 74 minutes late." in lines
    assert "Look up: an Airbus A400M Atlas over Oxfordshire." in lines
    assert "41 closures and incidents." in lines
    assert ticker({}, {}, {}, []) == ["Live trains, aircraft and disruption across the UK."]


def _vehicle(**kw):
    base = dict(type="train", lat=52.5, lon=-1.5, delay_minutes=None, headcode=None, name=None, cancelled_at=None,
                heading=None, bearing=None, cool_subtype=None, cool_score=0, emergency=None)
    return SimpleNamespace(**(base | kw))


def test_positions_are_compact_and_stay_in_the_box():
    items = [
        _vehicle(delay_minutes=7, headcode="1A23"),
        _vehicle(cancelled_at=datetime.now(timezone.utc)),                 # cancelled: not drawn
        _vehicle(lat=57.0),                                                 # outside the box
        _vehicle(type="aircraft", heading=271.6, cool_subtype="military-tanker"),
        _vehicle(type="aircraft", bearing=10, emergency="7700"),
        _vehicle(type="aircraft", cool_score=80),
        _vehicle(type="bus"),
    ]
    rows = positions(items, (-2.0, 52.0, -1.0, 53.0))
    assert rows == [["t", 52.5, -1.5, 7, "1A23"], ["a", 52.5, -1.5, 272, "m"], ["a", 52.5, -1.5, 10, "e"], ["a", 52.5, -1.5, 0, "s"]]


def test_the_routes(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "_rail_now", lambda: RAIL)
    monkeypatch.setattr(main, "_sky_now", lambda: SKY)
    monkeypatch.setattr(main, "_now", lambda topic: UK)
    monkeypatch.setattr(main, "_operator_status_rows", lambda: OPERATORS)
    monkeypatch.setattr(main, "_tv_cache", (-1e9, {}))
    page = client.get("/tv")
    assert page.status_code == 200 and 'src="/static/tv.js' in page.text and "<script>" not in page.text
    assert "noindex" in page.headers["x-robots-tag"]
    data = client.get("/api/tv").json()
    assert data["tiles"]["trains"]["big"] == "2,400" and data["ticker"]
    found = client.get("/api/tv/positions", params={"w": -0.6, "s": 51.3, "e": 0.3, "n": 51.7})
    assert found.status_code == 200 and found.json()["box"] == [-1.0, 51.0, 0.5, 52.0]
    assert client.get("/api/tv/positions", params={"w": 20, "s": 51, "e": 21, "n": 52}).status_code == 400


def test_the_screen_can_be_captured_but_not_framed(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(main, "settings", replace(main.settings, public_deployment=True))
    assert "frame-ancestors 'none'" in client.get("/tv").headers["content-security-policy"]
