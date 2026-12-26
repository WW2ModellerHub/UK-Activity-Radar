#!/usr/bin/env node
// "When does Britain's last train stop on Christmas Eve?": a 30-second Short from a whole evening of real trains.
//
//   node scripts/shorts/last-train.js                 # shorts-output/last-train.mp4
//   node scripts/shorts/last-train.js --stills 0,5,14 # check frames, no video
//
// Needs ffmpeg and Playwright's Chromium. The picture is last-train.html; the tune is made by tune.js.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { chromium } = require('playwright');
const { execFileSync } = require('node:child_process');
const { soundArgs } = require('./sound.js');
const { music } = require('./tune.js');
const { encode } = require('./encode.js');
const { trains, smooth } = require('./last-train-data.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 30, PAGES = 4;
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : null; };
const out = path.resolve(arg('out') || 'shorts-output'), stills = arg('stills');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

(async () => {
  const data = JSON.stringify(smooth(trains('christmas-eve'), Date.parse('2026-12-24T18:00:00Z')));
  const server = http.createServer((q, a) => {
    if (q.url === '/trains.json') { a.writeHead(200, { 'Content-Type': 'application/json' }); a.end(data); return; }
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'last-train-')), browser = await chromium.launch();
  const times = stills ? stills.split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => console.error(e.message));
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/last-train.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills) return;
    const sound = path.join(work, 'sound.wav'), tune = path.join(work, 'tune.wav'); music(tune, SECONDS, 26);
    // Soft bells: the opening, the last train stopping, each message, the question.
    const bell = { name: 'bell', src: "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true };
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: 1 }, ...[[0, 0.7], [16.4, 0.8], [21.2, 0.3], [22, 0.3], [22.9, 0.3], [23.7, 0.3], [26.5, 0.4]].map(([at, gain]) => ({ ...bell, at, gain }))], SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'last-train.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
