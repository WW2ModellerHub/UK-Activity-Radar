#!/usr/bin/env python3
"""Read a Short's lines aloud with Kokoro (a free voice, Apache 2.0) and time them. For `twice`, `wrong` and `home` in ten-films.js, and `over` in night-films.js.

    python3 -m venv env && env/bin/pip install kokoro-onnx soundfile
    # kokoro-v1.0.onnx and voices-v1.0.bin: github.com/thewh1teagle/kokoro-onnx, release model-files-v1.0
    env/bin/python scripts/shorts/voice.py FOLDER_WITH_THE_MODEL FILM

Writes FILM-voice.mp3 and FILM-voice.json: [[start, end, "words shown|a few at a time"], ...]. The film takes its cuts from the times.
"""
import json
import pathlib
import subprocess
import sys

import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

HERE, MODEL, FILM = pathlib.Path(__file__).parent, pathlib.Path(sys.argv[1]), sys.argv[2]
VOICE = "bf_emma"
# seconds to wait first, speed, what is said, what is shown
FILMS = {"twice": [
    (0.05, 1.25, "How can a train leave in twenty twenty-seven,", "How can a train|leave in 2027"),
    (0.02, 1.25, "and arrive in twenty twenty-six?", "and arrive|in 2026?"),
    (0.18, 1.18, "Say you get on in Calais, just after midnight. Happy New Year!", "Say you get on|in Calais|just after midnight|Happy New Year! 🥳"),
    (0.12, 1.15, "Now you're under the sea,", "Now you’re|under the SEA 🌊"),
    (0.05, 1.12, "and halfway across, the year goes backwards!", "and halfway across|the year goes|BACKWARDS! 🤯"),
    (0.15, 1.15, "Because England is an hour behind.", "Because England|is an hour BEHIND"),
    (0.12, 1.15, "But midnight is coming. Can you beat it?", "But midnight|is coming…|Can you BEAT it? ⏳"),
    (0.35, 1.10, "Yes! Twenty minutes to spare.", "YES!|20 minutes to spare"),
    (0.10, 1.15, "So you get New Year twice!", "So you get|New Year TWICE! 🎆"),
    (0.20, 1.15, "But go the other way, and midnight never happens.", "But go the other way|and midnight|NEVER happens 😳"),
    (0.15, 1.10, "So, twice? Or never?", "So, TWICE?|Or NEVER?"),
], "wrong": [
    (0.03, 1.18, "Is your town's midnight wrong?", "Is YOUR town's midnight WRONG?"),
    (0.12, 1.15, "By the sun, Glasgow's is seventeen minutes late!", "By the SUN ☀️|Glasgow’s is|17 minutes LATE!"),
    (0.15, 1.15, "Midnight sweeps across Britain, from east to west.", "Midnight sweeps|across Britain|EAST to WEST"),
    (0.12, 1.12, "Lowestoft first. Then London. Birmingham, eight minutes late. And Penzance? Twenty-two!", "Lowestoft first|Then London|Birmingham: 8 LATE|And Penzance?|22 minutes! 😳"),
    (0.20, 1.12, "So why do we all cheer together?", "So why do we all|cheer TOGETHER? 🤔"),
    (0.30, 1.10, "Trains! Every town kept its own time, so timetables were chaos.", "TRAINS! 🚂|Every town kept|its own time|Timetables? CHAOS 🤯"),
    (0.10, 1.12, "So the railways put everyone on London time.", "So the railways|put EVERYONE|on London time"),
    (0.20, 1.12, "But one clock in Bristol still shows both!", "But one clock|in Bristol|STILL shows both! 😮"),
    (0.20, 1.10, "So, is your town early? Or late?", "So is YOUR town|EARLY?|Or LATE?"),
], "home": [
    (0.03, 1.18, "When's your last train home tonight?", "When's YOUR last train home tonight?"),
    (0.12, 1.15, "It's New Year's Eve, and you're in London.", "It’s New Year’s Eve 🎆|and you’re in LONDON"),
    (0.15, 1.12, "Birmingham? Five past eleven. Easy!", "Birmingham?|11:05pm|Easy! 😎"),
    (0.12, 1.12, "Cardiff, nine forty-two.", "Cardiff|9:42pm"),
    (0.10, 1.12, "Leeds, eight-forty.", "Leeds|8:40pm"),
    (0.08, 1.12, "Newcastle, half past eight.", "Newcastle|8:30pm"),
    (0.12, 1.10, "Manchester? Seven thirteen!", "Manchester?|7:13pm! 😬"),
    (0.10, 1.10, "Liverpool? Six forty-three!", "Liverpool?|6:43pm! 😱"),
    (0.20, 1.12, "But one city's last train goes at teatime!", "But ONE city’s|last train goes|at TEATIME! ☕"),
    (0.35, 1.05, "Glasgow! Five twenty-nine.", "GLASGOW!|5:29pm 🤯"),
    (0.20, 1.12, "Miss it, and the next one's next year!", "Miss it|and the next one’s|NEXT YEAR! 😂"),
    (0.20, 1.10, "So, where's home for you?", "So, where’s home|for YOU? 👇"),
], "over": [      # the numbers are from over_plan.py: change both together
    (0.03, 1.18, "How many planes fly over your town?", "How many planes fly|over YOUR town?"),
    (0.12, 1.15, "This is one real hour over Britain, on New Year's Eve.", "One real hour|over Britain|on New Year’s Eve"),
    (0.15, 1.12, "Plymouth? Just one.", "Plymouth?|1"),
    (0.12, 1.12, "Leeds, two.", "Leeds|2"),
    (0.12, 1.12, "Glasgow, seven.", "Glasgow|7"),
    (0.12, 1.12, "Manchester, eleven.", "Manchester|11"),
    (0.12, 1.12, "Birmingham, twenty-five.", "Birmingham|25"),
    (0.12, 1.12, "London, sixty-one.", "London|61"),
    (0.20, 1.12, "But one town gets a plane every thirty-six seconds.", "But ONE town|gets a plane|every 36 seconds"),
    (0.30, 1.05, "Ashford, in Surrey. Ninety-nine, in one hour!", "Ashford in Surrey|99 in one hour"),
    (0.25, 1.10, "So, how many over yours?", "So, how many|over YOURS?"),
], "edinburgh": [      # the times and miles behind it are in night-films.js: change both together
    (0.00, 1.18, "Train! Plane! Coach! Who's first to Edinburgh?", "TRAIN|PLANE|COACH|Who’s FIRST?"),
    (0.10, 1.18, "Half past seven, and they're off!", "7:30am… and they’re OFF!"),
    (0.25, 1.15, "The train's miles ahead. Taking the plane? You're still on the Tube!", "The train’s MILES ahead|Taking the plane?|You’re still on the TUBE"),
    (0.25, 1.12, "Ten o'clock. Finally, take off!", "10 o’clock. Finally…|TAKE-OFF!"),
    (0.15, 1.15, "It's two hundred miles behind. One hundred. Fifty!", "200 miles behind|100…|50!"),
    (0.12, 1.18, "It's past the train! And it's landed! Surely, it's won?", "It’s PAST the train!|It’s LANDED!|Surely it’s WON?"),
    (0.50, 1.05, "No. This is an airport. You need another tram.", "No.|This is an AIRPORT|You need a TRAM"),
    (0.20, 1.18, "Two miles to go! The plane's going to do it!", "Two miles to go!|The PLANE’S going to do it!"),
    (0.15, 1.15, "Unless... here comes the train!", "Unless…|here comes the TRAIN!"),
    (0.30, 0.98, "And the winner... is...", "And the winner…|is…"),
    (0.90, 1.05, "The train! By five minutes!", "TRAIN WINS!|By FIVE minutes"),
    (0.45, 1.08, "And the coach? Oh dear. Five and a half more hours.", "And the coach?|Oh dear…|5½ MORE HOURS"),
    (0.25, 1.10, "So, which would you take?", "Which would YOU take?"),
]}

kokoro, parts, times, now = Kokoro(str(MODEL / "kokoro-v1.0.onnx"), str(MODEL / "voices-v1.0.bin")), [], [], 0.0
for wait, speed, said, shown in FILMS[FILM]:
    a, rate = kokoro.create(said, voice=VOICE, speed=speed, lang="en-gb")
    loud = np.where(np.abs(a) > 0.01)[0]
    a = a[max(0, loud[0] - 300): loud[-1] + 1500]
    a[-600:] *= np.linspace(1, 0, 600)
    now += wait
    parts += [np.zeros(int(wait * rate)), a]
    times.append([round(now, 2), round(now + len(a) / rate, 2), shown])
    now += len(a) / rate
    print(times[-1], kokoro.tokenizer.phonemize(said, "en-gb"))
wav = MODEL / "out.wav"
sf.write(wav, np.concatenate(parts), rate)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-af", "highpass=f=70,acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=4dB,loudnorm=I=-15:TP=-1.5:LRA=7", "-ar", "44100", "-b:a", "160k", HERE / f"{FILM}-voice.mp3"], check=True)
(HERE / f"{FILM}-voice.json").write_text(json.dumps(times, ensure_ascii=False))
