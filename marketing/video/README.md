# Marketing videos from the live site

Short social videos of UK Activity Radar, cut from real screen recordings of
https://activityradar.uk. No stock footage, no mock data: every frame is the
live site, and captions that quote figures are filled from the text the page
showed in that take.

Rendered files go to `marketing/video/out/` (git-ignored). Only the scripts
are committed.

## Requirements

- Node with `playwright` (the pre-installed Chromium is used; do not run
  `playwright install`).
- ffmpeg with libx264 and libfreetype (`/usr/bin/ffmpeg`, or set `FFMPEG_PATH`).
- Network access to `activityradar.uk` and `api.mapbox.com` (map tiles).

## Make a video

```bash
# 1. Record each scene in each shape (vertical 1080x1920, landscape 1920x1080)
node marketing/video/record.js trains vertical
node marketing/video/record.js planes vertical
node marketing/video/record.js planes-share vertical   # after planes
node marketing/video/record.js timetable vertical
node marketing/video/record.js route vertical          # ROUTE_FROM / ROUTE_TO to change route
node marketing/video/record.js roads vertical
# ...and the same with "landscape"

# 2. Cut the finished videos (or one: edit.js 03-timetable vertical)
node marketing/video/edit.js all
```

Each take writes `out/clips/<scene>-<shape>/clip.json`: its marks (named
moments) and facts (what the page said). Read the facts before posting.

Output per video and shape in `out/final/`: `<id>-<shape>.mp4` (H.264,
30 fps, no audio, under 100 MB and 2:20), a 3-second `.gif` and a `.png`
still.

## How it works

- `lib/recorder.js` drives Chromium at device resolution (phone 432x768 CSS
  px at 2.5x; laptop 1280x720 at 1.5x) and records Chrome's own screencast
  with exact frame times. It hooks the Leaflet map (to zoom smoothly) and
  reads, without changing, the live feed (to find a closure or flood). It
  hides only cosmetic things: the analytics prompt, and boxes that look
  broken in a headless browser.
- `lib/encode.js` turns the frames into a constant 30 fps clip.
- `scenes/*.js` script each recording: what to open, tap and scroll, with
  pauses. Scenes pick what to tap from the site's public API (a late
  passenger train, an airborne aircraft) and refuse, rather than fake, when
  nothing suitable is live: run them again later.
- `storyboard.js` says how each video is cut: segments, captions, credit line
  and end-card line. Captions can be functions of the take's facts.
- `lib/overlays.js` draws captions, the credit line, screenshot cards and the
  animated end card (from `app/static/brand/logo.svg`, Inter) with Chromium,
  as frames of CSS animations stepped one by one. `edit.js` puts it together
  with ffmpeg.

### Effects (storyboard keys)

- Captions build word by word: highlighted `*words*` get a green sweep, and the
  hook words slam in.
- `tr` on a segment names the ffmpeg `xfade` transition into it (default: a
  rotating set: smoothleft, circleopen, slideup, fadewhite, wipeleft). The end
  card arrives with `zoomin`.
- Camera: the opening shot starts punched in and pulls out; every shot then
  pushes in slowly. `punch` on a segment zooms in on the tap and back out. New
  takes log where the tap landed (`@tap` marks); for older takes give
  `punch: { x, y }` as fractions of the frame. `cam: [[t, zoom, x, y], ...]`
  sets the keyframes by hand.
- `pops`: a "screenshot" of part of the take (`from` a time, `crop` as
  `[x, y, w, h]` fractions) or a file in the clip folder (`file`) flies in with
  a shutter flash over dimmed footage, holds, and flies out.
- A green progress bar runs along the top.
- Any key (`segments`, `captions`, `pops`, ...) can be given per shape under
  `vertical:` or `landscape:`.

## Re-cut after 13 December 2026

The timetable video phrases figures as booked. After the change, the
tracker pages switch to "Does it deliver?" with before and after on-time and
cancellation figures. Re-record `timetable` (both shapes), then update the
`03-timetable` captions in `storyboard.js` to read the new figures from the
facts (for example "Since the change: X% on time"), and re-run `edit.js`.

## Rules for every take

- Real data only. Check each caption against the take's facts and frames.
- Future timetable figures are "booked" until they have happened.
- Keep the data credit visible where the data is shown, and check
  `app/static/data-licences.html` for any new source before using it.
- Never show personal data, keys, the Render dashboard or admin pages.
