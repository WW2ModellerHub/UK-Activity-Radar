# Above you: a live stream of the satellites over the UK

No website needed. Your computer runs the page, OBS films it, YouTube shows it.

## Set up (once)

1. Install [Python](https://www.python.org/downloads/) (on Windows, tick "Add to PATH") and [OBS](https://obsproject.com/).
2. Start the page: double-click `start.bat`, or on a Mac run `python3 stream.py`. Leave the window open.
3. In OBS, **Settings > Video**: set both resolutions to 1920x1080, 30 FPS.
4. In OBS, **Sources > + > Browser**: URL `http://127.0.0.1:8765/#stream`, width 1920, height 1080.
   Untick "Shutdown source when not visible".
5. In YouTube Studio, **Create > Go live > Stream**. Copy the stream key.
6. In OBS, **Settings > Stream**: choose YouTube, paste the key. **Settings > Output**: 6000 Kbps, keyframe interval 2 s.
7. Press **Start Streaming**, then check the picture in YouTube Studio.

Never share the stream key or put it in this repository.

## Good to know

- Already running another stream? Create a second stream key in YouTube Studio and run a second copy of OBS with its own profile.
- Turn off sleep and automatic restarts on the computer.
- YouTube only keeps a replay of streams under 12 hours.
- The satellite list refreshes every 8 hours. If CelesTrak refuses twice, updates stop and the window says why; fix it, then run `start.bat --retry`.
- Check CelesTrak's position on commercial use before turning on ads.

Orbits: CelesTrak. Map: Natural Earth via world-atlas.
