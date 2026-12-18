#!/usr/bin/env node
// Timetable time-lapse Shorts: every train booked to end at London's
// terminals over a morning, each gliding along its own track between the
// times in the published timetable, so the film is smooth with no jumps.
// It is the timetable, not live positions, and says so on screen.
//
//   node scripts/shorts/timetable.js --start 07:00 --end 09:00 --out out
//   node scripts/shorts/timetable.js --start 07:00 --end 09:00 --date 2026-12-19 --stills
//
// Options:
//   --start / --end HH:MM   the window counted (default 07:00 to 09:00)
//   --date YYYY-MM-DD       today (default), yesterday or tomorrow
//   --seconds N             length of the time-lapse (default 30), plus a 4 s end card
//   --dawn                  night into day: the map lightens with the real sky over
//                           London, in our own colours (try --start 06:15 --end 09:30
//                           in winter; the window is at most 3 h 15 with the lead-in)
//   --base URL / --out DIR / --stills   as story.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { km, film, railAlong } = require('./lapse.js');

const STEP = 10;            // seconds of timetable between samples
const LEAD = 45 * 60;       // fetch trains arriving this long after the end, to fill the map at the end
const LINGER = 60;          // seconds a train stays at its terminal after it arrives
const SPACING = 240;        // passing times nearer than this to a kept time are let go

const NAMES = {
  PAD: 'Paddington', MYB: 'Marylebone', EUS: 'Euston', STP: 'St Pancras', KGX: "King's Cross", LST: 'Liverpool Street',
  FST: 'Fenchurch Street', CST: 'Cannon Street', LBG: 'London Bridge', CHX: 'Charing Cross', WAT: 'Waterloo', VIC: 'Victoria', BFR: 'Blackfriars',
};

// ---- pure builders (tested in e2e/shorts-stories.spec.js) -----------------

// How far along a path (km) each timed point is: its nearest place on the
// path (on a segment, not just a corner: a simplified path can run straight
// for kilometres), at or after the one before, so a line that doubles back
// cannot reorder them.
function along(pathPts, points) {
  const cum = [0];
  for (let i = 1; i < pathPts.length; i += 1) cum.push(cum[i - 1] + km(pathPts[i - 1], pathPts[i]));
  let seg = 0, floor = 0;
  const out = points.map((p) => {
    let best = floor, bestSeg = seg, d = Infinity;
    for (let i = seg; i < pathPts.length - 1; i += 1) {
      const a = pathPts[i], b = pathPts[i + 1];
      // Project on the segment in a flat local frame (fine over a few km).
      const kx = Math.cos(a[0] * Math.PI / 180);
      const bx = (b[1] - a[1]) * kx, by = b[0] - a[0], px = (p[1] - a[1]) * kx, py = p[0] - a[0];
      const f = Math.max(0, Math.min(1, (px * bx + py * by) / ((bx * bx + by * by) || 1)));
      const q = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
      const dist = cum[i] + (cum[i + 1] - cum[i]) * f;
      const dd = km(q, p);
      if (dist >= floor && dd < d) { d = dd; best = dist; bestSeg = i; }
      if (dd > d + 5) break;          // well past the nearest: stop looking
    }
    if (pathPts.length === 1) best = 0;
    seg = bestSeg; floor = best;
    return best;
  });
  return { cum, at: out };
}

// The place a given distance along the path.
function pointAt(pathPts, cum, dist) {
  if (dist <= 0) return pathPts[0];
  const last = cum.length - 1;
  if (dist >= cum[last]) return pathPts[last];
  let lo = 0, hi = last;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (cum[mid] <= dist) lo = mid; else hi = mid; }
  const f = (dist - cum[lo]) / ((cum[hi] - cum[lo]) || 1);
  return [pathPts[lo][0] + (pathPts[hi][0] - pathPts[lo][0]) * f, pathPts[lo][1] + (pathPts[hi][1] - pathPts[lo][1]) * f];
}

// Distance along the track as a smooth curve through the timed points
// (monotone cubic): a train eases into a stop and away from it instead of
// changing speed in one frame, and never runs backwards or overshoots.
function easing(times, dists) {
  const h = [], dl = [];
  for (let k = 0; k < times.length - 1; k += 1) { h.push(times[k + 1] - times[k]); dl.push((dists[k + 1] - dists[k]) / h[k]); }
  const m = times.map((_, k) => {
    if (k === 0) return dl[0];
    if (k === times.length - 1) return 0;                 // drawing to a halt at the terminal
    const a = dl[k - 1], b = dl[k];
    if (a * b <= 0) return 0;
    const w1 = 2 * h[k] + h[k - 1], w2 = h[k] + 2 * h[k - 1];
    return (w1 + w2) / (w1 / a + w2 / b);
  });
  // Keep each piece monotone (Fritsch-Carlson).
  for (let k = 0; k < dl.length; k += 1) {
    if (dl[k] === 0) { m[k] = 0; m[k + 1] = 0; continue; }
    const a = m[k] / dl[k], b = m[k + 1] / dl[k], r = a * a + b * b;
    if (r > 9) { const t = 3 / Math.sqrt(r); m[k] = t * a * dl[k]; m[k + 1] = t * b * dl[k]; }
  }
  return (moment) => {
    if (moment <= times[0]) return dists[0];
    const n = times.length - 1;
    if (moment >= times[n]) return dists[n];
    let k = 0;
    while (k < n - 1 && times[k + 1] <= moment) k += 1;
    const s = (moment - times[k]) / h[k], s2 = s * s, s3 = s2 * s;
    return (2 * s3 - 3 * s2 + 1) * dists[k] + (s3 - 2 * s2 + s) * h[k] * m[k]
      + (-2 * s3 + 3 * s2) * dists[k + 1] + (s3 - s2) * h[k] * m[k + 1];
  };
}

// Where a train is at a moment (epoch seconds), or null when it is not on the
// map: before its first timed point, or a minute after it has arrived.
function trainAt(train, moment) {
  const pts = train.points;
  if (!pts.length || moment < pts[0][2] || moment > pts[pts.length - 1][2] + LINGER) return null;
  if (!train._along) {
    const route = train.path.length >= 2 ? train.path : pts.map((p) => [p[0], p[1]]);
    const { cum, at } = along(route, pts.map((p) => [p[0], p[1]]));
    // Timed by its stops (arrive and leave at one place), its first and last
    // points, and passing times at least SPACING apart. Passing times are
    // rounded to the half minute, so 3 km booked in 30 seconds would race at
    // 350 km/h and then crawl; over a few minutes the rounding hardly shows.
    const same = (i, j) => j >= 0 && j < pts.length && pts[i][0] === pts[j][0] && pts[i][1] === pts[j][1];
    const times = [], dists = [];
    const fixed = pts.map((p, i) => i === 0 || i === pts.length - 1 || same(i, i - 1) || same(i, i + 1));
    pts.forEach((p, i) => {
      if (!fixed[i]) {
        const next = pts.find((q, j) => j > i && fixed[j]);
        if (p[2] - times[times.length - 1] < SPACING || next[2] - p[2] < SPACING) return;
      }
      // One knot per moment: two points booked at the same time keep the later place.
      if (times.length && p[2] <= times[times.length - 1]) dists[dists.length - 1] = Math.max(dists[dists.length - 1], at[i]);
      else { times.push(p[2]); dists.push(at[i]); }
    });
    train._along = { route, cum, distAt: times.length > 1 ? easing(times, dists) : () => dists[0] };
  }
  const { route, cum, distAt } = train._along;
  return pointAt(route, cum, distAt(moment));
}

// The sun's height above the horizon (degrees) at a moment and place: the
// usual low-precision formulae, good to a fraction of a degree.
function sunAltitude(epochS, lat, lon) {
  const rad = Math.PI / 180, d = epochS / 86400 - 10957.5;            // days since J2000
  const g = (357.529 + 0.98560028 * d) * rad, q = 280.459 + 0.98564736 * d;
  const L = (q + 1.915 * Math.sin(g) + 0.020 * Math.sin(2 * g)) * rad, e = (23.439 - 0.00000036 * d) * rad;
  const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L)), dec = Math.asin(Math.sin(e) * Math.sin(L));
  const gmst = (18.697374558 + 24.06570982441908 * d) % 24;
  const ha = ((gmst * 15 + lon) * rad - ra);
  return Math.asin(Math.sin(lat * rad) * Math.sin(dec) + Math.cos(lat * rad) * Math.cos(dec) * Math.cos(ha)) / rad;
}

// How light the map is, 0 (night) to 1 (day): dark until nautical dawn (sun
// 12 degrees down), full day once it is 3 degrees up, easing between.
function daylight(altitude) {
  const x = Math.max(0, Math.min(1, (altitude + 12) / 15));
  return x * x * (3 - 2 * x);
}

// The sky in a word, for the card.
const sky = (alt) => (alt < -12 ? 'Night' : alt < -6 ? 'Twilight' : alt < -0.83 ? 'Dawn' : alt < 6 ? 'Sunrise' : 'Daylight');

// When the sun rises (epoch seconds) between two moments, or null.
function sunrise(fromS, toS, lat, lon) {
  for (let s = fromS; s < toS; s += 60) if (sunAltitude(s, lat, lon) < -0.833 && sunAltitude(s + 60, lat, lon) >= -0.833) return s + 60;
  return null;
}

const hhmm = (s) => new Date(s * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' });
const dayName = (s) => new Date(s * 1000).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/London' }).replace(',', '');

// A recording in the shape lapse.html films: samples every STEP seconds of
// the window, each train a track of places, the counts at each sample.
function recording(data, startS, endS, { dawn = false } = {}) {
  const trains = data.trains.filter((t) => t.points.length >= 2);
  const counted = trains.filter((t) => t.points[t.points.length - 1][2] <= endS);
  const times = [];
  for (let s = startS; s <= endS; s += STEP) times.push(s);
  const tracks = [];
  for (const train of trains) {
    let from = -1;
    const pts = [];
    times.forEach((moment, i) => {
      const p = trainAt(train, moment);
      if (!p) return;
      if (from < 0) from = i;
      if (i - from !== pts.length) return;          // on the map in one stretch only
      pts.push([+p[0].toFixed(5), +p[1].toFixed(5), null]);
    });
    if (pts.length > 1) tracks.push({ kind: 't', id: train.headcode, from, pts, colour: dawn ? '#54d7a5' : '#5eead4' });
  }
  const arrivals = counted.map((t) => ({ crs: t.to, at: t.points[t.points.length - 1][2], p: t.points[t.points.length - 1] }));
  const samples = times.map((moment, i) => {
    const counts = {};
    let arrived = 0;
    for (const a of arrivals) if (a.at <= moment) { arrived += 1; counts[a.crs] = (counts[a.crs] || 0) + 1; }
    const coming = tracks.filter((tr) => i >= tr.from && i < tr.from + tr.pts.length).length;
    const top = Object.entries(counts).sort((x, y) => y[1] - x[1])[0];
    const alt = sunAltitude(moment, 51.507, -0.128);
    return {
      t: moment * 1000, counts, trains: coming,
      ...(dawn ? { light: +daylight(alt).toFixed(3) } : {}),
      stats: [{ value: arrived.toLocaleString('en-GB'), label: 'arrived' },
        { value: coming.toLocaleString('en-GB'), label: 'on the map' },
        dawn ? { value: sky(alt), label: 'the sky' } : { value: top ? NAMES[top[0]] || top[0] : '–', label: 'busiest' }],
    };
  });
  const totals = {};
  for (const a of arrivals) totals[a.crs] = (totals[a.crs] || 0) + 1;
  const stations = Object.entries(data.stations).filter(([, s]) => s.lat != null);
  const labels = stations.sort((a, b) => (totals[b[0]] || 0) - (totals[a[0]] || 0)).slice(0, 4)
    .map(([crs, s], i) => ({ crs, name: NAMES[crs] || s.name, at: [s.lat, s.lon], hot: i === 0 }));
  const pulses = arrivals.map((a) => [a.p[0], a.p[1], Math.round((a.at - startS) / STEP)]);
  const total = counted.length;
  const busiest = labels[0] ? `${labels[0].name}: ${(totals[labels[0].crs] || 0).toLocaleString('en-GB')}` : '';
  return {
    mode: 'area',
    view: { center: [51.515, -0.13], zoom: 10.85, drift: 0.12 },
    tail: 18, fade: 6, labels, pulses, tracks, samples,
    speedup: Math.round((endS - startS) / 30),
    ...(dawn ? { theme: 'brand' } : {}),
    story: dawn ? dawnStory(startS, endS, total, busiest) : {
      name: 'timetable-london',
      brand: 'UK Activity Radar · TIMETABLE',
      hook: { tag: `${hhmm(startS)} TO ${hhmm(endS)} IN 30 SECONDS`, title: `**${total.toLocaleString('en-GB')} trains** pour into London by ${hhmm(endS).replace(/^0/, '')}` },
      hud: { kicker: 'Booked timetable, Network Rail', title: `${dayName(startS)} · ${hhmm(startS)}–${hhmm(endS)}` },
      end: { title: `${total.toLocaleString('en-GB')} trains`, sub: `booked into London's terminals, ${hhmm(startS)} to ${hhmm(endS)}. ${busiest}` },
    },
    total,
    totals,
  };
}

// Night into day: the same trains, the map lightening with the real sky.
function dawnStory(startS, endS, total, busiest) {
  const rise = sunrise(startS, endS, 51.507, -0.128);
  return {
    name: 'timetable-london-dawn',
    brand: 'UK Activity Radar',
    hook: { tag: `${hhmm(startS)} TO ${hhmm(endS)} IN 30 SECONDS`, title: `**${total.toLocaleString('en-GB')} trains** carry London from **night to day**` },
    hud: { kicker: 'Booked timetable, Network Rail', title: `${dayName(startS)} · ${rise ? `sunrise ${hhmm(rise)}` : `${hhmm(startS)}–${hhmm(endS)}`}` },
    end: { title: `${total.toLocaleString('en-GB')} trains`, sub: `into London's terminals between ${hhmm(startS)} and ${hhmm(endS)}, dark to daylight. ${busiest}` },
  };
}

module.exports = { sunAltitude, daylight, sunrise, sky, hhmm, dayName, along, pointAt, easing, trainAt, recording, NAMES };

// ---- fetching and filming -------------------------------------------------

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

async function main() {
  const { chromium, request } = require('@playwright/test');
  const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
  const OUT = path.resolve(option('out', 'shorts-output'));
  const START = option('start', '07:00'), END = option('end', '09:00'), DATE = option('date', '');
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  const DAWN = process.argv.includes('--dawn');
  fs.mkdirSync(OUT, { recursive: true });
  const api = await request.newContext({ baseURL: BASE, timeout: 60000 });
  const get = async (url) => {
    for (let tries = 0; ; tries += 1) {
      const r = await api.get(url).catch(() => null);
      if (r && r.ok()) return r.json();
      if (tries >= 3) throw new Error(`${url}: ${r ? r.status() : 'no answer'}`);
      await new Promise((ok) => setTimeout(ok, 5000));
    }
  };
  const [h, m] = END.split(':').map(Number);
  const fetchEnd = new Date(Date.UTC(2000, 0, 1, h, m) + LEAD * 1000).toISOString().slice(11, 16);
  const url = `/api/rail/timetable/arrivals?start=${START}&end=${fetchEnd}${DATE ? `&date=${DATE}` : ''}`;
  let data = null;
  for (let tries = 0; tries < 60; tries += 1) {
    data = await get(url);
    if (data.ready) break;
    console.log(data.note || 'waiting for the timetable');
    await new Promise((ok) => setTimeout(ok, 5000));
  }
  if (!data || !data.ready || data.error) throw new Error(`timetable not ready: ${JSON.stringify(data).slice(0, 200)}`);
  const startS = data.start, endS = data.start + (data.end - data.start) - LEAD;
  const rec = recording(data, startS, endS, { dawn: DAWN });
  console.log(`${rec.total} trains booked into London ${START} to ${END}; ${rec.tracks.length} on the map`);
  console.log(JSON.stringify(rec.totals));
  const [lat, lon] = rec.view.center;
  const rails = await railAlong(get, [[lat - 0.25, lon - 0.4], [lat + 0.25, lon + 0.4], [lat - 0.25, lon + 0.4], [lat + 0.25, lon - 0.4], [lat, lon]]);
  const config = await get('/api/map/config');
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.route(`${BASE}/__lapse`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'lapse.html')) }));
    await page.goto(`${BASE}/__lapse`);
    const { totals, ...sent } = rec;
    if (DAWN) sent.dayTiles = config.tile_url;   // the light map, faded in over the dark one
    await page.evaluate(([u, r, rl, s]) => window.setup(u, r, rl, s), [config.night_tile_url || config.tile_url, sent, rails, LAPSE]);
    console.log(`saved ${await film(page, rec.story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
