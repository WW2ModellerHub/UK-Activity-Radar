#!/usr/bin/env node
// How many Starlinks are above a town, for replies: high enough for a dish to use (25 degrees up), over one day.
//   node scripts/shorts/starlink-over.js Leeds "51.5,-0.1"
const fs = require('node:fs'), path = require('node:path');
const DIR = path.join(__dirname, '../../prototypes/above-you'), satellite = require(path.join(DIR, 'lib/satellite.min.js'));
const towns = require('./santa-route.json'), UP = 25, R = Math.PI / 180;
const [head, ...rows] = fs.readFileSync(path.join(DIR, 'sats.csv'), 'utf8').trim().split(/\r?\n/).map((l) => l.split(','));
const recs = rows.filter((r) => r[0].startsWith('STARLINK')).map((r) => satellite.json2satrec(Object.fromEntries(head.map((k, i) => [k, /^(OBJECT_|EPOCH)/.test(k) ? r[i] : Number(r[i])])))).filter((r) => !r.error);
const from = Date.parse(rows[0][2].slice(0, 10) + 'T00:00:00Z') + 864e5;
const asked = process.argv.slice(2).flatMap((a) => /^-?[\d.]+,-?[\d.]+$/.test(a) ? [[a, ...a.split(',').map(Number).reverse()]] : towns.filter((t) => t[0].toLowerCase() === a.toLowerCase()));
if (!asked.length) console.log('Not in the list: give "lat,lon"');
const counts = asked.map(() => []);
for (let m = 0; m < 1440; m += 20) {
  const d = new Date(from + m * 6e4), g = satellite.gstime(d);
  const places = recs.map((r) => satellite.propagate(r, d)).filter((p) => p?.position).map((p) => satellite.eciToEcf(p.position, g));
  asked.forEach(([, lon, lat], i) => { const o = { longitude: lon * R, latitude: lat * R, height: 0.05 }; counts[i].push(places.filter((p) => satellite.ecfToLookAngles(o, p).elevation >= UP * R).length); });
}
asked.forEach(([name, lon, lat], i) => console.log(`${name} (${lat}, ${lon}): about ${Math.round(counts[i].reduce((a, b) => a + b) / counts[i].length)} Starlinks high enough to use at any moment, from ${Math.min(...counts[i])} to ${Math.max(...counts[i])}`));
