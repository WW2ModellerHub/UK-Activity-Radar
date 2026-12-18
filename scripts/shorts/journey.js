#!/usr/bin/env node
// "Britain's longest train journey": the longest passenger journey booked in
// the day's published timetable, start to finish in 30 seconds. The train
// glides along its own track between its booked times (smooth, like the
// London timetable film), the rest of its route waits faint ahead, and each
// station it calls at is named as it gets there. Which train, how far and
// how long all come from the timetable on the day: nothing is assumed.
//
//   node scripts/shorts/journey.js --out out
//   node scripts/shorts/journey.js --date 2026-12-19 --stills
//
// Options:
//   --date YYYY-MM-DD   today (default), yesterday or tomorrow
//   --seconds N / --base URL / --out DIR / --stills   as timetable.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { km, film } = require('./lapse.js');
const { trainAt, hhmm, dayName } = require('./timetable.js');

const STEP = 60;          // seconds of timetable between samples
const MINT = '#54d7a5';
const OPERATORS = {
  XC: 'CrossCountry', GR: 'LNER', SR: 'ScotRail', CS: 'Caledonian Sleeper', GW: 'GWR', VT: 'Avanti West Coast', TP: 'TransPennine Express',
  NT: 'Northern', EM: 'East Midlands Railway', LM: 'West Midlands Trains', AW: 'Transport for Wales', SW: 'South Western Railway',
  HT: 'Hull Trains', GC: 'Grand Central', LD: 'Lumo', CH: 'Chiltern Railways', SE: 'Southeastern', SN: 'Southern', TL: 'Thameslink',
  GN: 'Great Northern', LE: 'Greater Anglia', XR: 'Elizabeth line', HX: 'Heathrow Express', GX: 'Gatwick Express', CC: 'c2c', IL: 'Island Line',
};

// "BIRMINGHAM NEW STREET" to "Birmingham New Street", "ST. ERTH" to "St Erth".
const nice = (name) => String(name || '').toLowerCase().replace(/\./g, '').replace(/(^|[\s(-])([a-z])/g, (m, a, b) => a + b.toUpperCase())
  .replace(/\bAnd\b/g, 'and').replace(/\bOf\b/g, 'of').replace(/\bOn\b/g, 'on');
const span = (s) => { const m = Math.round(s / 60), h = Math.floor(m / 60); return h ? `${h}h ${String(m % 60).padStart(2, '0')}m` : `${m}m`; };

// How far along its path the train is at each sample, for the miles so far.
function travelled(pts) {
  const out = [0];
  for (let i = 1; i < pts.length; i += 1) out.push(out[i - 1] + km(pts[i - 1], pts[i]));
  return out;
}

// The film's recording: the train's place every STEP seconds from its first
// booked moment to a minute after it arrives, with what to say at each.
function journeyRecording(data) {
  const train = data.train;
  if (!train || train.points.length < 2) throw new Error('no journey in the timetable');
  const startS = train.points[0][2], endS = train.points[train.points.length - 1][2];
  const times = [];
  for (let s = startS; s < endS + 60; s += STEP) times.push(s);
  times.push(endS + 60);
  const at = times.map((s) => trainAt(train, s) || train.points[train.points.length - 1].slice(0, 2));
  const dist = travelled(at);
  const total = dist[dist.length - 1];
  // Booked track miles when the route is known; the film's own path otherwise.
  const miles = (train.km || total) / 1.609;
  const calls = train.calls || [];
  const samples = times.map((s, i) => {
    // The station it is at or has just left (named for six minutes after).
    const last = [...calls].reverse().find((c) => c[3] <= s);
    const near = last && s - last[3] <= 6 * 60 && km([last[0], last[1]], at[i]) < 8;
    const made = calls.filter((c) => c[3] <= s).length;
    return {
      t: s * 1000, me: [+at[i][0].toFixed(5), +at[i][1].toFixed(5)], tag: near ? nice(last[2]) : '',
      stats: [{ value: Math.round(miles * dist[i] / (total || 1)).toLocaleString('en-GB'), label: 'miles so far' },
        { value: span(Math.min(s, endS) - startS), label: 'on board' },
        { value: `${Math.max(0, made - 1)} of ${Math.max(0, calls.length - 1)}`, label: 'stops' }],
    };
  });
  // The view: the whole route, in the tall frame between the clock and the card.
  const lats = train.path.map((p) => p[0]), lons = train.path.map((p) => p[1]);
  const north = Math.max(...lats), south = Math.min(...lats), east = Math.max(...lons), west = Math.min(...lons);
  const tall = (north - south) * 111.2, wide = (east - west) * 111.2 * Math.cos((north + south) / 2 * Math.PI / 180);
  const metresPerPx = 1000 * Math.max(tall / 1100, wide / 900);       // the route in about 900 x 1100 px
  const zoom = Math.log2(156543 * Math.cos((north + south) / 2 * Math.PI / 180) / metresPerPx);
  const from = nice(calls[0] ? calls[0][2] : train.from), to = nice(calls.length ? calls[calls.length - 1][2] : train.to);
  const operator = OPERATORS[train.operator] || train.operator || '';
  const hours = span(endS - startS);
  return {
    mode: 'pov', theme: 'brand', followColour: MINT,
    follow: { kind: 't', id: train.headcode, label: train.headcode, zoom },
    view: { center: [(north + south) / 2 - (north - south) * 0.04, (east + west) / 2], zoom, drift: 0.05 },
    route: train.path, tracks: [], samples,
    pulses: calls.map((c) => [c[0], c[1], Math.max(0, Math.round((c[3] - startS) / STEP))]),
    speedup: Math.round((endS - startS) / 30),
    story: {
      name: `journey-${train.headcode.toLowerCase()}`,
      brand: 'UK Activity Radar',
      hook: { tag: `${hours.replace('h ', ' HOURS ').replace('m', ' MIN')} IN 30 SECONDS`, title: `**${Math.round(miles).toLocaleString('en-GB')} miles** on one train: Britain's longest journey` },
      hud: { kicker: `${operator ? `${operator} · ` : ''}booked timetable, Network Rail`, title: `${from} → ${to}` },
      end: { title: `${Math.round(miles).toLocaleString('en-GB')} miles`, sub: `${from} to ${to} in ${hours}, calling at ${Math.max(0, calls.length - 2)} stations on the way: the longest journey in the timetable on ${dayName(startS)}.` },
    },
    miles, hours, from, to, operator, calls: calls.length,
  };
}

module.exports = { journeyRecording, nice, span };

// ---- fetching and filming -------------------------------------------------

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

async function main() {
  const { chromium, request } = require('@playwright/test');
  const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
  const OUT = path.resolve(option('out', 'shorts-output'));
  const DATE = option('date', '');
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  fs.mkdirSync(OUT, { recursive: true });
  const api = await request.newContext({ baseURL: BASE, timeout: 120000 });
  const get = async (url) => {
    for (let tries = 0; ; tries += 1) {
      const r = await api.get(url).catch(() => null);
      if (r && r.ok()) return r.json();
      if (tries >= 3) throw new Error(`${url}: ${r ? r.status() : 'no answer'}`);
      await new Promise((ok) => setTimeout(ok, 5000));
    }
  };
  let data = null;
  for (let tries = 0; tries < 120; tries += 1) {
    data = await get(`/api/rail/timetable/longest${DATE ? `?date=${DATE}` : ''}`);
    if (data.ready) break;
    console.log(data.note || 'waiting for the timetable');
    await new Promise((ok) => setTimeout(ok, 5000));
  }
  if (!data || !data.ready || data.error) throw new Error(`timetable not ready: ${JSON.stringify(data).slice(0, 200)}`);
  for (const j of data.journeys) console.log(`${j.headcode} ${j.operator} ${j.from} to ${j.to}: ${Math.round(j.km / 1.609)} miles, ${hhmm(j.depart)}–${hhmm(j.arrive)}`);
  const rec = journeyRecording(data);
  console.log(`filming ${rec.from} to ${rec.to}: ${Math.round(rec.miles)} miles, ${rec.hours}, ${rec.calls} calls`);
  const rails = (await get('/api/rail/lines/national')).lines.map((l) => l.points);
  const config = await get('/api/map/config');
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.route(`${BASE}/__lapse`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'lapse.html')) }));
    await page.goto(`${BASE}/__lapse`);
    const { miles, hours, from, to, operator, calls, ...sent } = rec;
    await page.evaluate(([u, r, rl, s]) => window.setup(u, r, rl, s), [config.night_tile_url || config.tile_url, sent, rails, LAPSE]);
    console.log(`saved ${await film(page, rec.story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
