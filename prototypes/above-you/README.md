# What's over the UK right now?

A live map of the Starlinks and other satellites over Britain, made to be streamed to YouTube from OBS. No website is needed.

On screen:

- **Starlinks over the UK now**, as a big number and as bright dots with tails. Below it, what else is overhead.
- **The spinning Earth**, full screen after every fourth satellite, taking turns with the photos: everything that can pass within sight of the UK, at its real height, with the UK and the Space Station marked. Positions are live; only the view turns.
- **The Space Station countdown**, always at the bottom left: the next pass people can see from the middle of Britain, and which way to look.
- **The satellite we are following** (right): whose it is, what it does, its height and speed. Every other one is a Starlink. For cameras and radar: can it see the ground? For the rest: can you see it?
- **After dark**, towns light up, and ordinary cameras are left out because they see nothing.
- **Real satellite photos.** Viewers guess a UK town from its photo (A, B or C). When a Sentinel-2 satellite crosses Britain, its fleet's last clear photo of the nearest town comes up. The date is always shown.
- **Look up tonight**: the next Space Station pass, the chance of northern lights, the next meteor shower (or the Moon), and where the sky should be clear.
- **A panel that takes turns** (left): passes by satellites that can photograph, scan or listen, whose they were, Starlinks in sunlight, the lowest overhead, the newest and oldest, and more. A panel with nothing to show is skipped.
- **Along the bottom**, live facts, with an invitation to subscribe, chat or like after every second one.

"Over the UK" means the point beneath the satellite is inside the dotted line. More can be seen low in the sky.

The YouTube title, description, tags and thumbnail are in `docs/youtube/satellites.md`.

## Start the stream (Windows)

1. Install Python from python.org and tick **Add to PATH**.
2. Make a file called `contact.txt` in this folder with your email or web address in it. This turns the cloud on: the Norwegian weather service asks every program to say how to reach its owner. It is sent to them and nowhere else.
3. Double-click `start.bat` and leave the window open.
4. In OBS, add a **Browser** source: URL `http://127.0.0.1:8765/#stream`, width `1920`, height `1080`.
5. In OBS, use **Settings > Stream > YouTube**, then **Start streaming**.

Refresh the browser source about once a week. Without `#stream`, the same address is an ordinary page with buttons.

## Turn on chat guessing (optional)

Viewers type A, B or C, or the town's name, in the YouTube chat. The screen shows how many picked each one, then who got it right and the day's best guessers.

1. At console.cloud.google.com, make a project, turn on **YouTube Data API v3**, and create an **API key**. Limit the key to that one API. It is free and needs no card.
2. Make a file called `youtube.txt` in this folder with two lines:

       key = your API key
       video = the link to your live stream

3. Go live. Within about five minutes the black window says **Chat guessing is on**.

For a new stream, change the link in the file; there is no need to restart. In YouTube Studio, choose **Low latency**, so viewers see each question sooner.

- Each viewer's first guess counts. Guesses are accepted until five seconds after the answer appears, because viewers see the stream late.
- Names with links or swear words are never shown. Messages you delete before the answer do not count, and a viewer you ban loses their score.
- Only names and scores are kept, in `cache/scores.json` on this computer, and they start again each day.
- YouTube allows each Google project 10,000 units a day. This uses up to about 7,000 and stops itself at 8,000. **If the key comes from the same Google project as Activity Radar's, the two share that allowance**: add a line `units = 2000` here, and guessing stops for the day once that is used.
- Keep `youtube.txt` private. Never show it on stream or send it to anyone.

## Get newer photos (optional, about once a month)

    pip install rasterio pillow mgrs
    python photos.py

It looks for each town's latest photo that is almost free of cloud and takes about a minute. A town keeps its old photo if there is no newer clear one. The stream picks up new photos within 15 minutes.

## Where the data comes from

| Data | Source | Terms |
|---|---|---|
| Orbits, owners, launch dates | CelesTrak | Free. Its usage policy does not mention commercial use either way: **ask them before turning on ads** |
| Photos | Copernicus Sentinel-2, from Amazon's open data | Free, including commercial use. Credit is on screen |
| Cloud | MET Norway | CC BY 4.0. Credit is on screen |
| Northern lights | NOAA Space Weather Prediction Center | Public domain. Credit is on screen |
| Meteor showers, the Moon | Worked out in `index.html`; shower peaks from the International Meteor Organization | Facts, no licence needed |
| Map | Natural Earth | Public domain |

`stream.py` follows CelesTrak's limits: orbits every 8 hours, owners weekly, and it stops after two refusals until started with `--retry`. Do not make it ask more often.

## What it cannot know

- A pass means the satellite was overhead, not that it took a picture. Cameras can also look sideways from outside the dotted line.
- Many military satellites are missing from the public list, or listed without a job.
- What each satellite does is matched from its name in `index.html` (`WHAT`). Anything unmatched says so.
- The northern lights are hard to predict. The bands used (Kp 5 for Scotland, 6 for northern England and Northern Ireland, 7 for Wales and the Midlands, 8 for everywhere) are a rule of thumb, and sources differ.
- "Look up tonight" is worked out for the middle of Britain. Space Station times can differ by a few minutes elsewhere.
- Cloud is a forecast for the nearest of 40 places, not a measurement.

Tests: `python -m unittest test_stream` (never goes online).
