#!/usr/bin/env node
// Satellite Shorts, 13 seconds each, from real orbits: they sell the "Live satellite map" stream.
//
//   node scripts/shorts/space.js --story iss        # the next pass anyone in Britain can see (post it the evening before)
//   node scripts/shorts/space.js --story starlink   # how many Starlinks are over the UK, then all of them
//
// Needs ffmpeg and Playwright's Chromium. The orbits are prototypes/above-you/sats.csv: for the Space
// Station use a list no more than a day or two old (the stream keeps one in prototypes/above-you/cache).
// Writes shorts-output/<story>.mp4.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { soundArgs } = require('./sound.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 13, PAGES = 4;
const arg = (name, or) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : or; };
const story = arg('story', 'iss'), at = arg('at', new Date().toISOString()), out = path.resolve(arg('out', 'shorts-output'));
if (!['iss', 'starlink'].includes(story)) throw new Error('--story is iss or starlink');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };
const own = (name) => path.join(__dirname, 'sounds', `${name}.opus`);
const pad = "aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.06*sin(2*PI*110.5*t)+0.04*sin(2*PI*164.8*t)+0.03*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*0.5*t))':d=13:s=44100";
const hum = { name: 'hum', src: pad, lavfi: true, at: 0, gain: 1 };
const SOUNDS = {
  iss: [hum, { name: 'whoosh', src: own('whoosh'), at: 2.9, gain: 0.55 }, { name: 'ding', src: own('ding'), at: 4.75, gain: 0.9 }, { name: 'swish', src: own('swish'), at: 8.9, gain: 0.5 }],
  starlink: [hum, ...[0.6, 1.6, 2.6].map((t) => ({ name: 'tick', src: own('tick'), at: t, gain: 3.2 })), { name: 'ding', src: own('ding'), at: 3.6, gain: 0.9 },
    { name: 'whoosh', src: own('whoosh'), at: 6.9, gain: 0.6 }, { name: 'swish', src: own('swish'), at: 9.2, gain: 0.5 }],
};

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
      for (let i = n; i < frames; i += PAGES) {
        await page.evaluate((t) => window.render(t), i / FPS);
        await page.screenshot({ path: path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    const sound = path.join(work, 'sound.wav');
    execFileSync('ffmpeg', soundArgs(SOUNDS[story], SECONDS, sound));
    fs.mkdirSync(out, { recursive: true });
    console.log(encode({ frames: work, sound, out: path.join(out, `${story}.mp4`), fps: FPS, seconds: SECONDS }));
  } finally {
    await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
