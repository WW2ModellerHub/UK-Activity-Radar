// @ts-check
const { test, expect } = require('@playwright/test');
const { simulate, approachRecording, bend } = require('../scripts/shorts/approach');
const { km } = require('../scripts/shorts/lapse');

const START = Date.parse('2026-12-18T16:00:00Z');

test('a simulated Heathrow hour is a busy one, and the same hour for the same seed', () => {
  const a = approachRecording(simulate({ seed: 4, start: START }));
  const b = approachRecording(simulate({ seed: 4, start: START }));
  expect(a.tracks).toEqual(b.tracks);
  // About one landing and one take-off every minute and a half, as on a busy day.
  expect(a.landings).toBeGreaterThanOrEqual(32);
  expect(a.landings).toBeLessThanOrEqual(44);
  expect(a.takeoffs).toBeGreaterThanOrEqual(32);
  expect(a.takeoffs).toBeLessThanOrEqual(46);
  expect(a.samples).toHaveLength(901);                                  // every 4 seconds for the hour
  expect(a.samples[900].stats.slice(0, 2).map((s) => s.value)).toEqual([String(a.landings), String(a.takeoffs)]);
  expect(a.pulses).toHaveLength(a.landings);
  expect(approachRecording(simulate({ seed: 5, start: START })).tracks).not.toEqual(a.tracks);
});

test('a simulated plane never lurches or spins: an even pace, and turns no sharper than an airliner can', () => {
  const lurches = [], spins = [];
  const onGround = (p) => Math.abs(p[0] - 51.4700) < 0.012 && Math.abs(p[1] + 0.4543) < 0.04;
  for (const seed of [1, 2]) {
    const rec = approachRecording(simulate({ seed, start: START }));
    for (const tr of rec.tracks) {
      const steps = tr.pts.slice(1).map((p, k) => km(tr.pts[k], p));
      steps.forEach((b, k) => {
        if (!k) return;
        const a = steps[k - 1], change = Math.abs(a - b) / Math.max(a, b);
        // Speeding up for take-off and braking after landing are the only big changes, and even
        // those are gradual: under 40% from one 4-second step to the next (past the first
        // seconds of a take-off roll). In the air, under 5% either way.
        if (Math.max(a, b) > 0.1 && change >= 0.4) lurches.push([seed, tr.id, k, a, b]);
        if (tr.what !== 'over' && Math.max(a, b) >= 0.2 && !onGround(tr.pts[k]) && !onGround(tr.pts[k + 1]) && change >= 0.05) lurches.push([seed, tr.id, k, a, b]);
      });
      tr.pts.slice(1).forEach((p, k) => {
        const turn = Math.abs(((p[2] - tr.pts[k][2] + 540) % 360) - 180);
        if (steps[k] >= 0.05 && turn > 20) spins.push([seed, tr.id, k, turn]);   // about a standard-rate turn
      });
    }
  }
  expect(lurches).toEqual([]);
  expect(spins).toEqual([]);
});

test('simulated arrivals land on 27R heading west, and departures leave from 27L', () => {
  const rec = approachRecording(simulate({ seed: 2, start: START }));
  const land = rec.tracks.filter((t) => t.what === 'land' && t.from > 0 && t.from + t.pts.length < rec.samples.length);
  expect(land.length).toBeGreaterThan(10);     // the ones that both appear and land within the hour
  for (const t of land) {
    const touchdown = t.pts.findLast((p) => Math.abs(p[1] + 0.44) < 0.01);   // (the last time it is level with the airport)
    expect(touchdown && Math.abs(touchdown[0] - 51.4775)).toBeLessThan(0.0005);
    expect(touchdown[2]).toBe(270);
  }
  const left = rec.tracks.filter((t) => t.what === 'depart' && t.from > 0);
  for (const t of left) {
    expect(Math.abs(t.pts[0][0] - 51.4648)).toBeLessThan(0.0005);
    expect(t.pts[0][2]).toBe(270);
  }
});

test('the film says it is simulated', () => {
  const { story } = approachRecording(simulate({ seed: 1, start: START }));
  expect(story.hud.kicker).toBe("Simulated from Heathrow's real routes");
  expect(story.end.sub).toContain('a simulated hour at Heathrow');
});

test('a rounded turn is part of a circle: the same bend all the way round', () => {
  const r = bend([[0, 0], [10, 0], [10, 10]], 3);
  const arc = r.pts.filter((p) => p[0] > 7.01 && p[1] < 2.99);
  for (const p of arc) expect(Math.abs(Math.hypot(p[0] - 7, p[1] - 3) - 3)).toBeLessThan(0.01);
});
