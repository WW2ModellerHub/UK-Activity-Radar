"""The lives' three parts a day (live-server/parts.sh), with a stand-in for systemctl and for YouTube's channel page."""
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "live-server" / "parts.sh"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")


def page(*videos):
    """The channel page with these (id, title, live) on it."""
    items = [{"lockupViewModel": {"contentId": i, "title": {"content": t}, "badge": {
        "text": "LIVE" if live else "11:55:00", "badgeStyle": "THUMBNAIL_OVERLAY_BADGE_STYLE_" + ("LIVE" if live else "DEFAULT")}}} for i, t, live in videos]
    return f"<script>var ytInitialData = {json.dumps({'items': items})};</script>"


SPACE = ("spaceold", "LIVE Satellite Map", True)


@pytest.fixture
def server(tmp_path):
    bin_, units = tmp_path / "bin", tmp_path / "units"
    bin_.mkdir(), units.mkdir()
    (units / "live@.service").write_text("")
    log = tmp_path / "log"
    log.write_text("")
    # The page is the one from before the break until the live is started again.
    for name, body in {
        "systemctl": f'echo "$*" >> {log}; [ "$1" != is-active ] || echo "${{STATE:-active}}"',
        "curl": f'if grep -q "^start" {log}; then f={tmp_path}/after; else f={tmp_path}/before; fi; [ -f $f ] && cat $f || exit 22',
        "id": "echo 0",
    }.items():
        (bin_ / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "OFF_AIR": "0.2", "CHECK": "0.01",
           "UNITS": str(units), "SELF": str(tmp_path / "live-parts")}

    class Server:
        path, unit_folder = tmp_path, units

        def pages(self, before, after):
            for name, videos in (("before", before), ("after", after)):
                if videos is not None:
                    (tmp_path / name).write_text(page(*videos))

        def start(self, *args, **extra):
            return subprocess.Popen(["bash", str(SCRIPT), *args], env={**env, **extra}, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        def run(self, *args, **extra):
            process = self.start(*args, **extra)
            return process.communicate(timeout=30)[0], process.returncode

        def calls(self):
            return [line for line in log.read_text().splitlines() if line.split()[0] in ("stop", "start", "enable", "disable")]

    return Server()


@pytest.mark.parametrize("before, after, said, code", [
    ([("old", "Train Map", True), SPACE], [("new", "Train Map", True), ("old", "Train Map", False), SPACE], "a new video is live: https://youtu.be/new", 0),
    ([("old", "Train Map", True), SPACE], [("old", "Train Map", True), SPACE], "Turn Auto-stop on", 1),
    ([("old", "Train Map", True), SPACE], [("old", "Train Map", False), SPACE], "has not opened a new public video", 1),
    ([("old", "Train Map", True)], None, "could not read the channel page", 1),
    (None, [("new", "Train Map", True)], "live at https://youtu.be/new", 0),
])
def test_a_restart_says_what_youtube_did(server, before, after, said, code):
    server.pages(before, after)
    output, returned = server.run("restart", "trains")
    assert said in output and returned == code
    assert server.calls() == ["stop live@trains", "start live@trains"]


def test_each_live_is_told_from_the_other(server):
    server.pages([("old", "Train Map", True), SPACE], [("old", "Train Map", True), ("spacenew", "LIVE Satellite Map", True)])
    assert "https://youtu.be/spacenew" in server.run("restart", "satellites")[0]


def test_a_live_switched_off_by_hand_stays_off(server):
    output, code = server.run("restart", "trains", STATE="inactive")
    assert "switched off" in output and code == 0 and server.calls() == []


def test_the_live_comes_back_when_the_script_is_stopped_during_the_break(server):
    process = server.start("restart", "trains", OFF_AIR="20")
    until = time.monotonic() + 10
    while "stop live@trains" not in server.calls() and time.monotonic() < until:
        time.sleep(0.02)
    process.send_signal(signal.SIGTERM)
    process.communicate(timeout=10)
    assert server.calls() == ["stop live@trains", "start live@trains"]


def test_switching_on_sets_the_times_without_touching_the_lives(server):
    output, code = server.run()
    assert code == 0 and "On." in output
    assert "06,14,22:00:00 Europe/London" in (server.unit_folder / "live-part@trains.timer").read_text()
    assert "06,14,22:10:00 Europe/London" in (server.unit_folder / "live-part@satellites.timer").read_text()
    assert (server.path / "live-parts").read_text() == SCRIPT.read_text()
    assert server.calls() == ["enable -q --now live-part@trains.timer live-part@satellites.timer"]
    server.run("off")
    assert not list(server.unit_folder.glob("*.timer"))


def test_nothing_changes_on_a_machine_without_the_lives(server):
    (server.unit_folder / "live@.service").unlink()
    output, code = server.run()
    assert code == 1 and "nothing was changed" in output and server.calls() == []
