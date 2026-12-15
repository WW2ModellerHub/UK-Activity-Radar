#!/usr/bin/env node
// Film vertical clips of the live TV map for YouTube Shorts, TikTok and Reels.
//
//   node scripts/shorts/record.js --kinds landings --clips 2
//
// Opens /tv?shorts=1 (the tall 1080 x 1920 layout) in a headless browser and
// films whole scenes: each clip starts as the map lands on a scene and ends as
// the next one begins. It needs ffmpeg to turn the captured frames into an
// MP4 the apps accept (H.264, 30 fps, no sound: add music in the app).
//
// Options:
//   --kinds a,b    only these kinds of scene (landings, late, planes, trains,
//                  board, roads, fact, sky, special, ...); any, when left out
//   --clips N      how many scenes to film, one MP4 each (default 1)
//   --seconds N    longest clip (default 40)
//   --base URL     the site (default https://activityradar.uk, or SHORTS_BASE_URL)
//   --out DIR      where the MP4s go (default shorts-output)
//   --night on|off force the dark or light look (default: the site's own)
//   --flight       start each clip with the map flying there (dots hidden)
//   --static DIR   serve tv.html, tv.js and tv.css from this folder instead of
//                  the site's (to film a change before it is deployed)

const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('@playwright/test');

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
const OUT = path.resolve(option('out', 'shorts-output'));
const CLIPS = Math.max(1, Number(option('clips', 1)) || 1);
const SECONDS = Math.max(5, Number(option('seconds', 40)) || 40);
const KINDS = option('kinds', '');
const NIGHT = option('night', '');
const STATIC = option('static', '');
const FLIGHT = process.argv.includes('--flight');

function tvUrl() {
  const q = new URLSearchParams({ shorts: '1', chat: 'off', subscribe: 'off' });
  if (KINDS) q.set('kinds', KINDS);
  if (NIGHT) q.set('night', NIGHT);
  return `${BASE}/tv?${q}`;
}

// The scene card leaves (gains .out) as the map sets off for the next scene.
const cardLeaves = (page, timeout) => page.waitForFunction(() => document.getElementById('scene').classList.contains('out'), null, { timeout, polling: 100 });
const cardArrives = (page, timeout) => page.waitForFunction(() => !document.getElementById('scene').classList.contains('out'), null, { timeout, polling: 100 });

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const raw = fs.mkdtempSync(path.join(OUT, '.raw-'));
  // CHROME_PATH: a Chromium of your own, when Playwright's is not installed.
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const context = await browser.newContext({ viewport: { width: 1080, height: 1920 } });
  const page = await context.newPage();
  if (STATIC) {
    const serve = (file, type) => (r) => r.fulfill({ contentType: type, body: fs.readFileSync(path.join(STATIC, file)) });
    await page.route('**/tv?*', serve('tv.html', 'text/html'));
    await page.route('**/static/tv.js*', serve('tv.js', 'text/javascript'));
    await page.route('**/static/tv.css*', serve('tv.css', 'text/css'));
  }
  // Frames straight from Chromium, each stamped with when it was drawn, so a
  // clip is cut exactly where its scene starts and ends. (Playwright's own
  // recording drifts seconds from the clock, which cut into the scene before.)
  const cdp = await context.newCDPSession(page);
  let clip = null;                         // the clip being filmed: { frames: [[file, time]] }
  cdp.on('Page.screencastFrame', ({ data, metadata, sessionId }) => {
    cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {});
    if (!clip) return;
    const file = path.join(clip.dir, `${String(clip.frames.length).padStart(5, '0')}.jpg`);
    fs.writeFileSync(file, Buffer.from(data, 'base64'));
    clip.frames.push([file, metadata.timestamp]);
  });
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: 1080, maxHeight: 1920, everyNthFrame: 1 });
  const clips = [];
  try {
    await page.goto(tvUrl(), { waitUntil: 'domcontentloaded' });
    // Let the first scene settle (the map and its dots load), then film from
    // the next change on, so every clip is a whole scene.
    await cardArrives(page, 60000);
    for (let n = 0; n < CLIPS; n += 1) {
      await cardLeaves(page, 90000);
      const dir = path.join(raw, `clip-${n}`);
      fs.mkdirSync(dir);
      const start = () => { clip = { dir, frames: [], from: Date.now() / 1000 }; };
      // A clip opens as the scene lands, the map full and the card sliding in:
      // the flight there hides the dots, a dark empty opening viewers swipe past.
      if (FLIGHT) start();
      await cardArrives(page, 30000);
      if (!FLIGHT) start();
      await Promise.race([cardLeaves(page, SECONDS * 1000).catch(() => {}), page.waitForTimeout(SECONDS * 1000 - 1500)]);
      clip.to = Date.now() / 1000;
      clip.kind = await page.evaluate(() => document.getElementById('kicker').textContent.trim());
      clips.push(clip);
      console.log(`clip ${n + 1}: ${clip.kind || 'scene'} (${(clip.to - clip.from).toFixed(1)} s, ${clip.frames.length} frames)`);
      clip = null;
    }
  } finally {
    await cdp.send('Page.stopScreencast').catch(() => {});
    await context.close();
    await browser.close();
  }
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  clips.forEach((c, i) => {
    if (!c.frames.length) return;
    // Each frame stays on screen until the next was drawn: ffmpeg's concat
    // list with those times, made into a steady 30 frames a second.
    const lines = c.frames.map(([file, time], k) => {
      const next = k + 1 < c.frames.length ? c.frames[k + 1][1] : c.to;
      return `file '${file}'\nduration ${Math.max(0.001, next - time).toFixed(4)}`;
    });
    const list = path.join(c.dir, 'frames.txt');
    fs.writeFileSync(list, `${lines.join('\n')}\nfile '${c.frames[c.frames.length - 1][0]}'\n`);
    const name = `${stamp}-${String(i + 1).padStart(2, '0')}-${(c.kind || 'scene').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')}.mp4`;
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', list,
      '-vf', 'fps=30,scale=1080:1920:flags=lanczos,format=yuv420p', '-an', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18',
      '-movflags', '+faststart', path.join(OUT, name)]);
    console.log(`saved ${path.join(OUT, name)}`);
  });
  if (!process.env.SHORTS_KEEP_RAW) fs.rmSync(raw, { recursive: true, force: true });
}

main().catch((err) => { console.error(err); process.exit(1); });
