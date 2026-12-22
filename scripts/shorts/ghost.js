#!/usr/bin/env node
// "Unidentified aircraft": a blip with no name, height or speed that turns up
// in one place after another, filmed from one of our own recordings with every
// real plane flying past it (lapse.js makes the recordings).
//   node scripts/shorts/ghost.js --from FILE.ndjson --out shorts-output [--stills]
//
// The words claim only what the recording shows: how many places, over how
// long, and the average speed if it were one aircraft flying straight between
// them. Most likely it is a real plane that does not share its position, put
// where the ground receiver that heard it is (tv.unidentified): the pinned
// comment says so.
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { post, asText, AIRCRAFT } = require('./post.js');

// The speed stays up for two and a half seconds, a line at a time: the number,
// then Concorde (with its double boom), then the question.
const SECONDS = 7.95, JUMPS = 1.7, SPEED = 4.9, BACK = 7.4, SLOW = 42, CONCORDE = SPEED + 0.65, ASK = SPEED + 1.3;
const TIMES = { seconds: SECONDS, jumps: JUMPS, speed: SPEED, back: BACK, concorde: CONCORDE, ask: ASK };
const miles = (a, b) => {
  const r = Math.PI / 180, h = Math.sin(((b[0] - a[0]) * r) / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(((b[1] - a[1]) * r) / 2) ** 2;
  return 3958.8 * 2 * Math.asin(Math.sqrt(h));
};
// A plane we know nothing about: no callsign, height or speed.
const nameless = (r) => r[0] === 'a' && (r[4] === 'u' || /^special aircraft\b/i.test(r[5] || '')) && r[6] == null && r[7] == null;

// What the film needs from a recording's readings ([{ t (ms), rows }]).
function story(readings) {
  const t0 = readings[0].t, at = (d) => (d.t - t0) / 1000, places = [], planes = new Map();
  for (const d of readings) {
    const blips = d.rows.filter(nameless);
    if (blips.length > 1) throw new Error('more than one nameless blip at once: not one thing moving about');
    const b = blips[0], last = places[places.length - 1];
    if (b && (!last || b[1] !== last.lat || b[2] !== last.lon)) places.push({ lat: b[1], lon: b[2], from: at(d), to: at(d) });
    else if (b) last.to = at(d);
    for (const r of d.rows) {
      if (r[0] !== 'a' || nameless(r) || !(r[7] > 60)) continue;
      if (!planes.has(r[5])) planes.set(r[5], []);
      planes.get(r[5]).push([Math.round(at(d)), r[1], r[2]]);
    }
  }
  if (places.length < 5) throw new Error('no jumping blip in this recording');
  const flown = places.slice(1).reduce((sum, p, i) => sum + miles([places[i].lat, places[i].lon], [p.lat, p.lon]), 0);
  const minutes = (places[places.length - 1].from - places[0].from) / 60;
  // The first reading can be up to five minutes old, so the speed is worked out over five minutes more, and rounded down.
  const mph = Math.floor((flown / (minutes + 5)) * 60 / 10) * 10;
  return { started: t0, places, planes: [...planes].map(([name, track]) => ({ name, track })), miles: Math.round(flown), minutes: Math.round(minutes), mph, end: at(readings[readings.length - 1]) };
}

// Recording seconds at film second t: slow, then the whole morning in 3.4 seconds, then slow.
function recorded(S, t) {
  const last = S.places[S.places.length - 1].from + 25, k = Math.max(0, Math.min(1, (t - JUMPS) / (SPEED - 0.15 - JUMPS)));
  return SLOW * t + (last - SLOW * (SPEED - 0.15)) * (0.45 * k + 0.55 * k * k * (3 - 2 * k));
}

function cues(S) {
  const dir = path.join(__dirname, 'sounds'), file = (n) => path.join(dir, `${n}.opus`), out = [];
  const hum = `aevalsrc='0.11*sin(2*PI*49*t)*(0.6+0.4*sin(2*PI*0.4*t))+0.05*sin(2*PI*98.4*t)+0.03*sin(2*PI*147*t)':d=${SECONDS}:s=44100`;
  const ping = (f, d) => `aevalsrc='0.5*sin(2*PI*${f}*t)*exp(-${d}*t)':d=0.9:s=44100`;
  const thump = "aevalsrc='0.9*sin(2*PI*(52*t+18*(1-exp(-18*t))))*exp(-7*t)':d=0.8:s=44100";
  out.push({ name: 'hum', src: hum, lavfi: true, at: 0, gain: 1 });
  for (const t of [0.03, 0.85]) out.push({ name: 'ping', src: ping(1150, 6), lavfi: true, at: t, gain: 0.8 });
  let t = JUMPS;
  S.places.slice(1).forEach((p, i) => { while (recorded(S, t) < p.from) t += 1 / 240; out.push({ name: 'ping', src: ping(900 + i * 22, 22), lavfi: true, at: t, gain: 0.5 }); });
  out.push({ name: 'swish', src: file('swish'), at: JUMPS - 0.1, gain: 0.4 }, { name: 'thump', src: thump, lavfi: true, at: SPEED, gain: 1 }, { name: 'ding', src: file('ding'), at: ASK, gain: 0.5 });
  for (const [t, gain] of [[CONCORDE, 0.95], [CONCORDE + 0.13, 0.8]]) out.push({ name: 'boom', src: thump, lavfi: true, at: t, gain });
  out.push({ name: 'whoosh', src: file('whoosh'), at: BACK - 0.45, gain: 0.3 });
  return out;
}

// The words it is posted with, in the layout every video uses.
function words(S) {
  const day = new Date(S.started).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', timeZone: 'Europe/London' });
  return post({
    title: `What is this unidentified aircraft? 👀 ${S.places.length} places in ${S.minutes} minutes`,
    hook: `An aircraft with no name, height or speed turned up in ${S.places.length} places in ${S.minutes} minutes`,
    seeing: `You're watching our live map on ${day}, sped up, with every other plane in green`,
    learn: ['What a plane that hides its name looks like on a flight tracker', `Why it would have to fly at over ${S.mph.toLocaleString('en-GB')} mph to be in all of them`, 'What it most likely was: see the pinned comment'],
    subjects: ['planes'], topics: ['#UnidentifiedAircraft'], tags: ['unidentified aircraft', 'mystery plane', 'ghost plane', 'military aircraft', 'concorde'],
    data: `Aircraft: ${AIRCRAFT}. Map: Natural Earth`,
  });
}
const PINNED = "Plane or ghost? 👇 Our best answer: a real plane in the wrong places. It's marked military and wasn't sharing where it was, so the map most likely used the rough area of whichever receiver on the ground heard it. Each time a different one picked it up, it \"jumped\". Got a better theory?";

async function main() {
  const { chromium } = require('@playwright/test');
  const { encode } = require('./encode.js');
  const { soundArgs } = require('./sound.js');
  const option = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > -1 ? process.argv[i + 1] : fallback; };
  const from = option('from'), OUT = path.resolve(option('out', 'shorts-output')), STILLS = process.argv.includes('--stills');
  if (!from) { console.error('--from a recording (.ndjson from lapse.js)'); process.exit(2); }
  fs.mkdirSync(OUT, { recursive: true });
  const readings = fs.readFileSync(from, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)).filter((d) => d.t && d.rows);
  const S = story(readings);
  console.log(`${S.places.length} places, ${S.miles} miles, ${S.minutes} minutes: over ${S.mph} mph`);
  const FPS = 60, PAGES = 4, frames = fs.mkdtempSync(path.join(OUT, '.frames-')), geo = JSON.parse(fs.readFileSync(path.join(__dirname, 'countries-map.json'), 'utf8'));
  const land = [...geo.land, ...Object.values(geo.countries)];
  const film = [...Array(Math.round(SECONDS * FPS)).keys()].map((f) => { const t = f / FPS; return [t, recorded(S, t)]; });
  const times = STILLS ? [0, 0.7, 1.3, 1.9, 2.5, 3.4, 4.4, 5.2, 5.8, 6.8, 7.6, 7.9].map((t) => film[Math.round(t * FPS)]) : film;
  await Promise.all([...Array(PAGES).keys()].map(async (n) => {
    const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
    try {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => { console.error(e); process.exitCode = 1; });
      await page.route('http://shorts.local/**', (r) => {
        const script = new URL(r.request().url()).pathname === '/plan.js';
        return r.fulfill({ contentType: script ? 'text/javascript' : 'text/html; charset=utf-8', body: fs.readFileSync(path.join(__dirname, script ? 'countries-plan.js' : 'ghost.html'), 'utf8') });
      });
      await page.goto('http://shorts.local/');
      await page.evaluate(([s, l, w]) => window.setup(s, l, w), [S, land, TIMES]);
      const size = Math.ceil(times.length / PAGES);
      for (let i = n * size; i < Math.min(times.length, (n + 1) * size); i += 1) {
        await page.evaluate(([t, r]) => { window.render(t, r); return new Promise((ok) => requestAnimationFrame(() => ok())); }, times[i]);
        await page.screenshot({ path: path.join(frames, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 94 });
      }
    } finally { await browser.close(); }
  }));
  const name = path.join(OUT, `unidentified-aircraft${STILLS ? '-stills.jpg' : '.mp4'}`);
  if (STILLS) execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', 'scale=432:-1,tile=6x2', '-frames:v', '1', name]);
  else {
    const sound = path.join(frames, 'sound.wav');
    execFileSync('ffmpeg', soundArgs(cues(S), SECONDS, sound));
    encode({ frames, sound, out: name, fps: FPS, seconds: SECONDS, fade: false });   // it already ends where it begins
    fs.writeFileSync(name.replace(/\.mp4$/, '.txt'), asText(words(S), PINNED));
  }
  fs.rmSync(frames, { recursive: true, force: true });
  console.log(`saved ${name}`);
}

if (require.main === module) main().catch((e) => { console.error(e); process.exit(1); });
module.exports = { story, recorded, miles, cues, words, SECONDS, TIMES };
