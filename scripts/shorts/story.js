#!/usr/bin/env node
// Story Shorts: a vertical video about one thing happening on Britain's
// railways or in its skies right now, with a hook, a dive from the whole
// country down to it, and two cards that tell the story. Two cuts of each:
// a quick one (13 s, ends on the answer and loops) and a long one (24.5 s,
// with an end card). See timeline.js.
//
//   node scripts/shorts/story.js --story late
//   node scripts/shorts/story.js --story all          # one of each that has a story now
//
// Stories (stories.js builds the words from the site's live data):
//   late      the latest passenger train whose delay National Rail explains
//   plane     a military, rescue or police aircraft (else any notable one) from the TV feed
//   airliner  a big or rare airliner: an A380, a 747, a giant freighter
//   test      a Network Rail test train on the move
//   special   a special passenger train (railtour, charter)
//   race      train against car, leaving now
//   landings  a line of planes on final approach to one airport
//   buses     every bus on the road in one city
//   rain      heavy rain over a city, and the trains it is making late
//   fact      a station with something odd about it (a different one each day)
//
// Options:
//   --base URL   the site (default https://activityradar.uk, or SHORTS_BASE_URL)
//   --out DIR    where the MP4s go (default shorts-output)
//   --stills     five stills per story (a contact sheet) instead of the video
//   --cut C      quick, long or both (default both)
//   --hook H     ask (default): the hook is a question, a bar counts down to
//                the card that answers it; tell: the hook says it outright
//
// Each Short is numbered in the series ("Britain right now, part 12") and
// gets a .txt beside it with its title, description and tags (series.js).
//
// Needs ffmpeg and Playwright's Chromium. Each video is H.264 with AAC sound
// (sound.js: real CC0 sounds timed to the video, your own horn, jet or music
// from shorts-sounds/), brought to YouTube's loudness (-14 LUFS).

const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('@playwright/test');
const { asked, lateStory, planeStory, airlinerStory, trainStory, raceStory, landingsStory, placeQueue, busesStory, rainStory, factStory, nearestCity, nice } = require('./stories');
const { encode } = require('./encode.js');
const { TIMELINES } = require('./timeline.js');
const { soundBed } = require('./sound.js');
const series = require('./series.js');

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}
const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
const OUT = path.resolve(option('out', 'shorts-output'));
const WANT = option('story', 'late');
const STILLS = process.argv.includes('--stills');
const CUTS = { both: ['quick', 'long'], quick: ['quick'], long: ['long'] }[option('cut', 'both')];
const HOOK = option('hook', 'ask');
if (!CUTS || !['ask', 'tell'].includes(HOOK)) { console.error('--cut is quick, long or both; --hook is ask or tell'); process.exit(2); }
const FPS = 30;

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  // The page is served from the site's own address, so its map tiles and
  // vendor files load just as they do on the live TV.
  await page.route(`${BASE}/__story`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'story.html')) }));
  await page.route(`${BASE}/__shorts/timeline.js`, (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(__dirname, 'timeline.js')) }));
  const get = async (url) => {
    const r = await page.request.get(BASE + url, { timeout: 30000 });
    if (!r.ok()) throw new Error(`${url}: ${r.status()}`);
    return r.json();
  };
  const find = makeFinder(get);
  try {
    const stories = await pick(get, find);
    if (!stories.length) { console.log(`No ${WANT} story right now.`); return; }
    const config = await get('/api/map/config');
    const national = (await get('/api/rail/lines/national')).lines.map((l) => l.points);
    for (let story of stories) {
      const rows = (await get(`/api/tv/positions?w=-8&s=49.8&e=2&n=61&kinds=${story.kinds}`)).rows;
      if (story.focus.icon === 'plane') {
        const me = rows.find((r) => r[0] === 'a' && r[5] === story.focus.match);
        if (me) Object.assign(story.focus, { lat: me[1], lon: me[2], heading: me[3] });
      }
      if (story.queue) {
        story = placeQueue(story, rows);
        if (!story) { console.log('No landings story right now: the queue has broken up.'); continue; }
      }
      const detail = await railNear(get, story);
      if (HOOK === 'ask') story = asked(story);
      // One number for the story, whichever cuts of it are made: post one cut.
      const episode = STILLS ? null : series.nextEpisode(OUT);
      if (episode) story = { ...story, hook: { ...story.hook, tag: `#${episode} · ${story.hook.tag}` } };
      for (const cut of CUTS) {
        await page.goto(`${BASE}/__story`);
        const told = { ...story, cut };
        await page.evaluate(([u, r, rails, s]) => window.setup(u, r, rails, s), [config.night_tile_url || config.tile_url, rows, { national, detail }, told]);
        const file = await film(page, told);
        if (!STILLS) series.record(OUT, file, told, { episode, hook: HOOK });
        console.log(`saved ${file}`);
      }
    }
  } finally {
    await browser.close();
  }
}

// Each wanted story that has something to say right now.
async function pick(get, find) {
  const wanted = WANT === 'all' ? ['late', 'plane', 'airliner', 'test', 'special', 'race', 'landings', 'buses', 'rain', 'fact'] : WANT.split(',');
  const sky = (await get('/api/tv/positions?w=-8&s=49.8&e=2&n=61&kinds=a')).rows;
  const vertical = (s) => {
    const callsign = ((s.stats || []).find((x) => x.label === 'callsign') || {}).value;
    const row = callsign && sky.find((r) => r[5] === callsign);
    return row && typeof row[8] === 'number' ? Math.sign(row[8]) : null;
  };
  const now = new Date();
  const tv = await get('/api/tv');
  const scene = (kind, test = () => true) => (tv.scenes || []).filter((s) => s.kind === kind && s.news !== false && test(s)).sort((a, b) => b.score - a.score)[0];
  // A test train going somewhere tells a better story than one round a depot.
  const going = (s) => { const [from, to] = String(s.why || '').replace(/^.*?:\s*/, '').split(/\s+to\s+/); return Boolean(to) && from.replace(/^\S+\s+/, '') !== to; };
  // The biggest of a kind: the longest queue to land, the city with the most buses.
  const most = (kind, build) => (tv.scenes || []).filter((x) => x.kind === kind).sort((a, b) => (b.count || 0) - (a.count || 0))
    .map((x) => build(x, now)).find(Boolean) || null;
  const out = [];
  for (const kind of wanted) {
    let story = null;
    if (kind === 'late') story = await lateStory(await lateTrains(get), await incidents(get), find, now);
    if (kind === 'plane') { const s = scene('planes', (x) => /^military|rescue|emergency|police/i.test(x.why || '')) || scene('planes'); story = s && planeStory(s, now, vertical(s)); }
    if (kind === 'airliner') {
      // The rarest sight first (an A380 before a 747), then the TV's own score.
      story = (tv.scenes || []).filter((x) => x.kind === 'planes' && !/^military/i.test(x.why || ''))
        .map((s) => airlinerStory(s, now, vertical(s))).filter(Boolean).sort((a, b) => a.rank - b.rank)[0] || null;
    }
    if (kind === 'test') { const s = scene('rare', (x) => x.key !== 'rare:now' && going(x)) || scene('rare', (x) => x.key !== 'rare:now'); story = s && trainStory(s, now); }
    if (kind === 'special') { const s = scene('special'); story = s && trainStory(s, now); }
    if (kind === 'race') { const s = scene('race'); story = s && raceStory(s, now); }
    if (kind === 'landings') story = most('landings', landingsStory);
    if (kind === 'buses') story = most('buses', busesStory);
    if (kind === 'rain') story = (tv.scenes || []).filter((x) => x.kind === 'rain').map((x) => rainStory(x, now)).filter(Boolean)[0] || null;
    if (kind === 'fact') {
      const facts = (tv.scenes || []).filter((x) => x.kind === 'fact').map((x) => factStory(x, now)).filter(Boolean).sort((a, b) => (a.name < b.name ? -1 : 1));
      story = facts.length ? facts[Math.floor(now / 864e5) % facts.length] : null;   // a different one each day
    }
    if (story && story.near !== false && !(story.places || []).length && story.focus) story.places = await nearby(get, story);
    if (story) out.push(story); else console.log(`No ${kind} story right now.`);
  }
  return out;
}

// The latest trains, with their company and route from the trains-near lookup.
async function lateTrains(get) {
  const rows = (await get('/api/tv/positions?w=-8&s=49.8&e=2&n=61&kinds=t')).rows
    .filter((r) => typeof r[3] === 'number' && r[3] >= 20 && /^[129][A-Z]\d{2}$/.test(r[4] || '')).sort((a, b) => b[3] - a[3]).slice(0, 12);
  const out = [];
  for (const r of rows) {
    const near = (await get(`/api/trains/near?lat=${r[1]}&lon=${r[2]}&km=1`)).trains || [];
    const me = near.find((t) => t.name === r[4] && t.delay_minutes === r[3]) || near.find((t) => t.name === r[4]);
    if (me) out.push({ ...me, lat: r[1], lon: r[2] });
  }
  return out;
}

// National Rail's current incidents, with the companies each one touches.
async function incidents(get) {
  const raw = await get('/api/rail-data/service-indicators');
  const rows = Array.isArray(raw) ? raw : Object.values(raw).find(Array.isArray) || [];
  const byId = new Map();
  for (const row of rows) {
    for (const group of row.tocServiceGroup || []) {
      const id = group.currentDisruption;
      if (!id) continue;
      if (!byId.has(id)) byId.set(id, []);
      byId.get(id).push(row.tocName);
    }
  }
  const out = [];
  for (const [id, operators] of byId) {
    try {
      const { incident } = await get(`/api/rail-data/incidents/${id}`);
      if (incident) out.push({ operators, summary: incident.summary || '', description: incident.description || '', planned: Boolean(incident.planned) });
    } catch (_) { /* gone since the list was made */ }
  }
  return out;
}

// Where a story is, for a close-up map that has no names: the nearest
// station and city go in the first card ("Passing Pencoed, near Cardiff"),
// and the city goes on the map too when it is in view and clear of the dot.
async function nearby(get, story) {
  const { lat, lon } = story.focus;
  const city = nearestCity(lat, lon);
  let station = null;
  try {
    const { place } = await get(`/api/places/nearest-rail?lat=${lat}&lon=${lon}`);
    if (place && place.distance_km < 8) station = nice(place.name);
  } catch (_) { /* no station near: the city will do */ }
  const words = station && city && station !== city[0] ? `Passing ${station}, near ${city[0]}.` : station ? `Passing ${station}.` : city ? `Near ${city[0]}.` : '';
  const card = (story.cards || [])[0];
  if (words && card) card.body = [card.body, words].filter(Boolean).join(' ');
  const inView = city && Math.abs(city[1] - lat) < 0.12 && Math.abs(city[2] - lon) < 0.25 && Math.hypot(city[1] - lat, (city[2] - lon) * 0.6) > 0.03;
  return inView ? [city] : [];
}

// A station's place, nearest the train when names repeat.
function makeFinder(get) {
  const cache = new Map();
  return async function find(name, near) {
    const key = `${name}|${near}`;
    if (!cache.has(key)) {
      const { matches = [] } = await get(`/api/search?q=${encodeURIComponent(name)}&lat=${near[0]}&lon=${near[1]}`);
      const station = matches.find((m) => m.place_type === 'rail_station' && m.name.toLowerCase() === name.toLowerCase());
      const far = station && Math.hypot(station.lat - near[0], (station.lon - near[1]) * 0.6) > 0.6;   // ~60 km: a namesake elsewhere
      cache.set(key, station && !far ? [station.lat, station.lon] : null);
    }
    return cache.get(key);
  };
}

// The detailed railway round the story, for the close-up.
async function railNear(get, story) {
  const pts = [[story.focus.lat, story.focus.lon], ...(story.mark ? [[story.mark.lat, story.mark.lon]] : [])];
  const cells = new Set();
  for (const [lat, lon] of pts) {
    for (let x = Math.floor((lon - 0.5) / 0.5); x <= Math.floor((lon + 0.5) / 0.5); x += 1) {
      for (let y = Math.floor((lat - 0.4) / 0.5); y <= Math.floor((lat + 0.4) / 0.5); y += 1) cells.add(`${x}/${y}`);
    }
  }
  const out = [];
  for (const cell of cells) {
    try { out.push(...(await get(`/api/rail/lines/1/${cell}`)).lines.map((l) => l.points)); } catch (_) { /* no railway there */ }
  }
  return out;
}

async function film(page, story) {
  const tl = TIMELINES[story.cut];
  const SECONDS = tl.seconds;
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  const frames = fs.mkdtempSync(path.join(OUT, '.frames-'));
  // The stills: the hook, the dive, each card, and the last moment.
  const stills = [1.5, (tl.dive[0] + tl.dive[1]) / 2, tl.card0In[1] + 0.5, tl.card1In[1] + 0.8, SECONDS - 1.5];
  const times = STILLS ? stills : [...Array(Math.round(SECONDS * FPS)).keys()].map((f) => f / FPS);
  for (const [i, t] of times.entries()) {
    await page.evaluate((s) => window.render(s), t);
    await page.waitForFunction(() => window.tilesReady(), null, { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(STILLS ? 500 : 15);
    await page.screenshot({ path: path.join(frames, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 92 });
  }
  const name = path.join(OUT, `${stamp}-${story.name}-${story.cut}${STILLS ? '-stills.jpg' : '.mp4'}`);
  if (STILLS) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', 'scale=432:-1,tile=5x1', '-frames:v', '1', name]);
  } else {
    const sound = path.join(frames, 'sound.wav');
    soundBed(sound, tl, { reveal: story.reveal ?? null, kinds: story.kinds });
    encode({ frames, sound, out: name, fps: FPS, seconds: SECONDS });
  }
  fs.rmSync(frames, { recursive: true, force: true });
  return name;
}

main().catch((err) => { console.error(err); process.exit(1); });
