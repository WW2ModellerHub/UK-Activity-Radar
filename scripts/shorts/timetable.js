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
//   --base URL / --out DIR / --stills   as story.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { km, film, railAlong } = require('./lapse.js');

const STEP = 10;            // seconds of timetable between samples
const LEAD = 45 * 60;       // fetch trains arriving this long after the end, to fill the map at the end
const LINGER = 60;          // seconds a train stays at its terminal after it arrives

const NAMES = {
  PAD: 'Paddington', MYB: 'Marylebone', EUS: 'Euston', STP: 'St Pancras', KGX: "King's Cross", LST: 'Liverpool Street',
  FST: 'Fenchurch Street', CST: 'Cannon Street', LBG: 'London Bridge', CHX: 'Charing Cross', WAT: 'Waterloo', VIC: 'Victoria', BFR: 'Blackfriars',
};

// ---- pure builders (tested in e2e/shorts-stories.spec.js) -----------------

// How far along a path (km) each timed point is: the nearest place on the
// path at or after the one before, so a line that doubles back cannot reorder them.
function along(pathPts, points) {
  const cum = [0];
  for (let i = 1; i < pathPts.length; i += 1) cum.push(cum[i - 1] + km(pathPts[i - 1], pathPts[i]));
  let from = 0;
  const out = points.map((p) => {
    let best = from, d = Infinity;
    for (let i = from; i < pathPts.length; i += 1) {
      const dd = km(pathPts[i], p);
      if (dd < d) { d = dd; best = i; }
      if (dd > d + 5) break;          // well past the nearest: stop looking
    }
    from = best;
    return cum[best];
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

// Where a train is at a moment (epoch seconds), or null when it is not on the
// map: before its first timed point, or a minute after it has arrived.
function trainAt(train, moment) {
  const pts = train.points;
  if (!pts.length || moment < pts[0][2] || moment > pts[pts.length - 1][2] + LINGER) return null;
  if (!train._along) {
    const route = train.path.length >= 2 ? train.path : pts.map((p) => [p[0], p[1]]);
    const { cum, at } = along(route, pts.map((p) => [p[0], p[1]]));
    train._along = { route, cum, at };
  }
  const { route, cum, at } = train._along;
  let k = 0;
  while (k < pts.length - 2 && pts[k + 1][2] <= moment) k += 1;
  const a = pts[k], b = pts[Math.min(k + 1, pts.length - 1)];
  const f = b[2] > a[2] ? Math.max(0, Math.min(1, (moment - a[2]) / (b[2] - a[2]))) : 1;
  return pointAt(route, cum, at[k] + (at[Math.min(k + 1, pts.length - 1)] - at[k]) * f);
}

const hhmm = (s) => new Date(s * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' });
const dayName = (s) => new Date(s * 1000).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/London' }).replace(',', '');

// A recording in the shape lapse.html films: samples every STEP seconds of
// the window, each train a track of places, the counts at each sample.
function recording(data, startS, endS) {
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
    if (pts.length > 1) tracks.push({ kind: 't', id: train.headcode, from, pts, colour: '#5eead4' });
  }
  const arrivals = counted.map((t) => ({ crs: t.to, at: t.points[t.points.length - 1][2], p: t.points[t.points.length - 1] }));
  const samples = times.map((moment, i) => {
    const counts = {};
    let arrived = 0;
    for (const a of arrivals) if (a.at <= moment) { arrived += 1; counts[a.crs] = (counts[a.crs] || 0) + 1; }
    const coming = tracks.filter((tr) => i >= tr.from && i < tr.from + tr.pts.length).length;
    const top = Object.entries(counts).sort((x, y) => y[1] - x[1])[0];
    return {
      t: moment * 1000, counts, trains: coming,
      stats: [{ value: arrived.toLocaleString('en-GB'), label: 'arrived' },
        { value: coming.toLocaleString('en-GB'), label: 'on the map' },
        { value: top ? NAMES[top[0]] || top[0] : '–', label: 'busiest' }],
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
    tail: 18, labels, pulses, tracks, samples,
    speedup: Math.round((endS - startS) / 30),
    story: {
      name: 'timetable-london',
      brand: 'UK Activity Radar · TIMETABLE',
      hook: { tag: `${hhmm(startS)} TO ${hhmm(endS)} IN 30 SECONDS`, title: `How many trains end in **London** by ${hhmm(endS).replace(/^0/, '')}?` },
      hud: { kicker: 'Booked timetable, Network Rail', title: `${dayName(startS)} · ${hhmm(startS)}–${hhmm(endS)}` },
      end: { title: `${total.toLocaleString('en-GB')} trains`, sub: `booked into London's terminals, ${hhmm(startS)} to ${hhmm(endS)}. ${busiest}` },
    },
    total,
    totals,
  };
}

module.exports = { along, pointAt, trainAt, recording, NAMES };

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
  const rec = recording(data, startS, endS);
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
    await page.evaluate(([u, r, rl, s]) => window.setup(u, r, rl, s), [config.night_tile_url || config.tile_url, sent, rails, LAPSE]);
    console.log(`saved ${await film(page, rec.story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
