const fs = require('node:fs');
const { execFileSync } = require('node:child_process');

// An upbeat tune made here, at 120 beats a minute: plucked notes over a soft beat, with more joining in
// as it goes on. It loops if `seconds` is even. From `card` on it is quieter, for the end card.
const RATE = 44100;
function music(file, SECONDS, card = SECONDS) {
  const total = Math.round(RATE * SECONDS), mix = new Float64Array(total), beat = 0.5;
  const play = (f, start, gain, ring, soft = 0.008, slide = 0) => {
    const from = Math.round(start * RATE), n = Math.round(Math.min(ring * 6, 3) * RATE);
    for (let i = 0; i < n; i += 1) {
      const t = i / RATE, p = 2 * Math.PI * (f * t + slide * (1 - Math.exp(-t * 30)) / 30);
      mix[(from + i) % total] += gain * Math.min(1, t / soft) * Math.exp(-t / ring) * (Math.sin(p) + 0.25 * Math.sin(2 * p) + 0.08 * Math.sin(3 * p));
    }
  };
  const BARS = [[220, 261.6, 329.6, 440], [174.6, 220, 261.6, 349.2], [261.6, 329.6, 392, 523.3], [196, 246.9, 293.7, 392]];
  for (let bar = 0; bar < SECONDS / 2; bar += 1) {
    const notes = BARS[bar % 4], at = bar * 4 * beat, late = at >= card;
    for (let k = 0; k < 4; k += 1) play(52, at + k * beat, late ? 0.35 : 0.6, 0.11, 0.004, 60);
    for (const k of [0, 1.5, 2.5]) play(notes[0] / 2, at + k * beat, 0.34, 0.28);
    [0, 1, 2, 3, 2, 1, 2, 3].forEach((n, k) => play(notes[n] * 2, at + k * beat / 2, 0.15, 0.2));
    if (bar >= 3) [3, 2, 3, 1].forEach((n, k) => play(notes[n] * 2, at + k * beat, 0.12, 0.5));
    if (bar >= 5 && !late) [0, 2, 1, 3].forEach((n, k) => play(notes[n] * 4, at + (k + 0.5) * beat, 0.06, 0.25));
  }
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), pcm = Buffer.alloc(total * 2);
  for (let i = 0; i < total; i += 1) pcm.writeInt16LE(Math.round(mix[i] / peak * 22000), i * 2);
  fs.writeFileSync(`${file}.pcm`, pcm);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 's16le', '-ar', String(RATE), '-ac', '1', '-i', `${file}.pcm`, file]);
}

// For the live-map look (night.html): a low electronic pulse at 116 beats a minute. It thins out before `drop`, the moment of the answer, and lands there on a boom.
function pulse(file, SECONDS, drop) {
  const total = Math.round(RATE * SECONDS), mix = new Float64Array(total), beat = 60 / 116, first = ((drop % beat) + beat) % beat; let seed = 5; const noise = () => { seed = (seed * 16807) % 2147483647; return seed / 1073741823.5 - 1; };
  const add = (start, len, f) => { const from = Math.round(start * RATE), n = Math.round(len * RATE); for (let i = Math.max(0, -from); i < n && from + i < total; i += 1) mix[from + i] += f(i / RATE); };
  const tone = (hz, start, gain, ring, rich = 0.5) => add(start, ring * 6, (t) => { const p = 2 * Math.PI * hz * t; return gain * Math.min(1, t / 0.006) * Math.exp(-t / ring) * (Math.sin(p) + rich * Math.sin(2 * p) + rich * 0.45 * Math.sin(3 * p) + rich * 0.2 * Math.sin(4 * p)); });
  const ROOTS = [55, 43.65, 65.41, 49], CHORDS = [[220, 261.6, 329.6], [174.6, 220, 261.6], [261.6, 329.6, 392], [196, 246.9, 293.7]];
  for (let n = -4; first + n * beat < SECONDS; n += 1) { const at = first + n * beat, bar = (((n >> 2) % 4) + 4) % 4, hush = at > drop - 4 * beat && at < drop - 0.01, end = at > SECONDS - 1.6;
    if (!hush && !end) add(at, 0.4, (t) => 0.75 * Math.exp(-t / 0.1) * Math.sin(2 * Math.PI * (46 * t + 2.6 * (1 - Math.exp(-t * 34)))));
    for (const k of [0, 0.5]) tone(ROOTS[bar] * (k ? 2 : 1), at + k * beat, hush ? 0.1 : 0.26, 0.13);
    if (!hush) add(at + beat / 2, 0.08, (t) => 0.06 * noise() * Math.exp(-t / 0.018));
    for (let k = 0; k < 4; k += 1) { const hz = CHORDS[bar][(k + n * 4 + 99) % 3] * (k % 2 ? 4 : 2); for (const [late, g] of [[0, 1], [0.75, 0.45], [1.5, 0.2]]) tone(hz, at + (k / 4 + late) * beat, 0.045 * g, 0.09, 0.2); }
    if (n % 4 === 0) for (const hz of CHORDS[bar]) for (const off of [0.997, 1.004]) add(at, 4 * beat + 0.3, (t) => 0.04 * Math.min(1, t / 0.25) * Math.min(1, Math.max(0, (4 * beat + 0.3 - t) / 0.3)) * (Math.sin(2 * Math.PI * hz * off * t) + 0.3 * Math.sin(4 * Math.PI * hz * off * t))); }
  add(drop - 4 * beat, 4 * beat, (t) => 0.16 * noise() * (t / (4 * beat)) ** 3);                     // a rush of air up to the answer
  add(drop, 2.4, (t) => 1.1 * Math.exp(-t / 0.55) * Math.sin(2 * Math.PI * (38 * t + 3 * (1 - Math.exp(-t * 18)))));
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), pcm = Buffer.alloc(total * 2);
  for (let i = 0; i < total; i += 1) pcm.writeInt16LE(Math.round(mix[i] / peak * 24000 * Math.min(1, (total - i) / RATE / 0.25)), i * 2);
  fs.writeFileSync(`${file}.pcm`, pcm);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 's16le', '-ar', String(RATE), '-ac', '1', '-i', `${file}.pcm`, file]);
}

module.exports = { music, pulse };
