#!/usr/bin/env node
// The weekly score sheet: which kinds of Short are working, from YouTube
// Studio's own figures.
//
//   node scripts/shorts/scores.js "Table data.csv"
//   node scripts/shorts/scores.js ~/Downloads/export-folder      # the unzipped export
//
// In YouTube Studio: Analytics > Advanced mode > Content: Shorts, the last
// 28 days, with the metrics Views, Engaged views, Stayed to watch, Average
// percentage viewed, Subscribers (and Likes, Shares, Comments if you like),
// then Export > Comma-separated values. Unzip it and pass the CSV (or its
// folder).
//
// Each Short is matched to the line story.js or lapse.js wrote when it was made
// (shorts-output/made.ndjson: its kind, cut and hook), by title, or by the
// part number in the title, or else by its words. Out comes a markdown
// sheet (printed, and saved as shorts-output/scores-YYYY-MM-DD.md):
//   - the winners, at 3x the median views or more: make the next five like them
//   - each kind of story, the quick cut against the long, a question against
//     a statement: views, stayed to watch, % viewed, subscribers per Short
// A group of fewer than 3 is marked: too few to tell yet.
const fs = require('node:fs');
const path = require('node:path');

// CSV, as Studio writes it: a byte-order mark, quoted fields with "" inside, CRLF.
function parseCsv(text) {
  const rows = [];
  let row = [], field = '', quoted = false;
  const src = String(text || '').replace(/^\uFEFF/, '');
  for (let i = 0; i < src.length; i += 1) {
    const c = src[i];
    if (quoted) {
      if (c === '"' && src[i + 1] === '"') { field += '"'; i += 1; } else if (c === '"') quoted = false; else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(field); field = ''; } else if (c === '\n' || c === '\r') {
      if (c === '\r' && src[i + 1] === '\n') i += 1;
      row.push(field); field = '';
      if (row.some((x) => x !== '')) rows.push(row);
      row = [];
    } else field += c;
  }
  row.push(field);
  if (row.some((x) => x !== '')) rows.push(row);
  return rows;
}

// Studio's column names change now and then: each figure by what it looks like.
const FIELDS = {
  id: /^content$|^video id$/i,
  title: /^video title$|^title$/i,
  published: /publish/i,
  duration: /^duration$/i,
  views: /^views$/i,
  engaged: /^engaged views$/i,
  stayed: /stayed to watch|viewed vs\.? swiped|chose to view/i,
  percent: /average percentage viewed/i,
  average: /average view duration/i,
  subs: /^subscribers$|^subscribers gained$/i,
  likes: /^likes$/i,
  shares: /^shares$/i,
  comments: /^comments( added)?$/i,
};
function columns(header) {
  const out = {};
  for (const [name, re] of Object.entries(FIELDS)) {
    const i = header.findIndex((h) => re.test(String(h).trim()));
    if (i > -1) out[name] = i;
  }
  return out;
}

// "1,234" "45.6%" "0:00:12" "12" into numbers (seconds for a time); null when blank.
function number(text) {
  const s = String(text ?? '').trim();
  if (!s) return null;
  if (/^\d+(:\d+){1,2}(\.\d+)?$/.test(s)) return s.split(':').reduce((sum, x) => sum * 60 + Number(x), 0);
  const n = Number(s.replace(/[,%\s]/g, ''));
  return Number.isFinite(n) ? n : null;
}

// The Shorts in an export: [{ id, title, views, engaged, stayed, percent, ... }].
function readExport(text) {
  const rows = parseCsv(text);
  if (!rows.length) return [];
  const col = columns(rows[0]);
  return rows.slice(1).filter((r) => !/^total$/i.test(String(r[0]).trim())).map((r) => {
    const out = {};
    for (const [name, i] of Object.entries(col)) out[name] = ['id', 'title', 'published'].includes(name) ? String(r[i] || '').trim() : number(r[i]);
    return out;
  }).filter((r) => r.title || r.id);
}

const simple = (t) => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

// What a Short was, from its title alone: its kind, and whether it asks.
function guess(title) {
  const t = simple(title);
  const kind = /like ants|in \d+ seconds|wake up|go to sleep|time ?lapse|ride along|\bpov\b/.test(t) ? 'lapse'
    : /lining up to land|landing at|planes? (are )?queu/.test(t) ? 'landings'
      : /\bbus(es)?\b/.test(t) ? 'buses'
        : /\brain\b/.test(t) ? 'rain'
          : /minutes? late|late train|is late/.test(t) ? 'late'
            : /test train|can ?t catch/.test(t) ? 'test'
              : /special train|not in the timetable|railtour/.test(t) ? 'special'
                : /train or car|race/.test(t) ? 'race'
                  : /a380|747|jumbo|airliner|biggest/.test(t) ? 'airliner'
                    : /plane|aircraft|jet|helicopter|chinook|osprey|military/.test(t) ? 'plane'
                      : /did you know/.test(t) ? 'fact' : 'other';
  return { kind, hook: /^guess|guess why|make your guess/.test(t) || /\?/.test(String(title || '')) ? 'ask' : 'tell' };
}

// Each Short with what it was: { ...figures, kind, cut, hook, episode, matched }.
//   made: lines from made.ndjson
function match(shorts, made) {
  const byTitle = new Map(made.map((m) => [simple(m.title), m]));
  const byEpisode = new Map(made.filter((m) => m.episode).map((m) => [Number(m.episode), m]));
  return shorts.map((s) => {
    // Its exact title; else its part number (titles are often changed in
    // Studio, and many start the same way); else the start of its title.
    const key = simple(s.title);
    const part = /part (\d+)|#(\d+)\b/i.exec(s.title || '');
    let m = byTitle.get(key), how = m ? 'title' : null;
    if (!m && part) { m = byEpisode.get(Number(part[1] || part[2])); if (m) how = 'part'; }
    if (!m && !part) {
      m = made.find((x) => { const k = simple(x.title); return k.length > 20 && key.length > 20 && (k.startsWith(key.slice(0, 30)) || key.startsWith(k.slice(0, 30))); });
      if (m) how = 'title';
    }
    const g = guess(s.title);
    const cut = m && m.cut ? m.cut : typeof s.duration === 'number' ? (s.duration <= 15 ? 'quick' : 'long') : null;
    return { ...s, kind: m ? m.kind : g.kind, cut, hook: m ? m.hook : g.hook, episode: m ? m.episode : null, matched: how || 'words' };
  });
}

const median = (xs) => { const v = xs.filter((x) => typeof x === 'number').sort((a, b) => a - b); if (!v.length) return null; const h = Math.floor(v.length / 2); return v.length % 2 ? v[h] : (v[h - 1] + v[h]) / 2; };
const mean = (xs) => { const v = xs.filter((x) => typeof x === 'number'); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
const sum = (xs) => xs.filter((x) => typeof x === 'number').reduce((a, b) => a + b, 0);

// The groups compared: for each value of `by`, its count and figures.
function groups(rows, by) {
  const out = new Map();
  for (const r of rows) { const k = r[by] || 'unknown'; if (!out.has(k)) out.set(k, []); out.get(k).push(r); }
  return [...out].map(([name, list]) => ({
    name, n: list.length, few: list.length < 3,
    views: median(list.map((r) => r.views)),
    stayed: mean(list.map((r) => r.stayed)),
    percent: mean(list.map((r) => r.percent)),
    subs: list.length ? sum(list.map((r) => r.subs)) / list.length : null,
  })).sort((a, b) => (b.views ?? -1) - (a.views ?? -1));
}

// The winners: 3x the median views or more.
function winners(rows, times = 3) {
  const m = median(rows.map((r) => r.views));
  if (!m) return { median: m, list: [] };
  return { median: m, list: rows.filter((r) => typeof r.views === 'number' && r.views >= times * m).sort((a, b) => b.views - a.views) };
}

const fmt = (x, d = 0, unit = '') => (typeof x === 'number' ? `${x.toLocaleString('en-GB', { maximumFractionDigits: d, minimumFractionDigits: d })}${unit}` : '–');
function table(title, list) {
  return [`### ${title}`, '', '| | Shorts | Median views | Stayed to watch | % viewed | Subs per Short |', '|---|---:|---:|---:|---:|---:|',
    ...list.map((g) => `| ${g.name}${g.few ? ' *(too few to tell)*' : ''} | ${g.n} | ${fmt(g.views)} | ${fmt(g.stayed, 1, '%')} | ${fmt(g.percent, 1, '%')} | ${fmt(g.subs, 2)} |`), ''].join('\n');
}

// The whole sheet, as markdown.
function report(rows, today = new Date()) {
  const win = winners(rows);
  const lines = [
    `# Shorts score sheet, ${today.toISOString().slice(0, 10)}`, '',
    `${rows.length} Shorts · ${fmt(sum(rows.map((r) => r.views)))} views · ${fmt(sum(rows.map((r) => r.engaged)))} engaged views · ${fmt(sum(rows.map((r) => r.subs)))} subscribers`,
    `Median ${fmt(win.median)} views a Short. Stayed to watch: about 70% is strong.`, '',
    '## Winners (3x the median or more): make the next five like these', '',
    ...(win.list.length ? win.list.map((r) => `- **${r.title}**: ${fmt(r.views)} views (${fmt(r.views / win.median, 1)}x), ${fmt(r.stayed, 1, '%')} stayed, ${r.kind}${r.cut ? `, ${r.cut}` : ''}, ${r.hook}`) : ['- None yet.']), '',
    table('By kind of story', groups(rows, 'kind')),
    table('Quick cut or long', groups(rows.filter((r) => r.cut), 'cut')),
    table('Question or statement', groups(rows, 'hook')),
    `Matched to what was made: ${rows.filter((r) => r.matched !== 'words').length} of ${rows.length} (the rest guessed from their titles).`, '',
  ];
  return lines.join('\n');
}

function readMade(file) {
  try {
    return fs.readFileSync(file, 'utf8').split('\n').filter(Boolean).map((l) => { try { return JSON.parse(l); } catch (_) { return null; } }).filter(Boolean);
  } catch (_) { return []; }
}

function main() {
  const arg = process.argv[2];
  const option = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback; };
  if (!arg || arg.startsWith('--')) { console.error('Pass the Studio export: its "Table data.csv", or the unzipped folder.'); process.exit(2); }
  let file = path.resolve(arg);
  if (fs.statSync(file).isDirectory()) file = path.join(file, fs.readdirSync(file).find((f) => /table data.*\.csv$/i.test(f)) || 'Table data.csv');
  const out = path.resolve(option('out', 'shorts-output'));
  const rows = match(readExport(fs.readFileSync(file, 'utf8')), readMade(option('made', path.join(out, 'made.ndjson'))));
  const sheet = report(rows);
  fs.mkdirSync(out, { recursive: true });
  const saved = path.join(out, `scores-${new Date().toISOString().slice(0, 10)}.md`);
  fs.writeFileSync(saved, sheet);
  console.log(sheet);
  console.log(`saved ${saved}`);
}

module.exports = { parseCsv, columns, number, readExport, guess, match, groups, winners, report, median };

if (require.main === module) main();
