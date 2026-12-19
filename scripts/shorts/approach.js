#!/usr/bin/env node
// A busy hour at an airport, made up but built from how the airport works:
// Heathrow, Gatwick or Manchester. Arrivals come in from the airport's
// holding stacks (some fly a lap or two of the hold), are turned onto the
// final approach and land on the runway in use; departures roll down theirs
// and turn off the way their routes go; a few airliners pass high over.
// Every path is straight legs and true circular turns at believable speeds,
// so nothing lurches the way the real feed's reports do. The pace (how often
// a plane lands) is a busy hour's at that airport. The film says it is built
// from the airport's real routes, and shows no date: it is no particular day.
//
//   node scripts/shorts/approach.js --airport gatwick --out out --seed 7
//
// Options:
//   --airport NAME  heathrow (default), gatwick or manchester
//   --seed N        a different hour each number (default 1)
//   --start HH:MM   the clock shown (default 16:00)
//   --minutes N     how long a stretch to show (default 60)
//   --lead depart   open on how often a plane takes off, not lands
//   --tag TEXT      a word or two before the hook's "1 HOUR IN 30 SECONDS",
//                   e.g. --tag "Christmas getaway"
//   --festive       snow, fairy lights, a hat on the logo and "Merry Christmas"
//                   on the end card
//   --seconds N / --base URL / --out DIR / --stills   as lapse.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { film, howOften, lasting } = require('./lapse.js');

// Each airport in its own frame, in kilometres: x along the runways (the
// way arrivals come from, so they land heading towards -x), y to the left of
// that. `axis` is the true bearing of +x; stacks are where the holds are.
// Positions are close, not survey-exact: at this scale a pixel is ~100 m.
const AIRPORTS = {
  heathrow: {
    name: 'Heathrow', home: [51.4700, -0.4543], axis: 90, view: { center: [51.49, -0.36], zoom: 9.9 },
    // Westerly: land on 27R, the northern runway; take off from 27L.
    land: { y: 0.83, threshold: 1.44, touchdown: 1.0, exit: -1 }, depart: { y: -0.58, start: 1.40 },
    stacks: { BNN: { at: [-6.6, 28.5], from: [-110, 120] }, LAM: { at: [42.0, 19.6], from: [130, 110] },
      BIG: { at: [33.7, -15.5], from: [120, -110] }, OCK: { at: [0.5, -18.3], from: [-90, -120] } },
    stackMix: ['BNN', 'LAM', 'LAM', 'BIG', 'BIG', 'OCK'],
    outs: {
      north: [[-9, -0.4], [-14, 6], [-11, 26], [8, 60], [40, 130]],
      west: [[-12, -0.8], [-22, -2.5], [-60, 2], [-140, 6]],
      southwest: [[-10, -2], [-13, -10], [-16, -28], [-35, -80], [-65, -150]],
      southeast: [[-9, -2.5], [-9, -14], [2, -24], [30, -40], [80, -75], [150, -115]],
    },
    ways: ['north', 'north', 'west', 'southwest', 'southeast', 'southeast'],
    arrive: [78000, 37000], leave: [72000, 38000],       // every 78-115 s; 72-110 s
  },
  gatwick: {
    name: 'Gatwick', home: [51.1481, -0.1903], axis: 77.6, view: { center: [51.13, -0.13], zoom: 9.9 },
    // One runway, westerly (26L): arrivals and departures share it.
    land: { y: 0, threshold: 1.6, touchdown: 1.2, exit: 1 }, depart: { y: 0, start: 1.6 },
    stacks: { WILLO: { ll: [50.985, -0.19] }, TIMBA: { ll: [50.945, 0.262] } },
    stackMix: ['WILLO', 'WILLO', 'TIMBA', 'TIMBA', 'TIMBA'],
    outs: { west: 262, southwest: 215, north: 340, east: 100 },
    ways: ['west', 'southwest', 'north', 'east', 'east'],
    arrive: [118000, 50000], leave: [110000, 46000],     // about 25 an hour each way
  },
  manchester: {
    name: 'Manchester', home: [53.3537, -2.2750], axis: 51, view: { center: [53.40, -2.20], zoom: 9.9 },
    // South-westerly: land on 23R, take off from 23L.
    land: { y: 0.2, threshold: 1.5, touchdown: 1.1, exit: -1 }, depart: { y: -0.2, start: 1.5 },
    stacks: { ROSUN: { ll: [53.67, -1.93] }, MIRSI: { ll: [53.08, -2.80] }, DAYNE: { ll: [53.24, -2.02] } },
    stackMix: ['ROSUN', 'ROSUN', 'MIRSI', 'DAYNE', 'DAYNE'],
    outs: { south: 180, southwest: 232, north: 350, east: 80 },
    ways: ['south', 'south', 'southwest', 'north', 'east'],
    arrive: [148000, 60000], leave: [138000, 56000],     // about 20 an hour each way
  },
};

// Between an airport's frame and the map: places, and the way something faces.
function frame(ap) {
  const B = ap.axis * Math.PI / 180, u = [Math.sin(B), Math.cos(B)], v = [-Math.cos(B), Math.sin(B)];   // v: 90 degrees left of u
  const kmLon = 111.2 * Math.cos(ap.home[0] * Math.PI / 180);
  return {
    toLatLon: ([x, y]) => [ap.home[0] + (x * u[1] + y * v[1]) / 111.2, ap.home[1] + (x * u[0] + y * v[0]) / kmLon],
    toLocal: ([lat, lon]) => { const e = (lon - ap.home[1]) * kmLon, n = (lat - ap.home[0]) * 111.2; return [e * u[0] + n * u[1], e * v[0] + n * v[1]]; },
    dir: (bearing) => { const b = bearing * Math.PI / 180, e = Math.sin(b), n = Math.cos(b); return [e * u[0] + n * u[1], e * v[0] + n * v[1]]; },
    bearing: ([dx, dy]) => (Math.atan2(dx * u[0] + dy * v[0], dx * u[1] + dy * v[1]) * 180 / Math.PI + 360) % 360,
  };
}

// The airport ready to fly: stacks in its frame, which side each is turned in
// from (ahead of the runway: straight onto a base leg; else from downwind on
// its side), and where its arrivals come from (well out beyond the stack).
function prepare(key) {
  const ap = AIRPORTS[key];
  if (!ap) throw new Error(`no such airport: try ${Object.keys(AIRPORTS).join(', ')}`);
  const f = frame(ap), stacks = {};
  for (const [name, st] of Object.entries(ap.stacks)) {
    const at = st.at || f.toLocal(st.ll);
    const from = st.from || [at[0] + unit(at)[0] * 110, at[1] + unit(at)[1] * 110];
    stacks[name] = { at, from, side: at[0] > 15 && Math.abs(at[1]) < at[0] * 0.6 ? 'ahead' : at[1] > 0 ? 'left' : 'right' };
  }
  return { key, ...ap, frame: f, stacks };
}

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
  return { p, d: [b[0] - a[0], b[1] - a[1]] };
}

const AIRLINES = ['BAW', 'BAW', 'BAW', 'VIR', 'AAL', 'UAL', 'DAL', 'UAE', 'QTR', 'DLH', 'AFR', 'KLM', 'IBE', 'EIN', 'SAS', 'AIC', 'SIA', 'CPA', 'ACA', 'SWR'];
const lerp = (a, b, f) => a + (b - a) * Math.max(0, Math.min(1, f));

// An arrival from a stack, landing at `land` (ms).
function arrival(rnd, ap, stackName, land, n) {
  const stack = ap.stacks[stackName], LAND = ap.land;
  const jitter = (k) => (rnd() - 0.5) * 2 * k;
  const S = stack.at;
  // Joining the final approach 18-28 km out; from a stack just ahead, nearer in,
  // so the base leg is always between the stack and the runway.
  const intercept = Math.max(12, Math.min(18 + rnd() * 10, stack.side === 'ahead' ? S[0] - 22 : Infinity));
  const wps = [[stack.from[0] + jitter(15), stack.from[1] + jitter(15)], [S[0] + jitter(1), S[1] + jitter(1)]];
  // The hold: a racetrack with legs of about a minute and a half, turning left.
  const laps = rnd() < 0.45 ? 0 : rnd() < 0.7 ? 1 : 2;
  const inbound = unit(sub(S, wps[0])), left = [-inbound[1], inbound[0]];
  const at = (along, side) => [S[0] + inbound[0] * along + left[0] * side, S[1] + inbound[1] * along + left[1] * side];
  // It reaches no more than 8 km past the stack towards the airport, and its
  // legs are long enough for every turn to be a full, even one.
  for (let k = 0; k < laps; k += 1) wps.push(at(8, 0), at(8, 8), at(-8, 8), at(-8, 0));
  if (laps) wps.push(at(8, 0));
  // Then turned onto the final approach, from downwind or straight onto base.
  const base = intercept + 7;
  const join = wps.length;
  if (stack.side === 'left') wps.push([4 + jitter(2), 13 + jitter(2)], [base - 3, 12 + jitter(1.5)], [base, 5]);
  else if (stack.side === 'right') wps.push([8 + jitter(2), -11 + jitter(2)], [base - 3, -10 + jitter(1.5)], [base, -3.5]);
  // Ahead: straight onto a base leg, well short of the stack so it never has to turn back.
  else wps.push([Math.max(intercept + 5, Math.min(base + 4, S[0] - 15)) + jitter(1), S[1] > 0 ? 9 + jitter(2) : -7 + jitter(2)]);
  // A turning point nearer than 8 km to the last would make a hairpin of it:
  // fly on to the next instead.
  for (let i = join; i < wps.length;) {
    if (len(sub(wps[i], wps[i - 1])) < 8) wps.splice(i, 1); else i += 1;
  }
  // Down, braking, and off the runway at a turn-off about a kilometre along.
  wps.push([intercept, LAND.y], [LAND.threshold, LAND.y], [-0.1, LAND.y], [-0.5, LAND.y + 0.45 * LAND.exit]);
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

// A departure, rolling at `roll` (ms), off one of the airport's ways out:
// a line of waypoints, or a bearing it turns onto 9 km past the runway.
function departure(rnd, ap, way, roll, n) {
  const jitter = (k) => (rnd() - 0.5) * 2 * k, D = ap.depart, out = ap.outs[way];
  let legs;
  if (Array.isArray(out)) legs = out.map(([x, y], k) => (k ? [x + jitter(2), y + jitter(2)] : [x, y]));
  else {
    // Two turns, half each way, with room for both: a turn back the way it
    // came is a long sweep, not a hairpin.
    const d = ap.frame.dir(out + jitter(6)), half = unit([d[0] - 1, d[1] + (Math.abs(d[1]) < 0.05 ? 0.3 : 0)]);
    const p1 = [-12 + half[0] * 10, D.y + half[1] * 10];
    legs = [[-12, D.y], p1, [p1[0] + d[0] * 170, p1[1] + d[1] * 170]];
  }
  const route = bend([[D.start, D.y], [-3, D.y], ...legs], 3.5);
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

// The hour: arrivals and departures at a busy hour's pace, and what was
// already in the air when it starts.
function simulate({ airport = 'heathrow', seed = 1, start = Date.parse('2026-12-18T16:00:00Z'), minutes = 60 } = {}) {
  const ap = prepare(airport), rnd = random(seed), end = start + minutes * 60000, all = [];
  let n = 0;
  for (let t = start - 40 * 60000 + rnd() * 60000; t < end + 30 * 60000; t += ap.arrive[0] + rnd() * ap.arrive[1]) {
    all.push(arrival(rnd, ap, ap.stackMix[Math.floor(rnd() * ap.stackMix.length)], t, n += 1));
  }
  for (let t = start - 25 * 60000 + rnd() * 60000; t < end; t += ap.leave[0] + rnd() * ap.leave[1]) {
    all.push(departure(rnd, ap, ap.ways[Math.floor(rnd() * ap.ways.length)], t, n += 1));
  }
  for (let t = start - 15 * 60000; t < end + 15 * 60000; t += 200000 + rnd() * 200000) all.push(overflight(rnd, t));
  return { flights: all, start, end, airport: ap };
}

// The film's recording: each plane on its own track, every 4 seconds.
function approachRecording(sim, { seed = 1, seconds = 30, lead = 'land', tag = '', festive = false } = {}) {
  const { flights, start, end, airport: ap } = sim;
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
      const [lat, lon] = ap.frame.toLatLon(w.p);
      pts.push([+lat.toFixed(5), +lon.toFixed(5), Math.round(ap.frame.bearing(w.d)) % 360, '']);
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
  const span = (end - start) / 1000;
  const leaving = lead === 'depart';
  const every = Math.round(span / (leaving ? takeoffs : landings).length);
  // "one busy hour", "two busy hours"; an odd length is just its length.
  const hours = span / 3600, WORDS = ['', 'one', 'two', 'three', 'four'];
  const stretch = Number.isInteger(hours) && WORDS[hours] ? `${WORDS[hours]} busy hour${hours === 1 ? '' : 's'}` : `${lasting(span)} of a busy day`;
  const [first, second] = leaving ? [`${takeoffs.length} take-offs`, `${landings.length} landings`] : [`${landings.length} landings`, `${takeoffs.length} take-offs`];
  return {
    mode: 'area', theme: 'brand', view: { ...ap.view, drift: 0.12 },
    ...(festive ? { festive: true } : {}),
    tailA: 80, fade: 8, tracks, samples,
    pulses: landings.map((f) => { const [lat, lon] = ap.frame.toLatLon(f.landPoint); return [lat, lon, index(f.landAt)]; }),
    speedup: Math.round(span / seconds),
    story: {
      name: `approach-${ap.key}-${seed}`,
      brand: 'UK Activity Radar',
      // The best number first: the pace of landings (or take-offs), said on the first frame.
      hook: { tag: `${tag ? `${tag.toUpperCase()} · ` : ''}${lasting(span).toUpperCase()} IN ${seconds} SECONDS`,
        title: leaving ? `A plane takes off from **${ap.name}** every ${howOften(every)}` : `A plane lands at **${ap.name}** every ${howOften(every)}` },
      hud: { kicker: `Built from ${ap.name}'s real routes`, title: `${ap.name} · ${hhmm(start)}–${hhmm(end)}` },
      end: { title: first, sub: `and ${second}, in ${stretch} at ${ap.name}.`, ...(festive ? { greeting: 'Merry Christmas' } : {}) },
    },
    landings: landings.length, takeoffs: takeoffs.length,
  };
}

module.exports = { simulate, approachRecording, bend, timed, where, frame, prepare, random, AIRPORTS };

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
  const AIRPORT = String(option('airport', 'heathrow')).toLowerCase();
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  const [h, m] = String(option('start', '16:00')).split(':').map(Number);
  // Today's date, at that London time (GMT in winter, BST in summer).
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Europe/London' });
  let start = Date.parse(`${today}T${String(h).padStart(2, '0')}:${String(m || 0).padStart(2, '0')}:00Z`);
  const shown = Number(new Date(start).toLocaleString('en-GB', { hour: 'numeric', hourCycle: 'h23', timeZone: 'Europe/London' }));
  start -= (shown - h) * 3600000;
  const MINUTES = Math.max(10, Number(option('minutes', 60)) || 60);
  fs.mkdirSync(OUT, { recursive: true });
  const rec = approachRecording(simulate({ airport: AIRPORT, seed: SEED, start, minutes: MINUTES }),
    { seed: SEED, seconds: LAPSE, lead: option('lead', 'land'), tag: option('tag', ''), festive: process.argv.includes('--festive') });
  console.log(`${AIRPORT}: ${rec.landings} landings, ${rec.takeoffs} take-offs, ${rec.tracks.length} planes`);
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
