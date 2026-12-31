const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const { served } = require('./support/served');

const read = (file) => fs.readFileSync(path.resolve(__dirname, '..', 'app/static', file));

async function open(page, feed, query = 'test=1', youtube = null) {
  // A clock the test moves on, so each pick is "40 seconds later".
  await page.addInitScript(() => { window.__now = Date.parse('2026-12-14T12:00:00Z'); Date.now = () => window.__now; });
  await page.route(`**/tv?${query}`, (r) => r.fulfill({ contentType: 'text/html', body: read('tv.html') }));
  await page.route('**/static/tv.js*', (r) => r.fulfill({ contentType: 'text/javascript', body: served('tv.js') }));
  await page.route('**/static/tv.css*', (r) => r.fulfill({ contentType: 'text/css', body: served('tv.css') }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: read('vendor/leaflet/leaflet.js') }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: read('vendor/leaflet/leaflet.css') }));
  await page.route('**/api/**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ scenes: [], lines: [], rows: [] }) }));
  if (feed) await page.route('**/api/tv', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(feed) }));
  if (youtube) await page.route('**/api/tv/youtube', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(youtube) }));
  await page.route(/tile\.openstreetmap\.org/, (r) => r.fulfill({ status: 404, body: '' }));
  await page.goto(`/tv?${query}`);
  await page.waitForFunction(() => window.tvTest);
}

function scenes() {
  const out = [];
  const add = (n, kind, extra) => { for (let i = 0; i < n; i += 1) out.push({ key: `${kind}:${i}`, kind, lat: 52, lon: -1, zoom: 8, ...extra(i) }); };
  add(6, 'planes', () => ({ news: true, score: 80 }));          // a busy sky: six "news" planes
  add(3, 'trains', (i) => ({ news: i === 0, score: 60 - i * 10 }));
  add(10, 'data', (i) => ({ card: true, score: 49 - i }));
  add(2, 'fact', (i) => ({ card: true, score: 40 - i }));        // "Did you know?": one every ten minutes at most
  add(4, 'roads', (i) => ({ road: true, score: 45 - i }));
  add(2, 'buses', () => ({ score: 20 }));
  return out;
}

test('the next story\'s card comes in while the map is still flying there, not long after', async ({ page }) => {
  await open(page);
  const t = await page.evaluate(() => new Promise((done) => {
    window.tvTest.view(51.5, -0.1, 9);
    window.tvTest.use([{ key: 'far:1', kind: 'trains', lat: 57.15, lon: -2.1, zoom: 9, score: 90, why: 'Into Aberdeen', stats: [], list: [] }]);
    const card = document.getElementById('scene');
    const start = performance.now();
    let out = null;
    new MutationObserver(() => {
      if (card.classList.contains('out')) out = performance.now() - start;
      else done({ out, back: performance.now() - start, why: document.getElementById('why').textContent });
    }).observe(card, { attributes: true, attributeFilter: ['class'] });
    window.tvTest.next();
  }));
  // Gone at once, back with the new story under 3 seconds later: the longest
  // flight is 4 seconds, and the card used to wait for the whole of it.
  expect(t.out).toBeLessThan(50);
  expect(t.back).toBeLessThan(3000);
  expect(t.why).toBe('Into Aberdeen');
});

test('the TV shows every scene in turn, not the same best few on a loop', async ({ page }) => {
  await open(page);
  const picked = await page.evaluate((list) => {
    window.tvTest.use(list);
    const keys = [];
    for (let i = 0; i < 60; i += 1) { window.__now += 40000; keys.push(window.tvTest.pick().key); }
    return keys;
  }, scenes());
  const first40 = new Set(picked.slice(0, 40));
  expect(first40.size).toBe(27);                                    // all of them within the first forty turns
  const kinds = picked.map((k) => k.split(':')[0]);
  expect(kinds.filter((k) => k === 'planes').length).toBeLessThanOrEqual(14);   // six news planes do not take over
  for (let i = 1; i < kinds.length; i += 1) expect(kinds[i]).not.toBe(kinds[i - 1]);   // never the same kind twice running
  for (let i = 3; i < kinds.length; i += 1) expect(kinds.slice(i - 3, i + 1).filter((k) => k === 'roads').length).toBeLessThanOrEqual(1);   // roads never crowd in
  expect(kinds.filter((k) => k === 'roads').length).toBeGreaterThan(0);                                 // but still get a turn
  const counts = picked.reduce((m, k) => m.set(k, (m.get(k) || 0) + 1), new Map());
  expect(Math.max(...counts.values())).toBeLessThanOrEqual(4);
});

test('while the server restarts the map keeps its last dots and says it is reconnecting', async ({ page }) => {
  let down = false;
  const rows = Array.from({ length: 30 }, (_, i) => ['t', 52 + (i % 6) * 0.05, -1 + Math.floor(i / 6) * 0.05, i % 3 ? 0 : 8]);
  await open(page);
  await page.route('**/api/tv/positions*', (r) => (down ? r.fulfill({ status: 502, body: 'Bad gateway' })
    : r.fulfill({ contentType: 'application/json', body: JSON.stringify({ rows }) })));
  await page.evaluate(() => window.tvTest.use([{ key: 'trains:x', kind: 'trains', lat: 52.1, lon: -0.9, zoom: 10, layers: 't', score: 50 }]));
  await page.evaluate(() => window.tvTest.positions());
  await expect.poll(() => page.evaluate(() => window.tvTest.dots())).toBe(30);
  await expect(page.locator('#offline')).toBeHidden();
  down = true;
  await page.evaluate(() => { window.tvTest.bare(); window.tvTest.positions(); });   // a road scene before cleared the dots
  await page.waitForTimeout(2600);                                   // the first retry fails too
  await expect(page.locator('#offline')).toBeVisible();
  expect(await page.evaluate(() => window.tvTest.dots())).toBe(30);  // never a bare map
  down = false;
  await page.evaluate(() => window.tvTest.positions());
  await expect(page.locator('#offline')).toBeHidden();
});

test('a number too wide for its box is made smaller, never cut off', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page, { scenes: [{
    key: 'fact:longest', kind: 'fact', card: true, stay: true, lat: 54, lon: -2, zoom: 5.6, layers: 't', kicker: 'Did you know?',
    why: 'The longest train journey you can make in Britain today without changing is London Euston to Inverness: 11h 35m.',
    stats: [{ value: '11h 35m', label: 'the longest train journey today' }, { value: '1,263', label: 'trains' }, { value: '12,345 km', label: 'run today' }],
  }], lines: [] });
  await expect(page.locator('#stats .stat b').first()).toHaveText('11h 35m');
  const cut = await page.$$eval('#stats .stat b', (bs) => bs.filter((b) => b.scrollWidth > b.clientWidth).map((b) => b.textContent));
  expect(cut).toEqual([]);
});

test("a board after a photo scene keeps all its departures, not just the first", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const rows = await page.evaluate(() => {
    // The plane or camera scene before left its photo up.
    const img = document.getElementById('photo-img');
    img.src = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400"/>');
    img.style.height = '400px';
    document.getElementById('photo').hidden = false;
    const list = Array.from({ length: 7 }, (_, i) => ({ main: `21:${30 + i}  Chester`, sub: i ? 'Platform 2 · TfW Rail'
      : 'Platform 2 · TfW Rail · calls at Newport (South Wales), Cwmbran, Pontypool and New Inn, Abergavenny, Hereford, Leominster…' }));
    const board = { key: 'board:CDF', kind: 'board', card: true, kicker: 'Departures', why: 'Next trains from Cardiff Central',
      stats: [{ value: '1', label: 'of the next 7 running late' }], list_title: 'Departures', list };
    window.tvTest.fill(board);
    const after = document.querySelectorAll('#list .row').length;
    window.tvTest.fill(board);                                    // the same board with no photo about
    return [after, document.querySelectorAll('#list .row').length];
  });
  expect(rows[0]).toBe(rows[1]);                                  // the old photo costs no departures
  expect(rows[0]).toBeGreaterThanOrEqual(5);
  await expect(page.locator('#photo')).toBeHidden();
});

test('a QR code that cannot load leaves a clean gap, then comes back', async ({ page }) => {
  let up = false;
  await open(page);
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>';
  await page.route('**/api/tv/qr.svg*', (r) => (up ? r.fulfill({ contentType: 'image/svg+xml', body: svg }) : r.fulfill({ status: 502, body: '' })));
  await page.evaluate(() => window.tvTest.fill({ key: 'roads:x', kind: 'roads', kicker: 'Lane closure', why: 'M6 Toll northbound', stats: [], list: [] }));
  await expect.poll(() => page.$eval('#qr', (el) => getComputedStyle(el).visibility)).toBe('hidden');
  expect(await page.$eval('#qr-img', (el) => el.alt)).toBe('');                 // never words over the card
  up = true;
  await expect.poll(() => page.$eval('#qr', (el) => getComputedStyle(el).visibility), { timeout: 8000 }).toBe('visible');
});

test('a road problem past its end time is not shown, even from an old list', async ({ page }) => {
  await open(page);
  const keys = await page.evaluate(() => {
    const now = Date.now();
    window.tvTest.use([
      { key: 'roads:over', kind: 'roads', road: true, score: 70, until: new Date(now - 120000).toISOString() },
      { key: 'roads:on', kind: 'roads', road: true, score: 10, until: new Date(now + 3600000).toISOString() },
    ]);
    return [window.tvTest.pick().key];
  });
  expect(keys).toEqual(['roads:on']);
});

test('a "Did you know?" about a landmark rings it on the map and shows its photo', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const fact = { key: 'fact:ribblehead', kind: 'fact', card: true, score: 25, place: 'Ribblehead Viaduct', lat: 54.2104, lon: -2.3701,
    zoom: 12, layers: 'ta', kicker: 'Did you know?', why: 'Ribblehead Viaduct on the Settle–Carlisle line has 24 arches and opened in 1876.',
    stats: [], list: [], source: 'Network Rail', place_photo: 'ribblehead',
    marks: [{ lat: 54.2104, lon: -2.3701, label: 'Ribblehead Viaduct', tone: 'place' }] };
  await page.route('**/landmark.svg', (r) => r.fulfill({ contentType: 'image/svg+xml',
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400"><rect width="600" height="400" fill="#888"/></svg>' }));
  await open(page, { scenes: [fact] });
  // Asked for once the map has flown there, so after open()'s catch-all for /api.
  await page.route('**/api/tv/place-photo/ribblehead', (r) => r.fulfill({ contentType: 'application/json',
    body: JSON.stringify({ ok: true, url: '/landmark.svg', credit: 'Photo: A Walker · CC BY 2.0 · Wikimedia Commons' }) }));
  await expect(page.locator('.road-tag.place', { hasText: 'Ribblehead Viaduct' })).toBeVisible({ timeout: 10000 });
  await expect(page.locator('.road-pulse.place')).toHaveCount(1);
  await expect(page.locator('#photo')).toBeVisible();
  await expect(page.locator('#photo-credit')).toHaveText(/Wikimedia Commons/);
  // Close enough to see the viaduct in its dale, not a map of half of England.
  expect(await page.evaluate((f) => window.tvTest.frame(f), fact)).toBeGreaterThan(10);
  expect(await page.evaluate((f) => window.tvTest.frame({ ...f, marks: [] }), fact)).toBeLessThan(9);   // a region: the wider view
});

test('a long card label stays beside the QR code, never pushing the card down under it', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const tops = await page.evaluate(() => {
    const list = Array.from({ length: 7 }, (_, i) => ({ main: `21:${37 + i}  Chester`, sub: 'Platform 10 · TfW Rail' }));
    window.tvTest.fill({ key: 'board:LIV', kind: 'board', card: true, kicker: 'Departures · Liverpool Lime Street',
      why: 'Next trains from Liverpool Lime Street', stats: [{ value: '0', label: 'of the next 7 running late' }], list_title: 'Departures', list });
    const top = (id) => document.getElementById(id).getBoundingClientRect().top;
    return { kicker: top('kicker'), qr: top('qr'), rows: document.querySelectorAll('#list .row').length };
  });
  expect(Math.abs(tops.kicker - tops.qr)).toBeLessThan(20);
  expect(tops.rows).toBeGreaterThanOrEqual(5);
});

test('zoomed in, planes are drawn radar style: data block on a leader line, blocks never on top of each other', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const rows = [
    ['a', 51.47, -0.62, 90, 'm', 'RRR4521', 24000, 380, 0],
    ['a', 51.48, -0.60, 300, 'm', 'ASCOT12', 33000, 460, 1],      // close by: its block must go somewhere else
    ['a', 51.35, -0.15, 200, 'e', 'SHT7J', 3100, 160, -1],
  ];
  const blocks = await page.evaluate((r) => {
    window.tvTest.view(51.45, -0.4, 9.8);
    window.tvTest.planes(r);
    return [...document.querySelectorAll('.atc-block')].map((b) => {
      const box = b.getBoundingClientRect();
      return { text: b.innerText.replace(/\s+/g, ' '), box: [box.left, box.top, box.right, box.bottom] };
    });
  }, rows);
  expect(blocks.map((b) => b.text).sort()).toEqual(['ASCOT12 FL330↑ 460kt', 'RRR4521 FL240 380kt', 'SHT7J 3100ft↓ 160kt']);
  for (const [i, a] of blocks.entries()) {
    for (const b of blocks.slice(i + 1)) {
      const overlap = a.box[0] < b.box[2] && b.box[0] < a.box[2] && a.box[1] < b.box[3] && b.box[1] < a.box[3];
      expect(overlap, `${a.text} / ${b.text}`).toBe(false);
    }
  }
  // The whole country: small plain planes, no data blocks.
  const country = await page.evaluate((r) => { window.tvTest.view(54.3, -2.6, 6); window.tvTest.planes(r); return document.querySelectorAll('.atc-block').length; }, rows);
  expect(country).toBe(0);
});

test('an unidentified aircraft is a red "?" that says what it is, never a plane', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const rows = [['a', 51.47, -0.62, 0, 'u', '', null, null, 0], ['a', 51.35, -0.15, 200, 'm', 'RRR4521', 24000, 380, -1], ['a', 51.62, -0.3, 0, '', '', null, null, 0]];
  const look = (r, lat, lon, z) => page.evaluate(([rs, a, b, c]) => {
    window.tvTest.view(a, b, c); window.tvTest.planes(rs);
    const key = document.querySelector('#legend .unknown-key'), mark = document.querySelector('.unknown');
    return { marks: document.querySelectorAll('.unknown').length, planes: document.querySelectorAll('.plane').length, tag: [...document.querySelectorAll('.unknown-tag')].map((e) => e.innerText.replace(/\s+/g, ' ')),
      key: Boolean(key), size: mark && mark.getBoundingClientRect().width, colour: mark && getComputedStyle(mark).backgroundColor };
  }, [r, lat, lon, z]);
  await page.evaluate(() => window.tvTest.legend('ta'));
  const near = await look(rows, 51.45, -0.4, 9.8);
  expect(near).toMatchObject({ marks: 1, planes: 2, key: true, colour: 'rgb(215, 55, 47)' });
  expect(near.tag).toEqual(['Unidentified Military. Place is a guess']);
  // It turns up somewhere else: gone from here, not flown across the country.
  const moved = await look([['a', 51.3, -0.9, 0, 'u', '', null, null, 0]], 51.45, -0.4, 9.8);
  expect(moved.marks).toBe(1);
  // The whole country: smaller, no words beside it, but the key says what it is.
  const country = await look(rows, 54.3, -2.6, 6);
  expect(country).toMatchObject({ marks: 1, tag: [], key: true });
  expect(country.size).toBeLessThan(near.size);
  // None about: nothing in the key.
  expect(await look(rows.slice(1), 54.3, -2.6, 6)).toMatchObject({ marks: 0, key: false });
});

test('data blocks stay on the screen and keep clear of each other, even crowded at the edge', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  // A queue on the approach, the last ones near the right edge of the screen.
  const rows = [0, 1, 2, 3, 4, 5].map((i) => ['a', 51.15 + (i % 2) * 0.012, -0.05 + i * 0.075, 255, 'm', `EZY${10 + i}Q`, 1000 + i * 600, 135 + i * 10, -1]);
  const out = await page.evaluate((r) => {
    window.tvTest.view(51.15, -0.19, 10.2);
    window.tvTest.planes(r);
    const stage = document.querySelector('#map').getBoundingClientRect();
    return { stage: [stage.left, stage.top, stage.right, stage.bottom], blocks: [...document.querySelectorAll('.atc-block')].map((b) => {
      const box = b.getBoundingClientRect();
      return { text: b.innerText.split('\n')[0], box: [box.left, box.top, box.right, box.bottom] };
    }) };
  }, rows);
  expect(out.blocks.length).toBeGreaterThan(3);
  for (const [i, a] of out.blocks.entries()) {
    expect(a.box[2], `${a.text} off the right edge`).toBeLessThanOrEqual(out.stage[2]);
    expect(a.box[0], `${a.text} off the left edge`).toBeGreaterThanOrEqual(out.stage[0]);
    for (const b of out.blocks.slice(i + 1)) {
      const overlap = a.box[0] < b.box[2] + 2 && b.box[0] < a.box[2] + 2 && a.box[1] < b.box[3] + 2 && b.box[1] < a.box[3] + 2;
      expect(overlap, `${a.text} / ${b.text}`).toBe(false);
    }
  }
});

test('arrivals: each plane says when it lands in its own data block, with no fixed tags left over the approach', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const landing = { key: 'landings:Heathrow', kind: 'landings', card: true, score: 90, place: 'Heathrow', lat: 51.47, lon: -0.4543, zoom: 10.6,
    layers: 'a', kicker: 'Landing at Heathrow', why: '2 aircraft lining up to land at Heathrow', stats: [], list: [],
    marks: [{ lat: 51.47, lon: -0.2, label: 'BAW117 · 2 min', tone: 'air' }, { lat: 51.47, lon: -0.05, label: 'VIR4 · 4 min', tone: 'air' }],
    lines: [{ points: [[51.4775, -0.4614], [51.4775, -0.14]], colour: '#1a56db', tone: 'air', label: 'Runway 27L' }] };
  await open(page, { scenes: [landing] });
  await expect(page.locator('.road-tag.air', { hasText: 'Runway 27L' })).toBeVisible({ timeout: 10000 });
  // The runway's tag sits off the far end of the runway, clear of the approach and the planes on it.
  const side = await page.evaluate(() => {
    const tag = document.querySelector('.road-tag.air').getBoundingClientRect();
    const end = document.querySelector('.road-tag.air').parentElement.getBoundingClientRect();
    return { right: Math.round(tag.right), anchor: Math.round(end.left) };
  });
  expect(side.right).toBeLessThanOrEqual(side.anchor);
  expect(await page.locator('.road-pulse.air').count()).toBe(0);              // no rings left where the planes were
  // The approach is a flowing line of dots, not a glowing bar.
  expect(await page.locator('path.approach-flow').count()).toBe(1);
  expect(await page.locator('path.road-glow').count()).toBe(0);
  expect(await page.locator('.road-tag', { hasText: 'BAW117' }).count()).toBe(0);
  const blocks = await page.evaluate(() => {
    window.tvTest.view(51.47, -0.3, 10.6);
    window.tvTest.planes([['a', 51.47, -0.18, 270, '', 'BAW117', 3500, 160, -1], ['a', 51.47, -0.03, 270, '', 'VIR4', 4400, 175, -1],
      ['a', 51.6, -0.6, 90, '', 'EZY12', 9000, 250, 1]]);
    return [...document.querySelectorAll('.atc-block')].map((b) => [b.classList.contains('landing'), b.innerText.replace(/\s+/g, ' ')]).sort();
  });
  expect(blocks).toEqual([[false, 'EZY12 FL090↑ 250kt'], [true, 'BAW117 3500ft↓ 160kt Lands in 2 min'], [true, 'VIR4 4400ft↓ 175kt Lands in 4 min']]);
});

test('arrivals from the side: each plane on the glide path at its height, gliding on with each reading, the next to land counting down', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const at = Date.parse('2026-12-14T12:00:00Z') / 1000;
  const landing = { key: 'landings:Heathrow', kind: 'landings', card: true, place: 'Heathrow', lat: 51.47, lon: -0.4543, zoom: 10.6,
    kicker: 'Landing at Heathrow', why: '3 aircraft lining up', stats: [], list: [], chart: 'approach',
    marks: ['BAW117 · 3 min', 'VIR4 · 6 min', 'EZY12 · 8 min'].map((label) => ({ lat: 51.47, lon: -0.2, label, tone: 'air' })),
    profile: { runway: '27L and 27R', planes: [{ name: 'BAW117', km: 9, ft: 1500, at: at + 150 }, { name: 'VIR4', km: 20, ft: 3400, at: at + 330 },
      { name: 'EZY12', km: 28, ft: 5200, at: at + 470 }] } };
  const first = await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); return window.tvTest.profile(); }, landing);
  await expect(page.locator('#card-chart')).toBeVisible();
  await expect(page.locator('#card-chart')).toContainText('Runway 27L/27R');
  expect(first.map((p) => p.name)).toEqual(['BAW117', 'VIR4', 'EZY12']);
  expect(first.filter((p) => p.next).map((p) => p.name)).toEqual(['BAW117']);
  // Further out is further right and higher up (a smaller y).
  expect(first[0].x).toBeLessThan(first[1].x);
  expect(first[1].x).toBeLessThan(first[2].x);
  expect(first[0].y).toBeGreaterThan(first[1].y);
  expect(first[1].y).toBeGreaterThan(first[2].y);
  await expect(page.locator('.profile-planes .next .when')).toHaveText('3 min');
  // A new reading: BAW117 is down and gone, VIR4 closer in and lower; the next to land is now VIR4.
  const second = await page.evaluate(() => {
    window.tvTest.touchdowns([['a', 51.477, -0.47, 270, '', 'BAW117', 100, 130, -1]]);
    return window.tvTest.profile([['a', 51.47, -0.25, 270, '', 'VIR4', 2600, 160, -1], ['a', 51.47, -0.06, 270, '', 'EZY12', 5000, 200, -1]]);
  });
  expect(second.map((p) => p.name)).toEqual(['VIR4', 'EZY12']);
  expect(second.find((p) => p.next).name).toBe('VIR4');
  expect(second[0].x).toBeLessThan(first[1].x);
  expect(second[0].y).toBeGreaterThan(first[1].y);
  // A scene with no one in the last few miles draws no side view.
  const plain = await page.evaluate((s) => { window.tvTest.fill({ ...s, chart: undefined, profile: undefined }); return document.getElementById('card-chart').classList.contains('profile'); }, landing);
  expect(plain).toBe(false);
});

test('arrivals from the side: a plane carried on past the runway is not drawn back out on the approach', async ({ page }) => {
  // As seen at Stansted: landing on 22 (in from the north-east), RYR9EX last
  // read low a mile out, then reported 5.6 km out the far side, still 443 ft up.
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000);
  const landing = { key: 'landings:Stansted', kind: 'landings', card: true, place: 'Stansted', lat: 51.885, lon: 0.235, zoom: 10.6,
    kicker: 'Landing at Stansted', why: '3 aircraft lining up to land at Stansted', chart: 'approach', stats: [], list: [],
    marks: ['RYR9EX · 1 min', 'RYR16EW · 2 min'].map((label) => ({ lat: 51.9, lon: 0.26, label, tone: 'air' })),
    lines: [{ tone: 'air', label: 'Landing on runway 22', points: [[51.885, 0.235], [52.0319, 0.4492]] }],
    profile: { runway: '22', planes: [{ name: 'RYR9EX', km: 1.95, ft: 446, at: now + 30 }, { name: 'RYR16EW', km: 7.04, ft: 1346, at: now + 90 }] } };
  const first = await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); return window.tvTest.profile(); }, landing);
  const second = await page.evaluate(() => window.tvTest.profile([
    ['a', 51.8476, 0.1805, 231, '', 'RYR9EX', 443, 149, -1],     // past the runway, out the far side
    ['a', 51.9184, 0.2837, 222, '', 'RYR16EW', 1100, 147, -1]])); // 5 km out on the way in
  const where = (list, name) => list.find((p) => p.name === name);
  expect(where(second, 'RYR9EX').x).toBeLessThanOrEqual(where(first, 'RYR9EX').x);
  expect(where(second, 'RYR16EW').x).toBeLessThan(where(first, 'RYR16EW').x);
  expect(where(second, 'RYR9EX').x).toBeLessThan(where(second, 'RYR16EW').x);
});

// As seen at Heathrow: the story is a minute and a half old when it comes on. DAL1 was 8.5 km out in it and
// has landed since; AFR38SJ was behind it and is now next.
const heathrowQueue = (now) => ({ key: 'landings:Heathrow', kind: 'landings', place: 'Heathrow', lat: 51.47, lon: -0.4543, zoom: 10.6, layers: 'a', score: 50,
  kicker: 'Landing at Heathrow', why: '9 aircraft lining up to land at Heathrow', chart: 'approach', list_title: 'Next to land',
  stats: [{ value: '1 min', label: 'next touchdown', at: now + 5 }, { value: '9', label: 'on the way in' }, { value: '27L and 27R', label: 'runway in use' }],
  list: [['DAL1', 5], ['AFR38SJ', 12], ['DLH7LM', 100]].map(([n, t]) => ({ main: `${n}  Airbus A320`, sub: 'From JFK', value: '1 min', at: now + t })),
  marks: ['DAL1 · 1 min', 'AFR38SJ · 1 min', 'DLH7LM · 2 min'].map((label) => ({ lat: 51.47, lon: -0.33, label, tone: 'air' })),
  lines: [{ tone: 'air', label: 'Landing on runway 27L and 27R', points: [[51.47, -0.4543], [51.47, -0.13704]] }],
  profile: { runway: '27L and 27R', planes: [{ name: 'DAL1', km: 8.5, ft: 1400, at: now + 5 }, { name: 'AFR38SJ', km: 13, ft: 2200, at: now + 12 }, { name: 'DLH7LM', km: 22, ft: 3500, at: now + 100 }] } });
const HEATHROW_NOW = [['a', 51.465, -0.3753, 270, '', 'AFR38SJ', 900, 140, -1], ['a', 51.465, -0.2263, 270, '', 'DLH7LM', 2700, 160, -1]];   // 5.5 km and 15.8 km out

test('arrivals from the side: a plane that landed before the story came on is not left miles out, marked "Landing"', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.route('**/api/tv/positions**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ rows: HEATHROW_NOW }) }));
  const now = await page.evaluate(() => Date.now() / 1000);
  const story = heathrowQueue(now);
  story.list[1].sub = '13 km out';
  await page.evaluate((s) => { window.tvTest.use([s]); window.tvTest.next(); }, story);
  await expect(page.locator('#why')).toHaveText('8 aircraft lining up to land at Heathrow', { timeout: 15000 });
  await expect(page.locator('#stats .stat').nth(1).locator('b')).toHaveText('8');
  const planes = await page.evaluate(() => window.tvTest.profile());
  expect(planes.map((p) => p.name)).toEqual(['AFR38SJ', 'DLH7LM']);
  expect(planes.filter((p) => p.next).map((p) => p.name)).toEqual(['AFR38SJ']);
  // Its story time is up, but it is still three miles out: its countdown runs from where it is.
  expect(planes[0].when).toBe('0:55');
  await expect(page.locator('#list .row').first()).toContainText('AFR38SJ');
  await expect(page.locator('#list .row').first().locator('small')).toHaveText('5 km out');
  await expect(page.locator('#list .row').first().locator('b')).toHaveText('0:55');
  await expect(page.locator('#stats .stat').first().locator('b')).toHaveText('0:55');
  await expect(page.locator('#scene')).not.toContainText('DAL1');
  await expect(page.locator('#touchdown')).toBeHidden();                     // it was not watched landing: no banner
});

test('arrivals from the side: one flown on past the airport from an old reading has landed, and one at 9,000 ft is not "Landing"', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000);
  const story = heathrowQueue(now);
  story.list.unshift({ main: 'ACA860  Boeing 777-300ER', sub: 'From YVR', value: '1 min', at: now + 10 });
  const past = ['a', 51.465, -0.53, 270, '', 'DAL1', 2100, 153, -1], stack = ['a', 51.33, -0.27, 330, '', 'ACA860', 9000, 270, 0];
  const after = await page.evaluate(([s, rows]) => { window.tvTest.scene(s); const queue = window.tvTest.queue(rows, s); window.tvTest.fill(s); return { queue, side: window.tvTest.profile(), stack: s.list.find((row) => row.main.startsWith('ACA860')).at - Date.now() / 1000 }; },
    [story, [past, stack, ...HEATHROW_NOW]]);
  expect(after.queue).toEqual(['AFR38SJ', 'DLH7LM', 'ACA860']);
  expect(after.side.map((p) => [p.name, p.next])).toEqual([['AFR38SJ', true], ['DLH7LM', false]]);
  expect(Math.round(after.stack / 60)).toBe(8);            // 9,000 ft to lose at 1,200 ft a minute (its row may not fit the card)
  // Going round is not landing: past the airport and climbing, it stays in the queue.
  const again = await page.evaluate(([s, rows]) => { window.tvTest.scene(s); return window.tvTest.queue(rows, s); },
    [heathrowQueue(now), [[...past.slice(0, 8), 1], ...HEATHROW_NOW]]);
  expect(again).toContain('DAL1');
});

test('arrivals from the side: planes that join the queue while the story is on come in, and the side view is never left empty', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000), asked = [];
  // The story was made with none of these on final; now BAW2X is, then it is down and nobody else is.
  const fresh = (names, final) => { const q = heathrowQueue(now);
    q.list = names.map(([n, t]) => ({ main: `${n}  Airbus A380`, sub: 'From SFO', value: '1 min', at: now + t }));
    q.marks = names.map(([n]) => ({ lat: 51.47, lon: -0.33, label: `${n} · 1 min`, tone: 'air' }));
    q.stats[1].value = String(names.length); q.why = `${names.length} aircraft lining up to land at Heathrow`;
    if (final.length) q.profile.planes = final.map(([n, km, ft, t]) => ({ name: n, km, ft, at: now + t })); else { delete q.profile; delete q.chart; }
    return q; };
  const baw = ['a', 51.465, -0.3, 270, '', 'BAW2X', 1900, 150, -1], ewg = ['a', 51.6, 0.0, 180, '', 'EWG6K', 3900, 200, -1], dal = ['a', 51.4, 0.1, 270, '', 'DAL36', 3800, 200, -1];
  let answer = { rows: [baw, ewg, dal], story: fresh([['BAW2X', 120], ['EWG6K', 300], ['DAL36', 400]], [['BAW2X', 10.7, 1900, 120]]) };
  await page.route('**/api/tv/positions**', (r) => { asked.push(new URL(r.request().url()).searchParams.get('landing')); return r.fulfill({ contentType: 'application/json', body: JSON.stringify(answer) }); });
  const story = fresh([['EWG6K', 300], ['DAL36', 400]], []);
  await page.evaluate((s) => { window.tvTest.use([s]); window.tvTest.next(); }, story);
  await expect(page.locator('#why')).toHaveText('3 aircraft lining up to land at Heathrow', { timeout: 15000 });
  await expect(page.locator('#list .row').first()).toContainText('BAW2X');
  await expect.poll(() => page.evaluate(() => window.tvTest.profile().map((p) => p.name))).toEqual(['BAW2X']);
  expect(asked).toContain('Heathrow');
  await expect(page.locator('#card-chart')).toBeVisible();
  // One more joins on final: it comes in beside BAW2X, whose drawing is the same one, moved on.
  await page.evaluate(() => { document.querySelector('.profile-planes g').dataset.kept = 'yes'; });
  const dalFinal = ['a', 51.465, -0.1, 270, '', 'DAL36', 3600, 170, -1];
  answer = { rows: [baw, dalFinal, ewg], story: fresh([['BAW2X', 110], ['DAL36', 290], ['EWG6K', 300], ['AFR1', 500]], [['BAW2X', 10.7, 1900, 110], ['DAL36', 24.6, 3600, 290]]) };
  await expect(page.locator('#why')).toHaveText('4 aircraft lining up to land at Heathrow', { timeout: 15000 });
  await expect(page.locator('#stats .stat').nth(1).locator('b')).toHaveText('4');
  await expect.poll(() => page.evaluate(() => window.tvTest.profile().map((p) => p.name).sort())).toEqual(['BAW2X', 'DAL36']);
  expect(await page.evaluate(() => document.querySelector('.profile-planes g').dataset.kept)).toBe('yes');
  // Nobody on final: no empty side view, the list has its room.
  answer = { rows: [ewg], story: fresh([['EWG6K', 200], ['AFR1', 400]], []) };
  await expect(page.locator('#card-chart')).toBeHidden({ timeout: 15000 });
  await expect(page.locator('#list .row')).toHaveCount(2);
});

test('arrivals from the side: a plane whose last reading on the runway has no height has landed', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000);
  const run = (rows) => page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [rows, scene]);
  const scene = heathrowQueue(now), dal = (lon, ft) => [['a', 51.465, lon, 270, '', 'DAL1', ft, 125, -1], ...HEATHROW_NOW];
  await page.evaluate((s) => window.tvTest.scene(s), scene);
  expect(await run(dal(-0.39, 700))).toEqual([]);
  expect(await run(dal(-0.439, null))).toEqual(['DAL1']);                    // 1.1 km from the middle of the airport: on the runway
  // Further out, no height is a gap in its readings; gone after that, it was last known low.
  await page.evaluate((s) => window.tvTest.scene(s), scene);
  expect(await run(dal(-0.39, 700))).toEqual([]);
  expect(await run(dal(-0.40, null))).toEqual([]);
  expect(await run(HEATHROW_NOW)).toEqual(['DAL1']);
  // No planes at all is a gap in the feed: the queue stays.
  expect(await page.evaluate((s) => { window.tvTest.scene(s); return window.tvTest.queue([], s); }, scene)).toEqual(['DAL1', 'AFR38SJ', 'DLH7LM']);
  expect(await page.evaluate(([r, s]) => window.tvTest.queue(r, s), [HEATHROW_NOW, scene])).toEqual(['AFR38SJ', 'DLH7LM']);
});

test('arrivals from the side, crowded: no name over the title, another name or a plane; a landing moves the card on to the next plane', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000);            // the page's clock, which the countdowns tick by
  // As seen live: three planes nose to tail in the last two miles, and one high up under the title.
  const landing = { key: 'landings:Heathrow', kind: 'landings', card: true, place: 'Heathrow', lat: 51.47, lon: -0.4543, zoom: 10.6,
    kicker: 'Landing at Heathrow', why: '14 aircraft lining up to land at Heathrow', chart: 'approach',
    stats: [{ value: '1 min', label: 'next touchdown', at: now + 20 }, { value: '14', label: 'on the way in' }, { value: '09L and 09R', label: 'runway in use' }],
    list_title: 'Next to land',
    list: [{ main: 'SAS527  Airbus A320neo', sub: 'From ARN', value: '1 min', at: now + 20 }, { main: 'BAW439M  Airbus A319', sub: 'From AMS', value: '1 min', at: now + 60 },
      { main: 'BAW715  Airbus A320', sub: 'British Airways', value: '2 min', at: now + 400 }, { main: 'BAW481B  Airbus A320', value: '4 min', at: now + 600 }],
    marks: ['SAS527 · 1 min', 'BAW439M · 1 min', 'BAW715 · 2 min', 'BAW481B · 4 min'].map((label) => ({ lat: 51.47, lon: -0.6, label, tone: 'air' })),
    lines: [{ tone: 'air', label: 'Landing on runway 09L and 09R', points: [[51.47, -0.4543], [51.47, -0.77]] }],
    profile: { runway: '09L and 09R', planes: [{ name: 'SAS527', km: 1.4, ft: 600, at: now + 20 }, { name: 'BAW439M', km: 2.2, ft: 1050, at: now + 60 },
      { name: 'BAW715', km: 3.98, ft: 1400, at: now + 400 }, { name: 'BAW481B', km: 19, ft: 6800, at: now + 600 }] } };
  const planes = await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); return window.tvTest.profile(); }, landing);
  const hit = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
  const shown = planes.filter((p) => p.label);
  expect(shown.map((p) => p.name)).toEqual(expect.arrayContaining(['SAS527', 'BAW481B']));    // the next to land, and the high one (beside it, not on the title)
  for (const p of shown) {
    expect(hit(p.label, [0, 0, 360, 28])).toBe(false);
    for (const q of planes) if (q !== p) expect(hit(p.label, [q.x - 18, q.y - 10, q.x + 26, q.y + 8])).toBe(false);
    for (const q of shown) if (q !== p) expect(hit(p.label, q.label)).toBe(false);
  }
  // SAS527 lands. With the side view there is room for one row: it is the next plane's, not "Landed".
  await page.evaluate((s) => {
    window.tvTest.touchdowns([['a', 51.4648, -0.52, 90, '', 'SAS527', 600, 140, -1]], s);
    window.tvTest.touchdowns([['a', 51.4648, -0.46, 90, '', 'SAS527', 0, 100, 0]], s);
    window.tvTest.touchdown('SAS527', s);
  }, landing);
  await expect(page.locator('#list .row').first()).toContainText('BAW439M');
  await expect(page.locator('#list')).not.toContainText('SAS527');
  await expect(page.locator('#list')).not.toContainText('Landed');
  await expect(page.locator('#stats .stat').nth(0).locator('b')).toHaveText(/^(0:\d\d|1:00|Landing)$/);    // counting to BAW439M's touchdown
  await expect(page.locator('#stats .stat').nth(1).locator('b')).toHaveText('13');
});

test('a plane\'s card shows its journey: from and to, miles flown and to go, moving on with each reading', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const plane = { key: 'plane:a1', kind: 'planes', card: true, lat: 50.3, lon: -5.0, zoom: 9.4, kicker: 'In the sky', why: 'Look up: BAW117',
    follow: 'a1', stats: [], list: [{ main: 'Airbus A350', sub: 'British Airways' }], chart: 'journey',
    journey: { callsign: 'BAW117', from: { code: 'JFK', name: 'John F Kennedy', lat: 40.6413, lon: -73.7781 },
      to: { code: 'LHR', name: 'London Heathrow', lat: 51.47, lon: -0.4543 }, flown_mi: 3203, to_go_mi: 205, share: 0.94, speed_kt: 410,
      heights: [33000, 30000, 27000, 24000] } };
  const first = await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); return window.tvTest.journey(); }, plane);
  expect(first).toMatchObject({ on: true, heights: true, miles: '3,203 mi flown · 205 mi to go', lands: 'Lands about 12:26' });
  await expect(page.locator('#card-chart')).toContainText('JFK');
  await expect(page.locator('#card-chart')).toContainText('London Heathrow');
  await expect(page.locator('#card-chart')).toContainText('COMING DOWN');
  // The next reading: further on, so less to go and the plane further along the bar.
  const next = await page.evaluate(() => window.tvTest.journey([['a', 51.2, -2.0, 80, '', 'BAW117', 14000, 320, -1]]));
  expect(next.miles).toMatch(/^3,3\d\d mi flown · \d{2} mi to go$/);
  expect(next.x).toBeGreaterThan(first.x);
  // Nearly there: landing soon, not a time.
  expect((await page.evaluate(() => window.tvTest.journey([['a', 51.47, -0.62, 90, '', 'BAW117', 1500, 150, -1]]))).lands).toBe('Landing soon');
  // The next scene's chart is its own size again.
  const after = await page.evaluate(() => { window.tvTest.fill({ key: 'x', kind: 'data', kicker: 'x', why: 'x', stats: [], list: [] }); return window.tvTest.journey(); });
  expect(after).toMatchObject({ on: false, viewBox: '0 0 540 240' });
});

test('kind words in the chat get a thank-you by name, once, after the message itself', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const chat = [{ id: 'm1', name: 'Ava', text: 'Love this channel!' }];
  await open(page, null, 'test=1', { configured: true, live: true, viewers: 12, chat, thanks: [{ id: 'm1', name: 'Ava' }] });
  await expect(page.locator('.chat-msg', { hasText: 'Love this channel!' })).toBeVisible({ timeout: 10000 });
  await expect(page.locator('.chat-msg.thanks')).toHaveText(/Thank you, Ava!\s*for the kind words in the chat/, { timeout: 10000 });
  const order = await page.evaluate(() => [...document.querySelectorAll('.chat-msg')].map((m) => m.classList.contains('thanks')));
  expect(order).toEqual([false, true]);
  await page.waitForTimeout(16000);                             // the next reading: the same thank-you is not shown again
  expect(await page.locator('.chat-msg.thanks').count()).toBeLessThanOrEqual(1);
});

test('airline badges: the airline\'s colours and code beside its callsigns, on the map and the card, the text unchanged', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const blocks = await page.evaluate(() => {
    window.tvTest.view(51.45, -0.4, 9.8);
    window.tvTest.planes([['a', 51.47, -0.62, 90, 's', 'BAW117', 3500, 160, -1], ['a', 51.35, -0.15, 200, 's', 'GABCD', 2000, 90, 0]]);
    return [...document.querySelectorAll('.atc-block')].map((b) => {
      const i = b.querySelector('.air-badge');
      return [b.querySelector('b').innerText, i ? [i.dataset.code, getComputedStyle(i).backgroundColor] : null];
    }).sort();
  });
  expect(blocks).toEqual([['BAW117', ['BA', 'rgb(7, 27, 61)']], ['GABCD', null]]);
  await page.evaluate(() => window.tvTest.fill({ key: 'landings:x', kind: 'landings', kicker: 'x', why: 'x',
    stats: [{ value: 'EZY12', label: 'callsign' }], list_title: 'Next to land',
    list: [{ main: 'UAE1  Airbus A380', sub: 'From Dubai' }, { main: '1A00 to London Kings Cross', sub: 'LNER' }] }));
  expect(await page.locator('#list .air-badge').evaluateAll((els) => els.map((e) => e.dataset.code))).toEqual(['EK']);
  await expect(page.locator('#list .row').first()).toHaveText(/^UAE1\s+Airbus A380/);
  await expect(page.locator('#stats .stat b')).toHaveText('EZY12');                  // the callsign as big as ever
  expect(await page.locator('#stats .air-badge').getAttribute('data-code')).toBe('U2');
  expect(await page.evaluate(() => [window.tvTest.airline('RYR8XY'), window.tvTest.airline('G-ABCD'), window.tvTest.airline('ZZZ123')]))
    .toEqual([['FR', '#073590', '#f1c933'], null, null]);
});

test('Shorts: a tall 1080 x 1920 stage, the map on top and the card below it, clear of the apps\' buttons', async ({ page }) => {
  await page.setViewportSize({ width: 540, height: 960 });
  await open(page, null, 'test=1&shorts=1');
  const layout = await page.evaluate(() => {
    const stage = document.getElementById('stage');
    const shown = (sel) => getComputedStyle(document.querySelector(sel)).display !== 'none';
    return { w: stage.offsetWidth, h: stage.offsetHeight, scale: stage.getBoundingClientRect().width / stage.offsetWidth,
      widgets: shown('.widgets'), chat: shown('.chat'), qr: shown('.qr'), url: shown('.url') };
  });
  expect([layout.w, layout.h]).toEqual([1080, 1920]);
  expect(layout.scale).toBeCloseTo(0.5, 2);                  // scaled to fit the window, the shape kept
  expect(layout).toMatchObject({ widgets: false, chat: false, qr: false, url: true });
  // A scene's spot is framed in the open map above the card, not behind it.
  const drop = await page.evaluate(() => {
    const s = { key: 'trains:x', kind: 'trains', lat: 52.48, lon: -1.9, zoom: 10, score: 50 };
    window.tvTest.use([s]);
    window.tvTest.fill(s);
    const card = document.getElementById('scene');
    card.classList.remove('out');
    // Where it comes to rest on the stage (its layout box, not mid-slide).
    return { top: card.offsetTop, bottom: 1920 - card.offsetTop - card.offsetHeight, right: 1080 - card.offsetLeft - card.offsetWidth };
  });
  expect(drop.top).toBeGreaterThan(900);                     // the card starts below the map's open area
  expect(drop.bottom).toBeGreaterThanOrEqual(300);           // above the app's title and caption
  expect(drop.right).toBeGreaterThanOrEqual(130);            // left of its like and share buttons
});

test('vertical live stream: the tall stage, alerts on, the card raised clear of the chat YouTube lays over the bottom', async ({ page }) => {
  await page.setViewportSize({ width: 540, height: 960 });
  await open(page, { scenes: scenes(), news: [{ tag: 'RAIL', text: 'Avanti West Coast: Lines closed between Crewe and Stafford', alert: true }] },
    'test=1&shorts=1&live=1', { configured: true, live: true, viewers: 4, chat: [] });
  await expect(page.locator('#stage')).toHaveClass(/shorts/);
  await expect(page.locator('#stage')).toHaveClass(/vlive/);
  // Viewers are asked to steer the map, while there is a live chat to type in.
  await expect(page.locator('#invite')).toBeVisible();
  await expect(page.locator('#invite')).toContainText('!show Leeds');
  // A breaking alert shows (a Short leaves them out), at the top of the screen.
  const alert = page.locator('#alert');
  await expect(alert).toHaveClass(/show/);
  const box = await page.evaluate(() => {
    const a = document.getElementById('alert'), i = document.getElementById('invite');
    return { top: a.offsetTop, bottom: a.offsetTop + a.offsetHeight, invite: i.offsetTop + i.offsetHeight };
  });
  expect(box.bottom).toBeLessThan(700);
  expect(box.invite).toBeLessThanOrEqual(box.top);           // the alert never covers the invite
  // The card rests clear of the bottom 540 px, and no taller than 560.
  const drop = await page.evaluate(() => {
    const s = { key: 'trains:x', kind: 'trains', lat: 52.48, lon: -1.9, zoom: 10, score: 50, kicker: 'Late trains', why: 'Trains late around Birmingham',
      list_title: 'Latest', list: Array.from({ length: 9 }, (_, i) => ({ main: `1A0${i} London Euston`, sub: 'From Birmingham New Street', value: `${i + 5} min` })) };
    window.tvTest.use([s]);
    window.tvTest.fill(s);
    const card = document.getElementById('scene');
    card.classList.remove('out');
    return { top: card.offsetTop, height: card.offsetHeight, bottom: 1920 - card.offsetTop - card.offsetHeight, right: 1080 - card.offsetLeft - card.offsetWidth };
  });
  expect(drop.bottom).toBeGreaterThanOrEqual(540);
  expect(drop.height).toBeLessThanOrEqual(560);
  expect(drop.right).toBeGreaterThanOrEqual(130);
});

test('the vertical stream asks for chat commands only while it is live', async ({ page }) => {
  await open(page, null, 'test=1&shorts=1&live=1', { configured: true, live: false, viewers: null, chat: [] });
  await expect(page.locator('#stage')).toHaveClass(/vlive/);
  await page.waitForTimeout(300);
  await expect(page.locator('#invite')).toBeHidden();
  // A Short (no &live=1) never shows it.
  const short = await page.evaluate(() => getComputedStyle(document.getElementById('invite')).display);
  expect(short).toBe('none');
});

function asked() {
  // Two viewers' requests waiting, and one that found nothing.
  const req = (id, name, lat) => ({ key: `request:${id}`, kind: 'trains', lat, lon: -1.5, zoom: 10, score: 99, news: true,
    request: true, asked_by: name, kicker: 'You asked', why: 'Trains', stats: [], list: [], list_title: '' });
  return {
    scenes: [req('m1', 'Ava', 53.8), req('m2', 'Raj', 52.5), ...scenes()],
    asks: [{ key: 'request:m1', name: 'Ava', ask: '!show Leeds' }, { key: 'request:m2', name: 'Raj', ask: '!steam' },
      { key: 'missed:m3', name: 'Mo', ask: '!plane XYZ999', note: "XYZ999 isn't flying over Britain right now" }],
  };
}
const askRows = (page) => page.evaluate(() => [...document.querySelectorAll('#asks-list .ask')]
  .map((r) => [...r.children].map((c) => c.textContent.trim()).join(' ')));

test('the chat\'s requests are listed the moment they are taken: on now, up next, and a kind word for one that found nothing', async ({ page }) => {
  await open(page, asked(), 'test=1');
  await expect(page.locator('#asks')).toBeVisible();
  // The first request goes straight on; the next waits its turn.
  await expect.poll(() => askRows(page)).toEqual([
    'Ava !show Leeds On now', 'Raj !steam Up next', "Mo !plane XYZ999 Sorry, XYZ999 isn't flying over Britain right now"]);
  // The chat's messages stack above the list, not under it.
  const gap = await page.evaluate(() => {
    const a = document.getElementById('asks'), c = document.getElementById('chat');
    return (1080 - c.offsetTop - c.offsetHeight) - (1080 - a.offsetTop);
  });
  expect(gap).toBeGreaterThanOrEqual(0);
  // Raj's turn: Ava's is done and leaves the list.
  await page.evaluate(() => { const s = window.tvTest.pick(); window.tvTest.scene(s); window.tvTest.asks(); });
  expect(await askRows(page)).toEqual(['Raj !steam On now', "Mo !plane XYZ999 Sorry, XYZ999 isn't flying over Britain right now"]);
  // Nothing left to say: the list goes, and the chat drops back down.
  const after = await page.evaluate(() => {
    window.tvTest.use([], []);
    window.tvTest.scene({ key: 'other' });
    window.tvTest.asks();
    return { hidden: document.getElementById('asks').hidden, chat: document.getElementById('chat').style.bottom };
  });
  expect(after).toEqual({ hidden: true, chat: '' });
});

test('the vertical stream lists the chat\'s requests under the invite, and an alert goes below both', async ({ page }) => {
  await page.setViewportSize({ width: 540, height: 960 });
  const feed = { ...asked(), news: [{ tag: 'RAIL', text: 'Avanti West Coast: Lines closed between Crewe and Stafford', alert: true }] };
  await open(page, feed, 'test=1&shorts=1&live=1', { configured: true, live: true, viewers: 4, chat: [] });
  await expect(page.locator('#invite')).toBeVisible();
  await expect(page.locator('#asks')).toBeVisible();
  await expect(page.locator('#alert')).toHaveClass(/show/);
  const box = await page.evaluate(() => {
    const bottom = (id) => { const e = document.getElementById(id); return e.offsetTop + e.offsetHeight; };
    return { invite: bottom('invite'), asksTop: document.getElementById('asks').offsetTop, asks: bottom('asks'),
      alertTop: document.getElementById('alert').offsetTop, alert: bottom('alert') };
  });
  expect(box.asksTop).toBeGreaterThanOrEqual(box.invite);
  expect(box.alertTop).toBeGreaterThanOrEqual(box.asks);
  expect(box.alert).toBeLessThan(1920 - 540);                  // still clear of YouTube's own buttons and chat
});

test('a breaking alert lifts the chat\'s requests above it, and the map key in the top strip stops short of the "watching" count', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const feed = { ...asked(), news: [{ tag: 'RAIL', text: 'Avanti West Coast: Lines closed between Crewe and Stafford', alert: true }] };
  feed.scenes = feed.scenes.map((s) => ({ ...s, layers: 'ta' }));            // the full key: trains and aircraft
  await open(page, feed, 'test=1', { configured: true, live: true, viewers: 1234, chat: [] });
  await expect(page.locator('#alert')).toHaveClass(/show/);
  await expect(page.locator('#viewers')).toBeVisible();
  await expect(page.locator('#legend span')).toHaveCount(8, { timeout: 8000 });   // the first scene is on: its key drawn
  await page.waitForTimeout(1200);                                            // the alert and the lift have settled
  const box = await page.evaluate(() => {
    const r = (id) => document.getElementById(id).getBoundingClientRect();
    const strip = r('topbar'), key = r('legend');
    return { asks: r('asks').bottom, alert: r('alert').top, key: key.right, watching: r('viewers').left,
      // every colour of the key shown whole, inside the strip: wrapped onto a second line rather than cut off
      cut: [...document.querySelectorAll('#legend span')].filter((e) => { const b = e.getBoundingClientRect();
        return b.top < Math.max(strip.top, key.top) - 0.5 || b.bottom > Math.min(strip.bottom, key.bottom) + 0.5 || b.right > key.right + 0.5; }).length };
  });
  expect(box.asks).toBeLessThanOrEqual(box.alert);
  expect(box.key).toBeLessThanOrEqual(box.watching);
  expect(box.cut).toBe(0);
});

function breakingFeed() {
  return { scenes: [{ key: 'goaround:a1:1', kind: 'planes', lat: 51.47, lon: -0.3, zoom: 10.4, score: 85, news: true,
    breaking: 'Go-around at Heathrow', place: 'Heathrow', kicker: 'Go-around', why: 'Go-around at Heathrow: BAW117 climbed away instead of landing',
    stats: [], list: [], list_title: '', source: 'Aircraft positions from ADS-B · Checked: seen in 3 live readings over 50 seconds' }, ...scenes()] };
}

test('a breaking story takes over the screen once: a red band and its headline while the camera flies there', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page, breakingFeed(), 'test=1');
  const box = page.locator('#takeover');
  await expect(box).toBeVisible();
  await expect(box).toHaveClass(/run/);
  await expect(page.locator('#takeover-title')).toHaveText('Go-around at Heathrow');
  await expect(page.locator('#takeover-where')).toHaveText('');          // the place is in the headline already
  const band = await page.evaluate(() => { const r = document.querySelector('.takeover-band').getBoundingClientRect(); return { w: r.width, top: r.top }; });
  expect(band.top).toBeGreaterThan(200);                                  // across the middle of the screen
  await expect(box).toBeHidden({ timeout: 5000 });                       // then it hands over to the card
  await expect(page.locator('#breaking')).toBeVisible();
  await expect(page.locator('#source')).toContainText('Checked: seen in 3 live readings');
  // The same story again is not taken over twice.
  await page.evaluate(() => window.tvTest.takeover({ key: 'goaround:a1:1', breaking: 'Go-around at Heathrow' }));
  await expect(box).toBeHidden();
});

test('the vertical stream\'s takeover sits over the open map; a Short has none', async ({ page }) => {
  await page.setViewportSize({ width: 540, height: 960 });
  await open(page, breakingFeed(), 'test=1&shorts=1&live=1', { configured: true, live: true, viewers: 4, chat: [] });
  await expect(page.locator('#takeover')).toBeVisible();
  const band = await page.evaluate(() => { const b = document.querySelector('.takeover-band'); return { top: b.offsetTop, bottom: b.offsetTop + b.offsetHeight }; });
  expect(band.top).toBeGreaterThanOrEqual(500);
  expect(band.bottom).toBeLessThan(1920 - 540);
});

test('a Short films no takeover', async ({ page }) => {
  await open(page, breakingFeed(), 'test=1&shorts=1');
  await page.waitForTimeout(800);
  await expect(page.locator('#takeover')).toBeHidden();
});

test('a Short never shows the chat\'s requests', async ({ page }) => {
  await open(page, asked(), 'test=1&shorts=1');
  await page.waitForTimeout(500);
  await expect(page.locator('#asks')).toBeHidden();
});

test('?kinds= films one sort of moment: only those scenes, while there are any', async ({ page }) => {
  await open(page, null, 'test=1&kinds=landings,late');
  const kinds = await page.evaluate((list) => {
    window.tvTest.use(list);
    const out = [];
    for (let i = 0; i < 12; i += 1) { window.__now += 40000; out.push(window.tvTest.pick().kind); }
    window.tvTest.use(list.filter((s) => s.kind === 'trains'));
    window.__now += 40000;
    out.push(window.tvTest.pick().kind);                     // none of those: the rest, never a blank screen
    return out;
  }, [...scenes(), { key: 'landings:0', kind: 'landings', lat: 51.47, lon: -0.45, zoom: 10, score: 60 },
    { key: 'late:0', kind: 'late', lat: 53.5, lon: -2.2, zoom: 9, score: 55 }]);
  expect(new Set(kinds.slice(0, 12))).toEqual(new Set(['landings', 'late']));
  expect(kinds[12]).toBe('trains');
});

test('zoomed in, trains carry their headcodes: rare workings first, the latest next, never overlapping', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const rows = [
    ['t', 53.52, -1.13, 0, '1Q15'],                 // a test train
    ['t', 53.53, -1.13, 2, '1A21'],                 // right beside it: no room, and everyday
    ['t', 53.40, -1.40, 22, '1B33'],                // very late
    ['t', 53.45, -1.25, 1, '6M45'],                 // freight
    ['t', 53.47, -1.05, 7, '2C10'],                 // late
    ['t', 53.50, -0.95, null, 'LNER'],              // no headcode
  ];
  const near = await page.evaluate((r) => { window.tvTest.view(53.47, -1.2, 10.4); return window.tvTest.headcodes(r); }, rows);
  expect(near.slice(0, 2)).toEqual(['1Q15', '6M45']);           // the rare ones first
  expect(near).toContain('1B33+22');
  expect(near).toContain('2C10+7');
  expect(near).not.toContain('1A21');                           // would sit on the test train's tag
  expect(near.join()).not.toContain('LNER');
  const boxes = await page.evaluate(() => [...document.querySelectorAll('.headcode')].map((e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; }));
  for (const [i, a] of boxes.entries()) for (const b of boxes.slice(i + 1)) expect(a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]).toBe(false);
  // Further out only the rare and the very late; the whole country, none.
  const mid = await page.evaluate((r) => { window.tvTest.view(53.47, -1.2, 9); return window.tvTest.headcodes(r); }, rows);
  expect(mid.sort()).toEqual(['1B33+22', '1Q15', '6M45']);
  const country = await page.evaluate((r) => { window.tvTest.view(54.3, -2.6, 6); return window.tvTest.headcodes(r); }, rows);
  expect(country).toEqual([]);
});

test('a viewer\'s request from the chat goes on next, says who asked, and is shown once', async ({ page }) => {
  await open(page);
  const request = { key: 'request:m1', kind: 'trains', request: true, asked_by: 'Sam', news: true, score: 99,
    lat: 53.8, lon: -1.55, zoom: 11.2, kicker: 'You asked · Leeds', title: 'Leeds', why: 'Trains around Leeds' };
  const got = await page.evaluate((list) => {
    window.tvTest.use(list);
    const keys = [];
    for (let i = 0; i < 6; i += 1) { window.__now += 40000; keys.push(window.tvTest.pick().key); }
    const asked = list[list.length - 1];
    window.tvTest.fill(asked);
    const strip = document.getElementById('breaking');
    const shown = { hidden: strip.hidden, text: strip.textContent.trim(), asked: document.getElementById('scene').classList.contains('is-asked') };
    window.tvTest.fill(list[0]);
    return { keys, shown, after: document.getElementById('breaking').hidden };
  }, [...scenes(), request]);
  expect(got.keys[0]).toBe('request:m1');                     // straight on
  expect(got.keys.slice(1)).not.toContain('request:m1');      // and not again in the tour
  expect(got.shown).toEqual({ hidden: false, text: 'Asked for in the chat by Sam', asked: true });
  expect(got.after).toBe(true);                               // the next card has no strip
});

test('a ?kinds= recording is not taken over by chat requests', async ({ page }) => {
  await open(page, null, 'test=1&kinds=landings');
  const kind = await page.evaluate((list) => { window.tvTest.use(list); window.__now += 40000; return window.tvTest.pick().kind; },
    [...scenes(), { key: 'landings:0', kind: 'landings', lat: 51.47, lon: -0.45, zoom: 10, score: 60 },
      { key: 'request:m2', kind: 'trains', request: true, asked_by: 'Jo', score: 99, lat: 53.8, lon: -1.55, zoom: 11 }]);
  expect(kind).toBe('landings');
});

test('the news bar scrolls National Rail\'s incidents first, each with its tag, as one seamless loop', async ({ page }) => {
  await open(page, { scenes: scenes(), headlines: ['2,400 trains running'],
    news: [{ tag: 'RAIL', text: 'Northern: Disruption between Leeds and York' },
           { tag: 'ROADS', text: '41 closures and incidents' },
           { tag: 'TRAINS', text: '2,400 trains running' }] });
  const ticker = page.locator('#ticker');
  await expect(ticker.locator('.news-item')).toHaveCount(6);                 // the list twice, so the loop has no gap
  await expect(ticker.locator('.news-item').first()).toContainText('Northern: Disruption between Leeds and York');
  await expect(ticker.locator('.news-tag.rail').first()).toHaveText('RAIL');
  const got = await page.evaluate(() => {
    const track = document.getElementById('ticker');
    const bar = track.parentElement.getBoundingClientRect();
    return { running: getComputedStyle(track).animationName, seconds: parseFloat(track.style.animationDuration),
      barBottom: bar.bottom, height: window.innerHeight };
  });
  expect(got.running).toBe('ticker');
  expect(got.seconds).toBeGreaterThanOrEqual(20);
  expect(got.barBottom).toBeLessThanOrEqual(got.height);                       // on screen at the bottom
});

test('the news bar tags the sky\'s highest, fastest and longest flights, and how to steer the map from the chat', async ({ page }) => {
  await open(page, { scenes: scenes(), news: [{ tag: 'HIGHEST', text: 'N1GS, a Gulfstream G650, at 49,000 ft over Scotland' },
    { tag: 'LONG-HAUL', text: 'SIA322, Singapore Changi to London Heathrow: 6,760 miles, 260 still to go' },
    { tag: 'CHAT', text: 'Steer the map from the live chat: !london for a tour of London\'s airports' }] });
  const ticker = page.locator('#ticker');
  await expect(ticker.locator('.news-tag.highest').first()).toHaveText('HIGHEST');
  await expect(ticker.locator('.news-tag.long-haul').first()).toHaveText('LONG-HAUL');
  const colours = await page.evaluate(() => ['highest', 'long-haul', 'chat'].map((t) => getComputedStyle(document.querySelector(`.news-tag.${t}`)).backgroundColor));
  expect(colours).toEqual(['rgb(26, 86, 219)', 'rgb(26, 86, 219)', 'rgb(225, 29, 72)']);
});

test('the sky panel counts down to the next touchdown in Britain', async ({ page }) => {
  const at = Date.parse('2026-12-14T12:00:00Z') / 1000 + 95;
  await open(page, { scenes: scenes(), widgets: { sky: { up: 640, rows: [
    { label: 'Next touchdown', value: '2 min', detail: 'EZY22 at Manchester', at },
    { label: 'Landed today', value: '1,043', detail: 'at six big airports, since midnight' },
    { label: 'People on board', value: 'about 41,000', detail: "estimated from each airliner's seats" }] } } });
  await expect(page.locator('#w-sky .r').first()).toContainText('EZY22 at Manchester');
  await expect(page.locator('#w-sky .r b').first()).toHaveText('1:35');
  await expect(page.locator('#w-sky')).toContainText('about 41,000');
});

test('a tour asked for in the chat is "On now" at every stop, and the vertical invite takes turns through the commands', async ({ page }) => {
  await page.setViewportSize({ width: 540, height: 960 });
  const stop = (n) => ({ key: `request:m1${n > 1 ? `:${n}` : ''}`, kind: 'airport', lat: 51.47, lon: -0.45, zoom: 10, score: 99, news: true,
    request: true, asked_by: 'Ava', kicker: `London's airports · ${n} of 5`, why: 'x', stats: [], list: [], list_title: '' });
  const feed = { scenes: [stop(1), stop(2), ...scenes()], asks: [{ key: 'request:m1', name: 'Ava', ask: '!london' }] };
  await open(page, feed, 'test=1&shorts=1&live=1', { configured: true, live: true, viewers: 4, chat: [] });
  await expect(page.locator('#invite')).toContainText('!show Leeds');
  await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.asks(); }, stop(2));
  await expect.poll(() => askRows(page)).toEqual(['Ava !london On now']);
  await page.evaluate(() => window.tvTest.nextInvite());
  await expect(page.locator('#invite')).toHaveText('Steer the map: type !london or !steam in the chat');
});

test('a serious new rail incident rises as a red BREAKING alert, once, then the ticker carries on', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-14T12:00:00Z') });
  await open(page, { scenes: scenes(), news: [
    { tag: 'RAIL', text: 'Avanti West Coast: Lines closed between Crewe and Stafford', alert: true },
    { tag: 'RAIL', text: 'ScotRail: Trains delayed at Paisley' }] });
  const alert = page.locator('#alert');
  await expect(alert).toBeVisible();
  await expect(alert).toHaveClass(/show/);
  await expect(page.locator('#alert-text')).toHaveText('Avanti West Coast: Lines closed between Crewe and Stafford');
  await expect(page.locator('.alert-flag')).toHaveText('BREAKING');
  const box = await alert.boundingBox();
  expect(box.y + box.height).toBeLessThanOrEqual(1080);
  const seconds = await page.evaluate(() => window.tvTest.alertSeconds());
  await page.clock.runFor((seconds + 1) * 1000);
  await expect(alert).toBeHidden();                                          // gone, and not shown again
  const remembered = await page.evaluate(() => sessionStorage.getItem('tv-alerts'));
  expect(remembered).toContain('Crewe and Stafford');
});

test('light trails: trains, and the plane the scene is about, leave a short streak close in; none across the whole country', async ({ page }) => {
  let asked = '';
  await open(page);
  await page.route('**/api/tv/positions**', (r) => { asked = r.request().url(); r.fulfill({ contentType: 'application/json', body: JSON.stringify({ rows: [] }) }); });
  await page.evaluate(() => window.tvTest.view(51.5, -0.12, 10.5));
  // A scene following BAW1: its trail, not every plane's (a screen of blue streaks).
  await page.evaluate(() => window.tvTest.scene({ key: 'plane:x', kind: 'planes', stats: [{ value: 'BAW1', label: 'callsign' }] }));
  const rows = [
    ['t', 51.51, -0.12, 0, '1A01', [51.49, -0.16, 51.50, -0.14, 51.505, -0.13]],
    ['t', 51.52, -0.05, 12, '2B02', [51.52, -0.05]],                     // standing still: no streak
    ['a', 51.47, -0.30, 270, '', 'BAW1', 2000, 160, -1, [51.47, -0.10, 51.47, -0.20]],
    ['a', 51.45, -0.25, 270, '', 'EZY2', 3000, 180, -1, [51.45, -0.05, 51.45, -0.15]],   // not the story: no streak
  ];
  expect(await page.evaluate((r) => window.tvTest.trails(r), rows)).toBe(2);
  // However far back the trail goes, the streak on screen stays short.
  const far = Array.from({ length: 30 }, (_, i) => [51.47, 0.3 - i * 0.02]).flat();      // twenty minutes of a plane's track
  const long = await page.evaluate((t) => window.tvTest.trailLength(['a', 51.47, -0.30, 270, '', 'BAW1', 2000, 160, -1, t]), far);
  expect(long).toBeLessThanOrEqual(131);
  expect(long).toBeGreaterThan(100);
  await page.evaluate(() => window.tvTest.view(54.3, -2.6, 6));
  expect(await page.evaluate((r) => window.tvTest.trails(r), rows)).toBe(0);
  await page.evaluate(() => window.tvTest.positions());
  await expect.poll(() => asked).toContain('trails=1');
});

test('touchdown: a queued plane on the ground by the runway, or gone from the feed just short of it, has landed, once', async ({ page }) => {
  await open(page);
  const scene = { kind: 'landings', key: 'landings:Heathrow', place: 'Heathrow', lat: 51.47, lon: -0.4543,
    lines: [{ tone: 'air', label: 'Runway 27L', points: [[51.4648, -0.4342], [51.465, -0.2]] }],
    marks: [{ label: 'BAW1 · 1 min', tone: 'air' }, { label: 'EZY2 · 3 min', tone: 'air' }, { label: 'UAL3 · 5 min', tone: 'air' }],
    list: [{ main: 'BAW1  Airbus A320', sub: 'From AGP' }] };
  await page.evaluate((s) => window.tvTest.scene(s), scene);
  const first = [['a', 51.465, -0.33, 270, '', 'BAW1', 1400, 140, -1], ['a', 51.465, -0.25, 270, '', 'EZY2', 2500, 160, -1], ['a', 51.465, -0.05, 270, '', 'UAL3', 5000, 200, -1]];
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [first, scene])).toEqual([]);
  // BAW1 is on the runway; EZY2 has gone from the feed while still 2,500 ft up and far out: not landed.
  const second = [['a', 51.4648, -0.40, 270, '', 'BAW1', 0, 120, 0], ['a', 51.465, -0.05, 270, '', 'UAL3', 4000, 190, -1]];
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [second, scene])).toEqual(['BAW1']);
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [second, scene])).toEqual([]);     // never twice
  // UAL3 last seen low and close, then gone: down.
  const third = [['a', 51.465, -0.40, 270, '', 'UAL3', 800, 130, -1]];
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [third, scene])).toEqual([]);
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [[], scene])).toEqual(['UAL3']);
  await page.evaluate((s) => window.tvTest.touchdown('BAW1', s), scene);
  await expect(page.locator('#touchdown')).toBeVisible();
  await expect(page.locator('#touchdown b')).toHaveText('Touchdown at Heathrow · Runway 27L');
  await expect(page.locator('#touchdown span')).toHaveText('BAW1 · Airbus A320 · from AGP');
  // The live line reads "Landing on runway 09L and 09R": the banner says which
  // one, from where the plane came down (north of the middle, landing east: the left, 09L).
  const east = { ...scene, lines: [{ tone: 'air', label: 'Landing on runway 09L and 09R', points: [[51.47, -0.4543], [51.47, -0.77]] }],
    marks: [{ label: 'BAW613 · 1 min', tone: 'air' }, { label: 'SAS527 · 2 min', tone: 'air' }] };
  await page.evaluate((s) => window.tvTest.scene(s), east);
  await page.evaluate((s) => window.tvTest.touchdowns([['a', 51.4775, -0.52, 90, '', 'BAW613', 900, 140, -1], ['a', 51.4648, -0.60, 90, '', 'SAS527', 1800, 150, -1]], s), east);
  expect(await page.evaluate((s) => window.tvTest.touchdowns([['a', 51.4775, -0.47, 90, '', 'BAW613', 0, 120, 0], ['a', 51.4648, -0.46, 90, '', 'SAS527', 0, 110, 0]], s), east)).toEqual(['BAW613', 'SAS527']);
  await page.evaluate((s) => window.tvTest.touchdown('BAW613', s), east);
  await expect(page.locator('#touchdown b')).toHaveText('Touchdown at Heathrow · Runway 09L');
  await page.evaluate((s) => window.tvTest.touchdown('SAS527', s), east);
  await expect(page.locator('#touchdown b')).toHaveText('Touchdown at Heathrow · Runway 09R');
});

test('landings: a plane on the ground has no data block or trail, and one that has landed loses "Lands in" and leaves the card', async ({ page }) => {
  await open(page);
  const scene = { kind: 'landings', key: 'landings:Heathrow', place: 'Heathrow', lat: 51.47, lon: -0.4543,
    lines: [{ tone: 'air', label: 'Runway 27L', points: [[51.4648, -0.4342], [51.465, -0.2]] }],
    marks: [{ label: 'KLM61T · 1 min', tone: 'air' }, { label: 'QFA2 · 2 min', tone: 'air' }, { label: 'BAW9 · 4 min', tone: 'air' }],
    list_title: 'Next to land',
    list: [{ main: 'KLM61T  Boeing 737', value: '1 min', at: Date.now() / 1000 + 60 }, { main: 'BAW9  Airbus A320', value: '4 min', at: Date.now() / 1000 + 240 }] };
  await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); }, scene);
  await page.evaluate(() => window.tvTest.view(51.47, -0.3, 10.6));
  const rows = [
    ['a', 51.4648, -0.42, 270, '', 'KLM61T', 0, 14, 0, [51.4648, -0.30, 51.4648, -0.38]],   // rolled out, taxiing
    ['a', 51.4700, -0.45, 90, '', 'QFA2', null, 9, 0],                                      // on the ground, no height
    ['a', 51.4650, -0.20, 270, '', 'BAW9', 3000, 160, -1, [51.465, -0.10, 51.465, -0.15]],
  ];
  const blocks = await page.evaluate((r) => { window.tvTest.planes(r); return [...document.querySelectorAll('.atc-block')].map((b) => b.innerText.replace(/\s+/g, ' ')); }, rows);
  expect(blocks).toEqual(['BAW9 3000ft↓ 160kt Lands in 4 min']);
  expect(await page.evaluate((r) => window.tvTest.trails(r), rows)).toBe(1);   // BAW9's, not one down the runway
  expect(await page.evaluate(([r, s]) => window.tvTest.touchdowns(r, s), [rows, scene])).toEqual(['KLM61T', 'QFA2']);
  await page.evaluate((s) => window.tvTest.touchdown('KLM61T', s), scene);
  // Down: gone from "Next to land", and the queue moves up.
  await expect(page.locator('#list .row .main')).toHaveCount(1);
  await expect(page.locator('#list .row .main')).toContainText('BAW9');
  await expect(page.locator('#list .row b')).toHaveText(/min/);
  // A landed plane back in the air feed (say a go-around read late) is not told it lands soon.
  const again = await page.evaluate(() => { window.tvTest.planes([['a', 51.4648, -0.30, 270, '', 'KLM61T', 600, 140, -1]]); return document.querySelector('#stage').innerText; });
  expect(again).not.toContain('Lands in');
});

test('the sun: the dawn and dusk lines are where the sun is rising and setting, and name the place it just reached', async ({ page }) => {
  await open(page);
  // London, 16 December 2026: sunrise 08:01, sunset 15:53 (GMT), from NOAA's full method.
  const rise = await page.evaluate(() => window.tvTest.sunLine(51.5, new Date('2026-12-16T08:01:30Z')).rise);
  expect(Math.abs(rise - -0.13)).toBeLessThan(0.5);     // half a degree: two minutes
  const set = await page.evaluate(() => window.tvTest.sunLine(51.5, new Date('2026-12-16T15:53:00Z')).set);
  expect(Math.abs(set - -0.13)).toBeLessThan(0.5);
  // Dawn reaches the east coast first.
  const first = await page.evaluate(() => window.tvTest.sunJustAt('2026-12-16T07:55:00Z', 'rise'));
  expect(first && first.lon).toBeGreaterThan(0.5);
  await page.evaluate(() => window.tvTest.view(54.3, -2.6, 6));
  expect(await page.evaluate(() => window.tvTest.sun('2026-12-16T08:20:00Z'))).toMatchObject({ which: 'rise' });
  await expect(page.locator('.sun-tag.rise')).toHaveCount(1);
  expect(await page.evaluate(() => window.tvTest.sun('2026-12-16T12:00:00Z'))).toBeNull();       // midday: no line over Britain
  await expect(page.locator('.sun-tag')).toHaveCount(0);
});

test('the sun: the line follows the camera every frame of a zoom, and its tag comes back when the camera stops', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-16T08:20:00Z'));   // sunrise over the Pennines, so the camera stopping finds the line again
  await open(page);
  await page.evaluate(() => window.tvTest.view(54.3, -2.6, 6));
  expect(await page.evaluate(() => window.tvTest.sun('2026-12-16T08:20:00Z'))).toMatchObject({ which: 'rise' });
  const before = await page.evaluate(() => window.tvTest.sunPicture());
  // Part way through a fly-in: the map has moved but not stopped.
  await page.evaluate(() => window.tvTest.moving(52.6, -1.2, 8));
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  const during = await page.evaluate(() => window.tvTest.sunPicture());
  expect(during).not.toBe(before);                                                    // it moved with the map...
  expect(during).toBe(await page.evaluate(() => { window.tvTest.sunNow(); return window.tvTest.sunPicture(); }));   // ...to where it belongs now
  await expect(page.locator('.sun-tag')).toHaveCount(0);                              // no tag sliding about mid-move
  await page.evaluate(() => window.tvTest.moved());
  await expect(page.locator('.sun-tag')).toHaveCount(1);
});

test('a plane\'s scene keeps its ring and its numbers on that plane: "Landed" once down, never another A380 nearby', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const s = { key: 'plane:aircraft:8963ec', kind: 'planes', lat: 51.47, lon: -0.3, zoom: 9.4, layers: 'a', kicker: 'In the sky', why: 'Look up: Airbus A380',
    follow: 'aircraft:8963ec', stats: [{ value: '13,400 ft', label: 'altitude' }, { value: '273 kt', label: 'speed' }, { value: 'UAE7', label: 'callsign' }], list: [] };
  await page.evaluate((x) => { window.tvTest.scene(x); window.tvTest.view(51.47, -0.3, 9.4); window.tvTest.marks(x); window.tvTest.fill(x); }, s);
  await page.evaluate(() => window.tvTest.planes([['a', 51.47, -0.25, 270, 'rare', 'UAE7', 3000, 160, -1], ['a', 51.475, -0.4, 270, 'rare', 'BAW6R', 0, 40, 0]]));
  expect(await page.evaluate(() => window.tvTest.ring())).toEqual({ lat: 51.47, lon: -0.25, on: true });
  await expect(page.locator('#stats b[data-live="altitude"]')).toHaveText('3,000 ft');
  await expect(page.locator('#stats b[data-live="speed"]')).toHaveText('160 kt');
  // On the runway, with the other A380 now closer to where the ring was: the ring stays on UAE7.
  await page.evaluate(() => window.tvTest.planes([['a', 51.4648, -0.43, 270, 'rare', 'UAE7', 0, 60, 0], ['a', 51.47, -0.26, 270, 'rare', 'BAW6R', 2000, 150, -1]]));
  expect(await page.evaluate(() => window.tvTest.ring())).toEqual({ lat: 51.4648, lon: -0.43, on: true });
  await expect(page.locator('#stats b[data-live="altitude"]')).toHaveText('Landed');
  // Gone from the feed (planes on the ground drop out): no ring on nothing.
  await page.evaluate(() => window.tvTest.planes([['a', 51.47, -0.26, 270, 'rare', 'BAW6R', 2000, 150, -1]]));
  expect((await page.evaluate(() => window.tvTest.ring())).on).toBe(false);
});

test('a station board drops trains that have gone and counts down to the next, however old the board', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const now = await page.evaluate(() => Date.now() / 1000);
  const s = { key: 'board:GLC', kind: 'board', card: true, lat: 55.86, lon: -4.26, zoom: 11.8, kicker: 'Departures', why: 'Next trains from Glasgow Central',
    stats: [{ value: '17 min', label: 'to Gourock, platform 12', leaves: now - 300 }, { value: '0', label: 'of the next 3 running late' }],
    list_title: 'Departures', list: [
      { main: '07:20  Gourock', sub: '2G21 · Platform 12', leaves: now - 300, next: 'to Gourock, platform 12' },
      { main: '07:50  Wemyss Bay', sub: '1W31 · Platform 15', leaves: now + 125, next: 'to Wemyss Bay, platform 15' },
      { main: '08:03  Kilmarnock', sub: '1A10 · Platform 4', leaves: now + 900, next: 'to Kilmarnock, platform 4' }] };
  await page.evaluate((x) => window.tvTest.fill(x), s);
  await expect(page.locator('#list .row .main')).toHaveCount(2);
  await expect(page.locator('#list .row .main').first()).toContainText('Wemyss Bay');
  await expect(page.locator('#stats .stat').first()).toContainText('2 min');
  await expect(page.locator('#stats .stat').first()).toContainText('to Wemyss Bay, platform 15');
  await page.evaluate(() => { window.__now += 110000; });                 // the clock ticks the countdown on
  await expect(page.locator('#stats .stat b').first()).toHaveText('Due');
  // A station card's list (no countdown) also loses the trains that have gone.
  await page.evaluate((t) => window.tvTest.fill({ key: 'fact:x', kind: 'fact', card: true, kicker: 'Did you know?', why: 'A fact.', stats: [],
    list_title: 'Next trains from Clapham Junction', list: [{ main: 'Brighton', value: '07:10', leaves: t - 1000 }, { main: 'Woking', value: '07:31', leaves: t + 400 }] }), now);
  await expect(page.locator('#list .row .main')).toHaveText(['Woking']);
});

test('"how the trains have run today" starts this morning, by the clock, and its best and worst need trains running', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const t = (iso, onTime, trains) => ({ t: iso, on_time: onTime, trains, aircraft: trains / 3 });
  const history = [t('2026-12-13T12:00+00:00', 88, 1500), t('2026-12-14T02:10+00:00', 100, 40), t('2026-12-14T05:00+00:00', 70, 60),
    t('2026-12-14T06:00+00:00', 85, 400), t('2026-12-14T07:00+00:00', 92, 900), t('2026-12-14T11:00+00:00', 80, 1400), t('2026-12-14T11:55+00:00', 90, 1450)];
  await page.evaluate((h) => window.tvTest.widgets({ punctuality: { now: 90, history: h, today: h.slice(2) } }), history);
  await page.evaluate(() => window.tvTest.fill({ key: 'data:today', kind: 'data', card: true, kicker: 'The numbers', why: "How Britain's trains have run today", chart: 'punctuality', stats: [] }));
  const today = await page.evaluate(() => window.tvTest.chart());
  expect(today.start).toBe('05:00');
  expect(today.stats).toEqual(['90% on time now', '92% best, 07:00', '80% worst, 11:00']);   // not 100% at 02:11 or 70% at 05:00
  const xs = today.line.split(' ').map((p) => Number(p.split(',')[0]));
  expect(xs[0]).toBe(40);
  expect(Math.abs(xs[1] - (40 + 490 / 6.917))).toBeLessThan(1);       // 06:00 is an hour in, not a quarter of the way along
  // The aircraft through the day: the last 24 hours, and its start says it was yesterday.
  await page.evaluate(() => window.tvTest.fill({ key: 'data:sky-today', kind: 'data', card: true, kicker: 'The numbers', why: 'Aircraft over the UK through the day', chart: 'aircraft', stats: [] }));
  const sky = await page.evaluate(() => window.tvTest.chart());
  expect(sky.start).toBe('yesterday 12:00');
  expect(sky.stats[1]).toBe('500 busiest, yesterday 12:00');
  expect(sky.from).toBe('yesterday 12:00');                          // the widget's graph too
});

test('a gap in the samples is a gap in the line, not a straight line across the hours nobody measured', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  const t = (iso, onTime) => ({ t: iso, on_time: onTime, trains: 1200, aircraft: 400 });
  const history = [t('2026-12-20T13:20+00:00', 87), t('2026-12-20T13:25+00:00', 88), t('2026-12-20T13:30+00:00', 88), t('2026-12-20T17:45+00:00', 90),
    t('2026-12-21T06:45+00:00', 84), t('2026-12-21T06:50+00:00', 85), t('2026-12-21T06:55+00:00', 83),
    t('2026-12-21T12:06+00:00', 80), t('2026-12-21T12:11+00:00', 82), t('2026-12-21T12:16+00:00', 81)];
  await page.evaluate((h) => window.tvTest.widgets({ punctuality: { now: 81, history: h, today: h.slice(4) } }), history);
  // Three runs of samples and one on its own: three lines and a dot, no line over the night.
  await expect(page.locator('#w-chart polyline')).toHaveCount(3);
  await expect(page.locator('#w-chart circle')).toHaveCount(1);
  await page.evaluate(() => window.tvTest.fill({ key: 'data:today', kind: 'data', card: true, kicker: 'The numbers', why: "How Britain's trains have run today", chart: 'punctuality', stats: [] }));
  await expect(page.locator('#card-chart polyline')).toHaveCount(2);
});

test('the panel under the graph: one at a time with a dot for each, its list never cut in half at the bottom', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  // Eight companies by name and the rest together: every one listed, "Others" too.
  const names = ['Northern', 'Southern', 'ScotRail', 'Great Western Railway', 'Govia Thameslink Railway', 'South Western Railway',
    'London Overground', 'West Midlands Trains'];
  const share = { total: 1000, parts: [...names.map((operator, i) => ({ operator, trains: 100 - i * 5, on_time: 80 + i, share: 10 - i })),
    { operator: 'Others', trains: 240, on_time: null, companies: 16, share: 24 }] };
  const stations = Array.from({ length: 30 }, (_, i) => ({ station: `Station ${i}`, trains: 30 - i }));
  const sky = { up: 327, military: 1, rows: [{ label: 'Next touchdown', value: 'Landing', detail: 'BAW323 at Heathrow' }] };
  await page.evaluate((w) => window.tvTest.widgets(w), { punctuality: { now: 95, history: [] }, share, stations, sky, weather: {} });
  expect(await page.evaluate(() => window.tvTest.rotor('share'))).toBe('share');
  await expect(page.locator('#w-rotor-title')).toHaveText('Who\'s running the trains');
  await expect(page.locator('#w-share-total')).toHaveText('1,000');
  await expect(page.locator('#w-share-bar i')).toHaveCount(9);
  await expect(page.locator('#w-share .sh')).toHaveCount(9);
  await expect(page.locator('#w-share .sh').first()).toContainText('Northern');
  await expect(page.locator('#w-share .sh').first()).toContainText('80% on time');
  await expect(page.locator('#w-share .sh').last()).toContainText('16 more');
  const colours = await page.evaluate(() => [...document.querySelectorAll('#w-share-bar i')].map((e) => e.style.background));
  expect(new Set(colours).size).toBe(9);                             // no two companies the same colour
  // No freight sent: no freight panel, and no dot for one. Share, sky, stations, weather, latest trains.
  await expect(page.locator('#w-pages i')).toHaveCount(5);
  for (const name of ['share', 'stations']) {
    expect(await page.evaluate((n) => window.tvTest.rotor(n), name)).toBe(name);
    const fit = await page.evaluate(() => { const card = document.getElementById('w-rotor');
      return { over: card.scrollHeight - card.clientHeight, rows: card.querySelectorAll('.rpage.on .bar, .rpage.on .sh').length }; });
    expect(fit.over).toBeLessThanOrEqual(1);
    expect(fit.rows).toBeGreaterThanOrEqual(5);
  }
  await expect(page.locator('.rpage.on')).toHaveCount(1);
});

test('freight on the move: from, to, and a bar for how far along', async ({ page }) => {
  await open(page);
  const freight = { moving: 148, rows: [{ headcode: '4M23', from: 'Felixstowe North FLT', to: 'Trafford Park FLT', along: 62, miles: 231, operator: 'Freightliner' }] };
  await page.evaluate((w) => window.tvTest.widgets(w), { punctuality: { now: 95, history: [] }, freight, weather: {} });
  expect(await page.evaluate(() => window.tvTest.rotor('freight'))).toBe('freight');
  await expect(page.locator('#w-rotor-title')).toHaveText('Freight on the move');
  await expect(page.locator('#w-freight-moving')).toHaveText('148');
  await expect(page.locator('#w-freight .fr-top')).toHaveText('4M23Felixstowe North FLT → Trafford Park FLT');
  expect(await page.locator('#w-freight .fr-track i').getAttribute('style')).toContain('width:62%');
  await expect(page.locator('#w-freight small')).toHaveText('62% of the way · 231 miles in all · Freightliner');
});

test('the totals tick on every second from the last snapshot, and never go backwards', async ({ page }) => {
  await open(page);
  const at = 1_800_000_000;
  const counters = (value) => ({ at, since: '5am', rows: [{ key: 'miles', label: 'Miles run by trains', value, per_second: 20 },
    { key: 'journeys', label: 'Rail journeys', estimate: true, value: 2 * value, per_second: 100 }] });
  await page.evaluate((c) => window.tvTest.widgets({ punctuality: { now: 95, history: [] }, weather: {}, counters: c }), counters(400000));
  await expect(page.locator('#w-counters')).toBeVisible();
  await expect(page.locator('#c-journeys-since')).toHaveText('since 5am · estimate');
  await expect(page.locator('#c-miles-since')).toHaveText('since 5am');
  expect(await page.evaluate((t) => window.tvTest.counters(t), at)).toEqual({ miles: '400,000', journeys: '800,000' });
  expect(await page.evaluate((t) => window.tvTest.counters(t), at + 10)).toEqual({ miles: '400,200', journeys: '801,000' });
  // The next snapshot measured a little less than the ticking had reached: it holds, then carries on.
  await page.evaluate((c) => window.tvTest.widgets({ punctuality: { now: 95, history: [] }, weather: {}, counters: c }), counters(400100));
  expect(await page.evaluate((t) => window.tvTest.counters(t), at + 2)).toEqual({ miles: '400,200', journeys: '801,000' });
  expect(await page.evaluate((t) => window.tvTest.counters(t), at + 20)).toEqual({ miles: '400,500', journeys: '802,200' });
  // A lost feed does not run on for ever.
  expect(await page.evaluate((t) => window.tvTest.counters(t), at + 86400)).toEqual({ miles: '401,900', journeys: '809,200' });
});

test('the locator: Britain with a box round the view; a dot for a close-up, nothing for the whole country', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate(() => window.tvTest.view(53.48, -2.24, 9));          // around Manchester
  let loc = await page.evaluate(() => window.tvTest.locator());
  expect(loc.hidden).toBe(false);
  const [x, y, w, h] = loc.box;
  expect(x + w / 2).toBeGreaterThan(190); expect(x + w / 2).toBeLessThan(215);   // Manchester, on a 300-wide outline
  expect(y + h / 2).toBeGreaterThan(310); expect(y + h / 2).toBeLessThan(345);
  await page.evaluate(() => window.tvTest.view(51.5, -0.12, 12.5));        // a few streets: a dot, not a speck of a box
  loc = await page.evaluate(() => window.tvTest.locator());
  expect(loc).toMatchObject({ hidden: false, box: null, spot: true });
  await page.evaluate(() => window.tvTest.view(54.3, -2.6, 6));            // the whole country: the map is the outline
  expect((await page.evaluate(() => window.tvTest.locator())).hidden).toBe(true);
  // In the map's own window, clear of the card beside it.
  await page.evaluate(() => window.tvTest.view(53.48, -2.24, 9));
  const box = await page.evaluate(() => { const r = (id) => document.getElementById(id).getBoundingClientRect();
    return { loc: r('locator'), frame: r('frame'), scene: r('scene') }; });
  expect(box.loc.right).toBeLessThanOrEqual(box.frame.right);
  expect(box.loc.bottom).toBeLessThanOrEqual(box.frame.bottom);
  expect(box.loc.right).toBeLessThan(box.scene.left);
});

test('the weather where the map is sits in the top strip: the city\'s temperature, rain if there is any, the sun under the date', async ({ page }) => {
  await open(page);
  const base = { key: 'trains:Leeds', kind: 'trains', kicker: 'Trains', why: 'Trains around Leeds', stats: [], list: [], sun: 'Sunset 15:52' };
  await page.evaluate((s) => window.tvTest.fill(s), { ...base, temp: 'Leeds 6°C', weather: { place: 'Leeds', temp_c: 6, rain: 'Light rain' } });
  await expect(page.locator('#wx')).toBeVisible();
  await expect(page.locator('#wx-temp')).toHaveText('6°C');
  await expect(page.locator('#wx-place')).toHaveText('Leeds');
  await expect(page.locator('#local')).toHaveText('Light rain');
  await expect(page.locator('#sun')).toHaveText('Sunset 15:52');
  await page.evaluate((s) => window.tvTest.fill(s), { ...base, temp: 'Leeds 6°C' });           // an older server: the temperature alone
  await expect(page.locator('#wx-temp')).toHaveText('6°C');
  await expect(page.locator('#wx-place')).toHaveText('Leeds');
  await expect(page.locator('#local')).toHaveText('');
  await page.evaluate((s) => window.tvTest.fill(s), { ...base, key: 'overview', sun: '' });       // the whole country: no weather
  await expect(page.locator('#wx')).toBeHidden();
});

test('a scene about one plane: the rest are smaller and fainter, and only it carries a data block', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate(() => window.tvTest.view(51.47, -0.3, 10));
  await page.evaluate(() => window.tvTest.scene({ key: 'plane:x', kind: 'planes', stats: [{ value: 'BAW1', label: 'callsign' }] }));
  await page.evaluate(() => window.tvTest.planes([
    ['a', 51.47, -0.30, 270, '', 'BAW1', 2000, 160, -1], ['a', 51.45, -0.22, 270, '', 'EZY2', 3000, 180, -1],
    ['a', 51.49, -0.35, 90, 'm', 'RRR1', 5000, 300, 0]]));
  await expect(page.locator('.atc-block')).toHaveCount(1);
  await expect(page.locator('.atc-block')).toContainText('BAW1');
  await expect(page.locator('.plane.dim')).toHaveCount(1);                    // EZY2; the military jet stays bright
});

test('landings: the title\'s count goes down with the tile under it as planes touch down', async ({ page }) => {
  await open(page);
  const scene = { kind: 'landings', key: 'landings:Heathrow', place: 'Heathrow', lat: 51.47, lon: -0.4543, card: true, why: '3 aircraft lining up to land at Heathrow',
    marks: [{ label: 'KLM61T · 1 min', tone: 'air' }, { label: 'QFA2 · 2 min', tone: 'air' }, { label: 'BAW9 · 4 min', tone: 'air' }],
    stats: [{ value: '1 min', label: 'next touchdown', at: Date.now() / 1000 + 60 }, { value: '3', label: 'on the way in' }],
    list_title: 'Next to land', list: [{ main: 'KLM61T  Boeing 737', value: '1 min' }, { main: 'QFA2  Airbus A380', value: '2 min' }, { main: 'BAW9  Airbus A320', value: '4 min' }] };
  await page.evaluate((s) => { window.tvTest.scene(s); window.tvTest.fill(s); window.tvTest.touchdown('KLM61T', s); }, scene);
  await expect(page.locator('#why')).toHaveText('2 aircraft lining up to land at Heathrow');
  await expect(page.locator('#stats .stat').nth(1)).toContainText('2');
});

test('the scene\'s own tags never sit on each other, and train headcodes keep clear of them, the cards and the bottom bar', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate(() => window.tvTest.view(51.5, -0.1, 10.4));
  const at = await page.evaluate(() => window.tvTest.point(860, 520));
  const s = { key: 'national:sky', kind: 'data', lat: 51.5, lon: -0.1, zoom: 10.4, layers: 't',
    marks: [{ lat: at[0], lon: at[1], label: 'A380', tone: 'rare' }, { lat: at[0], lon: at[1], label: 'A380', tone: 'rare' }, { lat: at[0], lon: at[1], label: 'A350', tone: 'rare' }] };
  const tags = await page.evaluate((x) => { window.tvTest.scene(x); return window.tvTest.marks(x); }, s);
  expect(tags.length).toBe(2);                                          // the third had nowhere clear to go
  const [a, b] = tags.map((t) => t.box);
  expect(a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]).toBe(false);
  // Trains: one right by the tags, one under the widgets, one just above the bottom bar, and one in the clear.
  const rows = await page.evaluate(() => [
    ['t', ...window.tvTest.point(860, 500), 0, '2A01'], ['t', ...window.tvTest.point(440, 600), 0, '2B02'],
    ['t', ...window.tvTest.point(700, 975), 0, '2C03'], ['t', ...window.tvTest.point(700, 300), 0, '2D04']]);
  expect(await page.evaluate((r) => window.tvTest.headcodes(r), rows)).toEqual(['2D04']);
});

test('the sun\'s tag never runs on under the scene card: it goes to the other side of the line, or is left off', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate(() => { window.tvTest.fill({ key: 'x', kind: 'data', card: true, kicker: 'The numbers', why: 'Aircraft over the UK through the day', stats: [], list: [] });
    document.querySelector('#scene').classList.remove('out'); window.tvTest.view(53.5, -1.5, 6.4); });
  const seen = [];
  for (let minute = 0; minute <= 80; minute += 4) {                  // the line sweeps west across the screen through the morning
    const iso = new Date(Date.parse('2026-12-16T07:20:00Z') + minute * 60000).toISOString();
    seen.push(await page.evaluate((t) => {
      window.tvTest.sun(t);
      const tag = document.querySelector('.sun-tag');
      if (!tag || tag.style.visibility === 'hidden') return null;
      const a = tag.getBoundingClientRect(), b = document.querySelector('#scene').getBoundingClientRect();
      return { west: tag.classList.contains('west'), under: a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom };
    }, iso));
  }
  const shown = seen.filter(Boolean);
  expect(shown.length).toBeGreaterThan(3);
  expect(shown.filter((s) => s.under)).toEqual([]);
  expect(shown.some((s) => s.west)).toBe(true);                       // near the card it went to the other side
});

// --- the screen's empty space, filled

const sample = (iso, onTime, trains = 1500, aircraft = 400) => ({ t: iso, on_time: onTime, trains, aircraft });
const DAY = ['12:06', '12:31', '13:01', '14:01', '15:01', '16:01', '17:01', '18:01', '19:01'].map((h, i) => sample(`2026-12-14T${h}+00:00`, 80 + (i % 4), 1500, 400 - i * 10));
const WIDGETS = {
  punctuality: { now: 83, history: DAY, today: DAY },
  delays: [1, 2, 3, 4, 5].map((i) => ({ train: `1A0${i} to York`, operator: 'LNER', minutes: 120 - i * 10 })),
  sky: { up: 255, military: 2, rows: [{ label: 'Next touchdown', value: '1 min', detail: 'BAW347N at Heathrow' },
    { label: 'Landed today', value: '699', detail: 'at six big airports, since midnight' }, { label: 'People on board', value: 'about 33,000', detail: 'estimated' },
    { label: 'Highest', value: '42,100 ft', detail: 'GLF4' }, { label: 'Fastest', value: '566 kt', detail: 'Boeing 737-800' }] },
  weather: { flood_warnings: 0, flood_alerts: 24, weather_warnings: 0, raining: 3, cities: 20, wettest: { place: 'Aberdeen', mm_h: 3.5 },
    wet: [{ place: 'Aberdeen', mm_h: 3.5 }, { place: 'Glasgow', mm_h: 1.2 }, { place: 'Leeds', mm_h: 0.6 }],
    warmest: { place: 'Exeter', temp_c: 9 }, coldest: { place: 'Aberdeen', temp_c: 2 } },
  airports: { rows: ['Heathrow', 'Gatwick', 'Manchester', 'Stansted', 'Edinburgh', 'Birmingham'].map((airport, i) => ({ airport, arr: 40 - i * 6, dep: 38 - i * 6 })) },
};

test('a short card fills its column with live numbers that suit its story; a full one is left as it is', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate((w) => window.tvTest.widgets(w), WIDGETS);
  const card = async (scene) => page.evaluate((s) => {
    window.tvTest.fill(s);
    const el = document.getElementById('scene');
    return { extras: window.tvTest.extras(), height: el.scrollHeight, rows: el.querySelectorAll('#list .row').length };
  }, scene);
  // "Every train running across Great Britain": three numbers, then two thirds of an empty column.
  const overview = await card({ key: 'overview', kind: 'overview', kicker: 'Right now', why: 'Every train running across Great Britain',
    stats: [{ value: '1,728', label: 'trains running' }, { value: '82%', label: 'on time' }, { value: '252', label: 'aircraft up' }], list: [] });
  expect(overview.extras).toEqual(['GB trains on time today', 'Running latest now']);
  expect(overview.height).toBeLessThanOrEqual(848);
  expect(overview.height).toBeGreaterThan(640);                       // the column used, not a third of it
  // A plane's story: the skies, not the railway.
  const plane = await card({ key: 'plane:1', kind: 'planes', kicker: 'In the sky', why: 'Look up: Airbus A380 over London',
    stats: [{ value: '36,000 ft', label: 'altitude' }, { value: '480 kt', label: 'speed' }, { value: 'UAE4CK', label: 'callsign' }],
    list_title: 'About this aircraft', list: [{ main: 'Airbus A380', sub: 'Emirates', value: '' }] });
  expect(plane.extras[0]).toBe('In the sky now');
  expect(plane.height).toBeLessThanOrEqual(848);
  // A board of departures that fills the card: nothing added, and none of its trains dropped for extras.
  const rows = Array.from({ length: 12 }, (_, i) => ({ main: `19:${10 + i} Leeds`, sub: 'Northern', value: 'On time' }));
  const full = await card({ key: 'board:LDS', kind: 'board', kicker: 'Departures', why: 'Next trains from Leeds', stats: [], list_title: 'Departures', list: rows });
  expect(full.extras).toEqual([]);
  expect(full.rows).toBeGreaterThanOrEqual(8);                       // as many as fit with nothing added
  expect(full.height).toBeGreaterThan(780);
  // The next story starts clean: no extras left over from the last.
  const after = await card({ key: 'overview', kind: 'overview', kicker: 'Right now', why: 'Every train running across Great Britain', stats: [], list: [] });
  expect(after.extras).toEqual(['GB trains on time today', 'Running latest now']);
  expect(await page.locator('#extra .extra-part').count()).toBe(2);
});

test('a start-up reading before hours of nothing is left out of the day\'s graph', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  // 22 trains "100% on time" at 06:45, just after a restart; then nothing till noon.
  const history = [sample('2026-12-14T06:45+00:00', 100, 22), ...DAY];
  await page.evaluate((h) => window.tvTest.widgets({ punctuality: { now: 83, history: h, today: h } }), history);
  await expect(page.locator('#w-chart polyline')).toHaveCount(1);
  await expect(page.locator('#w-chart circle')).toHaveCount(0);
  const chart = await page.evaluate(() => window.tvTest.chart());
  expect(chart.from).toBe('12:06');
  const xs = await page.evaluate(() => document.querySelector('#w-chart polyline').getAttribute('points').split(' ').map((p) => Number(p.split(',')[0])));
  expect(xs[0]).toBeLessThan(5);                                     // the line starts at the left, not 40% across
});

test('the weather and airports pages fill the panel: rain by city, the warmest and coldest, a bar for each airport', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page);
  await page.evaluate((w) => window.tvTest.widgets(w), WIDGETS);
  const filled = () => page.evaluate(() => {
    const card = document.getElementById('w-rotor'), page = card.querySelector('.rpage.on');
    return { over: card.scrollHeight - card.clientHeight, gap: card.getBoundingClientRect().bottom - page.getBoundingClientRect().bottom };
  });
  expect(await page.evaluate(() => window.tvTest.rotor('weather'))).toBe('weather');
  await expect(page.locator('#w-weather .r')).toHaveCount(5);
  await expect(page.locator('#w-weather')).toContainText('Warmest city');
  await expect(page.locator('#w-weather')).toContainText('Exeter');
  await expect(page.locator('#w-wet .bar')).toHaveCount(3);
  await expect(page.locator('#w-wet .bar').first()).toContainText('Aberdeen');
  let fit = await filled();
  expect(fit.over).toBeLessThanOrEqual(1);
  expect(fit.gap).toBeLessThan(90);                                  // not two thirds of the panel empty
  expect(await page.evaluate(() => window.tvTest.rotor('airports'))).toBe('airports');
  await expect(page.locator('#w-airports .ap')).toHaveCount(6);
  await expect(page.locator('#w-airports .ap').first()).toContainText('40 in · 38 out');
  const widths = await page.evaluate(() => [...document.querySelectorAll('#w-airports .ap-track i')].slice(0, 2).map((i) => parseFloat(i.style.width)));
  expect(widths[0]).toBeCloseTo(100 * 40 / 78, 0);                   // the busiest airport's bar fills the track
  fit = await filled();
  expect(fit.over).toBeLessThanOrEqual(1);
  expect(fit.gap).toBeLessThan(90);
});

test('"Did you know?" comes up once every ten minutes at most, not every other card', async ({ page }) => {
  await open(page);
  const list = [];
  for (let i = 0; i < 6; i += 1) list.push({ key: `fact:${i}`, kind: 'fact', card: true, lat: 52, lon: -1, zoom: 8, score: 40 });
  for (let i = 0; i < 4; i += 1) list.push({ key: `data:${i}`, kind: 'data', card: true, lat: 52, lon: -1, zoom: 6, score: 30 });
  for (let i = 0; i < 10; i += 1) list.push({ key: `trains:${i}`, kind: i % 2 ? 'trains' : 'planes', lat: 52, lon: -1, zoom: 9, score: 30 });
  const at = await page.evaluate((l) => {
    window.tvTest.use(l);
    const facts = [];
    for (let i = 0; i < 45; i += 1) { window.__now += 40000; if (window.tvTest.pick().kind === 'fact') facts.push(window.__now); }
    return facts;
  }, list);
  // Thirty minutes of stories: three facts at most, ten minutes apart.
  expect(at.length).toBeGreaterThanOrEqual(2);
  expect(at.length).toBeLessThanOrEqual(3);
  for (let i = 1; i < at.length; i += 1) expect(at[i] - at[i - 1]).toBeGreaterThanOrEqual(10 * 60 * 1000);
});

test('a journey\'s two airports share their line: a long name gets the room a short one leaves, never cut mid-word', async ({ page }) => {
  await open(page);
  const names = await page.evaluate(() => [
    window.tvTest.endNames('Cincinnati Northern Kentucky International Airport', 'Brussels Airport'),
    window.tvTest.endNames('Cincinnati Northern Kentucky International Airport', 'Sheremetyevo Alexander S. Pushkin International Airport'),
    window.tvTest.endNames('London Heathrow', 'Singapore Changi')]);
  expect(names[0]).toEqual(['Cincinnati Northern Kentucky', 'Brussels']);
  // Both long: each half the line, cut at a word.
  expect(names[1]).toEqual(['Cincinnati Northern…', 'Sheremetyevo Alexander…']);
  expect(names[2]).toEqual(['London Heathrow', 'Singapore Changi']);
  // On the card, the long name fits beside the short one: the two never meet.
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.evaluate(() => window.tvTest.fill({ key: 'plane:tay', kind: 'planes', kicker: 'In the sky', why: 'Look up: Boeing 747-400 55 km south-west of Glasgow',
    stats: [], list: [], chart: 'journey', journey: { from: { code: 'CVG', name: 'Cincinnati Northern Kentucky International Airport' },
      to: { code: 'BRU', name: 'Brussels Airport' }, flown_mi: 3710, to_go_mi: 475, along: 0.89 } }));
  const box = await page.evaluate(() => [...document.querySelectorAll('#card-chart .j-name')].map((t) => { const r = t.getBoundingClientRect(); return [r.left, r.right, t.textContent]; }));
  expect(box[0][2]).toBe('Cincinnati Northern Kentucky');
  expect(box[0][1]).toBeLessThan(box[1][0] - 20);
});

test('the channel\'s own pick from its chat line says it was spotted, not asked for', async ({ page }) => {
  await open(page);
  const got = await page.evaluate(() => {
    window.tvTest.fill({ key: 'request:own-own1', kind: 'planes', request: true, spotted: true, asked_by: 'UK Activity Radar', news: true,
      score: 99, lat: 53.8, lon: -1.55, zoom: 9, kicker: 'Spotted · UAE18', why: 'Look up: Airbus A380 over Leeds', stats: [], list: [] });
    const strip = document.getElementById('breaking');
    return { hidden: strip.hidden, text: strip.textContent.trim() };
  });
  expect(got).toEqual({ hidden: false, text: 'Spotted live · posted in the chat' });
});

// --- Self-care: a new version or a stall, and the screen reloads itself.
async function openStamped(page, { query = 'test=1&refresh=on', build = 'aaaaaaaaaaaa', feed = () => ({ scenes: scenes(), build: 'aaaaaaaaaaaa' }), probe = () => 200 } = {}) {
  const html = () => String(read('tv.html')).replace('<meta name="tv-build" content="">', `<meta name="tv-build" content="${build}">`);
  await page.addInitScript(() => { window.__now = Date.parse('2026-12-14T12:00:00Z'); Date.now = () => window.__now; });
  await page.route('**/static/tv.js*', (r) => r.fulfill({ contentType: 'text/javascript', body: served('tv.js') }));
  await page.route('**/static/tv.css*', (r) => r.fulfill({ contentType: 'text/css', body: served('tv.css') }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: read('vendor/leaflet/leaflet.js') }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: read('vendor/leaflet/leaflet.css') }));
  await page.route('**/api/**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ scenes: [], lines: [], rows: [] }) }));
  await page.route('**/api/tv', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(feed()) }));
  await page.route(/tile\.openstreetmap\.org/, (r) => r.fulfill({ status: 404, body: '' }));
  await page.route(/\/tv\?/, (r) => {
    const url = new URL(r.request().url());
    if (url.searchParams.has('probe')) return r.fulfill({ status: probe(), contentType: 'text/html', body: probe() === 200 ? html() : 'Bad gateway' });
    if (url.searchParams.has('why')) return r.fulfill({ contentType: 'text/html', body: '<!doctype html><title>reloaded</title><p id="reloaded">reloaded</p>' });
    return r.fulfill({ contentType: 'text/html', body: html() });
  });
  await page.goto(`/tv?${query}`);
  await page.waitForFunction(() => window.tvTest);
}

test('self-care is on for the live screens and never while filming or testing', async ({ page }) => {
  await open(page);
  const on = await page.evaluate(() => [window.tvTest.selfCare.on, ...['', 'shorts=1&live=1', 'chat=off&sound=on', 'shorts=1', 'kinds=landings',
    'test=1', 'refresh=off', 'shorts=1&refresh=on'].map((q) => window.tvTest.selfCare.modes(q))]);
  expect(on).toEqual([false, true, true, true, false, false, false, false, true]);
});

test('after a deploy the screen reloads itself between two stories, behind its curtain, once the server answers', async ({ page }) => {
  let build = 'aaaaaaaaaaaa';
  await openStamped(page, { feed: () => ({ scenes: scenes(), build }) });
  expect(await page.evaluate(() => [window.tvTest.selfCare.on, window.tvTest.selfCare.build, window.tvTest.selfCare.reason()]))
    .toEqual([true, 'aaaaaaaaaaaa', '']);
  build = 'bbbbbbbbbbbb';
  await page.evaluate(() => window.tvTest.selfCare.feed());
  expect(await page.evaluate(() => window.tvTest.selfCare.reason())).toBe('');          // once could be a server mid-deploy
  await page.evaluate(() => window.tvTest.selfCare.feed());
  expect(await page.evaluate(() => window.tvTest.selfCare.reason())).toBe('update');
  await page.evaluate(() => window.tvTest.next());                                      // the next story is where it goes
  await page.waitForFunction(() => !document.getElementById('curtain').hidden);
  await page.waitForURL(/fresh=\d+&why=update/);
  await expect(page.locator('#reloaded')).toBeVisible();
});

test('with the server not answering, the screen keeps its picture and its stories instead of reloading to an error', async ({ page }) => {
  let build = 'aaaaaaaaaaaa';
  await openStamped(page, { feed: () => ({ scenes: scenes(), build }), probe: () => 502 });
  build = 'bbbbbbbbbbbb';
  await page.evaluate(async () => { await window.tvTest.selfCare.feed(); await window.tvTest.selfCare.feed(); });
  await page.evaluate(() => window.tvTest.next());
  await page.waitForTimeout(1500);
  expect(page.url()).toBe('http://radar.test/tv?test=1&refresh=on');
  expect(await page.evaluate(() => [document.getElementById('curtain').hidden, window.tvTest.selfCare.reason()])).toEqual([true, 'update']);
  // The story went on as usual: the card is filled, not left waiting on the reload.
  await page.waitForFunction(() => !document.getElementById('scene').classList.contains('out'), null, { timeout: 10000 });
});

test('a screen whose data or stories have stopped reloads itself', async ({ page }) => {
  await openStamped(page);
  expect(await page.evaluate(() => window.tvTest.selfCare.watchdog())).toBe('');
  expect(await page.evaluate(() => { window.tvTest.selfCare.stall(4.5 * 60 * 1000); return window.tvTest.selfCare.watchdog(); })).toBe('no-data');
  await page.waitForURL(/fresh=\d+&why=no-data/);
});

test('back from a self-reload, the curtain lifts as the first story arrives', async ({ page }) => {
  await openStamped(page, { query: 'test=1&fresh=1' });
  expect(await page.evaluate(() => [window.tvTest.selfCare.on, document.getElementById('curtain').hidden])).toEqual([false, false]);
  await page.waitForFunction(() => document.getElementById('curtain').hidden, null, { timeout: 15000 });
});

test('London live: six cameras on the card, each numbered as its pin on the map, and let go when the story ends', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.route('https://cams.test/**', (r) => (/\.jpg/.test(r.request().url())
    ? r.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="352" height="288"><rect width="352" height="288" fill="#567"/></svg>' })
    : r.fulfill({ status: 404, body: '' })));                       // no clips: the stills stay
  await open(page);
  const places = [['Piccadilly Circus', 51.51, -0.1347], ['Hyde Park Corner', 51.5027, -0.1527], ['Near Tower Bridge', 51.503, -0.079],
    ["King's Cross", 51.5308, -0.123], ['Elephant & Castle', 51.4946, -0.1005], ['Marble Arch', 51.5131, -0.1589]];
  const london = { key: 'london:1', kind: 'london', place: 'Central London', lat: 51.509, lon: -0.125, zoom: 14, layers: 't', seconds: 50, score: 40,
    kicker: 'London live', why: 'Live cameras around central London', stats: [], list: [], list_title: '', source: 'TfL traffic cameras. Powered by TfL Open Data',
    cameras: places.map(([name, lat, lon], i) => ({ name, lat, lon, url: `https://cams.test/${i}.jpg`, video: `https://cams.test/${i}.mp4` })),
    marks: places.map(([, lat, lon], i) => ({ lat, lon, pin: i + 1 })) };
  await page.evaluate((s) => { window.tvTest.use([s]); window.tvTest.next(); }, london);
  await expect(page.locator('.cam-pin')).toHaveText(['1', '2', '3', '4', '5', '6'], { timeout: 15000 });
  await expect(page.locator('#cams figcaption')).toHaveText(places.map(([name], i) => `${i + 1}${name}`));
  await expect(page.locator('#cams img').first()).toBeVisible();
  await expect(page.locator('#cams video.on')).toHaveCount(0);       // a clip that will not play never covers its still
  expect(await page.evaluate(() => [...document.querySelectorAll('#cams img')].every((i) => i.naturalWidth > 0))).toBe(true);
  // The whole wall and TfL's credit are on the card, uncut, and every pin is in the clear part of the map.
  const fit = await page.evaluate(() => {
    const card = document.getElementById('scene'), left = card.getBoundingClientRect().left;
    const side = document.querySelector('.widget').getBoundingClientRect().right;
    const pins = [...document.querySelectorAll('.cam-pin')].map((e) => e.getBoundingClientRect());
    return { cut: card.scrollHeight - card.clientHeight, inside: pins.every((r) => r.left > side && r.right < left && r.top > 100 && r.bottom < 970) };
  });
  expect(fit).toEqual({ cut: 0, inside: true });
  await expect(page.locator('#source')).toContainText('Powered by TfL Open Data');
  // A screen without the Inter font has taller, wider letters: still uncut.
  const other = await page.evaluate((s) => {
    const css = document.createElement('style');
    css.textContent = '* { font-family: "DejaVu Sans", Verdana, sans-serif !important; }';
    document.head.append(css);
    window.tvTest.fill(s);
    const card = document.getElementById('scene'), cut = card.scrollHeight - card.clientHeight;
    css.remove();
    return { cut, wall: document.querySelectorAll('#cams figure').length };
  }, london);
  expect(other).toEqual({ cut: 0, wall: 6 });
  // No train codes among the pins.
  expect(await page.evaluate(() => window.tvTest.headcodes([['t', 51.51, -0.12, 0, '1A23']]))).toEqual([]);
  // The next story takes the wall down, clips and all.
  await page.evaluate(() => window.tvTest.fill({ key: 'x', kind: 'data', kicker: 'Next', why: 'Another story', stats: [], list: [] }));
  await expect(page.locator('#cams')).toBeHidden();
  await expect(page.locator('#cams video')).toHaveCount(0);
});
