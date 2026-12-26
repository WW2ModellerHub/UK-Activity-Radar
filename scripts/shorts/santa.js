#!/usr/bin/env node
// "Which UK town does Santa visit last?": 30 seconds, for the days before Christmas.
//
//   node scripts/shorts/santa.js            # shorts-output/santa.mp4
//   node scripts/shorts/santa.js --times    # "REVEALED: what time Santa reaches your town", santa-times.html, 24 seconds
//   node scripts/shorts/santa.js --cover    # its cover
//
// Needs ffmpeg and Playwright's Chromium. The picture is santa.html. The music is Jingle Bells
// (1857, out of copyright), played here on a made-up music box: 16 bars, so it loops with the film.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { chromium } = require('playwright');
const { jingle } = require('./jingle.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, PAGES = 4;
const TIMES = process.argv.includes('--times'), NAME = TIMES ? 'santa-times' : 'santa', SECONDS = TIMES ? 24 : 30;
const at = process.argv.indexOf('--out'), out = path.resolve(at > 0 ? process.argv[at + 1] : 'shorts-output');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'santa-')), browser = await chromium.launch();
  if (process.argv.includes('--cover')) { // santa-times only: the picture for the Short's cover
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/santa-times.html`);
    await page.evaluate(() => window.ready); await page.evaluate(() => window.cover());
    fs.mkdirSync(out, { recursive: true }); await page.screenshot({ path: path.join(out, 'santa-times-cover.jpg'), type: 'jpeg', quality: 95 });
    await browser.close(); server.close(); return;
  }
  const stills = process.argv.indexOf('--stills');
  const times = stills > 0 ? process.argv[stills + 1].split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: PAGES }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/${NAME}.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills > 0 ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills > 0) return;
    const sound = path.join(work, 'sound.wav'); jingle(sound, SECONDS);
    console.log(encode({ frames: work, sound, out: path.join(out, `${NAME}.mp4`), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
