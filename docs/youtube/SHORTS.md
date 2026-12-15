# Shorts, TikTok and Reels clips

The TV map has a tall layout for phones: `https://activityradar.uk/tv?shorts=1`
(1080 x 1920). The map fills the top, the scene card sits below it, and both
keep clear of the apps' own buttons (down the right) and titles (along the
bottom). The side widgets, chat and QR code are left out.

`?kinds=landings,late` shows only those kinds of scene (any, if none are on).
Useful kinds: `landings` (Heathrow arrivals), `late` and `trains` (delays),
`planes` and `sky` (notable aircraft), `board` (a station's departures),
`roads`, `fact`, `special`, `race`, `overview`.

## Story Shorts (the ones that work)

A 24-second video about one thing happening right now: a hook ("This train
is 53 minutes late."), a dive from the whole country down to it, two cards that
tell the story, and an end card pointing at the live stream. With a sound bed.

```
node scripts/shorts/story.js --story late        # the latest train National Rail explains
node scripts/shorts/story.js --story plane       # a military, rescue or rare aircraft
node scripts/shorts/story.js --story test        # a Network Rail test train
node scripts/shorts/story.js --story special     # a railtour or charter
node scripts/shorts/story.js --story race        # train against car, leaving now
node scripts/shorts/story.js --story all         # one of each that has a story now
node scripts/shorts/story.js --story all --stills   # a contact sheet each, to check first
```

A story is only made when there is one: a late train with no reason
published, or a Tube "delay" that is a data slip, is skipped. The words come
from `scripts/shorts/stories.js` (tested in `e2e/shorts-stories.spec.js`); the
look is `scripts/shorts/story.html`. Post them while they are true: the hook
says the time.

## Filming clips of the TV page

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
