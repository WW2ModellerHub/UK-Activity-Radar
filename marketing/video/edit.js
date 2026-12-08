#!/usr/bin/env node
// Cut a finished video from recorded clips, as storyboard.js describes it:
// trims, varied transitions, camera punch-ins, screenshot pop-ins, captions
// that build word by word, a progress bar, a data credit line and the end card.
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

// Transitions into each segment when the storyboard names none: varied, but
// all quick. The end card always arrives with a zoom.
const TRANSITIONS = ['smoothleft', 'circleopen', 'slideup', 'fadewhite', 'wipeleft'];
const END_TRANSITION = 'zoomin';

// A value that eases between keyframes [[t, v], ...] as an ffmpeg expression of t.
function eased(keys) {
  const k = [...keys].sort((p, q) => p[0] - q[0]);
  let e = k[k.length - 1][1].toFixed(4);
  for (let i = k.length - 2; i >= 0; i--) {
    const [t0, v0] = k[i], [t1, v1] = k[i + 1];
    const span = Math.max(0.001, t1 - t0);
    const s = `clip((t-${t0.toFixed(3)})/${span.toFixed(3)},0,1)`;
    e = `if(lt(t,${t1.toFixed(3)}),${v0.toFixed(4)}+${(v1 - v0).toFixed(4)}*${s}*${s}*(3-2*${s}),${e})`;
  }
  return e;
}

// Camera keyframes for one segment: [{t, z, x, y}] in segment seconds,
// z the zoom (1 = as recorded), x/y the point zoomed towards (0..1).
function cameraKeys(seg, meta, isFirst) {
  const rel = (spec) => at(meta, spec) - seg.a;
  if (seg.cam) return seg.cam.map(([t, z, x = 0.5, y = 0.5]) => ({ t: typeof t === 'string' ? rel(t) : t, z, x, y }));
  const keys = [];
  // Opening shot: start punched in and pull out, so frame one already moves.
  if (isFirst) keys.push({ t: 0, z: 1.16, x: 0.5, y: 0.45 }, { t: 1.1, z: 1.0, x: 0.5, y: 0.45 });
  else keys.push({ t: 0, z: 1.0, x: 0.5, y: 0.5 });
  // A punch-in on the tap: where the finger landed, then back out.
  if (seg.punch) {
    const taps = meta.marks.filter(m => m.name === '@tap' && m.t >= seg.a && m.t <= seg.a + seg.len);
    const tap = taps[taps.length - 1];
    const tt = tap ? tap.t - seg.a : rel(seg.punch.at || 'tap');
    const fx = tap ? tap.x : (seg.punch.x ?? 0.5), fy = tap ? tap.y : (seg.punch.y ?? 0.5);
    const z = seg.punch.z || 1.32;
    keys.push({ t: Math.max(0.05, tt - 0.35), z: 1.0, x: fx, y: fy }, { t: tt + 0.05, z, x: fx, y: fy },
      { t: tt + 0.55, z, x: fx, y: fy }, { t: tt + 1.05, z: 1.0, x: fx, y: fy });
  }
  // Then a slow push, so nothing sits still.
  const last = keys[keys.length - 1];
  if (seg.len - last.t > 1.5) keys.push({ t: seg.len, z: 1.05, x: last.x, y: last.y });
  return keys;
}

function cameraFilter(keys, W, H) {
  if (keys.every(k => Math.abs(k.z - 1) < 1e-3)) return '';
  const Z = eased(keys.map(k => [k.t, k.z])), X = eased(keys.map(k => [k.t, k.x])), Y = eased(keys.map(k => [k.t, k.y]));
  return `,scale=w='trunc(${W}*(${Z})/2)*2':h=-2:eval=frame:flags=bicubic,crop=${W}:${H}:x='(in_w-${W})*(${X})':y='(in_h-${H})*(${Y})'`;
}

// A still from a clip, cropped to [x, y, w, h] fractions: the "screenshot".
function grab(meta, spec, crop, file) {
  const t = at(meta, spec);
  const [x, y, w, h] = crop || [0, 0, 1, 1];
  execFileSync(FFMPEG, ['-y', '-loglevel', 'error', '-ss', t.toFixed(3), '-i', meta.file, '-frames:v', '1',
    '-vf', `crop=trunc(iw*${w}):trunc(ih*${h}):trunc(iw*${x}):trunc(ih*${y})`, file]);
  return file;
}

async function build(id, shape, maker) {
  const sb = STORY[id];
  const v = sb[shape] || {};
  const pick = (k) => v[k] ?? sb[k];
  const segs = pick('segments').map(s => {
    const meta = clipMeta(s.clip, shape);
    const a = at(meta, s.from), b = at(meta, s.to);
    if (b - a < 1) throw new Error(`${id} segment ${s.from}..${s.to} too short (${(b - a).toFixed(2)}s)`);
    return { ...s, meta, file: meta.file, a, len: b - a, size: meta.size };
  });
  const [W, H] = segs[0].size;
  // Where each segment starts on the output timeline.
  let t = 0; segs.forEach((s, i) => { s.start = t; t += s.len - (i < segs.length - 1 ? XF : 0); });
  const endStart = t - XF;
  const total = endStart + END_SECONDS;
  const segTime = (segIndex, spec) => { const s = segs[segIndex || 0]; return s.start + (typeof spec === 'string' ? at(s.meta, spec) - s.a : (spec || 0)); };

  const args = ['-y', '-loglevel', 'error'];
  segs.forEach(s => args.push('-ss', s.a.toFixed(3), '-t', s.len.toFixed(3), '-i', s.file));
  const end = await maker.endCard(shape, { seconds: END_SECONDS, line: sb.endLine });
  args.push('-framerate', String(end.fps), '-i', end.pattern);
  let n = segs.length + 1;
  const f = [];
  segs.forEach((s, i) => f.push(`[${i}:v]fps=30,scale=${W}:${H},setsar=1,setpts=PTS-STARTPTS${cameraFilter(cameraKeys(s, s.meta, i === 0), W, H)},format=yuv420p[s${i}]`));
  f.push(`[${segs.length}:v]fps=30,scale=${W}:${H},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[endc]`);
  let cur = 's0';
  segs.slice(1).forEach((s, i) => {
    const tr = s.tr || TRANSITIONS[i % TRANSITIONS.length];
    f.push(`[${cur}][s${i + 1}]xfade=transition=${tr}:duration=${XF}:offset=${(s.start).toFixed(3)}[x${i + 1}]`); cur = `x${i + 1}`;
  });
  const lay = (input, label, x = 0, y = 0) => { f.push(`[${cur}][${input}]overlay=${x}:${y}:eof_action=pass[${label}]`); cur = label; };

  // Credit line over the footage (not the end card).
  if (sb.credit) {
    const png = await maker.credit(shape, sb.credit, pick('capPos'));
    args.push('-loop', '1', '-t', endStart.toFixed(3), '-i', png);
    f.push(`[${n}:v]format=rgba[cr]`); lay('cr', 'wc'); n++;
  }

  // Screenshot pop-ins: dim the footage, flash like a shutter, fly the card in.
  for (const [k, p] of (pick('pops') || []).entries()) {
    const seg = segs[p.seg || 0];
    let img;
    if (p.file) img = path.join(OUT, 'clips', `${p.clip || seg.clip}-${shape}`, p.file);
    else img = grab(p.clip ? clipMeta(p.clip, shape) : seg.meta, p.from, p.crop, path.join(OUT, 'overlays', `grab-${id}-${shape}-${k}.png`));
    if (!fs.existsSync(img)) { console.warn(`  (no ${img}: pop-in skipped)`); continue; }
    const start = segTime(p.seg, p.at), dur = p.dur || 3;
    const pop = await maker.popin(shape, { img, label: p.label, seconds: dur, side: p.side || (shape === 'landscape' ? 'right' : 'center'), maxW: p.maxW, maxH: p.maxH });
    f.push(`color=c=black:s=${W}x${H}:d=${dur.toFixed(3)},format=rgba,colorchannelmixer=aa=0.42,fade=in:st=0:d=0.3:alpha=1,fade=out:st=${(dur - 0.4).toFixed(3)}:d=0.4:alpha=1,setpts=PTS+${start.toFixed(3)}/TB[dim${k}]`);
    lay(`dim${k}`, `wd${k}`);
    args.push('-framerate', String(pop.fps), '-i', pop.pattern);
    f.push(`[${n}:v]format=rgba,setpts=PTS+${start.toFixed(3)}/TB[pp${k}]`); lay(`pp${k}`, `wp${k}`, pop.x, pop.y); n++;
    f.push(`color=c=white:s=${W}x${H}:d=0.28,format=rgba,colorchannelmixer=aa=0.7,fade=out:st=0:d=0.28:alpha=1,setpts=PTS+${start.toFixed(3)}/TB[fl${k}]`);
    lay(`fl${k}`, `wf${k}`);
  }

  // Captions that build word by word.
  // Captions may be functions of the take's recorded facts, so live figures
  // on screen and in the caption always come from the same recording.
  const facts = [...new Set(segs.map(s => s.clip))].flatMap(c => clipMeta(c, shape).facts).join('\n');
  for (const [k, c0] of pick('captions').entries()) {
    const c = { ...c0, text: typeof c0.text === 'function' ? c0.text(facts) : c0.text, sub: typeof c0.sub === 'function' ? c0.sub(facts) : c0.sub };
    if (!c.text) continue;
    const start = segTime(c.seg, c.at);
    const dur = c.dur || 2.5;
    const cap = await maker.kinetic(shape, { ...c, pos: pick('capPos') }, dur);
    args.push('-framerate', String(cap.fps), '-i', cap.pattern);
    f.push(`[${n}:v]format=rgba,setpts=PTS+${start.toFixed(3)}/TB[c${k}]`); lay(`c${k}`, `wc${k}`, cap.x, cap.y); n++;
  }

  // A thin progress bar along the top, in the logo green.
  f.push(`color=c=0x54d7a5:s=${W}x${shape === 'vertical' ? 10 : 7}:d=${endStart.toFixed(3)},format=rgba[pb]`);
  f.push(`[${cur}][pb]overlay=x='-w+w*t/${endStart.toFixed(3)}':y=0:eof_action=pass[wpb]`); cur = 'wpb';

  f.push(`[${cur}][endc]xfade=transition=${END_TRANSITION}:duration=${XF}:offset=${endStart.toFixed(3)},format=yuv420p[out]`);

  const finalDir = path.join(OUT, 'final'); fs.mkdirSync(finalDir, { recursive: true });
  const base = path.join(finalDir, `${id}-${shape}`);
  args.push('-filter_complex', f.join(';'), '-map', '[out]', '-r', '30', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18',
    '-profile:v', 'high', '-level', shape === 'vertical' ? '4.2' : '4.1', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-an', `${base}.mp4`);
  execFileSync(FFMPEG, args, { stdio: 'inherit' });

  // 3-second GIF and a still, from the moment the storyboard picks.
  const thumbAt = pick('thumb') ?? 1;
  // A mark names a moment in whichever segment shows it.
  const inSeg = typeof thumbAt === 'string' ? segs.findIndex(s => { try { const t = at(s.meta, thumbAt); return t >= s.a && t <= s.a + s.len; } catch { return false; } }) : -1;
  const tStart = Math.min(total - 3.2, typeof thumbAt === 'string' ? segTime(Math.max(0, inSeg), thumbAt) : thumbAt);
  const gw = shape === 'vertical' ? 480 : 640;
  execFileSync(FFMPEG, ['-y', '-loglevel', 'error', '-ss', tStart.toFixed(2), '-t', '3', '-i', `${base}.mp4`, '-vf',
    `fps=12,scale=${gw}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=160[p];[b][p]paletteuse=dither=bayer:bayer_scale=4`, `${base}.gif`]);
  const still = pick('still') ?? tStart + 1;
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
