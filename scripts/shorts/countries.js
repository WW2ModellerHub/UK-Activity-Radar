#!/usr/bin/env node
// "A month of trains, country by country": what a month's rail travel costs
// across Europe, and then in Britain. The prices, with where each came from,
// are in countries-prices.json; check them again before making it again.
// The map (countries-map.json) is Natural Earth, public domain, with our own
// lines for Britain: countries_map.py builds it.
//   node scripts/shorts/countries.js --out shorts-output [--stills]
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('@playwright/test');
const { encode } = require('./encode.js');
const { soundArgs, added } = require('./sound.js');
const { plan, SECONDS } = require('./countries-plan.js');

const option = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > -1 ? process.argv[i + 1] : fallback; };
const OUT = path.resolve(option('out', 'shorts-output'));
const STILLS = process.argv.includes('--stills');
const FPS = 60, PAGES = 4;

// A whoosh as the map sets off, a swish as each price lands, the clock for
// the last three seconds, and the bell on Britain's price.
function cues(P) {
  const dir = path.join(__dirname, 'sounds'), file = (n) => path.join(dir, `${n}.opus`), music = added('music');
  const out = [music ? { name: 'music', src: music, at: 0, gain: 0.22, loop: true }
    : { name: 'hum', src: `aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.06*sin(2*PI*110.5*t)+0.03*sin(2*PI*164.8*t)':d=${P.seconds}:s=44100`, lavfi: true, at: 0, gain: 1 }];
  out.push({ name: 'open', src: file('ding'), at: 0.02, gain: 0.45 });
  P.slides.slice(1).forEach((s) => out.push({ name: 'swish', src: file('swish'), at: s.start, gain: 0.45 }));
  for (const n of [3, 2, 1]) out.push({ name: 'tick', src: file('tick'), at: P.uk - n, gain: 3.2 });
  out.push({ name: 'whoosh', src: file('whoosh'), at: P.uk + 0.75, gain: 0.55 });
  out.push({ name: 'ding', src: file('ding'), at: P.uk + 1.05, gain: 0.9 }, { name: 'ding', src: file('ding'), at: P.pass + 0.55, gain: 0.7 });
  out.push({ name: 'whoosh', src: file('whoosh'), at: P.seconds - 1.3, gain: 0.35 });
  return out;
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const read = (f) => fs.readFileSync(path.join(__dirname, f), 'utf8');
  const P = plan(JSON.parse(read('countries-prices.json'))), geo = JSON.parse(read('countries-map.json'));
  const frames = fs.mkdtempSync(path.join(OUT, '.frames-'));
  const stills = option('at') ? option('at').split(',').map(Number) : [0, 1.7, 3.4, 5.3, 7.1, 9.2, 9.9, 10.6, 12.6, 13.6, 15.6, 16.6];
  const times = STILLS ? stills : [...Array(SECONDS * FPS).keys()].map((f) => f / FPS);
  // Several browsers, each filming its own share of the frames in order.
  await Promise.all([...Array(PAGES).keys()].map(async (n) => {
    const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
    try {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => { console.error(e); process.exitCode = 1; });
      await page.route('http://shorts.local/**', (r) => {
        const f = new URL(r.request().url()).pathname === '/plan.js' ? 'countries-plan.js' : 'countries.html';
        return r.fulfill({ contentType: f.endsWith('.js') ? 'text/javascript' : 'text/html; charset=utf-8', body: read(f) });
      });
      await page.goto('http://shorts.local/');
      await page.evaluate(([p, g]) => window.setup(p, g), [P, geo]);
      const size = Math.ceil(times.length / PAGES);
      for (let i = n * size; i < Math.min(times.length, (n + 1) * size); i += 1) {
        await page.evaluate((t) => { window.render(t); return new Promise((ok) => requestAnimationFrame(() => ok())); }, times[i]);
        await page.screenshot({ path: path.join(frames, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 94 });
      }
    } finally { await browser.close(); }
  }));
  const name = path.join(OUT, `month-of-trains-by-country${STILLS ? '-stills.jpg' : '.mp4'}`);
  if (STILLS) execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', `scale=${option('w', '432')}:-1,tile=${Math.min(6, times.length)}x${Math.ceil(times.length / 6)}`, '-frames:v', '1', name]);
  else {
    const sound = path.join(frames, 'sound.wav');
    execFileSync('ffmpeg', soundArgs(cues(P), SECONDS, sound));
    encode({ frames, sound, out: name, fps: FPS, seconds: SECONDS, fade: false });   // it already ends where it begins
  }
  fs.rmSync(frames, { recursive: true, force: true });
  console.log(`saved ${name}`);
}
main().catch((e) => { console.error(e); process.exit(1); });
