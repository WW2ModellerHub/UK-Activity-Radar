"""The Render Workflows service: builds bus timetable regions off the web server.

Start command for the workflow service: ``python -m app.bus_workflow``.
Build command: ``pip install -r workflows/requirements.txt``.

Its one task, ``build_bus_region(region)``, runs the same download and build
as the web server (BusTimetableService._build_region) on its own instance,
then uploads the finished file to the web server over Render's private
network (WEB_INTERNAL_URL, e.g. http://uk-activity-radar:10000), which puts
it in place. See remote_builds.py for the web server's side.

Needs, on the workflow service: WEB_INTERNAL_URL and BUS_BUILD_TOKEN (the
same long random value as on the web service).
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import requests

from .bus_timetable import REGION_URLS, BusTimetableService
from .remote_builds import file_digest

UPLOAD_CHUNK = 8 * 1024 * 1024


class _Quiet:
    """What the build reports to a live map; there is none here, so it is printed."""

    def set_source(self, status) -> None:
        print(getattr(status, "message", ""), flush=True)


def _chunks(path: Path):
    with path.open("rb") as handle:
        while block := handle.read(UPLOAD_CHUNK):
            yield block


def build_and_upload(region: str, *, web_url: str, token: str, workdir: Path | None = None,
                     session=None, service_factory=BusTimetableService) -> dict:
    if region not in REGION_URLS:
        raise ValueError(f"unknown region {region!r}")
    started = time.monotonic()
    root = Path(workdir or tempfile.mkdtemp(prefix="bus-build-"))
    service = service_factory(root, _Quiet())
    service._building.add(region)
    service._build_region(region)
    built = service._db(region)
    if not built.exists():
        raise RuntimeError(f"build of {region} failed: {service._progress.get(region, 'no file')}")
    size, digest = built.stat().st_size, file_digest(built)
    http = session or requests.Session()
    response = http.put(
        f"{web_url.rstrip('/')}/internal/bus-timetables/{region}", data=_chunks(built),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream",
                 "Content-Length": str(size), "X-Content-SHA256": digest},
        timeout=(20, 1800),
    )
    response.raise_for_status()
    built.unlink(missing_ok=True)
    return {"region": region, "bytes": size, "sha256": digest, "seconds": round(time.monotonic() - started)}


def _app():
    from render import Retry, TaskContext, Workflows    # only on the workflow service

    app = Workflows()

    # flex: up to 1 CPU and 4 GB, billed for what it uses. London is the
    # biggest (about 3.5 GB built) and takes the longest.
    # One retry, a minute later: a failed half-hour build is not retried three times.
    @app.task(timeout_seconds=3 * 3600, plan="flex", retry=Retry(max_retries=1, wait_duration_ms=60000, backoff_scaling=1.0))
    def build_bus_region(ctx: TaskContext, region: str) -> dict:
        return build_and_upload(region, web_url=os.environ["WEB_INTERNAL_URL"], token=os.environ["BUS_BUILD_TOKEN"])

    return app


if __name__ == "__main__":
    _app().start()
