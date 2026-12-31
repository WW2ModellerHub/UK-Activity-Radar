"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _no_live_metar(monkeypatch):
    # Airport pages ask aviationweather.gov for the wind; tests never go online.
    from app.airport_runways import MetarFeed
    monkeypatch.setattr(MetarFeed, "_get", lambda self, icaos: [])


@pytest.fixture(autouse=True)
def _no_real_bus_timetables(monkeypatch):
    """Asking for a bus's stops fetches its region in the background: hundreds of MB, still going when the tests end."""
    import requests

    from app.bus_timetable import REGION_URLS
    real = requests.Session.get

    def get(self, url, **kwargs):
        if url in REGION_URLS.values():
            raise requests.ConnectionError("tests do not download bus timetables")
        return real(self, url, **kwargs)
    monkeypatch.setattr(requests.Session, "get", get)


@pytest.fixture(autouse=True)
def _own_journey_pages(monkeypatch, tmp_path_factory):
    """Journey pages are kept on disk: each test starts with none, and writes outside the project."""
    import sys
    main = sys.modules.get("app.main")
    if main is not None:
        monkeypatch.setattr(main._kept_journeys, "folder", tmp_path_factory.mktemp("journeys"))


@pytest.fixture(autouse=True)
def _own_berth_steps_only(monkeypatch, tmp_path_factory):
    """TD tests bring their own small SMART file; keep the bundled berth steps out of them."""
    import app.collectors.td as td
    monkeypatch.setattr(td, "BERTH_STEPS_FILE", tmp_path_factory.getbasetemp() / "no-berth-steps.csv.gz")
