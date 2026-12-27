#!/usr/bin/env node
// "How long does Britain's SHORTEST flight take?": a 26-second Short about Westray to Papa Westray, 1.7 miles, 53 seconds at its fastest.
//   node scripts/shorts/hop.js [--out DIR] [--stills 0,5,14]
// orkney.json is the islands' outline (Ordnance Survey, OGL v3.0, from github.com/martinjc/UK-GeoJSON).
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { soundArgs } = require('./sound.js');
const { music } = require('./tune.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 26, PAGES = 4;
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : null; };
const out = path.resolve(arg('out') || 'shorts-output'), stills = arg('stills');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'hop-')), browser = await chromium.launch();
  const times = stills ? stills.split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => console.error(e.message));
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/hop.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      if (arg('cover')) {                                       // the thumbnail: node hop.js --cover OUT.jpg --stills 0
        await page.evaluate(() => {
          window.render(13.9); document.querySelectorAll('#board,#clock,#says,#src,.card').forEach((e) => e.remove());
          const h = document.querySelector('h1'); h.style.cssText = 'left:56px;right:0;font-size:128px;line-height:.95;letter-spacing:-.06em'; h.innerHTML = 'Is this the<br><em>QUICKEST</em> flight<br>in history?';
          document.body.insertAdjacentHTML('beforeend', '<div style="position:absolute;left:56px;right:56px;top:1400px;background:#ffd166;color:#0c1a26;border-radius:34px;padding:30px 20px 40px;font-size:112px;line-height:1;font-weight:900;letter-spacing:-.05em;text-align:center">Only 1.7 miles</div>');
        });
        await page.screenshot({ path: path.resolve(arg('cover')), type: 'jpeg', quality: 94 }); return;
      }
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills) return;
    const sound = path.join(work, 'sound.wav'), tune = path.join(work, 'tune.wav'); music(tune, SECONDS, 21.4);
    // Soft bells: the opening, each wrong guess, the answer, the question.
    const bell = { name: 'bell', src: "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true };
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: 1 }, ...[[0, 0.7], [2.4, 0.35], [4.5, 0.35], [6.5, 0.35], [11.6, 0.4], [16.2, 1], [17.9, 0.6], [21.5, 0.4]].map(([at, gain]) => ({ ...bell, at, gain }))], SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'hop.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
