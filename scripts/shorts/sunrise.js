#!/usr/bin/env node
// "Which UK town sees the FIRST sunrise of 2027?": a 26-second Short that runs the sunrise backwards until one town is lit.
//   node scripts/shorts/sunrise.js [--out DIR] [--stills 0,5,14]
//   node scripts/shorts/sunrise.js --town Leeds "Milton Keynes"      # for replies: a town's first sunrise of 2027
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

if (process.argv.includes('--town')) {
  const { rise, clock } = require('./sunrise-times.js'), plain = (n) => n.toLowerCase().replace(/[^a-z]/g, '');
  const all = require('./santa-route.json').map((p) => ({ name: p[0], people: p[3], m: rise(p[2], p[1]), la: p[2], lo: p[1] })).sort((x, y) => x.m - y.m);
  all.forEach((p, i) => { p.place = i + 1; });
  for (const want of process.argv.slice(process.argv.indexOf('--town') + 1)) {
    const hit = all.filter((p) => plain(p.name) === plain(want)), some = (hit.length ? hit : all.filter((p) => plain(p.name).includes(plain(want)))).sort((x, y) => y.people - x.people);
    if (!some.length) console.log(`${want}: not in the list`);
    for (const p of some.slice(0, 5)) console.log(`${p.name} (${p.la}, ${p.lo}): ${clock(p.m)}am, number ${p.place.toLocaleString('en-GB')} of ${all.length.toLocaleString('en-GB')}`);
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
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'sunrise-')), browser = await chromium.launch();
  const times = stills ? stills.split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => console.error(e.message));
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/sunrise.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      if (arg('cover')) {                                       // the thumbnail: node sunrise.js --cover OUT.jpg --stills 0
        await page.evaluate(() => {
          WIDE[0] = MX(-2.6); WIDE[1] = MY(54.6); WIDE[2] *= 0.74; window.render(0);   // closer in, so the lit half fills the frame
          document.querySelectorAll('#board,#clock,#mode,#says,#src,.card').forEach((e) => e.remove());
          document.querySelector('h1').style.cssText = 'left:56px;right:0;font-size:122px;line-height:.93;letter-spacing:-.06em';
          document.querySelector('h1').innerHTML = 'Who gets the<br><em>FIRST sunrise</em><br>of 2027?';
          document.body.insertAdjacentHTML('beforeend', '<div style="position:absolute;left:56px;top:510px;background:#fff;color:#0c1a26;border-radius:26px;padding:12px 32px 20px;font-size:84px;line-height:1;font-weight:900;letter-spacing:-.05em">It’s NOT London</div>');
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
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: 1 }, ...[[0, 0.7], [2.6, 0.35], [4.8, 0.35], [6.7, 0.35], [8.6, 0.35], [10.5, 0.35], [16.6, 1], [21.5, 0.4]].map(([at, gain]) => ({ ...bell, at, gain }))], SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'sunrise.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
