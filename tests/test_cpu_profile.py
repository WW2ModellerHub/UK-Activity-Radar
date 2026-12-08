import threading
import time

import app.cpu_profile as cpu_profile


def _spin(stop):
    while not stop.is_set():
        sum(i * i for i in range(2000))


def test_the_sampler_names_the_busy_thread_and_where_it_is(monkeypatch):
    monkeypatch.setattr(cpu_profile, "WINDOW_SECONDS", 0.5)
    sampler = cpu_profile.CpuSampler()
    stop = threading.Event()
    worker = threading.Thread(target=_spin, args=(stop,), name="busy-collector-3", daemon=True)
    worker.start()
    try:
        previous = cpu_profile._thread_ticks()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not sampler.total_threads.get("busy-collector"):
            time.sleep(0.05)
            sampler._tick(previous, threading.get_native_id())
    finally:
        stop.set()
        worker.join()
    report = sampler.report()
    threads = {row[0] for row in report["since_start"]["by_thread"]}
    assert "busy-collector" in threads                       # digits stripped from the name
    assert any(row[0] == "busy-collector" for row in report["since_start"]["hot"])


def test_the_health_endpoint_reports_it():
    from fastapi.testclient import TestClient
    import app.main as main
    body = TestClient(main.app).get("/api/health/cpu").json()
    assert {"last_minute", "since_start", "samples"} <= set(body)


def test_background_work_can_lower_only_its_own_thread(tmp_path):
    import os
    import threading
    from app.cpu_profile import lower_this_thread

    seen = {}

    def work():
        seen["lowered"] = lower_this_thread(5)
        seen["nice"] = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())

    before = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
    t = threading.Thread(target=work)
    t.start(); t.join()
    assert seen["lowered"] is True
    assert seen["nice"] >= before + 5 or seen["nice"] == 19
    assert os.getpriority(os.PRIO_PROCESS, threading.get_native_id()) == before
