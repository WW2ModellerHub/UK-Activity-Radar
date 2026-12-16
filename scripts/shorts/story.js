#!/usr/bin/env node
// Story Shorts: a 24-second vertical video about one thing happening on
// Britain's railways or in its skies right now, with a hook, a dive from the
// whole country down to it, two cards that tell the story, and an end card.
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
//
// Needs ffmpeg and Playwright's Chromium. Each video is H.264 with an AAC
// sound bed made here (a chime, a low hum, a whoosh on the dive); turn it
// down in the app if you add music.

const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('@playwright/test');
const { lateStory, planeStory, airlinerStory, trainStory, raceStory, landingsStory, placeQueue, busesStory, rainStory, factStory, nearestCity, nice } = require('./stories');

function option(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}
const BASE = String(option('base', process.env.SHORTS_BASE_URL || 'https://activityradar.uk')).replace(/\/$/, '');
const OUT = path.resolve(option('out', 'shorts-output'));
const WANT = option('story', 'late');
const STILLS = process.argv.includes('--stills');
const FPS = 30, SECONDS = 24.5;

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  // The page is served from the site's own address, so its map tiles and
  // vendor files load just as they do on the live TV.
  await page.route(`${BASE}/__story`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(__dirname, 'story.html')) }));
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
      await page.goto(`${BASE}/__story`);
      await page.evaluate(([u, r, rails, s]) => window.setup(u, r, rails, s), [config.night_tile_url || config.tile_url, rows, { national, detail }, story]);
      const file = await film(page, story);
      console.log(`saved ${file}`);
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
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  const frames = fs.mkdtempSync(path.join(OUT, '.frames-'));
  const times = STILLS ? [1.5, 7, 10, 16, 23] : [...Array(Math.round(SECONDS * FPS)).keys()].map((f) => f / FPS);
  for (const [i, t] of times.entries()) {
    await page.evaluate((s) => window.render(s), t);
    await page.waitForFunction(() => window.tilesReady(), null, { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(STILLS ? 500 : 15);
    await page.screenshot({ path: path.join(frames, `${String(i).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 92 });
  }
  const name = path.join(OUT, `${stamp}-${story.name}${STILLS ? '-stills.jpg' : '.mp4'}`);
  if (STILLS) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', path.join(frames, '%05d.jpg'), '-vf', 'scale=432:-1,tile=5x1', '-frames:v', '1', name]);
  } else {
    const sound = path.join(frames, 'sound.wav');
    soundBed(sound);
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-framerate', String(FPS), '-i', path.join(frames, '%05d.jpg'), '-i', sound,
      '-vf', 'format=yuv420p', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', name]);
  }
  fs.rmSync(frames, { recursive: true, force: true });
  return name;
}

// A quiet sound bed, made from tones: a three-note chime to open, a low hum,
// a whoosh on the dive, a soft tick under the cards, an alert as the second
// card lands, and the chime turned round to close.
function soundBed(file) {
  const chime = (a, b, c) => `aevalsrc='0.5*sin(2*PI*${a}*t)*exp(-3*t)+0.5*sin(2*PI*${b}*(t-0.45))*exp(-3*(t-0.45))*gte(t,0.45)+0.5*sin(2*PI*${c}*(t-0.9))*exp(-2.5*(t-0.9))*gte(t,0.9)':d=3.5:s=44100`;
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error',
    '-f', 'lavfi', '-i', chime(659, 523, 392),
    '-f', 'lavfi', '-i', `aevalsrc='0.10*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.06*sin(2*PI*110.5*t)+0.03*sin(2*PI*164.8*t)':d=${SECONDS}:s=44100`,
    '-f', 'lavfi', '-i', "aevalsrc='0.35*sin(2*PI*1800*t)*exp(-90*mod(t,0.5))':d=12:s=44100",
    '-f', 'lavfi', '-i', 'anoisesrc=d=5:c=pink:a=0.6:r=44100',
    '-f', 'lavfi', '-i', "aevalsrc='0.5*sin(2*PI*880*t)*(lt(t,0.14)+gte(t,0.24)*lt(t,0.38))':d=1:s=44100",
    '-f', 'lavfi', '-i', "aevalsrc='0.6*sin(2*PI*90*t)*exp(-14*t)':d=0.6:s=44100",
    '-f', 'lavfi', '-i', chime(392, 523, 659),
    '-filter_complex', [
      '[0]adelay=150|150,volume=0.8[a0]',
      `[1]afade=t=in:d=1,afade=t=out:st=${SECONDS - 2}:d=2[a1]`,
      '[2]adelay=8200|8200,volume=0.35[a2]',
      '[3]highpass=f=300,lowpass=f=3000,afade=t=in:d=3.5,afade=t=out:st=3.6:d=1.4,volume=0.55,adelay=3200|3200[a3]',
      '[4]adelay=13000|13000,volume=0.55[a4]',
      '[5]asplit[t1][t2];[t1]adelay=8200|8200[a5];[t2]adelay=13300|13300[a6]',
      '[6]adelay=21000|21000,volume=0.8[a7]',
      `[a1][a0][a2][a3][a4][a5][a6][a7]amix=inputs=8:normalize=0,alimiter=limit=0.9,atrim=0:${SECONDS},aformat=channel_layouts=stereo[out]`,
    ].join(';'),
    '-map', '[out]', '-c:a', 'pcm_s16le', file]);
}

main().catch((err) => { console.error(err); process.exit(1); });
