// Video 5: "Roads, floods and closures near you".
// Roads layer nationally -> zoom to a place where closures are drawn along
// the road by severity -> tap one -> then Floods on and tap a live warning.
'use strict';


module.exports = async function roads(rec, shape) {
  const v = shape === 'vertical';
  const page = rec.page;
  const z = 13;
  // Pick a National Highways closure with a drawn line, from the live feed.
  await rec.goto(`/?lat=54.2&lon=-2.4&zoom=6&layer=road`, 12000);
  const best = await page.evaluate(() => {
    const rows = [...window.__acts.values()].filter(a => a.source === 'National Highways' && Array.isArray(a.details?.line) && a.details.line.length >= 2);
    const len = l => l.reduce((s, p, i) => i ? s + Math.hypot(p[0] - l[i - 1][0], (p[1] - l[i - 1][1]) * .6) : 0, 0);
    const score = a => (/closed|closure/i.test(`${a.name} ${a.subtitle}`) ? 2 : 0) - (/planned/i.test(`${a.name} ${a.subtitle}`) ? 3 : 0) + Math.min(len(a.details.line) * 40, 3)
      + rows.filter(o => Math.hypot(o.lat - a.lat, o.lon - a.lon) < .15).length * .3;
    rows.sort((x, y) => score(y) - score(x));
    const a = rows[0]; if (!a) return null;
    const mid = a.details.line[Math.floor(a.details.line.length / 2)];
    return { id: a.id, name: a.name, subtitle: a.subtitle, lat: mid[0], lon: mid[1], mlat: a.lat, mlon: a.lon, n: rows.length };
  });
  if (!best) throw new Error('no National Highways events with a road line right now');
  // Roadside camera stills: their reuse terms for social video are unconfirmed.
  // The "tap Trains, Buses or Aircraft" tip is noise once Roads is turned off.
  // Roadside camera stills (TfL JamCams and others): reuse terms unclear, never shown.
  await rec.hide('.detail-panel img, .detail-panel figure, #detail-photo, #empty-map-hint');
  rec.fact(`road event: ${best.name} · ${best.subtitle} (${best.id}); ${best.n} NH events with lines`);
  const flood = await page.evaluate(async () => {
    const r = await fetch('/floods-now'); const t = await r.text(); return /(\d+) flood (alert|warning)s? in force/.exec(t)?.[0] || '';
  });
  rec.fact(`floods: ${flood}`);

  if (!v) await page.locator('#workspace-collapse').click().catch(() => {});
  await rec.wait(4000);
  await rec.start();
  rec.mark('national');
  await rec.wait(3200);
  rec.mark('zoom');
  await rec.zoomSteps(best.mlat - (v ? 0.012 : 0), best.mlon + (v ? 0 : 0.03), z, 1300);
  rec.mark('lines');
  await rec.wait(3000);

  // Tap the chosen closure, at the middle of its drawn line.
  // Tap its marker on the map (the marker the site drew at the event's position).
  const hit = await page.evaluate(([lat, lon]) => {
    let best = null;
    window.__map.eachLayer(l => { if (!l.getLatLng || !l._icon) return; const p = l.getLatLng(); const d = Math.hypot(p.lat - lat, p.lng - lon);
      if (d < 0.002 && (!best || d < best.d)) { const r = l._icon.getBoundingClientRect(); best = { d, x: r.x + r.width / 2, y: r.y + r.height / 2 }; } });
    return best;
  }, [best.mlat, best.mlon]);
  rec.fact(`marker for chosen event: ${hit ? 'found' : 'not found'}`);
  if (hit) {
    rec.mark('tap');
    await rec.tap(hit.x, hit.y);
    await page.waitForSelector('.detail-panel.has-selection', { timeout: 8000 }).catch(() => {});
    // A raw feed field name ("laneClosures") shows as a description on some
    // National Highways events (reported as a bug): hide that one box.
    await page.evaluate(() => document.querySelectorAll('.detail-panel *').forEach(e => { if (e.children.length === 0 && /^[a-z]+[A-Z][a-zA-Z]+$/.test(e.textContent.trim())) (e.closest('p,div') || e).style.display = 'none'; }));
    rec.mark('detail');
    await rec.wait(4500);
    rec.fact(`road detail: ${(await page.$eval('.detail-panel', e => e.innerText.slice(0, 700))).replace(/\s+/g, ' ')}`);
    await rec.tapLocator(page.locator('#detail-close')).catch(() => {});
    await rec.wait(800);
  }

  // Floods: zoom out, switch Floods on, and open a warning if one is in force.
  rec.mark('floods');
  await page.evaluate(() => { window.__map.setView([52.4, -1.5], 7, { animate: true }); });
  await rec.wait(1200);
  // Roads off first, or the flood marker is grouped into road clusters.
  await rec.tapLocator(page.locator('[data-layer-chip="road"]'));
  await rec.wait(600);
  await rec.tapLocator(page.locator('[data-layer-chip="flood"]'));
  await page.waitForFunction(() => [...window.__acts.values()].some(a => a.type === 'flood'), null, { timeout: 12000 }).catch(() => {});
  await rec.wait(1500);
  const f = await page.evaluate(() => {
    const w = [...window.__acts.values()].filter(a => a.type === 'flood' && Number.isFinite(a.lat));
    if (w[0]) return { lat: w[0].lat, lon: w[0].lon, name: w[0].name };
    let hit = null;
    window.__map.eachLayer(l => { if (!hit && l.getLatLng && l._icon && l._icon.innerHTML.includes('M2 9c2.5')) { const p = l.getLatLng(); hit = { lat: p.lat, lon: p.lng, name: 'marker' }; } });
    return hit;
  });
  if (f) {
    rec.mark('floodzoom');
    await rec.zoomSteps(f.lat - (v ? 0.03 : 0), f.lon, 10, 1300);
    await rec.wait(1000);
    // Not tapped: the site's panel headline overstates an EA flood *alert* as
    // "Flood warning ... Act now" (reported as a bug). Show the marker only.
    await rec.wait(3500);
  } else {
    rec.fact('no flood marker on the map');
  }
  rec.mark('end');
};
