// @ts-check
const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { post, tagLength, TAGS, LIMIT, FULL, LIVE, SATELLITES } = require('../scripts/shorts/post');
const series = require('../scripts/shorts/series');
const ghost = require('../scripts/shorts/ghost');
const countries = require('../scripts/shorts/countries');

const gatwick = { name: 'approach-gatwick-7', hook: { tag: '1 HOUR IN 30 SECONDS', title: 'A plane lands at **Gatwick** every 2.3 minutes' }, hud: { kicker: "Built from Gatwick's real routes", title: 'Gatwick · 16:00–17:00' }, end: { title: '26 landings', sub: 'and 24 take-offs, in one busy hour at Gatwick.' } };
const leeds = { name: 'buses-leeds', hook: { tag: '07:30 TO 08:30 IN 30 SECONDS', title: '**1,204 buses** through Leeds in 1 hour, like ants' }, hud: { kicker: 'Booked bus timetable, BODS', title: 'Fri 18 Dec · 07:30–08:30' }, end: { title: '1,204 buses', sub: 'booked through Leeds, 07:30 to 08:30. Up to 412 at once; route 1 ran most, 14 times.' } };
const rain = { name: 'rain-leeds', kinds: 't', rain: true, hook: { title: 'Heavy rain over Leeds is making **14 trains late**.' }, cards: [{ title: '14 trains running late nearby' }, { kicker: 'Late trains in the rain', list: [{ main: '1A01 · York' }, { main: '2B02 · Selby' }], source: 'Source: live rain radar and Network Rail train running' }] };
const jumps = { started: Date.parse('2026-12-16T06:45:00Z'), places: Array(31).fill({}), minutes: 110, mph: 1380 };
const prices = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'scripts', 'shorts', 'countries-prices.json'), 'utf8'));
const films = { gatwick: series.metadata(gatwick), leeds: series.metadata(leeds), rain: series.metadata(rain, 4), ghost: ghost.words(jumps), countries: countries.words(prices, 'quick') };

test('every film is posted in the one layout: hook, what it is, the live link, what they learn, and the live stream last', () => {
  for (const [name, meta] of Object.entries(films)) {
    const blocks = meta.description.split('\n\n');
    expect(blocks[0].split('\n'), name).toHaveLength(2);                                    // the hook, then what they are looking at
    expect(blocks[1], name).toBe(`🔴 Every train, plane and bus live, 24/7: ${LIVE}`);
    expect(blocks[2], name).toMatch(/^• /);
    expect(blocks[2].split('\n').length, name).toBeGreaterThanOrEqual(2);
    expect(blocks[2].split('\n').length, name).toBeLessThanOrEqual(3);
    expect(blocks[blocks.length - 2], name).toMatch(/live: https:\/\/\S+$/);                 // it ends on the live stream
    expect(blocks[blocks.length - 1], name).toMatch(/^#Shorts #\w+ #\w+$/);                  // three hashtags, the subject in them
    expect(blocks[3], name).toContain('Map: ');                                             // whose map it is stays
    expect(meta.title.length, name).toBeLessThanOrEqual(100);
    expect(JSON.stringify(meta), name).not.toMatch(/simulat|railcam|\*\*|undefined|NaN/i);
  }
  expect(films.leeds.description).toContain('#Shorts #Leeds #Buses');
  expect(films.rain.description).toContain('• Late trains in the rain: 1A01 · York, 2B02 · Selby');
  // An airport hour built from its routes says so, and credits no live planes.
  expect(films.gatwick.description).toContain("built from Gatwick's real routes");
  expect(films.gatwick.description).not.toContain('ADSB');
  expect(films.ghost.description).toContain('ADSB.lol (ODbL)');
});

test('the tag field is filled, never past YouTube\'s 500 characters, with only what the film is about', () => {
  // Counted as YouTube does: commas between, quotation marks round a tag with a space.
  expect(tagLength(['uk', 'plane spotting'])).toBe('uk,"plane spotting"'.length);
  for (const [name, meta] of [...Object.entries(films), ...Object.keys(TAGS).map((s) => [s, post({ hook: 'One', subjects: [s] })])]) {
    expect(tagLength(meta.tags), name).toBeLessThanOrEqual(LIMIT);
    expect(tagLength(meta.tags), name).toBeGreaterThanOrEqual(FULL);
    expect(new Set(meta.tags).size, name).toBe(meta.tags.length);
    expect(meta.tags, name).toContain('activity radar uk');
  }
  expect(films.gatwick.tags.slice(0, 4)).toEqual(['gatwick', 'gatwick airport', 'plane spotting', 'live plane spotting']);
  // Most plane searches come from outside Britain: no country on those tags but our own name.
  expect(TAGS.planes.filter((t) => /\buk\b|brit/.test(t))).toEqual([]);
  expect(films.leeds.tags.join()).not.toMatch(/plane|flight|train|starlink|london/);
  expect(post({ hook: 'How many Starlinks', subjects: ['space'] }).tags.join()).not.toMatch(/plane|train|\bbus/);
});

test('a film made somewhere else gets the same words from a file', () => {
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'post-')), 'words.json');
  fs.writeFileSync(file, JSON.stringify({ title: 'How many Starlinks are over the UK right now? 🛰️', hook: 'About 15 Starlinks are over the UK at any moment', seeing: "You're watching real orbits, sped up", learn: ['One.', 'Two', 'Three', 'Four'],
    subjects: ['space'], topics: ['Starlink'], data: 'Orbits: CelesTrak', pinned: 'Seen one?' }));
  const text = execFileSync('node', [path.join(__dirname, '..', 'scripts', 'shorts', 'post.js'), file], { encoding: 'utf8' });
  expect(text).toContain(`• One\n• Two\n• Three\n\nOrbits: CelesTrak.\n\nSee what's over your head right now, live: ${SATELLITES}\n\n#Shorts #Starlink #Space\n`);
  expect(text).toMatch(/PINNED COMMENT\nSeen one\?\n$/);
  expect(() => post({ hook: 'x', subjects: ['cats'] })).toThrow(/subjects must be/);
  expect(() => post({ subjects: ['trains'] })).toThrow(/hook/);
});
