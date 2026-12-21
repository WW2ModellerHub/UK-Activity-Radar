// The story Shorts as a numbered series, "Britain right now": each story gets
// the next number (both cuts of it share one, so post just one of them), its
// title, description and tags are written beside the video as a .txt, and a
// line goes in shorts-output/made.ndjson for the weekly score sheet (scores.js).
//
// Once the channel is in the YouTube Partner Programme, put them in a Shorts
// series in Studio as well: the numbers carry on as they are.
const fs = require('node:fs');
const path = require('node:path');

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

const TAGS = {
  t: ['trains', 'uk trains', 'british railways', 'train delays', 'live train map', 'network rail', 'national rail'],
  a: ['aviation', 'planes', 'plane spotting', 'flight tracker', 'live flight map', 'uk airspace'],
  b: ['buses', 'uk buses', 'live bus map', 'public transport'],
};
const HASHTAGS = { t: ['#trains', '#railway'], a: ['#aviation', '#planespotting'], b: ['#buses', '#publictransport'] };

// The words to post a Short with: { title, description, tags }.
//   story:   a story from stories.js, as filmed (its hook may be a question)
//   episode: its number in the series, or null
function metadata(story, episode = null) {
  const kinds = [...new Set(String(story.kinds || 't').split(''))].filter((k) => TAGS[k]);
  const suffix = episode ? ` | ${SERIES}, part ${episode}` : '';
  let head = plain(story.hook && story.hook.title);
  if (head.length + suffix.length > 100) head = `${head.slice(0, 100 - suffix.length - 1).replace(/\s+\S*$/, '')}…`;
  const card = (c) => (c ? [c.title, c.body].map(plain).filter(Boolean).map((x) => (/[.!?:]$/.test(x) ? x : `${x}.`)).join(' ') : '');
  const lines = [
    plain(story.hook && story.hook.title),
    ...(story.cards || []).map(card).filter(Boolean),
    '',
    `Every train, plane and bus in Britain, live 24/7: ${SITE}`,
    ...((story.cards || []).map((c) => c && c.source).filter(Boolean).slice(-1)),
    '',
    [...kinds.flatMap((k) => HASHTAGS[k]), '#uk', '#shorts'].join(' '),
  ];
  return {
    title: `${head}${suffix}`,
    description: lines.join('\n').replace(/\n{3,}/g, '\n\n').trim(),
    tags: [...new Set([...kinds.flatMap((k) => TAGS[k]), 'uk', 'britain', 'live map', SERIES.toLowerCase(), 'shorts'])],
  };
}

// The .txt beside a video, and a line in made.ndjson.
//   sidecar: false for films that come with their own words (the time-lapses)
function record(out, file, story, { episode = null, hook = 'tell', kind = null, sidecar = true } = {}) {
  const meta = metadata(story, episode);
  if (sidecar) {
    fs.writeFileSync(file.replace(/\.mp4$/, '.txt'),
      `TITLE\n${meta.title}\n\nDESCRIPTION\n${meta.description}\n\nTAGS\n${meta.tags.join(', ')}\n`);
  }
  const line = {
    file: path.basename(file), name: story.name || null, made_at: new Date().toISOString(), series: episode ? SERIES : null, episode,
    kind: kind || String(story.name || '').replace(/-.*$/, '') || null, cut: story.cut || null, hook, title: meta.title,
  };
  fs.appendFileSync(path.join(out, 'made.ndjson'), `${JSON.stringify(line)}\n`);
  return { ...meta, line };
}

module.exports = { nextEpisode, metadata, record, SERIES };
