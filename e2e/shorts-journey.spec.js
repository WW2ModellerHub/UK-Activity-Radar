// @ts-check
const { test, expect } = require('@playwright/test');
const { journeyRecording, nice } = require('../scripts/shorts/journey');
const { km } = require('../scripts/shorts/lapse');

// Aberdeen 08:20 to Penzance 21:40, calling at Edinburgh, Birmingham and Bristol (times in UTC, winter).
const T = (hm) => Date.parse(`2026-12-18T${hm}:00Z`) / 1000;
const calls = [[57.1435, -2.0981, 'ABERDEEN', T('08:20')], [55.9521, -3.189, 'EDINBURGH', T('10:50')],
  [52.4778, -1.899, 'BIRMINGHAM NEW STREET', T('15:30')], [51.4491, -2.5813, 'BRISTOL TEMPLE MEADS', T('17:10')], [50.1218, -5.5323, 'PENZANCE', T('21:40')]];
const data = { train: {
  headcode: '1V60', operator: 'XC', from: 'Aberdeen', to: 'Penzance', km: 1160,
  points: [[57.1435, -2.0981, T('08:20')], [55.9521, -3.189, T('10:50')], [55.9521, -3.189, T('10:55')], [53.958, -1.0931, T('13:00')],
    [52.4778, -1.899, T('15:30')], [52.4778, -1.899, T('15:40')], [51.4491, -2.5813, T('17:10')], [51.4491, -2.5813, T('17:15')], [50.1218, -5.5323, T('21:40')]],
  path: [[57.1435, -2.0981], [55.9521, -3.189], [53.958, -1.0931], [52.4778, -1.899], [51.4491, -2.5813], [50.1218, -5.5323]],
  calls,
} };

test('the longest journey, start to finish: the miles, the time on board and the stops, from the timetable', () => {
  const rec = journeyRecording(data);
  expect(rec.from).toBe('Aberdeen');
  expect(rec.to).toBe('Penzance');
  expect(Math.round(rec.miles)).toBe(721);                          // 1,160 km of track
  expect(rec.hours).toBe('13h 20m');
  expect(rec.story.hook).toEqual({ tag: '13 HOURS 20 MIN IN 30 SECONDS', title: "**721 miles** on one train: Britain's longest journey" });
  expect(rec.story.hud).toEqual({ kicker: 'CrossCountry · booked timetable, Network Rail', title: 'Aberdeen → Penzance' });
  expect(rec.story.end.title).toBe('721 miles');
  expect(rec.story.end.sub).toBe('Aberdeen to Penzance in 13h 20m, calling at 3 stations on the way: the longest journey in the timetable on Fri 18 Dec.');
  // A sample a minute, from leaving Aberdeen to a minute after Penzance.
  expect(rec.samples).toHaveLength(13 * 60 + 20 + 2);
  const last = rec.samples[rec.samples.length - 1];
  expect(last.stats).toEqual([{ value: '721', label: 'miles so far' }, { value: '13h 20m', label: 'on board' }, { value: '4 of 4', label: 'stops' }]);   // Penzance counts as its last stop
  expect(rec.samples[0].stats[0].value).toBe('0');
  // Named at a station as it calls, and for a few minutes after; not in between.
  const at = (hm) => rec.samples[Math.round((T(hm) - T('08:20')) / 60)];
  expect(at('10:52').tag).toBe('Edinburgh');
  expect(at('15:32').tag).toBe('Birmingham New Street');
  expect(at('13:00').tag).toBe('');
  // Waiting at Edinburgh, it stays put; it never jumps.
  expect(km(at('10:51').me, at('10:54').me)).toBeLessThan(0.05);
  const steps = rec.samples.slice(1).map((s, i) => km(rec.samples[i].me, s.me));
  expect(Math.max(...steps)).toBeLessThan(5);                        // under 300 km/h, a minute at a time
  // The whole route fits the frame, waiting faint ahead.
  expect(rec.route).toHaveLength(6);
  expect(rec.view.zoom).toBeGreaterThan(5.5);
  expect(rec.view.zoom).toBeLessThan(7.5);          // about 780 km tall in 1,100 px
  expect(rec.pulses.map((p) => p[2])).toEqual([0, 150, 430, 530, 800]);
});

test('station names read naturally', () => {
  expect(nice('BIRMINGHAM NEW STREET')).toBe('Birmingham New Street');
  expect(nice('ST. ERTH')).toBe('St Erth');
  expect(nice('NEWTON-ON-AYR')).toBe('Newton-on-Ayr');
  expect(nice('BURTON-ON-TRENT')).toBe('Burton-on-Trent');
});

test('with no journey in the timetable, it says so rather than filming nothing', () => {
  expect(() => journeyRecording({ train: null })).toThrow('no journey in the timetable');
});
