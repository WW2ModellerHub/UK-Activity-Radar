#!/usr/bin/env node
// "Why does this train stop where almost NOBODY gets on?": a 25-second Short about Reddish South, Britain's least used station.
//   node scripts/shorts/ghost.js [--out DIR] [--stills 0,5,14]
//   node scripts/shorts/ghost.js --station Leeds "Reddish North"      # for replies: how many people use a station
// Passenger numbers: app/assets/station_usage.json (Office of Rail and Road, Open Government Licence).
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { soundArgs } = require('./sound.js');
const { music } = require('./tune.js');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 25, PAGES = 4;
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : null; };
const out = path.resolve(arg('out') || 'shorts-output'), stills = arg('stills');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

const { stations: USAGE } = require('../../app/assets/station_usage.json');
const plain = (n) => n.toLowerCase().replace(/[^a-z]/g, ''), people = Object.values(USAGE).map((s) => ({ name: s.name, n: s.usage['2025-26'], rank: s.rank }));
if (process.argv.includes('--station')) {
  for (const want of process.argv.slice(process.argv.indexOf('--station') + 1)) {
    const hit = people.filter((s) => plain(s.name) === plain(want)), some = hit.length ? hit : people.filter((s) => plain(s.name).includes(plain(want)));
    if (!some.length) console.log(`${want}: not in the list`);
    for (const s of some.slice(0, 12)) console.log(`${s.name}: ${s.n == null ? 'no figure' : s.n.toLocaleString('en-GB')} entries and exits in 2025-26${s.rank ? `, number ${s.rank} of 2,593` : ''}`);
  }
  process.exit();
}

// The busy railway around it: an hour of real trains near Manchester on Christmas Eve, and every station with its number.
function film() {
  const BOX = [53.2, 53.68, -2.5, -1.9], inside = (la, lo) => la > BOX[0] && la < BOX[1] && lo > BOX[2] && lo < BOX[3], open = {}, trains = [];
  const text = execFileSync('xz', ['-dc', path.join(__dirname, 'recordings/christmas-eve-20261224T1652.ndjson.xz')], { maxBuffer: 1 << 30 }).toString();
  let from = 0;
  for (const line of text.trim().split('\n')) {
    const { t, rows } = JSON.parse(line); from ||= t; const s = (t - from) / 1000; if (s > 3600) break;
    for (const [code, la, lo] of rows) {
      if (!/^\d[A-Z]\d\d$/.test(code) || !inside(la, lo)) continue;
      let p = open[code]; const last = p?.at(-1), far = last && Math.hypot((la - last[1]) * 69, (lo - last[2]) * 41);
      if (last && !far) continue;                                                // not moved
      if (!p || far > 4 || s - last[0] > 600) { p = open[code] = []; trains.push(p); }
      p.push([s, la, lo]);
    }
  }
  const n = new Map(people.map((s) => [plain(s.name), s.n])), short = (v) => v >= 1e6 ? `${(v / 1e6).toFixed(1)} million` : v.toLocaleString('en-GB');
  if (Math.min(...people.filter((s) => s.n > 0).map((s) => s.n)) !== 94 || n.get('reddishsouth') !== 94) throw new Error('the least used station has changed');
  return { trains: trains.filter((p) => p.length > 2), board: ['Manchester Piccadilly', 'Stockport', 'Stalybridge'].map((k) => [k.replace('Manchester ', ''), short(n.get(plain(k)))]),
    stations: require('./stations.json').stations.filter((s) => inside(s[1], s[2])).map((s) => [...s, n.get(plain(s[0])) || 0]) };
}

(async () => {
  const data = JSON.stringify(film());
  const server = http.createServer((q, a) => {
    if (q.url === '/ghost.json') { a.writeHead(200, { 'Content-Type': 'application/json' }); a.end(data); return; }
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'ghost-')), browser = await chromium.launch();
  const times = stills ? stills.split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: Math.min(PAGES, times.length) }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      page.on('pageerror', (e) => console.error(e.message));
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/ghost.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      if (arg('cover')) {                                       // the thumbnail: node ghost.js --cover OUT.jpg --stills 0
        await page.evaluate(() => {
          // The real map behind, and a drawn ghost of a train coming out of it, headlights on.
          window.cover = true; window.render(11.9); g.globalAlpha = .55; g.fillStyle = '#030a14'; g.fillRect(0, 0, 1080, 1920); g.globalAlpha = 1;
          document.querySelectorAll('.shade,h1,#says,#board,.card,#src').forEach((e) => e.remove());
          document.body.insertAdjacentHTML('beforeend', `<style>.k{position:absolute;left:56px;font-weight:900;letter-spacing:-.05em;line-height:1;text-shadow:0 0 30px #030a14,0 0 30px #030a14}.r{position:absolute;left:56px;right:56px;display:flex;justify-content:space-between;align-items:center;font-weight:900;letter-spacing:-.045em;padding:0 40px;box-sizing:border-box}</style>
            <svg style="position:absolute;left:0;top:0" width="1080" height="1920" viewBox="0 0 1080 1920"><defs>
              <linearGradient id="b" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f4fffb"/><stop offset=".6" stop-color="#a9f5da"/><stop offset="1" stop-color="#4dffb0" stop-opacity=".25"/></linearGradient>
              <radialGradient id="l"><stop offset="0" stop-color="#fff"/><stop offset=".25" stop-color="#ffe9a8"/><stop offset="1" stop-color="#ffd16600"/></radialGradient>
              <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="42"/></filter></defs>
              <path id="t" d="M300 1190V760Q300 590 420 575H660Q780 590 780 760V1190Q740 1235 700 1190T620 1190T540 1190T460 1190T380 1190T300 1190Z" fill="#4dffb0" opacity=".75" filter="url(#glow)"/>
              <path d="M300 1190V760Q300 590 420 575H660Q780 590 780 760V1190Q740 1235 700 1190T620 1190T540 1190T460 1190T380 1190T300 1190Z" fill="url(#b)"/>
              <rect x="430" y="612" width="220" height="50" rx="12" fill="#0b2230"/><text x="540" y="650" text-anchor="middle" font-family="Inter" font-weight="900" font-size="38" fill="#ffb22e" letter-spacing="4">???</text>
              <path d="M345 700Q350 690 365 690H500V870H345Z M580 690H715Q730 690 735 700V870H580Z" fill="#0b2230"/><path d="M518 690H562V1120H518Z" fill="#0b2230" opacity=".18"/>
              <path d="M365 850L440 700H475L400 850Z M600 850L675 700H700L625 850Z" fill="#fff" opacity=".12"/>
              <circle cx="400" cy="990" r="120" fill="url(#l)"/><circle cx="680" cy="990" r="120" fill="url(#l)"/><circle cx="400" cy="990" r="32" fill="#fff"/><circle cx="680" cy="990" r="32" fill="#fff"/></svg>
            <div class="k" style="top:128px;font-size:104px">Almost</div><div class="k" style="top:214px;font-size:226px;color:#ffd166">NOBODY</div><div class="k" style="top:428px;font-size:104px">gets on. Why stop?</div>
            <div class="r" style="top:1265px;height:200px;background:#ffd166;color:#0c1a26;border-radius:30px 30px 0 0"><span style="font-size:130px">???</span><span style="font-size:118px">94 people</span></div>
            <div class="r" style="top:1465px;height:130px;background:#06101ff2;border-radius:0 0 30px 30px;border:3px solid #2f6a94;border-top:0;font-size:66px"><span>Stockport</span><span style="color:#ffd166">4.2 million</span></div>
            <div class="k" style="top:1618px;left:0;right:0;text-align:center;font-size:44px;letter-spacing:-.02em;color:#a9c4d8;font-weight:800">Passengers in a year</div>`);
        });
        await page.screenshot({ path: path.resolve(arg('cover')), type: 'jpeg', quality: 94 }); return;
      }
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills) return;
    const sound = path.join(work, 'sound.wav'), tune = path.join(work, 'tune.wav'); music(tune, SECONDS, 19.6);
    // Soft bells: the opening, each wrong guess, the answer, the question.
    const bell = { name: 'bell', src: "aevalsrc='(0.5*sin(2*PI*659.3*t)+0.25*sin(2*PI*987.8*t))*exp(-2.2*t)*min(1,t/0.03)':d=3:s=44100", lavfi: true };
    execFileSync('ffmpeg', soundArgs([{ name: 'tune', src: tune, at: 0, gain: 1 }, ...[[0, 0.7], [4.3, 0.4], [7.5, 0.4], [9.6, 0.4], [12.9, 0.9], [19.6, 0.4]].map(([at, gain]) => ({ ...bell, at, gain }))], SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'ghost.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
