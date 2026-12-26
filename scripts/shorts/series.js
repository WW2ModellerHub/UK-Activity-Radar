// The story Shorts as a numbered series, "Britain right now": each story gets
// the next number (both cuts of it share one, so post just one of them), its
// title, description and tags are written beside the video as a .txt, and a
// line goes in shorts-output/made.ndjson for the weekly score sheet (scores.js).
//
// Once the channel is in the YouTube Partner Programme, put them in a Shorts
// series in Studio as well: the numbers carry on as they are.
const fs = require('node:fs');
const path = require('node:path');
const { post, asText, AIRCRAFT } = require('./post.js');

const SERIES = 'Britain right now';
const SITE = 'activityradar.uk';

// The next number in the series, kept in OUT/series.json.
function nextEpisode(out, name = 'right-now') {
  const file = path.join(out, 'series.json');
  let book = {};
  try { book = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (_) { /* the first one */ }
  book[name] = (Number(book[name]) || 0) + 1;
  fs.mkdirSync(out, { recursive: true });
  fs.writeFileSync(file, `${JSON.stringify(book, null, 2)}\n`);
  return book[name];
}

const plain = (text) => String(text || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();

// What a film is about, for its tags: from the kinds it shows, or else (the
// time-lapses) from its own words.
const KINDS = { t: 'trains', a: 'planes', b: 'buses' };
function subjectsOf(story) {
  const out = [...new Set(String(story.kinds || ''))].map((k) => KINDS[k]).filter(Boolean);
  if (!out.length) {
    const words = plain([story.name, story.hook && story.hook.title, story.hud && story.hud.kicker, story.hud && story.hud.title, story.end && story.end.title].join(' '));
    for (const [word, subject] of [[/\bplanes?\b|\bflights?\b|approach-|landings/i, 'planes'], [/\btrains?\b|journey-|timetable-/i, 'trains'], [/\bbus(es)?\b/i, 'buses']]) if (word.test(words)) out.push(subject);
  }
  if (!out.length) out.push('trains');
  return story.rain || /^rain-/.test(story.name || '') ? [...out, 'weather'] : out;
}

// Whose data and map it is. An airport hour built from its real routes shows no live planes.
const DATA = { planes: `Aircraft: ${AIRCRAFT}`, trains: 'Trains: Network Rail', buses: 'Buses: Bus Open Data Service', weather: 'Rain: EUMETNET (CC BY 4.0)' };
const built = (story) => /^built from/i.test(plain(story.hud && story.hud.kicker));
function credits(story, subjects) {
  const said = (story.cards || []).map((c) => plain(c && c.source).replace(/^Source: /, '')).filter(Boolean).slice(-1);
  return [...said.map((x) => `Source: ${x}`), ...(built(story) ? [] : subjects.map((s) => DATA[s])), 'Map: © Mapbox © OpenStreetMap'].join('. ');
}

// What they will learn: the cards of a story, or the closing figures of a time-lapse.
function lessons(story) {
  const stop = (x) => (/[.!?:]$/.test(x) ? x : `${x}.`);
  const card = (c) => {
    const rows = (c.list || []).map((r) => plain(r.main || r.title)).filter(Boolean).slice(0, 3);
    if (rows.length) return `${plain(c.kicker) || 'Right now'}: ${rows.join(', ')}`;
    return [c.title, c.body].map(plain).filter(Boolean).map(stop).join(' ');
  };
  if ((story.cards || []).length) return story.cards.filter(Boolean).map(card).filter(Boolean);
  if (!story.end) return [];
  const all = `${plain(story.end.title)} ${plain(story.end.sub)}`.trim(), tag = plain(story.hook && story.hook.tag).split(' · ').pop().toLowerCase();
  const said = all.split(/\.\s+|;\s+/).map((x) => x.replace(/\.$/, '')).map((x) => x.charAt(0).toUpperCase() + x.slice(1)).filter(Boolean).slice(0, 2);
  return said.length < 2 && / in \d+ seconds$/.test(tag) ? [...said, `${tag.charAt(0).toUpperCase()}${tag.slice(1)}`] : said;
}

function seeing(story, subjects) {
  const hud = story.hud && { title: plain(story.hud.title).replace(' · ', ', '), kicker: plain(story.hud.kicker) };
  if (hud && hud.title) return `You're watching ${hud.title}, sped up${hud.kicker ? ` (${hud.kicker.charAt(0).toLowerCase()}${hud.kicker.slice(1)})` : ''}`;
  return `You're watching live ${subjects.filter((s) => s !== 'weather').join(' and ')} on our map of Britain${subjects.includes('weather') ? ', with the rain' : ''}`;
}

// The words to post a Short with, in the layout every video uses (post.js):
// { title, description, tags }.
//   story:   a story from stories.js, as filmed (its hook may be a question)
//   episode: its number in the series, or null
function metadata(story, episode = null) {
  const suffix = episode ? ` | ${SERIES}, part ${episode}` : '';
  let head = plain(story.hook && story.hook.title);
  if (head.length + suffix.length > 100) head = `${head.slice(0, 100 - suffix.length - 1).replace(/\s+\S*$/, '')}…`;
  const subjects = subjectsOf(story), at = String(story.name || '').match(/^(?:approach|landings|buses|rain)-([a-z]+)/);
  const place = at && at[1] !== 'britain' ? at[1] : '';
  const kind = subjects.includes('planes') ? 'airport' : subjects.includes('buses') ? 'buses' : 'trains';
  return post({
    title: `${head}${suffix}`, hook: story.hook && story.hook.title, seeing: seeing(story, subjects), learn: lessons(story), subjects,
    topics: place ? [`#${place.charAt(0).toUpperCase()}${place.slice(1)}`] : [],
    tags: [...(place ? [place, `${place} ${kind}`] : subjects.includes('buses') ? ['london buses'] : []), ...(episode ? [SERIES] : [])], data: credits(story, subjects),
  });
}

// The .txt beside a video, and a line in made.ndjson.
function record(out, file, story, { episode = null, hook = 'tell', kind = null } = {}) {
  const meta = metadata(story, episode);
  fs.writeFileSync(file.replace(/\.mp4$/, '.txt'), asText(meta));
  const line = {
    file: path.basename(file), name: story.name || null, made_at: new Date().toISOString(), series: episode ? SERIES : null, episode,
    kind: kind || String(story.name || '').replace(/-.*$/, '') || null, cut: story.cut || null, hook, title: meta.title,
  };
  fs.appendFileSync(path.join(out, 'made.ndjson'), `${JSON.stringify(line)}\n`);
  return { ...meta, line };
}

module.exports = { nextEpisode, metadata, record, SERIES };
