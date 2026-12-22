# Who's watching Britain?

A live map of the satellites that can photograph, scan or listen to Britain as they pass over, made to be streamed to YouTube from OBS. No website is needed.

On screen:

- **The satellite overhead now**: whose it is, what it does, its height and speed, and how long until it leaves.
- **Can it see the ground?** Worked out from the type of satellite, daylight, and the cloud forecast beneath it.
- **Passes since midnight**, counted live, and whose they were.
- **Arriving next**, with countdowns, and the next Space Station pass people can see.
- **Real satellite photos.** Every few minutes, viewers guess a UK town from its photo (A, B or C). When a Sentinel-2 satellite crosses Britain, its fleet's last clear photo of the nearest town comes up. The date is always shown.

## Start the stream (Windows)

1. Install Python from python.org and tick **Add to PATH**.
2. Make a file called `contact.txt` in this folder with your email or web address in it. This turns the cloud on: the Norwegian weather service asks every program to say how to reach its owner. It is sent to them and nowhere else.
3. Double-click `start.bat` and leave the window open.
4. In OBS, add a **Browser** source: URL `http://127.0.0.1:8765/#stream`, width `1920`, height `1080`.
5. In OBS, use **Settings > Stream > YouTube**, then **Start streaming**.

Refresh the browser source about once a week. Without `#stream`, the same address is an ordinary page with buttons.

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
| Map | Natural Earth | Public domain |

`stream.py` follows CelesTrak's limits: orbits every 8 hours, owners weekly, and it stops after two refusals until started with `--retry`. Do not make it ask more often.

## What it cannot know

- A pass means the satellite was overhead, not that it took a picture. Cameras can also look sideways from outside the dotted line.
- Many military satellites are missing from the public list, or listed without a job.
- What each satellite does is matched from its name in `index.html` (`WHAT`). Anything unmatched says so.
- Cloud is a forecast for the nearest of 40 places, not a measurement.

Tests: `python -m unittest test_stream` (never goes online).
