// Find things on the live map to tap. Everything comes from the site's own
// public API and the markers it drew: nothing is invented.
'use strict';

// A passenger train in view, clear of stations and other trains so the tap
// lands on it. Its screen point comes from the map's own projection.
async function pickTrain(page, { minDelay = 0, maxDelay = 60, km = 4, margin = {}, gap = 40, id = '' } = {}) {
  return page.evaluate(async ({ minDelay, maxDelay, km, margin, gap, id }) => {
    const m = window.__map, c = m.getCenter(), rc = document.getElementById('map').getBoundingClientRect();
    const j = await (await fetch(`/api/trains/near?lat=${c.lat}&lon=${c.lng}&km=${km}`, { cache: 'no-store' })).json();
    const stations = [...document.querySelectorAll('.station-marker-wrap,.station-cluster')]
      .map(e => { const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    const pts = j.trains.map(t => { const q = m.latLngToContainerPoint([t.lat, t.lon]); return { ...t, x: q.x + rc.left, y: q.y + rc.top }; });
    const M = { top: 170, bottom: 170, left: 60, right: 60, ...margin };
    const inView = t => t.x > rc.left + M.left && t.x < rc.right - M.right && t.y > rc.top + M.top && t.y < rc.bottom - M.bottom;
    const clear = t => stations.every(s => Math.hypot(s.x - t.x, s.y - t.y) > gap) && pts.every(o => o === t || Math.hypot(o.x - t.x, o.y - t.y) > gap + 6);
    const passenger = t => /^[129][A-Z]\d\d$/.test(t.name || '') && !/SIDINGS|DEPOT|CARRIAGE|SDGS|T\.?M\.?D/i.test(`${t.origin} ${t.destination}`);
    const cands = pts.filter(t => inView(t) && clear(t) && passenger(t) && !t.cancelled && t.delay_minutes != null
      && t.delay_minutes >= minDelay && t.delay_minutes <= maxDelay);
    cands.sort((a, b) => (b.id === id) - (a.id === id) || b.delay_minutes - a.delay_minutes);
    return cands[0] || null;
  }, { minDelay, maxDelay, km, margin, gap, id });
}

// A moving aircraft marker near the middle of the map, by its drawn title
// ("CALLSIGN · TYPE").
async function pickPlane(page, { re = 'A3|B7|A2|E1|E2|B3', prefer = '', margin = {}, gap = 60, all = false } = {}) {
  return page.evaluate(({ re, prefer, margin, gap, all }) => {
    const rc = document.getElementById('map').getBoundingClientRect();
    const M = { top: 170, bottom: 200, left: 50, right: 60, ...margin };
    const cx = rc.left + rc.width / 2, cy = rc.top + rc.height / 2;
    const every = [...document.querySelectorAll('.aerial-marker-wrap,.airport-marker-wrap')].map(e => { const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    const rows = [...document.querySelectorAll('.aerial-marker-wrap')].map(e => {
      const r = e.getBoundingClientRect(); const t = e.querySelector('[title]')?.getAttribute('title') || '';
      return { title: t, x: r.x + r.width / 2, y: r.y + r.height / 2, stale: !!e.querySelector('.is-stale') };
    }).filter(m => !m.stale && new RegExp(` · (${re})`).test(m.title)
      && m.x > rc.left + M.left && m.x < rc.right - M.right && m.y > rc.top + M.top && m.y < rc.bottom - M.bottom
      && every.filter(o => Math.hypot(o.x - m.x, o.y - m.y) < gap).length <= 1);
    const score = m => Math.hypot(m.x - cx, m.y - cy) - (prefer && new RegExp(prefer).test(m.title) ? 10000 : 0);
    rows.sort((a, b) => score(a) - score(b));
    return all ? rows : (rows[0] || null);
  }, { re, prefer, margin, gap, all });
}

// Busy places to look for a late passenger train worth showing.
const HUBS = [
  ['south-east London', 51.47, -0.03], ['south London', 51.45, -0.12], ['Clapham Junction', 51.464, -0.17],
  ['Stratford', 51.54, 0.0], ['Birmingham', 52.48, -1.9], ['Manchester', 53.47, -2.24], ['Leeds', 53.79, -1.55], ['Glasgow', 55.86, -4.25],
];
async function findLateTrain(page, { minDelay = 4, maxDelay = 25 } = {}) {
  return page.evaluate(async ({ HUBS, minDelay, maxDelay }) => {
    for (const [name, lat, lon] of HUBS) {
      const j = await (await fetch(`/api/trains/near?lat=${lat}&lon=${lon}&km=12`, { cache: 'no-store' })).json();
      const ok = j.trains.filter(t => /^[12][A-Z]\d\d$/.test(t.name || '') && !t.cancelled && t.delay_minutes >= minDelay && t.delay_minutes <= maxDelay
        && !/SIDINGS|DEPOT|CARRIAGE|SDGS/i.test(`${t.origin} ${t.destination}`));
      ok.sort((a, b) => b.delay_minutes - a.delay_minutes);
      if (ok.length) return { hub: name, ...ok[0] };
    }
    return null;
  }, { HUBS, minDelay, maxDelay });
}

module.exports = { pickTrain, pickPlane, findLateTrain };
