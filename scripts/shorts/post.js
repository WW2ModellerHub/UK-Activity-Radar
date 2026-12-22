#!/usr/bin/env node
// The words every video is posted with, in one layout, so none is written by
// hand: the description, three hashtags and a full tag field.
//
//   {the hook: one sentence, with the number}
//   {what you are looking at: one sentence}
//
//   🔴 Every train, plane and bus live, 24/7: https://activityradar.uk/live
//
//   • {two or three things they will learn}
//
//   {whose data it is}
//
//   {one line that sends them to the live stream}
//
//   #Shorts #Topic #Topic
//
// For a film made somewhere else:
//   node scripts/shorts/post.js words.json      (the fields of post(), below)
const LIVE = 'https://activityradar.uk/live';
const SATELLITES = 'https://www.youtube.com/watch?v=RkjXywMgpbk';
// Whose aircraft positions they are, as the live map credits them.
const AIRCRAFT = 'FlyItalyADSB (CC BY-SA 4.0), ADSB.lol (ODbL)';
const LIMIT = 500, FULL = 400;

// Each subject's tags, the most searched first (vidIQ, December 2026: "plane
// spotting" 446,000 searches a month, "live plane spotting" 163,000, "flight
// tracker" 35,000; most of them outside Britain, so no "uk" on the plane ones.
// Rail phrases have next to no searches: they say what the video is about).
// A video gets only its own subjects' tags: YouTube treats tags that have
// nothing to do with the video as misleading.
const TAGS = {
  planes: ['plane spotting', 'live plane spotting', 'plane spotting live', 'flight tracker', 'flight tracker live', 'aviation', 'avgeek', 'plane tracker', 'flight radar', 'aircraft spotting', 'adsb',
    'air traffic control', 'airport live', 'planes', 'aircraft', 'live flight map', 'flight map', 'airplanes', 'air traffic', 'flight tracking', 'planespotter', 'aviation lovers'],
  trains: ['trains', 'uk trains', 'uk rail', 'train delays uk', 'live train map', 'train travel', 'british railways', 'railway', 'train tracker', 'national rail', 'network rail', 'train map', 'train delays', 'uk railway',
    'british trains', 'train spotting', 'rail network', 'train journey', 'railways', 'uk train map', 'public transport'],
  buses: ['uk buses', 'buses', 'bus map', 'live bus map', 'public transport', 'bus network', 'uk transport', 'city timelapse', 'bus tracker', 'bus routes', 'double decker bus', 'bus spotting', 'transport map',
    'rush hour', 'timelapse', 'british buses', 'city transport', 'moving map', 'bus lovers', 'transport', 'live bus tracker'],
  space: ['satellite tracker', 'starlink', 'satellites', 'iss live', 'space station', 'space', 'spacex', 'starlink satellites', 'live satellite map', 'satellite map', 'international space station', 'astronomy', 'night sky',
    'low earth orbit', 'satellites in space', 'space facts', 'iss tracker', 'starlink map', 'stargazing', 'earth orbit'],
  weather: ['uk weather', 'rain radar', 'weather map', 'live weather map', 'heavy rain', 'weather radar', 'weather uk today', 'uk weather map', 'weather today', 'live rain radar', 'rain map', 'weather uk', 'rain',
    'live weather', 'uk rain radar', 'heavy rain uk', 'rain today', 'live rain map', 'weather tracker', 'british weather', 'raining'],
};
const ANY = ['live map', 'uk transport', 'data visualization', 'map animation', 'animated map', 'uk map', 'live tracking', 'maps'];
const OURS = 'activity radar uk';
const HASHTAGS = { planes: ['#PlaneSpotting', '#Aviation'], trains: ['#UKTrains', '#Railway'], buses: ['#Buses', '#PublicTransport'], space: ['#Space', '#Satellites'], weather: ['#UKWeather', '#Weather'] };
const CTA = {
  planes: `Plane spotting right now? Watch them live: ${LIVE}`,
  trains: `Is yours running late? Watch every train live: ${LIVE}`,
  buses: `Watch them move, live: ${LIVE}`,
  space: `See what's over your head right now, live: ${SATELLITES}`,
  weather: `See where it's raining and what's running late, live: ${LIVE}`,
};

// How many of YouTube's 500 characters a tag list takes: a comma between each
// two, and quotation marks round any with a space in it.
const tagLength = (tags) => tags.reduce((sum, t) => sum + t.length + (/\s/.test(t) ? 2 : 0), 0) + Math.max(0, tags.length - 1);

// The video's own tags first, then its subjects' in turn, as many as fit.
function fillTags(own, subjects) {
  const out = [], want = [OURS, ...own], pools = subjects.map((s) => TAGS[s]);
  for (let i = 0; i < Math.max(0, ...pools.map((p) => p.length)); i += 1) for (const p of pools) if (p[i]) want.push(p[i]);
  for (const raw of [...want, ...ANY]) {
    const tag = String(raw).toLowerCase().replace(/[<>",#]/g, ' ').replace(/\s+/g, ' ').trim();
    if (tag && !out.includes(tag) && tagLength([...out, tag]) <= LIMIT) out.push(tag);
  }
  return [...out.slice(1), out[0]];                     // our own name last, always there
}

const sentence = (text) => { const s = String(text || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim(); return !s || /[.!?…:]$/.test(s) ? s : `${s}.`; };

// post({ title, hook, seeing, learn: [2 or 3 lines], subjects: ['planes', …],
//        topics: ['#Gatwick'], tags: ['gatwick', …], data, cta })
function post({ title, hook, seeing, learn = [], subjects = ['trains'], topics = [], tags = [], data = '', cta = '' }) {
  const known = subjects.filter((s) => TAGS[s]);
  if (!known.length) throw new Error(`subjects must be some of: ${Object.keys(TAGS).join(', ')}`);
  if (!sentence(hook)) throw new Error('a hook is needed: one sentence, with the number');
  // Three hashtags: YouTube shows no more. The video's own first, then one from each subject.
  const pool = [...topics, ...known.map((s) => HASHTAGS[s][0]), ...known.map((s) => HASHTAGS[s][1])].map((h) => (h.startsWith('#') ? h : `#${h}`));
  const hashtags = ['#Shorts', ...pool.filter((h, i) => pool.findIndex((x) => x.toLowerCase() === h.toLowerCase()) === i && !/^#shorts$/i.test(h)).slice(0, 2)];
  const top = [sentence(hook), sentence(seeing)].filter((l, i, all) => l && all.indexOf(l) === i);
  const bullets = learn.map((l) => String(l).replace(/\*\*/g, '').replace(/\s+/g, ' ').trim().replace(/\.$/, '')).filter(Boolean).slice(0, 3).map((l) => `• ${l}`);
  const blocks = [top.join('\n'), `🔴 Every train, plane and bus live, 24/7: ${LIVE}`, bullets.join('\n'), sentence(data), cta || CTA[known[0]], hashtags.join(' ')];
  return { title: String(title || hook).replace(/\*\*/g, '').trim(), description: blocks.filter(Boolean).join('\n\n'), tags: fillTags(tags, known) };
}

const asText = (meta, pinned = '') => `TITLE\n${meta.title}\n\nDESCRIPTION\n${meta.description}\n\nTAGS\n${meta.tags.join(', ')}\n${pinned ? `\nPINNED COMMENT\n${pinned}\n` : ''}`;

if (require.main === module) {
  if (!process.argv[2]) { console.error('usage: node scripts/shorts/post.js words.json'); process.exit(2); }
  const words = JSON.parse(require('node:fs').readFileSync(process.argv[2], 'utf8'));
  process.stdout.write(asText(post(words), words.pinned));
}
module.exports = { post, asText, fillTags, tagLength, TAGS, LIMIT, FULL, LIVE, SATELLITES, AIRCRAFT };
