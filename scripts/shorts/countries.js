#!/usr/bin/env node
// "A month of trains, country by country": what a month's rail travel costs
// across Europe, and then in Britain. The prices, with where each came from,
// are in countries-prices.json; check them again before making it again.
// The map (countries-map.json) is Natural Earth, public domain, with our own
// lines for Britain: countries_map.py builds it.
//   node scripts/shorts/countries.js --out shorts-output [--cut quick|full] [--stills]
// quick (the default): 7 seconds, all of Germany against one line in Britain.
// full: 18 seconds, six countries.
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('@playwright/test');
const { encode } = require('./encode.js');
const { soundArgs, added } = require('./sound.js');
const { plan, quick, pounds } = require('./countries-plan.js');
const { post, asText } = require('./post.js');

const option = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > -1 ? process.argv[i + 1] : fallback; };
const OUT = path.resolve(option('out', 'shorts-output'));
const STILLS = process.argv.includes('--stills');
const CUT = option('cut', 'quick');
if (!['quick', 'full'].includes(CUT)) { console.error('--cut is quick or full'); process.exit(2); }
const FPS = 60, PAGES = 4;

// A whoosh as the map sets off, a swish as each price lands, the clock for
// the last three seconds, and the bell on Britain's price.
function cues(P) {
  const dir = path.join(__dirname, 'sounds'), file = (n) => path.join(dir, `${n}.opus`), music = added('music');
  const out = [music ? { name: 'music', src: music, at: 0, gain: 0.22, loop: true }
    : { name: 'hum', src: `aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.06*sin(2*PI*110.5*t)+0.03*sin(2*PI*164.8*t)':d=${P.seconds}:s=44100`, lavfi: true, at: 0, gain: 1 }];
  out.push({ name: 'open', src: file('ding'), at: 0.02, gain: 0.45 });
  if (P.bar === false) {
    // The quick cut: a whoosh across, a thump and the bell as each number lands.
    const thump = "aevalsrc='0.9*sin(2*PI*(52*t+18*(1-exp(-18*t))))*exp(-7*t)':d=0.8:s=44100";
    out.push({ name: 'whoosh', src: file('whoosh'), at: P.uk - 0.4, gain: 0.6 }, { name: 'thump', src: thump, lavfi: true, at: P.uk + 0.38, gain: 0.9 }, { name: 'ding', src: file('ding'), at: P.uk + 0.4, gain: 0.8 });
    out.push({ name: 'swish', src: file('swish'), at: P.pass - 0.15, gain: 0.5 }, { name: 'thump', src: thump, lavfi: true, at: P.pass + 0.05, gain: 0.9 });
    P.slides[2].label && [...Array(10).keys()].forEach((n) => out.push({ name: 'tick', src: file('tick'), at: P.pass + 0.2 + n * 0.06, gain: 1.6 }));
    out.push({ name: 'whoosh', src: file('whoosh'), at: P.seconds - 1, gain: 0.35 });
    return out;
  }
  P.slides.slice(1).forEach((s) => out.push({ name: 'swish', src: file('swish'), at: s.start, gain: 0.45 }));
  for (const n of [3, 2, 1]) out.push({ name: 'tick', src: file('tick'), at: P.uk - n, gain: 3.2 });
  out.push({ name: 'whoosh', src: file('whoosh'), at: P.uk + 0.75, gain: 0.55 });
  out.push({ name: 'ding', src: file('ding'), at: P.uk + 1.05, gain: 0.9 }, { name: 'ding', src: file('ding'), at: P.pass + 0.55, gain: 0.7 });
  out.push({ name: 'whoosh', src: file('whoosh'), at: P.seconds - 1.3, gain: 0.35 });
  return out;
}

// The words it is posted with, in the layout every video uses.
function words(prices, cut) {
  const de = prices.countries.find((c) => c.key === 'DE'), gb = prices.britain, all = pounds(de.eur, prices.eur_per_gbp);
  const checked = new Date(`${prices.checked}T12:00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
  return post({
    title: `Why does one British train line cost ${Math.floor(gb.gbp / all)} times all of Germany? 🚆`,
    hook: `£${all} a month gets you every local train in Germany; £${gb.gbp} gets you Reading to London`,
    seeing: cut === 'full' ? "You're watching what a month of trains costs, country by country" : "You're watching all of Germany's railway next to one line in Britain",
    learn: [`What Germany's ticket covers: ${de.covers.toLowerCase()}, not the fast ICE trains`, 'What a monthly season ticket costs from Reading to London, standard class', 'How many Germanys that would buy'],
    subjects: ['trains'], topics: ['#TrainFares'], tags: ['train fares', 'uk train fares', 'train prices', 'season ticket', 'cost of living', 'deutschlandticket', 'germany trains', 'commuting'],
    data: `Prices checked ${checked} at €${prices.eur_per_gbp} to £1. ${de.note}. Map: Natural Earth`,
  });
}
const PINNED = "What's your monthly train ticket, and which route? The most expensive one gets the next video.";

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const read = (f) => fs.readFileSync(path.join(__dirname, f), 'utf8');
  const P = (CUT === 'quick' ? quick : plan)(JSON.parse(read('countries-prices.json'))), geo = JSON.parse(read('countries-map.json'));
  const frames = fs.mkdtempSync(path.join(OUT, '.frames-'));
  const stills = option('at') ? option('at').split(',').map(Number) : (CUT === 'quick' ? [0, 0.35, 0.8, 1.3, 1.9, 2.3, 2.8, 3.8, 4.6, 5.4, 6.4, 6.9] : [0, 1.7, 3.4, 5.3, 7.1, 9.2, 9.9, 10.6, 12.6, 13.6, 15.6, 16.6]);
  const times = STILLS ? stills : [...Array(P.seconds * FPS).keys()].map((f) => f / FPS);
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
  const name = path.join(OUT, `month-of-trains-${CUT}${STILLS ? '-stills.jpg' : '.mp4'}`);
  if (STILLS) execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', `scale=${option('w', '432')}:-1,tile=${Math.min(6, times.length)}x${Math.ceil(times.length / 6)}`, '-frames:v', '1', name]);
  else {
    const sound = path.join(frames, 'sound.wav');
    execFileSync('ffmpeg', soundArgs(cues(P), P.seconds, sound));
    encode({ frames, sound, out: name, fps: FPS, seconds: P.seconds, fade: false });   // it already ends where it begins
    fs.writeFileSync(name.replace(/\.mp4$/, '.txt'), asText(words(JSON.parse(read('countries-prices.json')), CUT), PINNED));
  }
  fs.rmSync(frames, { recursive: true, force: true });
  console.log(`saved ${name}`);
}
if (require.main === module) main().catch((e) => { console.error(e); process.exit(1); });
module.exports = { words };
