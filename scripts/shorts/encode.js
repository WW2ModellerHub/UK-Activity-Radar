// Frames and a sound bed into the finished MP4.
//
// The last half second fades into the first frame, words and all, so when
// YouTube loops the Short there is no seam: it reads as one film going round
// again, and a rewatch is one of the strongest signals a Short can send.
const { execFileSync } = require('child_process');
const path = require('path');

const LOOP_SECONDS = 0.5;

// The ffmpeg arguments: the frames (00000.jpg, 00001.jpg, ...) at `fps`, the
// first frame held for the fade, the sound, `seconds` long in all.
function encodeArgs({ frames, sound, out, fps, seconds }) {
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
    '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-c:a', 'aac', '-b:a', '192k',
    '-t', String(seconds), '-movflags', '+faststart', out];
}

function encode(options) {
  execFileSync('ffmpeg', encodeArgs(options));
  return options.out;
}

module.exports = { encode, encodeArgs, LOOP_SECONDS };
