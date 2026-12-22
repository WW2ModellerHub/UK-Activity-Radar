#!/usr/bin/env node
// "Why are British trains so slow?": five trains race London to Edinburgh at top speed. 26 seconds.
//
//   node scripts/shorts/race.js             # shorts-output/race.mp4
//
// Needs ffmpeg and Playwright's Chromium. The picture is race.html.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { chromium } = require('playwright');
const { execFileSync } = require('node:child_process');
const { soundArgs } = require('./sound.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 26, PAGES = 4;
const at = process.argv.indexOf('--out'), out = path.resolve(at > 0 ? process.argv[at + 1] : 'shorts-output');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

// A soft chord that slowly swells, and a bell as each train arrives: nothing sharp.
const pad = `aevalsrc='${[110, 164.8, 220, 277.2, 329.6].map((f, i) => `${(0.09 / (1 + i * 0.35)).toFixed(3)}*sin(2*PI*${f}*t)*(0.65+0.35*sin(2*PI*${(0.11 + i * 0.04).toFixed(2)}*t+${i}))`).join('+')}':d=${SECONDS}:s=44100`;
const bell = (at, f) => ({ name: 'bell', src: `aevalsrc='(0.5*sin(2*PI*${f}*t)+0.2*sin(2*PI*${f * 1.5}*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100`, lavfi: true, at, gain: 0.45 });

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'race-')), browser = await chromium.launch();
  const stills = process.argv.indexOf('--stills');
  const times = stills > 0 ? process.argv[stills + 1].split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  let arrive = [];
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: PAGES }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/race.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) { console.log(JSON.stringify(info)); arrive = info.arrive.map((r) => r[2]); }
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills > 0 ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills > 0) return;
    const sound = path.join(work, 'sound.wav'); 
    const cues = [{ name: 'hum', src: pad, lavfi: true, at: 0, gain: 1 }, ...arrive.slice(0, 4).map((t, i) => bell(t, [880, 740, 659.3, 554.4][i]))];
    execFileSync('ffmpeg', soundArgs(cues, SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'race.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
