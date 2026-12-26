// Jingle Bells (1857, out of copyright), played on a made-up music box.
const fs = require('node:fs');

const RATE = 44100;
// [note, beats]: the chorus, twice through its first line.
const A = 'E5 1 E5 1 E5 2 E5 1 E5 1 E5 2 E5 1 G5 1 C5 1.5 D5 .5 E5 4 F5 1 F5 1 F5 1.5 F5 .5 F5 1 E5 1 E5 1 E5 .5 E5 .5 ';
const TUNE = `${A}E5 1 D5 1 D5 1 E5 1 D5 2 G5 2 ${A}G5 1 G5 1 F5 1 D5 1 C5 4`.trim().split(' ');
const CHORDS = 'C C C C F C D G C C C C F C G C'.split(' ');
const NOTES = { C: ['C3', 'G3', 'E4'], F: ['F3', 'C4', 'A4'], G: ['G3', 'D4', 'B4'], D: ['D3', 'A3', 'F#4'] };
const hz = (n) => 440 * 2 ** (('C C#D D#E F F#G G#A A#B '.indexOf(n.slice(0, -1).padEnd(2)) / 2 + (Number(n.at(-1)) + 1) * 12 - 69) / 12);
// `bars` is 16 for the whole chorus or 8 for its first half; either loops.
function jingle(file, SECONDS, bars = 16) {
  const BEAT = SECONDS / (bars * 4);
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
  for (let i = 0; beat < bars * 4; i += 2) { play(hz(TUNE[i]), beat * BEAT, 0.5, 0.55, [[1, 1, 1], [2, 0.28, 0.6], [4, 0.1, 0.25]]); beat += Number(TUNE[i + 1]); }
  if (beat !== bars * 4) throw new Error(`the tune is ${beat} beats, not ${bars * 4}`);
  CHORDS.slice(0, bars).forEach((c, bar) => NOTES[c].forEach((n, k) => { play(hz(n), (bar * 4 + k) * BEAT, 0.2, 0.9, [[1, 1, 1], [2, 0.15, 0.6]]); }));
  const peak = mix.reduce((m, v) => Math.max(m, Math.abs(v)), 0), wav = Buffer.alloc(44 + total * 2);
  wav.write('RIFF', 0); wav.writeUInt32LE(36 + total * 2, 4); wav.write('WAVEfmt ', 8); wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(RATE, 24); wav.writeUInt32LE(RATE * 2, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(total * 2, 40);
  for (let i = 0; i < total; i += 1) wav.writeInt16LE(Math.round(mix[i] / peak * 26000), 44 + i * 2);
  fs.writeFileSync(file, wav);
}

module.exports = { jingle };
