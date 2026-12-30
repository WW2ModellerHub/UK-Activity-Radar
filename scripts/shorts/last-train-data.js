// Passenger trains on the evening recorded by trains-log.js, tidied for last-train.html: each train once, with a smooth path.
// A train is "running" from its first move to its last, so the 20 minutes the feed keeps a finished train never count.
const fs = require('node:fs'), path = require('node:path');
const { execFileSync } = require('node:child_process');
const mi = (a, b) => Math.hypot((a[1] - b[1]) * 69, (a[2] - b[2]) * 69 * Math.cos(a[1] * Math.PI / 180));

function trains(name) {
  const dir = path.join(__dirname, 'recordings'), all = [], open = {};
  for (const f of fs.readdirSync(dir).filter((x) => x.startsWith(`${name}-`)).sort()) {
    for (const line of execFileSync('xz', ['-dc', path.join(dir, f)], { maxBuffer: 1 << 30 }).toString().trim().split('\n')) {
      const { t, rows } = JSON.parse(line), used = new Set();
      for (const [code, lat, lon] of rows) {
        // 1, 2 and 9 are passenger trains. The same number is used in several places, so match on place as well.
        if (!/^[129][A-Z]\d\d$/.test(code)) continue;
        const now = [t, lat, lon]; let best = null, near = Infinity;
        for (const x of open[code] || []) {
          const d = mi(x.p.at(-1), now), gap = (t - x.seen) / 60000;
          if (!used.has(x) && gap < 25 && d < Math.max(6, gap * 3) && d < near) { best = x; near = d; }
        }
        if (!best) { best = { code, p: [], seen: t }; all.push(best); (open[code] ??= []).push(best); }
        used.add(best); best.seen = t;
        if (!best.p.length || mi(best.p.at(-1), now) > 0.03) best.p.push(now);
      }
    }
  }
  const at = (x, t) => x.p.filter((p) => p[0] <= t).at(-1) || x.p[0], kept = {};
  return all.filter((x) => x.p.length >= 4 && x.p.some((p) => mi(p, x.p[0]) > 2)).map((x) => ({ ...x, a: x.p[1][0], b: x.p.at(-1)[0] }))
    .sort((a, b) => b.p.length - a.p.length)
    // Some trains are reported twice, a little apart.
    .filter((x) => {
      const twin = (kept[x.code] ??= []).some((y) => x.a < y.b && x.b > y.a && mi(at(x, (Math.max(x.a, y.a) + Math.min(x.b, y.b)) / 2), at(y, (Math.max(x.a, y.a) + Math.min(x.b, y.b)) / 2)) < 12);
      if (!twin) kept[x.code].push(x);
      return !twin;
    });
}

// Minutes after `from`, with the path every two minutes as whole ten-thousandths of a degree.
function smooth(list, from) {
  return list.filter((x) => x.b > from).map((x) => {
    const a = (x.a - from) / 60000, b = (x.b - from) / 60000, p = x.p.map((q) => [(q[0] - from) / 60000, q[1], q[2]]), out = [];
    // Shenfield trains are last reported one signal back from the platform they have just reached.
    if (p.length > 5 && Math.abs(p.at(-2)[1] - 51.6309) < 0.001 && Math.abs(p.at(-1)[1] - 51.6136) < 0.001) p.pop();
    const line = (m) => { let i = p.findIndex((q) => q[0] >= m); if (i < 0) return p.at(-1); if (!i) return p[0]; const k = (m - p[i - 1][0]) / (p[i][0] - p[i - 1][0]); return [m, p[i - 1][1] + (p[i][1] - p[i - 1][1]) * k, p[i - 1][2] + (p[i][2] - p[i - 1][2]) * k]; };
    const s0 = Math.max(a, -20);
    for (let m = s0; m < b + 2; m += 2) { let la = 0, lo = 0, w = 0; for (let k = -4; k <= 4; k += 1) { const q = line(Math.min(m, b) + k * 1.2), e = Math.exp(-k * k / 6); la += q[1] * e; lo += q[2] * e; w += e; } out.push(Math.round(la / w * 1e4), Math.round(lo / w * 1e4)); }
    return [x.code, +a.toFixed(1), +b.toFixed(1), +s0.toFixed(1), out];
  });
}
module.exports = { trains, smooth };
