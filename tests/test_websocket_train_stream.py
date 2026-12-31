import dataclasses
import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import main, live_map  # main first: it brings the others in
from app.models import Vehicle
from app.state import LiveState


def _train(identifier: str, seconds_ago: int) -> Vehicle:
    return Vehicle(
        id=identifier, type="train", name=identifier[-4:], lat=52.5, lon=-1.5,
        source="test", last_updated=datetime.now(timezone.utc) - timedelta(seconds=seconds_ago),
    )


def test_websocket_payload_carries_server_clock_and_keeps_capped_trains_stable(monkeypatch):
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    monkeypatch.setattr(live_map, "settings", dataclasses.replace(live_map.settings, train_max_stream=100))
    # 120 trains at national zoom with a 100 train cap.
    for index in range(120):
        train = _train(f"td:XX:{index:04d}", 300 - index)
        train.cool_candidate = True
        live._vehicles[train.id] = train
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 54], "zoom": 8, "types": ["train"]})
        first = socket.receive_json()
        while "activities" not in first:
            first = socket.receive_json()
        assert abs(first["server_time_ms"] - time.time() * 1000) < 5000
        shown = {row["id"] for row in first["activities"]}
        assert len(shown) == 100
        # The oldest (currently hidden) trains report again. Without sticky
        # selection they would evict 20 trains already on this viewer's map.
        for index in range(20):
            train = _train(f"td:XX:{index:04d}", 0)
            train.last_updated = datetime.now(timezone.utc) + timedelta(seconds=index + 1)
            live.upsert(train)
        update = socket.receive_json()
        delta = update.get("activity_delta") or {}
        assert delta.get("remove", []) == []
        assert all(row["id"] in shown for row in delta.get("upsert", []))


def test_websocket_sends_sources_only_when_they_change_and_no_unused_fields(monkeypatch):
    # The source list was 12 KB of every message, every second; the train
    # delay history (never read by the map) another 450 bytes a train.
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    train = _train("td:XX:0001", 0)
    train.delay_history = [{"at": "08:00", "delay": 3}]
    live._vehicles[train.id] = train
    sent_before = live_map.stats["bytes"]
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 54], "zoom": 10, "types": ["train"]})
        first = socket.receive_json()
        assert "sources" in first and "summary" in first          # the first message on a socket has them
        while "activities" not in first:
            first = socket.receive_json()
        assert "delay_history" not in first["activities"][0]
        # A feed reporting again changes only its clock: not worth resending.
        from app.models import SourceStatus
        live.set_source(SourceStatus(name="trust", enabled=True, connected=True, mode="live", message="Live • 1,056 messages",
                                     last_message_at=datetime.now(timezone.utc), messages_seen=1))
        update = socket.receive_json()
        live.set_source(SourceStatus(name="trust", enabled=True, connected=True, mode="live", message="Live • 1,057 messages",
                                     last_message_at=datetime.now(timezone.utc), messages_seen=2))
        moved = _train("td:XX:0001", 0)
        moved.lat = 52.6
        moved.last_updated = datetime.now(timezone.utc) + timedelta(seconds=5)
        live.upsert(moved)
        update = socket.receive_json()
        assert "activity_delta" in update and "sources" not in update and "summary" not in update
    assert live_map.stats["bytes"] > sent_before


def test_a_moved_train_is_sent_as_the_fields_that_changed(monkeypatch):
    # Every move resent the whole record (~3 KB, ~60 fields), and the stream
    # counts went with every message: most of Render's bandwidth.
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    train = _train("td:XX:0001", 0)
    train.operator, train.origin, train.destination = "Southeastern", "London Charing Cross", "Dartford"
    live._vehicles[train.id] = train
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 54], "zoom": 10, "types": ["train"], "patches": True})
        first = socket.receive_json()
        while "activities" not in first:
            first = socket.receive_json()
        assert "stream" in first
        moved = _train("td:XX:0001", 0)
        moved.operator, moved.origin, moved.destination = "Southeastern", "London Charing Cross", "Dartford"
        moved.lat = 52.6
        moved.last_updated = datetime.now(timezone.utc) + timedelta(seconds=5)
        live.upsert(moved)
        update = socket.receive_json()
        while not (update.get("activity_delta") or {}).get("patch"):
            update = socket.receive_json()
        delta = update["activity_delta"]
        assert delta["upsert"] == [] and len(delta["patch"]) == 1
        change = delta["patch"][0]
        assert change["id"] == "td:XX:0001" and change["lat"] == 52.6 and "last_updated" in change
        assert "operator" not in change and "origin" not in change
        assert "stream" not in update                 # unchanged counts are not resent


def test_an_older_page_still_gets_whole_records(monkeypatch):
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    live._vehicles["td:XX:0001"] = _train("td:XX:0001", 0)
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 54], "zoom": 10, "types": ["train"]})
        first = socket.receive_json()
        while "activities" not in first:
            first = socket.receive_json()
        moved = _train("td:XX:0001", 0)
        moved.lat = 52.6
        moved.last_updated = datetime.now(timezone.utc) + timedelta(seconds=5)
        live.upsert(moved)
        update = socket.receive_json()
        while not (update.get("activity_delta") or {}).get("upsert"):
            update = socket.receive_json()
        assert update["activity_delta"]["upsert"][0]["name"] == "0001" and "patch" not in update["activity_delta"]
        assert "stream" in update


def _plane(mach: float, lat: float, seconds: int) -> Vehicle:
    return Vehicle(id="aircraft:4d2384", type="aircraft", name="RYR1", lat=lat, lon=-1.5, source="test",
                   mach=mach, wind_speed_kt=30, altitude_ft=24000,
                   last_updated=datetime.now(timezone.utc) + timedelta(seconds=seconds))


def _next_patch(socket):
    update = socket.receive_json()
    while not (update.get("activity_delta") or {}).get("patch"):
        update = socket.receive_json()
    return update["activity_delta"]["patch"][0]


def test_a_plane_nobody_has_open_moves_without_its_panel_detail(monkeypatch):
    # Mach, wind and the rest are read only in the open plane's panel; they
    # were about 40% of the stream with the aircraft layer on.
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    live._vehicles["aircraft:4d2384"] = _plane(0.70, 52.5, 0)
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 54], "zoom": 8, "types": ["aircraft"], "patches": True})
        first = socket.receive_json()
        while "activities" not in first:
            first = socket.receive_json()
        assert first["activities"][0]["mach"] == 0.70          # whole record when it first appears
        live.upsert(_plane(0.72, 52.6, 5))
        change = _next_patch(socket)
        assert change["lat"] == 52.6 and "mach" not in change
        # Opened: the detail it missed arrives at once, then with every move.
        socket.send_json({"action": "watching", "activity_id": "aircraft:4d2384"})
        change = _next_patch(socket)
        assert change["mach"] == 0.72 and "lat" not in change
        live.upsert(_plane(0.74, 52.7, 10))
        change = _next_patch(socket)
        assert change["mach"] == 0.74 and change["lat"] == 52.7


def test_a_pan_sends_what_entered_and_left_not_everything_again(monkeypatch):
    live = LiveState()
    monkeypatch.setattr(main, "state", live)
    stays = _plane(0.70, 52.5, 0)
    leaves = Vehicle(id="aircraft:north", type="aircraft", name="N1", lat=53.8, lon=-1.5, source="test",
                     last_updated=datetime.now(timezone.utc))
    arrives = Vehicle(id="aircraft:south", type="aircraft", name="S1", lat=51.2, lon=-1.5, source="test",
                      last_updated=datetime.now(timezone.utc))
    for plane in (stays, leaves, arrives):
        live._vehicles[plane.id] = plane
    client = TestClient(main.app)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket:
        socket.send_json({"action": "viewport", "bbox": [-3, 52, 0, 54], "zoom": 8, "types": ["aircraft"], "patches": True})
        first = socket.receive_json()
        while "activities" not in first:
            first = socket.receive_json()
        assert {row["id"] for row in first["activities"]} == {"aircraft:4d2384", "aircraft:north"}
        socket.send_json({"action": "viewport", "bbox": [-3, 51, 0, 53], "zoom": 8, "types": ["aircraft"], "patches": True})
        update = socket.receive_json()
        while not (update.get("activity_delta") or {}).get("viewport"):
            assert "activities" not in update
            update = socket.receive_json()
        delta = update["activity_delta"]
        assert [row["id"] for row in delta["upsert"]] == ["aircraft:south"]
        assert delta["remove"] == ["aircraft:north"] and "patch" not in delta


def test_changes_are_all_a_browser_needs_to_hold_the_same_rows():
    """Apply each message's changes as the browser does: it ends with what the map shows."""
    import random
    rng = random.Random(8)
    fields = ["lat", "lon", "platform", "delay", "mach", "roll_deg"]           # the last two are the open panel's

    def some_rows():
        return {str(n): {"id": str(n), **{f: rng.randint(0, 3) for f in fields if rng.random() < .8}} for n in range(30) if rng.random() < .8}
    held, browser = {}, {}
    for watched in [None, None, "3", "3", None, "7"] * 5:
        rows = some_rows()
        delta, held = live_map._changes(held, rows, watched, True)
        for key in delta["remove"]:
            del browser[key]
        for row in delta["upsert"]:
            browser[row["id"]] = dict(row)
        for change in delta.get("patch", []):
            row = browser[change["id"]]
            for gone in change.pop("$unset", []):
                del row[gone]
            row.update(change)
        assert browser == held                                                 # the server knows what the browser has
        for key, row in rows.items():
            shown = {f: v for f, v in browser[key].items() if key == watched or f not in live_map.PANEL_ONLY_FIELDS}
            assert shown == {f: v for f, v in row.items() if key == watched or f not in live_map.PANEL_ONLY_FIELDS}
        assert set(browser) == set(rows)
