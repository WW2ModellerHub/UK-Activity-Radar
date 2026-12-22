"""Above you, as a stream: serves the page to OBS and keeps its satellites fresh.

Run it (or double-click start.bat) and add http://127.0.0.1:8765/#stream to OBS
as a 1920 x 1080 browser source. Needs Python 3.9 or later, nothing else.

CelesTrak's rules (celestrak.org/usage-policy.php): the list changes every two
hours, download it once per change, and stop when refused. So this asks every
8 hours, remembers across restarts when it may ask again, and after two
refusals in a row stops until someone runs it with --retry.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
LIVE, STATE = CACHE / "sats.csv", CACHE / "state.json"
URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=csv"
PORT = 8765
HOUR = 3600
REFRESH, REFUSED, OFFLINE = 8 * HOUR, 12 * HOUR, HOUR // 2
MAX_REFUSALS = 2
COLUMNS = ["OBJECT_NAME", "OBJECT_ID", "EPOCH", "MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "RA_OF_ASC_NODE",
           "ARG_OF_PERICENTER", "MEAN_ANOMALY", "NORAD_CAT_ID", "BSTAR", "MEAN_MOTION_DOT", "MEAN_MOTION_DDOT"]
SERVED = {"/": "index.html", "/index.html": "index.html", "/uk.json": "uk.json",
          "/lib/d3.min.js": "lib/d3.min.js", "/lib/satellite.min.js": "lib/satellite.min.js"}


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


def say(text: str) -> None:
    print(time.strftime("%d %b %H:%M  ") + text, flush=True)


def load_state() -> dict:
    try:
        state = json.loads(STATE.read_text())
        return {"next": float(state["next"]), "refusals": int(state["refusals"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"next": 0.0, "refusals": 0}


def write(path: Path, text: str) -> None:
    """Whole or not at all, so the page never reads half a file."""
    CACHE.mkdir(exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(text, encoding="utf-8", newline="\n")
    os.replace(part, path)


def fetch() -> str:
    request = urllib.request.Request(URL, headers={"Accept-Encoding": "gzip", "User-Agent": "above-you-stream/1.0"})
    with urllib.request.urlopen(request, timeout=60) as reply:
        if reply.status != 200:
            raise urllib.error.HTTPError(URL, reply.status, "unexpected answer", reply.headers, None)
        body = reply.read()
        return (gzip.decompress(body) if reply.headers.get("Content-Encoding") == "gzip" else body).decode("utf-8")


def refresh(state: dict, get=fetch, now=time.time) -> dict:
    """One download, if one is due. Returns the new state, already saved."""
    if state["refusals"] >= MAX_REFUSALS or now() < state["next"]:
        return state
    # Saved before asking: a crash or a restart must not ask again at once.
    write(STATE, json.dumps({**state, "next": now() + 2 * HOUR}))
    try:
        text, kept = trim(get())
        if kept < 1000:
            raise ValueError(f"only {kept} satellites in it")
        write(LIVE, text)
        state = {"next": now() + REFRESH, "refusals": 0}
        say(f"Satellite list updated: {kept:,} can pass over the UK.")
    except urllib.error.HTTPError as error:
        reason = " ".join((error.read(300) if error.fp else b"").decode("utf-8", "replace").split())
        state = {"next": now() + REFUSED, "refusals": state["refusals"] + 1}
        say(f"CelesTrak refused the download ({error.code}): {reason}")
        say("The stream carries on with the last list. " + (
            "Not asking again. Find out why, then start with --retry." if state["refusals"] >= MAX_REFUSALS else "One more try in 12 hours."))
    except ValueError as error:
        state = {"next": now() + REFUSED, "refusals": state["refusals"] + 1}
        say(f"The download was not usable ({error}). Keeping the last list.")
    except OSError as error:            # no internet, or it timed out
        state = {**state, "next": now() + OFFLINE}
        say(f"Could not reach CelesTrak ({error}). Trying again in 30 minutes.")
    write(STATE, json.dumps(state))
    return state


def keep_fresh() -> None:
    state = load_state()
    if state["refusals"] >= MAX_REFUSALS:
        say("Satellite updates are off after two refusals. Start with --retry to turn them back on.")
    while True:
        try:
            state = refresh(state)
        except Exception as error:      # a full disk, say: the stream must not lose its updates for good
            state = {**state, "next": time.time() + HOUR}
            say(f"Update failed ({error}). Trying again in an hour.")
        time.sleep(60)


class Page(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        path = path.split("?")[0].split("#")[0]
        if path == "/sats.csv":
            return str(LIVE if LIVE.exists() else HERE / "sats.csv")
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
        write(STATE, json.dumps({"next": load_state()["next"], "refusals": 0}))
    try:
        server = Server(("127.0.0.1", PORT), partial(Page, directory=str(HERE)))
    except OSError:
        sys.exit(f"Port {PORT} is in use: this is probably running already in another window.")
    threading.Thread(target=keep_fresh, daemon=True).start()
    print(f"\n  Above you is running. In OBS, add a Browser source:\n\n    URL     http://127.0.0.1:{PORT}/#stream\n"
          "    Width   1920\n    Height  1080\n\n  Leave this window open. Press Ctrl+C to stop.\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
