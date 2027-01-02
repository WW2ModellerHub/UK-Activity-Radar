#!/usr/bin/env python3
"""Cut the two acted voices of a film (FILM-acted.mp3, made with vidIQ's voices) into a tight track, and time every phrase.

    python3 scripts/shorts/acted_voice.py FILM        # edinburgh, worst, high, south, lost, sea, tube, gatwick or slip; needs numpy, soundfile, ffmpeg

Writes FILM-voice.mp3 and FILM-voice.json: [[start, end, "words|shown", [when each piece starts, ...]], ...].
"""
import json
import pathlib
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

HERE, FILM = pathlib.Path(__file__).parent, sys.argv[1]
# where the line starts in the recording; silence before it; words shown; phrases (from, to, silence before); which phrases start a new piece of the words
FILMS = {"edinburgh": (1.19, [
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
]), "worst": (1.16, [
    (0, 0, "Whose trains are LATE the most?", [(0.05, 2.71, 0)], [0]),
    (3, .1, "567 busy stations|ONE loser", [(.01, 2.82, 0), (3.02, 4.26, .14)], [0, 1]),
    (7.619, .12, "Under 1 in 5 trains late?|You’re SAFE", [(.02, 2.22, 0), (2.61, 3.39, .2)], [0, 1]),
    (11.266, .15, "Hang on…|LONDON’S gone!|Nearly ALL of it!", [(.02, .49, 0), (.91, 2.0, .25), (2.18, 3.17, .12)], [0, 1, 2]),
    (14.619, .12, "Yes.|Stop moaning, London", [(.02, .66, 0), (.86, 2.34, .15)], [0, 1]),
    (17.269, .12, "Now it’s 1 in 3!|Birmingham New Street?", [(.02, 1.48, 0), (1.86, 2.98, .25)], [0, 1]),
    (20.412, .25, "Escapes.|Just!", [(.02, 1.18, 0), (1.38, 2.0, .12)], [0, 1]),
    (22.615, .12, "30 left!|10!|3!", [(.02, .94, 0), (1.02, 1.72, .15), (1.82, 2.68, .2)], [0, 1, 2]),
    (25.461, .15, "It’s STAFFORD!|It’s GOT to be Stafford!", [(.01, 1.22, 0), (1.37, 2.47, .12)], [0, 1]),
    (28.134, .5, "No.|Third.", [(.02, .43, 0), (.77, 1.29, .3)], [0, 1]),
    (29.714, .35, "Two left.|TAMWORTH…|or MANCHESTER?", [(.02, .68, 0), (1.08, 1.63, .35), (2.02, 2.85, .35)], [0, 1, 2]),
    (32.816, .95, "MANCHESTER!|OXFORD ROAD!|Almost HALF are late", [(.02, .87, 0), (1.06, 1.96, .15), (2.15, 4.01, .25)], [0, 1, 2]),
    (37.045, .35, "How bad is YOURS?", [(.01, .72, 0), (.92, 2.32, .15)], [0]),
]), "high": (1.12, [
    (0, 0, "Hang on!|Is this plane TOO HIGH to land?", [(.02, .58, 0), (.91, 2.71, .15)], [0, 1]),
    (3.068, .15, "That’s the runway|A normal plane|would be down THERE", [(.01, 1.02, 0), (1.34, 2.15, .25), (2.15, 3.1, 0)], [0, 1, 2]),
    (6.507, .12, "Nearly TWICE as high!|Nearly 3,000 feet!", [(.02, 1.85, 0), (1.96, 3.53, .1)], [0, 1]),
    (10.252, .1, "It’s NOT coming down!|It’ll never make it!", [(.02, 1.56, 0), (1.68, 2.94, .1)], [0, 1]),
    (13.518, .45, "Wait for it…", [(.02, .98, 0)], [0]),
    (14.783, .6, "Oh!|Down it GOES!", [(.02, .45, 0), (.73, 1.69, .12)], [0, 1]),
    (16.741, .15, "2,000!|1,000!|500!", [(.02, .8, 0), (1.02, 1.92, .3), (2.15, 3.25, .3)], [0, 1, 2]),
    (20.215, .55, "And…|landed.", [(.02, .69, 0), (.92, 1.57, .2)], [0, 1]),
    (22.071, .3, "HOW?!", [(.01, .76, 0)], [0]),
    (23.136, .2, "London City Airport|EVERY plane comes in|nearly twice as steep", [(.02, 1.37, 0), (1.75, 2.95, .2), (2.95, 4.22, 0)], [0, 1, 2]),
    (27.708, .15, "And the pilots need|special training!", [(.02, 1.25, 0), (1.25, 2.38, 0)], [0, 1]),
    (30.318, .3, "Would YOU want it?", [(.02, .66, 0), (.91, 2.31, .12)], [0]),
]), "south": (1.16, [
    (0, 0, "Hang on!|Why is there almost NO TUBE|down HERE?", [(.05, .63, 0), (1.09, 3.21, .08), (3.39, 4.06, .08)], [0, 1, 2]),
    (4.328, .15, "Every light is a Tube station|North of the river?|241!", [(.02, 1.8, 0), (2.12, 2.91, .15), (3.24, 4.78, .15)], [0, 1, 2]),
    (9.432, .2, "South of the river…|31.", [(.03, .96, 0), (1.39, 2.02, .5)], [0, 1]),
    (11.642, .2, "THIRTY-ONE?!|Is that IT?!", [(.02, 1.31, 0), (1.61, 2.44, .12)], [0, 1]),
    (14.555, .15, "It’s the ground, isn’t it?|Too hard to dig!", [(.03, 1.21, 0), (1.48, 2.54, .12)], [0, 1]),
    (17.39, .1, "That’s what everybody says|And it’s PARTLY true", [(.01, 1.51, 0), (1.87, 3.14, .18)], [0, 1]),
    (20.999, .3, "But watch the dark bit…", [(.02, 1.23, 0)], [0]),
    (38.48, .75, "Now switch on the|OVERGROUND trains!", [(.05, 1.0, 0), (1.0, 2.56, 0)], [0, 1]),
    (41.208, .35, "WHOA!|They’re EVERYWHERE!", [(.0, .74, 0), (.95, 2.34, .12)], [0, 1]),
    (43.690, .15, "159 overground|train stations!|They got there FIRST!", [(.02, 2.15, 0), (2.15, 3.2, 0), (3.43, 4.8, .12)], [0, 1, 2]),
    (31.196, .12, "So the south never|NEEDED the Tube?", [(.02, 1.45, 0), (1.45, 2.61, 0)], [0, 1]),
    (33.976, .15, "Ooh, careful…|So who’s got it better?|NORTH|or SOUTH?", [(.01, 1.21, 0), (1.55, 2.7, .2), (2.98, 3.43, .15), (3.66, 4.33, .15)], [0, 1, 2, 3]),
]), "lost": (1.1, [
    (0, 0, "Look OUT!|Did YOUR town lose its trains?", [(.06, .87, 0), (1.3, 3.03, .05)], [0, 1]),
    (40.353, .12, "In 1963…", [(.0, 1.8, 0)], [0]),
    (42.62, .15, "one man|wrote a LIST", [(.0, .46, 0), (.46, 1.78, 0)], [0, 1]),
    (9.027, .1, "How many stations|were on it?", [(.02, 1.0, 0), (1.0, 1.58, 0)], [0, 1]),
    (10.994, .2, "2,363", [(.02, .88, 0), (1.0, 2.95, .1)], [0]),
    (14.232, .2, "WHAT?!|They didn’t really|close them?!", [(.03, .61, 0), (1.04, 1.85, .15), (1.85, 2.57, 0)], [0, 1, 2]),
    (17.178, .25, "More than 2,000.|GONE.", [(.01, 1.54, 0), (2.08, 2.51, .4)], [0, 1]),
    (20.103, .35, "So that’s it?|They’re never coming back?", [(.02, .78, 0), (1.28, 2.42, .2)], [0, 1]),
    (22.874, .6, "Shh…|Listen…", [(.03, .44, 0), (.81, 1.17, .25)], [0, 1]),
    (24.518, 1.3, "No WAY!|It’s a TRAIN!", [(0, 1.2, 0), (1.2, 2.44, 0)], [0, 1]),
    (27.183, .15, "Ashington!|60 YEARS without trains|Now?|Over 2 MILLION journeys!", [(.02, .72, 0), (.95, 2.85, .12), (3.11, 3.51, .2), (3.71, 5.53, .15)], [0, 1, 2, 3]),
    (32.977, .25, "So which town|should be NEXT?", [(.02, .85, 0), (.85, 1.69, 0)], [0, 1]),
]), "sea": (1.1, [
    (0, 0, "WAIT!|Is this plane landing in the SEA?!", [(.05, .54, 0), (.88, 2.8, .08)], [0, 1]),
    (3.21, .1, "It IS!|It’s in the SEA!", [(.24, .8, 0), (1.04, 2.18, .1)], [0, 1]),
    (5.582, .12, "And it’s STILL going", [(0, 1.62, 0)], [0]),
    (7.367, .2, "Oh!|So it’s a SEAPLANE!", [(.02, .6, 0), (.8, 2.26, .1)], [0, 1]),
    (9.82, .15, "Look again.|It’s got WHEELS", [(0, .88, 0), (1.16, 2.32, .15)], [0, 1]),
    (12.368, .12, "Then it’s a CRASH!", [(0, 1.24, 0)], [0]),
    (13.729, .15, "No!|It’s a normal|passenger flight|From GLASGOW!", [(0, .9, 0), (1.2, 1.86, .12), (1.86, 2.8, 0), (3.08, 3.94, .15)], [0, 1, 2, 3]),
    (17.916, .15, "So where’s the RUNWAY?!", [(.02, 1.7, 0)], [0]),
    (19.991, .2, "Watch the water…", [(0, 1.24, 0)], [0]),
    (21.627, 1.0, "It’s a BEACH?!", [(.02, 1.26, 0)], [0]),
    (23.109, .25, "Barra, in Scotland|The beach IS the runway!", [(0, 1.58, 0), (1.86, 3.38, .2)], [0, 1]),
    (26.898, .35, "But then…|the tide comes back|TWICE a day…|the runway’s GONE", [(0, .6, 0), (.9, 2.02, .2), (2.36, 3.22, .25), (3.5, 4.56, .25)], [0, 1, 2, 3]),
    (31.739, .5, "So…|would YOU get on it?", [(.02, .6, 0), (.82, 1.861, .12)], [0, 1]),
]), "tube": (1.1, [
    (0, 0, "Why does the Tube STOP…|HERE?!", [(.06, 1.42, 0), (1.78, 2.34, .3)], [0, 1]),
    (2.655, .35, "Where’s the REST of it?!", [(0, 1.22, 0)], [0]),
    (4.116, .15, "Welcome…|to SOUTH London", [(.1, .84, 0), (1.06, 2.28, .15)], [0, 1]),
    (6.719, .15, "North of the river?|241 Tube stations!", [(0, .98, 0), (1.28, 3.88, .15)], [0, 1]),
    (10.91, .15, "South?|31.", [(.02, .55, 0), (.94, 1.66, .4)], [0, 1]),
    (12.802, .15, "THIRTY-ONE?!|Is the ground|too hard to dig?", [(.04, 1.24, 0), (1.58, 2.3, .12), (2.3, 3.36, 0)], [0, 1, 2]),
    (16.378, .12, "Partly.|But that’s NOT|the big reason", [(0, .6, 0), (.88, 1.72, .2), (1.72, 2.52, 0)], [0, 1, 2]),
    (19.312, .3, "Look…|UP", [(0, .34, 0), (.5, 1.08, .25)], [0, 1]),
    (20.719, .7, "WHOA!|They’re EVERYWHERE!", [(.02, .74, 0), (1.0, 2.36, .15)], [0, 1]),
    (23.267, .2, "159 overground|train stations!|They got there FIRST!", [(0, 1.95, 0), (1.95, 3.18, 0), (3.42, 4.66, .12)], [0, 1, 2]),
    (33.046, .25, "So the south never|NEEDED the Tube?", [(.02, 1.45, 0), (1.45, 2.61, 0)], [0, 1]),      # from south-acted.mp3, added to the end
    (28.24, .35, "Who’s got it better?|NORTH|or SOUTH?", [(.96, 1.94, 0), (2.22, 2.76, .2), (3.04, 3.7, .15)], [0, 1, 2]),
]), "gatwick": (1.08, [
    (0, 0, "This plane is LANDING…|and there’s another plane|ON the runway!", [(.04, 1.4, 0), (1.72, 2.72, .15), (2.72, 3.58, 0)], [0, 1, 2]),
    (3.916, .2, "Er…|is somebody going|to MOVE that?", [(.02, .56, 0), (.74, 1.66, .1), (1.66, 2.54, 0)], [0, 1, 2]),
    (6.795, .2, "This is Gatwick|55 planes an HOUR|on ONE runway", [(.02, 1.18, 0), (1.5, 3.02, .15), (3.22, 4.42, .12)], [0, 1, 2]),
    (11.617, .2, "So land them nose to tail?|Every plane leaves|two TORNADOES behind it", [(.02, 2.18, 0), (2.54, 3.84, .2), (3.84, 5.7, 0)], [0, 1, 2]),
    (17.463, .05, "WHOA!", [(.02, .88, 0)], [0]),
    (18.63, .25, "So you leave a gap|MILES of it|Now the runway’s EMPTY|and there’s a QUEUE", [(.02, 1.0, 0), (1.4, 2.26, .15), (2.72, 4.02, .2), (4.3, 5.7, .12)], [0, 1, 2, 3]),
    (24.622, .2, "So you FILL the gap!|One down|one up|One down|one up|Like cars merging", [(.02, 1.08, 0), (1.46, 2.06, .2), (2.22, 2.6, .16), (2.98, 3.58, .2), (3.74, 4.12, .16), (4.52, 6.34, .2)], [0, 1, 2, 3, 4, 5]),
    (31.316, .2, "But if the gap’s TOO SMALL?", [(.02, 1.38, 0)], [0]),
    (32.963, .2, "“Going AROUND!”", [(.02, .94, 0)], [0]),
    (34.101, .2, "Up he goes, to try again|So a computer checks the wind|and works out EVERY gap", [(.04, 1.84, 0), (2.32, 4.0, .2), (4.18, 5.54, .1)], [0, 1, 2]),
    (40.122, .2, "But he’s STILL in the way!|So they built him a SLIP ROAD|Off he goes…|and the next one’s rolling", [(.02, 2.46, 0), (2.86, 4.54, .2), (4.94, 5.64, .2), (5.9, 7.66, .15)], [0, 1, 2, 3]),
    (48.194, .25, "On New Year’s Eve|we watched one TAKE OFF|THIRTY SECONDS later…|the next was over the runway", [(.02, .96, 0), (1.16, 2.44, .1), (2.7, 4.1, .2), (4.28, 6.02, .12)], [0, 1, 2, 3]),
    (54.611, .25, "So yes|There IS a plane on the runway|It’s just LEAVING", [(.04, .7, 0), (.92, 2.44, .12), (2.86, 3.68, .35)], [0, 1, 2]),
]), "slip": (1.08, [
    (0, 0, "This train’s at FULL SPEED…|and the last carriage|has just come OFF!", [(.02, 1.70, 0), (1.89, 2.78, .1), (2.78, 3.85, 0)], [0, 1, 2]),
    (4.09, .15, "There are PEOPLE in there!", [(.01, 1.34, 0)], [0]),
    (5.66, .25, "It’s all right|They did it ON PURPOSE", [(.01, .94, 0), (1.23, 2.47, .15)], [0, 1]),
    (8.52, .25, "Nearly everyone wants|the BIG CITY|But a few want|this LITTLE TOWN|Stop for them…|and the whole train’s LATE", [(.01, 1.2, 0), (1.2, 2.06, 0), (2.41, 3.25, .2), (3.25, 4.19, 0), (4.55, 5.37, .2), (5.60, 7.29, .15)], [0, 1, 2, 3, 4, 5]),
    (16.14, .25, "So DON’T stop|Just… LET GO|of their carriage", [(.01, .95, 0), (1.18, 1.60, .15), (1.80, 2.4, .15), (2.4, 3.14, 0)], [0, 1, 3]),
    (19.62, .25, "But now it’s a RUNAWAY|with no ENGINE!|So there’s a GUARD on board|with his own BRAKE", [(.01, 1.25, 0), (1.33, 2.28, .08), (2.53, 3.88, .2), (3.95, 5.02, .08)], [0, 1, 2, 3]),
    (25.01, .2, "Brake too SOON?|You’re stuck in a FIELD|Too LATE?", [(.01, .83, 0), (1.08, 2.23, .15), (2.57, 3.17, .25)], [0, 1, 2]),
    (28.42, .15, "“That was my STOP!”", [(.01, 1.38, 0)], [0]),
    (30.05, .3, "Get it RIGHT…|and you roll up|to the platform|Like a shopping trolley…|full of PEOPLE", [(.01, .71, 0), (.87, 1.6, .15), (1.6, 2.41, 0), (2.68, 3.71, .2), (3.88, 4.79, .15)], [0, 1, 2, 3, 4]),
    (35.26, .25, "But how do you get it HOME?|Nobody found a way|to hook one back ON at speed|So another train|had to come and FETCH it", [(.02, 1.29, 0), (1.62, 3.1, .2), (3.1, 4.72, 0), (5.01, 5.95, .2), (5.95, 7.02, 0)], [0, 1, 2, 3, 4]),
    (42.59, .25, "Britain did this|for a HUNDRED YEARS|Some trains dropped THREE|One town after another", [(.01, .85, 0), (.85, 2.03, 0), (2.25, 3.81, .15), (3.92, 5.30, .1)], [0, 1, 2, 3]),
    (48.19, .25, "The LAST one was in 1960|So if you’re in the|back carriage TODAY…", [(.01, 1.91, 0), (2.16, 3.15, .2), (3.15, 4.28, 0)], [0, 1, 2]),
    (52.74, .3, "Er…|why is the train|getting SMALLER?", [(.01, .58, 0), (.70, 1.5, .1), (1.5, 2.63, 0)], [0, 1, 2]),
])}
SPEED, LINES = FILMS[FILM]
with tempfile.TemporaryDirectory() as tmp:
    wav = pathlib.Path(tmp) / "in.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", HERE / f"{FILM}-acted.mp3", "-ac", "1", "-ar", "44100", wav], check=True)
    a, rate = sf.read(wav)
    parts, rows, now = [], [], 0.0
    for at, wait, shown, phrases, starts in LINES:
        cut = [a[int((at + p[0]) * rate):int((at + p[1]) * rate)].copy() for p in phrases]
        level = np.sqrt(np.mean(np.concatenate(cut) ** 2))
        gain = float(np.clip(0.17 / level, 0.6, 3.0))      # the whisper comes up, the shouts stay shouts
        now += wait
        parts.append(np.zeros(int(wait * rate)))
        first, when = now, []
        for k, (c, (_, _, gap)) in enumerate(zip(cut, phrases)):
            ends = k == len(cut) - 1 or phrases[k + 1][2] > 0 or phrases[k + 1][0] != phrases[k][1]
            n = 220 if gap or c is cut[0] else 1
            c[:n] *= np.linspace(0, 1, n)
            c[-220:] *= np.linspace(1, 0, 220) if ends else 1
            parts += [np.zeros(int(gap * rate)), c * gain]
            now += gap
            when.append(now)
            now += len(c) / rate
        rows.append([round(first / SPEED, 2), round(now / SPEED, 2), shown, [round(when[i] / SPEED, 2) for i in starts]])
    out = pathlib.Path(tmp) / "out.wav"
    sf.write(out, np.clip(np.concatenate(parts), -1, 1), rate)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", out, "-af", f"atempo={SPEED},highpass=f=70,acompressor=threshold=-18dB:ratio=2.5:attack=5:release=80:makeup=3dB,loudnorm=I=-15:TP=-1.5:LRA=9", "-ar", "44100", "-b:a", "160k", HERE / f"{FILM}-voice.mp3"], check=True)
    (HERE / f"{FILM}-voice.json").write_text(json.dumps(rows, ensure_ascii=False))
    for row in rows:
        print(row)
