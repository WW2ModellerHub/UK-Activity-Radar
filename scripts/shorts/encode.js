// Frames and a sound bed into the finished MP4.
//
// The last half second fades into the first frame, words and all, so when
// YouTube loops the Short there is no seam: it reads as one film going round
// again, and a rewatch is one of the strongest signals a Short can send.
//
// The sound is first brought to YouTube's loudness, -14 LUFS, so a Short is
// never quieter than the one before it in the feed, nor turned down for being
// too loud: measured with ffmpeg's loudnorm, then one steady change of level,
// with a limiter keeping the odd peak (a ding) under -1.5 dB.
const { execFileSync, spawnSync } = require('child_process');
const path = require('path');

const LOOP_SECONDS = 0.5;
const LOUDNESS = { I: -14, TP: -1.5, LRA: 11 };

// Measure: ffmpeg prints the figures as JSON at the end.
const measureArgs = (file) => ['-hide_banner', '-nostats', '-i', file,
  '-af', `loudnorm=I=${LOUDNESS.I}:TP=${LOUDNESS.TP}:LRA=${LOUDNESS.LRA}:print_format=json`, '-f', 'null', '-'];
function parseLoudnorm(text) {
  const blocks = String(text || '').match(/\{[^{}]*"input_i"[^{}]*\}/g);
  return blocks ? JSON.parse(blocks[blocks.length - 1]) : null;
}
// The change: one gain for the whole film, then a limiter for the peaks
// (oversampled, so it catches the ones between samples). Null when there is
// nothing to hear.
function loudnessFilter(m, gain = m ? LOUDNESS.I - Number(m.input_i) : NaN) {
  if (!m || !Number.isFinite(Number(m.input_i)) || !Number.isFinite(gain)) return null;
  const limit = (10 ** (LOUDNESS.TP / 20)).toFixed(4);
  return `aresample=176400,volume=${gain.toFixed(2)}dB,alimiter=limit=${limit}:attack=2:release=80:level=false,aresample=48000`;
}
const measure = (file) => parseLoudnorm(spawnSync('ffmpeg', measureArgs(file), { encoding: 'utf8' }).stderr);

// The sound file brought to -14 LUFS, as a new WAV beside it (or the same file
// when it is silent). The limiter takes a little back, so it is measured
// again and the gain put right, until it is within half a unit.
function normalise(sound) {
  const first = measure(sound);
  let gain = first ? LOUDNESS.I - Number(first.input_i) : NaN;
  if (!loudnessFilter(first, gain)) return sound;
  const out = sound.replace(/(\.\w+)?$/, '-14lufs.wav');
  for (let i = 0; i < 4; i += 1) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', sound, '-af', loudnessFilter(first, gain), '-c:a', 'pcm_s16le', out]);
    const off = LOUDNESS.I - Number((measure(out) || {}).input_i);
    if (!Number.isFinite(off) || Math.abs(off) <= 0.5) break;
    gain += off;
  }
  return out;
}

// The ffmpeg arguments: the frames (00000.jpg, 00001.jpg, ...) at `fps`, the
// first frame held for the fade, the sound, `seconds` long in all.
function encodeArgs({ frames, sound, out, fps, seconds, fade = true }) {
  const film = ['-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-c:a', 'aac', '-b:a', '192k', '-t', String(seconds), '-movflags', '+faststart', out];
  // A film whose last frame already runs into its first needs no fade: over a
  // moving picture it would show as a double image.
  if (!fade) {
    return ['-y', '-loglevel', 'error', '-framerate', String(fps), '-i', path.join(frames, '%05d.jpg'), '-i', sound,
      '-vf', 'format=yuv420p', '-map', '0:v', '-map', '1:a', ...film];
  }
  const offset = Math.max(0, seconds - LOOP_SECONDS).toFixed(3);
  const graph = [
    `[0:v]settb=AVTB,fps=${fps},format=yuv420p[film]`,
    `[1:v]settb=AVTB,fps=${fps},format=yuv420p[start]`,
    `[film][start]xfade=transition=fade:duration=${LOOP_SECONDS}:offset=${offset},format=yuv420p[v]`,
  ].join(';');
  return ['-y', '-loglevel', 'error',
    '-framerate', String(fps), '-i', path.join(frames, '%05d.jpg'),
    '-loop', '1', '-framerate', String(fps), '-t', String(LOOP_SECONDS), '-i', path.join(frames, '00000.jpg'),
    '-i', sound,
    '-filter_complex', graph, '-map', '[v]', '-map', '2:a',
    ...film];
}

function encode(options) {
  const sound = options.loudness === false ? options.sound : normalise(options.sound);
  execFileSync('ffmpeg', encodeArgs({ ...options, sound }));
  return options.out;
}

module.exports = { encode, encodeArgs, LOOP_SECONDS, LOUDNESS, measureArgs, parseLoudnorm, loudnessFilter, normalise };
