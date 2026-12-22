#!/usr/bin/env node
// "Which UK town does Santa visit last?": 30 seconds, for the days before Christmas.
//
//   node scripts/shorts/santa.js            # shorts-output/santa.mp4
//
// Needs ffmpeg and Playwright's Chromium. The picture is santa.html. The music is Jingle Bells
// (1857, out of copyright), played here on a made-up music box: 16 bars, so it loops with the film.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const { chromium } = require('playwright');
const { encode } = require('./encode.js');

const ROOT = path.join(__dirname, '../..'), FPS = 30, SECONDS = 30, PAGES = 4, RATE = 44100, BEAT = SECONDS / 64;
const at = process.argv.indexOf('--out'), out = path.resolve(at > 0 ? process.argv[at + 1] : 'shorts-output');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml' };

// [note, beats]: the chorus, twice through its first line.
const A = 'E5 1 E5 1 E5 2 E5 1 E5 1 E5 2 E5 1 G5 1 C5 1.5 D5 .5 E5 4 F5 1 F5 1 F5 1.5 F5 .5 F5 1 E5 1 E5 1 E5 .5 E5 .5 ';
const TUNE = `${A}E5 1 D5 1 D5 1 E5 1 D5 2 G5 2 ${A}G5 1 G5 1 F5 1 D5 1 C5 4`.trim().split(' ');
const CHORDS = 'C C C C F C D G C C C C F C G C'.split(' ');
const NOTES = { C: ['C3', 'G3', 'E4'], F: ['F3', 'C4', 'A4'], G: ['G3', 'D4', 'B4'], D: ['D3', 'A3', 'F#4'] };
const hz = (n) => 440 * 2 ** (('C C#D D#E F F#G G#A A#B '.indexOf(n.slice(0, -1).padEnd(2)) / 2 + (Number(n.at(-1)) + 1) * 12 - 69) / 12);
function music(file) {
  const total = RATE * SECONDS, mix = new Float64Array(total);
  // Notes ring past the end and come round to the start, so the loop has no gap.
  const play = (f, start, gain, ring, parts) => {
    const from = Math.round(start * RATE), n = Math.round(Math.min(ring * 5, 6) * RATE);
    for (let i = 0; i < n; i += 1) {
      const t = i / RATE; let v = 0;
      for (const [m, a, d] of parts) v += a * Math.sin(2 * Math.PI * f * m * t) * Math.exp(-t / (ring * d));
      mix[(from + i) % total] += v * gain * Math.min(1, t / 0.006);
    }
  };
  let beat = 0;
  for (let i = 0; i < TUNE.length; i += 2) { play(hz(TUNE[i]), beat * BEAT, 0.5, 0.55, [[1, 1, 1], [2, 0.28, 0.6], [4, 0.1, 0.25]]); beat += Number(TUNE[i + 1]); }
  if (beat !== 64) throw new Error(`the tune is ${beat} beats, not 64`);
  CHORDS.forEach((c, bar) => NOTES[c].forEach((n, k) => { play(hz(n), (bar * 4 + k) * BEAT, 0.2, 0.9, [[1, 1, 1], [2, 0.15, 0.6]]); }));
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), wav = Buffer.alloc(44 + total * 2);
  wav.write('RIFF', 0); wav.writeUInt32LE(36 + total * 2, 4); wav.write('WAVEfmt ', 8); wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(RATE, 24); wav.writeUInt32LE(RATE * 2, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(total * 2, 40);
  for (let i = 0; i < total; i += 1) wav.writeInt16LE(Math.round(mix[i] / peak * 26000), 44 + i * 2);
  fs.writeFileSync(file, wav);
}

(async () => {
  const server = http.createServer((q, a) => {
    const file = path.join(ROOT, path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'santa-')), browser = await chromium.launch();
  const stills = process.argv.indexOf('--stills');
  const times = stills > 0 ? process.argv[stills + 1].split(',').map(Number) : Array.from({ length: FPS * SECONDS }, (_, i) => i / FPS);
  try {
    fs.mkdirSync(out, { recursive: true });
    await Promise.all(Array.from({ length: PAGES }, async (_, n) => {
      const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
      await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/santa.html`);
      const info = await page.evaluate(() => window.ready);
      if (!n) console.log(JSON.stringify(info));
      for (let i = n; i < times.length; i += PAGES) {
        await page.evaluate((t) => window.render(t), times[i]);
        await page.screenshot({ path: stills > 0 ? path.join(out, `still-${times[i]}.jpg`) : path.join(work, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 93 });
      }
    }));
    if (stills > 0) return;
    const sound = path.join(work, 'sound.wav'); music(sound);
    console.log(encode({ frames: work, sound, out: path.join(out, 'santa.mp4'), fps: FPS, seconds: SECONDS }));
  } finally { await browser.close(); server.close(); fs.rmSync(work, { recursive: true, force: true }); }
})().catch((error) => { console.error(error); process.exit(1); });
