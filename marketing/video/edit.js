#!/usr/bin/env node
// Cut a finished video from recorded clips, as storyboard.js describes it:
// trims, cross-fades, burned-in captions, a data credit line and the end card.
//   node marketing/video/edit.js <video-id|all> [vertical|landscape]
// Output: marketing/video/out/final/<id>-<shape>.mp4, .gif (3 s) and .png.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { OverlayMaker } = require('./lib/overlays');
const STORY = require('./storyboard');

const FFMPEG = process.env.FFMPEG_PATH || '/usr/bin/ffmpeg';
const OUT = path.join(__dirname, 'out');
const XF = 0.45;          // cross-fade length, seconds
const END_SECONDS = 3.2;  // end card

function clipMeta(name, shape) {
  const dir = path.join(OUT, 'clips', `${name}-${shape}`);
  const meta = JSON.parse(fs.readFileSync(path.join(dir, 'clip.json'), 'utf8'));
  meta.file = path.join(dir, 'clip.mp4');
  meta.duration = meta.frames[meta.frames.length - 1].t;
  return meta;
}

// "tap+0.5" -> seconds into the clip, from its named marks.
function at(meta, spec) {
  if (typeof spec === 'number') return spec;
  const m = /^([a-z0-9_-]+)\s*([+-]\s*[\d.]+)?$/i.exec(spec);
  if (!m) throw new Error(`bad time ${spec}`);
  if (m[1] === 'end' && !meta.marks.some(k => k.name === 'end')) return meta.duration + Number((m[2] || '0').replace(/\s/g, ''));
  const mark = [...meta.marks].reverse().find(k => k.name === m[1]); // the last one: scenes may retry
  if (!mark) throw new Error(`no mark ${m[1]} in clip (has ${meta.marks.map(k => k.name).join(', ')})`);
  return Math.min(meta.duration, Math.max(0, mark.t + Number((m[2] || '0').replace(/\s/g, ''))));
}

async function build(id, shape, maker) {
  const sb = STORY[id];
  const v = sb[shape] || {};
  const segs = (v.segments || sb.segments).map(s => {
    const meta = clipMeta(s.clip, shape);
    const a = at(meta, s.from), b = at(meta, s.to);
    if (b - a < 1) throw new Error(`${id} segment ${s.from}..${s.to} too short (${(b - a).toFixed(2)}s)`);
    return { ...s, file: meta.file, a, len: b - a, size: meta.size };
  });
  const [W, H] = segs[0].size;
  // Where each segment starts on the output timeline.
  let t = 0; segs.forEach((s, i) => { s.start = t; t += s.len - (i < segs.length - 1 ? XF : 0); });
  const endStart = t - XF;
  const total = endStart + END_SECONDS;

  const args = ['-y', '-loglevel', 'error'];
  segs.forEach(s => args.push('-ss', s.a.toFixed(3), '-t', s.len.toFixed(3), '-i', s.file));
  const end = await maker.endCard(shape, { seconds: END_SECONDS, line: sb.endLine });
  args.push('-framerate', String(end.fps), '-i', path.join(end.dir, 'e%04d.png'));
  let n = segs.length + 1;
  const f = [];
  segs.forEach((s, i) => f.push(`[${i}:v]fps=30,scale=${W}:${H},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[s${i}]`));
  f.push(`[${segs.length}:v]fps=30,scale=${W}:${H},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[endc]`);
  let cur = 's0';
  segs.slice(1).forEach((s, i) => { f.push(`[${cur}][s${i + 1}]xfade=transition=fade:duration=${XF}:offset=${(s.start).toFixed(3)}[x${i + 1}]`); cur = `x${i + 1}`; });

  // Credit line over the footage (not the end card).
  if (sb.credit) {
    const png = await maker.credit(shape, sb.credit, v.capPos || sb.capPos);
    args.push('-loop', '1', '-t', endStart.toFixed(3), '-i', png);
    f.push(`[${n}:v]format=rgba[cr]`, `[${cur}][cr]overlay=0:0:eof_action=pass[wc]`); cur = 'wc'; n++;
  }
  // Captions.
  // Captions may be functions of the take's recorded facts, so live figures
  // on screen and in the caption always come from the same recording.
  const facts = [...new Set(segs.map(s => s.clip))].flatMap(c => clipMeta(c, shape).facts).join('\n');
  for (const [k, c0] of (v.captions || sb.captions).entries()) {
    const c = { ...c0, text: typeof c0.text === 'function' ? c0.text(facts) : c0.text, sub: typeof c0.sub === 'function' ? c0.sub(facts) : c0.sub };
    if (!c.text) continue;
    const seg = segs[c.seg || 0];
    const start = seg.start + (typeof c.at === 'string' ? at(clipMeta(seg.clip, shape), c.at) - seg.a : (c.at || 0));
    const dur = c.dur || 2.5;
    const png = await maker.caption(shape, { ...c, pos: v.capPos || sb.capPos });
    args.push('-loop', '1', '-t', dur.toFixed(3), '-i', png);
    const fin = c.kind === 'hook' && start < 0.1 ? '' : 'fade=in:st=0:d=0.22:alpha=1,';
    f.push(`[${n}:v]format=rgba,${fin}fade=out:st=${(dur - 0.25).toFixed(3)}:d=0.25:alpha=1,setpts=PTS+${start.toFixed(3)}/TB[c${k}]`,
      `[${cur}][c${k}]overlay=0:0:eof_action=pass[wc${k}]`);
    cur = `wc${k}`; n++;
  }
  f.push(`[${cur}][endc]xfade=transition=fade:duration=${XF}:offset=${endStart.toFixed(3)},format=yuv420p[out]`);

  const finalDir = path.join(OUT, 'final'); fs.mkdirSync(finalDir, { recursive: true });
  const base = path.join(finalDir, `${id}-${shape}`);
  args.push('-filter_complex', f.join(';'), '-map', '[out]', '-r', '30', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18',
    '-profile:v', 'high', '-level', shape === 'vertical' ? '4.2' : '4.1', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-an', `${base}.mp4`);
  execFileSync(FFMPEG, args, { stdio: 'inherit' });

  // 3-second GIF and a still, from the moment the storyboard picks.
  const thumbAt = (v.thumb ?? sb.thumb ?? 1);
  const tStart = typeof thumbAt === 'string' ? segs[0].start + at(clipMeta(segs[0].clip, shape), thumbAt) - segs[0].a : thumbAt;
  const gw = shape === 'vertical' ? 480 : 640;
  execFileSync(FFMPEG, ['-y', '-loglevel', 'error', '-ss', tStart.toFixed(2), '-t', '3', '-i', `${base}.mp4`, '-vf',
    `fps=12,scale=${gw}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=160[p];[b][p]paletteuse=dither=bayer:bayer_scale=4`, `${base}.gif`]);
  const still = v.still ?? sb.still ?? tStart + 1;
  execFileSync(FFMPEG, ['-y', '-loglevel', 'error', '-ss', String(still), '-i', `${base}.mp4`, '-frames:v', '1', `${base}.png`]);
  const mb = fs.statSync(`${base}.mp4`).size / 1e6;
  console.log(`${id}-${shape}: ${total.toFixed(1)}s, ${mb.toFixed(1)} MB -> ${base}.mp4`);
  return { id, shape, seconds: total, mb };
}

async function main() {
  const [which = 'all', only] = process.argv.slice(2);
  const ids = which === 'all' ? Object.keys(STORY) : [which];
  const shapes = only ? [only] : ['vertical', 'landscape'];
  const maker = new OverlayMaker(path.join(OUT, 'overlays'));
  await maker.open();
  try {
    for (const id of ids) for (const shape of shapes) await build(id, shape, maker);
  } finally { await maker.close(); }
}

main().catch(e => { console.error(e.stack || e.message); process.exit(1); });
