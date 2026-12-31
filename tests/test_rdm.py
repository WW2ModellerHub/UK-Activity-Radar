from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests

from app.rdm import RailDataMarketplace


class Response:
    def __init__(self, payload, *, status=200):
        self.payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"upstream returned {self.status_code}")

    def json(self):
        return self.payload


class Session:
    def __init__(self, replies):
        self.headers = {}
        self.replies = list(replies)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def settings(**keys):
    values = {f"rdm_{name}_api_key": "" for name in RailDataMarketplace.BASES if name != "rail_replacement"}
    values["raildata_replacement_api_key"] = ""
    values.update(rdm_timeout_seconds=4.0)
    values.update(keys)
    return SimpleNamespace(**values)


def test_station_request_keeps_key_server_side_and_caches():
    session = Session([Response({"name": "Leicester"})])
    client = RailDataMarketplace(
        settings(rdm_stations_api_key="private-station-key"), session=session,
    )

    first = client.station("lei")
    first["name"] = "changed by caller"
    second = client.station("LEI")

    assert second == {"name": "Leicester"}
    assert len(session.calls) == 1
    url, options = session.calls[0]
    assert url.endswith("/stations/LEI")
    assert options["headers"]["x-apikey"] == "private-station-key"
    assert "private-station-key" not in url


def at_times(monkeypatch, *times):
    clock = {"now": 0.0}
    monkeypatch.setattr("app.rdm.time.monotonic", lambda: clock["now"])
    return clock


def test_last_good_payload_is_used_during_short_outage(monkeypatch):
    clock = at_times(monkeypatch)
    session = Session([Response({"ok": True}), requests.Timeout("slow")])
    client = RailDataMarketplace(settings(rdm_stations_api_key="secret"), session=session)

    assert client.get("stations", "/stations/LEI", ttl=1, stale_ttl=30) == {"ok": True}
    clock["now"] = 12.0
    assert client.get("stations", "/stations/LEI", ttl=1, stale_ttl=30) == {"ok": True}
    assert len(session.calls) == 2


def test_a_service_that_does_not_answer_is_left_alone_for_a_while(monkeypatch):
    # Every page asked again and waited up to 12 s for each of four lookups.
    clock = at_times(monkeypatch)
    session = Session([requests.Timeout("slow"), Response({"tocs": []}), Response({"back": True})])
    client = RailDataMarketplace(settings(rdm_stations_api_key="a", rdm_disruptions_api_key="b"), session=session)

    for _ in range(3):
        with pytest.raises(requests.RequestException):
            client.station("LEI")
    assert len(session.calls) == 1
    assert client.service_indicators() == {"tocs": []}      # another product is still asked
    clock["now"] = client.REST_SECONDS + 1
    assert client.station("LEI") == {"back": True}


def test_a_refusal_is_not_taken_for_a_service_that_is_down(monkeypatch):
    at_times(monkeypatch)
    session = Session([Response({}, status=404), Response({"name": "Hinckley"})])
    client = RailDataMarketplace(settings(rdm_stations_api_key="a"), session=session)
    with pytest.raises(requests.RequestException):
        client.station("XXX")
    assert client.station("HNK") == {"name": "Hinckley"}


def test_kept_replies_are_limited(monkeypatch):
    # Every station page ever asked for was kept for good: 11.7 MB on 31 Dec.
    clock = at_times(monkeypatch)
    monkeypatch.setattr(RailDataMarketplace, "CACHE_ENTRIES", 8)
    client = RailDataMarketplace(settings(rdm_stations_api_key="a"), session=Session([Response({"n": n}) for n in range(40)]))
    for n in range(20):
        clock["now"] += 1
        client.station(f"A{n:02d}")
        assert len(client._cache) <= 8
    assert client.station("A19") == {"n": 19}                # the newest are the ones kept
    assert len(client.session.calls) == 20


def test_unknown_paths_and_bad_station_codes_are_rejected_before_network():
    session = Session([])
    client = RailDataMarketplace(
        settings(rdm_stations_api_key="secret"), session=session,
    )

    with pytest.raises(ValueError, match="Unsupported"):
        client.get("stations", "/anything")
    with pytest.raises(ValueError, match="Invalid station CRS"):
        client.station("LEICESTER")
    assert session.calls == []


def test_status_reports_only_configuration_booleans():
    client = RailDataMarketplace(settings(rdm_query_api_key="do-not-return-me"), session=Session([]))
    status = client.status()

    assert status["query"] is True
    assert status["stations"] is False
    assert "do-not-return-me" not in repr(status)


def test_station_disruptions_are_combined_and_filtered_by_crs():
    session = Session([Response([{"id": 1}]), Response([{"id": 2}])])
    client = RailDataMarketplace(
        settings(rdm_disruptions_api_key="disruption-key"), session=session,
    )

    result = client.station_disruptions("lei")

    assert result == {"incidents": [{"id": 1}], "station_messages": [{"id": 2}]}
    assert [call[1]["params"] for call in session.calls] == [
        {"crsCode": "LEI"}, {"crsCode": "LEI"},
    ]


def test_query_historical_and_reference_products_use_their_own_keys():
    query_session = Session([Response({"services": [1]}), Response({"rid": "ok"})])
    query = RailDataMarketplace(settings(rdm_query_api_key="query-key"), session=query_session)
    assert query.query_services("p04025", "20250601") == {"services": [1]}
    assert query.service_by_rid("20250601-P04025") == {"rid": "ok"}
    assert all(call[1]["headers"]["x-apikey"] == "query-key" for call in query_session.calls)

    hsp_session = Session([Response({"history": []})])
    hsp = RailDataMarketplace(settings(rdm_hsp_api_key="hsp-key"), session=hsp_session)
    assert hsp.historical_service({"serviceId": "P04025"}) == {"history": []}
    assert hsp_session.calls[0][1]["json"] == {"serviceId": "P04025"}

    ref_session = Session([Response([{"code": "WC"}])])
    ref = RailDataMarketplace(settings(rdm_performance_reference_api_key="ref-key"), session=ref_session)
    assert ref.performance_reference("routes") == [{"code": "WC"}]
    assert ref_session.calls[0][0].endswith("/referenceData/route")


def test_service_indicators_and_incidents_are_readable(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    monkeypatch.setattr(main.rdm, "service_indicators", lambda: [{"tocCode": "XC", "tocStatus": "Custom"}])
    monkeypatch.setattr(main.rdm, "incident", lambda i: {"id": i, "summary": "Reduced service"})
    client = TestClient(main.app)
    assert client.get("/api/rail-data/service-indicators").json() == {"indicators": [{"tocCode": "XC", "tocStatus": "Custom"}]}
    assert client.get("/api/rail-data/incidents/ABCDEF1234").json()["incident"]["summary"] == "Reduced service"
