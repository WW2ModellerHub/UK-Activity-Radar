"""python -m unittest test_stream (from this folder). Never contacts CelesTrak."""
import email.message
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import stream

LIST = (stream.HERE / "sats.csv").read_text(encoding="utf-8")


def refuse():
    raise urllib.error.HTTPError(stream.URL, 403, "Forbidden", email.message.Message(), io.BytesIO(b"GP data has not updated"))


class Refresh(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        cache = Path(folder.name)
        for name, value in {"CACHE": cache, "LIVE": cache / "sats.csv", "STATE": cache / "state.json", "say": lambda text: None}.items():
            patch = mock.patch.object(stream, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.fresh = {"next": 0.0, "refusals": 0}

    def test_success_waits_eight_hours_even_across_a_restart(self):
        stream.refresh(self.fresh, lambda: LIST, lambda: 1000)
        self.assertEqual(stream.LIVE.read_text(encoding="utf-8"), LIST)
        get = mock.Mock(return_value=LIST)
        stream.refresh(stream.load_state(), get, lambda: 1000 + 7 * stream.HOUR)
        get.assert_not_called()
        stream.refresh(stream.load_state(), get, lambda: 1000 + 8 * stream.HOUR)
        get.assert_called_once()

    def test_two_refusals_stop_it_and_the_last_list_stays(self):
        stream.refresh(self.fresh, lambda: LIST, lambda: 0)
        for hours in (9, 22):
            stream.refresh(stream.load_state(), refuse, lambda: hours * stream.HOUR)
        get = mock.Mock(return_value=LIST)
        stream.refresh(stream.load_state(), get, lambda: 9999 * stream.HOUR)
        get.assert_not_called()
        self.assertEqual(stream.LIVE.read_text(encoding="utf-8"), LIST)

    def test_a_crash_while_asking_does_not_ask_again_at_once(self):
        with self.assertRaises(KeyboardInterrupt):
            stream.refresh(self.fresh, mock.Mock(side_effect=KeyboardInterrupt), lambda: 0)
        self.assertEqual(json.loads(stream.STATE.read_text())["next"], 2 * stream.HOUR)

    def test_no_internet_is_not_a_refusal(self):
        state = stream.refresh(self.fresh, mock.Mock(side_effect=urllib.error.URLError("no network")), lambda: 0)
        self.assertEqual(state, {"next": stream.OFFLINE, "refusals": 0})

    def test_a_web_page_instead_of_the_list_is_not_kept(self):
        self.assertEqual(stream.refresh(self.fresh, lambda: "<html>busy</html>", lambda: 0)["refusals"], 1)
        self.assertFalse(stream.LIVE.exists())


if __name__ == "__main__":
    unittest.main()
