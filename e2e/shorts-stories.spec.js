// The words of the story Shorts (scripts/shorts/stories.js): no browser needed.
const { test, expect } = require('@playwright/test');
const { lateStory, planeStory, trainStory, raceStory, nice } = require('../scripts/shorts/stories');

const NOW = new Date('2026-12-15T20:30:00Z');
const NOTICE = {
  operators: ['Southern'], planned: false,
  summary: 'Disruption between Hastings and Ashford International expected until the end of the day ',
  description: '<p>A <a href="#">fault with the signalling system</a> between Hastings and Ashford international means that all lines are disrupted.</p>'
    + '<p>Services are disrupted between Rye and Ashford International. This is due to a signal failure in the Rye area. </p>'
    + '<p><strong>Replacement buses are in operation</strong></p><ul><li>Rye to Ashford International</li><li>Ashford International to Rye</li></ul>',
};
const PLACES = { Rye: [50.952, 0.731], Winchelsea: [50.934, 0.702] };
const find = async (name) => PLACES[name] || null;

test('a late train is told with the reason National Rail gives, and the place it names is ringed', async () => {
  const trains = [
    { name: '2O02', operator: 'London Underground', origin: 'UPMINSTER L.T.', destination: 'TOWER HILL L.T.', delay_minutes: 177, lat: 51.46, lon: -0.30 },   // a Tube data slip
    { name: '4N51', operator: 'Direct Rail Services', origin: 'DONCASTER', destination: 'TEES DOCK', delay_minutes: 75, lat: 53.9, lon: -1.2 },          // freight
    { name: '1Y83', operator: 'Northern', origin: 'WINDERMERE', destination: 'MANCHESTER AIRPORT', delay_minutes: 62, lat: 54.1, lon: -2.8 },         // no reason given
    { name: '2D58', operator: 'Southern', origin: 'EASTBOURNE', destination: 'ASHFORD INTERNATIONAL', next_location: 'WINCHELSEA', delay_minutes: 53, lat: 50.926, lon: 0.636 },
  ];
  const story = await lateStory(trains, [NOTICE], find, NOW);
  expect(story.name).toBe('late-train-2D58');
  expect(story.hook.title).toBe('This train is **53 minutes** late.');
  expect(story.hook.tag).toBe('RIGHT NOW · 20:30');
  expect(story.cards[0]).toMatchObject({ chip: 'Southern', big: '2D58', badge: '+53 min', title: 'Eastbourne → Ashford International', body: 'Next: Winchelsea.' });
  expect(story.cards[1].title).toBe('A signal failure in the Rye area.');
  expect(story.cards[1].body).toBe('Disruption between Hastings and Ashford International.');
  expect(story.cards[1].extra).toEqual({ tag: 'BUS', text: 'Replacement buses: Rye ⇄ Ashford International' });
  expect(story.mark).toMatchObject({ lat: 50.952, lon: 0.731, label: '⚠ Rye' });
  expect(story.places.map((p) => p[0])).toEqual(['Winchelsea', 'Rye']);
});

test('no reason, no late-train story: a delay without an explanation is not a Short', async () => {
  const trains = [{ name: '1Y83', operator: 'Northern', origin: 'WINDERMERE', destination: 'MANCHESTER AIRPORT', delay_minutes: 62, lat: 54.1, lon: -2.8 }];
  expect(await lateStory(trains, [NOTICE], find, NOW)).toBeNull();
  expect(await lateStory(trains, [{ ...NOTICE, operators: ['Northern'], planned: true, summary: 'Engineering works at Windermere' }], find, NOW)).toBeNull();
});

test('a military plane near its home base says what it is and where it lives', () => {
  const scene = { kind: 'planes', lat: 53.19, lon: -0.50, anchor: { lat: 52.947, lon: -1.146, place: 'Nottingham' }, place: '50 km north-east of Nottingham',
    why: 'Military: Boeing RC-135 Rivet Joint 50 km north-east of Nottingham',
    stats: [{ value: '600 ft', label: 'altitude' }, { value: '140 kt', label: 'speed' }, { value: 'RRR7299', label: 'callsign' }],
    list: [{ main: 'Boeing RC-135 Rivet Joint' }, { main: 'Military surveillance aircraft.' }] };
  const story = planeStory(scene, NOW);
  expect(story.hook.title).toBe("What's this **military plane** doing near Nottingham?");
  expect(story.focus).toMatchObject({ icon: 'plane', match: 'RRR7299', tone: 'purple' });
  expect(story.cards[0].stats.map((s) => s.label)).toEqual(['altitude', 'speed']);
  expect(story.cards[1].body).toContain('RC-135W Airseeker');
  expect(story.cards[1].body).toContain('RAF Waddington');
  expect(story.mark).toMatchObject({ label: 'RAF Waddington' });
  // A long way from home, no base is claimed.
  expect(planeStory({ ...scene, lat: 56, lon: -4 }, NOW).mark).toBeNull();
});

test('a test train keeps its whole route, tidied, and its fact splits into a title and the rest', () => {
  const scene = { kind: 'rare', key: 'rare:nr:571Q47CI15', lat: 54.3, lon: -2.7, why: 'Test train 1Q47 on the move: Derby R.t.c.(network Rail) to Carlisle',
    stats: [{ value: '1Q47', label: 'headcode' }, { value: 'On time', label: 'running' }], list: [{ main: 'Test or track-recording train.', sub: 'Colas Rail' }],
    fact: 'Headcodes with a Q in them, like 1Q23, are Network Rail test trains. The best known is the yellow New Measurement Train.' };
  const story = trainStory(scene, NOW);
  expect(story.cards[0]).toMatchObject({ chip: 'Colas Rail', big: '1Q47', title: 'Derby RTC → Carlisle' });
  expect(story.cards[1].title).toBe('Headcodes with a Q in them, like 1Q23, are Network Rail test trains.');
  expect(story.cards[1].body).toBe('The best known is the yellow New Measurement Train.');
  expect(story.focus.zoom).toBe(12);
  expect(trainStory({ ...scene, key: 'rare:td:D5:1Q47' }, NOW).focus.zoom).toBeLessThan(11);   // a signal-section position: further out
  expect(nice('Mossend Loco Holding Sdgs')).toBe('Mossend Loco Holding Sidings');
});

test('train against car names both ends and the winner', () => {
  const scene = { kind: 'race', place: 'Edinburgh', lat: 55.95, lon: -3.19, anchor: { lat: 55.86, lon: -4.25, place: 'Glasgow' },
    stats: [{ value: '22:10', label: 'by train' }, { value: '21:16', label: 'by car' }, { value: 'Car by 54 min', label: 'first there' }],
    lines: [{ points: [[55.95, -3.19], [55.9, -3.7], [55.86, -4.25]] }], list: [{ main: 'Train: the 21:00 from Edinburgh' }] };
  const story = raceStory(scene, NOW);
  expect(story.hook.title).toBe('Edinburgh to Glasgow: **train or car?**');
  expect(story.cards[1].title).toBe('Car by 54 min.');
  expect(story.line).toHaveLength(3);
  expect(story.places.map((p) => p[0])).toEqual(['Edinburgh', 'Glasgow']);
});
