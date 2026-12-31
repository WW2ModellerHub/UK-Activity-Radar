const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');

const engine = fs.readFileSync(path.resolve(__dirname, '../app/static/motion-engine.js'));

async function openEngine(page) {
  await page.route('**/*', route => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === '/static/motion-engine.js') {
      return route.fulfill({ contentType: 'text/javascript', body: engine });
    }
    return route.fulfill({
      contentType: 'text/html',
      body: '<!doctype html><script src="/static/motion-engine.js"></script>',
    });
  });
  await page.goto('http://radar.test/motion-engine-test');
}

test('train report corrections remain on mapped railway geometry', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const path = [[52, -1], [52, -0.8], [52.2, -0.8]];
    const first = {
      id: 'train-1', type: 'train', lat: 52, lon: -1, estimate_path: path,
      estimate_started_at: new Date(now - 50000).toISOString(),
      estimate_due_at: new Date(now + 50000).toISOString(),
    };
    const initial = engine.present(first, now, false);
    const corrected = {
      ...first,
      estimate_started_at: new Date(now - 90000).toISOString(),
      estimate_due_at: new Date(now + 10000).toISOString(),
    };
    const during = engine.present(corrected, now + 900, false);
    const settled = engine.present(corrected, now + 5000, false);
    return {
      initial,
      during,
      settled,
      duringProjection: engine.nearestPathFraction(path, during.lat, during.lon),
    };
  });

  expect(result.initial.lon).toBeCloseTo(-0.8, 5);
  expect(result.duringProjection.distance).toBeLessThan(0.001);
  expect(result.settled.lat).toBeGreaterThan(result.during.lat);
  expect(result.settled.lon).toBeCloseTo(-0.8, 5);
});

test('a train acquiring a mapped path never glides across open land', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    engine.present({ id:'train-off-line', type:'train', lat:52, lon:-1.03 }, now, false);
    const path = [[52, -1], [52, -0.9]];
    const activity = {
      id:'train-off-line', type:'train', lat:52, lon:-1,
      estimate_path:path,
      estimate_started_at:new Date(now - 50000).toISOString(),
      estimate_due_at:new Date(now + 50000).toISOString(),
    };
    const corrected = engine.present(activity, now + 100, false);
    return { corrected, projection:engine.nearestPathFraction(path, corrected.lat, corrected.lon) };
  });

  expect(result.corrected.position_method).toBe('estimated');
  expect(result.projection.distance).toBeLessThan(0.001);
  expect(result.corrected.lon).toBeCloseTo(-0.95, 3);
});

test('aircraft freeze at their safe projection instead of jumping backwards', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const aircraft = {
      id: 'air-1', type: 'aircraft', lat: 52, lon: -1, bearing: 90, speed: 360,
      last_updated: new Date(now - 30000).toISOString(),
    };
    // One report so far: carried on for up to 90 s (the background feed
    // reports each plane about every 60 s), then it waits there.
    return {
      atThirtySeconds: engine.present(aircraft, now, false),
      atFortySeconds: engine.present(aircraft, now + 10000, false),
      atHundredSeconds: engine.present(aircraft, now + 70000, false),
      atTwoMinutes: engine.present(aircraft, now + 90000, false),
      reduced: engine.present(aircraft, now, true),
    };
  });

  expect(result.atThirtySeconds.lon).toBeGreaterThan(-0.99);
  expect(result.atFortySeconds.lon).toBeGreaterThan(result.atThirtySeconds.lon);       // still moving
  expect(result.atTwoMinutes.lon).toBeCloseTo(result.atHundredSeconds.lon, 6);         // frozen after 90 s
  expect(result.reduced.lon).toBe(-1);
});

test('buses move between BODS reports and stop projecting after one safe interval', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const bus = { id:'bus-7', type:'bus', lat:52, lon:-1, bearing:90, speed:10,
      last_updated:new Date(now-5000).toISOString() };
    return {
      moving:engine.present(bus,now,false),
      capped:engine.present(bus,now+30000,false),
      cappedLater:engine.present(bus,now+60000,false),
    };
  });
  expect(result.moving.lon).toBeGreaterThan(-1);
  expect(result.capped.lon).toBeGreaterThan(result.moving.lon);
  expect(result.cappedLater.lon).toBeCloseTo(result.capped.lon,6);
});

test('reduced motion keeps confirmed train coordinates', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const now = Date.now();
    return window.UKActivityMotionEngine.present({
      id: 'train-reduced', type: 'train', lat: 52, lon: -1,
      estimate_path: [[52, -1], [53, -1]],
      estimate_started_at: new Date(now - 50000).toISOString(),
      estimate_due_at: new Date(now + 50000).toISOString(),
    }, now, true);
  });

  expect(result.lat).toBe(52);
  expect(result.lon).toBe(-1);
});

test('a train without proven track geometry stays at its confirmed report', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const now = Date.now();
    return window.UKActivityMotionEngine.present({
      id: 'train-unresolved', type: 'train', lat: 52, lon: -1,
      reported_lat: 52, reported_lon: -1, next_lat: 53, next_lon: 0,
      estimate_started_at: new Date(now - 50000).toISOString(),
      estimate_due_at: new Date(now + 50000).toISOString(),
    }, now, false);
  });

  expect(result.lat).toBe(52);
  expect(result.lon).toBe(-1);
  expect(result.position_method).not.toBe('estimated');
});

test('a device clock that runs fast does not push trains ahead of the server estimate', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const deviceNow = Date.now();
    const serverNow = deviceNow - 40000; // device is 40 seconds fast
    engine.setServerTime(serverNow, deviceNow);
    const train = {
      id: 'train-clock', type: 'train', lat: 52, lon: -1, estimate_path: [[52, -1], [52, -0.9]],
      estimate_started_at: new Date(serverNow - 50000).toISOString(),
      estimate_due_at: new Date(serverNow + 50000).toISOString(),
    };
    return engine.present(train, deviceNow, false);
  });
  // Halfway along the leg on the server clock, not 90% of the way.
  expect(result.lon).toBeCloseTo(-0.95, 3);
});

test('a train that loses its estimate glides to the confirmed report instead of teleporting', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const moving = {
      id: 'train-glide', type: 'train', lat: 52, lon: -1, estimate_path: [[52, -1], [52, -0.98]],
      estimate_started_at: new Date(now - 50000).toISOString(),
      estimate_due_at: new Date(now + 50000).toISOString(),
    };
    const before = engine.present(moving, now, false);
    const confirmed = { id: 'train-glide', type: 'train', lat: 52, lon: -0.98, position_method: 'network_report' };
    const start = engine.present(confirmed, now + 100, false);
    const during = engine.present(confirmed, now + 500, false);
    // ~700 m at the catch-up pace (about 60 m/s): settled within 12 s.
    const settled = engine.present(confirmed, now + 12500, false);
    return { before, start, during, settled };
  });
  expect(result.before.lon).toBeCloseTo(-0.99, 4);
  expect(result.start.lon).toBeCloseTo(-0.99, 4);
  expect(result.during.lon).toBeGreaterThan(-0.99);
  expect(result.during.lon).toBeLessThan(-0.98);
  expect(result.settled.lon).toBe(-0.98);
  expect(result.settled.position_method).toBe('network_report');
});

test('a slightly late report holds the train instead of reversing it along the track', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const path = [[52, -1], [52, -0.98]]; // ~1.4 km
    const first = {
      id: 'train-hold', type: 'train', lat: 52, lon: -1, estimate_path: path,
      estimate_started_at: new Date(now - 60000).toISOString(),
      estimate_due_at: new Date(now + 40000).toISOString(),
    };
    const shown = engine.present(first, now, false);
    // A new leg says the train is only 40% along: hold rather than reverse.
    const late = { ...first, estimate_started_at: new Date(now - 40000).toISOString(), estimate_due_at: new Date(now + 60000).toISOString() };
    const held = engine.present(late, now + 500, false);
    const stillHeld = engine.present(late, now + 15000, false);
    const resumed = engine.present(late, now + 40000, false);
    return { shown, held, stillHeld, resumed };
  });
  expect(result.held.lon).toBeCloseTo(result.shown.lon, 6);
  expect(result.stillHeld.lon).toBeCloseTo(result.shown.lon, 6);
  expect(result.resumed.lon).toBeGreaterThan(result.shown.lon);
});

test('a train drawn at the platform is not slid 2 km back by a later signal step (Hinckley)', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const path = [[52.53, -1.47], [52.53, -1.37]]; // ~6.8 km, Nuneaton to Hinckley
    const first = {
      id: 'train-hinckley', type: 'train', lat: 52.53, lon: -1.47, estimate_path: path, rail_event_type: 'Arrival',
      estimate_started_at: new Date(now - 380000).toISOString(),
      estimate_due_at: new Date(now + 20000).toISOString(),
    };
    const shown = engine.present(first, now, false);
    // The signal step says it is only 70% along (2 km back).
    const back = { ...first, estimate_started_at: new Date(now - 280000).toISOString(), estimate_due_at: new Date(now + 120000).toISOString() };
    const held = engine.present(back, now + 500, false);
    const stillHeld = engine.present(back, now + 60000, false);
    return { shown, held, stillHeld };
  });
  expect(result.held.lon).toBeCloseTo(result.shown.lon, 6);
  expect(result.stillHeld.lon).toBeGreaterThanOrEqual(result.shown.lon - 1e-9);
});

test('a train held ahead of its reports eases back once the wait is over', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const path = [[52.53, -1.47], [52.53, -1.37]];
    const first = {
      id: 'train-slow', type: 'train', lat: 52.53, lon: -1.47, estimate_path: path, rail_event_type: 'Arrival',
      estimate_started_at: new Date(now - 380000).toISOString(),
      estimate_due_at: new Date(now + 20000).toISOString(),
    };
    const shown = engine.present(first, now, false);
    // Behind, and the leg is so long it stays behind for many minutes.
    const back = { ...first, estimate_started_at: new Date(now - 1400000).toISOString(), estimate_due_at: new Date(now + 600000).toISOString() };
    const held = engine.present(back, now + 500, false);
    engine.present(back, now + 151000, false);
    const settled = engine.present(back, now + 200000, false);
    return { shown, held, settled };
  });
  expect(result.held.lon).toBeCloseTo(result.shown.lon, 6);
  expect(result.settled.lon).toBeLessThan(result.shown.lon - 0.005);
});

test('aircraft are shown between their two latest reports, a report-gap behind, never ahead', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const t0 = Date.now() - 20000;
    const plane = (seconds, lon) => ({ id:'air-i', type:'aircraft', lat:52, lon, bearing:90, speed:360,
      last_updated:new Date(t0 + seconds * 1000).toISOString() });
    engine.present(plane(0, -1.0), t0 + 1000, false);
    // Second report 10 s later, 0.1° east, seen as it arrives (the map runs
    // every frame). Shown 8 s behind (the gap, capped at 8 s): at t0+17.5 s
    // it is at t0+9.5 s, 95% of the way to the second report.
    engine.present(plane(10, -0.9), t0 + 10500, false);
    const halfway = engine.present(plane(10, -0.9), t0 + 17500, false);
    const atNewest = engine.present(plane(10, -0.9), t0 + 20000 + 2500, false);
    return { halfway: halfway.lon, atNewest: atNewest.lon };
  });
  expect(result.halfway).toBeCloseTo(-0.905, 4);
  expect(result.atNewest).toBeGreaterThan(-0.91);       // reaching the newest report, plus a little projection
  expect(result.atNewest).toBeLessThan(-0.85);
});

test('a new aircraft report is blended in over a few seconds instead of snapping', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const t0 = Date.now() - 60000;
    const first = { id:'air-b', type:'aircraft', lat:52, lon:-1, bearing:90, speed:360, last_updated:new Date(t0).toISOString() };
    const before = engine.present(first, t0 + 20000, false);              // projected 20 s east
    // The next report shows it turned: it is well short of the projection.
    const second = { ...first, lon:-0.99, bearing:0, last_updated:new Date(t0 + 20000).toISOString() };
    const justAfter = engine.present(second, t0 + 20000, false);
    const later = engine.present(second, t0 + 20000 + 9000, false);   // a ~3 km correction eases over ~4.5 s
    const raw = engine.present(second, t0 + 20000 + 60000, false);
    return { before: before.lon, justAfter: justAfter.lon, later: later.lon, rawLon: raw.lon };
  });
  expect(result.justAfter).toBeCloseTo(result.before, 4);             // no snap
  // Settled: shown 8 s behind, just past the newest report and heading north, so on its longitude.
  expect(result.later).toBeCloseTo(-0.99, 4);
});

test('a bus pulling in at a stop eases back to its report rather than snapping', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const t0 = Date.now() - 60000;
    const moving = { id:'bus-s', type:'bus', lat:52, lon:-1, bearing:90, speed:10, last_updated:new Date(t0).toISOString() };
    const before = engine.present(moving, t0 + 15000, false);             // projected 150 m east
    const stopped = { ...moving, lon:-0.9995, speed:0, last_updated:new Date(t0 + 15000).toISOString() };
    const justAfter = engine.present(stopped, t0 + 15000, false);
    const settled = engine.present(stopped, t0 + 15000 + 3500, false);
    return { before: before.lon, justAfter: justAfter.lon, settled: settled.lon };
  });
  expect(result.justAfter).toBeCloseTo(result.before, 5);
  expect(result.settled).toBeCloseTo(-0.9995, 6);
});

test('a bus with its route line follows the road round a corner instead of cutting across', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    // East along a street for ~700 m, then north up another.
    engine.setBusShape('bus-r', [[52, -1.01], [52, -1.0], [52.01, -1.0]]);
    const t0 = Date.now() - 120000;
    const bus = { id:'bus-r', type:'bus', lat:52, lon:-1.0015, bearing:90, speed:10, last_updated:new Date(t0).toISOString() };
    const turned = engine.present(bus, t0 + 20000, false);         // 200 m on: round the corner
    // No reported speed: worked out from two reports 20 s and 100 m apart.
    const a = { ...bus, id:'bus-s', speed:null, lon:-1.009, last_updated:new Date(t0).toISOString() };
    engine.setBusShape('bus-s', [[52, -1.01], [52, -1.0], [52.01, -1.0]]);
    engine.present(a, t0, false);
    const b = { ...a, lon:-1.009 + 0.001467, last_updated:new Date(t0 + 20000).toISOString() };   // ~100 m east
    engine.present(b, t0 + 20000, false);
    const coasting = engine.present(b, t0 + 30000, false);           // 10 s at ~5 m/s: ~50 m further
    return { turned, coastingLon: coasting.lon, bLon: b.lon };
  });
  // Round the corner: on the north street (lon -1.0), past 52.
  expect(result.turned.lon).toBeCloseTo(-1.0, 4);
  expect(result.turned.lat).toBeGreaterThan(52.0003);
  expect(result.turned.bearing).toBeLessThan(10);                    // heading north
  expect(result.coastingLon - result.bLon).toBeGreaterThan(0.0005);   // ~50 m east
  expect(result.coastingLon - result.bLon).toBeLessThan(0.0010);
});

test('a bus a little ahead of its next report waits on the road instead of reversing', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    engine.setBusShape('bus-h', [[52, -1.02], [52, -1.0]]);
    const t0 = Date.now() - 120000;
    const bus = { id:'bus-h', type:'bus', lat:52, lon:-1.019, bearing:90, speed:10, last_updated:new Date(t0).toISOString() };
    const ahead = engine.present(bus, t0 + 20000, false);              // 200 m on
    // It had stopped: the next report is only 100 m on.
    const report = { ...bus, lon:-1.019 + 0.00147, speed:0, last_updated:new Date(t0 + 20000).toISOString() };
    const after = engine.present(report, t0 + 20000, false);
    const later = engine.present(report, t0 + 25000, false);
    return { ahead: ahead.lon, after: after.lon, later: later.lon };
  });
  expect(result.after).toBeCloseTo(result.ahead, 6);    // no reverse
  expect(result.later).toBeCloseTo(result.ahead, 6);    // waits there
});


test('a train held at a junction catches up with its new leg gradually, not in one leap', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    // Held at South Wigston junction (no leg)...
    const held = { id:'train-sw', type:'train', lat:52.580, lon:-1.130, position_method:'network_report' };
    engine.present(held, now, false);
    // ...then a leg arrives that already has it 1.5 km further north.
    const leg = { ...held, estimate_path:[[52.580, -1.130], [52.640, -1.130]],
      estimate_started_at:new Date(now - 60000).toISOString(), estimate_due_at:new Date(now + 180000).toISOString() };
    const at = ms => engine.present(leg, now + ms, false).lat;
    const steps = [];
    let last = at(0);
    for (let ms = 100; ms <= 30000; ms += 100) { const lat = at(ms); steps.push((lat - last) * 111320); last = lat; }
    return { start: at(0), oneSecond: at(1000), end: at(30000), target: 52.580 + 0.06 * (90 / 240), biggestStepM: Math.max(...steps) };
  });
  expect((result.oneSecond - result.start) * 111320).toBeLessThan(200);   // not a 1.5 km leap
  expect(result.biggestStepM).toBeLessThan(20);                           // at most ~20 m per 0.1 s
  expect(result.end).toBeCloseTo(result.target, 4);                       // caught up within 30 s
});

test('a train rolled onto a later connected leg catches up along railway instead of jumping', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const oldLeg = { id:'train-rollover', type:'train', lat:52, lon:-1,
      estimate_path:[[52,-1],[52,-0.8]],
      estimate_started_at:new Date(now-50000).toISOString(), estimate_due_at:new Date(now+50000).toISOString() };
    const before=engine.present(oldLeg,now,false);
    // The server has caught up a late timetable and now publishes the next
    // connected leg while the marker is still midway along the preceding one.
    const nextLeg={ ...oldLeg, estimate_path:[[52,-0.8],[52,-0.5]],
      estimate_started_at:new Date(now-50000).toISOString(), estimate_due_at:new Date(now+50000).toISOString() };
    const immediate=engine.present(nextLeg,now+1,false);
    const later=engine.present(nextLeg,now+5000,false);
    return {before,immediate,later};
  });
  expect(result.immediate.lon).toBeCloseTo(result.before.lon,4);
  expect(result.later.lon).toBeGreaterThan(result.immediate.lon);
  expect(result.later.lon).toBeLessThan(-0.65);
});


test('a plane reported every 60 seconds keeps moving through the gap instead of freezing', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const t0 = Date.now() - 600000;
    // An Apache at 96 kt heading east, reported at 0, 60 and 120 s (as the live background feed does).
    const report = (seconds, lon) => ({ id:'aac311', type:'aircraft', lat:52.29, lon, bearing:90, speed:96,
      last_updated:new Date(t0 + seconds * 1000).toISOString() });
    const step = 96 * 1.852 / 3600 * 60 / (111.32 * Math.cos(52.29 * Math.PI / 180));   // 60 s of travel, in degrees
    engine.present(report(0, 0), t0, false);
    engine.present(report(60, step), t0 + 60000, false);
    engine.present(report(120, 2 * step), t0 + 120000, false);
    const samples = [];
    for (let s = 125; s <= 175; s += 10) samples.push(engine.present(report(120, 2 * step), t0 + s * 1000, false).lon);
    return { samples };
  });
  // Every 10 s of the gap it is further east: moving, not frozen.
  for (let i = 1; i < result.samples.length; i++) expect(result.samples[i]).toBeGreaterThan(result.samples[i - 1]);
});

test('a train speeds up from a stand and brakes to a stop, matching the server sum', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const path = [[52, -1], [52, 0]];
    const train = accel => engine.present({
      id: `train-${accel}`, type: 'train', lat: 52, lon: -1, estimate_path: path,
      estimate_started_at: new Date(now - 20000).toISOString(),
      estimate_due_at: new Date(now + 280000).toISOString(),
      estimate_accel_s: accel, estimate_brake_s: 60,
    }, now, false);
    return {
      steady: train(0).lon + 1, starting: train(80).lon + 1,
      // app/running_profile.py distance_fraction(20, 300, 80, 60) = 0.01087
      sum: engine.legFraction(20, 300, 80, 60), end: engine.legFraction(300, 300, 80, 60),
    };
  });
  expect(result.starting).toBeLessThan(result.steady / 2);
  expect(result.sum).toBeCloseTo(0.01087, 4);
  expect(result.end).toBeCloseTo(1, 6);
});

test('a train is not drawn at its next stop before a report says it arrived', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now();
    const leg = extra => engine.present({
      id: `t-${JSON.stringify(extra)}`, type: 'train', lat: 52.53, lon: -1.5, estimate_path: [[52.53, -1.5], [52.535, -1.372]],
      estimate_started_at: new Date(now - 480000).toISOString(), estimate_due_at: new Date(now - 60000).toISOString(),
      estimate_brake_s: 60, ...extra,
    }, now, false);
    const end = [52.535, -1.372];
    const away = a => engine.distanceKm(a.lat, a.lon, end[0], end[1]);
    return { unconfirmed: away(leg({})), arrivalStep: away(leg({ rail_event_type: 'Arrival' })), passing: away(leg({ estimate_brake_s: 0 })) };
  });
  expect(result.unconfirmed).toBeGreaterThan(0.15);   // waits about 200 m out
  expect(result.unconfirmed).toBeLessThan(0.25);
  expect(result.arrivalStep).toBeLessThan(0.01);      // a signalling arrival step is trusted
  expect(result.passing).toBeLessThan(0.01);          // a junction it passes is not a stop
});

test('a train is held at the next signal berth on its own leg, and only there', async ({ page }) => {
  await openEngine(page);
  const r = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const now = Date.now(), path = [[52, -1], [52, 0]];
    const train = (id, cap) => engine.present({ id, type: 'train', lat: 52, lon: -1, estimate_path: path,
      estimate_started_at: new Date(now - 180000).toISOString(), estimate_due_at: new Date(now + 60000).toISOString(), estimate_cap: cap }, now, false);
    return {
      free: train('a', null).lon + 1,                                       // 3/4 of the way at its pace
      held: train('b', [52, -1, 52, 0, 0.5, now + 60000]).lon + 1,         // capped at the next berth (half way)
      lapsed: train('c', [52, -1, 52, 0, 0.5, now - 1000]).lon + 1,        // cap expired
      otherLeg: train('d', [53, -1, 53, 0, 0.5, now + 60000]).lon + 1,     // cap for another leg
    };
  });
  expect(r.held).toBeCloseTo(0.5, 2);
  expect(r.free).toBeGreaterThan(0.7);
  expect(r.lapsed).toBeCloseTo(r.free, 3);
  expect(r.otherLeg).toBeCloseTo(r.free, 3);
});

test('a bus with no reported speed moves steadily between its reports instead of waiting then sliding', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine;
    engine.reset();
    const t0 = Date.now() - 60000;
    const at = (t, lon) => ({ id:'bus-n', type:'bus', lat:52, lon, bearing:null, speed:null, last_updated:new Date(t).toISOString() });
    engine.present(at(t0, -1.000), t0, false);
    engine.present(at(t0 + 20000, -1.002), t0 + 20000, false);      // reports 20 s apart
    const reported = at(t0 + 40000, -1.004);
    engine.present(reported, t0 + 40000, false);                     // arrives
    const lons = [45000, 50000, 55000].map(ms => engine.present(reported, t0 + ms, false).lon);
    const jump = engine.present({ ...reported, lon:-1.2, last_updated:new Date(t0 + 60000).toISOString() }, t0 + 90000, false);
    return { lons, jump:jump.lon };
  });
  // 20 s behind: between the 20 s and 40 s reports, moving on each step.
  expect(result.lons[0]).toBeLessThan(-1.002);
  expect(result.lons[1]).toBeLessThan(result.lons[0]);
  expect(result.lons[2]).toBeLessThan(result.lons[1]);
  expect(result.lons[2]).toBeGreaterThan(-1.004);
  expect(result.jump).toBeCloseTo(-1.2, 3);                         // kilometres away: not driven across
});

test('on a lit track section the icon glides along it: it never hops to the next one', async ({ page }) => {
  await openEngine(page);
  const r = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine; engine.reset(); engine.setSectionMode(true);
    const now = Date.now(), at = s => new Date(now + s * 1000).toISOString();
    const path = [[52, -1], [52, -0.9], [52.05, -0.9]], next = [[52.05, -0.9], [52.05, -0.8]];
    const ends = [...path[0], ...path[2]];
    const train = { id: 't', type: 'train', lat: 52, lon: -1, estimate_path: path, estimate_started_at: at(-60), estimate_due_at: at(240),
      estimate_cap: [...ends, 0.5, now + 120000, 0.2], position_label: 'TD step into learned berth LR 1' };
    const s = engine.trainSection(train, now), lapsed = engine.trainSection(train, now + 130000);
    // 90 s on the first berth, a step into the next one, then a report starting the next leg.
    const stepped = { ...train, estimate_cap: [...ends, 1, now + 270000, 0.5] };
    const onward = { ...train, estimate_path: next, estimate_cap: null, estimate_started_at: at(240), estimate_due_at: at(400), position_label: 'Confirmed report at B' };
    const rows = [];
    for (let t = 0; t <= 300000; t += 100) rows.push(engine.present(t < 90000 ? train : t < 240000 ? stepped : onward, now + t));
    engine.setSectionMode(false); engine.reset();
    const plain = [];
    for (let t = 0; t <= 300000; t += 100) plain.push(engine.present(t < 90000 ? train : t < 240000 ? stepped : onward, now + t));
    return { from: s.from, to: s.to, signalled: s.signalled, lapsed: [lapsed.from, lapsed.to], label: rows[0].position_label, section: rows[0].track_section,
      fastest: Math.max(...rows.slice(1).map((p, i) => engine.distanceKm(rows[i].lat, rows[i].lon, p.lat, p.lon) * 10)),
      off: Math.max(...rows.map(p => Math.min(engine.nearestPathFraction(path, p.lat, p.lon).distance, engine.nearestPathFraction(next, p.lat, p.lon).distance))),
      sameAsDot: rows.every((p, i) => p.lat === plain[i].lat && p.lon === plain[i].lon) };
  });
  expect([r.from, r.to, r.signalled]).toEqual([0.2, 0.5, true]);
  expect(r.lapsed).toEqual([0.2, 1]);                    // its limit has lapsed: it may have gone on unseen
  expect([r.label.includes('lit section of track'), r.section]).toEqual([true, 'live']);
  expect(r.sameAsDot).toBe(true);                        // lighting the track never moves the train
  expect(r.fastest).toBeLessThan(0.12);                  // km a second: about 270 mph while catching up
  expect(r.off).toBeLessThan(0.02);
});

test('a train held at a signal eases on when the limit lapses, never a leap to its timetable', async ({ page }) => {
  await openEngine(page);
  const r = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine; engine.reset();
    const now = Date.now(), at = s => new Date(now + s * 1000).toISOString();
    // Live, 31 Dec, 1S10 near Huntingdon: held at the next signal for 3 minutes, then 9.7 km in one frame.
    const path = [[52, -1], [52, -0.8]], ends = [...path[0], ...path[1]];   // 13.7 km
    const train = { id: 'held', type: 'train', lat: 52, lon: -1, estimate_path: path, estimate_started_at: at(-120), estimate_due_at: at(300),
      estimate_cap: [...ends, 0.3, now + 60000, 0.2] };
    const rows = [];
    for (let t = 0; t <= 150000; t += 100) rows.push(engine.present(train, now + t));
    const share = p => engine.nearestPathFraction(path, p.lat, p.lon).fraction;
    const steps = rows.slice(1).map((p, i) => engine.distanceKm(rows[i].lat, rows[i].lon, p.lat, p.lon));
    // Nobody watching for a minute (another tab): straight to the right place.
    engine.reset(); engine.present(train, now); const back = engine.present(train, now + 90000);
    return { held: share(rows[590]), end: share(rows[rows.length - 1]), step: Math.max(...steps), back: share(back) };
  });
  expect(r.held).toBeCloseTo(0.3, 2);
  expect(r.end).toBeCloseTo(270 / 420, 2);               // caught up with its timetable
  expect(r.step).toBeLessThan(0.04);                     // each tenth of a second
  expect(r.back).toBeCloseTo(210 / 420, 2);
});

test('track sections say what is known: reported, by timetable, or standing at a place', async ({ page }) => {
  await openEngine(page);
  const r = await page.evaluate(() => {
    const engine = window.UKActivityMotionEngine; engine.reset(); engine.setSectionMode(true);
    const now = Date.now(), at = s => new Date(now + s * 1000).toISOString();
    const leg = { type: 'train', lat: 52, lon: -1, estimate_path: [[52, -1], [52, -0.9]], estimate_started_at: at(-60), estimate_due_at: at(60) };
    const look = (id, more) => { const a = { ...leg, id, ...more }, s = engine.trainSection(a, now), p = engine.present(a, now); return [s ? (s.booked ? 'timetable' : 'reported') : 'at a place', p.track_section || null, +p.lon.toFixed(3)]; };
    const out = {
      reported: look('a', { position_label: 'TD departure report' }),
      booked: look('b', { position_label: 'Timetable estimate from a live Network Rail activation' }),
      waiting: look('c', { estimate_started_at: at(30) }),
      arrived: look('d', { estimate_due_at: at(-5), rail_event_type: 'Arrival' }),
      unmapped: look('e', { estimate_path: null }),
      otherLeg: engine.trainSection({ ...leg, id: 'f', estimate_cap: [51, -2, 51, -3, .5, now + 9e4, .4] }, now).to,
    };
    engine.setSectionMode(false);
    out.dot = +engine.present({ ...leg, id: 'g' }, now + 30000).lon.toFixed(3);
    return out;
  });
  expect(r.reported).toEqual(['reported', 'live', -0.95]);
  expect(r.booked).toEqual(['timetable', 'booked', -0.95]);
  expect(r.waiting).toEqual(['at a place', null, -1]);
  expect(r.arrived).toEqual(['at a place', null, -0.9]);
  expect(r.unmapped).toEqual(['at a place', null, -1]);
  expect(r.otherLeg).toBe(1);        // a limit set for another leg is ignored
  expect(r.dot).toBe(-0.925);        // off: the moving dot, as before
});

// The furthest a train is drawn from one tenth of a second to the next, over `seconds`, starting from where it was `before`.
const FOLLOW = `(engine, before, train, from, seconds) => {
  let last = before, worst = 0; const shown = [];
  for (let ms = 0; ms <= seconds * 1000; ms += 100) {
    const place = engine.present(train, from + ms, false);
    worst = Math.max(worst, engine.distanceKm(last.lat, last.lon, place.lat, place.lon));
    last = place; shown.push(place);
  }
  return { worst, last, shown };
}`;

test('a late report that puts a train back on a stretch it is already beyond never makes it leap', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(follow => {
    const engine = window.UKActivityMotionEngine; engine.reset(); const walk = eval(follow), now = Date.now();
    // Loughborough to Syston junction (12 km), nearly there...
    const line = [[52.78, -1.2], [52.74, -1.16], [52.70, -1.1]];
    const train = { id:'t-late', type:'train', lat:52.78, lon:-1.2, estimate_path:line,
      estimate_started_at:new Date(now - 80000).toISOString(), estimate_due_at:new Date(now + 10000).toISOString() };
    const before = engine.present(train, now, false);
    // ...then "left Loughborough 30 s ago", with a leg to a nearer place on the same line.
    const report = { ...train, estimate_path:[[52.78, -1.2], [52.74, -1.16]],
      estimate_started_at:new Date(now - 30000).toISOString(), estimate_due_at:new Date(now + 210000).toISOString() };
    const after = walk(engine, before, report, now + 100, 90);
    const offTrack = Math.max(...after.shown.map(p => engine.nearestPathFraction(line, p.lat, p.lon).distance));
    return { first: engine.distanceKm(before.lat, before.lon, after.shown[0].lat, after.shown[0].lon), worst: after.worst,
      settledOff: engine.nearestPathFraction(report.estimate_path, after.last.lat, after.last.lon).distance, offTrack };
  }, FOLLOW);
  expect(result.first).toBeLessThan(0.02);
  expect(result.worst).toBeLessThan(0.06);        // a fast glide, never a leap
  expect(result.offTrack).toBeLessThan(0.01);     // along the railway all the way
  expect(result.settledOff).toBeLessThan(0.01);   // and it ends where the report says
});

test('a train goes on to a leg that branches off part-way along the last one', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(follow => {
    const engine = window.UKActivityMotionEngine; engine.reset(); const walk = eval(follow), now = Date.now();
    const main = [[51.5, 0], [51.5, 0.03], [51.5, 0.06]], branch = [[51.5, 0], [51.5, 0.03], [51.53, 0.04]];
    const train = { id:'t-branch', type:'train', lat:51.5, lon:0, estimate_path:main,
      estimate_started_at:new Date(now - 75000).toISOString(), estimate_due_at:new Date(now + 45000).toISOString() };
    const before = engine.present(train, now, false);
    // Its stop was somewhere else: it is already 2 km up the branch.
    const after = walk(engine, before, { ...train, estimate_path:branch, estimate_started_at:new Date(now - 90000).toISOString(),
      estimate_due_at:new Date(now + 60000).toISOString() }, now + 100, 60);
    return { worst: after.worst, off: Math.max(...after.shown.map(p => Math.min(engine.nearestPathFraction(branch, p.lat, p.lon).distance, engine.nearestPathFraction(main, p.lat, p.lon).distance))),
      settledOff: engine.nearestPathFraction(branch, after.last.lat, after.last.lon).distance };
  }, FOLLOW);
  expect(result.worst).toBeLessThan(0.06);
  expect(result.off).toBeLessThan(0.01);          // back to the junction, then up the branch: never across country
  expect(result.settledOff).toBeLessThan(0.01);
});

test('legs that overlap by a few metres at a platform still join', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(follow => {
    const engine = window.UKActivityMotionEngine; engine.reset(); const walk = eval(follow), now = Date.now();
    // Canary Wharf, 31 Dec: held 3 km out, then confirmed there. The last leg ran 30 m past the stop.
    const train = { id:'t-overlap', type:'train', lat:51.51, lon:0.02, estimate_path:[[51.51, 0.02], [51.506, -0.02], [51.5059, -0.0204]],
      estimate_cap:[51.51, 0.02, 51.5059, -0.0204, 0.1, now + 60000, 0], estimate_started_at:new Date(now - 200000).toISOString(),
      estimate_due_at:new Date(now + 40000).toISOString() };
    const before = engine.present(train, now, false);
    const after = walk(engine, before, { ...train, estimate_cap:null, estimate_path:[[51.506, -0.02], [51.5059, -0.0204], [51.517, -0.0447]],
      estimate_started_at:new Date(now).toISOString(), estimate_due_at:new Date(now + 150000).toISOString() }, now + 100, 60);
    return after.worst;
  }, FOLLOW);
  expect(result).toBeLessThan(0.02);
});

test('a train confirmed past the start of a leg it had not begun moves there along the track', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(follow => {
    const engine = window.UKActivityMotionEngine; engine.reset(); const walk = eval(follow), now = Date.now();
    const line = [[51.5, 0], [51.52, 0.01], [51.52, 0.03]];
    // Waiting at Stratford International: booked away in a minute...
    const train = { id:'t-wait', type:'train', lat:51.5, lon:0, estimate_path:line,
      estimate_started_at:new Date(now + 60000).toISOString(), estimate_due_at:new Date(now + 120000).toISOString() };
    const before = engine.present(train, now, false);
    // ...and confirmed at the far end of that leg.
    const after = walk(engine, before, { ...train, lat:51.52, lon:0.03, estimate_path:[[51.52, 0.03], [51.52, 0.1]],
      estimate_started_at:new Date(now - 5000).toISOString(), estimate_due_at:new Date(now + 300000).toISOString() }, now + 100, 60);
    return after.worst;
  }, FOLLOW);
  expect(result).toBeLessThan(0.02);
});

test('a late report with no leg yet leaves the train where it is drawn until the leg follows', async ({ page }) => {
  await openEngine(page);
  const result = await page.evaluate(follow => {
    const engine = window.UKActivityMotionEngine; engine.reset(); const walk = eval(follow), now = Date.now();
    const line = [[51.5, 0], [51.5, 0.1]];
    const train = { id:'t-place', type:'train', lat:51.5, lon:0, estimate_path:line,
      estimate_started_at:new Date(now - 60000).toISOString(), estimate_due_at:new Date(now + 60000).toISOString() };
    const before = engine.present(train, now, false);
    const place = { ...train, lat:51.5, lon:0.03, estimate_path:null, estimate_started_at:null, estimate_due_at:null };   // passed there a minute ago
    const waiting = walk(engine, before, place, now + 100, 3);
    const settled = walk(engine, waiting.last, place, now + 3200, 60);
    return { before: before.lon, waiting: waiting.last.lon, worst: Math.max(waiting.worst, settled.worst), settled: settled.last.lon };
  }, FOLLOW);
  expect(result.waiting).toBeCloseTo(result.before, 6);      // the leg usually comes within seconds
  expect(result.settled).toBeCloseTo(0.03, 5);               // none came: it goes back to the place
  expect(result.worst).toBeLessThan(0.02);
});
