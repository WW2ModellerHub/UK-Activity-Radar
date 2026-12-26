// SpaceX's approved million satellites ("Starmind", FCC order DA 26-1273, 25 November 2026) as seen from the ground.
// A small rebuild of Pallotta 2026 (arXiv:2612.18584, CC BY 4.0, not yet peer reviewed): his six shells, how they fill, and his
// brightness of each satellite (solar array, glass left out, and the bus), with no dimming by SpaceX. Runs in Node and in the page.
//   node scripts/shorts/starmind.js            # check against the study, and the counts for the film
//   node scripts/shorts/starmind.js Leeds      # for replies
(function (root) {
  const R = Math.PI / 180, ER = 6371, DARK = ER + 20, MU = 398600.4;
  // lowest km, highest km, tilt, sub-shells, planes in each, satellites, and how its planes sit against the Sun
  const SHELLS = [[550, 568, 29, 10, 30, 83414, 'any'], [565, 585, 97.7, 10, 2, 83414, 'sun'], [686, 718, 30, 25, 30, 206411, 'any'], [707, 744, 97.2, 22, 2, 206411, 'any'], [946, 978, 30, 25, 30, 210175, 'any'], [967, 1002, 99.4, 22, 2, 210175, 'sun']];
  const rng = (s) => () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  // Sun's place among the stars, and the sky's turn, for a time.
  const sun = (ms) => { const n = ms / 864e5 - 10957.5, g = (357.528 + 0.9856003 * n) * R, L = (280.46 + 0.9856474 * n + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * R, e = 23.439 * R; return [Math.cos(L), Math.cos(e) * Math.sin(L), Math.sin(e) * Math.sin(L)]; };
  const sidereal = (ms, lon) => ((280.46062 + 360.98564737 * (ms / 864e5 - 10957.5) + lon) % 360) * R;
  function build(ms, seed = 7) {
    const r = rng(seed), s = sun(ms), ra = Math.atan2(s[1], s[0]), n = SHELLS.reduce((a, x) => a + x[5], 0), a = new Float32Array(n), inc = new Float32Array(n), node = new Float32Array(n), u = new Float32Array(n); let k = 0;
    for (const [lo, hi, tilt, subs, planes, count, kind] of SHELLS) {
      const P = Array.from({ length: subs * planes }, (_, i) => ({ h: lo + (hi - lo) * ((Math.floor(i / planes) + 0.5) / subs), node: kind === 'sun' ? ra + (i % 2 ? 90 : -90) * R + (r() - 0.5) * 20 * R : r() * 2 * Math.PI, at: r() * 6.283 }));
      for (let i = 0; i < count; i += 1) { const p = P[i % P.length]; a[k] = ER + p.h; inc[k] = tilt * R; node[k] = p.node; u[k] = p.at + 2 * Math.PI * (Math.floor(i / P.length) / Math.ceil(count / P.length)); k += 1; }
    }
    return { n, a, inc, node, u, ms };
  }
  const frame = (ms, lat, lon) => { const t = sidereal(ms, lon), f = lat * R, up = [Math.cos(f) * Math.cos(t), Math.cos(f) * Math.sin(t), Math.sin(f)], east = [-Math.sin(t), Math.cos(t), 0], north = [-Math.sin(f) * Math.cos(t), -Math.sin(f) * Math.sin(t), Math.cos(f)]; return { up, east, north, sun: sun(ms) }; };
  // One satellite: where in the sky and how bright (a star's magnitude, after the air dims it), or null if down, or in the Earth's shadow.
  function look(sky, i, ms, F) {
    const a = sky.a[i], w = sky.u[i] + Math.sqrt(MU / (a * a * a)) * (ms - sky.ms) / 1000, cu = Math.cos(w), su = Math.sin(w), cn = Math.cos(sky.node[i]), sn = Math.sin(sky.node[i]), ci = Math.cos(sky.inc[i]);
    const x = a * (cn * cu - sn * su * ci), y = a * (sn * cu + cn * su * ci), z = a * su * Math.sin(sky.inc[i]), { up, east, north, sun: S } = F;
    const dx = x - ER * up[0], dy = y - ER * up[1], dz = z - ER * up[2], h = dx * up[0] + dy * up[1] + dz * up[2]; if (h <= 0) return null;
    const along = x * S[0] + y * S[1] + z * S[2]; if (along < 0 && a * a - along * along < DARK * DARK) return null;
    const d = Math.hypot(dx, dy, dz), sin = h / d, cos = -(dx * S[0] + dy * S[1] + dz * S[2]) / d; // cos of the angle Sun, satellite, eye
    const al = Math.acos(Math.max(-1, Math.min(1, cos))), bus = 0.3 * 30 / Math.PI * (2 / 3) * (Math.sin(al) + (Math.PI - al) * cos) / Math.PI * 1, array = 0.05 * 840 / Math.PI * Math.max(cos, 0);
    const mag = -26.74 - 2.5 * Math.log10((bus + array) / (d * d * 1e6) + 1e-30) + 0.3 / (sin + 0.025 * Math.exp(-11 * sin));
    return { e: dx * east[0] + dy * east[1], n: dx * north[0] + dy * north[1] + dz * north[2], h, d, sin, mag };
  }
  const LIMIT = 5.3; // faintest light an eye sees when the Sun is 14 degrees down, at a dark site
  function count(sky, ms, lat, lon, upto = sky.n) { const F = frame(ms, lat, lon); let n = 0; for (let i = 0; i < upto; i += 1) { const p = look(sky, i, ms, F); if (p && p.mag < LIMIT) n += 1; } return n; }
  const sunUp = (ms, lat, lon) => { const F = frame(ms, lat, lon); return Math.asin(F.up[0] * F.sun[0] + F.up[1] * F.sun[1] + F.up[2] * F.sun[2]) / R; };
  // The evening moment when the Sun is 14 degrees down.
  const dusk = (day, lat, lon) => { let t = Date.parse(`${day}T12:30:00Z`) - lon * 240000; while (sunUp(t, lat, lon) > -14) t += 60000; return t; };
  const api = { build, frame, look, count, dusk, sunUp, sun, sidereal, LIMIT };
  if (typeof module !== 'undefined') module.exports = api; else root.Starmind = api;
  if (typeof require !== 'undefined' && require.main === module) {
    const asked = process.argv.slice(2);
    if (asked.length) { const towns = require('./santa-route.json'); for (const a of asked) for (const x of towns.filter((t) => t[0].toLowerCase() === a.toLowerCase())) { const ms = dusk('2026-12-26', x[2], x[1]); console.log(`${x[0]}: about ${(Math.round(count(build(ms), ms, x[2], x[1]) / 500) * 500).toLocaleString('en-GB')} at once, around ${new Date(ms).toISOString().slice(11, 16)}`); } } else {
      for (const [lat, day, theirs] of [[50, '2041-01-03', '24,789 (dusk or dawn)'], [60, '2041-01-03', '26,525'], [30, '2041-01-03', '29,739'], [0, '2041-01-03', '14,281 dusk'], [-14, '2040-08-07', '20,751 dusk'], [-50, '2040-06-10', '22,652 dusk']]) { let best = 0; for (let m = -30; m <= 60; m += 15) { const ms = dusk(day, lat, 0) + m * 6e4; best = Math.max(best, count(build(ms), ms, lat, 0)); } console.log(lat, day, 'ours', best, 'study', theirs); }
      const ms = dusk('2026-12-26', 52.48, -1.9), sky = build(ms); console.log('Birmingham', new Date(ms).toISOString(), [100000, 500000, 1e6].map((n) => count(sky, ms, 52.48, -1.9, n)));
    }
  }
}(typeof window !== 'undefined' ? window : globalThis));
