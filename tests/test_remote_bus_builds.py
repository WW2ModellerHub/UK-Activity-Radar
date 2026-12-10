"""Bus timetable builds on Render Workflows (remote_builds.py, bus_workflow.py)."""
import hashlib
import sqlite3
from pathlib import Path

import requests

from app.bus_timetable import BusTimetableService
from app.remote_builds import RemoteBusBuilds


class _State:
    def set_source(self, status) -> None:
        self.last = status


class _Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class _Api:
    """The Render API: a task run that goes through the given statuses."""

    def __init__(self, statuses, start_fails=False):
        self.statuses, self.start_fails, self.posts, self.gets = list(statuses), start_fails, [], 0

    def post(self, url, headers=None, json=None, timeout=None):
        self.posts.append((url, headers, json))
        if self.start_fails:
            raise requests.ConnectionError("down")
        return _Reply({"id": "trn-1", "status": "pending"})

    def get(self, url, headers=None, timeout=None):
        self.gets += 1
        return _Reply({"id": "trn-1", "status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]})


def _builder(api, on_sleep=None):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds
        if on_sleep:
            on_sleep(clock[0])

    return RemoteBusBuilds("rnd_key", "radar-builds/build_bus_region", session=api, poll_seconds=30,
                           wait_seconds=600, sleep=sleep, clock=lambda: clock[0])


def test_a_region_built_off_server_is_waited_for_until_its_file_is_installed():
    api = _Api(["running", "running", "succeeded"])
    builds = None

    def arrives(now):
        if now >= 60:
            builds.installed("london")

    builds = _builder(api, arrives)
    assert builds("london") is True
    url, headers, body = api.posts[0]
    assert url == "https://api.render.com/v1/task-runs"
    assert headers["Authorization"] == "Bearer rnd_key"
    assert body["task"] == "radar-builds/build_bus_region" and body["input"] == ["london"]
    assert body["idempotencyKey"].startswith("bus-london-")
    assert builds.runs["london"]["status"] == "installed"


def test_anything_going_wrong_hands_the_build_back_to_the_web_server():
    assert _builder(_Api(["running"], start_fails=True))("wales") is False          # API down
    assert _builder(_Api(["running", "failed"]))("wales") is False                  # the run failed
    no_file = _builder(_Api(["succeeded"]))
    assert no_file("wales") is False                                               # it said done, nothing came
    assert no_file.runs["wales"]["status"] == "succeeded, but no file arrived"
    stuck = _builder(_Api(["running"]))
    assert stuck("wales") is False and stuck.runs["wales"]["status"] == "timed out"


def test_the_web_server_builds_nothing_itself_while_a_remote_build_succeeds(tmp_path):
    service = BusTimetableService(tmp_path, _State())
    asked = []
    service.remote_build = lambda region, say: asked.append(region) or True

    class _NoDownload:
        def get(self, *args, **kwargs):
            raise AssertionError("downloaded on the web server")

    service._session = _NoDownload()
    service._building.add("wales")
    service._build_region("wales")
    assert asked == ["wales"] and "wales" not in service._building

    # A remote build that fails: the web server downloads it itself, as before.
    tried = []

    class _Download:
        def get(self, *args, **kwargs):
            tried.append(args[0])
            raise requests.ConnectionError("offline in tests")

    service.remote_build = lambda region, say: False
    service._session = _Download()
    service._build_region("wales")
    assert tried and "wales" in tried[0]


def _region_file(path: Path, marker: str) -> Path:
    with sqlite3.connect(path) as con:
        con.executescript("CREATE TABLE stops(stop_id TEXT); CREATE TABLE trips(trip_id TEXT);"
                          "CREATE TABLE stop_times(trip_id TEXT); CREATE TABLE meta(key TEXT, value TEXT);")
        con.execute("INSERT INTO meta VALUES('marker', ?)", (marker,))
    return path


def test_an_uploaded_region_replaces_the_old_file(tmp_path):
    service = BusTimetableService(tmp_path / "data", _State())
    _region_file(service._db("wales"), "old")
    service._ready_cache["wales"] = (0.0, True)
    built = _region_file(tmp_path / "built.sqlite", "new")
    service.install_built("wales", built)
    with sqlite3.connect(service._db("wales")) as con:
        assert con.execute("SELECT value FROM meta WHERE key='marker'").fetchone()[0] == "new"
    assert not built.exists() and "wales" not in service._ready_cache
    assert not list(service.data_dir.glob("*.installing.sqlite"))


def test_the_upload_endpoint_needs_the_token_and_a_matching_file(tmp_path, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from app import main
    installed = []

    class _Timetables:
        def install_built(self, region, path):
            with sqlite3.connect(path) as con:
                installed.append((region, con.execute("SELECT value FROM meta").fetchone()[0]))

    class _Places:
        bus_timetables = _Timetables()

    monkeypatch.setattr(main, "smart_places", _Places())
    monkeypatch.setattr(main, "settings", replace(main.settings, bus_build_token="t0ken-for-tests"))
    client = TestClient(main.app)
    body = _region_file(tmp_path / "wales.sqlite", "fresh").read_bytes()
    sha = hashlib.sha256(body).hexdigest()
    good = {"Authorization": "Bearer t0ken-for-tests", "X-Content-SHA256": sha}

    assert client.put("/internal/bus-timetables/wales", content=body, headers={**good, "Authorization": "Bearer nope"}).status_code == 404
    assert client.put("/internal/bus-timetables/atlantis", content=body, headers=good).status_code == 404
    assert client.put("/internal/bus-timetables/wales", content=body[:-1], headers=good).status_code == 422
    junk = b"not a database" * 10
    assert client.put("/internal/bus-timetables/wales", content=junk,
                      headers={**good, "X-Content-SHA256": hashlib.sha256(junk).hexdigest()}).status_code == 422
    assert installed == []
    reply = client.put("/internal/bus-timetables/wales", content=body, headers=good)
    assert reply.status_code == 200 and reply.json()["installed"] is True
    assert installed == [("wales", "fresh")]


def test_the_workflow_task_builds_then_uploads_with_a_checksum(tmp_path):
    from app.bus_workflow import build_and_upload

    class _Service:
        def __init__(self, root, state):
            self.root, self._building, self._progress = Path(root), set(), {}

        def _db(self, region):
            return self.root / f"{region}.sqlite"

        def _build_region(self, region):
            _region_file(self._db(region), "built remotely")

    sent = {}

    class _Web:
        def put(self, url, data=None, headers=None, timeout=None):
            sent.update(url=url, headers=headers, body=b"".join(data))
            return _Reply({"installed": True})

    result = build_and_upload("wales", web_url="http://uk-activity-radar:10000/", token="tok",
                              workdir=tmp_path, session=_Web(), service_factory=_Service)
    assert sent["url"] == "http://uk-activity-radar:10000/internal/bus-timetables/wales"
    assert sent["headers"]["Authorization"] == "Bearer tok"
    assert sent["headers"]["X-Content-SHA256"] == hashlib.sha256(sent["body"]).hexdigest() == result["sha256"]
    assert int(sent["headers"]["Content-Length"]) == len(sent["body"]) == result["bytes"]
    assert not (tmp_path / "wales.sqlite").exists()          # nothing left on the run's disk
