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
   muted and decide in a second whether to swipe. The first three words are
   there at once; the rest land one by one within a second, the number with
   a pop.
2. **Ask, then answer.** A story's hook is a question ("This train is 53
   minutes late. Guess why.", "Guess how many buses are on the road in
   Leeds"). A bar under the logo fills up and counts down the seconds to the
   card that answers it, which lands with a ring and a ding. A time-lapse
   still says its best number first ("A plane lands at Gatwick every 2.3
   minutes").
3. **It loops.** The last half second fades into the first frame, so a
   rewatch has no seam. The quick cut ends on the answer, so the loop takes
   you straight back to the question.
4. **Short.** Each story comes in two cuts: **quick** (13 s, the one to post)
   and **long** (24.5 s, with the end card). 11 to 20 seconds gets the most
   views for a channel our size. Time-lapses stay about 34 seconds.
5. **One format, repeated with a new twist.** Live stories are a numbered
   series, "Britain right now, part N"; time-lapses are "like ants". When one
   does 3x the median views (see the score sheet), make the next five like it.
6. **Real sound, at YouTube's loudness.** A whoosh on the dive, a swish as
   each card lands, a clock tick each second of the countdown, a ding on the
   answer (CC0, in `scripts/shorts/sounds/`). Everything is brought to -14
   LUFS, the level YouTube plays at. No AI voice: YouTube's rules on
   inauthentic content single out text-to-speech narration.
7. **Smooth.** Time-lapses are 60 frames a second, with trails that are
   bright at the head and fade behind, glowing on the night map.
8. **True to the data.** Never a made-up number; a built-up film says what it
   is built from.

## Story Shorts (the ones that work)

A video about one thing happening right now: a question ("This train is 53
minutes late. Guess why."), a dive from the whole country down to it, and two
cards, one of which answers it. Each story is made twice: a 13-second quick
cut that ends on the answer, and a 24.5-second long cut with an end card
pointing at the live stream. **Post one cut of a story, not both**: they share
a part number. Start with the quick ones.

```
node scripts/shorts/story.js --story late        # the latest train National Rail explains
node scripts/shorts/story.js --story plane       # a military, rescue or rare aircraft
node scripts/shorts/story.js --story test        # a Network Rail test train
node scripts/shorts/story.js --story special     # a railtour or charter
node scripts/shorts/story.js --story race        # train against car, leaving now
node scripts/shorts/story.js --story all         # one of each that has a story now
node scripts/shorts/story.js --story all --stills   # a contact sheet each, to check first
node scripts/shorts/story.js --story late --cut quick   # just the 13-second cut (or --cut long)
node scripts/shorts/story.js --story late --hook tell   # say it outright instead of asking
```

Beside each video goes a `.txt` with its title ("This train is 53 minutes
late. Guess why. | Britain right now, part 12"), description and tags, ready
to paste. The part number is kept in `shorts-output/series.json`. Once the
channel is in the YouTube Partner Programme, add them to a Shorts series in
Studio too; the numbers carry on.

### Your own sounds

YouTube Audio Library files can't be shared, so they stay out of git. Put
them in `shorts-sounds/` (or set `SHORTS_SOUNDS` to a folder) and every new
story Short uses them:

| File | Plays |
|---|---|
| `train-horn.mp3` (or .wav, .ogg, .opus, .m4a, .flac) | as a train story's map lands on its train |
| `jet.mp3` | the same for a plane story |
| `music.mp3` | quietly under the whole Short, in place of the hum |

Audio Library tracks are cleared for Content ID; Freesound's CC0 sounds work
too.

A story is only made when there is one: a late train with no reason
published, or a Tube "delay" that is a data slip, is skipped. The words come
from `scripts/shorts/stories.js` (tested in `e2e/shorts-stories.spec.js`); the
look is `scripts/shorts/story.html`. Post them while they are true: the hook
says the time.

## Satellite Shorts (for the satellite stream)

```
node scripts/shorts/space.js --story iss        # the next Space Station pass to see from Britain: post it the evening before
node scripts/shorts/space.js --story starlink   # how many Starlinks are over the UK, then all of them
```

13 seconds each, from the real orbits in `prototypes/above-you/sats.csv` (for
the Space Station, use a list no more than a day or two old). Link the
satellite stream as the related video.

`--story umbrella` is China's radar satellite Taijing-6: its orbit is
`scripts/shorts/taijing.json` and `--at` is midnight before the passes shown.
CelesTrak has not yet said which of the two satellites launched together
(2026-286A and B) it is. They fly the same path two minutes apart, so times are
given to 5 minutes. Refresh the orbit if it is posted more than a few days later.

`--story drive` drives straight up at 70 mph past every satellite in
`prototypes/above-you/sats.csv` at its real height: space, the Space Station,
Starlink, the end of low Earth orbit (2,000 km) and the TV satellites. `--at` is
the date of the list. The times on the signs are worked out from it.

`--story dish` is how Starlink internet works, over Birmingham. The satellites
are real; which one a dish uses isn't public, so ours is a guess and the video
says so. Studies found the choice is made again every 15 seconds (arXiv
2601.13790): it *can* change then, so don't write that it always does.

`--story signal` is "What if Santa loses his internet?", for Christmas Eve: the
Starlinks above him from the North Pole to London (`--at` is that evening).
"Above" means higher than 25 degrees in the sky. Satellites over the equator are
below the horizon at the Pole, so ordinary satellite internet can't reach it.

## The Santa Short (for the days before Christmas)

```
node scripts/shorts/santa.js                    # "Which UK town does Santa visit last?", 30 seconds
```

`santa-route.json` is the shortest path found from Lerwick through every UK
place of 1,000 people or more (GeoNames, CC BY 4.0: credit it).

## The train race

```
node scripts/shorts/race.js                     # "Why are British trains so slow?", 26 seconds
```

China, Japan, Eurostar, Britain and Mallard (1938) race London to Edinburgh at
top speed. `race-line.json` is the line itself, traced from
`app/assets/rail_track_geometry.geojson`: keep its credit (CC BY-SA 4.0).

## Every new Short: the opening second

**First, from our own figures (YouTube Studio, 22 December 2026): ask the
question in big words on the first frame, over a clean map of the whole UK.**
How many stayed instead of swiping away:

| Opens with | Stayed |
|---|---|
| A question or "look up", clean map of the whole UK: Santa, slow trains, Starlinks, Space Station | 54% to 66% |
| Clean map, no question: unidentified aircraft, UK v Germany (opens on Germany) | 38% to 41% |
| Busy grey map full of dots, question or not: buses, airports, delays, military | 21% to 40% |

Fourteen Shorts, the newest only hours old: strong enough to follow, not proof.
It comes before the rules below, which are advice, not our figures. Where they
clash (rule 2: "one number, nothing else"), the question wins and the number
is the answer. Check again with the weekly score sheet.

From vidIQ's review of the first month-of-trains Short:

1. **Moving from the first frame.** Never a still map: start mid-zoom, and let
   the end of the film run into it so the loop has no stop.
2. **One number and what it is, nothing else.** The other lines slide in one at
   a time over the first second.
3. **Fill the screen.** The map or the thing being talked about runs nearly the
   full width by the end of the first second.

From its review of the unidentified aircraft Short (it liked the hook: keep 1 to 3):

4. **Let the big reveal sink in.** The payoff stays up about two and a half
   seconds, a line at a time, with a sound of its own on the comparison. Take
   the time from the middle, not from the length: still under 8 seconds.
5. **One bright thing.** When the map gets busy, everything but the thing to
   watch drops to about a third of its brightness, and that one gets bigger
   with a dark halo round it.

`e2e/shorts-countries.spec.js` and `e2e/shorts-ghost.spec.js` check these.

## A month of trains, country by country

What a month of train travel costs across Europe, and then in Britain: whole
countries light up, then one line.

```
node scripts/shorts/countries.js --out shorts-output              # 7 s: all of Germany against one line in Britain
node scripts/shorts/countries.js --out shorts-output --cut full   # 18 s: six countries, Britain last
node scripts/shorts/countries.js --out shorts-output --stills     # a contact sheet first
```

The prices are not live. Each is in `scripts/shorts/countries-prices.json` with
the ticket it is for and the day it was checked: check them again, and the
exchange rate, before making it again (Germany's changes each January).

## Unidentified aircraft

A blip with no name, height or speed that turns up in one place after another,
filmed from a recording made by `lapse.js`:

```
node scripts/shorts/ghost.js --from shorts-output/<file>.ndjson --out shorts-output   # 8 s, 60 fps
```

It stops if the recording has no such blip, or has two at once. Say in the
pinned comment what it most likely is: a real aircraft that does not share its
position, put at the rough middle of what the ground receiver that heard it
covers. The live TV shows these as a red "?" (`tv.unidentified`).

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

## The weekly score sheet

Which kinds of Short are working, from YouTube's own figures. In Studio:
Analytics > Advanced mode > Content: Shorts, the last 28 days, with Views,
Engaged views, Stayed to watch, Average percentage viewed and Subscribers.
Export as CSV, unzip, then:

```
node scripts/shorts/scores.js "~/Downloads/Table data.csv"
```

It matches each Short to what was made (`shorts-output/made.ndjson`: its
kind, cut and hook), then lists the winners at 3x the median views or more,
and compares each kind of story, quick against long, and question against
statement. It shows views, stayed to watch (about 70% is strong), % viewed and
subscribers per Short. A group of fewer than 3 is marked too few to tell. The
sheet is saved as `shorts-output/scores-YYYY-MM-DD.md`.

## Posting

**Every video is posted in one layout**, written by `scripts/shorts/post.js`.
Each film maker saves it as a .txt beside the video: copy it into Studio.

```
{the hook: one sentence, with the number}
{what you are looking at: one sentence}

🔴 Every train, plane and bus live, 24/7: https://activityradar.uk/live

• {two or three things they will learn}

{whose data and map it is}

{one line that sends them to the live stream}

#Shorts #{topic} #{topic}
```

- **Nothing after the live link** but the hashtags: no "Ever wondered…" or
  "Whether you are a fan of…" paragraph. If vidIQ or YouTube adds one, delete it.
- **The credit line stays.** The map and data licences ask for it.
- **Three hashtags**, all YouTube shows, with the subject in them.
- **Fill the tag field**: 400 to 500 characters, the most searched first, our
  own name ("activity radar uk") always. YouTube counts the commas, and
  quotation marks round any tag with a space.
- **Only tags the video is about.** Plane tags bring searches ("plane spotting",
  446,000 a month) but YouTube treats unrelated tags as misleading. Rail phrases
  have next to no searches, so a train Short's title matters more than its tags.
- **No "uk" on the plane tags**: only about 1 in 20 of those searches is British.

For a film made somewhere else (the satellite ones), put its words in a file:

```
node scripts/shorts/post.js words.json
# { "title", "hook", "seeing", "learn": [2 or 3], "subjects": ["space"], "topics": ["Starlink"], "tags": [], "data", "pinned" }
# subjects: planes, trains, buses, space, weather
```

Then:

- **YouTube Shorts:** upload in YouTube Studio. Link the live stream as the
  Short's related video, so viewers can tap through to it.
- **TikTok / Instagram Reels:** post from the app, or through vidIQ once the
  accounts are connected there (free; X posts cost vidIQ credits).

A title that asks or names the moment works best, e.g. "9 planes lining up to
land at Heathrow right now".
