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

// An upbeat tune made here: 13 bars at 120 beats a minute. Plucked notes over a soft beat, with more
// joining in as the race goes on, and a bell on the very first frame and as each train arrives.
const RATE = 44100;
function music(file) {
  const total = RATE * SECONDS, mix = new Float64Array(total), beat = 0.5;
  const play = (f, start, gain, ring, soft = 0.008, slide = 0) => {
    const from = Math.round(start * RATE), n = Math.round(Math.min(ring * 6, 3) * RATE);
    for (let i = 0; i < n; i += 1) {
      const t = i / RATE, p = 2 * Math.PI * (f * t + slide * (1 - Math.exp(-t * 30)) / 30);
      mix[(from + i) % total] += gain * Math.min(1, t / soft) * Math.exp(-t / ring) * (Math.sin(p) + 0.25 * Math.sin(2 * p) + 0.08 * Math.sin(3 * p));
    }
  };
  const BARS = [[220, 261.6, 329.6, 440], [174.6, 220, 261.6, 349.2], [261.6, 329.6, 392, 523.3], [196, 246.9, 293.7, 392]];
  for (let bar = 0; bar < SECONDS / 2; bar += 1) {
    const notes = BARS[bar % 4], at = bar * 4 * beat, card = at >= 18;
    for (let k = 0; k < 4; k += 1) play(52, at + k * beat, card ? 0.35 : 0.6, 0.11, 0.004, 60);
    for (const k of [0, 1.5, 2.5]) play(notes[0] / 2, at + k * beat, 0.34, 0.28);
    [0, 1, 2, 3, 2, 1, 2, 3].forEach((n, k) => play(notes[n] * 2, at + k * beat / 2, 0.15, 0.2));
    if (bar >= 3) [3, 2, 3, 1].forEach((n, k) => play(notes[n] * 2, at + k * beat, 0.12, 0.5));
    if (bar >= 5 && !card) [0, 2, 1, 3].forEach((n, k) => play(notes[n] * 4, at + (k + 0.5) * beat, 0.06, 0.25));
  }
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), pcm = Buffer.alloc(total * 2);
  for (let i = 0; i < total; i += 1) pcm.writeInt16LE(Math.round(mix[i] / peak * 22000), i * 2);
  fs.writeFileSync(`${file}.pcm`, pcm);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 's16le', '-ar', String(RATE), '-ac', '1', '-i', `${file}.pcm`, file]);
}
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
    const tune = path.join(work, 'tune.wav'); music(tune);
    const cues = [{ name: 'tune', src: tune, at: 0, gain: 1 }, bell(0, 987.8), ...arrive.slice(0, 4).map((t, i) => bell(t, [880, 740, 659.3, 554.4][i]))];
    execFileSync('ffmpeg', soundArgs(cues, SECONDS, sound));
    console.log(encode({ frames: work, sound, out: path.join(out, 'race.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
