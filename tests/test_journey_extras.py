import threading

from fastapi.testclient import TestClient

import app.main as main


def journeys():
    return {"status": "ok", "took_ms": {"planning": 900},
            "journeys": [{"departs": "2026-12-03T09:00:00", "legs": [{"mode": "train", "from_crs": "HNK", "to_crs": "GLC", "_uid": "C1"}]}]}


def test_journeys_come_back_at_once_and_their_fares_and_notices_after(monkeypatch):
    release = threading.Event()
    seen = {}

    def slow_now(result, railcard=None):
        # The background work still has what it needs (private fields included).
        seen["uid"] = result["journeys"][0]["legs"][0].get("_uid")
        release.wait(5)
        result["journeys"][0]["fares"] = {"tickets": [{"name": "Off-Peak Single", "pence": 9050}]}
        result["journeys"][0]["legs"][0].pop("_uid", None)
        return result

    monkeypatch.setattr(main, "_journey_now", slow_now)
    quick = main._journey_extras_later(journeys(), None)
    # The answer that goes back first: journeys, no fares yet, nothing private.
    assert quick["journeys"][0]["legs"][0] == {"mode": "train", "from_crs": "HNK", "to_crs": "GLC"}
    assert "fares" not in quick["journeys"][0]
    token = quick["extras"]
    monkeypatch.setattr(main, "JOURNEY_EXTRAS_WAIT_SECONDS", 0.05)
    with TestClient(main.app) as client:
        assert client.get(f"/api/journeys/extras/{token}").json() == {"status": "pending"}
        release.set()
        monkeypatch.setattr(main, "JOURNEY_EXTRAS_WAIT_SECONDS", 5)
        done = client.get(f"/api/journeys/extras/{token}").json()
        assert done["status"] == "ok"
        assert done["journeys"][0]["fares"]["tickets"][0]["pence"] == 9050
        assert client.get("/api/journeys/extras/not-a-token").status_code == 404
    assert seen["uid"] == "C1"


def test_without_the_flag_the_plan_still_carries_everything(monkeypatch):
    plan = main.JourneyPlanIn(origin_name="Hinckley", destination_name="Glasgow", mode="train")
    monkeypatch.setattr(main, "_plan_train_journey", lambda p: journeys())
    monkeypatch.setattr(main, "_journey_now", lambda result, railcard=None: {**result, "complete": True})
    assert main._plan_journey(plan)["complete"] is True
    later = main._plan_journey(plan.model_copy(update={"extras_later": True}))
    assert "extras" in later and "complete" not in later


def test_half_built_fare_databases_from_a_cut_short_build_are_cleared(tmp_path):
    from app.rail_fares import RailFares
    db = tmp_path / "rail_fares.sqlite"
    import os, time
    for name in ("rail_fares.sqlite.12.345.building", "rail_fares.sqlite.99.1.building"):
        (tmp_path / name).write_bytes(b"x" * 10)
        os.utime(tmp_path / name, (time.time() - 3600, time.time() - 3600))     # from before this start
    (tmp_path / "rail_fares.sqlite.7.8.building").write_bytes(b"x")              # being built now
    (tmp_path / "keep.sqlite").write_bytes(b"x")
    assert RailFares(tmp_path / "x.zip", db).clean_leftovers(before=time.time() - 60) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.sqlite", "rail_fares.sqlite.7.8.building"]
