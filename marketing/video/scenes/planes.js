// Video 2: "What's that plane overhead?".
// Aircraft layer over the UK -> zoom to the Heathrow area -> tap an airliner
// -> route, altitude, speed. Then scenes/planes-share.js records its share page.
'use strict';
const { pickPlane } = require('../lib/pick');

module.exports = async function planes(rec, shape) {
  const v = shape === 'vertical';
  const page = rec.page;
  await rec.goto(`/?lat=${v ? 54.0 : 54.1}&lon=${v ? -2.4 : -2.0}&zoom=6&layer=aircraft`, 10000);
  if (!v) await page.locator('#workspace-collapse').click().catch(() => {});
  // Planespotters thumbnails: the photographer's work under the Planespotters
  // terms, and blocked from the recording machine. Keep them out of the videos.
  await rec.hide('.detail-photo');
  await rec.wait(1500);
  const n = await page.$$eval('.aerial-marker-wrap', e => e.length);
  rec.fact(`aircraft markers in national view: ${n}`);
  if (n < 40) throw new Error(`only ${n} aircraft on the map: try later`);

  await rec.start();
  rec.mark('national');
  await rec.wait(3200);
  rec.mark('zoom');
  await rec.zoomSteps(51.62, v ? -0.75 : -0.6, 9, 1000);
  rec.mark('busy');
  await rec.wait(2000);

  // An airliner clear of other markers, airborne above 4,000 ft, whose
  // published route touches a UK airport (EG..). After the tap, the route on
  // screen must agree with where it usually flies; if not, close and try the
  // next one. Checked against the live feed, never assumed.
  const big = /A38|747|787|777|A35|A34|A33|767/;
  const airliner = /A3|A2|7[0-9]7|E1|E2|E-?J|CRJ/;
  // Candidates come from the live feed: airborne above 8,000 ft, a named
  // airline, airliner type; big jets and those nearest the view first.
  const feed = await page.evaluate(async () => {
    const c = window.__map.getCenter();
    const j = await (await fetch(`/api/aircraft/nearby?lat=${c.lat}&lon=${c.lng}&radius_miles=60`)).json();
    return { c: [c.lat, c.lng], rows: (j.activities || []).map(a => ({ id: a.id, name: a.name, lat: a.lat, lon: a.lon, alt: a.altitude_ft,
      ground: /ground/i.test(a.status || ''), op: a.operator || '', type: `${a.aircraft_model || ''} ${a.aircraft_type_code || ''}` })) };
  });
  const why = {};
  const no = (k) => { why[k] = (why[k] || 0) + 1; return false; };
  const cands = feed.rows.filter(f => (f.ground || !(Number(f.alt) > 8000)) ? no('low or on ground')
    : (!f.op || /military|special|unknown/i.test(f.op)) ? no('no airline')
    : !airliner.test(f.type) ? no('not an airliner') : true);
  const dist = f => Math.hypot(f.lat - feed.c[0], (f.lon - feed.c[1]) * 0.62);
  cands.sort((x, y) => (big.test(y.type) - big.test(x.type)) || dist(x) - dist(y));
  console.log(`  ${feed.rows.length} in feed, ${cands.length} candidates: ${JSON.stringify(why)}`);
  let p = null, info = null, text = '';
  for (const f of cands.slice(0, 14)) {
    if (text) break;
    const route = await page.evaluate(async id => (await (await fetch(`/api/activity/${encodeURIComponent(id)}/flight-route`)).json()).route || null, f.id);
    if (!route || ![route.origin?.icao, route.destination?.icao].some(c => /^EG/.test(c || ''))) { console.log(`  ${f.name}: no UK route`); continue; }
    // Glide over to it, one zoom level closer so neighbours spread out, with
    // the plane where the detail panel will not cover it.
    const target = v ? { x: 216, y: 330 } : { x: 450, y: 360 };
    rec.mark('glide');
    await page.evaluate(([lat, lon, tx, ty]) => {
      const m = window.__map, size = m.getSize(), z = 10;
      const pt = m.project([lat, lon], z).subtract([tx - size.x / 2, ty - size.y / 2]);
      m.flyTo(m.unproject(pt, z), z, { duration: 1.4, easeLinearity: 0.25 });
    }, [f.lat, f.lon, target.x, target.y]);
    await rec.wait(2000);
    const rows = await pickPlane(page, { re: '.', all: true, gap: 0, margin: {} });
    const mine = rows.find(r => r.title.split(' · ')[0] === f.name);
    if (!mine) { console.log(`  ${f.name}: marker not found`); continue; }
    const clear = await pickPlane(page, { re: '.', all: true, gap: 40, margin: {} });
    if (!clear.some(r => r.title === mine.title)) { console.log(`  ${f.name}: too crowded`); continue; }
    p = mine; info = { ...f, route };
    const here = p;
    rec.mark('tap');
    await rec.tap(here.x, here.y);
    await page.waitForSelector('.detail-panel.has-selection', { timeout: 8000 }).catch(() => {});
    await page.mouse.move(5, 5).catch(() => {});
    rec.mark('detail');
    await rec.wait(4200);
    const t = (await page.$eval('.detail-panel', e => e.innerText.slice(0, 1200))).replace(/\s+/g, ' ');
    const shown = [...t.matchAll(/\(([A-Z]{3})\)/g)].map(m => m[1]).slice(0, 2).join('-');
    const usual = (/flying ([A-Z]{3}) to ([A-Z]{3})/.exec(t) || []).slice(1).join('-');
    const ok = t.includes(p.title.split(' · ')[0]) && shown && (!usual || usual === shown);
    rec.fact(`try ${p.title}: shown ${shown || 'none'}, usually ${usual || 'unknown'} -> ${ok ? 'use' : 'skip'}`);
    if (ok) { text = t; break; }
    await page.locator('#detail-close').click().catch(() => {});
    await rec.wait(1200);
  }
  if (!text) throw new Error('no aircraft with a consistent route: try later');
  rec.fact(`tapped ${p.title} at ${info.alt} ft (${info.id}); panel: ${text}`);
  rec.mark('facts');
  await rec.scrollEl('.detail-panel', v ? 360 : 260, 1600);
  await rec.wait(3000);

  // The share page is recorded as its own clip (scenes/planes-share.js).
  rec.fact(`share id: ${info.id}`);
  rec.mark('end');
};
