"""Give before you ask: a free daily taste of Radar+ before the prompt."""
import dataclasses

from fastapi.testclient import TestClient

import app.main as main
from app import tastes
from app.billing import AccessContext

KEY = tastes.signing_key("a-long-enough-test-secret")
NOON = 1_764_590_400            # 2025-12-01 12:00 UTC


def test_one_free_plan_a_day_and_a_quarter_hour_of_traffic():
    allowed, state = tastes.take({}, "journey_planner", NOON)
    assert allowed and tastes.remaining(state, NOON)["journey_planner"] == {"uses": 0}
    assert tastes.take(state, "journey_planner", NOON)[0] is False
    allowed, state = tastes.take(state, "traffic_pro", NOON)
    assert allowed and tastes.take(state, "traffic_pro", NOON + 14 * 60)[0]
    assert tastes.take(state, "traffic_pro", NOON + 16 * 60)[0] is False
    assert tastes.take({}, "advanced_identity", NOON)[0] is False                    # not offered


def test_the_cookie_cannot_be_edited_and_resets_the_next_day():
    cookie = tastes.write({"journey_planner": 1}, KEY, NOON)
    assert tastes.read(cookie, KEY, NOON) == {"journey_planner": 1}
    day, body, signature = cookie.split(".")
    forged = tastes.write({"journey_planner": 0}, KEY, NOON).split(".")[1]
    assert tastes.read(f"{day}.{forged}.{signature}", KEY, NOON) == {}               # signature no longer matches
    assert tastes.read(cookie, KEY, NOON + 86400) == {}                              # a new day
    assert tastes.signing_key("short") is None


def test_a_free_visitor_plans_one_journey_then_is_asked(monkeypatch):
    monkeypatch.setattr(main, "_billing_context", lambda request: AccessContext())
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, stripe_webhook_secret="whsec_a-long-enough-test-secret"))
    monkeypatch.setattr(main, "_plan_journey", lambda plan: {"status": "ok", "journeys": []})
    client = TestClient(main.app)
    body = {"origin_name": "Hinckley", "destination_name": "Coventry", "mode": "bus"}
    assert client.get("/api/billing/status").json()["tastes"]["journey_planner"] == {"uses": 1}
    first = client.post("/api/journeys/plan", json=body)
    assert first.status_code == 200 and first.json()["taste"] == {"feature": "journey_planner", "uses": 0}
    assert client.get("/api/billing/status").json()["tastes"]["journey_planner"] == {"uses": 0}
    second = client.post("/api/journeys/plan", json=body)
    assert second.status_code == 402 and second.json()["detail"]["taste_used"] is True


def test_a_plan_that_fails_does_not_use_the_free_one(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(main, "_billing_context", lambda request: AccessContext())
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, stripe_webhook_secret="whsec_a-long-enough-test-secret"))

    def broken(plan):
        raise HTTPException(status_code=503, detail="Planner busy")
    monkeypatch.setattr(main, "_plan_journey", broken)
    client = TestClient(main.app)
    assert client.post("/api/journeys/plan", json={"origin_name": "A", "destination_name": "B", "mode": "bus"}).status_code == 503
    assert client.get("/api/billing/status").json()["tastes"]["journey_planner"] == {"uses": 1}


def test_train_and_bus_searches_run_two_at_a_time_and_wait_on_high_memory(monkeypatch):
    import threading
    monkeypatch.setattr(main, "_billing_context", lambda request: AccessContext())
    monkeypatch.setattr(main, "_require_plus", lambda request, feature, taste=False: None)
    monkeypatch.setattr(main, "_plan_journey", lambda plan: {"status": "ok", "journeys": []})
    monkeypatch.setattr(main, "_journey_plan_slots", threading.BoundedSemaphore(2))
    monkeypatch.setattr(main, "JOURNEY_PLAN_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(main, "_runtime", {**main._runtime, "memory_now_mb": 900.0})
    client = TestClient(main.app)
    body = {"origin_name": "Hinckley", "destination_name": "Coventry", "mode": "train"}
    assert client.post("/api/journeys/plan", json=body).status_code == 200
    main._journey_plan_slots.acquire(); main._journey_plan_slots.acquire()        # two searches already running
    busy = client.post("/api/journeys/plan", json=body)
    assert busy.status_code == 503 and "busy" in busy.json()["detail"] and busy.headers["Retry-After"] == "60"
    assert client.post("/api/journeys/plan", json={**body, "mode": "car"}).status_code == 200   # driving is not held up
    main._journey_plan_slots.release(); main._journey_plan_slots.release()
    assert client.post("/api/journeys/plan", json=body).status_code == 200      # the slot was given back
    main._runtime["memory_now_mb"] = 1700.0                                     # near the limit: no new searches
    assert client.post("/api/journeys/plan", json=body).status_code == 503
