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
  // Reported at 52.0 for a minute, then 52.1 (about 7 miles on): every 10 s.
  const samples = [...Array(13).keys()].map((i) => ({ t: T0 + i * 10000, rows: [['t', i < 6 ? 52.0 : 52.1, -1.5, i < 6 ? 0 : 4, '1S23']] }));
  prepare({ mode: 'pov', follow }, samples);
  expect(samples[3].me[0]).toBeCloseTo(52.05, 5);                 // halfway between the two reports
  expect(samples[12].me[0]).toBe(52.1);
  expect(Math.round(samples[12].miles)).toBe(7);
  expect(samples[12].stats[1]).toEqual({ value: '+4', label: 'min late' });
  expect(samples[0].stats[1]).toEqual({ value: 'On time', label: 'running' });
  const story = povStory(follow, { operator: 'LNER', origin: "LONDON KING'S CROSS", destination: 'EDINBURGH' }, samples);
  expect(story.hook).toEqual({ tag: 'POV · 2 MINUTES IN 30 SECONDS', title: 'Ride along with **1S23**' });
  expect(story.hud.title).toBe("London King's Cross to Edinburgh");
});

test('the time-lapse says what happened: the railway going to sleep, or waking up', () => {
  const lapse = (start, from, to) => prepare({ mode: 'gb' }, [...Array(20).keys()].map((i) => ({
    t: start + i * 6 * 60000,
    rows: [...Array(Math.round(from + (to - from) * i / 19)).keys()].map((k) => ['t', 52, -1, k % 4 ? 0 : 9, '1A00']).concat([['a', 52, -1, 0, '', 'X']]),
  })));
  const night = lapse(T0, 1500, 600);
  expect(gbStory(night).hook).toEqual({ tag: '2 HOURS IN 30 SECONDS', title: "Watch Britain's railway **go to sleep**" });
  expect(night[0].stats).toEqual([{ value: '1,500', label: 'trains running' }, { value: '1', label: 'planes overhead' }, { value: '25%', label: '5+ min late' }]);
  expect(gbStory(lapse(Date.parse('2026-12-16T05:00:00Z'), 300, 1400)).hook.title).toBe('Watch Britain **wake up**');
  expect(gbStory(lapse(Date.parse('2026-12-16T12:00:00Z'), 1500, 1500)).hook.title).toBe('**2 hours** of Britain on the move');
  const short = prepare({ mode: 'gb' }, [...Array(20).keys()].map((i) => ({ t: T0 + i * 5 * 60000, rows: [['t', 52, -1, 0, '1A00']] })));
  expect(gbStory(short).hook.tag).toBe('95 MINUTES IN 30 SECONDS');                  // not rounded up to "2 hours"
});
