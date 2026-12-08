import json
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import app.collectors.bods as bods_module
from app.collectors.bods import BODSCollector
from app.collectors.stomp_client import MultiplexStompFeed, StompFeed, _MultiplexListener, _session_retry_seconds
from app.models import Vehicle
from app.reference_data import merge_station_file


def test_env_migration_searches_downloaded_previous_builds():
    script = Path("migrate_env.ps1").read_text(encoding="utf-8")

    assert "GetFolderPath('UserProfile')" in script
    assert "Join-Path $userProfile 'Downloads'" in script
    assert "Get-ChildItem -LiteralPath $dir.FullName" in script


def test_windows_launcher_restores_and_backs_up_credentials_with_dpapi():
    migration = Path("migrate_env.ps1").read_text(encoding="utf-8")
    backup = Path("backup_credentials.ps1").read_text(encoding="utf-8")
    launcher = Path("run.bat").read_text(encoding="utf-8")

    assert "credentials.v1.json" in migration
    assert "ProtectedData]::Unprotect" in migration
    assert "DataProtectionScope]::CurrentUser" in migration
    assert migration.index("$protectedValues.ContainsKey($key)") < migration.index("foreach ($dir in $previous)", migration.index("foreach ($key in $keys)"))

    assert "ProtectedData]::Protect" in backup
    assert "DataProtectionScope]::CurrentUser" in backup
    assert "SetAccessRuleProtection($true, $false)" in backup
    assert "Move-Item -LiteralPath $temporaryPath" in backup
    assert backup.index("Set-Acl -LiteralPath $temporaryPath") < backup.index("Move-Item -LiteralPath $temporaryPath")

    assert "missingNetworkRailPassword" in migration
    assert 'set "CONFIG_RESULT=%ERRORLEVEL%"' in launcher
    assert launcher.index("repair_env.ps1") < launcher.index("backup_credentials.ps1")


def test_tomtom_setup_hides_key_entry_and_zeros_plaintext_bridge():
    script = Path("configure_traffic.ps1").read_text(encoding="utf-8")

    assert "Read-Host 'TomTom API key' -AsSecureString" in script
    assert "ZeroFreeBSTR" in script
    assert "maps/orbis/traffic/flow/raster/tile" in script
    assert "TomTom-Api-Key" in script
    assert script.index("Invoke-WebRequest") < script.index("Set-DotEnvValue 'TOMTOM_TRAFFIC_API_KEY'")
    assert "backup_credentials.ps1" in script


def test_station_file_merge_preserves_existing_rows_and_cleans_temp_file(tmp_path: Path):
    station_file = tmp_path / "stations.json"
    merge_station_file(station_file, {"00001": {"name": "One"}})
    count = merge_station_file(station_file, {"00002": {"name": "Two"}})

    assert count == 2
    assert set(json.loads(station_file.read_text(encoding="utf-8"))) == {"00001", "00002"}
    assert not station_file.with_suffix(".json.tmp").exists()


def test_stomp_stop_waits_for_worker_shutdown():
    class ControlledFeed(StompFeed):
        def __init__(self):
            super().__init__(SimpleNamespace(), state=None, name="test", topic="test")
            self.started = Event()
            self.finished = Event()

        def _run(self):
            self.started.set()
            self._stop.wait()
            time.sleep(0.05)
            self.finished.set()

    feed = ControlledFeed()
    feed.start()
    assert feed.started.wait(1)
    feed.stop()

    assert feed.finished.is_set()
    assert not feed._thread.is_alive()


def test_multiplex_stomp_dispatches_frames_identified_by_subscription_id():
    received = []
    feed = SimpleNamespace(
        name="td", topic="/topic/TD_ALL_SIG_AREA",
        handle_message=received.append,
    )
    owner = SimpleNamespace(feeds=[feed], last_error=None, terminal_error=None)

    _MultiplexListener(owner).on_message(SimpleNamespace(
        headers={"subscription": "ukradar-td"}, body="rail-frame",
    ))

    assert received == ["rail-frame"]


def test_multiplex_uses_network_rail_host_and_nondurable_broker_session(monkeypatch):
    calls = {"connection": [], "connect": [], "subscribe": []}
    settings = SimpleNamespace(
        credentials_present=True, network_rail_host="feed.test", network_rail_port=61618,
        network_rail_username="user", network_rail_password="secret",
    )
    feed = SimpleNamespace(
        name="trust", topic="/topic/TRAIN_MVT_ALL_TOC",
        set_status=lambda *args, **kwargs: None,
    )
    owner = MultiplexStompFeed(settings, [feed])

    class Connection:
        def set_listener(self, *args):
            pass

        def connect(self, **kwargs):
            calls["connect"].append(kwargs)

        def subscribe(self, **kwargs):
            calls["subscribe"].append(kwargs)
            owner._stop.set()

        def is_connected(self):
            return False

    def connection_factory(*args, **kwargs):
        calls["connection"].append((args, kwargs))
        return Connection()

    monkeypatch.setattr("app.collectors.stomp_client.stomp.Connection11", connection_factory)
    owner._run()

    assert calls["connection"][0][1]["vhost"] == "feed.test"
    assert calls["connect"] == [{"login": "user", "passcode": "secret", "wait": True}]
    assert calls["subscribe"] == [{
        "destination": "/topic/TRAIN_MVT_ALL_TOC", "id": "ukradar-trust", "ack": "auto",
    }]


def test_broker_session_retry_uses_bounded_exponential_backoff():
    assert [_session_retry_seconds(attempt) for attempt in range(1, 7)] == [900, 1800, 3600, 7200, 7200, 7200]


def test_successful_bods_snapshot_clears_predictions_removed_upstream(monkeypatch):
    settings = SimpleNamespace(
        bods_api_key="", bods_max_age_seconds=300, bods_poll_seconds=10,
    )

    class State:
        def source(self, name):
            return None

        def set_source(self, status):
            if status.mode == "ready":
                collector._stop.set()

        def upsert(self, vehicle, owned=False):
            raise AssertionError("empty snapshot should not upsert")

    collector = BODSCollector(settings, State())
    collector._update_predictions([{
        "stop_ref": "STOP1", "expected": "2099-01-01T00:00:00+00:00",
    }])
    collector._fetch = lambda: (b"snapshot", "application/test", "bulk-siri")
    monkeypatch.setattr(bods_module, "parse_bods_payload", lambda payload, content_type: [])
    monkeypatch.setattr(bods_module, "parse_siri_predictions_from_payload", lambda payload, content_type: [])

    collector._run()

    assert collector._stop_predictions == {}


def test_empty_gtfs_snapshot_uses_siri_vm_fallback(monkeypatch):
    settings = SimpleNamespace(
        bods_api_key="secret", bods_max_age_seconds=300, bods_poll_seconds=10,
    )
    now = datetime.now(timezone.utc)
    fallback_bus = Vehicle(
        id="bus:test:1", type="bus", name="Bus 1", lat=52.48, lon=-1.9,
        source="DfT Bus Open Data Service", last_updated=now,
    )

    class State:
        def __init__(self):
            self.rows = []

        def source(self, name):
            return None

        def set_source(self, status):
            if status.mode == "live":
                collector._stop.set()

        def upsert(self, vehicle, owned=False):
            self.rows.append(vehicle)

    state = State()
    collector = BODSCollector(settings, state)
    collector._fetch = lambda: (b"empty-gtfs", "application/x-protobuf", "gtfs-rt")
    collector._fetch_siri = lambda: (b"siri", "application/xml", "siri-vm")
    monkeypatch.setattr(
        bods_module,
        "parse_bods_payload",
        lambda payload, content_type: [fallback_bus] if payload == b"siri" else [],
    )
    monkeypatch.setattr(bods_module, "parse_siri_predictions_from_payload", lambda *_: [])

    collector._run()

    assert [row.id for row in state.rows] == ["bus:test:1"]


def test_on_the_bulk_fallback_the_status_says_why_the_live_api_was_passed_over(monkeypatch):
    # The map fell back to the slower bulk download with no trace of why.
    settings = SimpleNamespace(bods_api_key="secret", bods_max_age_seconds=300, bods_poll_seconds=10,
                               bods_api_url="https://api.invalid/gtfsrt", bods_bulk_url="https://bulk.invalid/x.zip")
    now = datetime.now(timezone.utc)
    bus = Vehicle(id="bus:test:2", type="bus", name="Bus 2", lat=52.5, lon=-1.4,
                  source="DfT Bus Open Data Service", last_updated=now)
    seen = []

    class State:
        def source(self, name):
            return None

        def set_source(self, status):
            seen.append(status)
            if status.mode == "live":
                collector._stop.set()

        def upsert(self, vehicle, owned=False):
            pass

    class Response:
        def __init__(self, status, content=b""):
            self.status_code, self.content, self.headers = status, content, {"content-type": "application/zip"}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    collector = BODSCollector(settings, State())
    collector._session = SimpleNamespace(get=lambda url, **kw: Response(403) if "api.invalid" in url else Response(200, b"zip"))
    collector._fetch_siri = lambda: (_ for _ in ()).throw(RuntimeError("HTTP 503"))
    monkeypatch.setattr(bods_module, "parse_bods_payload", lambda payload, content_type: [bus])
    monkeypatch.setattr(bods_module, "parse_siri_predictions_from_payload", lambda *_: [])
    collector._run()
    live = seen[-1]
    assert live.mode == "live" and "bulk SIRI-VM fallback" in live.message
    assert "API: GTFS-RT:" in live.message and "403" in live.message and "503" in live.message
    assert "secret" not in live.message


def test_live_bus_requests_name_an_area_as_bods_now_requires():
    # BODS answered 403 "add some parameters" to an unfiltered national request.
    settings = SimpleNamespace(bods_api_key="k", bods_api_url="https://api.invalid/gtfsrt/",
                               bods_siri_url="https://api.invalid/siri/", bods_bounding_box="-8.7,49.8,1.8,60.9")
    asked = []

    class Response:
        status_code, content, headers = 200, b"pb", {"content-type": "application/x-protobuf"}

        def raise_for_status(self):
            pass

    collector = BODSCollector(settings, SimpleNamespace())
    collector._session = SimpleNamespace(get=lambda url, params=None, **kw: asked.append(params) or Response())
    assert collector._fetch()[2] == "gtfs-rt"
    collector._fetch_siri()
    assert all(p == {"api_key": "k", "boundingBox": "-8.7,49.8,1.8,60.9"} for p in asked) and len(asked) == 2


def test_live_buses_are_fetched_every_minute_when_nobody_is_watching_them(monkeypatch):
    # 3.6 MB a poll: every 15 s is about 20 GB a day, needed only while someone looks.
    import app.bus_interest as interest
    from app.collectors.bods import IDLE_POLL_SECONDS
    settings = SimpleNamespace(bods_api_key="k", bods_max_age_seconds=300, bods_poll_seconds=15)
    now = datetime.now(timezone.utc)
    bus = Vehicle(id="bus:test:3", type="bus", name="Bus 3", lat=52.5, lon=-1.4,
                  source="DfT Bus Open Data Service", last_updated=now)
    monkeypatch.setattr(bods_module, "parse_bods_payload", lambda payload, content_type: [bus])
    monkeypatch.setattr(bods_module, "parse_siri_predictions_from_payload", lambda *_: [])

    def waits(watching: bool) -> float:
        state = SimpleNamespace(source=lambda name: None, set_source=lambda status: None, upsert=lambda v, owned=False: None)
        collector = BODSCollector(settings, state)
        collector._fetch = lambda: (b"pb", "application/x-protobuf", "gtfs-rt")
        collector.learn_in_background = lambda rows: None
        asked = []
        collector._stop = SimpleNamespace(is_set=lambda: bool(asked), wait=lambda seconds: asked.append(seconds))
        monkeypatch.setattr(interest, "_last", interest.time.monotonic() if watching else 0.0)
        collector._run()
        return asked[0]

    assert waits(False) >= IDLE_POLL_SECONDS - 5
    assert waits(True) <= 15
    monkeypatch.setattr(interest, "_last", interest.time.monotonic() - interest.WATCHING_SECONDS - 1)
    assert not interest.watched()


def test_live_buses_show_their_route_number_at_once_not_the_timetable_route_id(tmp_path, monkeypatch):
    # The live API gives route id "46243"; people know it as the X6.
    import sqlite3
    from app.bus_timetable import BusTimetableService
    service = BusTimetableService.__new__(BusTimetableService)
    monkeypatch.setattr(service, "_db", lambda region: tmp_path / f"{region}.sqlite", raising=False)
    with sqlite3.connect(tmp_path / "east_midlands.sqlite") as con:
        con.execute("CREATE TABLE routes(route_id TEXT PRIMARY KEY, agency_id TEXT, short_name TEXT, long_name TEXT)")
        con.execute("INSERT INTO routes VALUES('46243','OP1','X6','Leicester - Coventry')")
    assert service.route_name("46243") == "X6" and service.route_name("1") is None
    now = datetime.now(timezone.utc)
    bus = Vehicle(id="bus:46243:1", type="bus", name="Bus 46243", lat=52.5, lon=-1.4, route="46243",
                  position_label="Live GPS from DfT BODS GTFS-RT", source="DfT Bus Open Data Service", last_updated=now)
    collector = BODSCollector(SimpleNamespace(bods_api_key="k"), SimpleNamespace())
    collector.route_name = service.route_name
    collector.label_from_timetable([bus], lookups=False)
    assert bus.route == "X6" and bus.name == "Bus X6"


def test_a_train_of_an_operator_with_one_electric_fleet_is_drawn_as_that_class():
    from app.train_formation import describe
    train = SimpleNamespace(train_category="OO", headcode="2A10", power_type="EMU", timing_load=None, formation=[], booked_speed="75")
    merseyrail = describe(SimpleNamespace(**{**vars(train), "operator": "Merseyrail"}), None)
    assert merseyrail["class"] == "777" and merseyrail["inferred"] and not merseyrail["generic"]
    southern = describe(SimpleNamespace(**{**vars(train), "operator": "Southern"}), None)
    assert southern["generic"]                                  # several fleets: not guessed
