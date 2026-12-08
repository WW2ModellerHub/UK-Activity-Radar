# Review notes: what each video shows, and what to check before posting

The finished files are in `marketing/video/out/final/`. They aren't in git: run `node
edit.js all` to rebuild them from the takes in `out/clips/`. Each video has:

- `NN-name-vertical.mp4`: 1080×1920, for Reels, Shorts and TikTok;
- `NN-name-landscape.mp4`: 1920×1080, for X and YouTube;
- `.gif`: a 3-second loop of each cut;
- `.png`: a still thumbnail of each cut.

Every cut is H.264, silent, 22–30 s long and under 17 MB. Each one opens with a hook
caption and ends on the logo, activityradar.uk and "Follow @ActivityRadarUK".

The footage is real screen recordings of activityradar.uk made on 7–8 December 2026, with no stock footage.
Captions that quote figures are filled in from the text the page showed in that same
take (each clip's `clip.json` holds those facts).

## Before posting anything

1. **Watch each cut in full.** Check every caption against what's on screen. The figures below
   are what each take recorded.
2. **Use the right cut for the platform.** Each has its own take with different trains and planes. The post
   text matches the vertical cuts, so mention the landscape example if you post that cut.
3. **Check timeliness.** Video 3 must go out before Sunday 13 December, and its figures
   are "booked". Video 4 names 8–11 December.
4. **Consider deploying the site fixes first** (listed below). Today's live site
   still has those bugs. None of them shows in these cuts, but viewers who
   visit the site will see them.
5. **Review the licence questions** at the end.

## 01 · Every train in Britain, live

- **What it shows:**
  - The national map of passenger trains, coloured by lateness.
  - A zoom into south London, then a tap on Southern 2J23 (10:31 London Bridge → East Croydon), 12 min late in the vertical cut. The landscape cut uses Southern 2F22, 10:20 London Victoria → London Bridge, 15 min late.
  - The detail panel: calling points, platforms and lateness.
  - A "Why it's late" screenshot of the panel's own explanation ("70 other trains nearby are late too…").
- **Check:** the train number, operator and minutes late in the captions against the panel.
- **Credit line:** "Contains Network Rail / National Rail data · Map © Mapbox © OpenStreetMap".

## 02 · What's that plane overhead?

- **What it shows:**
  - The aircraft layer across the UK (535 markers in view in the vertical cut, 600 in landscape).
  - A glide to one airliner, a tap, then its route, height and speed.
  - The public share page, with the share card flying in.
  - Vertical cut: easyJet EZY63EJ, A320 G-EZWI, Bristol (BRS) → Paris CDG at 29,000 ft. The route matched where it usually flies.
  - Landscape cut: Virgin Atlantic VIR130C, A330-300 G-VGEM, Tampa → Heathrow, descending through about 9,000 ft.
- **Check:**
  - The share card photos are Wikimedia Commons pictures credited on the card itself. Vertical: Captain Galaxy, CC BY 4.0. Landscape: Aero Icarus, CC BY-SA 2.0, marked "Example of the type, not this aircraft".
  - Planespotters photos are hidden in the recording.
- **Credit line:** "Aircraft: FlyItalyADSB (CC BY-SA 4.0) · adsb.lol (ODbL) · Map ©…".

## 03 · Timetable Change Tracker (13 December 2026)

- **What it shows:**
  - The national tracker page: **+209 weekday trains booked** (23,016 against 22,807 now).
  - Southeastern: **+119 a weekday**, booked.
  - Southeastern's last four weeks: 76.5% on time.
  - Route-by-route changes.
  - Thameslink: **21 new direct routes booked**.
- **Check:**
  - All future figures say "booked".
  - After 13 December, re-record (see README) so the captions describe what ran.
- **Credit line:** "Contains Network Rail / National Rail data".

## 04 · Is my route actually running?

- **What it shows:**
  - The Middlesbrough → Redcar Central route page.
  - The engineering works notice: replacement buses on Tue 8, Wed 9, Thu 10 and Fri 11 December.
  - Today's replacement bus times, hourly from 07:00, as a screenshot pop-in.
  - The journey planner: live options with platform, fares and lateness. The 11:40 TransPennine train was 2 to 3 min late.
- **Check:**
  - The page shows both replacement buses and live trains, because buses replace *some* trains. The caption says "Engineering works?" and doesn't claim the line is closed.
  - The dates on screen are this week's.
- **Credit line:** "Contains Network Rail / National Rail data · Map ©…".

## 05 · Roads, floods and closures

- **What it shows:**
  - Roadworks and closures nationally, then a zoom to lines drawn along the road.
  - A tap on a National Highways closure. Vertical: A2 eastbound hard shoulder, until Fri 18 Dec. Landscape: M62 eastbound J6–J7 hard shoulder.
  - A "When it clears" pop-in.
  - The flood layer with an Environment Agency flood marker.
- **Check:**
  - Roadside camera stills (TfL JamCams and others) are left out because their terms for video reuse are unclear. The vertical cut ends its road shot before one loads.
  - The site has no shaded flood areas, only markers. Don't describe the video as showing flood extents.
- **Credit line:** "Powered by National Highways · Incidents © TomTom · Environment Agency flood data · Map ©…".

## Licence questions to settle before posting

- **TomTom incidents (video 5).** Their terms for reuse in promotional social video are unclear. The safest fix is to re-record video 5 with TomTom incidents filtered out, showing National Highways only.
- **FlyItalyADSB, CC BY-SA 4.0 (video 2).** Share-alike may extend to a work that shows the data. Attribution is on screen, but check whether a marketing video counts as an adaptation.
- **Share card photos (video 2).** Both are credited in frame. The landscape photo is CC BY-SA 2.0, so the same share-alike question applies.
- **Mapbox and OpenStreetMap.** Attribution is on screen. Mapbox's terms permit static and video use with attribution.
- **Hidden throughout:** Planespotters photos, roadside camera stills and the analytics prompt.
- **No personal data appears:** no accounts, admin pages or the Render dashboard.

## Site bugs found while recording

These are fixed on branch `claude/cool-albattani-3d86tv` (commit 6d7ed03), with tests in
`tests/test_display_fixes.py`:

- **Flood alerts headlined as warnings.** A flood *alert* was headlined "Flood warning: Flooding is expected. Act now", because every flood had category "Flood warning". The level now follows the Environment Agency severity number.
- **Rare airliners labelled military.** A Cargolux 747 was labelled "Military / special-interest aircraft". Rare airliners no longer fall back to that label, and cargo and long-haul callsign codes were added.
- **Share page: airport code casing and negative heights.** It showed "Lhr → Edi" and a negative height (−550 ft). Codes now stay in capitals, and the share page, card and panel show "Near ground level" for heights below 100 ft.
- **"No trains in view" stuck on screen.** On phones, the message could stay up over visible trains after a slow first load. It's now re-checked when data arrives.

Not changed:

- **Raw "laneClosures" text.** Seen once on a National Highways closure; not reproducible in 30 live closures on 7 December. Worth watching.
- **Two routes in the plane panel.** Today's route and "where it usually flies" can differ. The panel already says "Today's route may be different", which is honest.
- **Route page vs replacement buses.** During engineering works the route page leads with "The next direct train leaves at 10:51" while the replacement bus timetable runs all day. Both are true for a partial replacement, but the headline could mention the buses.
