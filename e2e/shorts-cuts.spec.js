// The Shorts' second round: a 13-second cut beside the long one, a question
// hook with a countdown to the answer, words that land one at a time, real
// sounds timed to the film at YouTube's loudness, glowing trails on the
// time-lapses, a numbered series, and the weekly score sheet.
const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { TIMELINES, revealAt, ticks } = require('../scripts/shorts/timeline.js');
const { soundPlan, soundArgs } = require('../scripts/shorts/sound.js');
const { LOUDNESS, parseLoudnorm, loudnessFilter, measureArgs } = require('../scripts/shorts/encode.js');
const series = require('../scripts/shorts/series.js');
const scores = require('../scripts/shorts/scores.js');
const { asked, busesStory, factStory, landingsStory, rainStory } = require('../scripts/shorts/stories.js');

const root = path.resolve(__dirname, '..');

async function serve(page, name) {
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route(`**/__${name}`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(root, `scripts/shorts/${name}.html`)) }));
  await page.route('**/__shorts/*.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'scripts/shorts', path.basename(new URL(r.request().url()).pathname))) }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.js')) }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.css')) }));
  await page.route(/tiles\.test/, (r) => r.fulfill({ status: 404, body: '' }));
  await page.goto(`/__${name}`);
}

const lateTrain = (extra = {}) => ({
  kinds: 't', name: 'late-train-1T49',
  hook: { tag: '#7 · RIGHT NOW · 21:15', title: 'This train is **53 minutes** late. Guess why.', sub: '' },
  end: { title: 'End', sub: '' },
  focus: { lat: 50.85, lon: -1.18, zoom: 11, tone: 'red', label: '1T49', match: '1T49' },
  mark: { lat: 50.9, lon: -1.4, label: 'Southampton', tone: 'amber' },
  cards: [{ big: '1T49', title: 'London Waterloo to Portsmouth Harbour' }, { kicker: 'Why is it late?', title: 'A signal fault at Fratton' }],
  ...extra,
});
const setup = (page, story) => page.evaluate((s) => window.setup('https://tiles.test/{z}/{x}/{y}.png', [], { national: [], detail: [] }, s), story);

test('the quick cut is 13 seconds and ends on the answer; the long one keeps its end card', () => {
  const q = TIMELINES.quick, l = TIMELINES.long;
  expect(q.seconds).toBe(13);
  expect(l.seconds).toBe(24.5);
  for (const tl of [q, l]) {
    for (const [, v] of Object.entries(tl)) {
      if (!Array.isArray(v) || v[0] >= tl.seconds) continue;
      expect(v[0]).toBeLessThan(v[1]);
      expect(v[1]).toBeLessThanOrEqual(tl.seconds);
    }
  }
  // Still on the answer when it loops: no end card, no pulling back out.
  expect(q.endIn[0]).toBeGreaterThan(q.seconds);
  expect(q.card1Out[0]).toBeGreaterThan(q.seconds);
  expect(q.out[0]).toBeGreaterThan(q.seconds);
  expect(l.endIn[0]).toBeLessThan(l.seconds);
  // A tick each second, a whole number of seconds before the answer lands.
  expect(revealAt(q, 1)).toBe(7.4);
  expect(ticks(q, 1)).toEqual([0.4, 1.4, 2.4, 3.4, 4.4, 5.4, 6.4]);
  expect(ticks(l, 0)).toEqual([0.2, 1.2, 2.2, 3.2, 4.2, 5.2, 6.2, 7.2]);
});

test('a question hook counts down to the card that answers it, and the answer lands with a glow', async ({ page }) => {
  await serve(page, 'story');
  await setup(page, lateTrain({ cut: 'quick', reveal: 1 }));
  const at = (t) => page.evaluate((s) => {
    window.render(s);
    const css = (id) => getComputedStyle(document.getElementById(id));
    return {
      asking: document.body.classList.contains('asking'), n: document.getElementById('count-n').textContent,
      fill: parseFloat(document.getElementById('count-fill').style.width), count: Number(css('count').opacity),
      ask: Number(css('ask').opacity), card1: Number(css('card1').opacity), ring: document.getElementById('card1').style.boxShadow,
    };
  }, t);
  const start = await at(0);
  expect(start).toMatchObject({ asking: true, n: '8', fill: 0, count: 1, card1: 0 });
  const mid = await at(3.9);
  expect(mid.n).toBe('4');
  expect(mid.fill).toBeCloseTo(52.7, 0);
  expect((await at(5)).ask).toBe(1);                                   // the question stays up top once the hook has gone
  const before = await at(7.3);
  expect(before).toMatchObject({ n: '1', card1: 0 });
  const landed = await at(7.55);
  expect(landed.ring).toMatch(/0 0 0 [1-9][\d.]*px var\(--tone\)/);     // the ring round the answer
  const after = await at(8.2);
  expect(after).toMatchObject({ count: 0, ask: 0, card1: 1 });
  // A statement hook has none of it.
  await page.reload();
  await setup(page, lateTrain({ cut: 'quick', hook: { tag: 'RIGHT NOW', title: 'This train is **53 minutes** late.', sub: '' } }));
  const told = await page.evaluate(() => { window.render(1); return { asking: document.body.classList.contains('asking'), count: getComputedStyle(document.getElementById('count')).display }; });
  expect(told).toEqual({ asking: false, count: 'none' });
});

test('the hook\'s first words are there on the first frame and the rest land within a second, the number with a pop', async ({ page }) => {
  await serve(page, 'story');
  await setup(page, lateTrain({ cut: 'quick', reveal: 1 }));
  const words = (t) => page.evaluate((s) => {
    window.render(s);
    return [...document.querySelectorAll('#hook-title .w')].map((w) => ({ text: w.textContent, on: Number(w.style.opacity), hot: w.classList.contains('hot') }));
  }, t);
  const first = await words(0);
  expect(first.map((w) => w.text)).toEqual(['This', 'train', 'is', '53', 'minutes', 'late.', 'Guess', 'why.']);
  expect(first.slice(0, 3).every((w) => w.on === 1)).toBe(true);
  expect(first[first.length - 1].on).toBe(0);
  expect(first.filter((w) => w.hot).map((w) => w.text)).toEqual(['53', 'minutes']);
  expect((await words(0.9)).every((w) => w.on === 1)).toBe(true);
  // The card's headline lands word by word as the card does.
  const card = (t) => page.evaluate((s) => { window.render(s); return [...document.querySelectorAll('#card0 h2 .w')].map((w) => Number(w.style.opacity)); }, t);
  const tl = TIMELINES.quick;
  expect((await card(tl.card0In[0])).every((o) => o === 0)).toBe(true);
  expect((await card(tl.card0In[1] + 0.6)).every((o) => o === 1)).toBe(true);
});

test('the camera never jumps from one part of the film to the next, in either cut', async ({ page }) => {
  await serve(page, 'story');
  for (const cut of ['quick', 'long']) {
    await page.reload();
    await setup(page, lateTrain({ cut }));
    const tl = TIMELINES[cut];
    const edges = [tl.dive, tl.pan, tl.out, tl.liftUp, tl.liftDown].flat().filter((t) => t > 0 && t < tl.seconds);
    // Across each join the camera moves no more than it does just before or
    // just after it: moving, maybe, but never a leap.
    const leaps = await page.evaluate((list) => {
      const F = L.latLng(50.85, -1.18), e = 0.001;
      const look = (t) => { window.render(t); return { z: map.getZoom(), p: map.latLngToContainerPoint(F) }; };
      const out = [];
      for (const t of list) {
        const [a, b, c, d] = [t - 3 * e, t - e, t + e, t + 3 * e].map(look);
        const dz = (x, y) => Math.abs(x.z - y.z), dp = (x, y) => x.p.distanceTo(y.p);
        if (dz(b, c) > 1.5 * Math.max(dz(a, b), dz(c, d)) + 1e-4 || dp(b, c) > 1.5 * Math.max(dp(a, b), dp(c, d)) + 0.5) out.push(t);
      }
      return out;
    }, edges);
    expect(leaps, cut).toEqual([]);
  }
});

test('the sound is timed to the film: a whoosh on the dive, a tick each second of the countdown, a ding on the answer', () => {
  const q = soundPlan(TIMELINES.quick, { reveal: 1, kinds: 't' });
  const when = (plan, name) => plan.filter((c) => c.name === name).map((c) => +c.at.toFixed(2));
  expect(when(q, 'tick')).toEqual([0.4, 1.4, 2.4, 3.4, 4.4, 5.4, 6.4]);
  expect(when(q, 'ding')).toEqual([7.4]);
  expect(when(q, 'whoosh')).toEqual([2.49]);                           // loudest 0.61 s in: mid-dive at 3.1 s
  expect(when(q, 'swish')).toEqual([4.4, 7.4]);
  expect(when(q, 'close')).toEqual([]);                                // no end card in the quick cut
  expect(when(q, 'hum')).toEqual([0]);
  for (const c of q.filter((x) => !x.lavfi)) expect(fs.existsSync(c.src), c.src).toBe(true);
  // A statement: no ticks, the ding as the second card lands, and the closing chime.
  const l = soundPlan(TIMELINES.long, { reveal: null, kinds: 't' });
  expect(when(l, 'tick')).toEqual([]);
  expect(when(l, 'ding')).toEqual([13.2]);
  expect(when(l, 'close')).toEqual([21]);
  // Your own sounds: a horn for a train, a jet for a plane, music in place of the hum.
  const extra = { horn: '/s/train-horn.mp3', jet: '/s/jet.wav', music: '/s/music.mp3' };
  const train = soundPlan(TIMELINES.quick, { reveal: 1, kinds: 't', extra });
  expect(when(train, 'train-horn')).toEqual([4.1]);
  expect(when(train, 'jet')).toEqual([]);
  expect(when(train, 'hum')).toEqual([]);
  expect(when(train, 'music')).toEqual([0]);
  expect(when(soundPlan(TIMELINES.quick, { kinds: 'a', extra }), 'jet')).toEqual([4.1]);
  // One ffmpeg input each, each put in its place, all mixed.
  const args = soundArgs(train, 13, '/o.wav');
  expect(args.filter((a) => a === '-i')).toHaveLength(train.length);
  expect(args.slice(args.indexOf('/s/music.mp3') - 3, args.indexOf('/s/music.mp3') + 1)).toEqual(['-stream_loop', '-1', '-i', '/s/music.mp3']);
  const graph = args[args.indexOf('-filter_complex') + 1];
  expect(graph).toContain('adelay=7400:all=1');
  expect(graph).toContain(`amix=inputs=${train.length}:normalize=0`);
  expect(graph).toContain('atrim=0:13');
});

test('every Short is brought to YouTube\'s loudness, -14 LUFS, with its peaks kept under -1.5 dB', () => {
  expect(LOUDNESS).toEqual({ I: -14, TP: -1.5, LRA: 11 });
  expect(measureArgs('/a.wav')).toContain('loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json');
  const stderr = `[Parsed_loudnorm_0 @ 0x1]\n{\n\t"input_i" : "-19.52",\n\t"input_tp" : "-0.40",\n\t"input_lra" : "3.10",\n\t"input_thresh" : "-29.90",\n\t"output_i" : "-14.10",\n\t"target_offset" : "0.10"\n}\n`;
  const m = parseLoudnorm(stderr);
  expect(m.input_i).toBe('-19.52');
  const filter = loudnessFilter(m);
  expect(filter).toContain('volume=5.52dB');
  expect(filter).toContain('alimiter=limit=0.8414');
  expect(filter).toContain('level=false');
  // Nothing to hear: left as it is.
  expect(loudnessFilter({ ...m, input_i: '-inf' })).toBeNull();
  expect(parseLoudnorm('no figures')).toBeNull();
});

test('each story is the next part of the series, posted with a title, description and tags that say what it is', () => {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), 'series-'));
  expect(series.nextEpisode(out)).toBe(1);
  expect(series.nextEpisode(out)).toBe(2);
  const story = lateTrain({ cut: 'quick', source: '' });
  story.cards[1].source = 'Source: National Rail incident notice, 21 December';
  const meta = series.metadata(story, 2);
  expect(meta.title).toBe('This train is 53 minutes late. Guess why. | Britain right now, part 2');
  expect(meta.description).toBe([
    'This train is 53 minutes late. Guess why.', "You're watching live trains on our map of Britain.", '',
    '🔴 Every train, plane and bus live, 24/7: https://activityradar.uk/live', '',
    '• London Waterloo to Portsmouth Harbour', '• A signal fault at Fratton', '',
    'Source: National Rail incident notice, 21 December. Trains: Network Rail. Map: © Mapbox © OpenStreetMap.', '',
    'Is yours running late? Watch every train live: https://activityradar.uk/live', '',
    '#Shorts #UKTrains #Railway'].join('\n'));
  expect(meta.tags).toContain('britain right now');
  const plane = series.metadata({ kinds: 'a', hook: { title: `Guess **what's** coming in to land at ${'Heathrow '.repeat(12)}right now.` }, cards: [] }, 31);
  expect(plane.title.length).toBeLessThanOrEqual(100);
  expect(plane.title).toMatch(/…\s\|\sBritain right now, part 31$/);
  expect(plane.description).toContain('#Shorts #PlaneSpotting #Aviation');
  for (const words of [meta, plane]) expect(JSON.stringify(words)).not.toMatch(/simulat|railcam/i);
  // Beside the video: its words; in the log: what it was, for the score sheet.
  const file = path.join(out, '202612211500-late-train-1T49-quick.mp4');
  series.record(out, file, story, { episode: 2, hook: 'ask' });
  expect(fs.readFileSync(file.replace(/\.mp4$/, '.txt'), 'utf8')).toMatch(/^TITLE\nThis train is 53 minutes late\. Guess why\. \| Britain right now, part 2\n\nDESCRIPTION\n/);
  const line = JSON.parse(fs.readFileSync(path.join(out, 'made.ndjson'), 'utf8').trim());
  expect(line).toMatchObject({ kind: 'late', cut: 'quick', hook: 'ask', episode: 2, series: 'Britain right now', name: 'late-train-1T49' });
});

test('stories ask their question about the number or the reason, and a fact stays a statement', () => {
  const now = new Date('2026-12-21T15:00:00Z');
  const buses = asked(busesStory({ count: 812, place: 'Leeds', lat: 53.8, lon: -1.55, stats: [] }, now));
  expect(buses.hook.title).toBe('Guess how many **buses** are on the road in Leeds this afternoon.');
  expect(buses.reveal).toBe(0);
  expect(buses.cards[0].big).toBe('812');                              // the first card answers it
  const queue = asked(landingsStory({ count: 7, place: 'Heathrow', lat: 51.47, lon: -0.45, stats: [] }, now));
  expect(queue.hook.title).toMatch(/^Guess how many \*\*planes\*\* are lining up to land at Heathrow/);
  expect(queue.reveal).toBe(0);
  const rain = asked(rainStory({ key: 'rain:leeds', place: 'Leeds', lat: 53.8, lon: -1.55, stats: [{ label: 'mm/h at its heaviest', value: '9' }, { label: 'trains late', value: '14' }] }, now));
  expect(rain.hook.title).toBe("Heavy rain over Leeds. Guess how many **trains** it's making late.");
  const fact = factStory({ key: 'fact:x', place: 'Berney Arms', station: 'Berney Arms', lat: 52.59, lon: 1.63, why: 'Berney Arms: no road goes there' }, now);
  expect(asked(fact)).toBe(fact);
});

const EXPORT = [
  '\uFEFFContent,Video title,Video publish time,Duration,Engaged views,Views,Stayed to watch (%),Average percentage viewed (%),Subscribers',
  'Total,,,,9000,12000,,,40',
  'a1,"This train is 53 minutes late. Guess why. | Britain right now, part 2",Dec 21 2026,13,5200,6000,74.1,91.5,18',
  'a2,"Leeds has 812 buses on the road right now, part 3",Dec 21 2026,13,900,1000,69.0,85.0,4',
  'a3,"Every plane into Heathrow, like ants",Dec 20 2026,34,700,900,61.2,70.4,3',
  'a4,"A ""special"" train is running tonight",Dec 19 2026,24,500,700,55.0,60.0,1',
  'a5,"9 planes lining up to land at Heathrow right now",Dec 18 2026,24,600,800,58.0,66.0,2',
  'a6,"This train is 41 minutes late.",Dec 17 2026,24,400,600,52.0,62.0,1',
].join('\r\n');

test('the score sheet reads Studio\'s export, knows each Short\'s kind, cut and hook, and names the winners', () => {
  const shorts = scores.readExport(EXPORT);
  expect(shorts).toHaveLength(6);                                      // the Total row left out
  expect(shorts[3].title).toBe('A "special" train is running tonight');
  expect(shorts[0]).toMatchObject({ views: 6000, engaged: 5200, stayed: 74.1, percent: 91.5, subs: 18, duration: 13 });
  const made = [
    { title: 'This train is 53 minutes late. Guess why. | Britain right now, part 2', kind: 'late', cut: 'quick', hook: 'ask', episode: 2 },
    { title: 'Guess how many buses are on the road in Leeds this afternoon. | Britain right now, part 3', kind: 'buses', cut: 'quick', hook: 'ask', episode: 3 },
  ];
  const rows = scores.match(shorts, made);
  expect(rows.map((r) => [r.kind, r.cut, r.hook, r.matched])).toEqual([
    ['late', 'quick', 'ask', 'title'],
    ['buses', 'quick', 'ask', 'part'],                                 // its title was changed in Studio: found by its part number
    ['lapse', 'long', 'tell', 'words'],
    ['special', 'long', 'tell', 'words'],
    ['landings', 'long', 'tell', 'words'],
    ['late', 'long', 'tell', 'words'],
  ]);
  const win = scores.winners(rows);
  expect(win.median).toBe(850);
  expect(win.list.map((r) => r.views)).toEqual([6000]);
  const sheet = scores.report(rows, new Date('2026-12-21T12:00:00Z'));
  expect(sheet).toContain('# Shorts score sheet, 2026-12-21');
  expect(sheet).toContain('**This train is 53 minutes late. Guess why. | Britain right now, part 2**: 6,000 views (7.1x)');
  expect(sheet).toMatch(/\| quick \*\(too few to tell\)\* \| 2 \| 3,500 \| 71\.[56]% \| 88\.[23]% \| 11\.00 \|/);
  expect(sheet).toMatch(/\| late \*\(too few to tell\)\* \| 2 \|/);
  expect(sheet).toContain('Matched to what was made: 2 of 6');
});

test('time-lapse trails glow on the dark map, brightest at the head and fading behind, and the glow goes by day', async ({ page }) => {
  await serve(page, 'lapse');
  const T0 = Date.parse('2026-12-18T16:00:00Z');
  const recording = (light) => ({
    mode: 'area', theme: 'brand', view: { center: [52.5, -1], zoom: 8, drift: 0 },
    tracks: [{ kind: 't', id: '1A01', from: 0, pts: [...Array(60).keys()].map((i) => [52.5, -2 + i * (2 / 59), 0]) }],
    samples: [...Array(60).keys()].map((i) => ({ t: T0 + i * 60000, light, stats: [{ value: '0', label: 'landed' }] })), speedup: 120,
    story: { name: 'test', hook: { tag: 'T', title: 'x' }, hud: { kicker: 'k', title: 't' }, end: { title: 'e', sub: 's' } },
  });
  const look = () => {
    window.render((50 / 59) * 30);
    const head = map.latLngToContainerPoint([52.5, -2 + 50 * (2 / 59)]), tail = map.latLngToContainerPoint([52.5, -2 + 5 * (2 / 59)]);
    const ink = document.getElementById('ink').getContext('2d');
    const alphaAt = (k) => { const x = Math.round(head.x + (tail.x - head.x) * k), y = Math.round(head.y); return Math.max(...[-1, 0, 1].map((d) => ink.getImageData(x, y + d, 1, 1).data[3])); };
    const glow = document.getElementById('glow');
    const g = glow.getContext('2d').getImageData(0, 0, 1080, 1920).data;
    let glowing = 0; for (let i = 3; i < g.length; i += 4) if (g[i]) glowing += 1;
    return { near: alphaAt(0.12), far: alphaAt(0.85), glowing, opacity: Number(getComputedStyle(glow).opacity), blur: getComputedStyle(glow).filter };
  };
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 30), recording(0));
  const night = await page.evaluate(look);
  expect(night.near).toBeGreaterThan(night.far * 2);
  expect(night.far).toBeGreaterThan(0);
  expect(night.glowing).toBeGreaterThan(500);
  expect(night.opacity).toBeGreaterThan(0.8);
  expect(night.blur).toContain('blur');
  await page.reload();
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 30), recording(1));
  expect((await page.evaluate(look)).opacity).toBe(0);
});
