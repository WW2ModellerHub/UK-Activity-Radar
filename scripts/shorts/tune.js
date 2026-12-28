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

module.exports = { music };
