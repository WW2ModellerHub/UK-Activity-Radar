// The sound under a story Short, timed to its timeline (timeline.js).
//
// Real sounds (CC0, from scripts/shorts/sounds/, see its README) for what
// moves: a whoosh as the map dives, a swish as each card lands, a clock tick
// each second of a question's countdown and a ding on the answer. Under them
// a low hum made here, and a chime to open (and to close, in the long cut).
//
// Sounds you add yourself go in shorts-sounds/ (or SHORTS_SOUNDS), kept out
// of git because YouTube Audio Library files can't be shared:
//   train-horn.*  played as a train story's map lands on its train
//   jet.*         the same for a plane story
//   music.*       played quietly under the whole Short, in place of the hum
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { revealAt, ticks } = require('./timeline.js');

const OURS = path.join(__dirname, 'sounds');
const KINDS = /\.(mp3|wav|ogg|opus|m4a|flac)$/i;

// A sound you added, by name (train-horn, jet, music), or null.
function added(name, dir = process.env.SHORTS_SOUNDS || 'shorts-sounds') {
  const folder = path.resolve(dir);
  if (!fs.existsSync(folder)) return null;
  const file = fs.readdirSync(folder).sort().find((f) => KINDS.test(f) && f.replace(KINDS, '').toLowerCase() === name);
  return file ? path.join(folder, file) : null;
}

const chime = (a, b, c) => `aevalsrc='0.5*sin(2*PI*${a}*t)*exp(-3*t)+0.5*sin(2*PI*${b}*(t-0.45))*exp(-3*(t-0.45))*gte(t,0.45)+0.5*sin(2*PI*${c}*(t-0.9))*exp(-2.5*(t-0.9))*gte(t,0.9)':d=3.5:s=44100`;
const HUM = (seconds) => `aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.06*sin(2*PI*110.5*t)+0.03*sin(2*PI*164.8*t)':d=${seconds}:s=44100`;

// What plays when: [{ name, src, at, gain, lavfi?, loop? }], seconds from the start.
//   tl:      a timeline (timeline.js)
//   reveal:  0 or 1 when the hook is a question answered by that card, else null
//   kinds:   the story's kinds ('t' trains, 'a' planes, 'b' buses)
//   extra:   { horn, jet, music }: files you added (see added())
function soundPlan(tl, { reveal = null, kinds = 't', extra = {} } = {}) {
  const seconds = tl.seconds;
  const cues = [];
  const ask = reveal === 0 || reveal === 1;
  if (extra.music) cues.push({ name: 'music', src: extra.music, at: 0, gain: 0.22, loop: true });
  else cues.push({ name: 'hum', src: HUM(seconds), lavfi: true, at: 0, gain: 1 });
  cues.push({ name: 'open', src: chime(659, 523, 392), lavfi: true, at: 0.15, gain: 0.7 });
  // The whoosh is loudest 0.61 s in: there as the dive is at its fastest.
  cues.push({ name: 'whoosh', src: path.join(OURS, 'whoosh.opus'), at: Math.max(0, (tl.dive[0] + tl.dive[1]) / 2 - 0.61), gain: 0.55 });
  const arrive = /t/.test(kinds) ? extra.horn : /a/.test(kinds) ? extra.jet : null;
  if (arrive) cues.push({ name: /t/.test(kinds) ? 'train-horn' : 'jet', src: arrive, at: Math.max(0, tl.dive[1] - 0.3), gain: 0.6 });
  for (const key of ['card0In', 'card1In']) cues.push({ name: 'swish', src: path.join(OURS, 'swish.opus'), at: tl[key][0], gain: 0.45 });
  if (ask) for (const at of ticks(tl, reveal)) cues.push({ name: 'tick', src: path.join(OURS, 'tick.opus'), at, gain: 3.2 });
  cues.push({ name: 'ding', src: path.join(OURS, 'ding.opus'), at: ask ? revealAt(tl, reveal) : tl.card1In[0], gain: 0.9 });
  if (tl.endIn[0] < seconds) cues.push({ name: 'close', src: chime(392, 523, 659), lavfi: true, at: tl.endIn[0], gain: 0.7 });
  return cues.filter((c) => c.at < seconds);
}

// The ffmpeg arguments that mix a plan into one stereo WAV, `seconds` long.
function soundArgs(cues, seconds, file) {
  const inputs = [], chains = [];
  cues.forEach((c, i) => {
    if (c.lavfi) inputs.push('-f', 'lavfi', '-i', c.src);
    else if (c.loop) inputs.push('-stream_loop', '-1', '-i', c.src);
    else inputs.push('-i', c.src);
    const ms = Math.round(c.at * 1000);
    const fades = c.name === 'hum' || c.name === 'music' ? `,afade=t=in:d=${c.name === 'music' ? 0.5 : 1},afade=t=out:st=${Math.max(0, seconds - 1.5)}:d=1.5` : '';
    chains.push(`[${i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:${seconds}${fades},volume=${c.gain},adelay=${ms}:all=1[s${i}]`);
  });
  const mix = `${cues.map((_, i) => `[s${i}]`).join('')}amix=inputs=${cues.length}:normalize=0:duration=longest,alimiter=limit=0.9,apad,atrim=0:${seconds},aformat=channel_layouts=stereo[out]`;
  return ['-y', '-loglevel', 'error', ...inputs, '-filter_complex', [...chains, mix].join(';'), '-map', '[out]', '-c:a', 'pcm_s16le', file];
}

function soundBed(file, tl, options = {}) {
  const extra = { horn: added('train-horn'), jet: added('jet'), music: added('music'), ...(options.extra || {}) };
  const cues = soundPlan(tl, { ...options, extra });
  execFileSync('ffmpeg', soundArgs(cues, tl.seconds, file));
  return cues;
}

module.exports = { soundPlan, soundArgs, soundBed, added };
