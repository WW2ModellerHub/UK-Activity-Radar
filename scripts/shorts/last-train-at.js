#!/usr/bin/env node
// When did the last passenger train of a recorded evening pass or stop near a town? For replies to comments.
//
//   node scripts/shorts/last-train-at.js "Reading" "York" [--name christmas-eve] [--miles 1]
//
// Towns are the places in santa-route.json; "51.63,0.33" works too. It knows when a train was there, not whether it stopped.
const { trains } = require('./last-train-data.js');
const args = process.argv.slice(2), opt = (n, or) => { const i = args.indexOf(`--${n}`); return i < 0 ? or : args.splice(i, 2)[1]; };
const name = opt('name', 'christmas-eve'), miles = Number(opt('miles', 1)), towns = require('./santa-route.json'), all = trains(name);
const mi = (a, b) => Math.hypot((a[0] - b[0]) * 69, (a[1] - b[1]) * 69 * Math.cos(a[0] * Math.PI / 180));
const clock = (t) => new Date(t).toLocaleTimeString('en-GB', { timeZone: 'Europe/London', hour: 'numeric', minute: '2-digit', hour12: true });
for (const want of args) {
  const found = /^[\d.-]+,[\d.-]+$/.test(want) ? [[want, ...want.split(',').map(Number).reverse()]] : towns.filter((x) => x[0].toLowerCase().startsWith(want.toLowerCase())).slice(0, 5);
  if (!found.length) console.log(`${want}: not in the list, try "lat,lon"`);
  for (const [town, lon, lat] of found) {
    const seen = all.map((x) => [x, x.p.filter((p) => mi([lat, lon], [p[1], p[2]]) <= miles).at(-1)]).filter((x) => x[1]).sort((a, b) => b[1][0] - a[1][0]).slice(0, 3);
    console.log(`${town} (${lat}, ${lon}): ${seen.length ? seen.map(([x, p]) => `${clock(p[0])} ${x.code}, ${p === x.p.at(-1) ? 'ended here' : 'went on'}`).join(' | ') : 'none seen within ' + miles + ' miles'}`);
  }
}
