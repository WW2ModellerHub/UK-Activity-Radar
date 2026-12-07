// Turn a screencast (JPEG frames + capture times) into a constant 30 fps clip.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const FFMPEG = process.env.FFMPEG_PATH || '/usr/bin/ffmpeg';

function encodeClip(clipDir) {
  const meta = JSON.parse(fs.readFileSync(path.join(clipDir, 'clip.json'), 'utf8'));
  const frames = meta.frames.filter(f => fs.existsSync(path.join(clipDir, 'frames', f.file)));
  if (frames.length < 2) throw new Error(`no frames in ${clipDir}`);
  const lines = ['ffconcat version 1.0'];
  frames.forEach((f, i) => {
    const next = frames[i + 1];
    lines.push(`file 'frames/${f.file}'`);
    lines.push(`duration ${Math.max(0.001, next ? next.t - f.t : 1 / 30).toFixed(4)}`);
  });
  lines.push(`file 'frames/${frames[frames.length - 1].file}'`);
  fs.writeFileSync(path.join(clipDir, 'frames.ffconcat'), lines.join('\n') + '\n');
  const [w, h] = meta.size;
  const out = path.join(clipDir, 'clip.mp4');
  execFileSync(FFMPEG, ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', 'frames.ffconcat',
    '-vf', `scale=${w}:${h}:force_original_aspect_ratio=decrease,pad=${w}:${h}:(ow-iw)/2:(oh-ih)/2:color=white,fps=30,format=yuv420p`,
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '16', '-an', 'clip.mp4'], { cwd: clipDir, stdio: 'inherit' });
  const dur = frames[frames.length - 1].t;
  console.log(`  encoded ${out}: ${frames.length} frames over ${dur.toFixed(1)}s (${(frames.length / dur).toFixed(1)} fps captured)`);
  return out;
}

module.exports = { encodeClip };
if (require.main === module) encodeClip(process.argv[2]);
