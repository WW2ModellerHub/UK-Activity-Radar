#!/usr/bin/env node
// The Starlinks above a town, for the "worth the money" Short and its replies: high enough for a dish to use (25 degrees up).
//   node scripts/shorts/starlink-over.js Leeds "51.5,-0.1"     # different satellites in a day, how many at once, how long each stays
//   node scripts/shorts/starlink-over.js --film                # writes starlink-over.json for space.js --story worth (Birmingham)
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { Worker, isMainThread, parentPort, workerData } = require('node:worker_threads');
const DIR = path.join(__dirname, '../../prototypes/above-you'), satellite = require(path.join(DIR, 'lib/satellite.min.js'));
const UP = 25, R = Math.PI / 180, STEP = 20, FROM = Date.parse('2026-12-22T00:00:00Z');
function recs() {
  const [head, ...rows] = fs.readFileSync(path.join(DIR, 'sats.csv'), 'utf8').trim().split(/\r?\n/).map((l) => l.split(','));
  return rows.filter((r) => r[0].startsWith('STARLINK')).map((r) => ({ name: r[0], rec: satellite.json2satrec(Object.fromEntries(head.map((k, i) => [k, /^(OBJECT_|EPOCH)/.test(k) ? r[i] : Number(r[i])]))) })).filter((r) => !r.rec.error);
}
if (!isMainThread) {
  const { places, n, of } = workerData, mine = recs().filter((_, i) => i % of === n), out = places.map(() => []);
  const site = places.map(([, lon, lat]) => ({ longitude: lon * R, latitude: lat * R, height: 0.05 })), open = places.map(() => ({}));
  const flat = site.map((s) => { const p = satellite.geodeticToEcf(s), r = Math.hypot(p.x, p.y, p.z); return [p.x / r, p.y / r, p.z / r]; });
  for (let s = 0; s <= 86400; s += STEP) {
    const d = new Date(FROM + s * 1000), g = satellite.gstime(d);
    for (const { name, rec } of mine) {
      const p = satellite.propagate(rec, d); if (!p?.position) continue;
      const e = satellite.eciToEcf(p.position, g), r = Math.hypot(e.x, e.y, e.z);
      places.forEach((_, i) => {
        const f = flat[i], near = (e.x * f[0] + e.y * f[1] + e.z * f[2]) / r > 0.975; let up = -90; // within about 1,400 km
        if (near) up = satellite.ecfToLookAngles(site[i], e).elevation / R;
        const x = open[i][name];
        if (up >= UP) { if (x) { x.to = s; x.top = Math.max(x.top, up); } else out[i].push(open[i][name] = { name, from: s, to: s, top: up }); } else if (x) delete open[i][name];
      });
    }
  }
  parentPort.postMessage(out);
} else {
  const film = process.argv.includes('--film'), towns = require('./santa-route.json');
  const places = (film ? ['Birmingham'] : process.argv.slice(2)).flatMap((a) => /^-?[\d.]+,-?[\d.]+$/.test(a) ? [[a, ...a.split(',').map(Number).reverse()]] : towns.filter((t) => t[0].toLowerCase() === a.toLowerCase()).map((t) => t.slice(0, 3)));
  if (!places.length) { console.log('Not in the list: give "lat,lon"'); process.exit(); }
  const of = Math.min(4, os.cpus().length), run = (n) => new Promise((ok, no) => new Worker(__filename, { workerData: { places, n, of } }).on('message', ok).on('error', no));
  Promise.all(Array.from({ length: of }, (_, n) => run(n))).then((parts) => places.forEach(([name, lon, lat], i) => {
    const p = parts.flatMap((x) => x[i]).sort((a, b) => a.from - b.from), first = new Set(), seen = p.filter((x) => !first.has(x.name) && first.add(x.name)).map((x) => x.from);
    const whole = p.filter((x) => x.from > 0 && x.to < 86400), stay = whole.map((x) => x.to - x.from + STEP).sort((a, b) => a - b), mean = p.reduce((a, x) => a + x.to - x.from + STEP, 0) / 86400;
    const f = (s) => `${Math.floor(s / 60)}m ${s % 60}s`;
    console.log(`${name} (${lat}, ${lon}): ${seen.length.toLocaleString('en-GB')} different Starlinks in a day (${p.length.toLocaleString('en-GB')} trips), about ${Math.round(mean)} at once; half stay under ${f(stay[stay.length >> 1])}, longest ${f(stay.at(-1))}`);
    if (film) {
      // A satellite passing nearly overhead in the evening, for the opening, and how the day's count grows, each ten minutes.
      const hero = whole.filter((x) => x.from > 18 * 3600 && x.from < 18.5 * 3600).sort((a, b) => b.top - a.top)[0];
      fs.writeFileSync(path.join(__dirname, 'starlink-over.json'), JSON.stringify({ from: FROM, name, lat, lon, hero, day: seen.length, trips: p.length, atOnce: Math.round(mean), grow: Array.from({ length: 145 }, (_, k) => seen.filter((s) => s <= k * 600).length) }));
      console.log(JSON.stringify(hero));
    }
  }));
}
