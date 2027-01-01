#!/usr/bin/env python3
"""Cut the two acted voices of `edinburgh` (edinburgh-acted.mp3, made with vidIQ's voices) into a tight track, and time every phrase.

    python3 scripts/shorts/acted_voice.py        # needs numpy, soundfile, ffmpeg

Writes edinburgh-voice.mp3 and edinburgh-voice.json: [[start, end, "words|shown", [when each piece starts, ...]], ...].
"""
import json
import pathlib
import subprocess
import tempfile

import numpy as np
import soundfile as sf

HERE, SPEED = pathlib.Path(__file__).parent, 1.19
# where the line starts in the recording; silence before it; words shown; phrases (from, to, silence before); which phrases start a new piece of the words
LINES = [
    (0, 0, "TRAIN|PLANE|COACH|Who’s FIRST?", [(.06, .69, 0), (.69, 1.27, 0), (1.40, 1.92, .06), (2.14, 3.36, .1)], [0, 1, 2, 3]),
    (3.657, .1, "7:30am… and they’re OFF!", [(.02, 2.26, 0)], [0]),
    (6.193, .12, "The train’s MILES ahead|Taking the plane?|You’re still on the TUBE", [(.01, 1.66, 0), (1.99, 2.82, .16), (3.02, 4.85, .16)], [0, 1, 2]),
    (11.301, .1, "10 o’clock. Finally…|TAKE-OFF!", [(.02, 1.9, 0), (2.3, 3.15, .25)], [0, 1]),
    (14.727, .1, "200 miles behind|100…|50!", [(.02, 1.78, 0), (2.1, 2.74, .2), (3.0, 3.56, .2)], [0, 1, 2]),
    (18.574, .08, "It’s PAST the train!|It’s LANDED!|Surely it’s WON?", [(.02, 1.39, 0), (1.53, 2.52, .1), (2.72, 3.85, .2)], [0, 1, 2]),
    (22.664, .5, "No.|This is an AIRPORT|You need a TRAM", [(.02, .52, 0), (.79, 1.88, .3), (2.16, 3.15, .25)], [0, 1, 2]),
    (26.073, .12, "Two miles to go!|The PLANE’S going to do it!", [(.02, 1.04, 0), (1.27, 2.77, .12)], [0, 1]),
    (28.98, .1, "Unless…|here comes the TRAIN!", [(.01, .27, 0), (.53, 1.16, .05), (1.45, 2.87, .25)], [0, 2]),
    (32.137, .3, "And the winner…|is…", [(.02, .76, 0), (1.05, 1.58, .4)], [0, 1]),
    (33.944, .9, "TRAIN WINS!|By FIVE minutes", [(.02, .92, 0), (1.05, 2.36, .12)], [0, 1]),
    (36.567, .4, "And the coach?|Oh dear…|5½ MORE HOURS", [(.02, .57, 0), (.86, 1.68, .08), (2.26, 2.9, .3), (3.4, 5.25, .3)], [1, 2, 3]),
    (42.011, .2, "Which would YOU take?", [(.02, .5, 0), (.66, 1.65, .1)], [0]),
]
with tempfile.TemporaryDirectory() as tmp:
    wav = pathlib.Path(tmp) / "in.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", HERE / "edinburgh-acted.mp3", "-ac", "1", "-ar", "44100", wav], check=True)
    a, rate = sf.read(wav)
    parts, rows, now = [], [], 0.0
    for at, wait, shown, phrases, starts in LINES:
        cut = [a[int((at + p[0]) * rate):int((at + p[1]) * rate)].copy() for p in phrases]
        level = np.sqrt(np.mean(np.concatenate(cut) ** 2))
        gain = float(np.clip(0.17 / level, 0.6, 3.0))      # the whisper comes up, the shouts stay shouts
        now += wait
        parts.append(np.zeros(int(wait * rate)))
        first, when = now, []
        for c, (_, _, gap) in zip(cut, phrases):
            n = 220
            c[:n] *= np.linspace(0, 1, n)
            c[-n:] *= np.linspace(1, 0, n)
            parts += [np.zeros(int(gap * rate)), c * gain]
            now += gap
            when.append(now)
            now += len(c) / rate
        rows.append([round(first / SPEED, 2), round(now / SPEED, 2), shown, [round(when[i] / SPEED, 2) for i in starts]])
    out = pathlib.Path(tmp) / "out.wav"
    sf.write(out, np.clip(np.concatenate(parts), -1, 1), rate)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", out, "-af", f"atempo={SPEED},highpass=f=70,acompressor=threshold=-18dB:ratio=2.5:attack=5:release=80:makeup=3dB,loudnorm=I=-15:TP=-1.5:LRA=9", "-ar", "44100", "-b:a", "160k", HERE / "edinburgh-voice.mp3"], check=True)
    (HERE / "edinburgh-voice.json").write_text(json.dumps(rows, ensure_ascii=False))
    for row in rows:
        print(row)
