"""python -m unittest test_stream (from this folder). Never goes online."""
import email.message
import email.utils
import io
import json
import ssl
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import chat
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
        self.assertEqual(json.loads((stream.CACHE / "cloud.json").read_text())["ahead"]["Leeds"][-1], ["1970-01-01T05:00:00Z", 5])

    def test_lights_in_either_of_noaas_shapes(self):
        want = [["2026-12-24T03:00:00Z", 5.0]]
        for rows in ([{"time_tag": "2026-12-24T03:00:00", "kp": 5.00}], [["time_tag", "kp"], ["2026-12-24 03:00:00", "5.00"]]):
            stream.lights(lambda url: json.dumps(rows), lambda: 0)
            self.assertEqual(json.loads((stream.CACHE / "lights.json").read_text())["kp"], want)
        with self.assertRaises(ValueError):
            stream.lights(lambda url: "[]")

    def test_a_missing_windows_certificate_falls_back_to_curl(self):
        missing = urllib.error.URLError(ssl.SSLCertVerificationError(1, "unable to get local issuer certificate"))
        real = Path(__file__)
        with mock.patch.object(stream, "python_fetch", side_effect=missing), mock.patch.object(stream, "WINDOWS_CURL", real):
            for code, body in (("200", "{}\nend"), ("403", "")):
                reply = subprocess.CompletedProcess([], 0, f"{body}\n{code}".encode(), b"")
                with mock.patch.object(stream.subprocess, "run", return_value=reply) as run:
                    if code == "200":
                        self.assertEqual(stream.fetch("https://example.org/", "me"), body)
                        self.assertNotIn("-k", run.call_args[0][0])
                    else:
                        with self.assertRaises(urllib.error.HTTPError):
                            stream.fetch("https://example.org/", "me")
        with mock.patch.object(stream, "python_fetch", side_effect=missing), mock.patch.object(stream, "WINDOWS_CURL", Path("not-here")):
            with self.assertRaises(urllib.error.URLError):
                stream.fetch("https://example.org/", "me")

    def test_cloud_says_why_when_nothing_arrives(self):
        asked = []
        def get(url, agent):
            asked.append(url)
            raise OSError("no connection")
        with self.assertRaises(OSError):
            stream.cloud("me@example.org", get, lambda: 0, 0)
        self.assertLessEqual(len(asked), 3)

    def test_cloud_stops_at_the_first_refusal(self):
        get = mock.Mock(side_effect=refuse)
        self.assertFalse(stream.cloud("me@example.org", get, lambda: 0, 0))
        get.assert_called_once()


class Guesses(unittest.TestCase):
    TOWNS = ["Oxford", "Newcastle upon Tyne", "Hull"]

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "youtube.txt").write_text("key = secret\nvideo = https://www.youtube.com/watch?v=abcdefghijk&t=1", encoding="utf-8-sig")
        self.time, self.calls, self.items, self.said = 1_800_000_000.0, [], [], []
        self.chat = self.start()

    def start(self):
        return chat.Chat(self.folder / "youtube.txt", self.folder / "scores.json", self.said.append, self.get, lambda: self.time)

    def get(self, path, params):
        self.calls.append((path, params))
        date = email.utils.formatdate(self.time + 30, usegmt=True)      # YouTube's clock is 30 seconds ahead of this one
        if path == "videos":
            return {"items": [{"liveStreamingDetails": {"activeLiveChatId": "c"}}]}, date
        items, self.items = self.items, []
        return {"items": items, "nextPageToken": "t"}, date

    def says(self, who, text, after, name=None):
        at = stream.time.strftime("%Y-%m-%dT%H:%M:%SZ", stream.time.gmtime(1_800_000_000 + 30 + after))
        self.items.append({"id": f"{who}{after}", "snippet": {"type": "textMessageEvent", "publishedAt": at, "textMessageDetails": {"messageText": text}},
                           "authorDetails": {"channelId": who, "displayName": name or who}})

    def ask(self, phase, start=1_800_000_000.0, page="p", answer=1):
        return self.chat.quiz(page, phase, start, start + 40, answer, self.TOWNS)

    def test_what_counts_as_a_guess(self):
        for text, want in {"B": 1, " b! ": 1, "!c": 2, "It's a": 0, "newcastle??": 1, "B. Hull": 2, "HULL obviously": 2, "a nice stream": None,
                           "oxford or hull": None, "hello": None, "ab": None, "": None, "hully gully": None}.items():
            self.assertEqual(chat.guess(text, self.TOWNS), want, text)

    def test_first_guess_in_time_counts_on_youtubes_clock(self):
        self.assertEqual(self.ask("start"), {"on": True})
        self.says("early", "b", -20); self.says("sam", "b", 5); self.says("sam", "a", 9)
        self.says("jo", "a", 6); self.says("jo", "b", 8); self.says("al", "newcastle", 39); self.says("late", "b", 45)
        got = self.ask("end")
        self.assertEqual((got["guesses"], got["right"], got["more"]), ([1, 2, 0], ["sam", "al"], 0))

    def test_asking_twice_does_not_score_twice_and_scores_survive_a_restart(self):
        self.says("sam", "b", 5)
        self.assertEqual(self.ask("end"), self.ask("end"))
        self.chat = self.start()
        self.time += 200
        self.says("sam", "b", 205)
        self.assertEqual(self.ask("end", self.time)["best"], [["sam", 2]])
        self.assertNotIn("secret", (self.folder / "scores.json").read_text() + str(self.said))

    def test_rude_names_and_links_are_counted_but_not_shown(self):
        self.says("1", "b", 5, "f.u.c.k you"); self.says("2", "b", 6, "win at www.example.com"); self.says("3", "b", 7, "@Kind Viewer")
        got = self.ask("end")
        self.assertEqual((got["right"], got["more"], got["best"]), (["Kind Viewer"], 2, [["Kind Viewer", 1]]))

    def test_deleted_and_banned_do_not_count(self):
        self.says("1", "b", 5); self.says("2", "b", 6); self.says("2", "b", 7)
        self.items += [{"snippet": {"type": "messageDeletedEvent", "messageDeletedDetails": {"deletedMessageId": "15"}}},
                       {"snippet": {"type": "userBannedEvent", "userBannedDetails": {"bannedUserDetails": {"channelId": "2"}}}}]
        self.assertEqual(self.ask("end")["guesses"], [0, 0, 0])

    def test_a_second_page_is_left_out(self):
        self.ask("start")
        self.assertEqual(self.ask("start", page="other"), {"on": False})

    def test_a_full_day_stays_inside_the_allowance(self):
        for _ in range(86400 // 145):
            for phase in ("start", "mid", "end"):
                self.ask(phase, self.time)
            self.time += 145
        self.assertLess(self.chat.used, 8000)
        self.assertTrue(self.ask("start")["on"])

    def test_used_up_or_refused_turns_the_chat_off(self):
        self.ask("start")
        self.chat.used = self.chat.units
        self.assertEqual(self.ask("end"), {"on": False})
        self.chat = self.start()
        self.chat._get = mock.Mock(side_effect=urllib.error.HTTPError("", 403, "", email.message.Message(), io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}')))
        self.assertEqual(self.ask("start"), {"on": False})
        self.ask("start")
        self.chat._get.assert_called_once()

    def test_off_without_a_key(self):
        (self.folder / "youtube.txt").unlink()
        self.assertEqual(self.ask("start"), {"on": False})
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
