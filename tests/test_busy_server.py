"""A crawler asking for more pages than can be built must not stop the rest of the site, or the TV stream.

Seen live, twice in a morning: all 40 worker threads held by train route pages
waiting to be built, and nothing answered for minutes.
"""
import asyncio
import threading
import time

import anyio.to_thread
import httpx

from app import main, tv_server
from tests.test_seo_pages import FakePlaces, _client

POSITIONS = "/api/tv/positions?w=-1&s=51&e=0&n=52&kinds=t"


class SlowPlaces(FakePlaces):
    """Sixty stations, whose boards take until ``go`` to build."""
    _rail = [{"name": f"Test{a}{b} Rail Station", "crs": f"X{a}{b}", "lat": 52 + i / 100, "lon": -1.0}
             for i, (a, b) in enumerate((a, b) for a in "ABCDEF" for b in "ABCDEFGHIJ")]

    def __init__(self):
        self.go, self.building = threading.Event(), 0

    def rail_places(self, bbox, limit):
        return []

    def rail_board(self, crs, limit):
        self.building += 1
        self.go.wait(20)
        return super().rail_board(crs, limit)


def _busy(monkeypatch, places):
    _client(monkeypatch)
    monkeypatch.setattr(main, "smart_places", places)
    monkeypatch.setattr(main, "_seo_heavy_build_slots", threading.BoundedSemaphore(3))
    monkeypatch.setattr(main, "_heavy_line", threading.BoundedSemaphore(main.PAGES_WAITING))
    monkeypatch.setattr(main, "HEAVY_BUILD_WAIT_SECONDS", 8)
    monkeypatch.setattr(tv_server, "_tv_cache", (time.monotonic(), {"at": "now", "scenes": []}))
    monkeypatch.setattr(tv_server, "_tv_positions", {})
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://testserver", timeout=30)


async def _seconds(client, path):
    began = time.monotonic()
    answer = await client.get(path)
    assert answer.status_code == 200, (path, answer.status_code)
    return time.monotonic() - began


def test_sixty_pages_at_once_leave_the_site_and_the_stream_answering(monkeypatch):
    places = SlowPlaces()

    async def run():
        async with _busy(monkeypatch, places) as client:
            crawler = [asyncio.create_task(client.get(row["path"])) for row in main._stations()]
            assert len(crawler) == 60
            await asyncio.sleep(1.0)
            others = [await _seconds(client, path) for path in ("/operators", "/tv", "/api/tv", POSITIONS)]
            turned_away = [t.result() for t in crawler if t.done()]
            places.go.set()
            return others, turned_away, await asyncio.gather(*crawler)

    others, turned_away, answers = asyncio.run(run())
    assert max(others) < 2, others
    # Three being built and four waiting; the rest told at once to come back.
    assert len(turned_away) == 60 - 3 - main.PAGES_WAITING
    assert all(a.status_code == 503 and a.headers["retry-after"] == "30" for a in turned_away)
    assert sum(a.status_code == 200 for a in answers) == 3 + main.PAGES_WAITING
    assert main.runtime_report()["pages_turned_away"] >= len(turned_away)


def test_the_stream_answers_with_every_other_worker_busy(monkeypatch):
    go = threading.Event()

    async def run():
        async with _busy(monkeypatch, SlowPlaces()) as client:
            workers = int(anyio.to_thread.current_default_thread_limiter().total_tokens)
            holding = [asyncio.create_task(anyio.to_thread.run_sync(go.wait, 20)) for _ in range(workers + 5)]
            await asyncio.sleep(0.5)
            took = [await _seconds(client, path) for path in ("/tv", "/api/tv", POSITIONS, "/api/tv/qr.svg?path=/")]
            go.set()
            await asyncio.gather(*holding)
            return took

    assert max(asyncio.run(run())) < 2


def test_a_page_with_a_saved_copy_shows_it_rather_than_waiting(monkeypatch):
    places = SlowPlaces()

    async def run():
        async with _busy(monkeypatch, places) as client:
            first, *rest = [row["path"] for row in main._stations()]
            crs = first.rsplit("-", 1)[-1].upper()
            main._store_page(f"station:{crs}", (time.monotonic() - 601, "<p>ten minutes ago</p>"))
            crawler = [asyncio.create_task(client.get(path)) for path in rest[:20]]
            await asyncio.sleep(0.5)
            page = await client.get(first)
            places.go.set()
            await asyncio.gather(*crawler)
            return page

    page = asyncio.run(run())
    assert page.status_code == 200 and "ten minutes ago" in page.text
