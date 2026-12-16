#!/usr/bin/env node
// Time-lapse and ride-along (POV) Shorts, made from live positions recorded
// here: real movements, sped up, never made up.
//
//   node scripts/shorts/lapse.js --mode gb --minutes 120 --every 20     # all of Britain, 2 hours in 30 s
//   node scripts/shorts/lapse.js --mode pov --minutes 20                # ride along with a fast express
//   node scripts/shorts/lapse.js --mode pov --follow 1S23 --minutes 20  # ...this train (or a plane's callsign)
//   node scripts/shorts/lapse.js --from shorts-output/xxx.ndjson        # film a recording again
//
// gb:  every train and plane in Britain, with trails, a running clock, the
//      counts and a chart of trains running. Best over a change: 04:30-08:30
//      (Britain wakes up), 16:00-19:00 (rush hour), 22:00-02:00 (it sleeps).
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

const GB = 'w=-8&s=49.8&e=2&n=61';
const HEADCODE = /^\d[A-Z]\d{2}$/;
const km = (a, b) => {
  const r = Math.PI / 180, x = (b[1] - a[1]) * r * Math.cos(((a[0] + b[0]) / 2) * r), y = (b[0] - a[0]) * r;
  return 6371 * Math.hypot(x, y);
};
const round = (row) => row.map((v, i) => (i === 1 || i === 2 ? Math.round(v * 1000) / 1000 : v));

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
const hour = (ms) => Number(new Date(ms).toLocaleString('en-GB', { hour: 'numeric', hourCycle: 'h23', timeZone: 'Europe/London' }));

// Words for a whole-of-Britain time-lapse, from what happened in it.
function gbStory(samples) {
  const first = samples[0], last = samples[samples.length - 1];
  const hours = (last.t - first.t) / 3600000;
  // Whole hours only when it was near enough that: 95 minutes is not "2 hours".
  const minutes = Math.round(hours * 60), whole = Math.round(hours);
  const span = whole >= 1 && Math.abs(minutes - whole * 60) <= 10 ? `${whole} hour${whole > 1 ? 's' : ''}` : `${minutes} minutes`;
  const h = hour(first.t), fewer = last.trains < first.trains * 0.7, more = last.trains > first.trains * 1.3;
  const title = more && h >= 3 && h < 9 ? 'Watch Britain **wake up**'
    : fewer && (h >= 20 || h < 3) ? "Watch Britain's railway **go to sleep**"
      : h >= 15 && h < 19 ? 'Britain\'s **evening rush hour**'
        : `**${span}** of Britain on the move`;
  return {
    name: 'timelapse-britain',
    hook: { tag: `${span.toUpperCase()} IN 30 SECONDS`, title },
    hud: { kicker: 'Every train and plane, live data', title: `${hhmm(first.t)} to ${hhmm(last.t)}` },
    end: { title: 'Every train and plane in Britain', sub: 'Live, around the clock' },
  };
}

function gbStats(s) {
  const late = s.known ? Math.round(100 * s.late / s.known) : null;
  return [{ value: s.trains.toLocaleString('en-GB'), label: 'trains running' },
    { value: s.planes.toLocaleString('en-GB'), label: 'planes overhead' },
    { value: late === null ? '–' : `${late}%`, label: '5+ min late' }];
}

const title = (x) => String(x).toLowerCase().replace(/\b([a-z])/g, (c) => c.toUpperCase()).replace(/'S\b/g, "'s");

// Words for a ride-along, from the train or plane and its recorded path.
function povStory(follow, info, samples) {
  const first = samples.find((s) => s.me), last = [...samples].reverse().find((s) => s.me);
  const minutes = Math.round((last.t - first.t) / 60000);
  const plane = follow.kind === 'a';
  const route = info.origin && info.destination ? `${title(info.origin)} to ${title(info.destination)}` : '';
  return {
    name: `pov-${follow.id.toLowerCase()}`,
    hook: { tag: `POV · ${minutes} MINUTES IN 30 SECONDS`, title: `Ride along with **${follow.id}**` },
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
  if (header.mode === 'pov') smooth(samples);
  samples.forEach((s, i) => { s.stats = header.mode === 'pov' ? povStats(samples, i, header.follow) : gbStats(s); });
  return samples;
}

// A train's place is reported in steps, as it passes signals and stations,
// and then holds still: glide it between the places where it moved, so the
// ride is steady rather than a jump every minute.
// Feeds also repeat an older place now and then, so the train would flick
// back a few miles and forward again: only a fix that brings it nearer where
// the ride ends counts as a step forward.
const STEP_KM = 0.2;
function forward(fixes) {
  if (fixes.length < 2) return fixes;
  const end = fixes[fixes.length - 1].at;
  const keys = [fixes[0]];
  for (const f of fixes.slice(1)) {
    const last = keys[keys.length - 1];
    if (km(f.at, end) < km(last.at, end) - STEP_KM) keys.push(f);
  }
  const final = fixes[fixes.length - 1];
  if (keys[keys.length - 1] !== final && km(keys[keys.length - 1].at, final.at) < 0.05) keys[keys.length - 1] = final;
  return keys;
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
  const first = keys[0], lastKey = keys[keys.length - 1];
  for (let i = 0; i < first.i; i += 1) if (samples[i].me) samples[i].me = first.at;
  for (let i = lastKey.i; i < samples.length; i += 1) if (samples[i].me) samples[i].me = lastKey.at;
  for (let k = 0; k < keys.length - 1; k += 1) {
    const a = keys[k], b = keys[k + 1];
    for (let i = a.i; i < b.i; i += 1) {
      const f = (samples[i].t - a.t) / (b.t - a.t);
      samples[i].me = [a.at[0] + (b.at[0] - a.at[0]) * f, a.at[1] + (b.at[1] - a.at[1]) * f];
    }
  }
  let miles = 0;
  samples.forEach((s, i) => {
    const before = samples.slice(0, i).reverse().find((x) => x.me);
    if (s.me && before) miles += km(before.me, s.me) / 1.609;
    s.miles = miles;
  });
}

module.exports = { smooth, forward, findMe, fastest, gbStory, gbStats, povStory, povStats, prepare, km };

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
  const header = lines[0], samples = prepare(header, lines.slice(1));
  if (samples.length < 10) throw new Error(`only ${samples.length} readings: too few to film`);
  const story = header.mode === 'pov' ? povStory(header.follow, header.info || {}, samples) : gbStory(samples);
  if (header.mode === 'pov' && !samples.some((s) => s.me)) throw new Error('the followed one was never found');
  const recording = { mode: header.mode, follow: header.follow, story, samples: samples.map(({ meRow, ...s }) => s),
    speedup: Math.round((samples[samples.length - 1].t - samples[0].t) / 1000 / LAPSE) };
  const rails = header.mode === 'pov' ? await railAlong(get, samples.filter((s) => s.me).map((s) => s.me))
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
  const minutes = Number(option('minutes', mode === 'pov' ? 20 : 120));
  const every = Number(option('every', mode === 'pov' ? 10 : 20)) * 1000;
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
  const file = path.join(OUT, `${stamp}-${mode}${follow ? `-${follow.id}` : ''}.ndjson`);
  fs.writeFileSync(file, `${JSON.stringify({ mode, follow, info, started: Date.now() })}\n`);
  console.log(`recording to ${file}`);
  const end = Date.now() + minutes * 60000;
  let last = follow && follow.at, lost = 0;
  while (Date.now() < end) {
    const tick = Date.now();
    try {
      const box = mode === 'pov' ? `w=${last[1] - 1.2}&s=${last[0] - 0.6}&e=${last[1] + 1.2}&n=${last[0] + 0.6}` : GB;
      const rows = (await get(`/api/tv/positions?${box}&kinds=${mode === 'pov' ? follow.kind : 'ta'}`)).rows.map(round);
      if (mode === 'pov') {
        const me = findMe(rows, follow, last);
        if (me) { last = [me[1], me[2]]; lost = 0; } else if (++lost >= 12) { console.log('lost it: stopping'); break; }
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

async function film(page, story, OUT, LAPSE, stills) {
  const FPS = 30, SECONDS = LAPSE + 4;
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
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-framerate', String(FPS), '-i', path.join(frames, '%05d.jpg'), '-i', sound,
      '-vf', 'format=yuv420p', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', name]);
  }
  fs.rmSync(frames, { recursive: true, force: true });
  return name;
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
