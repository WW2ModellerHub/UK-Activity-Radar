"""python -m unittest test_stream (from this folder). Never goes online."""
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


def refuse(url, agent=""):
    raise urllib.error.HTTPError(stream.URL, 403, "Forbidden", email.message.Message(), io.BytesIO(b"GP data has not updated"))


class Refresh(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        cache = Path(folder.name)
        for name, value in {"CACHE": cache, "say": lambda text: None}.items():
            patch = mock.patch.object(stream, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.fresh = {"next": 0.0, "refusals": 0}

    def test_success_waits_eight_hours_even_across_a_restart(self):
        stream.refresh(self.fresh, lambda url: LIST, lambda: 1000)
        self.assertEqual(stream.SATS.live.read_text(encoding="utf-8"), LIST)
        get = mock.Mock(return_value=LIST)
        stream.refresh(stream.load_state(), get, lambda: 1000 + 7 * stream.HOUR)
        get.assert_not_called()
        stream.refresh(stream.load_state(), get, lambda: 1000 + 8 * stream.HOUR)
        get.assert_called_once()

    def test_two_refusals_stop_it_and_the_last_list_stays(self):
        stream.refresh(self.fresh, lambda url: LIST, lambda: 0)
        for hours in (9, 22):
            stream.refresh(stream.load_state(), refuse, lambda: hours * stream.HOUR)
        get = mock.Mock(return_value=LIST)
        stream.refresh(stream.load_state(), get, lambda: 9999 * stream.HOUR)
        get.assert_not_called()
        self.assertEqual(stream.SATS.live.read_text(encoding="utf-8"), LIST)

    def test_a_crash_while_asking_does_not_ask_again_at_once(self):
        with self.assertRaises(KeyboardInterrupt):
            stream.refresh(self.fresh, mock.Mock(side_effect=KeyboardInterrupt), lambda: 0)
        self.assertEqual(json.loads(stream.SATS.state.read_text())["next"], 2 * stream.HOUR)

    def test_no_internet_is_not_a_refusal(self):
        state = stream.refresh(self.fresh, mock.Mock(side_effect=urllib.error.URLError("no network")), lambda: 0)
        self.assertEqual(state, {"next": stream.OFFLINE, "refusals": 0})

    def test_a_web_page_instead_of_the_list_is_not_kept(self):
        self.assertEqual(stream.refresh(self.fresh, lambda url: "<html>busy</html>", lambda: 0)["refusals"], 1)
        self.assertFalse(stream.SATS.live.exists())

    def test_owners_keep_their_own_clock(self):
        text = "NORAD_CAT_ID,OWNER,LAUNCH_DATE\n" + "".join(f"{n},UK,2024-08-16\n" for n in range(2000))
        stream.refresh(self.fresh, lambda url: text, lambda: 0, stream.OWNERS)
        self.assertIn("\n7,UK,2024-08-16\n", stream.OWNERS.live.read_text(encoding="utf-8"))
        self.assertEqual(stream.load_state(stream.OWNERS)["next"], 7 * 24 * stream.HOUR)
        self.assertEqual(stream.load_state(), self.fresh)

    def test_cloud_takes_the_nearest_hour_and_names_a_contact(self):
        series = [{"time": f"1970-01-01T{h:02}:00:00Z", "data": {"instant": {"details": {"cloud_area_fraction": h}}}} for h in range(6)]
        get = mock.Mock(return_value=json.dumps({"properties": {"timeseries": series}}))
        self.assertTrue(stream.cloud("me@example.org", get, lambda: 2.8 * stream.HOUR, 0))
        self.assertEqual(json.loads((stream.CACHE / "cloud.json").read_text())["places"]["Leeds"], 3)
        self.assertIn("me@example.org", get.call_args.args[1])

    def test_cloud_stops_at_the_first_refusal(self):
        get = mock.Mock(side_effect=refuse)
        self.assertFalse(stream.cloud("me@example.org", get, lambda: 0, 0))
        get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
