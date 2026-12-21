#!/usr/bin/env node
// Time-lapse and ride-along (POV) Shorts, made from live positions recorded
// here: real movements, sped up, never made up.
//
//   node scripts/shorts/lapse.js --mode gb --minutes 120 --every 20     # all of Britain, 2 hours in 30 s
//   node scripts/shorts/lapse.js --mode pov --minutes 20                # ride along with a fast express
//   node scripts/shorts/lapse.js --mode pov --follow 1S23 --minutes 20  # ...this train (or a plane's callsign)
//   node scripts/shorts/lapse.js --mode area --place heathrow --minutes 60   # an airport's planes, like ants
//   node scripts/shorts/lapse.js --from shorts-output/xxx.ndjson        # film a recording again
//
// gb:  every train and plane in Britain, with trails, a running clock, the
//      counts and a chart of trains running. Best over a change: 04:30-08:30
//      (Britain wakes up), 16:00-19:00 (rush hour), 22:00-02:00 (it sleeps).
// area: one airport's sky (heathrow, gatwick, manchester): every plane with a
//      long trail, landings in mint and take-offs in white, counted as they go.
//      Recorded real tracks, replayed and smoothed: not live, and not made up.
// pov: the camera rides with one train or plane, its path drawn behind it,
//      with its speed and delay. Without --follow, the fastest express now.
//
// Options:
//   --minutes N   how long to record (gb default 120, pov 20); the recording
//                 is saved as it goes, one line per reading, so a stopped run
//                 can still be filmed with --from
//   --every S     seconds between readings (gb default 20, pov 10)
//   --seconds N   length of the time-lapse in the video (default 30), plus a 4 s end card
//   --base URL / --out DIR   as story.js
//
// Needs ffmpeg and Playwright's Chromium.

const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { encode } = require('./encode.js');
const series = require('./series.js');

const GB = 'w=-8&s=49.8&e=2&n=61';
const HEADCODE = /^\d[A-Z]\d{2}$/;
const km = (a, b) => {
  const r = Math.PI / 180, x = (b[1] - a[1]) * r * Math.cos(((a[0] + b[0]) / 2) * r), y = (b[0] - a[0]) * r;
  return 6371 * Math.hypot(x, y);
};
// Places to 3 decimals (about 100 m), or 4 for a close-up of one area.
const round = (row, scale = 1000) => row.map((v, i) => (i === 1 || i === 2 ? Math.round(v * scale) / scale : v));

// ---- pure builders (tested in e2e/shorts-stories.spec.js) -----------------

// The followed one's fix in a reading: the row with its id nearest where it was.
function findMe(rows, follow, last) {
  const mine = rows.filter((r) => r[0] === follow.kind && (follow.kind === 't' ? r[4] : r[5]) === follow.id);
  if (!mine.length) return null;
  if (!last) return mine[0];
  const best = mine.map((r) => [km(last, [r[1], r[2]]), r]).sort((a, b) => a[0] - b[0])[0];
  return best[0] < 40 ? best[1] : null;
}

// The fastest express: a 1xxx train seen once only in each reading, that
// moved between every pair of readings at a speed a train can do.
function fastest(readings, seconds) {
  const once = (rows) => {
    const seen = new Map();
    for (const r of rows) if (r[0] === 't' && /^1[A-Z]\d{2}$/.test(r[4] || '')) seen.set(r[4], seen.has(r[4]) ? null : r);
    return seen;
  };
  const maps = readings.map(once);
  let best = null;
  for (const [id] of maps[0]) {
    const fixes = maps.map((m) => m.get(id));
    if (fixes.some((r) => !r)) continue;
    const legs = fixes.slice(1).map((r, i) => km([fixes[i][1], fixes[i][2]], [r[1], r[2]]) / (seconds / 3600) / 1.609);
    if (legs.some((mph) => mph < 30 || mph > 130)) continue;
    const mph = legs.reduce((a, b) => a + b, 0) / legs.length;
    const last = fixes[fixes.length - 1];
    if (!best || mph > best.mph) best = { id, mph, at: [last[1], last[2]] };
  }
  return best;
}

const hhmm = (ms) => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' });
// "every 85 seconds", "every 2.3 minutes": how often, read at a glance.
const howOften = (seconds) => (seconds < 120 ? `${seconds} seconds` : `${+(seconds / 60).toFixed(1)} minutes`);
// How long a stretch of time was: "40 minutes", "3 hours", "2.5 hours".
const lasting = (seconds) => {
  const minutes = Math.round(seconds / 60);
  if (minutes < 120 && minutes % 60) return `${minutes} minutes`;
  return minutes % 60 ? `${+(minutes / 60).toFixed(1)} hours` : `${minutes / 60} hour${minutes === 60 ? '' : 's'}`;
};
const dayName = (ms) => new Date(ms).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/London' }).replace(',', '');

// Airports for the area time-lapse: the box recorded (the holding stacks and
// the approaches in it) and the view.
const PLACES = {
  heathrow: { name: 'Heathrow', airport: [51.4700, -0.4543], box: { w: -1.1, s: 51.15, e: 0.35, n: 51.85 }, center: [51.49, -0.36], zoom: 9.9 },
  gatwick: { name: 'Gatwick', airport: [51.1537, -0.1821], box: { w: -0.9, s: 50.75, e: 0.5, n: 51.5 }, center: [51.16, -0.15], zoom: 9.9 },
  manchester: { name: 'Manchester', airport: [53.3537, -2.2750], box: { w: -3.0, s: 52.9, e: -1.6, n: 53.8 }, center: [53.36, -2.27], zoom: 9.9 },
};

// Which planes landed or took off, and when: coming down under 1,000 ft
// within 6 km, or climbing away under 3,000 ft within 10 km.
function airportMoves(samples, place) {
  const landed = new Map(), left = new Map();
  samples.forEach((s, i) => {
    for (const r of s.rows) {
      if (r[0] !== 'a' || !r[5]) continue;
      const near = km([r[1], r[2]], place.airport) < 6, low = typeof r[6] === 'number' && r[6] <= 1000;
      if (!near || !low) continue;
      if (r[8] === -1 && !landed.has(r[5]) && !left.has(r[5])) landed.set(r[5], { i, at: [r[1], r[2]] });
    }
    // Leaving: climbing away, still under 3,000 ft within 10 km (a climb is
    // fast, so it may be seen only once that low).
    for (const r of s.rows) {
      if (r[0] !== 'a' || !r[5] || r[8] !== 1 || landed.has(r[5]) || left.has(r[5])) continue;
      if (typeof r[6] === 'number' && r[6] <= 3000 && km([r[1], r[2]], place.airport) < 10) left.set(r[5], { i, at: [r[1], r[2]] });
    }
  });
  return { landed, left };
}

// The airport's own traffic: planes that come below 10,000 ft somewhere in
// the box (approaches, holding stacks, departures), not the airliners
// cruising over; and none standing or taxiing on the ground.
const LOW_FT = 10000;
function airportTraffic(samples) {
  const lowest = new Map();
  for (const s of samples) for (const r of s.rows) {
    if (r[0] === 'a' && r[5] && typeof r[6] === 'number') lowest.set(r[5], Math.min(lowest.get(r[5]) ?? Infinity, r[6]));
  }
  const ground = (r) => (r[6] == null || r[6] < 150) && (r[7] == null || r[7] < 60);
  for (const s of samples) {
    s.rows = s.rows.filter((r) => r[0] === 'a' && r[5] && (lowest.get(r[5]) ?? Infinity) <= LOW_FT && !ground(r));
    s.planes = s.rows.length;
  }
  return samples;
}

// Words and counts for an airport's hour, from what happened in it.
function areaStory(samples, place, moves) {
  const first = samples[0], last = samples[samples.length - 1];
  const minutes = Math.round((last.t - first.t) / 60000);
  const span = Math.abs(minutes - 60) <= 5 ? '1 hour' : minutes % 60 === 0 ? `${minutes / 60} hours` : `${minutes} minutes`;
  const n = moves.landed.size, every = n ? Math.round(minutes * 60 / n) : 0;
  return {
    name: `approach-${place.name.toLowerCase()}`,
    brand: 'UK Activity Radar',
    // The best number first: the pace of landings, said on the first frame.
    hook: { tag: `${span.toUpperCase()} IN 30 SECONDS`, title: every && every <= 300 ? `A plane lands at **${place.name}** every ${howOften(every)}` : `Every plane into **${place.name}**, like ants` },
    hud: { kicker: 'Real flights, ADS-B, smoothed', title: `${dayName(first.t)} · ${hhmm(first.t)}–${hhmm(last.t)}` },
    end: { title: `${n.toLocaleString('en-GB')} landings`, sub: `at ${place.name} in ${span}, and ${moves.left.size.toLocaleString('en-GB')} take-offs.` },
  };
}

function areaStats(samples, moves) {
  const landedAt = [...moves.landed.values()].map((m) => m.i), leftAt = [...moves.left.values()].map((m) => m.i);
  samples.forEach((s, i) => {
    s.stats = [{ value: landedAt.filter((x) => x <= i).length.toLocaleString('en-GB'), label: 'landed' },
      { value: leftAt.filter((x) => x <= i).length.toLocaleString('en-GB'), label: 'took off' },
      { value: s.planes.toLocaleString('en-GB'), label: 'in the sky' }];
  });
}
const hour = (ms) => Number(new Date(ms).toLocaleString('en-GB', { hour: 'numeric', hourCycle: 'h23', timeZone: 'Europe/London' }));

// Words for a whole-of-Britain time-lapse, from what happened in it.
function gbStory(samples, trainsOnly = false) {
  const first = samples[0], last = samples[samples.length - 1];
  const hours = (last.t - first.t) / 3600000;
  // Whole hours only when it was near enough that: 95 minutes is not "2 hours".
  const minutes = Math.round(hours * 60), whole = Math.round(hours);
  const span = whole >= 1 && Math.abs(minutes - whole * 60) <= 10 ? `${whole} hour${whole > 1 ? 's' : ''}` : `${minutes} minutes`;
  const h = hour(first.t), fewer = last.trains < first.trains * 0.8, more = last.trains > first.trains * 1.25;
  // The number first, on the first frame: how far the count moved, or its peak.
  const n = (x) => x.toLocaleString('en-GB'), peak = Math.max(...samples.map((s) => s.trains));
  const title = more && h >= 3 && h < 9 ? `**${n(first.trains)} to ${n(last.trains)} trains**: watch Britain wake up`
    : fewer && (h >= 20 || h < 3) ? `**${n(first.trains)} to ${n(last.trains)} trains**: watch Britain's railway go to sleep`
      : h >= 5 && h < 10 && last.planes > first.planes * 1.25 ? `**${n(first.planes)} to ${n(last.planes)} planes**: watch Britain's skies fill up`
        : h >= 6 && h < 10 ? `**${n(peak)} trains** at once in Britain's morning rush hour`
          : h >= 15 && h < 19 ? `**${n(peak)} trains** at once in Britain's evening rush hour`
        : `**${n(peak)} trains** at once: ${span} of Britain on the move`;
  return {
    name: 'timelapse-britain',
    chart: title.includes('skies') ? 'planes' : 'trains',
    hook: { tag: `${span.toUpperCase()} IN 30 SECONDS`, title },
    hud: { kicker: trainsOnly ? 'Every train, live data' : 'Every train and plane, live data', title: `${hhmm(first.t)} to ${hhmm(last.t)}` },
    end: { title: trainsOnly ? 'Every train in Britain' : 'Every train and plane in Britain', sub: 'Live, around the clock' },
  };
}

// Trains only: how many more are running than when it began, in place of planes.
function gbStats(s, first = null) {
  const late = s.known ? Math.round(100 * s.late / s.known) : null;
  const more = first ? s.trains - first.trains : 0;
  return [{ value: s.trains.toLocaleString('en-GB'), label: 'trains running' },
    first ? { value: `${more >= 0 ? '+' : '−'}${Math.abs(more).toLocaleString('en-GB')}`, label: `since ${hhmm(first.t)}` }
      : { value: s.planes.toLocaleString('en-GB'), label: 'planes overhead' },
    { value: late === null ? '–' : `${late}%`, label: '5+ min late' }];
}

const title = (x) => String(x).toLowerCase().replace(/\b([a-z])/g, (c) => c.toUpperCase()).replace(/'S\b/g, "'s");

// Words for a ride-along, from the train or plane and its recorded path.
function povStory(follow, info, samples) {
  const first = samples.find((s) => s.me), last = [...samples].reverse().find((s) => s.me);
  const minutes = Math.round((last.t - first.t) / 60000);
  const plane = follow.kind === 'a', miles = Math.round(last.miles || 0);
  const route = info.origin && info.destination ? `${title(info.origin)} to ${title(info.destination)}` : '';
  return {
    name: `pov-${follow.id.toLowerCase()}`,
    hook: { tag: `POV · ${minutes} MINUTES IN 30 SECONDS`, title: miles >= 5 ? `**${miles} miles** riding along with ${follow.id}` : `Ride along with **${follow.id}**` },
    hud: { kicker: info.operator || (plane ? 'Flight' : 'Train'), title: route || (plane ? `Flight ${follow.id}` : `Train ${follow.id}`) },
    end: { title: plane ? 'Every plane over Britain, live' : 'Every train in Britain, live', sub: 'Follow any of them on our map' },
  };
}

// Speed from the fixes either side (trains report by signal section, so a
// single gap jumps about), and miles covered so far.
function povStats(samples, i, follow) {
  const s = samples[i];
  if (follow.kind === 'a') {
    const row = s.meRow;
    return [{ value: row && row[7] ? `${Math.round(row[7] * 1.151)}` : '–', label: 'mph' },
      { value: row && row[6] ? `${Math.round(row[6]).toLocaleString('en-GB')}` : '–', label: 'feet up' },
      { value: `${Math.round(s.miles)}`, label: 'miles so far' }];
  }
  // Speed over three minutes around now: the fixes come in steps, so a
  // shorter span reads the catch-up after a step as a burst of speed.
  const near = samples.slice(Math.max(0, i - 9), i + 10).filter((x) => x.me);
  const a = near[0], b = near[near.length - 1];
  const mph = a && b && b.t > a.t ? km(a.me, b.me) / ((b.t - a.t) / 3600000) / 1.609 : null;
  const delay = s.meRow && typeof s.meRow[3] === 'number' ? s.meRow[3] : null;
  return [{ value: mph === null || mph > 200 ? '–' : `${Math.round(mph)}`, label: 'mph' },
    { value: delay === null ? '–' : delay >= 1 ? `+${Math.round(delay)}` : 'On time', label: delay >= 1 ? 'min late' : 'running' },
    { value: `${Math.round(s.miles)}`, label: 'miles so far' }];
}

// Readings, made ready to film: counts, the followed one's fix and path, the stats.
function prepare(header, samples) {
  if (header.trainsOnly) samples.forEach((s) => { s.rows = s.rows.filter((r) => r[0] === 't'); });
  let miles = 0, last = null;
  for (const s of samples) {
    s.trains = s.rows.filter((r) => r[0] === 't').length;
    s.planes = s.rows.filter((r) => r[0] === 'a').length;
    const known = s.rows.filter((r) => r[0] === 't' && typeof r[3] === 'number');
    s.known = known.length; s.late = known.filter((r) => r[3] >= 5).length;
    if (header.mode === 'pov') {
      const row = findMe(s.rows, header.follow, last);
      s.meRow = row; s.me = row ? [row[1], row[2]] : null; s.meHeading = row && row[0] === 'a' ? row[3] : null;
      if (s.me && last) miles += km(last, s.me) / 1.609;
      if (s.me) last = s.me;
      s.miles = miles;
    }
  }
  mend(samples, 'trains'); mend(samples, 'planes');
  if (header.mode === 'pov') smooth(samples);
  samples.forEach((s, i) => { s.stats = header.mode === 'pov' ? povStats(samples, i, header.follow) : gbStats(s, header.trainsOnly ? samples[0] : null); });
  return samples;
}

// A feed that drops out for a few minutes would show the sky emptying or
// half the trains vanishing: a count under half of what was around it is a
// gap, filled in from the readings either side.
function mend(samples, key) {
  const good = samples.map((s, i) => {
    const near = samples.slice(Math.max(0, i - 20), i + 21).map((x) => x[key]).sort((a, b) => a - b);
    return s[key] >= near[Math.floor(near.length / 2)] * 0.5;
  });
  samples.forEach((s, i) => {
    if (good[i]) return;
    let a = i, b = i;
    while (a >= 0 && !good[a]) a -= 1;
    while (b < samples.length && !good[b]) b += 1;
    const lo = a >= 0 ? samples[a][key] : samples[b][key], hi = b < samples.length ? samples[b][key] : lo;
    s[key] = Math.round(lo + (hi - lo) * (i - a) / (b - a || 1));
  });
}

// A train's place is reported in steps, as it passes signals and stations,
// and then holds still: glide it between the places where it moved, so the
// ride is steady rather than a jump every minute.
// Feeds also repeat an older place now and then, so a train would flick back
// a few miles and forward again: only a fix that brings it nearer where it is
// ten minutes later counts as a step forward.
const STEP_KM = 0.2, AHEAD_MS = 10 * 60000;
function forward(fixes) {
  if (fixes.length < 2) return fixes;
  const keys = [fixes[0]];
  let j = 0;
  fixes.forEach((f, n) => {
    if (!n) return;
    while (j < fixes.length - 1 && fixes[j + 1].t <= f.t + AHEAD_MS) j += 1;
    const ahead = fixes[Math.max(j, n)].at, last = keys[keys.length - 1];
    if (km(f.at, ahead) < km(last.at, ahead) - STEP_KM || (n === fixes.length - 1 && km(f.at, last.at) < STEP_KM)) keys.push(f);
  });
  return pace(keys);
}

// A fix can come late, then the train has to make up miles in one reading:
// it sets off earlier instead, no faster than 125 mph, so it never leaps.
const TOP_KM_MS = 125 * 1.609 / 3600000;
function pace(keys) {
  const out = keys.map((k) => ({ ...k }));
  for (let n = out.length - 2; n >= 0; n -= 1) {
    const need = km(out[n].at, out[n + 1].at) / TOP_KM_MS;
    const floor = n ? out[n - 1].t + 1 : -Infinity;
    if (out[n + 1].t - out[n].t < need) out[n].t = Math.max(floor, out[n + 1].t - need);
  }
  return out;
}

// Where something is at each reading from its first fix to its last, gliding
// between fixes (and over a reading or two it was missing from).
function glide(keys, times, from, to) {
  const out = [];
  let k = 0;
  for (let i = from; i <= to; i += 1) {
    while (k < keys.length - 2 && keys[k + 1].t <= times[i]) k += 1;
    const a = keys[k], b = keys[Math.min(k + 1, keys.length - 1)];
    const f = b.t > a.t ? clamp01((times[i] - a.t) / (b.t - a.t)) : 0;
    out.push([a.at[0] + (b.at[0] - a.at[0]) * f, a.at[1] + (b.at[1] - a.at[1]) * f]);
  }
  return out;
}
const clamp01 = (x) => Math.max(0, Math.min(1, x));

// Every train and plane on a track of its own, so the film can glide each one
// between readings instead of hopping it, and a reading the feed missed is
// filled in. Same headcode or callsign, within reach of where it last was.
const GAP = 15;
function tracks(samples) {
  const open = new Map(), all = [];
  samples.forEach((s, i) => {
    for (const row of s.rows) {
      const id = row[0] === 't' ? row[4] : row[5];
      if (!id) continue;
      const key = row[0] + id, list = open.get(key) || [], at = [row[1], row[2]];
      const reach = row[0] === 't' ? 2 : 6;   // km a reading, and some slack
      let best = null, d = Infinity;
      for (const c of list) {
        if (c.lastI === i || i - c.lastI > GAP) continue;
        const dd = km(c.last, at), limit = reach * (i - c.lastI) + (row[0] === 't' ? 6 : 10);
        if (dd < limit && dd < d) { d = dd; best = c; }
      }
      if (!best) { best = { kind: row[0], id, fixes: [] }; list.push(best); open.set(key, list); all.push(best); }
      best.last = at; best.lastI = i;
      best.fixes.push({ i, t: s.t, at, row });
    }
  });
  const times = samples.map((s) => s.t);
  return all.map((tr) => {
    const from = tr.fixes[0].i, to = tr.fixes[tr.fixes.length - 1].i;
    const moved = tr.fixes.filter((f, n) => !n || f.at[0] !== tr.fixes[n - 1].at[0] || f.at[1] !== tr.fixes[n - 1].at[1]);
    const keys = tr.kind === 't' ? forward(moved) : tr.fixes;
    const at = glide(keys, times, from, to);
    // What to show with each place: a train's delay, a plane's heading and flag.
    let n = 0;
    const extra = at.map((_, k) => {
      while (n < tr.fixes.length - 1 && tr.fixes[n + 1].i <= from + k) n += 1;
      const r = tr.fixes[n].row;
      return tr.kind === 't' ? [r[3]] : [r[3], r[4]];
    });
    return { kind: tr.kind, id: tr.id, from, pts: at.map((p, k) => [+p[0].toFixed(4), +p[1].toFixed(4), ...extra[k]]) };
  });
}

// An airport's hour, rebuilt from the real flights: each plane's reports
// (every 8 to 16 seconds, arriving unevenly) are fitted with one smooth path
// through time, a local straight-line fit weighted over about half a minute
// either side, so every plane flies at a steady, believable speed where the
// raw reports made it lurch. A plane gone from the feed for over 90 seconds
// (out of the box and back) starts a new flight rather than being dragged
// across the gap; a few minutes apart, the callsign is a new flight anyway.
const FIT_MS = 30000, LOST_MS = 90000, NEW_FLIGHT_MS = 5 * 60000;
function fit(fixes, t) {
  let W = 0, Wu = 0, Wuu = 0, Wa = 0, Wb = 0, Wua = 0, Wub = 0;
  for (const x of fixes) {
    const d = (x.t - t) / FIT_MS;
    if (Math.abs(d) > 3) continue;
    const w = Math.exp(-d * d / 2), u = (x.t - t) / 1000;
    W += w; Wu += w * u; Wuu += w * u * u; Wa += w * x.at[0]; Wb += w * x.at[1]; Wua += w * u * x.at[0]; Wub += w * u * x.at[1];
  }
  if (W < 0.05) {
    // A quiet spell between reports: straight from one to the next.
    let k = 0;
    while (k < fixes.length - 2 && fixes[k + 1].t <= t) k += 1;
    const a = fixes[k], b = fixes[k + 1], g = clamp01((t - a.t) / (b.t - a.t || 1));
    return [a.at[0] + (b.at[0] - a.at[0]) * g, a.at[1] + (b.at[1] - a.at[1]) * g];
  }
  const den = W * Wuu - Wu * Wu;
  return den > 1e-9 ? [(Wa * Wuu - Wu * Wua) / den, (Wb * Wuu - Wu * Wub) / den] : [Wa / W, Wb / W];
}
// The feed now and then puts a plane kilometres off its track for a report
// or two (a light aircraft "at" 6,000 km/h): a report it would have had to
// fly to and back from far faster than it says it was going is dropped.
const FASTEST_KMH = 1000, HOVER_KM = 0.4, TURN_DEG = 24;   // 4 readings, 32 s: about 45 km/h; 3 degrees a second for 8 s
function sane(fixes) {
  const kmh = (a, b) => km(a.at, b.at) / Math.max(1, b.t - a.t) * 3600000;
  const limit = (f) => Math.max(400, Math.min(FASTEST_KMH, 2 * 1.852 * (f.knots || 250)));
  let out = fixes;
  for (let pass = 0; pass < 3; pass += 1) {
    const keep = out.filter((f, n) => {
      const a = out[n - 1], b = out[n + 1], cap = limit(f);
      const into = a ? kmh(a, f) > cap : false, away = b ? kmh(f, b) > cap : false;
      return !((into && away) || (into && !b) || (away && !a));
    });
    if (keep.length === out.length) break;
    out = keep;
  }
  return out;
}
function flights(samples) {
  const open = new Map(), all = [];
  samples.forEach((s, i) => {
    for (const r of s.rows) {
      if (r[0] !== 'a' || !r[5]) continue;
      let f = open.get(r[5]);
      const last = f && f.fixes[f.fixes.length - 1], moved = !last || last.at[0] !== r[1] || last.at[1] !== r[2];
      if (!f || s.t - f.seen > NEW_FLIGHT_MS || (moved && s.t - last.t > LOST_MS)) {
        f = { id: r[5], fixes: [], from: i };
        open.set(r[5], f); all.push(f);
      }
      if (moved) f.fixes.push({ i, t: s.t, at: [r[1], r[2]], knots: r[7] });
      f.seen = s.t;
    }
  });
  all.forEach((f) => { f.fixes = sane(f.fixes); });
  return all.filter((f) => f.fixes.length >= 3).map((f) => {
    // From the first report to the last one where it had moved: a place
    // repeated after that is the feed holding on, not the plane stopping.
    const to = f.fixes[f.fixes.length - 1].i;
    const at = samples.slice(f.from, to + 1).map((s) => fit(f.fixes, s.t));
    // Heading from where it is going, turning no faster than a standard-rate
    // turn (3 degrees a second): a helicopter hovering would otherwise spin
    // with every few metres of drift. Hovering (under about 45 km/h across the
    // half-minute), it keeps facing the way it was.
    let heading = null;
    const pts = at.map((p, k) => {
      const q = at[Math.min(k + 2, at.length - 1)], o = at[Math.max(0, Math.min(k + 2, at.length - 1) - 4)];
      const want = (Math.atan2((q[1] - o[1]) * Math.cos(p[0] * Math.PI / 180), q[0] - o[0]) * 180 / Math.PI + 360) % 360;
      if (heading === null) heading = want;
      else if (km(o, q) > HOVER_KM) {
        const turn = ((want - heading + 540) % 360) - 180;
        heading = (heading + Math.max(-TURN_DEG, Math.min(TURN_DEG, turn)) + 360) % 360;
      }
      return [+p[0].toFixed(4), +p[1].toFixed(4), Math.round(heading), ''];
    });
    return { kind: 'a', id: f.id, from: f.from, pts };
  });
}

function smooth(samples) {
  const fixes = [];
  samples.forEach((s, i) => {
    if (!s.me) return;
    const prev = fixes[fixes.length - 1];
    if (!prev || prev.at[0] !== s.me[0] || prev.at[1] !== s.me[1]) fixes.push({ i, t: s.t, at: s.me });
  });
  const keys = forward(fixes);
  if (keys.length < 2) return;
  const first = samples.findIndex((s) => s.me), last = samples.length - 1 - [...samples].reverse().findIndex((s) => s.me);
  const at = glide(keys, samples.map((s) => s.t), first, last);
  for (let i = first; i <= last; i += 1) samples[i].me = at[i - first];
  let miles = 0;
  samples.forEach((s, i) => {
    const before = samples.slice(0, i).reverse().find((x) => x.me);
    if (s.me && before) miles += km(before.me, s.me) / 1.609;
    s.miles = miles;
  });
}

// A ride ends when the train pulls in: the readings after it stood still at
// the end are left out, bar a few seconds of it standing there.
function arrived(samples) {
  const at = samples.map((s) => s.me);
  let last = at.length - 1;
  while (last > 0 && (!at[last] || !at[last - 1] || km(at[last], at[last - 1]) < 0.01)) last -= 1;
  return last > 0 && last < samples.length - 7 ? samples.slice(0, last + 7) : samples;
}

module.exports = { howOften, lasting, PLACES, flights, airportTraffic, airportMoves, areaStory, areaStats, arrived, smooth, forward, tracks, findMe, fastest, gbStory, gbStats, povStory, povStats, prepare, km, film: (...a) => film(...a), railAlong: (...a) => railAlong(...a) };

// ---- recording and filming ------------------------------------------------

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

async function main() {
  const { chromium, request } = require('@playwright/test');
  const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
  const OUT = path.resolve(option('out', 'shorts-output'));
  const FROM = option('from', '');
  const MODE = option('mode', 'gb');
  const LAPSE = Math.max(10, Number(option('seconds', 30)) || 30);
  fs.mkdirSync(OUT, { recursive: true });
  const api = await request.newContext({ baseURL: BASE, timeout: 30000 });
  const get = async (url) => {
    for (let tries = 0; ; tries += 1) {
      try {
        const r = await api.get(url);
        if (r.ok()) return r.json();
        if (tries >= 3) throw new Error(`${url}: ${r.status()}`);
      } catch (err) { if (tries >= 3) throw err; }
      await new Promise((ok) => setTimeout(ok, 5000));
    }
  };
  const file = FROM ? path.resolve(FROM) : await record(get, OUT, MODE);
  const lines = fs.readFileSync(file, 'utf8').trim().split('\n').map((l) => JSON.parse(l));
  const header = { ...lines[0], trainsOnly: process.argv.includes('--trains-only') }, samples = arrived(prepare(header, lines.slice(1)));
  if (samples.length < 10) throw new Error(`only ${samples.length} readings: too few to film`);
  const place = header.mode === 'area' ? PLACES[header.place] : null;
  if (place) airportTraffic(samples);
  const moves = place ? airportMoves(samples, place) : null;
  if (place) areaStats(samples, moves);
  const story = place ? areaStory(samples, place, moves)
    : header.mode === 'pov' ? povStory(header.follow, header.info || {}, samples) : gbStory(samples, header.trainsOnly);
  if (header.mode === 'pov' && !samples.some((s) => s.me)) throw new Error('the followed one was never found');
  const recording = { mode: header.mode, follow: header.follow, story, tracks: (place ? flights(samples) : tracks(samples)).filter((t) => t.pts.length > 1),
    samples: samples.map(({ meRow, rows, ...s }) => s),
    speedup: Math.round((samples[samples.length - 1].t - samples[0].t) / 1000 / LAPSE) };
  if (place) {
    // Landing planes in our mint, the ones leaving in white, the rest grey.
    recording.tracks.forEach((tr) => { tr.colour = moves.landed.has(tr.id) ? '#54d7a5' : moves.left.has(tr.id) ? '#ffffff' : '#8a97a8'; });
    Object.assign(recording, { mode: 'area', theme: 'brand', view: { center: place.center, zoom: place.zoom, drift: 0.12 }, tailA: 40, fade: 4, box: place.box,
      pulses: [...moves.landed.values()].map((m) => [m.at[0], m.at[1], m.i]) });
  }
  const rails = place ? [] : header.mode === 'pov' ? await railAlong(get, samples.filter((s) => s.me).map((s) => s.me))
    : (await get('/api/rail/lines/national')).lines.map((l) => l.points);
  const config = await get('/api/map/config');

  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.route(`${BASE}/__lapse`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'lapse.html')) }));
    await page.goto(`${BASE}/__lapse`);
    await page.evaluate(([u, r, rl, s]) => window.setup(u, r, rl, s), [config.night_tile_url || config.tile_url, recording, rails, LAPSE]);
    console.log(`saved ${await film(page, story, OUT, LAPSE, process.argv.includes('--stills'))}`);
  } finally {
    await browser.close();
    await api.dispose();
  }
}

async function record(get, OUT, mode) {
  // A ride is recorded until the train stops for good or leaves the feed.
  const minutes = Number(option('minutes', mode === 'pov' ? 180 : mode === 'area' ? 60 : 120));
  // (Area: the server keeps its answer 8 s, so a reading more often than that repeats.)
  const every = Number(option('every', mode === 'pov' ? 10 : mode === 'area' ? 8 : 20)) * 1000;
  const placeName = mode === 'area' ? String(option('place', 'heathrow')).toLowerCase() : null;
  const place = placeName ? PLACES[placeName] : null;
  if (mode === 'area' && !place) throw new Error(`no such place: try ${Object.keys(PLACES).join(', ')}`);
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  let follow = null, info = {};
  if (mode === 'pov') {
    const want = option('follow', '');
    if (want) {
      const kind = HEADCODE.test(want) ? 't' : 'a';
      const rows = (await get(`/api/tv/positions?${GB}&kinds=${kind}`)).rows;
      const me = findMe(rows, { kind, id: want.toUpperCase() }, null);
      if (!me) throw new Error(`${want} is not on the map right now`);
      follow = { kind, id: want.toUpperCase(), at: [me[1], me[2]] };
    } else {
      const readings = [];
      for (let i = 0; i < 3; i += 1) {
        if (i) await new Promise((ok) => setTimeout(ok, 60000));
        readings.push((await get(`/api/tv/positions?${GB}&kinds=t`)).rows);
      }
      const best = fastest(readings, 60);
      if (!best) throw new Error('no express train moving right now');
      follow = { kind: 't', id: best.id, at: best.at };
      console.log(`following ${best.id}, about ${Math.round(best.mph)} mph`);
    }
    follow.zoom = follow.kind === 'a' ? 9.2 : 11.2;
    follow.label = follow.id;
    if (follow.kind === 't') {
      const near = (await get(`/api/trains/near?lat=${follow.at[0]}&lon=${follow.at[1]}&km=2`)).trains || [];
      const t = near.find((x) => x.name === follow.id) || {};
      info = { operator: t.operator || '', origin: t.origin || '', destination: t.destination || '' };
    }
  }
  const file = path.join(OUT, `${stamp}-${mode}${follow ? `-${follow.id}` : ''}${placeName ? `-${placeName}` : ''}.ndjson`);
  fs.writeFileSync(file, `${JSON.stringify({ mode, follow, info, place: placeName, started: Date.now() })}\n`);
  console.log(`recording to ${file}`);
  const end = Date.now() + minutes * 60000;
  let last = follow && follow.at, lost = 0, still = null;
  while (Date.now() < end) {
    const tick = Date.now();
    try {
      const box = mode === 'pov' ? `w=${last[1] - 1.2}&s=${last[0] - 0.6}&e=${last[1] + 1.2}&n=${last[0] + 0.6}`
        : place ? `w=${place.box.w}&s=${place.box.s}&e=${place.box.e}&n=${place.box.n}` : GB;
      const rows = (await get(`/api/tv/positions?${box}&kinds=${mode === 'pov' ? follow.kind : place ? 'a' : 'ta'}`)).rows.map((r) => round(r, place ? 10000 : 1000));
      if (mode === 'pov') {
        const me = findMe(rows, follow, last);
        if (me) { last = [me[1], me[2]]; lost = 0; } else if (++lost >= 30) { console.log('lost it: stopping'); break; }
        if (me && (!still || km(still.at, last) > 0.3)) still = { at: last, since: tick };
        if (still && tick - still.since > 8 * 60000) { console.log('it has stopped: done'); break; }
      }
      fs.appendFileSync(file, `${JSON.stringify({ t: tick, rows })}\n`);
    } catch (err) { console.log(`missed a reading: ${err.message}`); }
    await new Promise((ok) => setTimeout(ok, Math.max(0, every - (Date.now() - tick))));
  }
  return file;
}

// The detailed railway along the ride, for the close-up.
async function railAlong(get, points) {
  const cells = new Set();
  for (const [lat, lon] of points) {
    for (let x = Math.floor((lon - 0.3) / 0.5); x <= Math.floor((lon + 0.3) / 0.5); x += 1) {
      for (let y = Math.floor((lat - 0.3) / 0.5); y <= Math.floor((lat + 0.3) / 0.5); y += 1) cells.add(`${x}/${y}`);
    }
  }
  const out = [];
  for (const cell of cells) {
    try { out.push(...(await get(`/api/rail/lines/1/${cell}`)).lines.map((l) => l.points)); } catch (_) { /* no railway there */ }
  }
  return out;
}

// 60 frames a second: the trails glide rather than step (SHORTS_FPS=30 for a
// quicker test run).
async function film(page, story, OUT, LAPSE, stills) {
  const FPS = Number(process.env.SHORTS_FPS) || 60, SECONDS = LAPSE + 4;
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  const frames = fs.mkdtempSync(path.join(OUT, '.frames-'));
  const times = stills ? [1.5, LAPSE * 0.33, LAPSE * 0.66, LAPSE - 0.5, SECONDS - 0.5] : [...Array(Math.round(SECONDS * FPS)).keys()].map((f) => f / FPS);
  for (const [i, t] of times.entries()) {
    await page.evaluate((s) => window.render(s), t);
    await page.waitForFunction(() => window.tilesReady(), null, { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(stills ? 500 : 10);
    await page.screenshot({ path: path.join(frames, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 92 });
  }
  const name = path.join(OUT, `${stamp}-${story.name}${stills ? '-stills.jpg' : '.mp4'}`);
  if (stills) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', 'scale=432:-1,tile=5x1', '-frames:v', '1', name]);
  } else {
    // A low pulse under the time-lapse, a ticking clock, a chime at the end.
    const sound = path.join(frames, 'sound.wav');
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error',
      '-f', 'lavfi', '-i', `aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*2*t))+0.05*sin(2*PI*110.5*t)':d=${SECONDS}:s=44100`,
      '-f', 'lavfi', '-i', `aevalsrc='0.25*sin(2*PI*2200*t)*exp(-120*mod(t,0.25))':d=${LAPSE}:s=44100`,
      '-f', 'lavfi', '-i', "aevalsrc='0.5*sin(2*PI*392*t)*exp(-3*t)+0.5*sin(2*PI*523*(t-0.45))*exp(-3*(t-0.45))*gte(t,0.45)+0.5*sin(2*PI*659*(t-0.9))*exp(-2.5*(t-0.9))*gte(t,0.9)':d=3.5:s=44100",
      '-filter_complex', [`[0]afade=t=in:d=1,afade=t=out:st=${SECONDS - 2}:d=2[a0]`, `[1]afade=t=in:st=3:d=1,afade=t=out:st=${LAPSE - 1}:d=1,volume=0.3[a1]`,
        `[2]adelay=${(LAPSE + 1) * 1000}|${(LAPSE + 1) * 1000},volume=0.8[a2]`,
        `[a0][a1][a2]amix=inputs=3:normalize=0,alimiter=limit=0.9,atrim=0:${SECONDS},aformat=channel_layouts=stereo[out]`].join(';'),
      '-map', '[out]', '-c:a', 'pcm_s16le', sound]);
    encode({ frames, sound, out: name, fps: FPS, seconds: SECONDS });
    // For the weekly score sheet: what was made, to match with YouTube's figures.
    series.record(OUT, name, story, { kind: 'lapse', hook: 'tell', sidecar: false });
  }
  fs.rmSync(frames, { recursive: true, force: true });
  return name;
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
