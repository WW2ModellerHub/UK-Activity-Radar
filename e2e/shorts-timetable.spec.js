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
