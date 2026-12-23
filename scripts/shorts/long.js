#!/usr/bin/env node
// The long Starlink video (docs/youtube/starlink-24-hours.md), widescreen, timed to a recorded voice.
//
//   node scripts/shorts/long.js --work <folder> --sound               # the voice cleaned up and joined, music, subtitles
//   node scripts/shorts/long.js --work <folder> --stills 3,20,60      # check frames
//   node scripts/shorts/long.js --work <folder> --from 0 --to 1800    # frames, in as many runs side by side as you like
//   node scripts/shorts/long.js --work <folder> --join                # the finished film
//
// The folder holds p1.wav to p8.wav (the recordings, never put in git), cuts.json, words.json (what was said, and when),
// day.json (from starlink-day.js, with the passes) and screens/*.jpg (pictures of the live map).
const fs = require('node:fs'), path = require('node:path'), http = require('node:http');
const { execFileSync } = require('node:child_process');
const ROOT = path.join(__dirname, '../..'), FPS = 30, TAIL = 8;
const arg = (n, or) => { const i = process.argv.indexOf(`--${n}`); return i > 0 ? process.argv[i + 1] : or; }, has = (n) => process.argv.includes(`--${n}`);
const work = path.resolve(arg('work', 'shorts-output/long')), at = (f) => path.join(work, f), ff = (...a) => execFileSync('ffmpeg', ['-y', '-loglevel', 'error', ...a]);

// Where each recording starts and stops, the breath left after it, and a pause to add inside one part if the
// reading ran two sentences together: { cuts: [[from, to, gap], ...], pause: { part, at, add }, studio: true if it needs no clean-up }.
const { cuts: CUTS, pause: PAUSE = {}, studio } = has('join') || !has('sound') ? { cuts: [] } : JSON.parse(fs.readFileSync(at('cuts.json')));

function timeline() {
  const words = JSON.parse(fs.readFileSync(at('words.json'))), parts = []; let t = 0.15;
  const placed = words.map((list, i) => {
    const [a, b, gap] = CUTS[i], start = t, extra = (w) => (PAUSE.part === i + 1 && w > PAUSE.at ? PAUSE.add : 0);
    const out = list.map(([w, s]) => [w, +(start + s - a + extra(s)).toFixed(2)]);
    t = start + b - a + extra(b); parts.push([+start.toFixed(2), +t.toFixed(2)]); t += gap; return out;
  });
  return { words: placed, parts, seconds: Math.ceil(t + TAIL) };
}

// A slow, calm tune made here: soft chords with a few plucked notes, quiet enough to talk over.
function tune(file, seconds) {
  const RATE = 44100, n = RATE * seconds, mix = new Float64Array(n), CH = [[110, 220, 261.6, 329.6], [87.3, 174.6, 220, 261.6], [130.8, 196, 261.6, 329.6], [98, 196, 246.9, 293.7]];
  const add = (f, start, len, gain, up, ring) => { const from = Math.round(start * RATE), m = Math.min(n - from, Math.round(len * RATE)); for (let i = 0; i < m; i += 1) { const t = i / RATE; mix[from + i] += gain * Math.min(1, t / up) * (ring ? Math.exp(-t / ring) : Math.min(1, (len - t) / 1.2)) * (Math.sin(2 * Math.PI * f * t) + 0.18 * Math.sin(4 * Math.PI * f * t)); } };
  for (let bar = 0; bar * 4 < seconds; bar += 1) {
    const c = CH[bar % 4], t = bar * 4;
    c.forEach((f, i) => add(f, t, 5, i ? 0.1 : 0.2, 1));
    if (bar) [1, 2, 3, 2, 1, 3, 2, 3].forEach((k, i) => add(c[k] * 2, t + i * 0.5, 2, bar % 8 > 3 || i % 2 === 0 ? 0.085 : 0.03, 0.012, 0.45));
  }
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), pcm = Buffer.alloc(n * 2);
  for (let i = 0; i < n; i += 1) pcm.writeInt16LE(Math.round(mix[i] / peak * 16000), i * 2);
  fs.writeFileSync(`${file}.pcm`, pcm); ff('-f', 's16le', '-ar', String(RATE), '-ac', '1', '-i', `${file}.pcm`, file); fs.rmSync(`${file}.pcm`);
}

function sound() {
  const { normalise } = require('./encode.js'), film = timeline(), clean = [];
  CUTS.forEach(([a, b], i) => {
    const one = at(`v${i + 1}.wav`), cut = PAUSE.part === i + 1
      ? `[0:a]atrim=${a}:${PAUSE.at},asetpts=PTS-STARTPTS,afade=t=out:st=${PAUSE.at - a - 0.04}:d=0.04,apad=pad_dur=${PAUSE.add}[x];[0:a]atrim=${PAUSE.at}:${b},asetpts=PTS-STARTPTS,afade=t=in:d=0.02[y];[x][y]concat=n=2:v=0:a=1` : `[0:a]atrim=${a}:${b},asetpts=PTS-STARTPTS`;
    const len = film.parts[i][1] - film.parts[i][0];
    ff('-i', at(`p${i + 1}.wav`), '-filter_complex', `${cut},afade=t=in:d=0.03,afade=t=out:st=${(len - 0.12).toFixed(2)}:d=0.12,${studio ? 'highpass=f=60' : 'highpass=f=80,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1.2:g=2,deesser=i=0.25,acompressor=threshold=-24dB:ratio=3:attack=8:release=140:makeup=2'}[o]`, '-map', '[o]', '-ar', '48000', one);
    clean.push(normalise(one));
  });
  tune(at('tune.wav'), film.seconds);
  const inputs = clean.flatMap((f) => ['-i', f]), n = clean.length, voice = clean.map((_, i) => `[${i}:a]adelay=${Math.round(film.parts[i][0] * 1000)}:all=1[v${i}]`).join(';');
  const last = film.parts.at(-1)[1];
  ff(...inputs, '-i', at('tune.wav'), '-filter_complex', `${voice};${clean.map((_, i) => `[v${i}]`).join('')}amix=inputs=${n}:normalize=0:duration=longest,apad,atrim=0:${film.seconds},asplit[voice][key];[${n}:a]aresample=48000,volume='if(lt(t,${last}),0.17,min(0.42,0.17+0.12*(t-${last})))':eval=frame,afade=t=in:d=1.5,afade=t=out:st=${film.seconds - 2.5}:d=2.5[m];[m][key]sidechaincompress=threshold=0.03:ratio=3:attack=60:release=500[bed];[voice][bed]amix=inputs=2:normalize=0,aformat=channel_layouts=stereo[o]`, '-map', '[o]', at('sound.wav'));
  // Subtitles, from the words as they were spoken.
  const stamp = (s) => new Date(s * 1000).toISOString().slice(11, 23).replace('.', ','), rows = []; let row = [];
  film.words.forEach((list, p) => list.forEach(([w, s], i) => { row.push([w, s]); const next = list[i + 1], text = row.map((x) => x[0]).join(' '); if (!next || /[.?]$/.test(w) || (/,$/.test(w) && text.length > 28) || text.length > 52) { rows.push([row[0][1], Math.min(next ? next[1] : film.parts[p][1], s + 1.6), text]); row = []; } }));
  fs.writeFileSync(at('starlink-24-hours.srt'), rows.map(([a, b, x], i) => `${i + 1}\n${stamp(a)} --> ${stamp(b)}\n${x.replace(/starlinks/g, 'Starlinks').replace('tele,', 'telly,')}\n`).join('\n'));
  const screens = fs.readdirSync(at('screens')).filter((f) => f.endsWith('.jpg')).sort().map((f) => `screens/${f}`);
  fs.writeFileSync(at('film.json'), JSON.stringify({ ...film, screenFiles: screens, screenRate: 5 }));
  console.log(film.parts, film.seconds);
}

async function frames() {
  const { chromium } = require('playwright'), TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg' };
  const server = http.createServer((q, a) => {
    const url = path.normalize(decodeURIComponent(q.url.split('?')[0])), base = url.startsWith('/work/') ? work : ROOT, file = path.join(base, url.startsWith('/work/') ? url.slice(6) : url);
    if (!file.startsWith(base) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { a.writeHead(404); a.end(); return; }
    a.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(a);
  });
  await new Promise((ok) => server.listen(0, '127.0.0.1', ok));
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } }), wrong = [];
    page.on('pageerror', (e) => { wrong.push(e.message); }); await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/long.html`);
    const info = await page.evaluate(() => window.ready), shoot = async (t, file) => { await page.evaluate((x) => window.render(x), t); await page.screenshot({ path: file, type: 'jpeg', quality: 92 }); };
    if (arg('stills')) { console.log(JSON.stringify(info)); fs.mkdirSync(at('stills'), { recursive: true }); for (const t of arg('stills').split(',').map(Number)) await shoot(t, at(`stills/${String(t).padStart(6, '0')}.jpg`)); }
    else { fs.mkdirSync(at('frames'), { recursive: true }); for (let i = +arg('from'); i < +arg('to'); i += 1) await shoot(i / FPS, at(`frames/${String(i).padStart(5, '0')}.jpg`)); }
    if (wrong.length) throw new Error(wrong[0]);
  } finally { await browser.close(); server.close(); }
}

function join() {
  const { normalise } = require('./encode.js'), film = JSON.parse(fs.readFileSync(at('film.json')));
  ff('-framerate', String(FPS), '-i', at('frames/%05d.jpg'), '-i', normalise(at('sound.wav')), '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-map_metadata', '-1', '-t', String(film.seconds), '-movflags', '+faststart', at('starlink-24-hours.mp4'));
}
(async () => { if (has('sound')) sound(); else if (has('join')) join(); else await frames(); })().catch((e) => { console.error(e); process.exit(1); });
