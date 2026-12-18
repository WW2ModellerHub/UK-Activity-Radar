// The time-lapse and ride-along Shorts (scripts/shorts/lapse.js): no browser needed.
const { test, expect } = require('@playwright/test');
const { fastest, findMe, gbStory, povStory, prepare } = require('../scripts/shorts/lapse');

const T0 = Date.parse('2026-12-15T22:30:00Z');

test('the ride-along picks an express that keeps moving at a speed a train can do', () => {
  const at = (lat) => [['t', lat, -1.5, 0, '1S23'], ['t', 53, -1, 0, '1A01'], ['t', 52, -1, 0, '1A01'],   // a headcode seen twice: no
    ['t', 51 + lat / 1000, -2, 0, '1V40'], ['t', 50, -3, 0, '2C11']];
  const readings = [at(52.0), at(52.02), at(52.04)];   // 1S23: about 83 mph
  readings[2].push(['t', 55, -4, 0, '1E99']);           // only in the last reading: no
  const jumper = [[['t', 50, -4, 0, '1C93']], [['t', 51, -4, 0, '1C93']], [['t', 51, -4, 0, '1C93']]];   // 70 miles in a minute, then still
  expect(fastest(readings, 60)).toMatchObject({ id: '1S23', at: [52.04, -1.5] });
  expect(Math.round(fastest(readings, 60).mph)).toBe(83);
  expect(fastest(jumper, 60)).toBeNull();
});

test('the followed train is the one with its headcode nearest where it was', () => {
  const rows = [['t', 50, -4, 0, '1S23'], ['t', 52.01, -1.5, 3, '1S23'], ['a', 52, -1.5, 90, '', 'BAW1']];
  expect(findMe(rows, { kind: 't', id: '1S23' }, [52, -1.5])[1]).toBe(52.01);
  expect(findMe(rows, { kind: 't', id: '1S23' }, [57, -6])).toBeNull();                    // a namesake far away is not it
  expect(findMe(rows, { kind: 'a', id: 'BAW1' }, null)[5]).toBe('BAW1');
});

test('a train reported in steps glides between them, with its speed and miles', () => {
  const follow = { kind: 't', id: '1S23' };
  // Reported at 52.0 for a minute, then 52.015 (about a mile on): every 10 s.
  const samples = [...Array(13).keys()].map((i) => ({ t: T0 + i * 10000, rows: [['t', i < 6 ? 52.0 : 52.015, -1.5, i < 6 ? 0 : 4, '1S23']] }));
  prepare({ mode: 'pov', follow }, samples);
  expect(samples[3].me[0]).toBeCloseTo(52.0075, 5);               // halfway between the two reports
  expect(samples[12].me[0]).toBe(52.015);
  expect(Math.round(samples[12].miles * 10) / 10).toBe(1);
  expect(samples[12].stats[1]).toEqual({ value: '+4', label: 'min late' });
  expect(samples[0].stats[1]).toEqual({ value: 'On time', label: 'running' });
  const story = povStory(follow, { operator: 'LNER', origin: "LONDON KING'S CROSS", destination: 'EDINBURGH' }, samples);
  expect(story.hook).toEqual({ tag: 'POV · 2 MINUTES IN 30 SECONDS', title: 'Ride along with **1S23**' });
  expect(story.hud.title).toBe("London King's Cross to Edinburgh");
});

test('a train reported back at an older place now and then never jumps backwards', () => {
  const follow = { kind: 't', id: '1Y44' };
  // Heading east 0.01 degrees a minute, but every third report repeats a place
  // from three minutes before, as the real feed does.
  const lons = [...Array(16).keys()].map((i) => (i % 3 === 2 && i > 3 ? (i - 3) * 0.01 : i * 0.01));
  const samples = lons.map((lon, i) => ({ t: T0 + i * 60000, rows: [['t', 51.5, lon, 0, '1Y44']] }));
  prepare({ mode: 'pov', follow }, samples);
  for (let i = 1; i < samples.length; i += 1) expect(samples[i].me[1]).toBeGreaterThanOrEqual(samples[i - 1].me[1]);
  expect(samples[15].me[1]).toBeCloseTo(0.15, 5);
  expect(Math.round(samples[15].miles * 10) / 10).toBeCloseTo(6.5, 0);   // 0.15 degrees east, not the zig-zag
});

test('the time-lapse says what happened: the railway going to sleep, or waking up', () => {
  const lapse = (start, from, to) => prepare({ mode: 'gb' }, [...Array(20).keys()].map((i) => ({
    t: start + i * 6 * 60000,
    rows: [...Array(Math.round(from + (to - from) * i / 19)).keys()].map((k) => ['t', 52, -1, k % 4 ? 0 : 9, '1A00']).concat([['a', 52, -1, 0, '', 'X']]),
  })));
  const night = lapse(T0, 1500, 600);
  expect(gbStory(night).hook).toEqual({ tag: '2 HOURS IN 30 SECONDS', title: "**1,500 to 600 trains**: watch Britain's railway go to sleep" });
  expect(night[0].stats).toEqual([{ value: '1,500', label: 'trains running' }, { value: '1', label: 'planes overhead' }, { value: '25%', label: '5+ min late' }]);
  expect(gbStory(lapse(Date.parse('2026-12-16T05:00:00Z'), 300, 1400)).hook.title).toBe('**474 to 1,400 trains**: watch Britain wake up');   // the first reading mended, as the chart shows it
  expect(gbStory(lapse(Date.parse('2026-12-16T12:00:00Z'), 1500, 1500)).hook.title).toBe('**1,500 trains** at once: 2 hours of Britain on the move');
  const short = prepare({ mode: 'gb' }, [...Array(20).keys()].map((i) => ({ t: T0 + i * 5 * 60000, rows: [['t', 52, -1, 0, '1A00']] })));
  expect(gbStory(short).hook.tag).toBe('95 MINUTES IN 30 SECONDS');                  // not rounded up to "2 hours"
});

test('every other train glides along its own track, without flicking back or leaping', () => {
  const { tracks } = require('../scripts/shorts/lapse');
  // Two trains with the same headcode 200 km apart, read every 10 s: one heads
  // east with a stale place repeated, the other comes in late after a gap.
  const samples = [...Array(12).keys()].map((i) => ({
    t: T0 + i * 10000,
    rows: [['t', 51.5, i === 5 ? 0.001 : i * 0.002, 0, '2C10'], ['t', 53.3, i < 8 ? -1.5 : -1.47, 3, '2C10']],
  }));
  const all = tracks(samples);
  expect(all).toHaveLength(2);
  const east = all.find((t) => t.pts[0][0] === 51.5), north = all.find((t) => t.pts[0][0] === 53.3);
  for (let i = 1; i < east.pts.length; i += 1) expect(east.pts[i][1]).toBeGreaterThanOrEqual(east.pts[i - 1][1]);
  // 2 km made up in one reading: it sets off early, never above 125 mph.
  for (let i = 1; i < north.pts.length; i += 1) expect(Math.abs(north.pts[i][1] - north.pts[i - 1][1])).toBeLessThan(0.006);
  expect(north.pts[11][1]).toBeCloseTo(-1.47, 4);
  expect(north.pts[0][2]).toBe(3);
});

test('a feed that drops out for a few minutes does not empty the sky', () => {
  const planes = [...Array(40).keys()].map((i) => (i >= 20 && i < 26 ? 0 : 60));
  const samples = planes.map((n, i) => ({ t: T0 + i * 20000, rows: [...Array(n).keys()].map((k) => ['a', 52, k * 0.1, 90, '', `AB${k}`, 30000, 400, 0]) }));
  prepare({ mode: 'gb' }, samples);
  expect(samples.map((s) => s.planes)).toEqual(Array(40).fill(60));
});

test('a trains-only time-lapse leaves planes out and counts trains added since it began', () => {
  const samples = [...Array(12).keys()].map((i) => ({
    t: Date.UTC(2026, 11, 16, 5, 0) + i * 20 * 60000,
    rows: [...[...Array(1000 + i * 100).keys()].map((k) => ['t', 52, k * 0.001, 0, `1A${k}`]), ['a', 52, 0, 90, '', 'BAW1', 30000, 400, 0]],
  }));
  prepare({ mode: 'gb', trainsOnly: true }, samples);
  expect(samples.every((s) => s.rows.every((r) => r[0] === 't'))).toBe(true);
  expect(samples[11].stats[1]).toEqual({ value: '+1,100', label: 'since 05:00' });
  const story = gbStory(samples, true);
  expect(story.hook.title).toBe('**1,000 to 2,100 trains**: watch Britain wake up');
  expect(story.hud.kicker).toBe('Every train, live data');
  expect(story.end.title).toBe('Every train in Britain');
});

test('a morning already busy with trains is the rush hour, or the skies filling up', () => {
  const at = (i, planes) => ({ t: Date.UTC(2026, 11, 16, 6, 45) + i * 20 * 60000, trains: 3000 + i * 10, planes });
  expect(gbStory([at(0, 230), at(5, 320)]).hook.title).toBe("**230 to 320 planes**: watch Britain's skies fill up");
  expect(gbStory([at(0, 230), at(5, 320)]).chart).toBe('planes');
  expect(gbStory([at(0, 300), at(5, 320)]).hook.title).toBe("**3,050 trains** at once in Britain's morning rush hour");
});

test('an airport time-lapse counts its landings and take-offs, and smooths each plane\'s zig-zag', () => {
  const { PLACES, airportMoves, areaStats, areaStory, flights } = require('../scripts/shorts/lapse');
  const lhr = PLACES.heathrow;
  // Every 8 s for an hour: BAW1 comes in from the east and lands; EZY2 takes off;
  // VIR3 passes over high. Each reading wobbles 200 m side to side.
  const samples = [...Array(450).keys()].map((i) => {
    const wobble = (i % 2 ? 1 : -1) * 0.0018;
    const rows = [];
    if (i < 200) rows.push(['a', 51.47 + wobble, -0.4543 + 0.4 * (1 - i / 199), 270, '', 'BAW1', Math.round(4000 * (1 - i / 199)), 150, -1]);
    if (i > 250 && i < 400) rows.push(['a', 51.47 + wobble, -0.4543 - 0.4 * ((i - 251) / 148), 270, '', 'EZY2', Math.round(4000 * (i - 251) / 148), 160, 1]);
    rows.push(['a', 51.6, -0.9 + i / 450, 90, '', 'VIR3', 36000, 450, 0]);
    return { t: Date.parse('2026-12-18T12:00:00Z') + i * 8000, rows, planes: rows.length };
  });
  const moves = airportMoves(samples, lhr);
  expect([...moves.landed.keys()]).toEqual(['BAW1']);
  expect([...moves.left.keys()]).toEqual(['EZY2']);
  areaStats(samples, moves);
  expect(samples[449].stats).toEqual([{ value: '1', label: 'landed' }, { value: '1', label: 'took off' }, { value: '1', label: 'in the sky' }]);
  expect(samples[100].stats[0].value).toBe('0');
  const story = areaStory(samples, lhr, moves);
  expect(story.hook).toEqual({ tag: '1 HOUR IN 30 SECONDS', title: 'Every plane into **Heathrow**, like ants' });
  expect(story.end.title).toBe('1 landings');
  expect(story.hud.kicker).toBe('Real flights, ADS-B, smoothed');
  // Steadied, the wobble is gone: each step is mostly along the way it flies.
  const baw = flights(samples).find((t) => t.id === 'BAW1');
  const sideways = baw.pts.slice(4, -4).map((p) => Math.abs(p[0] - 51.47));
  expect(Math.max(...sideways)).toBeLessThan(0.0005);
  expect(baw.pts[100][2]).toBe(270);                // heading from its track: west
});

test('an airport time-lapse flies each real plane at a steady speed, though its reports come unevenly', () => {
  const { flights, km } = require('../scripts/shorts/lapse');
  // A plane at a steady 250 knots west, read every 8 s, but the feed reports
  // it every 8 or 16 s, held in between and sometimes a reading late: the raw
  // places lurch (no move, then a double one). Out of the box for two minutes
  // half way, it is two flights, not one dragged across the gap.
  const t0 = Date.parse('2026-12-18T12:00:00Z'), KMS = 250 * 1.852 / 3600, DEG = 1 / (111.2 * Math.cos(51.47 * Math.PI / 180));
  const reported = (i) => { const k = i % 5 === 2 ? i - 2 : i % 2 ? i - 1 : i; return k * 8 * KMS * DEG; };
  const samples = [...Array(200).keys()].map((i) => ({ t: t0 + i * 8000,
    rows: i >= 90 && i < 105 ? [] : [['a', 51.47, 0.3 - reported(i), 270, '', 'BAW1', 3000, 250, -1]] }));
  const [one, two] = flights(samples);
  expect([one.from, two.from]).toEqual([0, 105]);
  expect(one.pts.length).toBeLessThan(91);
  for (const f of [one, two]) {
    const steps = f.pts.slice(5, -5).map((p, k, a) => (k ? km(a[k - 1], p) : null)).slice(1);
    const want = 8 * KMS;
    expect(Math.min(...steps)).toBeGreaterThan(want * 0.8);    // raw: 0 km, then twice the step
    expect(Math.max(...steps)).toBeLessThan(want * 1.2);
  }
  // A report kilometres off the track (the feed's glitch) is dropped, not flown to and back.
  const glitch = samples.map((x, i) => ({ ...x, rows: x.rows.map((r) => (i === 40 ? [r[0], r[1] + 0.05, ...r.slice(2)] : r)) }));
  const off = flights(glitch)[0].pts.map((p) => Math.abs(p[0] - 51.47));
  expect(Math.max(...off)).toBeLessThan(0.002);
  // A helicopter hovering, drifting a few metres each way, does not spin round.
  const hover = [...Array(60).keys()].map((i) => ({ t: t0 + i * 8000, rows: [['a', 51.5 + (i % 3) * 0.0004, -0.1 + ((i * 7) % 5) * 0.0004, 0, '', 'LDG1', 900, 5, 0]] }));
  const turns = flights(hover)[0].pts.map((p, k, a) => (k ? Math.abs(((p[2] - a[k - 1][2] + 540) % 360) - 180) : 0));
  expect(Math.max(...turns)).toBeLessThanOrEqual(24);
  // A plane reported only twice is too little to fly.
  expect(flights([{ t: t0, rows: [['a', 51, 0, 0, '', 'X1', 3000, 200, 0]] }, { t: t0 + 8000, rows: [['a', 51.01, 0, 0, '', 'X1', 3000, 200, 0]] }])).toEqual([]);
});

test('an airport time-lapse shows the airport\'s own traffic, not airliners cruising over or planes parked', () => {
  const { airportTraffic } = require('../scripts/shorts/lapse');
  const samples = [{ rows: [
    ['a', 51.47, -0.30, 270, '', 'BAW1', 3000, 160, -1],       // on approach: kept
    ['a', 51.60, -0.50, 90, '', 'VIR3', 36000, 450, 0],         // cruising over: left out
    ['a', 51.4700, -0.4543, 0, '', 'AFR4', null, 8, 0],          // taxiing: left out
    ['t', 51.5, -0.1, 0, '1A01'],                                // not a plane: left out
  ] }, { rows: [['a', 51.47, -0.35, 270, '', 'BAW1', 2000, 150, -1], ['a', 51.62, -0.40, 90, '', 'VIR3', 36000, 450, 0]] }];
  airportTraffic(samples);
  expect(samples.map((s) => s.rows.map((r) => r[5]))).toEqual([['BAW1'], ['BAW1']]);
  expect(samples[0].planes).toBe(1);
});
