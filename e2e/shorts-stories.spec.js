// The words of the story Shorts (scripts/shorts/stories.js): no browser needed.
const { test, expect } = require('@playwright/test');
const { lateStory, planeStory, airlinerStory, trainStory, raceStory, landingsStory, queueLine, placeQueue, busesStory, rainStory, factStory, nice } = require('../scripts/shorts/stories');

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

test('a blank callsign is "hidden", a tilt-rotor is an aircraft, and an Osprey near Mildenhall is home', () => {
  const scene = { kind: 'planes', lat: 52.35, lon: 0.75, anchor: { lat: 52.63, lon: 1.30, place: 'Norwich' }, place: '45 km south-west of Norwich',
    why: 'Military: Bell Boeing V-22 Osprey 45 km south-west of Norwich',
    stats: [{ value: '1,900 ft', label: 'altitude' }, { value: '235 kt', label: 'speed' }, { value: '00000000', label: 'callsign' }],
    list: [{ main: 'Bell Boeing V-22 Osprey' }, { main: 'Military aircraft.' }] };
  const story = planeStory(scene, NOW);
  expect(story.hook.title).toBe("What's this **military aircraft** doing near Norwich?");
  expect(story.cards[0]).toMatchObject({ chip: 'MILITARY · CALLSIGN HIDDEN', big: 'V-22 Osprey' });
  expect(story.focus).toMatchObject({ label: 'V-22 Osprey', match: '00000000' });   // still found on the map by its blank callsign
  expect(story.mark).toMatchObject({ label: 'RAF Mildenhall' });
});

test('an airliner story is only for the giants, names the airline, and says landing or take-off from the climb', () => {
  const scene = (type, callsign, alt, speed, lat = 51.40, lon = -0.62) => ({ kind: 'planes', lat, lon, anchor: { place: 'London' }, place: '30 km south-west of London',
    why: `Look up: ${type} 30 km south-west of London`, list: [{ main: type }],
    stats: [{ value: alt, label: 'altitude' }, { value: speed, label: 'speed' }, { value: callsign, label: 'callsign' }] });
  const up = airlinerStory(scene('Airbus A380', 'ETD42B', '4,700 ft', '237 kt'), NOW, 1);
  expect(up.hook.title).toBe("The world's **biggest airliner** just took off from Heathrow.");
  expect(up.hook.sub).toBe('Etihad · Airbus A380');
  expect(up.mark).toMatchObject({ label: 'Heathrow' });
  expect(airlinerStory(scene('Airbus A380', 'ETD42B', '3,600 ft', '159 kt'), NOW, -1).hook.title).toContain('coming in to land at Heathrow');
  const high = airlinerStory(scene('Boeing 747-400', 'UPS203', '39,000 ft', '454 kt', 52.6, -2.1), NOW, 0);
  expect(high.hook.title).toBe('The **Queen of the Skies** is flying over London.');
  expect(high.mark).toBeNull();
  expect(high.rank).toBeGreaterThan(up.rank);                                   // an A380 is picked before a 747
  expect(airlinerStory(scene('Airbus A320', 'EZY12', '4,000 ft', '200 kt'), NOW, 1)).toBeNull();   // an everyday jet is not a story
});

test('a 1Z parcels train is not passed off as a railtour', () => {
  const scene = { kind: 'special', key: 'special:nr:721Z04', lat: 51.6, lon: -0.4, why: 'Special train: 1Z04 Wembley Inter City Depot to Mossend Loco Holding Sdgs',
    list_title: 'About this train · Varamis Rail', stats: [{ value: '1Z04', label: 'headcode' }], list: [{ main: 'Special passenger train.' }] };
  expect(trainStory(scene, NOW)).toBeNull();
  const tour = trainStory({ ...scene, list_title: 'About this train · West Coast Railways', fact: 'A 1Z headcode marks a special passenger train.' }, NOW);
  expect(tour.cards[0]).toMatchObject({ chip: 'West Coast Railways', title: 'Wembley Inter City Depot → Mossend Loco Holding Sidings' });
});

test('a story says the right part of the day, and a close-up map gets a name people know', () => {
  const { partOfDay, nearestCity } = require('../scripts/shorts/stories');
  expect(partOfDay(new Date('2026-12-16T08:00:00Z'))).toBe('this morning');
  expect(partOfDay(new Date('2026-12-16T12:56:00Z'))).toBe('this afternoon');
  expect(partOfDay(new Date('2026-12-16T18:30:00Z'))).toBe('this evening');
  expect(partOfDay(new Date('2026-12-16T23:30:00Z'))).toBe('tonight');
  // Summer time: 07:30 UTC is 08:30 in London.
  expect(partOfDay(new Date('2026-07-01T04:30:00Z'))).toBe('this morning');
  const scene = { kind: 'rare', why: 'Test train: 1Q16 Landore Tmd to Derby Rtc', stats: [{ label: 'headcode', value: '1Q16' }], lat: 51.66, lon: -3.9, key: 'rare:1Q16' };
  expect(trainStory(scene, new Date('2026-12-16T12:56:00Z')).hook.title).toBe('This **test train** is checking the track this afternoon.');
  expect(nearestCity(51.66, -3.9)[0]).toBe('Swansea');
  expect(nearestCity(58.9, -6.5)).toBeNull();   // out at sea: no name rather than a far one
});

test('the story camera never jolts: from start to end, no frame jumps the map, in the long cut or the quick one', async ({ page }) => {
  const fs = require('node:fs');
  const path = require('node:path');
  const root = path.resolve(__dirname, '..');
  const { TIMELINES } = require('../scripts/shorts/timeline.js');
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route('**/__story', (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(root, 'scripts/shorts/story.html')) }));
  await page.route('**/__shorts/timeline.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'scripts/shorts/timeline.js')) }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.js')) }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.css')) }));
  await page.route(/tiles\.test/, (r) => r.fulfill({ status: 404, body: '' }));
  for (const cut of ['long', 'quick']) {
  await page.goto('/__story');
  const story = {
    cut,
    kinds: 't', hook: { tag: 'RIGHT NOW', title: 'Late' }, end: { title: 'End', sub: '' },
    focus: { lat: 50.85, lon: -1.18, zoom: 11, tone: 'red', label: '1T49', match: '1T49' },
    mark: { lat: 50.80, lon: -1.07, label: 'Portsmouth' },
    cards: [{ big: '1T49', title: 'London Waterloo to Portsmouth Harbour' }, { kicker: 'Why is it late?', title: 'A signal fault' }],
  };
  await page.evaluate((s) => window.setup('https://tiles.test/{z}/{x}/{y}.png', [], { national: [], detail: [] }, s), story);
  // Where the focus sits on screen, and the map's zoom, every frame of the 30 fps film.
  const frames = await page.evaluate((seconds) => {
    const out = [];
    for (let f = 0; f <= seconds * 30; f += 1) {
      window.render(f / 30);
      const p = map.latLngToContainerPoint([50.85, -1.18]);
      out.push({ t: f / 30, x: p.x, y: p.y, z: map.getZoom() });
    }
    return out;
  }, TIMELINES[cut].seconds);
  let worst = { d: 0 };
  for (let i = 1; i < frames.length; i += 1) {
    const a = frames[i - 1], b = frames[i];
    const dz = Math.abs(b.z - a.z);
    // Screen movement of the focus, not counting what the zoom itself carries it by.
    const d = dz > 0.02 ? 0 : Math.hypot(b.x - a.x, b.y - a.y);
    if (d > worst.d) worst = { d, t: b.t };
    expect(dz, `${cut}: zoom jump at ${b.t.toFixed(2)} s`).toBeLessThan(0.2);
  }
  expect(worst.d, `${cut}: the focus jumps ${Math.round(worst.d)} px in one frame at ${worst.t && worst.t.toFixed(2)} s`).toBeLessThan(40);
  }
});

test('stories about many things: the landing queue, a city of buses, rain making trains late, a station fact', () => {
  const now = new Date('2026-12-16T19:30:00Z');
  const queue = landingsStory({ kind: 'landings', place: 'Heathrow', lat: 51.47, lon: -0.454, anchor: { lat: 51.465, lon: -0.117 }, count: 9,
    stats: [{ value: '1 min', label: 'next touchdown' }, { value: '9', label: 'on the way in' }, { value: '27L and 27R', label: 'runway in use' }],
    list: [{ main: 'BAW425  Airbus A320neo', sub: 'From AGP', value: '1 min' }] }, now);
  expect(queue.hook.title).toBe('**9 planes** are lining up to land at Heathrow.');
  expect(queue.cards[0].title).toBe('Landing on runway 27L and 27R');
  expect(queue.cards[1].list[0]).toEqual({ main: 'BAW425 · Airbus A320neo', sub: 'From AGP', value: '1 min' });
  expect(queue.mark).toBeNull();   // placed later, from the positions the video draws
  expect(landingsStory({ kind: 'landings', place: 'Leeds', lat: 53.9, lon: -1.6, count: 2, stats: [] }, now)).toBeNull();   // two planes is no queue

  const city = busesStory({ kind: 'buses', place: 'Newcastle', lat: 54.968, lon: -1.617, zoom: 11.2, count: 288,
    stats: [{ value: '288', label: 'buses' }, { value: '112', label: 'routes running' }, { value: 'Route 301', label: 'busiest, 11 buses' }], list: [] }, now);
  expect(city.hook.title).toBe('**288 buses** are on the road in Newcastle this evening.');
  expect(city.kinds).toBe('b');
  expect(city.cards[0].stats).toEqual([]);                       // no box saying the count again
  // The bus feed is England's: "Great Britain" would claim Scotland and Wales.
  const all = busesStory({ kind: 'buses', place: 'Great Britain', lat: 54, lon: -2, count: 12889, stats: [{ value: '12,889', label: 'buses tracked' }] }, now);
  expect(all.hook.title).toBe('**12,889 buses** are on the road across England this evening.');
  expect(all.name).toBe('buses-england');

  const wet = { kind: 'rain', key: 'rain:Brighton', place: 'Brighton', lat: 50.83, lon: -0.14,
    stats: [{ value: '12.2', label: 'mm/h at its heaviest' }, { value: '75%', label: 'of 82 trains on time' }, { value: '14', label: 'trains late' }],
    list: [{ main: '1C54 to Portsmouth Harbour', sub: 'Southern', value: '+26 min' }] };
  const rain = rainStory(wet, now);
  expect(rain.hook.title).toBe('Heavy rain over Brighton is making **14 trains late**.');
  expect(rain.rain).toBe(true);
  expect(rainStory({ ...wet, stats: [{ value: '1.1', label: 'mm/h at its heaviest' }, { value: '14', label: 'trains late' }] }, now)).toBeNull();   // drizzle
  expect(rainStory({ ...wet, key: 'national:rain', place: 'Great Britain' }, now)).toBeNull();

  const fact = factStory({ kind: 'fact', key: 'fact:quietest-station', place: 'Reddish South', station: 'Reddish South', lat: 53.4, lon: -2.2, zoom: 13.4,
    why: "Britain's quietest station is Reddish South: just 94 entries and exits in 2025-26.", stats: [{ value: '94', label: 'passengers a year' }],
    list: [], source: 'Office of Rail and Road station usage' }, now);
  expect(fact.hook.title).toBe("Britain's quietest station is **Reddish South**.");
  expect(fact.cards[0]).toMatchObject({ big: '94', title: 'Reddish South', body: 'Just 94 entries and exits in 2025-26.' });
  expect(factStory({ kind: 'fact', key: 'fact:trains-now', place: 'Great Britain', why: 'There are 1,671 trains running.' }, now)).toBeNull();   // no place to fly to
});

test('the landing queue is drawn where the queued planes are in the video, with the ring on the one at the back', () => {
  const story = landingsStory({ kind: 'landings', place: 'Heathrow', lat: 51.47, lon: -0.454, count: 6, stats: [],
    marks: [{ label: 'BAW1 · 1 min', tone: 'air' }, { label: 'BAW2 · 2 min', tone: 'air' }, { label: 'BAW3 · 4 min', tone: 'air' }, { label: 'Heathrow', tone: 'place' }] });
  expect(story.queue).toEqual(['BAW1', 'BAW2', 'BAW3']);
  // Positions at filming time: the planes have moved on since the TV's scene was made.
  const rows = [
    ['a', 51.466, -0.10, 270, '', 'BAW3', 4000, 180, -700],
    ['a', 51.468, -0.38, 270, '', 'BAW1 ', 1200, 140, -700],
    ['a', 51.467, -0.25, 270, '', 'BAW2', 2500, 160, -700],
    ['a', 52.0, -1.5, 90, '', 'EZY9', 35000, 450, 0],              // not in the queue
  ];
  const { line, mark } = queueLine(story, rows);
  expect(line).toEqual([[51.47, -0.454], [51.468, -0.38], [51.467, -0.25], [51.466, -0.10]]);
  expect(mark).toMatchObject({ lat: 51.466, lon: -0.10, label: 'Back of the queue' });
  expect(queueLine(story, rows.slice(3))).toMatchObject({ line: null, mark: null });   // gone: no line rather than a wrong one
});

test('the landing Short counts only the planes it shows: the hook, the big number, the list and the line agree', () => {
  // The TV counts 11 on the way in but names the first five; one of those has just landed.
  const scene = { kind: 'landings', place: 'Heathrow', lat: 51.47, lon: -0.454, count: 11, stats: [],
    list: ['BAW1', 'BAW2', 'BAW3', 'BAW4', 'BAW5'].map((c, i) => ({ main: `${c}  Airbus A320`, sub: 'From AGP', value: `${i + 1} min` })),
    marks: ['BAW1', 'BAW2', 'BAW3', 'BAW4', 'BAW5'].map((c) => ({ label: `${c} · 1 min`, tone: 'air' })) };
  const story = landingsStory(scene, new Date('2026-12-16T19:30:00Z'));
  expect(story.hook.title).toBe('**11 planes** are lining up to land at Heathrow.');
  const rows = [['a', 51.467, -0.25, 270, '', 'BAW2'], ['a', 51.466, -0.15, 270, '', 'BAW3'], ['a', 51.465, -0.05, 270, '', 'BAW4'], ['a', 51.46, 0.05, 270, '', 'BAW5']];
  const placed = placeQueue(story, rows);
  expect(placed.hook.title).toBe('**4 planes** are lining up to land at Heathrow.');
  expect(placed.cards[0].big).toBe('4');
  expect(placed.cards[1].list.map((r) => r.main.split(' · ')[0])).toEqual(['BAW2', 'BAW3', 'BAW4', 'BAW5']);
  expect(placed.line).toHaveLength(5);                              // the runway and the four planes
  expect(placeQueue(story, rows.slice(0, 2))).toBeNull();            // two planes is no queue
});
