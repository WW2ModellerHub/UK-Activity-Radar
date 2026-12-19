// @ts-check
const { test, expect } = require('@playwright/test');
const { simulate, approachRecording, bend, AIRPORTS } = require('../scripts/shorts/approach');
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
  for (const [airport, seed] of [['heathrow', 1], ['heathrow', 2], ['gatwick', 1], ['manchester', 1]]) {
    const rec = approachRecording(simulate({ airport, seed, start: START }));
    const home = AIRPORTS[airport].home;
    const onGround = (p) => km(p, home) < 3;
    for (const tr of rec.tracks) {
      const steps = tr.pts.slice(1).map((p, k) => km(tr.pts[k], p));
      steps.forEach((b, k) => {
        if (!k) return;
        const a = steps[k - 1], change = Math.abs(a - b) / Math.max(a, b);
        // Speeding up for take-off and braking after landing are the only big changes, and even
        // those are gradual: under 40% from one 4-second step to the next (past the first
        // seconds of a take-off roll). In the air, under 5% either way.
        if (Math.max(a, b) > 0.1 && change >= 0.4) lurches.push([airport, seed, tr.id, k, a, b]);
        if (tr.what !== 'over' && Math.max(a, b) >= 0.2 && !onGround(tr.pts[k]) && !onGround(tr.pts[k + 1]) && change >= 0.05) lurches.push([airport, seed, tr.id, k, a, b]);
      });
      tr.pts.slice(1).forEach((p, k) => {
        const turn = Math.abs(((p[2] - tr.pts[k][2] + 540) % 360) - 180);
        if (steps[k] >= 0.05 && turn > 20) spins.push([airport, seed, tr.id, k, turn]);   // about a standard-rate turn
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

test('the film says what it is built from, and claims no particular day', () => {
  const { story } = approachRecording(simulate({ airport: 'gatwick', seed: 1, start: START }));
  // The best number on the first frame: how often a plane lands.
  expect(story.hook.title).toMatch(/^A plane lands at \*\*Gatwick\*\* every (\d+ seconds|\d+(\.\d)? minutes)$/);
  expect(story.hud).toEqual({ kicker: "Built from Gatwick's real routes", title: 'Gatwick · 16:00–17:00' });
  expect(story.end.sub).toMatch(/^and \d+ take-offs, in one busy hour at Gatwick\.$/);
  expect(JSON.stringify(story)).not.toMatch(/Dec|2026|live|recorded/i);
});

test('a longer stretch led by take-offs says so: its length, its tag, and take-offs first', () => {
  const sim = simulate({ seed: 1, start: Date.parse('2026-12-19T07:00:00Z'), minutes: 120 });
  const rec = approachRecording(sim, { seed: 1, seconds: 45, lead: 'depart', tag: 'Christmas getaway' });
  expect(rec.samples).toHaveLength(1801);                               // every 4 seconds for two hours
  expect(rec.speedup).toBe(160);                                        // 2 hours in 45 seconds
  expect(rec.story.hook.tag).toBe('CHRISTMAS GETAWAY · 2 HOURS IN 45 SECONDS');
  expect(rec.story.hook.title).toMatch(/^A plane takes off from \*\*Heathrow\*\* every (\d+ seconds|\d+(\.\d)? minutes)$/);
  expect(rec.story.hud).toEqual({ kicker: "Built from Heathrow's real routes", title: 'Heathrow · 07:00–09:00' });
  expect(rec.story.end).toEqual({ title: `${rec.takeoffs} take-offs`, sub: `and ${rec.landings} landings, in two busy hours at Heathrow.` });
  // Still about a take-off every minute and a half.
  expect(rec.takeoffs).toBeGreaterThanOrEqual(64);
  expect(rec.takeoffs).toBeLessThanOrEqual(92);
  expect(JSON.stringify(rec.story)).not.toMatch(/Dec|2026|live|recorded|simulat/i);
  // The default film is unchanged.
  expect(approachRecording(simulate({ seed: 1, start: START })).story.hook.tag).toBe('1 HOUR IN 30 SECONDS');
});

test('a festive film asks for the decorations and a greeting; a plain one has neither', () => {
  const sim = simulate({ seed: 1, start: START });
  const merry = approachRecording(sim, { festive: true });
  expect(merry.festive).toBe(true);
  expect(merry.story.end.greeting).toBe('Merry Christmas');
  const plain = approachRecording(sim);
  expect(plain.festive).toBeUndefined();
  expect(plain.story.end.greeting).toBeUndefined();
  expect(merry.tracks).toEqual(plain.tracks);                           // the same planes either way
});

test('each airport keeps a busy hour\'s pace, and lands on its own runway heading', () => {
  // [airport, landings an hour, runway heading landing]
  for (const [airport, lo, hi, heading] of [['gatwick', 20, 32, 258], ['manchester', 15, 26, 231]]) {
    const rec = approachRecording(simulate({ airport, seed: 3, start: START }));
    expect(rec.landings).toBeGreaterThanOrEqual(lo);
    expect(rec.landings).toBeLessThanOrEqual(hi);
    expect(rec.takeoffs).toBeGreaterThanOrEqual(lo);
    expect(rec.takeoffs).toBeLessThanOrEqual(hi + 4);
    const home = AIRPORTS[airport].home;
    for (const t of rec.tracks.filter((x) => x.what === 'land' && x.from > 0 && x.from + x.pts.length < rec.samples.length)) {
      // Lined up on the runway in the last kilometres, facing down it.
      const final = t.pts.filter((p) => km(p, home) < 6 && km(p, home) > 2.5);
      expect(final.length).toBeGreaterThan(2);
      for (const p of final) expect(Math.abs(((p[2] - heading + 540) % 360) - 180)).toBeLessThanOrEqual(3);
    }
  }
  expect(() => simulate({ airport: 'luton' })).toThrow('no such airport');
});

test('a rounded turn is part of a circle: the same bend all the way round', () => {
  const r = bend([[0, 0], [10, 0], [10, 10]], 3);
  const arc = r.pts.filter((p) => p[0] > 7.01 && p[1] < 2.99);
  for (const p of arc) expect(Math.abs(Math.hypot(p[0] - 7, p[1] - 3) - 3)).toBeLessThan(0.01);
});
