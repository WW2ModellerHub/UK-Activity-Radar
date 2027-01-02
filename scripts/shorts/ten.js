#!/usr/bin/env node
// Ten Shorts from one page (ten.html, films in ten-films.js).
//   node scripts/shorts/ten.js FILM [--out DIR] [--stills 0,5,14] [--cover OUT.jpg]
//   node scripts/shorts/ten.js FILM --remix DONE.mp4 [--out DIR]        new sound on a finished video, in a few seconds
//   node scripts/shorts/ten.js FILM --keep FRAMES [--out DIR]           keeps the pictures, and draws only the missing ones: delete a shot's to redo it
//   node scripts/shorts/ten.js evenings --town Leeds "Milton Keynes"     answers for replies: also clock, space, land, stop
// Films: newyear evenings clock space photo west barra race longest city potter hogwarts (its towns: hogwarts_times.py) land stop twice wrong home
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');

const ROOT = path.join(__dirname, '../..'), film = process.argv[2], FPS = film === 'slip' ? 60 : 30, PAGES = 4, NIGHT = ['over', 'edinburgh', 'worst', 'high', 'south', 'lost', 'sea', 'tube', 'gatwick', 'slip'];       // NIGHT: films in the live-map look (night.html, night-films.js)
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : null; };
const TYPES = { '.webp': 'image/webp', '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg' };

if (process.argv.includes('--town')) {
  const { firstLight, day, miles } = require('./ten-films.js'), all = require('./santa-route.json'), LONDON = [-0.1276, 51.5072];
  for (const name of process.argv.slice(process.argv.indexOf('--town') + 1)) {
    const hits = all.filter((r) => r[0].toLowerCase() === name.toLowerCase());
    if (!hits.length) console.log(`${name}: not in the list of towns`);
    for (const [n, lo, la] of hits) {
      const m = Math.round(lo * 4), d = miles([lo, la], LONDON);
      if (film === 'stop') { const near = require('./stop-trains.json').trains.filter((p) => miles([lo, la], [p[20] / 1000, p[21] / 1000]) <= 10).length; console.log(`${n} (${la}, ${lo}): ${near} trains stuck within 10 miles, about ${(Math.round(near * 124 / 100) * 100).toLocaleString('en-GB')} people`); continue; }
      if (film === 'land') { const [near] = require('./land-planes.json').airports.map((r) => [miles([lo, la], [r[1], r[2]]), r]).sort((x, y) => x[0] - y[0]); console.log(`${n} (${la}, ${lo}): nearest is ${near[1][0]}, ${Math.round(near[0])} miles, where ${near[1][3]} landed`); continue; }
      console.log(film === 'evenings' ? `${n} (${la}, ${lo}): first 5pm sunset ${day(firstLight(la, lo))}`
        : film === 'space' ? `${n} (${la}, ${lo}): London ${Math.round(d)} miles in a straight line, space 62: ${d > 62 ? 'SPACE' : 'LONDON'} is closer`
          : `${n} (${la}, ${lo}): by the sun, ${m === 0 ? 'the same as Greenwich' : `${Math.abs(m)} minutes ${m < 0 ? 'behind' : 'ahead of'} Greenwich`}`);
    }
  }
  process.exit(0);
}

(async () => {
  const { chromium } = require('playwright'), { soundArgs } = require('./sound.js'), { music, pulse } = require('./tune.js'), { encode } = require('./encode.js'), { effects } = require('./zzfx.js');
  const out = path.resolve(arg('out') || 'shorts-output'), stills = arg('stills');
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const keep = arg('keep') && path.resolve(arg('keep')); if (keep) fs.mkdirSync(keep, { recursive: true }); const work = keep || fs.mkdtempSync(path.join(os.tmpdir(), 'ten-')), browsers = [];
  const open = async () => {
    const browser = await chromium.launch(); browsers.push(browser);       // one each: pages of one browser would share a single core for 3D
    const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
    page.on('pageerror', (e) => console.error(e.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/${NIGHT.includes(film) ? 'night' : 'ten'}.html?film=${film}${process.argv.includes('--draft') ? '&draft' : ''}`);
    return [page, await page.evaluate(() => window.ready)];
  };
  try {
    fs.mkdirSync(out, { recursive: true });
    const first = await open(), info = first[1], SECONDS = info.secs, remix = arg('remix'); console.log(JSON.stringify({ ...info, fx: info.fx?.length }));
    if (arg('cover')) { await first[0].evaluate(() => window.cover()); await first[0].screenshot({ path: path.resolve(arg('cover')), type: 'jpeg', quality: 94 }); return; }
    const times = remix ? [] : stills ? stills.split(',').map(Number) : Array.from({ length: Math.round(FPS * SECONDS) }, (_, i) => i / FPS);
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const [page] = n ? await open() : first;
      for (let i = n; i < times.length; i += PAGES) {
        if (keep && !stills && fs.existsSync(path.join(work, `${String(i).padStart(5, '0')}.jpg`))) continue;
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills) return;
    const sound = path.join(work, 'sound.wav'), tune = path.join(work, 'tune.wav'); if (info.tech) pulse(tune, SECONDS, info.bells.at(-2)[0]); else music(tune, SECONDS, info.bells.at(-1)[0]);
    const ping = "aevalsrc='0.42*sin(2*PI*1174.7*t)*exp(-7*t)*min(1,t/0.004)+0.18*sin(2*PI*1174.7*t)*exp(-7*(t-0.21))*gte(t,0.21)+0.08*sin(2*PI*1174.7*t)*exp(-7*(t-0.42))*gte(t,0.42)':d=1.6:s=44100";
    const bell = { name: 'bell', src: info.tech ? ping : "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true };
    const talk = info.voice ? [{ name: 'voice', src: path.join(__dirname, info.voice), at: 0, gain: 1.15 }, ...info.whoosh.map((at) => ({ name: 'swish', src: path.join(__dirname, 'sounds', 'swish.opus'), at, gain: 0.5 }))] : [], under = info.voice ? 0.32 : 1, fx = path.join(work, 'fx.wav');     // the tune sits under a voice
    if (info.fx) effects(fx, info.fx, SECONDS);       // a film with its own effects (zzfx.js) has no bells or swishes
    const rest = info.fx ? [{ name: 'fx', src: fx, at: 0, gain: 0.34 }, ...talk.slice(0, 1), ...(info.sounds || []).map((r) => ({ ...r, src: path.join(__dirname, r.src) }))] : [...info.bells.map(([at, gain]) => ({ ...bell, at, gain: gain * (info.voice ? 0.55 : 1) })), ...talk];
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: under }, ...rest], SECONDS, sound));
    if (remix) { const to = path.join(out, `${film}-remix.mp4`); execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.resolve(remix), '-i', sound, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', to]); console.log(to); return; }
    console.log(encode({ frames: work, sound, out: path.join(out, `${film}.mp4`), fps: FPS, seconds: SECONDS }));
  } finally { await Promise.all(browsers.map((b) => b.close())); server.close(); if (!keep) fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
