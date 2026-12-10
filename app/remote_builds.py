"""Bus timetable builds on Render Workflows instead of on the web server.

Building a region (download the BODS GTFS, index millions of stop calls)
took a fifth of the web server's one CPU and hundreds of MB of its 2 GB for
up to half an hour, and a restart part-way threw the work away. With
BUS_BUILD_TASK, RENDER_API_KEY and BUS_BUILD_TOKEN set, the web server
starts a run of app/bus_workflow.py's ``build_bus_region`` task instead.
That run builds the region on its own instance and uploads the finished file
over Render's private network to ``PUT /internal/bus-timetables/{region}``,
which installs it (BusTimetableService.install_built).

Anything that goes wrong (no settings, the API refuses, the run fails, no
file arrives in time) returns False, and the web server builds the region
itself as before, so the change can only take work away from it.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)

API_BASE = "https://api.render.com/v1"
TERMINAL = {"succeeded", "completed", "failed", "canceled"}
POLL_SECONDS = 30.0
# London takes the longest; the task's own timeout is 3 h (bus_workflow.py).
WAIT_SECONDS = 3.5 * 3600


class RemoteBusBuilds:
    def __init__(self, api_key: str, task_slug: str, *, session=None, api_base: str = API_BASE,
                 poll_seconds: float = POLL_SECONDS, wait_seconds: float = WAIT_SECONDS,
                 sleep=time.sleep, clock=time.monotonic) -> None:
        self.api_key = api_key
        self.task_slug = task_slug
        self.session = session or requests.Session()
        self.api_base = api_base.rstrip("/")
        self.poll_seconds = poll_seconds
        self.wait_seconds = wait_seconds
        self._sleep = sleep
        self._clock = clock
        self._installed: dict[str, float] = {}       # region -> clock() when its file was installed
        self._lock = threading.Lock()
        self.runs: dict[str, dict] = {}              # region -> last run (for /api/health)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}

    def installed(self, region: str) -> None:
        """Called by the upload endpoint once the region's new file is in place."""
        with self._lock:
            self._installed[region] = self._clock()

    def __call__(self, region: str, status=None) -> bool:
        """Build ``region`` off-server and wait for its file. True when it was installed."""
        say = status or (lambda message: None)
        started = self._clock()
        # One run per region per hour: a retry of this call (a restart) gets the same run back.
        key = f"bus-{region}-{datetime.now(timezone.utc):%Y%m%d%H}"
        try:
            response = self.session.post(f"{self.api_base}/task-runs", headers=self._headers(), timeout=30,
                                         json={"task": self.task_slug, "input": [region], "idempotencyKey": key})
            response.raise_for_status()
            run_id = str(response.json().get("id") or "")
        except (requests.RequestException, ValueError) as exc:
            log.warning("remote bus build for %s not started: %s", region, exc)
            self.runs[region] = {"status": "not started", "error": f"{type(exc).__name__}: {exc}"[:200]}
            return False
        if not run_id:
            self.runs[region] = {"status": "not started", "error": "no run id"}
            return False
        self.runs[region] = {"id": run_id, "status": "pending", "started": datetime.now(timezone.utc).isoformat()}
        say(f"BODS timetable • {region.replace('_', ' ')} is being built off-server…")
        status_value = "pending"
        while self._clock() - started < self.wait_seconds:
            with self._lock:
                if self._installed.get(region, -1.0) >= started:
                    self.runs[region]["status"] = "installed"
                    return True
            if status_value not in TERMINAL:
                try:
                    reply = self.session.get(f"{self.api_base}/task-runs/{run_id}", headers=self._headers(), timeout=30)
                    reply.raise_for_status()
                    status_value = str(reply.json().get("status") or "").lower() or status_value
                    self.runs[region]["status"] = status_value
                except (requests.RequestException, ValueError):
                    pass                                     # a blip: ask again next time
            elif status_value in {"failed", "canceled"}:
                log.warning("remote bus build for %s ended %s", region, status_value)
                return False
            else:
                # Succeeded: its upload is done or a moment away. Give it two polls, no more.
                waited = self.runs[region].setdefault("finished_polls", 0)
                if waited >= 2:
                    self.runs[region]["status"] = "succeeded, but no file arrived"
                    return False
                self.runs[region]["finished_polls"] = waited + 1
            self._sleep(self.poll_seconds)
        self.runs[region]["status"] = "timed out"
        return False


def file_digest(path, chunk: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()
