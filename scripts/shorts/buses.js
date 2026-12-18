#!/usr/bin/env node
// Buses-like-ants timetable Shorts: every bus booked through a city centre
// over an hour or two, each gliding along its own route line between the
// times in the published timetable, so the streets fill and empty like an
// ants' nest. It is the BODS timetable, not live positions, and says so.
//
//   node scripts/shorts/buses.js --city london --start 07:30 --end 08:30 --out out
//   node scripts/shorts/buses.js --city manchester --start 06:00 --end 09:00 --dawn
//
// Options:
//   --city NAME             london, birmingham, manchester, leeds, glasgow, bristol,
//                           newcastle, nottingham, leicester, edinburgh (default london)
//   --start / --end HH:MM   the window (default 07:30 to 08:30; at most 4 hours)
//   --date YYYY-MM-DD       default today; up to a week ahead
//   --dawn                  the map lightens with the real sky (as timetable.js)
//   --seconds N / --base URL / --out DIR / --stills   as timetable.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { film, lasting } = require('./lapse.js');
const { trainAt, sunAltitude, daylight, sunrise, sky, hhmm, dayName } = require('./timetable.js');

// The area read (south, west, north, east), sized to the tall frame, and the view.
const CITIES = {
  london: { name: 'London', box: [51.43, -0.25, 51.59, 0.0], center: [51.512, -0.125], zoom: 12.9 },
  birmingham: { name: 'Birmingham', box: [52.36, -2.03, 52.60, -1.74], center: [52.48, -1.89], zoom: 12.6 },
  manchester: { name: 'Manchester', box: [53.36, -2.39, 53.60, -2.10], center: [53.48, -2.24], zoom: 12.6 },
  leeds: { name: 'Leeds', box: [53.68, -1.69, 53.92, -1.40], center: [53.80, -1.55], zoom: 12.6 },
  glasgow: { name: 'Glasgow', box: [55.74, -4.40, 55.98, -4.11], center: [55.86, -4.25], zoom: 12.6 },
  edinburgh: { name: 'Edinburgh', box: [55.83, -3.34, 56.07, -3.05], center: [55.95, -3.19], zoom: 12.6 },
  bristol: { name: 'Bristol', box: [51.34, -2.74, 51.58, -2.45], center: [51.455, -2.59], zoom: 12.6 },
  newcastle: { name: 'Newcastle', box: [54.85, -1.76, 55.09, -1.47], center: [54.97, -1.61], zoom: 12.6 },
  nottingham: { name: 'Nottingham', box: [52.83, -1.30, 53.07, -1.01], center: [52.95, -1.15], zoom: 12.6 },
  leicester: { name: 'Leicester', box: [52.52, -1.28, 52.76, -0.99], center: [52.635, -1.13], zoom: 12.6 },
};
const STEP = 15;           // seconds of timetable between samples
const MINT = '#54d7a5';

// ---- pure builders (tested in e2e/shorts-timetable.spec.js) -----------------

// A recording in the shape lapse.html films, from the bus window's answer.
function busRecording(data, city, { dawn = false } = {}) {
  const startS = data.start, endS = data.end;
  const times = [];
  for (let s = startS; s <= endS; s += STEP) times.push(s);
  const tracks = [];
  // A journey can be in the timetable twice (two overlapping versions of a
  // route's timetable, both running today): the same route, from the same
  // stop at the same time, to the same stop at the same time. Counted once.
  const seen = new Set();
  const buses = data.buses.filter((bus) => {
    const a = bus.points[0], b = bus.points[bus.points.length - 1];
    const key = [bus.route, ...a, ...b].join('|');
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const routeCounts = {};
  for (const bus of buses) if (bus.route) routeCounts[bus.route] = (routeCounts[bus.route] || 0) + 1;
  buses.forEach((bus, n) => {
    const train = { points: bus.points, path: (data.shapes && data.shapes[bus.shape]) || [] };
    let from = -1;
    const pts = [];
    times.forEach((moment, i) => {
      const p = trainAt(train, moment);
      if (!p) return;
      if (from < 0) from = i;
      if (i - from !== pts.length) return;
      pts.push([+p[0].toFixed(5), +p[1].toFixed(5), null]);
    });
    if (pts.length > 1) tracks.push({ kind: 't', id: `${bus.route || 'bus'}-${n}`, route: bus.route, from, pts, colour: MINT });
  });
  let busiest = 0, busiestAt = startS;
  const samples = times.map((moment, i) => {
    const on = tracks.filter((tr) => i >= tr.from && i < tr.from + tr.pts.length);
    const routes = new Set(on.map((tr) => tr.route).filter(Boolean)).size;
    if (on.length > busiest) { busiest = on.length; busiestAt = moment; }
    const alt = sunAltitude(moment, city.center[0], city.center[1]);
    return {
      t: moment * 1000, buses: on.length,
      ...(dawn ? { light: +daylight(alt).toFixed(3) } : {}),
      stats: [{ value: on.length.toLocaleString('en-GB'), label: 'buses on the road' },
        { value: routes.toLocaleString('en-GB'), label: 'routes running' },
        dawn ? { value: sky(alt), label: 'the sky' } : { value: hhmm(busiestAt), label: 'busiest so far' }],
    };
  });
  const total = tracks.length;
  const topRoute = Object.entries(routeCounts).sort((a, b) => b[1] - a[1])[0];
  const rise = dawn ? sunrise(startS, endS, city.center[0], city.center[1]) : null;
  return {
    mode: 'area',
    theme: 'brand',
    view: { center: city.center, zoom: city.zoom, drift: 0.1 },
    tail: 8, fade: 4, dot: 4.5, tracks, samples,
    speedup: Math.round((endS - startS) / 30),
    story: {
      name: `buses-${city.name.toLowerCase()}${dawn ? '-dawn' : ''}`,
      brand: 'UK Activity Radar',
      hook: { tag: `${hhmm(startS)} TO ${hhmm(endS)} IN 30 SECONDS`, title: `**${total.toLocaleString('en-GB')} buses** through ${city.name} in ${lasting(endS - startS)}, like ants` },
      hud: { kicker: 'Booked bus timetable, BODS', title: `${dayName(startS)} · ${rise ? `sunrise ${hhmm(rise)}` : `${hhmm(startS)}–${hhmm(endS)}`}` },
      end: { title: `${total.toLocaleString('en-GB')} buses`, sub: `booked through ${city.name}, ${hhmm(startS)} to ${hhmm(endS)}. Up to ${busiest.toLocaleString('en-GB')} at once${topRoute ? `; route ${topRoute[0]} ran most, ${topRoute[1]} times` : ''}.` },
    },
    total, busiest,
  };
}

module.exports = { CITIES, busRecording };

// ---- fetching and filming -------------------------------------------------

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

async function main() {
  const { chromium, request } = require('@playwright/test');
  const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
  const OUT = path.resolve(option('out', 'shorts-output'));
  const city = CITIES[String(option('city', 'london')).toLowerCase()];
  if (!city) throw new Error(`no such city: try ${Object.keys(CITIES).join(', ')}`);
  const START = option('start', '07:30'), END = option('end', '08:30'), DATE = option('date', '');
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  const DAWN = process.argv.includes('--dawn');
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
  const url = `/api/bus/timetable/window?bbox=${city.box.join(',')}&start=${START}&end=${END}${DATE ? `&date=${DATE}` : ''}`;
  let data = null;
  // A big city's first answer can take ten minutes, on a cold disk.
  for (let tries = 0; tries < 240; tries += 1) {
    data = await get(url);
    if (data.ready) break;
    console.log(data.note || 'waiting for the timetable');
    await new Promise((ok) => setTimeout(ok, 5000));
  }
  if (!data || !data.ready || data.error) throw new Error(`bus timetable not ready: ${JSON.stringify(data).slice(0, 200)}`);
  const rec = busRecording(data, city, { dawn: DAWN });
  console.log(`${rec.total} buses booked through ${city.name} ${START} to ${END}; up to ${rec.busiest} at once`);
  const config = await get('/api/map/config');
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.route(`${BASE}/__lapse`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'lapse.html')) }));
    await page.goto(`${BASE}/__lapse`);
    const { total, busiest, ...sent } = rec;
    if (DAWN) sent.dayTiles = config.tile_url;
    await page.evaluate(([u, r, s]) => window.setup(u, r, [], s), [config.night_tile_url || config.tile_url, sent, LAPSE]);
    console.log(`saved ${await film(page, rec.story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
