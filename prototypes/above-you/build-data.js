// Trims CelesTrak's list of active satellites to those that can rise 10 degrees
// above the horizon somewhere in the UK. Refresh (at most once every 2 hours):
//   curl --compressed -o gp.csv "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=csv"
//   node build-data.js gp.csv
// If CelesTrak answers anything but 200, stop and read the message: retrying gets the address blocked.
const fs = require('fs'), path = require('path');
const COLS = ['OBJECT_NAME', 'OBJECT_ID', 'EPOCH', 'MEAN_MOTION', 'ECCENTRICITY', 'INCLINATION', 'RA_OF_ASC_NODE',
  'ARG_OF_PERICENTER', 'MEAN_ANOMALY', 'NORAD_CAT_ID', 'BSTAR', 'MEAN_MOTION_DOT', 'MEAN_MOTION_DDOT'];
const [head, ...lines] = fs.readFileSync(process.argv[2], 'utf8').trim().split(/\r?\n/);
const names = head.split(',');
if (!COLS.every((c) => names.includes(c))) throw new Error('Not a CelesTrak CSV: ' + head.slice(0, 200));
const RAD = Math.PI / 180, RE = 6378, SOUTH = 49.8, MIN_EL = 10 * RAD;
const seen = new Set(), out = [];
for (const line of lines) {
  const v = line.split(',');
  if (v.length !== names.length) continue;
  const o = Object.fromEntries(names.map((n, i) => [n, v[i]]));
  if (/^(ISS|CSS) \((?!ZARYA|TIANHE)/.test(o.OBJECT_NAME)) continue; // station modules
  const n = +o.MEAN_MOTION, a = Math.cbrt(398600.8 / (n * 2 * Math.PI / 86400) ** 2), apogee = a * (1 + +o.ECCENTRICITY);
  const reach = (Math.acos(RE / apogee * Math.cos(MIN_EL)) - MIN_EL) / RAD, inc = +o.INCLINATION;
  if (!(Math.min(inc, 180 - inc) + reach >= SOUTH)) continue;
  // Modules and ships docked to a space station are one thing in the sky: keep the first.
  const orbit = [n.toFixed(5), inc.toFixed(3), (+o.RA_OF_ASC_NODE).toFixed(2), (+o.MEAN_ANOMALY).toFixed(1)].join();
  if (seen.has(orbit)) continue;
  seen.add(orbit);
  out.push(COLS.map((c) => o[c]).join(','));
}
fs.writeFileSync(path.join(__dirname, 'sats.csv'), COLS.join(',') + '\n' + out.join('\n') + '\n');
console.log(`${out.length} of ${lines.length} satellites kept`);
