#!/usr/bin/env node
// A simulated hour at Heathrow: made up, but built from how the airport works.
// Arrivals come in from the four holding stacks (Bovingdon, Lambourne, Biggin
// Hill, Ockham), some fly a lap or two of the hold, then are turned onto the
// final approach and land on 27R about every 95 seconds; departures roll down
// 27L and turn off north, west, south-west or south-east; a few airliners pass
// high over. Every path is drawn as smooth curves at believable speeds, so
// nothing lurches the way the real feed's reports do. The film says it is
// simulated.
//
//   node scripts/shorts/approach.js --out out --seed 7
//
// Options:
//   --seed N        a different hour each number (default 1)
//   --start HH:MM   the clock shown (default 16:00)
//   --seconds N / --base URL / --out DIR / --stills   as lapse.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { film } = require('./lapse.js');

// Kilometres east and north of the airport, and back.
const HOME = [51.4700, -0.4543], KM_LAT = 111.2, KM_LON = 111.2 * Math.cos(HOME[0] * Math.PI / 180);
const toLatLon = ([x, y]) => [HOME[0] + y / KM_LAT, HOME[1] + x / KM_LON];

// The runways in use (westerly): land on 27R, the northern one, take off from
// 27L. Touchdown is just past the threshold.
const LAND = { y: 0.83, threshold: 1.44, touchdown: 1.0 };
const DEPART = { y: -0.58, start: 1.40 };
const STACKS = {
  BNN: { at: [-6.6, 28.5], from: [-110, 120], side: 'north' },
  LAM: { at: [42.0, 19.6], from: [130, 110], side: 'east' },
  BIG: { at: [33.7, -15.5], from: [120, -110], side: 'east' },
  OCK: { at: [0.5, -18.3], from: [-90, -120], side: 'south' },
};
const STEP_MS = 4000;
const KN = 1.852 / 3600000;    // knots to km a millisecond

// A small seeded random, so --seed 7 is always the same hour.
function random(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
const len = (v) => Math.hypot(v[0], v[1]);
const unit = (v) => { const l = len(v) || 1; return [v[0] / l, v[1] / l]; };

// Waypoints joined by straight legs and rounded turns (radius r km), as a
// line of points about 50 m apart, with the distance along it.
function bend(wps, r = 3) {
  const out = [wps[0]];
  for (let i = 1; i < wps.length - 1; i += 1) {
    const a = wps[i - 1], b = wps[i], c = wps[i + 1];
    const u1 = unit(sub(b, a)), u2 = unit(sub(c, b));
    const turn = Math.acos(Math.max(-1, Math.min(1, u1[0] * u2[0] + u1[1] * u2[1])));
    if (turn < 0.01) { out.push(b); continue; }
    const d = Math.min(r * Math.tan(turn / 2), 0.45 * len(sub(b, a)), 0.45 * len(sub(c, b)));
    // A true circle's arc, so the plane turns at an even rate all the way round.
    const t1 = [b[0] - u1[0] * d, b[1] - u1[1] * d], radius = d / Math.tan(turn / 2);
    const side = u1[0] * u2[1] - u1[1] * u2[0] > 0 ? 1 : -1;            // left turn: +1
    const normal = [-u1[1] * side, u1[0] * side], centre = [t1[0] + normal[0] * radius, t1[1] + normal[1] * radius];
    const a0 = Math.atan2(t1[1] - centre[1], t1[0] - centre[0]), steps = Math.max(4, Math.ceil(turn / 0.05));
    for (let k = 0; k <= steps; k += 1) {
      const a = a0 + side * turn * k / steps;
      out.push([centre[0] + Math.cos(a) * radius, centre[1] + Math.sin(a) * radius]);
    }
  }
  out.push(wps[wps.length - 1]);
  const pts = [out[0]], dist = [0];
  for (let i = 1; i < out.length; i += 1) {
    const a = out[i - 1], b = out[i], l = len(sub(b, a));
    const n = Math.max(1, Math.ceil(l / 0.05));
    for (let k = 1; k <= n; k += 1) {
      const p = [a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n];
      dist.push(dist[dist.length - 1] + len(sub(p, pts[pts.length - 1]))); pts.push(p);
    }
  }
  return { pts, dist, total: dist[dist.length - 1] };
}

// The time at every point along a path, flying at speed(distance) knots and
// passing the point `anchorKm` along at `anchorT`.
function timed(route, speed, anchorKm, anchorT) {
  const t = [0];
  for (let i = 1; i < route.pts.length; i += 1) {
    const ds = route.dist[i] - route.dist[i - 1];
    t.push(t[i - 1] + ds / (Math.max(5, (speed(route.dist[i - 1]) + speed(route.dist[i])) / 2) * KN));
  }
  let j = 0;
  while (j < route.dist.length - 1 && route.dist[j] < anchorKm) j += 1;
  const shift = anchorT - t[j];
  return { ...route, t: t.map((x) => x + shift) };
}

// Where it is, and which way it faces, at time t (null when not flying then).
function where(flight, t) {
  const { t: times, pts } = flight;
  if (t < times[0] || t > times[times.length - 1]) return null;
  let lo = 0, hi = times.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (times[m] <= t) lo = m; else hi = m; }
  const f = (t - times[lo]) / (times[hi] - times[lo] || 1);
  const p = [pts[lo][0] + (pts[hi][0] - pts[lo][0]) * f, pts[lo][1] + (pts[hi][1] - pts[lo][1]) * f];
  const a = pts[Math.max(0, lo - 4)], b = pts[Math.min(pts.length - 1, hi + 4)];
  const heading = (Math.atan2(b[0] - a[0], b[1] - a[1]) * 180 / Math.PI + 360) % 360;
  return { p, heading };
}

const AIRLINES = ['BAW', 'BAW', 'BAW', 'VIR', 'AAL', 'UAL', 'DAL', 'UAE', 'QTR', 'DLH', 'AFR', 'KLM', 'IBE', 'EIN', 'SAS', 'AIC', 'SIA', 'CPA', 'ACA', 'SWR'];
const lerp = (a, b, f) => a + (b - a) * Math.max(0, Math.min(1, f));

// An arrival from a stack, landing at `land` (ms).
function arrival(rnd, stackName, land, n) {
  const stack = STACKS[stackName];
  const jitter = (k) => (rnd() - 0.5) * 2 * k;
  const S = stack.at, intercept = 18 + rnd() * 10;
  const wps = [[stack.from[0] + jitter(15), stack.from[1] + jitter(15)], [S[0] + jitter(1), S[1] + jitter(1)]];
  // The hold: a racetrack with legs of about a minute and a half, turning left.
  const laps = rnd() < 0.45 ? 0 : rnd() < 0.7 ? 1 : 2;
  const inbound = unit(sub(S, wps[0])), left = [-inbound[1], inbound[0]];
  const at = (along, side) => [S[0] + inbound[0] * along + left[0] * side, S[1] + inbound[1] * along + left[1] * side];
  for (let k = 0; k < laps; k += 1) wps.push(at(12, 0), at(12, 8), at(-1, 8), at(-1, 0), at(4, 0));
  // Then turned onto the final approach, from downwind or straight onto base.
  const base = intercept + 7;
  if (stack.side === 'north') wps.push([4 + jitter(2), 13 + jitter(2)], [base - 3, 12 + jitter(1.5)], [base, 5]);
  else if (stack.side === 'south') wps.push([8 + jitter(2), -11 + jitter(2)], [base - 3, -10 + jitter(1.5)], [base, -3.5]);
  else wps.push([base + 4 + jitter(2), S[1] > 0 ? 9 + jitter(2) : -7 + jitter(2)]);
  // Down, braking, and off the runway at a turn-off about a kilometre along.
  wps.push([intercept, LAND.y], [LAND.threshold, LAND.y], [-0.1, LAND.y], [-0.5, LAND.y - 0.45]);
  const route = bend(wps, 3);
  // Where it lands, and how far it flies before.
  let touchdown = 0;
  for (let i = route.pts.length - 1; i >= 0; i -= 1) if (route.pts[i][0] >= LAND.touchdown && Math.abs(route.pts[i][1] - LAND.y) < 0.01) { touchdown = route.dist[i]; break; }
  const speed = (s) => {
    const togo = touchdown - s;
    if (togo < 0) return Math.max(30, 138 - (-togo) * 105);      // braking on the runway, to taxiing speed
    return togo > 45 ? 255 : togo > 25 ? lerp(210, 255, (togo - 25) / 20) : togo > 12 ? lerp(170, 210, (togo - 12) / 13) : togo > 4 ? lerp(145, 170, (togo - 4) / 8) : lerp(138, 145, togo / 4);
  };
  const flight = timed(route, speed, touchdown, land);
  return { ...flight, id: `${AIRLINES[Math.floor(rnd() * AIRLINES.length)]}${10 + Math.floor(rnd() * 980)}`, kind: 'land', landAt: land,
    landPoint: [LAND.touchdown, LAND.y], n };
}

// A departure from 27L, rolling at `roll` (ms), off one of four ways out.
const OUTS = {
  north: [[-9, -0.4], [-14, 6], [-11, 26], [8, 60], [40, 130]],
  west: [[-12, -0.8], [-22, -2.5], [-60, 2], [-140, 6]],
  southwest: [[-10, -2], [-13, -10], [-16, -28], [-35, -80], [-65, -150]],
  southeast: [[-9, -2.5], [-9, -14], [2, -24], [30, -40], [80, -75], [150, -115]],
};
function departure(rnd, way, roll, n) {
  const jitter = (k) => (rnd() - 0.5) * 2 * k;
  const wps = [[DEPART.start, DEPART.y], [-3, DEPART.y], ...OUTS[way].map(([x, y], k) => (k ? [x + jitter(2), y + jitter(2)] : [x, y]))];
  const route = bend(wps, 3.5);
  const speed = (s) => {
    if (s < 1.7) return Math.max(15, Math.sqrt(2 * 2.1 * s * 1000) / 0.5144);       // the take-off roll, 2.1 m/s/s
    return s < 30 ? lerp(160, 250, (s - 1.7) / 28) : lerp(250, 300, (s - 30) / 30);
  };
  return { ...timed(route, speed, 0, roll), id: `${AIRLINES[Math.floor(rnd() * AIRLINES.length)]}${10 + Math.floor(rnd() * 980)}`, kind: 'depart', liftAt: null, n };
}

// Airliners passing high over, on their way elsewhere.
function overflight(rnd, at) {
  const a = rnd() * Math.PI * 2, b = a + Math.PI + (rnd() - 0.5) * 1.2;
  const r = 150, mid = [(rnd() - 0.4) * 60, (rnd() - 0.5) * 80];
  const route = bend([[mid[0] + Math.cos(a) * r, mid[1] + Math.sin(a) * r], mid, [mid[0] + Math.cos(b) * r, mid[1] + Math.sin(b) * r]], 25);
  const knots = 430 + rnd() * 60;
  return { ...timed(route, () => knots, route.total / 2, at), id: `OVR${Math.floor(rnd() * 1000)}`, kind: 'over' };
}

// The hour: arrivals about every 95 seconds, departures about every 90, and
// what was already in the air when it starts.
function simulate({ seed = 1, start = Date.parse('2026-12-18T16:00:00Z'), minutes = 60 } = {}) {
  const rnd = random(seed), end = start + minutes * 60000, all = [];
  const stackNames = ['BNN', 'LAM', 'LAM', 'BIG', 'BIG', 'OCK'];
  let n = 0;
  for (let t = start - 40 * 60000 + rnd() * 60000; t < end + 30 * 60000; t += 78000 + rnd() * 37000) {
    all.push(arrival(rnd, stackNames[Math.floor(rnd() * stackNames.length)], t, n += 1));
  }
  const ways = ['north', 'north', 'west', 'southwest', 'southeast', 'southeast'];
  for (let t = start - 25 * 60000 + rnd() * 60000; t < end; t += 72000 + rnd() * 38000) {
    all.push(departure(rnd, ways[Math.floor(rnd() * ways.length)], t, n += 1));
  }
  for (let t = start - 15 * 60000; t < end + 15 * 60000; t += 200000 + rnd() * 200000) all.push(overflight(rnd, t));
  return { flights: all, start, end };
}

// The film's recording: each plane on its own track, every 4 seconds.
function approachRecording(sim, { seed = 1 } = {}) {
  const { flights, start, end } = sim;
  const times = [];
  for (let t = start; t <= end; t += STEP_MS) times.push(t);
  const n = times.length, tracks = [];
  for (const f of flights) {
    const pts = [];
    let from = null;
    times.forEach((t, i) => {
      const w = where(f, t);
      if (!w) return;
      if (from === null) from = i;
      if (i - from !== pts.length) return;        // one stretch only
      const [lat, lon] = toLatLon(w.p);
      pts.push([+lat.toFixed(5), +lon.toFixed(5), Math.round(w.heading), '']);
    });
    if (pts.length > 1) tracks.push({ kind: 'a', id: f.id, from, pts, colour: f.kind === 'land' ? '#54d7a5' : f.kind === 'depart' ? '#ffffff' : '#8a97a8', what: f.kind });
  }
  // Landings in the hour, take-offs (wheels up), and planes in the air.
  const landings = flights.filter((f) => f.kind === 'land' && f.landAt >= start && f.landAt <= end);
  const liftOff = (f) => { const i = f.dist.findIndex((d) => d >= 1.7); return f.t[i]; };
  const takeoffs = flights.filter((f) => f.kind === 'depart' && liftOff(f) >= start && liftOff(f) <= end);
  const samples = times.map((t) => {
    const flying = flights.filter((f) => {
      if (f.kind === 'land' && t >= f.landAt) return false;
      if (f.kind === 'depart' && t < liftOff(f)) return false;
      return !!where(f, t);
    }).length;
    return { t, planes: flying, stats: [
      { value: String(landings.filter((f) => f.landAt <= t).length), label: 'landed' },
      { value: String(takeoffs.filter((f) => liftOff(f) <= t).length), label: 'took off' },
      { value: String(flying), label: 'in the sky' }] };
  });
  const index = (t) => Math.round((t - start) / STEP_MS);
  const hhmm = (ms) => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' });
  const every = Math.round((end - start) / 1000 / landings.length);
  return {
    mode: 'area', theme: 'brand', view: { center: [51.49, -0.36], zoom: 9.9, drift: 0.12 },
    tailA: 80, fade: 8, tracks, samples,
    pulses: landings.map((f) => { const [lat, lon] = toLatLon(f.landPoint); return [lat, lon, index(f.landAt)]; }),
    speedup: Math.round((end - start) / 1000 / 30),
    story: {
      name: `approach-heathrow-simulated-${seed}`,
      brand: 'UK Activity Radar',
      hook: { tag: '1 HOUR IN 30 SECONDS', title: 'A busy hour at **Heathrow**, like ants' },
      hud: { kicker: "Simulated from Heathrow's real routes", title: `Heathrow · ${hhmm(start)}–${hhmm(end)}` },
      end: { title: `${landings.length} landings`, sub: `and ${takeoffs.length} take-offs in a simulated hour at Heathrow: one landing every ${every} seconds, as on a busy day.` },
    },
    landings: landings.length, takeoffs: takeoffs.length,
  };
}

module.exports = { simulate, approachRecording, bend, timed, where, toLatLon, random, STACKS, LAND, DEPART };

// ---- filming ----------------------------------------------------------------

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

async function main() {
  const { chromium, request } = require('@playwright/test');
  const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
  const OUT = path.resolve(option('out', 'shorts-output'));
  const SEED = Number(option('seed', 1)) || 1;
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  const [h, m] = String(option('start', '16:00')).split(':').map(Number);
  // Today's date, at that London time (GMT in winter, BST in summer).
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Europe/London' });
  let start = Date.parse(`${today}T${String(h).padStart(2, '0')}:${String(m || 0).padStart(2, '0')}:00Z`);
  const shown = Number(new Date(start).toLocaleString('en-GB', { hour: 'numeric', hourCycle: 'h23', timeZone: 'Europe/London' }));
  start -= (shown - h) * 3600000;
  fs.mkdirSync(OUT, { recursive: true });
  const rec = approachRecording(simulate({ seed: SEED, start }), { seed: SEED });
  console.log(`simulated: ${rec.landings} landings, ${rec.takeoffs} take-offs, ${rec.tracks.length} planes`);
  const api = await request.newContext({ baseURL: BASE, timeout: 30000 });
  const config = await (await api.get('/api/map/config')).json();
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.route(`${BASE}/__lapse`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'lapse.html')) }));
    await page.goto(`${BASE}/__lapse`);
    const { landings, takeoffs, ...sent } = rec;
    await page.evaluate(([u, r, s]) => window.setup(u, r, [], s), [config.night_tile_url || config.tile_url, sent, LAPSE]);
    console.log(`saved ${await film(page, rec.story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
