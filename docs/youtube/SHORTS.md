# Shorts, TikTok and Reels clips

The TV map has a tall layout for phones: `https://activityradar.uk/tv?shorts=1`
(1080 x 1920). The map fills the top, the scene card sits below it, and both
keep clear of the apps' own buttons (down the right) and titles (along the
bottom). The side widgets, chat and QR code are left out.

`?kinds=landings,late` shows only those kinds of scene (any, if none are on).
Useful kinds: `landings` (Heathrow arrivals), `late` and `trains` (delays),
`planes` and `sky` (notable aircraft), `board` (a station's departures),
`roads`, `fact`, `special`, `race`, `overview`.

## Filming clips

```
node scripts/shorts/record.js --kinds landings --clips 2
```

Each clip is one whole scene, from the moment the map lands there to the next
scene: about 35 seconds, silent, H.264 MP4 in `shorts-output/`. Add music in
the app when posting (YouTube Shorts and TikTok both have a licensed library).
It needs ffmpeg, and Playwright's Chromium (or `CHROME_PATH=/path/to/chrome`).
`--help` options are listed at the top of the script.

## Posting

- **YouTube Shorts:** upload in YouTube Studio. Link the live stream as the
  Short's related video, so viewers can tap through to it.
- **TikTok / Instagram Reels:** post from the app, or through vidIQ once the
  accounts are connected there (free; X posts cost vidIQ credits).

A title that names the moment works best, e.g. "9 planes lining up to land at
Heathrow right now" or "Every train in Britain, live", with #trains #aviation
#uk #shorts.
