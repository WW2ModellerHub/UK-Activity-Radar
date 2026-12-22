// @ts-check
const { test, expect } = require('@playwright/test');
const { story, recorded, miles, SECONDS } = require('../scripts/shorts/ghost');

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
  expect(recorded(s, 5)).toBeGreaterThan(s.places[s.places.length - 1].from);   // and in its last before the speed is shown
});
