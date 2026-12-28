#!/usr/bin/env node
// "Which UK town is FURTHEST from a train station?": a 32-second Short. Every light is a station; a ring grows from each town until it finds one.
//   node scripts/shorts/far.js [--out DIR] [--stills 0,5,14]
//   node scripts/shorts/far.js --town Leeds "52.9,-1.2"      # for replies
// Straight-line miles. Stations: stations.json (NaPTAN, Open Government Licence).
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { soundArgs } = require('./sound.js');
const { music } = require('./tune.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 32, PAGES = 4;
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : null; };
const out = path.resolve(arg('out') || 'shorts-output'), stills = arg('stills');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

// For replies: the nearest station to a town, in a straight line.
if (process.argv.includes('--town')) {
  const R = Math.PI / 180, mi = (a, b) => 7917.5 * Math.asin(Math.sqrt(Math.sin((b[0] - a[0]) * R / 2) ** 2 + Math.cos(a[0] * R) * Math.cos(b[0] * R) * Math.sin((b[1] - a[1]) * R / 2) ** 2));
  const { stations } = require('./stations.json'), towns = require('./santa-route.json');
  for (const want of process.argv.slice(process.argv.indexOf('--town') + 1)) {
    const at = /^-?[\d.]+,-?[\d.]+$/.test(want) ? [[want, ...want.split(',').map(Number).reverse()]] : towns.filter((t) => t[0].toLowerCase() === want.toLowerCase());
    if (!at.length) console.log(`${want}: not in the list, try "lat,lon"`);
    for (const [name, lon, lat] of at) console.log(`${name} (${lat}, ${lon}): ${stations.map((s) => [mi([lat, lon], [s[1], s[2]]), s[0]]).sort((a, b) => a[0] - b[0]).slice(0, 2).map(([d, s]) => `${d.toFixed(1)} miles to ${s}`).join(', then ')}`);
  }
  process.exit();
}

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'far-')), browser = await chromium.launch();
  const times = stills ? stills.split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => console.error(e.message));
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/far.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills) return;
    const sound = path.join(work, 'sound.wav'), tune = path.join(work, 'tune.wav'); music(tune, SECONDS, 27.9);
    // Soft bells: the opening, each town, the answer, the question.
    const bell = { name: 'bell', src: "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true };
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: 1 }, ...[[0, 0.7], [4.9, 0.4], [8.8, 0.4], [12.7, 0.45], [17.2, 0.4], [23.1, 0.9], [27.9, 0.4]].map(([at, gain]) => ({ ...bell, at, gain }))], SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'far.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
