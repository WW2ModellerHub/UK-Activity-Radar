// The timetable time-lapse (scripts/shorts/timetable.js): no browser needed.
const { test, expect } = require('@playwright/test');
const { trainAt, recording } = require('../scripts/shorts/timetable');
const { km } = require('../scripts/shorts/lapse');

const T0 = Date.parse('2026-12-18T07:00:00Z') / 1000;
// Woking 07:00, Clapham Junction 07:22-07:23, Waterloo 07:32, along a path with a bend.
const train = () => ({
  headcode: '1A10', to: 'WAT',
  points: [[51.3185, -0.5569, T0], [51.4643, -0.1704, T0 + 22 * 60], [51.4643, -0.1704, T0 + 23 * 60], [51.5031, -0.1132, T0 + 32 * 60]],
  path: [[51.3185, -0.5569], [51.40, -0.40], [51.4643, -0.1704], [51.49, -0.13], [51.5031, -0.1132]],
});

test('a timetabled train glides along its track, waits at its stop, and leaves the map after arriving', () => {
  const t = train();
  expect(trainAt(t, T0 - 1)).toBeNull();
  expect(trainAt(t, T0)).toEqual([51.3185, -0.5569]);
  // Standing at Clapham Junction for its minute there.
  expect(km(trainAt(t, T0 + 22 * 60 + 30), [51.4643, -0.1704])).toBeLessThan(0.01);
  // On the path, not cutting the corner: halfway in time is near the bend.
  const mid = trainAt(t, T0 + 8 * 60);
  const nearest = Math.min(...t.path.slice(1).map((b, i) => {
    const a = t.path[i];
    const steps = [...Array(50).keys()].map((k) => [a[0] + (b[0] - a[0]) * k / 49, a[1] + (b[1] - a[1]) * k / 49]);
    return Math.min(...steps.map((s) => km(s, mid)));
  }));
  expect(nearest).toBeLessThan(0.25);   // (checked at 50 steps a side)
  // Smooth: every 10 seconds it moves a little, never a leap.
  let last = trainAt(t, T0);
  for (let s = T0 + 10; s <= T0 + 32 * 60; s += 10) {
    const p = trainAt(t, s);
    expect(km(last, p)).toBeLessThan(0.8);
    last = p;
  }
  expect(trainAt(t, T0 + 32 * 60 + 50)).toEqual([51.5031, -0.1132]);
  expect(trainAt(t, T0 + 34 * 60)).toBeNull();
});

test('the recording counts only trains in by the end, and names the busiest terminals', () => {
  const late = { ...train(), headcode: '1A12', points: train().points.map((p) => [p[0], p[1], p[2] + 3000]) };   // leaves 07:50, in at 08:22
  const vic = { ...train(), headcode: '2V01', to: 'VIC', points: train().points.map((p) => [p[0], p[1], p[2] + 600]) };
  const data = { start: T0, end: T0 + 2 * 3600, trains: [train(), late, vic],
    stations: { WAT: { name: 'LONDON WATERLOO', lat: 51.5031, lon: -0.1132 }, VIC: { name: 'LONDON VICTORIA', lat: 51.4952, lon: -0.1441 } } };
  const rec = recording(data, T0, T0 + 3600);
  expect(rec.total).toBe(2);
  expect(rec.totals).toEqual({ WAT: 1, VIC: 1 });
  expect(rec.labels.map((l) => l.name)).toEqual(expect.arrayContaining(['Waterloo', 'Victoria']));
  expect(rec.samples[rec.samples.length - 1].stats[0].value).toBe('2');
  // The 08:22 train is still on its way in at 08:00: on the map, not counted.
  expect(rec.tracks.map((tr) => tr.id)).toContain('1A12');
  expect(rec.story.brand).toContain('TIMETABLE');
  expect(rec.story.end.title).toBe('2 trains');
});

test('passing times rounded to the half minute do not make a train race and crawl', () => {
  // Along a straight line east: 3 km booked in 30 seconds, then 1 km in 2 minutes,
  // as rounded passing times give, between a stop at each end.
  const at = (kmEast) => [51.4, -0.5 + kmEast / 69.5];
  const pt = (k, s) => [...at(k), T0 + s];
  const t = { headcode: '2X01', to: 'WAT',
    points: [pt(0, 0), pt(0, 60), pt(4, 240), pt(7, 270), pt(8, 390), pt(12, 600), pt(16, 840), pt(16, 900), pt(24, 1260)],
    path: [at(0), at(24)] };
  let last = trainAt(t, T0), fastest = 0;
  for (let s = T0 + 10; s <= T0 + 1260; s += 10) {
    const p = trainAt(t, s);
    fastest = Math.max(fastest, km(last, p) * 360);    // km/h over 10 s
    last = p;
  }
  expect(fastest).toBeLessThan(160);
  // Still at each stop while it is booked there, and near every passing time.
  expect(km(trainAt(t, T0 + 30), at(0))).toBeLessThan(0.01);
  expect(km(trainAt(t, T0 + 870), at(16))).toBeLessThan(0.01);
  // (A minute and a half of rounding here, at ~100 km/h: within about 2.5 km.)
  for (const p of t.points) expect(km(trainAt(t, p[2]), p)).toBeLessThan(2.5);
});

test('a train eases into a stop instead of halting in one step', () => {
  const t = train();
  const speed = (s) => km(trainAt(t, s), trainAt(t, s + 10)) * 360;
  expect(speed(T0 + 22 * 60 - 10)).toBeLessThan(speed(T0 + 11 * 60) / 3);
});

test('a timed point midway along a long straight is placed midway, not at a corner', () => {
  const { along } = require('../scripts/shorts/timetable');
  const path = [[51.0, -1.0], [51.0, -0.8], [51.0, -0.6]];   // two 14 km straights
  const { cum, at } = along(path, [[51.0, -1.0], [51.0, -0.9], [51.0, -0.65]]);
  expect(at[1]).toBeCloseTo(cum[2] / 4, 1);
  expect(at[2]).toBeCloseTo(cum[2] * 7 / 8, 1);
});

test('the terminal labels hold still while the map eases in', async ({ page }) => {
  const fs = require('node:fs');
  const path = require('node:path');
  const root = path.resolve(__dirname, '..');
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route('**/__lapse', (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(root, 'scripts/shorts/lapse.html')) }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.js')) }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.css')) }));
  await page.route(/tiles\.test/, (r) => r.fulfill({ status: 404, body: '' }));
  await page.goto('/__lapse');
  // Four terminals a few hundred metres apart, as in central London.
  const stations = { WAT: { name: 'WAT', lat: 51.5031, lon: -0.1132 }, VIC: { name: 'VIC', lat: 51.4952, lon: -0.1441 },
    CHX: { name: 'CHX', lat: 51.5080, lon: -0.1247 }, LST: { name: 'LST', lat: 51.5178, lon: -0.0823 } };
  const trains = Object.keys(stations).map((crs, i) => ({ ...train(), headcode: `1A1${i}`, to: crs,
    points: train().points.map((p, k, all) => (k === all.length - 1 ? [stations[crs].lat, stations[crs].lon, p[2]] : p)) }));
  const rec = recording({ start: T0, end: T0 + 3600, trains, stations }, T0, T0 + 3600);
  const { totals, ...sent } = rec;
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 30), sent);
  // Where each label box is drawn, every frame for a second of film.
  const boxes = await page.evaluate(() => {
    const out = [];
    const rr = CanvasRenderingContext2D.prototype.roundRect;
    for (let f = 0; f < 30; f += 1) {
      const frame = [];
      CanvasRenderingContext2D.prototype.roundRect = function (...a) { frame.push([a[0], a[1]]); return rr.apply(this, a); };
      window.render(12 + f / 30);
      CanvasRenderingContext2D.prototype.roundRect = rr;
      out.push(frame.slice(-4));
    }
    return out;
  });
  for (let f = 1; f < boxes.length; f += 1) {
    boxes[f].forEach(([x, y], i) => expect(Math.hypot(x - boxes[f - 1][i][0], y - boxes[f - 1][i][1])).toBeLessThan(2));
  }
});
