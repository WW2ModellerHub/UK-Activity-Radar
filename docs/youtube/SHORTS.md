# Shorts, TikTok and Reels clips

The TV map has a tall layout for phones: `https://activityradar.uk/tv?shorts=1`
(1080 x 1920). The map fills the top, the scene card sits below it, and both
keep clear of the apps' own buttons (down the right) and titles (along the
bottom). The side widgets, chat and QR code are left out.

`?kinds=landings,late` shows only those kinds of scene (any, if none are on).
Useful kinds: `landings` (Heathrow arrivals), `late` and `trains` (delays),
`planes` and `sky` (notable aircraft), `board` (a station's departures),
`roads`, `fact`, `special`, `race`, `overview`.

## Rules every Short follows

Built into both renderers (`story.html`, `lapse.html`) and the encoder
(`encode.js`), so every new Short gets them:

1. **The words are on the very first frame.** No fade-in: most viewers watch
   muted and decide in a second whether to swipe.
2. **The best number comes first.** The hook says the payoff ("A plane lands
   at Gatwick every 2.3 minutes", "721 miles on one train"); the film shows it.
3. **It loops.** The last half second fades into the first frame, so a
   rewatch has no seam.
4. **One format, repeated with a new twist.** "[Place] right now" for live
   stories; "like ants" for time-lapses. When one does 3x the channel's usual
   views, make the next five like it.
5. **As long as the story needs**, no longer (about 24 to 34 seconds).
6. **True to the data.** Never a made-up number; a built-up film says what it
   is built from.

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

## Time-lapses and ride-alongs

`scripts/shorts/lapse.js` records the live positions for a while, then films them sped up: real movements, never made up.

```
node scripts/shorts/lapse.js --mode gb --minutes 120 --every 20     # every train and plane, 2 hours in 30 s
node scripts/shorts/lapse.js --mode pov --minutes 20                # ride along with the fastest express now
node scripts/shorts/lapse.js --mode pov --follow BAW15 --minutes 20 # ...or a given train or plane
node scripts/shorts/lapse.js --from shorts-output/<file>.ndjson     # film a recording again
```

- **gb**: trails behind every train and plane, a running clock, the counts, and a chart of trains running. The hook is chosen from what happened: "Watch Britain wake up" (best 04:30 to 08:30), "Watch Britain's railway go to sleep" (22:00 to 02:00), or the evening rush hour.
- **pov**: the camera rides with one train or plane, with its path drawn behind it and its speed, delay and miles so far. Train positions come in steps as trains pass signals, so the ride glides between them.
- The recording is saved one reading per line as it goes, so a run that stops can still be filmed with `--from`.
- A site deploy restarts the server, and the train count is low for 10 to 15 minutes afterwards. Don't record a time-lapse across a deploy: the dip looks like a real one.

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
