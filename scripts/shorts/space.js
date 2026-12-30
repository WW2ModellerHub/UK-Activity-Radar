#!/usr/bin/env node
// Satellite Shorts, 13 to 20 seconds each, from real orbits: they sell the "Live satellite map" stream.
//
//   node scripts/shorts/space.js --story iss        # the next pass anyone in Britain can see (post it the evening before)
//   node scripts/shorts/space.js --story starlink   # how many Starlinks are over the UK, then all of them
//   node scripts/shorts/space.js --story umbrella  # China's new radar satellite (taijing.json) and its nightly passes
//   node scripts/shorts/space.js --story drive     # driving straight up at 70 mph, past every satellite at its real height
//   node scripts/shorts/space.js --story dish      # how Starlink internet works: the dish changing satellite, and why low is quick
//   node scripts/shorts/space.js --story signal    # what if Santa loses his internet? The North Pole to London, for Christmas Eve
//   node scripts/shorts/space.js --story worth     # is Starlink worth the money? One house, and every Starlink that passes it in a day
//
// Needs ffmpeg and Playwright's Chromium. The orbits are prototypes/above-you/sats.csv: for the Space
// Station use a list no more than a day or two old (the stream keeps one in prototypes/above-you/cache).
// Writes shorts-output/<story>.mp4.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { soundArgs } = require('./sound.js');
const { music } = require('./tune.js');
const { jingle } = require('./jingle.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, PAGES = 4;
const arg = (name, or) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : or; };
const story = arg('story', 'iss'), at = arg('at', new Date().toISOString()), out = path.resolve(arg('out', 'shorts-output'));
const SECONDS = { iss: 13, starlink: 13, umbrella: 16, drive: 20, dish: 18, signal: 18, worth: 32 }[story];
if (!SECONDS) throw new Error('--story is iss, starlink, umbrella, drive, dish, signal or worth');
const stills = arg('stills', '').split(',').filter(Boolean).map(Number); // seconds: check frames, no video
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };
const own = (name) => path.join(__dirname, 'sounds', `${name}.opus`);
// A soft, slowly swelling chord.
const pad = `aevalsrc='${[110, 164.8, 220, 277.2, 329.6].map((f, i) => `${(0.09 / (1 + i * 0.35)).toFixed(3)}*sin(2*PI*${f}*t)*(0.65+0.35*sin(2*PI*${(0.11 + i * 0.04).toFixed(2)}*t+${i}))`).join('+')}':d=13:s=44100`;
const hum = { name: 'hum', src: pad, lavfi: true, at: 0, gain: 1 };
// No ticks, whoosh or swish: they sounded like a chop.
// A soft bell as the Space Station reaches the top of its arc.
const bell = { name: 'bell', src: "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true, gain: 0.4 };
const SOUNDS = {
  iss: [hum, { name: 'ding', src: own('ding'), at: 4.75, gain: 0.7 }, { ...bell, at: 6.23 }],
  starlink: [hum, { name: 'ding', src: own('ding'), at: 3.6, gain: 0.7 }],
  umbrella: [{ ...bell, at: 0 }, ...[7.3, 8.6, 9.9].map((t) => ({ ...bell, at: t }))],
  drive: [0, 3.6, 7.2, 13, 15.6].map((t) => ({ ...bell, at: t })),
  dish: [0, 1.5, 3, 4.5, 6, 7.5].map((t, i) => ({ ...bell, at: t, gain: i ? 0.25 : 0.4 })),
  worth: [[0, 0.6], [5.4, 0.5], [8.4, 0.3], [13.4, 0.7], [17.2, 0.4], [22.4, 0.6], [24.2, 0.8], [28, 0.4]].map(([t, gain]) => ({ ...bell, at: t, gain })),
  signal: [0, 6.6, 14.6].map((t) => ({ ...bell, at: t, gain: 0.5 })),
};
const TUNES = { umbrella: 11, drive: 16, dish: 14, worth: 28 }; // with the tune, and when its end card comes in

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'space-')), browser = await chromium.launch();
  try {
    const frames = FPS * SECONDS;
    await Promise.all(Array.from({ length: PAGES }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (error) => { throw error; });
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/space.html?story=${story}&at=${encodeURIComponent(at)}`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      if (info.peak) SOUNDS.iss.find((s) => s.name === 'bell').at = info.peak;
      if (stills.length) {
        fs.mkdirSync(out, { recursive: true });
        for (const t of stills.filter((_, i) => i % PAGES === n)) {
          await page.evaluate((x) => window.render(x), t);
          await page.screenshot({ path: path.join(out, `still-${t}.jpg`), type: 'jpeg', quality: 90 });
        }
        return;
      }
      for (let i = n; i < frames; i += PAGES) {
        await page.evaluate((t) => window.render(t), i / FPS);
        await page.screenshot({ path: path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills.length) return;
    const sound = path.join(work, 'sound.wav');
    if (story === 'signal') { const tune = path.join(work, 'tune.wav'); jingle(tune, SECONDS, 8); SOUNDS.signal.unshift({ name: 'tune', src: tune, at: 0, gain: 1 }); }
    if (TUNES[story]) { const tune = path.join(work, 'tune.wav'); music(tune, SECONDS, TUNES[story]); SOUNDS[story].unshift({ name: 'tune', src: tune, at: 0, gain: 1 }); }
    execFileSync('ffmpeg', soundArgs(SOUNDS[story], SECONDS, sound));
    fs.mkdirSync(out, { recursive: true });
    console.log(encode({ frames: work, sound, out: path.join(out, `${story}.mp4`), fps: FPS, seconds: SECONDS }));
  } finally {
    await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
