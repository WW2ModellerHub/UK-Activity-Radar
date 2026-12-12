"""Shared test setup."""
import tempfile

import pytest


def _refuse_timetable_download(*_args, **_kwargs):
    raise RuntimeError("tests never download BODS bus timetables")


@pytest.fixture(scope="session", autouse=True)
def _bus_timetables_offline(tmp_path_factory):
    """No test downloads a real regional bus timetable, or builds one in /tmp.

    A stop board, journey look-up or planner call for a region that is not on
    disk starts BusTimetableService's background download (bods-gtfs-* thread),
    and the network here can reach BODS: London alone left a 190 MB
    london.load.sqlite in /tmp. Every service's session refuses instead; a
    test that wants a download replaces ``service._session.get`` itself.

    Python's temp folder (where scratch_dir() sorts, copies and loads) is a
    pytest-managed one for the whole run. Session-scoped on purpose: the
    services' background threads outlive the test that started them.
    """
    from app.bus_timetable import BusTimetableService

    patch = pytest.MonkeyPatch()
    original_init = BusTimetableService.__init__

    def offline_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self._session.get = _refuse_timetable_download
        self._session.request = _refuse_timetable_download

    patch.setattr(BusTimetableService, "__init__", offline_init)
    patch.setattr(tempfile, "tempdir", str(tmp_path_factory.mktemp("tempdir")))
    yield
    patch.undo()


@pytest.fixture(autouse=True)
def _no_live_metar(monkeypatch):
    # Airport pages ask aviationweather.gov for the wind; tests never go online.
    from app.airport_runways import MetarFeed
    monkeypatch.setattr(MetarFeed, "_get", lambda self, icaos: [])


@pytest.fixture(autouse=True)
def _own_berth_steps_only(monkeypatch, tmp_path_factory):
    """TD tests bring their own small SMART file; keep the bundled berth steps out of them."""
    import app.collectors.td as td
    monkeypatch.setattr(td, "BERTH_STEPS_FILE", tmp_path_factory.getbasetemp() / "no-berth-steps.csv.gz")
