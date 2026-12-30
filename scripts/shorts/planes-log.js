#!/usr/bin/env node
// Write down where every plane over Britain is, every ten seconds, for Shorts about an hour of sky.
//
//   node scripts/shorts/planes-log.js --name boxing-day-planes --minutes 60
//
// One packed file in scripts/shorts/recordings/. A line: {"t": ms, "rows": [[callsign, lat, lon, heading, feet, knots], ...]}.
// The map carries a plane on from its last report, so a place is a good estimate, not a reading.
const fs = require('node:fs'), path = require('node:path');
const { execFile, execFileSync } = require('node:child_process');
const arg = (name, or) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : or; };
const name = String(arg('name', 'planes')).replace(/[^a-z0-9-]/gi, ''), minutes = Number(arg('minutes', 60)), every = Number(arg('every', 10)) * 1000;
const LIVE = path.resolve('shorts-output/log'), file = path.join(LIVE, `${name}.ndjson`);
const URL = `${process.env.SHORTS_BASE_URL || 'https://activityradar.uk'}/api/tv/positions?w=-9&s=49&e=3&n=61&kinds=a`;
const read = () => new Promise((ok, no) => execFile('curl', ['-sSf', '--compressed', '-m', '9', URL], { maxBuffer: 1 << 26 }, (e, out) => { try { e ? no(e) : ok(JSON.parse(out)); } catch (x) { no(x); } }));
(async () => {
  fs.mkdirSync(LIVE, { recursive: true });
  const end = Date.now() + minutes * 60000; let n = 0, missed = 0, last = 0;
  while (Date.now() < end) {
    const t = Date.now();
    try { const { rows } = await read(); last = rows.length; n += 1; fs.appendFileSync(file, `${JSON.stringify({ t, rows: rows.map((r) => [r[5], r[1], r[2], r[3], r[6], r[7]]) })}\n`); } catch { missed += 1; }
    await new Promise((ok) => setTimeout(ok, Math.max(500, every - (Date.now() - t))));
  }
  fs.mkdirSync(path.join(__dirname, 'recordings'), { recursive: true });
  fs.writeFileSync(path.join(__dirname, 'recordings', `${name}.ndjson.xz`), execFileSync('xz', ['-9e', '-c', file], { maxBuffer: 1 << 29 }));
  console.log(`${n} readings, ${missed} missed, ${last} planes at the end`);
})();
