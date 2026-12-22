"""Who's watching Britain?, as a stream: serves the page to OBS and keeps its data fresh.

Run it (or double-click start.bat) and add http://127.0.0.1:8765/#stream to OBS
as a 1920 x 1080 browser source. Needs Python 3.9 or later, nothing else.

CelesTrak's rules (celestrak.org/usage-policy.php): the list changes every two
hours, download it once per change, and stop when refused. So this asks every
8 hours, remembers across restarts when it may ask again, and after two
refusals in a row stops until someone runs it with --retry. The list of owners
changes slowly, so that is asked for once a week, under the same rules.

Cloud comes from MET Norway (api.met.no, CC BY 4.0), once an hour. Its rules ask
every program to say how to reach its owner, so it stays off until contact.txt
holds an email or web address.

The northern lights forecast comes from NOAA (public domain), twice an hour.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, NamedTuple

from chat import Chat

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=csv"
OWNERS_URL = "https://celestrak.org/satcat/records.php?GROUP=active&FORMAT=csv"
CLOUD_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat:.2f}&lon={lon:.2f}"
LIGHTS_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"
PORT = 8765
HOUR = 3600
WINDOWS_CURL = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "curl.exe"
REFRESH, REFUSED, OFFLINE, OWNERS_EVERY, CLOUD_EVERY, LIGHTS_EVERY = 8 * HOUR, 12 * HOUR, HOUR // 2, 7 * 24 * HOUR, HOUR, HOUR // 2
MAX_REFUSALS = 2
COLUMNS = ["OBJECT_NAME", "OBJECT_ID", "EPOCH", "MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "RA_OF_ASC_NODE",
           "ARG_OF_PERICENTER", "MEAN_ANOMALY", "NORAD_CAT_ID", "BSTAR", "MEAN_MOTION_DOT", "MEAN_MOTION_DDOT"]
FILES = ["index.html", "uk.json", "world.json", "photos.json", "lib/d3.min.js", "lib/satellite.min.js"]
SERVED = {"/": "index.html", **{"/" + name: name for name in FILES}}
KEPT_FRESH = {"/sats.csv", "/owners.csv", "/cloud.json", "/lights.json"}      # the cache's copy if there is one, else the one supplied


def trim(text: str) -> tuple[str, int]:
    """The satellites that can rise 10 degrees above the horizon somewhere in the UK."""
    rows = csv.DictReader(io.StringIO(text))
    if not set(COLUMNS) <= set(rows.fieldnames or []):
        raise ValueError("not the satellite list: " + text[:200])
    out, seen, low = [], set(), math.radians(10)
    for row in rows:
        name = row["OBJECT_NAME"]
        if name.startswith(("ISS (", "CSS (")) and name not in ("ISS (ZARYA)", "CSS (TIANHE)"):
            continue                    # a module of a station already listed
        try:
            motion, tilt = float(row["MEAN_MOTION"]), float(row["INCLINATION"])
            top = (398600.8 / (motion * 2 * math.pi / 86400) ** 2) ** (1 / 3) * (1 + float(row["ECCENTRICITY"]))
            reach = math.degrees(math.acos(6378 / top * math.cos(low)) - low)
            orbit = (round(motion, 5), round(tilt, 3), round(float(row["RA_OF_ASC_NODE"]), 2), round(float(row["MEAN_ANOMALY"]), 1))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if min(tilt, 180 - tilt) + reach < 49.8 or orbit in seen:
            continue                    # never seen from the UK, or docked to one already listed
        seen.add(orbit)
        out.append(row)
    text_out = io.StringIO()
    writer = csv.DictWriter(text_out, COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(out)
    return text_out.getvalue(), len(out)


def owners(text: str) -> tuple[str, int]:
    """Who each satellite belongs to and when it was launched."""
    rows = csv.DictReader(io.StringIO(text))
    if not {"NORAD_CAT_ID", "OWNER", "LAUNCH_DATE"} <= set(rows.fieldnames or []):
        raise ValueError("not the list of owners: " + text[:200])
    lines = [f"{row['NORAD_CAT_ID']},{row['OWNER']},{row['LAUNCH_DATE']}" for row in rows]
    return "\n".join(["id,owner,launched", *lines]) + "\n", len(lines)


def say(text: str) -> None:
    print(time.strftime("%d %b %H:%M  ") + text, flush=True)


class Download(NamedTuple):
    """One of CelesTrak's files: what to call it, where it goes, how often to ask."""
    what: str
    url: str
    file: str
    shape: Callable[[str], tuple[str, int]]
    every: int

    @property
    def live(self) -> Path:
        return CACHE / self.file

    @property
    def state(self) -> Path:
        return CACHE / (self.file + ".state.json")


SATS = Download("satellite list", URL, "sats.csv", trim, REFRESH)
OWNERS = Download("list of owners", OWNERS_URL, "owners.csv", owners, OWNERS_EVERY)


def load_state(job: Download = SATS) -> dict:
    try:
        state = json.loads(job.state.read_text())
        return {"next": float(state["next"]), "refusals": int(state["refusals"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"next": 0.0, "refusals": 0}


def write(path: Path, text: str) -> None:
    """Whole or not at all, so the page never reads half a file."""
    CACHE.mkdir(exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(text, encoding="utf-8", newline="\n")
    os.replace(part, path)


def fetch(url: str, agent: str = "satellite-stream/2.0") -> str:
    try:
        return python_fetch(url, agent)
    except urllib.error.URLError as error:
        # Python on Windows knows only the root certificates Windows has already saved. Windows' own curl
        # makes the same checks, and has Windows collect a missing one.
        if WINDOWS_CURL.exists() and isinstance(error.reason, ssl.SSLCertVerificationError):
            return curl_fetch(url, agent)
        raise


def curl_fetch(url: str, agent: str) -> str:
    done = subprocess.run([str(WINDOWS_CURL), "-q", "-sS", "--proto", "=https", "--max-time", "60", "-A", agent, "-w", "\n%{http_code}", url],
                          capture_output=True, timeout=90)
    if done.returncode:
        raise OSError("curl: " + done.stderr.decode("utf-8", "replace").strip()[:200])
    body, _, code = done.stdout.decode("utf-8").rpartition("\n")
    if code != "200":
        raise urllib.error.HTTPError(url, int(code), "unexpected answer", None, None)
    return body


def python_fetch(url: str, agent: str) -> str:
    request = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "User-Agent": agent})
    with urllib.request.urlopen(request, timeout=30) as reply:
        if reply.status != 200:
            raise urllib.error.HTTPError(url, reply.status, "unexpected answer", reply.headers, None)
        body = reply.read()
        return (gzip.decompress(body) if reply.headers.get("Content-Encoding") == "gzip" else body).decode("utf-8")


def refresh(state: dict, get=fetch, now=time.time, job: Download = SATS) -> dict:
    """One download, if one is due. Returns the new state, already saved."""
    if state["refusals"] >= MAX_REFUSALS or now() < state["next"]:
        return state
    # Saved before asking: a crash or a restart must not ask again at once.
    write(job.state, json.dumps({**state, "next": now() + 2 * HOUR}))
    try:
        text, kept = job.shape(get(job.url))
        if kept < 1000:
            raise ValueError(f"only {kept} lines in it")
        write(job.live, text)
        state = {"next": now() + job.every, "refusals": 0}
        say(f"Updated the {job.what}: {kept:,} satellites.")
    except urllib.error.HTTPError as error:
        reason = " ".join((error.read(300) if error.fp else b"").decode("utf-8", "replace").split())
        state = {"next": now() + REFUSED, "refusals": state["refusals"] + 1}
        say(f"CelesTrak refused the {job.what} ({error.code}): {reason}")
        say("The stream carries on with the last list. " + (
            "Not asking again. Find out why, then start with --retry." if state["refusals"] >= MAX_REFUSALS else "One more try in 12 hours."))
    except ValueError as error:
        state = {"next": now() + REFUSED, "refusals": state["refusals"] + 1}
        say(f"The download was not usable ({error}). Keeping the last list.")
    except OSError as error:            # no internet, or it timed out
        state = {**state, "next": now() + OFFLINE}
        say(f"Could not reach CelesTrak ({error}). Trying again in 30 minutes.")
    write(job.state, json.dumps(state))
    return state


def contact() -> str:
    try:
        return " ".join((HERE / "contact.txt").read_text(encoding="utf-8-sig").split())
    except OSError:
        return ""


def cloud(who: str, get=fetch, now=time.time, pause: float = 0.3) -> bool:
    """The forecast cloud over each place, now and for the next 24 hours. False if refused: then stop asking.
    Raises the reason if the first few places all fail, so that a fault is said out loud."""
    found, ahead, failed = {}, {}, 0
    for place in json.loads((HERE / "places.json").read_text(encoding="utf-8")):
        try:
            series = json.loads(get(CLOUD_URL.format(**place), "satellite-stream/2.0 " + who))["properties"]["timeseries"]
            hour = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(now() + HOUR / 2))
            steps = [s for s in series if s["time"] >= hour][:24]
            cover = [[s["time"], s["data"]["instant"]["details"]["cloud_area_fraction"]] for s in steps]
            if cover:
                found[place["name"]], ahead[place["name"]] = cover[0][1], cover
                if len(found) == 1:
                    say("Cloud is on. The rest of the towns take about a minute.")
        except urllib.error.HTTPError as error:
            if error.code in (403, 429):
                say(f"MET Norway refused the cloud forecast ({error.code}). Not asking again until this is restarted.")
                return False
            failed, why = failed + 1, error
        except (OSError, ValueError, KeyError) as error:
            failed, why = failed + 1, error     # that place has no cloud this hour
        if failed >= 3 and not found:
            raise why
        time.sleep(pause)
    if found:
        write(CACHE / "cloud.json", json.dumps({"at": int(now() * 1000), "places": found, "ahead": ahead}))
    return True


def lights(get=fetch, now=time.time) -> None:
    """How disturbed the Earth's magnetic field is, and is expected to be (Kp, 0 to 9), every 3 hours."""
    rows = json.loads(get(LIGHTS_URL))
    if rows and isinstance(rows[0], list):      # NOAA has also sent this as a table with a heading row
        rows = [dict(zip(rows[0], row)) for row in rows[1:]]
    kp = [[row["time_tag"].replace(" ", "T") + "Z", float(row["kp"])] for row in rows]
    if not kp or not all(0 <= value <= 9 for _, value in kp):
        raise ValueError("not the northern lights forecast")
    write(CACHE / "lights.json", json.dumps({"at": int(now() * 1000), "kp": kp}))


def keep_lights() -> None:
    told = False
    while True:
        try:
            lights()
            told = False
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if not told:
                say(f"Could not read the northern lights forecast ({error}). Trying again every 30 minutes.")
            told = True
        time.sleep(LIGHTS_EVERY)


def keep_fresh(jobs=(SATS, OWNERS)) -> None:
    states = {job: load_state(job) for job in jobs}
    for job in jobs:
        if states[job]["refusals"] >= MAX_REFUSALS:
            say(f"Updates to the {job.what} are off after two refusals. Start with --retry to turn them back on.")
    while True:
        for job in jobs:
            try:
                states[job] = refresh(states[job], job=job)
            except Exception as error:  # a full disk, say: the stream must not lose its updates for good
                states[job] = {**states[job], "next": time.time() + HOUR}
                say(f"Update failed ({error}). Trying again in an hour.")
        time.sleep(60)


def keep_cloud() -> None:
    who = contact()
    if not who:
        say("Cloud is off. To turn it on, put your email or web address in contact.txt and start this again.")
        return
    while True:
        try:
            if not cloud(who):
                return
        except Exception as error:
            say(f"Cloud update failed ({type(error).__name__}: {error}). Trying again in 10 minutes.")
            time.sleep(CLOUD_EVERY / 6)
            continue
        time.sleep(CLOUD_EVERY)


CHAT = Chat(HERE / "youtube.txt", CACHE / "scores.json", say)


class Page(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/quiz?"):
            return self.quiz()
        return super().do_GET()

    def quiz(self) -> None:
        # Only the stream's own page may ask: other websites cannot send this header here.
        if self.headers.get("X-Quiz") != "1" or self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.send_error(403)
        asked = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            start, end = (float(asked[name][0]) / 1000 for name in ("from", "to"))
            answer = CHAT.quiz(asked["page"][0], asked["phase"][0], start, end, int(asked["answer"][0]), asked["o"][:3])
        except (KeyError, ValueError):
            return self.send_error(400)
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def translate_path(self, path: str) -> str:
        path = path.split("?")[0].split("#")[0]
        if path in KEPT_FRESH:
            fresh = CACHE / path[1:]
            return str(fresh if fresh.exists() else HERE / path[1:])
        if re.fullmatch(r"/photos/[a-z-]+\.jpg", path):
            return str(HERE / path[1:])
        return str(HERE / SERVED.get(path, "not-here"))

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args) -> None:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let two copies share the port unnoticed.
    allow_reuse_address = os.name != "nt"


def main() -> None:
    if "--retry" in sys.argv:
        for job in (SATS, OWNERS):
            write(job.state, json.dumps({"next": load_state(job)["next"], "refusals": 0}))
    try:
        server = Server(("127.0.0.1", PORT), partial(Page, directory=str(HERE)))
    except OSError:
        sys.exit(f"Port {PORT} is in use: this is probably running already in another window.")
    threading.Thread(target=keep_fresh, daemon=True).start()
    threading.Thread(target=keep_cloud, daemon=True).start()
    threading.Thread(target=keep_lights, daemon=True).start()
    print(f"\n  Who's watching Britain? is running. In OBS, add a Browser source:\n\n    URL     http://127.0.0.1:{PORT}/#stream\n"
          "    Width   1920\n    Height  1080\n\n  Leave this window open. Press Ctrl+C to stop.\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
