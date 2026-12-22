// @ts-check
const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const { story, recorded, miles, cues, SECONDS, TIMES } = require('../scripts/shorts/ghost');

const T0 = Date.parse('2026-12-16T06:45:40Z');
const spots = [[49.867, -2.148], [52.543, -1.326], [50.267, -1.929], [51.747, -0.141], [53.522, -2.88], [51.465, -2.548]];
// A reading every 20 seconds: the blip five minutes in each place, and one airliner flying by.
const readings = spots.flatMap(([lat, lon], n) => [...Array(15).keys()].map((i) => ({
  t: T0 + (n * 15 + i) * 20000,
  rows: [['t', 51, 0, 1, '1A01'], ['a', lat, lon, 0, 'm', 'Special aircraft', null, null, 0], ['a', 50 + (n * 15 + i) * 0.01, -1, 0, '', 'BAW123', 30000, 450, 0], ['a', 51.1, -0.2, 0, '', 'TWR', null, 0, 0]],
})));

test('the blip: how many places, how far, and a speed that is never overstated', () => {
  const s = story(readings);
  expect(s.places.map((p) => [p.lat, p.lon])).toEqual(spots);
  const flown = spots.slice(1).reduce((sum, p, i) => sum + miles(spots[i], p), 0);
  expect(s.miles).toBe(Math.round(flown));
  expect(s.minutes).toBe(25);
  // Its first reading may already have been five minutes old.
  expect(s.mph).toBeLessThanOrEqual((flown / 30) * 60);
  expect(s.mph).toBeGreaterThan((flown / 30) * 60 - 10);
  // The planes that fly past are real ones in the air, not a van at an airport.
  expect(s.planes.map((p) => p.name)).toEqual(['BAW123']);
  // London to Edinburgh, to check the miles.
  expect(Math.round(miles([51.5074, -0.1278], [55.9533, -3.1883]))).toBe(332);
});

test('two nameless planes at once are not told as one', () => {
  const two = readings.map((d) => ({ ...d, rows: [...d.rows, ['a', 55, -4, 0, 'm', 'Special aircraft', null, null, 0]] }));
  expect(() => story(two)).toThrow(/more than one/);
  expect(() => story(readings.slice(0, 30))).toThrow(/no jumping blip/);
});

test('the morning only ever runs forwards, through every place, with time left to read', () => {
  const s = story(readings);
  let before = -1;
  for (let f = 0; f < SECONDS * 60; f += 1) { const r = recorded(s, f / 60); expect(r).toBeGreaterThan(before); before = r; }
  expect(recorded(s, 0)).toBe(0);
  expect(recorded(s, 1.6)).toBeLessThan(s.places[1].from);                      // still in its first place while the first words are read
  expect(recorded(s, TIMES.speed)).toBeGreaterThan(s.places[s.places.length - 1].from);   // and in its last before the speed is shown
});

test('the page: moving from the first frame, two lines of words to begin with, and no jump at the join', async ({ page }) => {
  const errors = [], read = (f) => fs.readFileSync(path.join(__dirname, '..', 'scripts', 'shorts', f), 'utf8');
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route('http://shorts.local/**', (r) => (new URL(r.request().url()).pathname === '/plan.js'
    ? r.fulfill({ contentType: 'text/javascript', body: read('countries-plan.js') })
    : r.fulfill({ contentType: 'text/html; charset=utf-8', body: read('ghost.html') })));
  await page.goto('http://shorts.local/');
  const s = story(readings), when = TIMES;
  await page.evaluate(([a, w]) => window.setup(a, [], w), [s, when]);
  const seen = () => page.evaluate(() => ['h0', 'h1', 'when'].filter((id) => Number(document.getElementById(id).style.opacity) > 0.02));
  const shown = [];
  for (const t of [0, 0.62, 0.92, 1.3, SECONDS - 0.05]) { await page.evaluate(([x, r]) => window.render(x, r), [t, recorded(s, t)]); shown.push(await seen()); }
  expect(shown).toEqual([[], ['h0'], ['h0', 'h1'], ['h0', 'h1', 'when'], []]);
  await expect(page.locator('#s0')).toContainText('No name');
  // The speed: the number alone, then Concorde, then the question.
  const ends = () => page.evaluate(() => ['c0', 'c1'].filter((id) => Number(document.getElementById(id).style.opacity) > 0.5));
  const staged = [];
  for (const t of [TIMES.speed + 0.4, TIMES.concorde + 0.3, TIMES.ask + 0.3]) { await page.evaluate(([x, r]) => window.render(x, r), [t, recorded(s, t)]); staged.push(await ends()); }
  expect(staged).toEqual([[], ['c0'], ['c0', 'c1']]);
  // The other planes step back while it jumps, and are themselves again at the join.
  const hush = await page.evaluate((ts) => ts.map((t) => window['hush'](t)), [0, 3.4, TIMES.speed + 1, SECONDS]);
  expect(hush[0]).toBe(1); expect(hush[1]).toBeLessThan(0.4); expect(hush[2]).toBeLessThan(0.4); expect(hush[3]).toBe(1);
  // How far the corners and middle of the picture go from one frame to the next, round the join too.
  const { fastest, jolt, opening } = await page.evaluate((secs) => {
    const cam = window['camera'], n = Math.round(secs * 60); let top = 0, worst = 0, was = null;
    for (let i = 0; i <= n + 2; i += 1) {
      const a = cam((i % n) / 60), b = cam(((i + 1) % n) / 60);
      const now = [[-540, -1240], [540, -1240], [0, 0], [-540, 680], [540, 680]].map(([x, y]) => [(a.x + x / a.z - b.x) * b.z - x, -(a.y - y / a.z - b.y) * b.z - y]);
      now.forEach((v, k) => { top = Math.max(top, Math.hypot(v[0], v[1])); if (was) worst = Math.max(worst, Math.hypot(v[0] - was[k][0], v[1] - was[k][1])); });
      was = now;
    }
    return { fastest: top, jolt: worst, opening: cam(0.5).z / cam(0).z };
  }, SECONDS);
  expect(fastest).toBeLessThan(70); expect(jolt).toBeLessThan(6); expect(opening).toBeGreaterThan(1.05);
  expect(errors).toEqual([]);
});

test('the speed stays up long enough to sink in, and lands with a sound', () => {
  expect(TIMES.back - TIMES.speed).toBeGreaterThanOrEqual(2.4);
  expect(SECONDS).toBeLessThan(8);                                             // still a quick hit
  const booms = cues(story(readings)).filter((c) => c.name === 'boom').map((c) => c.at);
  expect(booms).toHaveLength(2); expect(booms[0]).toBe(TIMES.concorde);
  expect(TIMES.back - TIMES.ask).toBeGreaterThanOrEqual(1.1);                  // time to read the question
});
