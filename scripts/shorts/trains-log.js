#!/usr/bin/env node
// Write down where every train in Britain is, twice a minute, for Shorts about a whole evening or a closed line.
//
//   node scripts/shorts/trains-log.js --name christmas-eve --minutes 110
//
// Each run adds one packed file to scripts/shorts/recordings/ (kept in git, as a night can't be recorded again). While it
// runs, the readings are in shorts-output/log/ and nothing is lost if it is stopped: the next run packs what it left.
// A second run with the same name leaves at once while the first is still going, so it is safe to start it "just in case".
//
// A line: {"t": ms, "rows": [[headcode, lat, lon, minutes late or null], ...]}. The feed keeps a train for 20 minutes
// after its last report, so one that has stopped moving for good may already have finished.
const fs = require('node:fs'), path = require('node:path');
const { execFileSync } = require('node:child_process');
const arg = (name, or) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : or; };
const name = String(arg('name', 'trains')).replace(/[^a-z0-9-]/gi, ''), minutes = Number(arg('minutes', 110)), every = Number(arg('every', 30)) * 1000;
const LIVE = path.resolve('shorts-output/log'), KEEP = path.join(__dirname, 'recordings');
const URL = `${process.env.SHORTS_BASE_URL || 'https://activityradar.uk'}/api/tv/positions?w=-8&s=49.8&e=2&n=61&kinds=t`;
const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));

function pack() {
  for (const f of fs.readdirSync(LIVE).filter((x) => x.startsWith(`${name}-`) && x.endsWith('.ndjson'))) {
    const to = path.join(KEEP, `${f}.xz`);
    fs.writeFileSync(to, execFileSync('xz', ['-9e', '-c', path.join(LIVE, f)], { maxBuffer: 1 << 29 }));
    fs.renameSync(path.join(LIVE, f), path.join(LIVE, `${f}.packed`));
    console.log(`kept ${path.relative(process.cwd(), to)}, ${Math.round(fs.statSync(to).size / 1024)} KB`);
  }
}

(async () => {
  fs.mkdirSync(LIVE, { recursive: true }); fs.mkdirSync(KEEP, { recursive: true });
  const going = fs.readdirSync(LIVE).filter((x) => x.startsWith(`${name}-`) && x.endsWith('.ndjson')).some((f) => Date.now() - fs.statSync(path.join(LIVE, f)).mtimeMs < 150000);
  if (going) { console.log('already recording'); return; }
  pack();
  const file = path.join(LIVE, `${name}-${new Date().toISOString().slice(0, 16).replace(/[-:]/g, '')}.ndjson`), end = Date.now() + minutes * 60000;
  let n = 0, missed = 0, last = 0;
  while (Date.now() < end) {
    const t = Date.now();
    try {
      const { rows } = JSON.parse(execFileSync('curl', ['-sSf', '--compressed', '-m', '25', URL], { maxBuffer: 1 << 26, stdio: ['ignore', 'pipe', 'pipe'] }));
      fs.appendFileSync(file, `${JSON.stringify({ t, rows: rows.map(([, lat, lon, late, code]) => [code, lat, lon, late]) })}\n`);
      n += 1; last = rows.length;
    } catch (e) { missed += 1; }
    await wait(Math.max(1000, every - (Date.now() - t)));
  }
  if (n) pack();
  console.log(`${n} readings, ${missed} missed, ${last} trains at the end`);
  if (!n) process.exit(1);
})();
