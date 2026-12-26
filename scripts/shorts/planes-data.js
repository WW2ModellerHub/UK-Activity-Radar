// The hour of sky recorded by planes-log.js: each plane as one smooth path, and how many passed over each town.
const fs = require('node:fs'), path = require('node:path');
const { execFileSync } = require('node:child_process');
const mi = (a, b) => Math.hypot((a[0] - b[0]) * 69, (a[1] - b[1]) * 69 * Math.cos(a[0] * Math.PI / 180));
const OVER = 3, AIRBORNE = 500;          // "overhead" is within 3 miles; lower than 500 ft may be on the ground

function planes(name, live) {
  const text = live ? fs.readFileSync(live, 'utf8') : execFileSync('xz', ['-dc', path.join(__dirname, 'recordings', `${name}.ndjson.xz`)], { maxBuffer: 1 << 30 }).toString();
  const lines = text.trim().split('\n').map((l) => JSON.parse(l)), from = lines[0].t, all = [], open = {};
  for (const { t, rows } of lines) for (const [code, lat, lon, , ft, kt] of rows) {
    if (!code || !(ft > AIRBORNE) || !(kt > 30)) continue;
    const s = (t - from) / 1000, at = [lat, lon]; let x = open[code];
    // Ten knots a second is not flying: a place that jumps is a bad reading, and a long gap is another flight.
    if (x && (s - x.p.at(-1)[0] > 300)) x = null;
    if (x && mi(x.p.at(-1).slice(1), at) > 1 + (s - x.p.at(-1)[0]) * 0.25) { x.bad = (x.bad || 0) + 1; if (x.bad < 4) continue; x = null; }
    if (!x) { x = open[code] = { code, p: [] }; all.push(x); }
    x.bad = 0; x.p.push([s, lat, lon, ft]);
  }
  return { seconds: (lines.at(-1).t - from) / 1000, from, list: all.filter((x) => x.p.length >= 3) };
}

// Different planes that came within three miles, and the lowest of them.
function over(list, lat, lon, miles = OVER) {
  const hits = [];
  for (const x of list) {
    // Quick check first: a plane whose whole path stayed far away can't have come over.
    const bx = x.box ??= [0, 1].map((j) => x.p.reduce(([l, h], p) => [Math.min(l, p[j + 1]), Math.max(h, p[j + 1])], [99, -99]));
    if (lat < bx[0][0] - 0.1 || lat > bx[0][1] + 0.1 || lon < bx[1][0] - 0.2 || lon > bx[1][1] + 0.2) continue;
    let best = null, first = null;
    for (let i = 0; i < x.p.length; i += 1) {
      const a = x.p[i], b = x.p[i + 1] || a, n = Math.max(1, Math.ceil(mi(a.slice(1), b.slice(1)) / 0.5));
      for (let k = 0; k < n; k += 1) {
        const q = a.map((v, j) => v + (b[j] - v) * k / n), d = mi([q[1], q[2]], [lat, lon]);
        if (d <= miles) { first ??= q[0]; if (!best || q[3] < best) best = q[3]; }
      }
    }
    if (best) hits.push({ code: x.code, ft: Math.round(best), at: first });
  }
  return hits;
}
// Everything the film needs. The towns ruled out are the ones people guess; each count is real.
const BOARD = ['Slough', 'Birmingham', 'Leeds', 'Glasgow'];   // the opening list; none of them is ruled out later
const GUESSES = ['Manchester', 'Crawley', 'Windsor'], MIN_POP = 1000;
function ranked(list) {
  return require('./santa-route.json').filter((x) => x[3] >= MIN_POP).map((x) => ({ name: x[0], pop: x[3], lat: x[2], lon: x[1], hits: over(list, x[2], x[1]) })).sort((a, b) => b.hits.length - a.hits.length);
}
function film(live) {
  const d = planes('boxing-day-planes', live), r = ranked(d.list), w = r[0];
  const smooth = d.list.map((x) => {
    const a = x.p[0][0], b = x.p.at(-1)[0], p = []; let i = 0;
    for (let s = a; s <= b + 5; s += 10) {
      let la = 0, lo = 0, k = 0; while (i < x.p.length - 1 && x.p[i][0] < s - 50) i += 1;
      for (let j = i; j < x.p.length && x.p[j][0] <= s + 50; j += 1) { const e = Math.exp(-(((x.p[j][0] - s) / 16) ** 2)); la += x.p[j][1] * e; lo += x.p[j][2] * e; k += e; }
      if (k < 1e-3) { const q = x.p.findIndex((v) => v[0] >= s), n = x.p[q < 0 ? x.p.length - 1 : q], m = x.p[Math.max(0, (q < 0 ? x.p.length : q) - 1)], f = n[0] > m[0] ? (s - m[0]) / (n[0] - m[0]) : 0; la = m[1] + (n[1] - m[1]) * f; lo = m[2] + (n[2] - m[2]) * f; k = 1; }
      p.push(Math.round(la / k * 1e4), Math.round(lo / k * 1e4));
    }
    return [Math.round(a), p];
  });
  const start = new Date(d.from), n = w.hits.length, gap = Math.round(d.seconds / n), low = Math.min(...w.hits.map((q) => q.ft));
  return {
    gap, seconds: d.seconds, start: start.getUTCHours() * 60 + start.getUTCMinutes(), miles: OVER, planes: smooth, zoom: 15, shift: [-0.02, -0.06],
    win: { name: w.name, title: w.name === 'Richmond' ? 'Richmond, London' : w.name, lat: w.lat, lon: w.lon, at: w.hits.map((q) => q.at).sort((a, b) => a - b) },
    marks: [['Heathrow', -0.4543, 51.47], ['Central London', -0.1276, 51.5072]],
    not: GUESSES.map((g) => r.find((x) => x.name === g)).map((x) => [x.name, x.hits.length < 2 ? `only ${x.hits.length || 'none'} all hour` : d.seconds / x.hits.length < 100 ? `every ${Math.round(d.seconds / x.hits.length)} seconds` : `every ${Math.round(d.seconds / 60 / x.hits.length)} minutes`]).slice(0, 3),
    board: BOARD.map((g) => r.find((x) => x.name === g)).map((x) => [x.name, `${Math.round(d.seconds / 60 / x.hits.length)} mins`]),
    sum: `<b>${n} planes</b> in one hour.<br>The lowest: about ${(Math.floor(low / 100) * 100).toLocaleString('en-GB')} ft.<br><b>Would you live there?</b>`,
  };
}
module.exports = { planes, over, ranked, film, mi };
if (require.main === module) {
  // How many planes over a town, for replies: node planes-data.js boxing-day-planes Leeds "51.5,-0.1"
  const [name, ...asked] = process.argv.slice(2), towns = require('./santa-route.json');
  const d = planes(name, fs.existsSync(name) ? name : null);
  const minutes = Math.round(d.seconds / 60);
  if (asked.length) for (const a of asked) {
    const ll = /^-?[\d.]+,-?[\d.]+$/.test(a) ? a.split(',').map(Number) : null, t = ll ? [[a, ll[1], ll[0]]] : towns.filter((x) => x[0].toLowerCase() === a.toLowerCase());
    if (!t.length) console.log(`${a}: not in the list, give "lat,lon"`);
    for (const x of t) { const h = over(d.list, x[2], x[1]); console.log(`${x[0]} (${x[2]}, ${x[1]}): ${h.length} planes in ${minutes} min${h.length ? `, lowest ${Math.min(...h.map((q) => q.ft)).toLocaleString('en-GB')} ft` : ''}`); }
  } else {
    const r = towns.map((x) => ({ n: x[0], pop: x[3], lat: x[2], lon: x[1], h: over(d.list, x[2], x[1]) })).sort((a, b) => b.h.length - a.h.length);
    console.log(`${minutes} min, ${d.list.length} planes`); for (const x of r.slice(0, 45)) console.log(x.h.length, x.n, x.pop, x.lat, x.lon, Math.min(...x.h.map((q) => q.ft)));
    console.log('none:', r.filter((x) => !x.h.length).length, 'of', r.length);
    for (const n of ['London', 'Manchester', 'Birmingham', 'Edinburgh', 'Glasgow', 'Luton', 'Crawley', 'Leeds', 'Bristol', 'Slough', 'Windsor']) { const i = r.findIndex((x) => x.n === n); if (i >= 0) console.log(n, i + 1, r[i].h.length); }
  }
}
