// Story Shorts: the words and places for one short video about something
// happening right now, built from the site's live data. Pure functions, so the
// tests can check them without a browser; story.js fetches and films.
//
// A story:
//   hook   { tag, title, sub }       the first seconds; **word** is coloured
//   focus  { lat, lon, zoom, label, tone, icon: 'train'|'plane', heading, match }
//   cards  [card, card]              the first at 8 s, the second at 13 s
//          card { kicker, chip, big, badge, title, body, extra: { tag, text }, stats: [{ value, label }], source }
//   mark   { lat, lon, label, tone } a second place the camera turns to (the fault)
//   places [[name, lat, lon]]        station names on the map
//   line   [[lat, lon]]              a route drawn on the map
//   kinds  't' | 'a'                 which dots to draw
//   end    { title, sub }
//   name   file-name slug

const TITLE_WORDS = new Set(['and', 'of', 'the', 'on', 'upon', 'in', 'by', 'via']);

// "ASHFORD INTERNATIONAL" -> "Ashford International"; "Derby R.t.c.(network Rail)" stays readable.
function nice(name) {
  return String(name || '').toLowerCase().replace(/\s+/g, ' ').trim()
    .split(' ').map((w, i) => (i && TITLE_WORDS.has(w) ? w : w.charAt(0).toUpperCase() + w.slice(1))).join(' ')
    .replace(/\bL\.t\.$/i, '').replace(/\s*\(.*?\)\s*$/, '')
    .replace(/\b((?:[a-z]\.){2,})/gi, (m) => m.replace(/\./g, '').toUpperCase())     // "R.t.c." -> "RTC"
    .replace(/\bSdgs\b/g, 'Sidings').replace(/\bL\.?m\.?d\b/gi, 'LMD').trim();
}

const plain = (html) => String(html || '').replace(/<\/(p|li|h\d)>/gi, '$&\n').replace(/<[^>]+>/g, ' ')
  .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&#39;|&rsquo;/g, "'").replace(/[ \t]+/g, ' ').replace(/ *\n */g, '\n').trim();

const sentence = (text) => { const s = String(text || '').trim().replace(/\s+/g, ' ').replace(/\.$/, ''); return s ? `${s.charAt(0).toUpperCase()}${s.slice(1)}.` : ''; };

// A passenger working: class 1, 2 or 9 headcodes (not freight, empty stock or tests).
const passenger = (headcode) => /^[129][A-Z]\d{2}$/.test(String(headcode || ''));

// Train companies whose live positions are estimated, where a huge "delay" is
// usually a data slip, not a story.
const ESTIMATED = /london underground|london overground|elizabeth line|merseyrail|tram/i;

// Words from an incident notice that name the train's route: its origin,
// destination and next stop, without the ones every notice in the area shares.
function routeWords(train) {
  const words = new Set();
  for (const raw of [train.origin, train.destination, train.next_location]) {
    const name = nice(raw).replace(/\b(international|parkway|central|junction|jn|sdgs|s\.b\.)\b/gi, '').trim().toLowerCase();
    if (name.length >= 4 && !/^london\b/.test(name)) words.add(name);
  }
  return [...words];
}

// What caused it, in a few words: "a signal failure in the Rye area".
function cause(description, summary) {
  const text = plain(description);
  const dueTo = text.match(/\bdue to (an? [^.]+?)(?:\.|$)/i) || text.match(/\bfollowing (an? [^.]+?)(?: between| at| in|\.|,|$)/i);
  if (dueTo) return dueTo[1].replace(/\s+/g, ' ').trim();
  const link = String(description || '').match(/<a [^>]*>([^<]{6,80})<\/a>/i);
  if (link) return `${/^(a|an|the)\b/i.test(link[1]) ? '' : /^[aeiou]/i.test(link[1]) ? 'an ' : 'a '}${link[1].trim()}`;
  return String(summary || '').replace(/\s+/g, ' ').trim();
}

// Where the trouble is, as a place name to put a ring round.
function faultPlace(description) {
  const text = plain(description);
  const m = text.match(/\bin the ([A-Z][A-Za-z' -]{2,30}?) area\b/) || text.match(/\b(?:at|near) ([A-Z][A-Za-z' -]{2,30}?)(?: station)?[.,]/);
  return m ? m[1].trim() : '';
}

// Replacement buses, when the notice lists their route.
function buses(description) {
  const html = String(description || '');
  if (!/replacement bus/i.test(html)) return '';
  const li = html.slice(html.search(/replacement bus/i)).match(/<li>(.*?)<\/li>/i);
  return li ? plain(li[1]).replace(/\s+to\s+/i, ' ⇄ ') : 'Replacement buses are running';
}

// A long fact as a short title and the rest below it.
function split(text) {
  const all = sentence(text);
  const [first, ...rest] = all.split(/(?<=\.)\s+(?=[A-Z])/);
  return { title: first, body: rest.join(' ') };
}

// Military aircraft people ask about, what they do, and where they live.
const MILITARY = [
  [/RC-135|Rivet Joint|Airseeker/i, 'The RAF has three of these, the RC-135W Airseeker: it listens to radio and radar signals from far away.', 'RAF Waddington', 53.166, -0.524],
  [/P-8|Poseidon/i, 'A submarine hunter: it patrols the seas around Britain looking for submarines.', 'RAF Lossiemouth', 57.705, -3.339],
  [/Typhoon/i, "A Typhoon fighter jet: the RAF's quick-reaction jets guard UK airspace day and night.", 'RAF Coningsby', 53.093, -0.166],
  [/F-35|Lightning/i, 'An F-35 Lightning stealth fighter.', 'RAF Marham', 52.648, 0.550],
  [/A400M|Atlas/i, 'An Atlas A400M: it carries troops, vehicles and aid around the world.', 'RAF Brize Norton', 51.750, -1.584],
  [/Voyager|A330/i, 'A Voyager: an air-to-air refuelling tanker that tops up fighter jets in flight.', 'RAF Brize Norton', 51.750, -1.584],
  [/C-17|Globemaster/i, 'A C-17 Globemaster: a giant transport that can land on short, rough runways.', 'RAF Brize Norton', 51.750, -1.584],
  [/Chinook/i, 'A Chinook: the twin-rotor heavy-lift helicopter.', 'RAF Odiham', 51.234, -0.943],
  [/Wedgetail|E-7/i, 'An E-7 Wedgetail: a flying radar station that watches the sky for hundreds of miles.', 'RAF Lossiemouth', 57.705, -3.339],
  [/Shadow|King Air/i, 'A Shadow R1: a small surveillance plane that gathers intelligence.', 'RAF Waddington', 53.166, -0.524],
  [/Hawk/i, 'A Hawk: the jet trainer the Red Arrows fly.', 'RAF Valley', 53.248, -4.535],
  [/V-22|Osprey/i, 'A CV-22 Osprey: it takes off like a helicopter, then tilts its rotors forward to fly like a plane. The US Air Force flies them from Suffolk.', 'RAF Mildenhall', 52.362, 0.486],
  [/KC-135|Stratotanker/i, 'A KC-135: a US Air Force tanker that refuels other aircraft in flight.', 'RAF Mildenhall', 52.362, 0.486],
  [/F-15|Eagle/i, 'An F-15 fighter jet, flown by the US Air Force from Suffolk.', 'RAF Lakenheath', 52.409, 0.561],
];
// Airliners worth looking up at: the hook, and what makes each one special.
const AIRLINERS = [
  [/A380/i, "the world's **biggest airliner**", 'The Airbus A380: the biggest passenger plane ever built, with two full decks and room for over 500 people.'],
  [/747/i, 'the **Queen of the Skies**', 'The Boeing 747, the original jumbo jet. Very few still carry passengers: most now fly cargo.'],
  [/A350-1000|777-9|777X/i, 'one of the **newest big jets**', 'One of the newest long-haul jets, built to fly half way round the world without stopping.'],
  [/An-124|Antonov/i, 'a **giant Antonov**', 'An Antonov: one of the biggest cargo planes in the world, built to carry things too big for anything else.'],
  [/Concorde|Beluga/i, 'a **rare giant**', 'One of the rarest sights in British skies.'],
];
const AIRLINES = { BAW: 'British Airways', VIR: 'Virgin Atlantic', UAE: 'Emirates', ETD: 'Etihad', QTR: 'Qatar Airways', SIA: 'Singapore Airlines',
  QFA: 'Qantas', KAL: 'Korean Air', AFR: 'Air France', DLH: 'Lufthansa', KLM: 'KLM', UPS: 'UPS', CLX: 'Cargolux', GTI: 'Atlas Air', FDX: 'FedEx',
  AAL: 'American Airlines', UAL: 'United', DAL: 'Delta', ACA: 'Air Canada', CPA: 'Cathay Pacific', ANA: 'ANA', JAL: 'Japan Airlines', THY: 'Turkish Airlines',
  SVA: 'Saudia', MAS: 'Malaysia Airlines', CCA: 'Air China', AIC: 'Air India', EIN: 'Aer Lingus', EZY: 'easyJet', RYR: 'Ryanair', TOM: 'TUI' };
const AIRPORTS = [['Heathrow', 51.470, -0.454], ['Gatwick', 51.153, -0.182], ['Stansted', 51.885, 0.235], ['Manchester Airport', 53.354, -2.275],
  ['Birmingham Airport', 52.454, -1.748], ['Edinburgh Airport', 55.950, -3.372], ['Glasgow Airport', 55.872, -4.433], ['Luton', 51.875, -0.368],
  ['East Midlands Airport', 52.831, -1.328], ['Prestwick', 55.509, -4.587]];
// A callsign the transponder left blank.
const realCallsign = (c) => (c && !/^0+$/.test(c) ? c : '');

const kmBetween = (a, b) => 111 * Math.hypot(a[0] - b[0], (a[1] - b[1]) * Math.cos(a[0] * Math.PI / 180));

// "this morning", "this afternoon", "this evening" or "tonight", in UK time.
function partOfDay(date) {
  const h = Number(new Intl.DateTimeFormat('en-GB', { hour: 'numeric', hourCycle: 'h23', timeZone: 'Europe/London' }).format(date));
  return h >= 5 && h < 12 ? 'this morning' : h >= 12 && h < 17 ? 'this afternoon' : h >= 17 && h < 21 ? 'this evening' : 'tonight';
}

// Cities and big towns, so a close-up map always has a name people know.
const CITIES = [
  ['London', 51.507, -0.128], ['Birmingham', 52.486, -1.890], ['Manchester', 53.480, -2.242], ['Leeds', 53.800, -1.549],
  ['Glasgow', 55.864, -4.252], ['Edinburgh', 55.953, -3.189], ['Liverpool', 53.408, -2.992], ['Bristol', 51.455, -2.588],
  ['Sheffield', 53.381, -1.470], ['Newcastle', 54.978, -1.618], ['Nottingham', 52.954, -1.158], ['Leicester', 52.637, -1.140],
  ['Cardiff', 51.481, -3.179], ['Swansea', 51.621, -3.944], ['Newport', 51.588, -2.998], ['Southampton', 50.910, -1.404],
  ['Portsmouth', 50.819, -1.088], ['Brighton', 50.823, -0.137], ['Reading', 51.454, -0.978], ['Oxford', 51.752, -1.258],
  ['Cambridge', 52.205, 0.122], ['Norwich', 52.630, 1.297], ['Ipswich', 52.059, 1.155], ['Peterborough', 52.573, -0.248],
  ['York', 53.960, -1.082], ['Hull', 53.745, -0.336], ['Doncaster', 53.523, -1.128], ['Derby', 52.922, -1.476],
  ['Stoke-on-Trent', 53.003, -2.180], ['Crewe', 53.099, -2.441], ['Preston', 53.763, -2.703], ['Carlisle', 54.893, -2.934],
  ['Lancaster', 54.047, -2.801], ['Coventry', 52.407, -1.512], ['Wolverhampton', 52.587, -2.129], ['Milton Keynes', 52.041, -0.759],
  ['Northampton', 52.240, -0.903], ['Swindon', 51.556, -1.780], ['Bath', 51.381, -2.359], ['Exeter', 50.718, -3.534],
  ['Plymouth', 50.375, -4.143], ['Gloucester', 51.864, -2.244], ['Worcester', 52.193, -2.221], ['Shrewsbury', 52.708, -2.754],
  ['Chester', 53.193, -2.893], ['Aberdeen', 57.150, -2.094], ['Dundee', 56.462, -2.971], ['Inverness', 57.478, -4.224],
  ['Perth', 56.396, -3.437], ['Stirling', 56.117, -3.937], ['Ayr', 55.458, -4.629], ['Middlesbrough', 54.574, -1.235],
  ['Darlington', 54.524, -1.553], ['Sunderland', 54.906, -1.381], ['Bradford', 53.795, -1.759], ['Huddersfield', 53.646, -1.780],
  ['Lincoln', 53.230, -0.540], ['Colchester', 51.896, 0.892], ['Chelmsford', 51.736, 0.469], ['Canterbury', 51.280, 1.079],
  ['Ashford', 51.146, 0.875], ['Dover', 51.126, 1.313], ['Guildford', 51.236, -0.570], ['Basingstoke', 51.267, -1.087],
  ['Bournemouth', 50.720, -1.880], ['Salisbury', 51.069, -1.795], ['Taunton', 51.015, -3.106], ['Truro', 50.263, -5.051],
  ['Carmarthen', 51.857, -4.312], ['Aberystwyth', 52.415, -4.082], ['Bangor', 53.227, -4.129], ['Holyhead', 53.309, -4.633],
  ['Blackpool', 53.817, -3.036], ['Bolton', 53.578, -2.429], ['Wigan', 53.545, -2.632], ['Warrington', 53.390, -2.597],
  ['Luton', 51.879, -0.420], ['Watford', 51.656, -0.396], ['Stevenage', 51.902, -0.202], ['Bedford', 52.136, -0.467],
  ['Kettering', 52.398, -0.726], ['Grantham', 52.912, -0.642], ['Newark', 53.076, -0.809], ['Scarborough', 54.283, -0.400],
  ['Fort William', 56.820, -5.105], ['Oban', 56.415, -5.472], ['Kyle of Lochalsh', 57.280, -5.714], ['Thurso', 58.593, -3.522],
];
function nearestCity(lat, lon, withinKm = 45) {
  const km = (c) => Math.hypot(c[1] - lat, (c[2] - lon) * Math.cos(lat * Math.PI / 180)) * 111.2;
  const best = CITIES.map((c) => [km(c), c]).sort((a, b) => a[0] - b[0])[0];
  return best && best[0] <= withinKm ? best[1] : null;
}

const clock = (date) => new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' }).format(date);
const day = (date) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', timeZone: 'Europe/London' }).format(date);

const END = { title: 'Every train in Britain. Live, 24/7.', sub: 'Late trains, rare workings, planes and more.' };

// The latest passenger train whose delay National Rail explains.
//   trains:    [{ name, operator, origin, destination, next_location, delay_minutes, lat, lon }]
//   incidents: [{ operator, summary, description, planned }]
//   find(name, near): [lat, lon] of a station called name, or null (may be async)
async function lateStory(trains, incidents, find, now = new Date()) {
  const late = trains.filter((t) => passenger(t.name) && !ESTIMATED.test(t.operator || '') && Number(t.delay_minutes) >= 20 && Number(t.delay_minutes) <= 240)
    .sort((a, b) => b.delay_minutes - a.delay_minutes);
  for (const train of late) {
    const words = routeWords(train);
    const notice = incidents.find((i) => !i.planned && i.operators.includes(train.operator)
      && words.some((w) => `${i.summary} ${plain(i.description)}`.toLowerCase().includes(w)));
    if (!notice) continue;
    const why = cause(notice.description, notice.summary);
    const where = faultPlace(notice.description);
    const spot = where ? await find(where, [train.lat, train.lon]) : null;
    const next = nice(train.next_location);
    const nextAt = next ? await find(next, [train.lat, train.lon]) : null;
    const places = [];
    if (nextAt && next !== where) places.push([next, ...nextAt]);
    if (spot) places.push([where, ...spot]);
    const mins = Math.round(train.delay_minutes);
    const bus = buses(notice.description);
    return {
      name: `late-train-${train.name}`,
      kinds: 't',
      hook: { tag: `RIGHT NOW · ${clock(now)}`, title: `This train is **${mins} minutes** late.`, sub: "Here's what's holding it up." },
      ask: { title: `This train is **${mins} minutes** late. Guess why.`, sub: '', reveal: 1 },
      focus: { lat: train.lat, lon: train.lon, zoom: 12.2, label: `${train.name} · +${mins}`, tone: 'red', icon: 'train', match: train.name },
      cards: [
        { chip: train.operator, big: train.name, badge: `+${mins} min`, title: `${nice(train.origin)} → ${nice(train.destination)}`,
          body: next ? `Next: ${next}.` : '' },
        { kicker: 'Why is it late?', title: sentence(why), body: sentence(String(notice.summary || '').replace(/ expected until.*$/i, '')),
          extra: bus ? { tag: 'BUS', text: bus.startsWith('Replacement') ? bus : `Replacement buses: ${bus}` } : null,
          source: `Source: National Rail incident notice, ${day(now)}` },
      ],
      mark: spot ? { lat: spot[0], lon: spot[1], label: `⚠ ${where}`, tone: 'amber' } : null,
      places,
      end: END,
    };
  }
  return null;
}

// A notable aircraft from the TV's "planes" scene.
// vertical: -1 coming down, 0 level, 1 climbing (from the live position), when known.
function planeStory(scene, now = new Date(), vertical = null) {
  const stat = (label) => ((scene.stats || []).find((s) => s.label === label) || {}).value || '';
  const type = ((scene.list || [])[0] || {}).main || 'aircraft';
  const about = ((scene.list || [])[1] || {}).main || '';
  const altitude = Number(String(stat('altitude')).replace(/[^\d]/g, '')) || 0;
  const speed = Number(String(stat('speed')).replace(/[^\d]/g, '')) || 0;
  const callsign = realCallsign(stat('callsign'));
  const military = /^military/i.test(scene.why || '');
  const near = (scene.anchor && scene.anchor.place) || '';
  const rotor = /osprey|chinook|puma|merlin|wildcat|apache|helicopter|EC1[345]5|AW1\d\d|H1[345]5/i.test(type);
  const what = military ? (rotor ? 'military aircraft' : 'military plane') : rotor ? 'helicopter' : 'plane';
  const landing = altitude && altitude < 3000 && speed && speed < 220 && vertical !== 1;
  const known = military ? MILITARY.find(([re]) => re.test(type)) : null;
  const home = known && kmBetween([scene.lat, scene.lon], [known[3], known[4]]) < 40 && altitude < 8000 ? known : null;
  return {
    name: `plane-${(callsign || type).toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    kinds: 'a',
    hook: { tag: `IN THE SKY · ${clock(now)}`, title: `What's this **${what}** doing ${near ? `near ${near}` : 'over Britain'}?`, sub: type },
    ask: { title: `What's this **${what}** doing ${near ? `near ${near}` : 'over Britain'}? Guess.`, sub: type, reveal: 1 },
    focus: { lat: scene.lat, lon: scene.lon, zoom: 11.4, label: callsign || type.replace(/^Bell Boeing |^Boeing |^Airbus /, ''), tone: military ? 'purple' : 'blue', icon: 'plane', match: stat('callsign') },
    cards: [
      { chip: military ? (callsign ? 'MILITARY' : 'MILITARY · CALLSIGN HIDDEN') : 'AIRCRAFT', big: callsign || type.replace(/^Bell Boeing |^Boeing |^Airbus /, ''), badge: stat('altitude'), title: type, body: scene.place ? sentence(scene.place) : '',
        stats: (scene.stats || []).filter((s) => s.label !== 'callsign').slice(0, 2) },
      { kicker: 'What is it?', title: sentence(about || type),
        body: [known ? known[1] : '',
          home ? `Right now it's ${stat('altitude')} up, close to its home base, ${home[2]}.`
            : landing ? `Only ${stat('altitude')} up at ${stat('speed')}: it's coming in to land.` : altitude > 30000 ? `Cruising at ${stat('altitude')}.` : ''].filter(Boolean).join(' '),
        source: 'Source: live aircraft positions (ADS-B)' },
    ],
    mark: home ? { lat: home[3], lon: home[4], label: home[2], tone: 'amber' } : null,
    places: [],
    end: { title: 'Every plane over Britain. Live, 24/7.', sub: 'Military, rescue, rare aircraft and every train.' },
  };
}

// A big or rare airliner: the A380, a 747, a giant freighter.
function airlinerStory(scene, now = new Date(), vertical = null) {
  const stat = (label) => ((scene.stats || []).find((s) => s.label === label) || {}).value || '';
  const type = ((scene.list || [])[0] || {}).main || String(scene.why || '').replace(/^.*?:\s*/, '').replace(/\s+\d+ km .*$| over .*$/, '');
  const known = AIRLINERS.find(([re]) => re.test(type));
  if (!known) return null;
  const callsign = realCallsign(stat('callsign'));
  const airline = AIRLINES[callsign.slice(0, 3)] || '';
  const altitude = Number(String(stat('altitude')).replace(/[^\d]/g, '')) || 0;
  const speed = Number(String(stat('speed')).replace(/[^\d]/g, '')) || 0;
  const low = altitude && altitude < 8000 && speed < 260;
  const airport = low ? AIRPORTS.map(([n, la, lo]) => [n, la, lo, kmBetween([scene.lat, scene.lon], [la, lo])]).sort((a, b) => a[3] - b[3]).find((a) => a[3] < 45) : null;
  const down = vertical === -1 || (vertical === null && altitude < 5000);
  const near = (scene.anchor && scene.anchor.place) || 'Britain';
  const doing = airport && down ? `is coming in to land at ${airport[0]}` : airport && vertical === 1 ? `just took off from ${airport[0]}` : `is flying over ${near}`;
  return {
    rank: AIRLINERS.indexOf(known),
    name: `airliner-${(callsign || type).toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    kinds: 'a',
    hook: { tag: `LOOK UP · ${clock(now)}`, title: `${known[1].charAt(0).toUpperCase()}${known[1].slice(1)} ${doing}.`, sub: airline ? `${airline} · ${type}` : type },
    ask: { title: `Guess **what${doing.startsWith('is ') ? `'s** ${doing.slice(3)}` : `** ${doing}`} right now.`, sub: '', reveal: 0 },
    focus: { lat: scene.lat, lon: scene.lon, zoom: 11, label: callsign || type, tone: 'blue', icon: 'plane', match: stat('callsign') },
    cards: [
      { chip: airline || 'AIRLINER', big: callsign || type, badge: stat('altitude'), title: type, body: scene.place ? sentence(scene.place) : '',
        stats: (scene.stats || []).filter((s) => s.label !== 'callsign').slice(0, 2) },
      { kicker: 'What is it?', ...split(known[2]), source: 'Source: live aircraft positions (ADS-B)' },
    ],
    mark: airport ? { lat: airport[1], lon: airport[2], label: airport[0], tone: 'amber' } : null,
    places: [],
    end: { title: 'Every plane over Britain. Live, 24/7.', sub: 'Giants, military jets, rescue helicopters and every train.' },
  };
}

// A test train or a special: the TV's "rare" and "special" scenes for one train.
function trainStory(scene, now = new Date()) {
  const headcode = ((scene.stats || []).find((s) => s.label === 'headcode') || {}).value || '';
  const running = (scene.stats || []).find((s) => s.label === 'running') || {};
  const test = scene.kind === 'rare';
  const route = String(scene.why || '').replace(/^.*?:\s*/, '').replace(/^\d[A-Z]\d{2}\s+/, '');
  const [from, to] = route.split(/\s+to\s+/).map(nice);
  const operator = test ? ((scene.list || [])[0] || {}).sub : String(scene.list_title || '').split('·')[1];
  // A 1Z run by a parcels operator is an express freight, not a railtour: no "special" story.
  if (!test && /varamis|royal mail|parcel|logistics/i.test(`${operator} ${scene.list_title} ${JSON.stringify(scene.list || [])}`)) return null;
  return {
    name: `${test ? 'test' : 'special'}-train-${headcode}`,
    kinds: 't',
    hook: test ? { tag: `ON THE RAILS · ${clock(now)}`, title: `This **test train** is checking the track ${partOfDay(now)}.`, sub: 'Not one you can catch.' }
      : { tag: `ON THE RAILS · ${clock(now)}`, title: `A **special train** is running ${partOfDay(now)}.`, sub: "It's not in the timetable." },
    ask: test ? { title: `A **train you can't catch** is out ${partOfDay(now)}. Guess what it's for.`, sub: '', reveal: 1 }
      : { title: `A train that's **not in the timetable** is running ${partOfDay(now)}. Guess why.`, sub: '', reveal: 1 },
    // A position from the signalling (td:) is the signal section, not the exact
    // spot: from further out it still sits on the line.
    focus: { lat: scene.lat, lon: scene.lon, zoom: String(scene.key).includes(':td:') ? 10.2 : 12, label: headcode, tone: 'gold', icon: 'train', match: headcode },
    cards: [
      { chip: (operator || '').trim() && !/^rail operator$/i.test(operator.trim()) ? operator.trim() : (test ? 'TEST TRAIN' : 'SPECIAL'), big: headcode, badge: running.value || '', title: from && to ? `${from} → ${to}` : route,
        body: test ? 'Not in any passenger timetable.' : '' },
      { kicker: test ? 'What is it?' : 'Why the odd headcode?', ...split(scene.fact || ((scene.list || [])[0] || {}).main || ''),
        source: 'Source: Network Rail live train movements' },
    ],
    places: [],
    end: END,
  };
}

// Train against car from the TV's "race" scene.
function raceStory(scene, now = new Date()) {
  const from = scene.place, to = scene.anchor && scene.anchor.place;
  const [train, car, winner] = scene.stats || [];
  const line = ((scene.lines || [])[0] || {}).points || [];
  const mid = line.length ? line[Math.floor(line.length / 2)] : [scene.lat, scene.lon];
  return {
    name: `race-${String(from).toLowerCase()}-${String(to).toLowerCase()}`.replace(/[^a-z0-9-]+/g, '-'),
    kinds: 't',
    hook: { tag: `LEAVE NOW · ${clock(now)}`, title: `${from} to ${to}: **train or car?**`, sub: `We raced them on ${partOfDay(now) === 'tonight' ? "tonight's" : 'today\'s'} real times.` },
    ask: { title: `${from} to ${to}: **train or car?** Make your guess.`, sub: `On ${partOfDay(now) === 'tonight' ? "tonight's" : 'today\'s'} real times.`, reveal: 1 },
    focus: { lat: mid[0], lon: mid[1], zoom: 7.6, label: '', tone: 'red', icon: 'none' },
    line,
    cards: [
      { kicker: 'The race', title: `${from} → ${to}`, stats: [train, car].filter(Boolean).map((s) => ({ value: s.value, label: s.label })) },
      { kicker: 'The winner', title: sentence(winner ? winner.value : scene.why), body: ((scene.list || [])[0] || {}).main || '',
        source: 'Source: live train times and typical road speeds' },
    ],
    places: [[from, scene.lat, scene.lon], ...(scene.anchor ? [[to, scene.anchor.lat, scene.anchor.lon]] : [])],
    end: END,
  };
}

// ---- Stories about many things at once: a queue of planes, a city's buses, the rain, a fact.

const EVERYTHING = { title: 'Britain moving. Live, 24/7.', sub: 'Every train, plane and bus, as it happens.' };
const statOf = (scene, label) => ((scene.stats || []).find((s) => s.label === label) || {}).value || '';
const rows = (scene, n = 4) => (scene.list || []).slice(0, n).map((r) => ({ main: String(r.main || '').replace(/\s{2,}/g, ' · '), sub: r.sub || '', value: r.value || '' }));
const count = (text) => Number(String(text || '').replace(/[^\d]/g, '')) || 0;

// The TV's "landings" scene: a line of aircraft on final approach to one airport.
function landingsStory(scene, now = new Date()) {
  const n = scene.count || count(statOf(scene, 'on the way in'));
  if (n < 5) return null;
  const runway = statOf(scene, 'runway in use');
  return {
    name: `landings-${String(scene.place).toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    kinds: 'a',
    near: false,
    hook: { tag: `LOOK UP · ${clock(now)}`, title: `**${n} planes** are lining up to land at ${scene.place}.`, sub: 'One after another, right now.' },
    ask: { title: `Guess how many **planes** are lining up to land at ${scene.place}.`, sub: 'Right now.', reveal: 0 },
    focus: { lat: scene.lat, lon: scene.lon, zoom: 11.2, label: scene.place, tone: 'blue', icon: 'ring' },
    // Callsigns in the queue: placed from the same positions the video draws (queueLine), never from the scene's older ones.
    queue: (scene.marks || []).filter((m) => m.tone === 'air').map((m) => String(m.label || '').split(' · ')[0].trim()).filter(Boolean),
    mark: null,
    cards: [
      { chip: `${scene.place} arrivals`, big: String(n), badge: 'on the way in', title: runway ? `Landing on runway ${runway}` : `Coming in to ${scene.place}`,
        stats: (scene.stats || []).filter((s) => s.label === 'next touchdown').map((s) => ({ value: s.value, label: s.label })) },
      { kicker: scene.list_title || 'Next to land', list: rows(scene, 5), source: 'Times to touchdown are estimates from live aircraft positions (ADS-B)' },
    ],
    places: [],
    end: { title: 'Every plane over Britain. Live, 24/7.', sub: 'Giants, military jets, rescue helicopters and every train.' },
  };
}

// The queue as the video will draw it: a line from the runway out through each
// queued plane, nearest first, and the ring on the one at the back.
//   rows: live aircraft rows ['a', lat, lon, heading, flag, callsign, ...]
function queueLine(story, rows) {
  const want = new Set(story.queue || []);
  const home = [story.focus.lat, story.focus.lon];
  const planes = rows.filter((r) => r[0] === 'a' && want.has(String(r[5] || '').trim()))
    .map((r) => [r[1], r[2], kmBetween(home, [r[1], r[2]]), String(r[5]).trim()]).filter((p) => p[2] < 80).sort((a, b) => a[2] - b[2]);
  if (planes.length < 2) return { line: null, mark: null, found: planes.map((p) => p[3]) };
  const back = planes[planes.length - 1];
  return {
    line: [home, ...planes.map((p) => [p[0], p[1]])],
    mark: back[2] > 5 ? { lat: back[0], lon: back[1], label: 'Back of the queue', tone: 'amber' } : null,
    found: planes.map((p) => p[3]),
  };
}

// The queue placed, and every number in the video made to agree with it: the
// hook, the big number and the list all count the planes on the line, no more.
// Null when too few of them are still there to be a queue.
function placeQueue(story, rows) {
  const { line, mark, found } = queueLine(story, rows);
  if (!line || found.length < 3) return null;
  const n = found.length;
  const list = (story.cards[1].list || []).filter((r) => found.includes(r.main.split(' · ')[0].trim()));
  return {
    ...story,
    line,
    mark,
    hook: { ...story.hook, title: story.hook.title.replace(/^\*\*\d+ planes\*\*/, `**${n} planes**`) },
    cards: [{ ...story.cards[0], big: String(n) }, { ...story.cards[1], list }],
  };
}

// The TV's "buses" scene: every bus in one city.
function busesStory(scene, now = new Date()) {
  const n = scene.count || count(statOf(scene, 'buses'));
  if (n < 50) return null;
  // The bus feed (England's Bus Open Data Service) has no Scotland or Wales.
  const national = /great britain|^uk$/i.test(scene.place || '');
  const where = national ? 'England' : scene.place;
  return {
    name: `buses-${String(where).toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    kinds: 'b',
    near: false,
    hook: { tag: `ON THE ROAD · ${clock(now)}`, title: `**${n.toLocaleString('en-GB')} buses** are on the road ${national ? 'across' : 'in'} ${where} ${partOfDay(now)}.`, sub: 'Every dot is a real bus, live.' },
    ask: { title: `Guess how many **buses** are on the road ${national ? 'across' : 'in'} ${where} ${partOfDay(now)}.`, sub: 'Every dot is a real bus, live.', reveal: 0 },
    focus: { lat: scene.lat, lon: scene.lon, zoom: Math.min(12, scene.zoom || 11.4), label: '', tone: 'gold', icon: 'none' },
    cards: [
      { chip: `Buses · ${where}`, big: n.toLocaleString('en-GB'), badge: 'buses', title: `${statOf(scene, 'routes running') || 'Many'} routes running`,
        stats: (scene.stats || []).filter((s) => !/buses|routes/.test(s.label)).map((s) => ({ value: s.value, label: s.label })) },
      { kicker: scene.list_title || 'Busiest routes', list: rows(scene), source: 'Source: live bus locations (Bus Open Data Service)' },
    ],
    places: [],
    end: EVERYTHING,
  };
}

// The TV's "rain" scene for one city: heavy rain, and the trains running late in it.
function rainStory(scene, now = new Date()) {
  if (scene.key === 'national:rain' || !scene.place) return null;
  const rate = Number(statOf(scene, 'mm/h at its heaviest')) || 0;
  const late = count(statOf(scene, 'trains late'));
  if (rate < 4 || late < 3) return null;
  const onTime = (scene.stats || []).find((s) => /on time/.test(s.label));
  return {
    name: `rain-${String(scene.place).toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    kinds: 't',
    near: false,
    rain: true,
    hook: { tag: `WEATHER · ${clock(now)}`, title: `Heavy rain over ${scene.place} is making **${late} trains late**.`, sub: `Up to ${rate} mm an hour, ${partOfDay(now)}.` },
    ask: { title: `Heavy rain over ${scene.place}. Guess how many **trains** it's making late.`, sub: '', reveal: 0 },
    focus: { lat: scene.lat, lon: scene.lon, zoom: 10.6, label: scene.place, tone: 'blue', icon: 'ring' },
    cards: [
      { chip: `Weather · ${scene.place}`, big: `${rate} mm/h`, badge: 'heavy rain', title: `${late} trains running late nearby`,
        stats: onTime ? [{ value: onTime.value, label: onTime.label }] : [] },
      { kicker: scene.list_title || 'Late trains in the rain', list: rows(scene), source: 'Source: live rain radar and Network Rail train running' },
    ],
    places: [],
    end: EVERYTHING,
  };
}

// A story told as a question: the hook asks, a bar counts down, and the card
// that answers it (ask.reveal) lands when the bar is full. A story with no
// question (a fact) stays a statement.
function asked(story) {
  if (!story || !story.ask) return story;
  return { ...story, hook: { ...story.hook, title: story.ask.title, sub: story.ask.sub }, reveal: story.ask.reveal };
}

// The TV's "fact" scenes: a station or place with something odd about it.
function factStory(scene, now = new Date()) {
  const where = scene.station || (scene.place !== 'Great Britain' ? scene.place : '');
  if (!where) return null;
  const text = String(scene.why || '');
  const [head, ...tail] = text.split(/:\s+/);
  const short = tail.length && head.length < 70;
  const hook = short ? head.replace(where, `**${where}**`) : `Did you know about **${where}**?`;
  const stat = (scene.stats || [])[0];
  const body = short ? sentence(tail.join(': ')) : '';
  const parts = split(text);
  return {
    name: `fact-${String(scene.key).replace(/^fact:/, '').replace(/[^a-z0-9]+/gi, '-')}`,
    kinds: String(scene.layers || 't').includes('a') ? 'ta' : 't',
    near: false,
    hook: { tag: 'DID YOU KNOW?', title: `${hook.replace(/\.$/, '')}${/[?]$/.test(hook) ? '' : '.'}`, sub: '' },
    focus: { lat: scene.lat, lon: scene.lon, zoom: Math.min(13, scene.zoom || 12), label: where, tone: 'amber', icon: 'ring' },
    cards: [
      stat ? { chip: 'Did you know?', big: stat.value, badge: '', title: where, body: body || sentence(text) }
        : { chip: 'Did you know?', title: parts.title, body: parts.body },
      (scene.list || []).length ? { kicker: scene.list_title || 'Right now', list: rows(scene), source: scene.source ? `Source: ${scene.source}` : '' }
        : { kicker: 'Live, right now', title: 'Watch every train pass, live.', body: '', source: scene.source ? `Source: ${scene.source}` : '' },
    ],
    places: [],
    end: END,
  };
}

module.exports = { asked, placeQueue, queueLine, landingsStory, busesStory, rainStory, factStory, partOfDay, nearestCity, lateStory, planeStory, airlinerStory, trainStory, raceStory, nice, cause, faultPlace, buses, passenger, plain };
