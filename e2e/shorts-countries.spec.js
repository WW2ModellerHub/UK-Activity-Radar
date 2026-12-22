// @ts-check
const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const { plan, cameraAt, wordsAt, priceAt, litAt, barAt, SECONDS } = require('../scripts/shorts/countries-plan');
const { encodeArgs } = require('../scripts/shorts/encode');

const DIR = path.join(__dirname, '..', 'scripts', 'shorts');
const read = (f) => fs.readFileSync(path.join(DIR, f), 'utf8');
const prices = JSON.parse(read('countries-prices.json'));
const P = plan(prices);

test('a month of trains: each price in pounds, cheapest first, and Britain last', () => {
  expect(P.slides.map((s) => [s.name, s.gbp])).toEqual([['Luxembourg', 0], ['Portugal', 17], ['Spain', 50], ['Germany', 56], ['Austria', 98], ['Britain', 562], ['all of Britain', 949]]);
  // Every price says which ticket it is for.
  for (const s of P.slides) expect(s.ticket.length).toBeGreaterThan(5);
  // On screen when its turn has settled, and nothing in between is left there.
  P.slides.forEach((s, i) => {
    const t = s.start + 1.4;
    expect(priceAt(P, t).value).toBe(s.gbp.toLocaleString('en-GB'));
    expect(P.slides.map((_, j) => wordsAt(P, j, t).on)).toEqual(P.slides.map((_, j) => (i === j ? 1 : 0)));
  });
  expect(barAt(P, 0).text).toBe('Britain in 10');
  expect(barAt(P, P.uk - 0.5).text).toBe('Britain in 1');
});

test('a month of trains never jumps, and its end runs into its start', () => {
  const FPS = 60;
  let before = null, moved = null;
  for (let i = 0; i <= SECONDS * FPS; i += 1) {
    const c = cameraAt(P, i / FPS);
    if (before) {
      // Where the corners and middle of the picture go from one frame to the next, in pixels.
      const now = [[-540, -1160], [540, -1160], [0, 0], [-540, 760], [540, 760]].map(([x, y]) => [
        (before.x + x / before.z - c.x) * c.z - x, -(before.y - y / before.z - c.y) * c.z - y]);
      for (const [k, v] of now.entries()) {
        expect(Math.hypot(...v)).toBeLessThan(65);
        if (moved) expect(Math.hypot(v[0] - moved[k][0], v[1] - moved[k][1])).toBeLessThan(4);      // no sudden start or stop
      }
      moved = now;
    }
    before = c;
  }
  const state = (t) => [cameraAt(P, t).x, cameraAt(P, t).y, cameraAt(P, t).z, priceAt(P, t).value, barAt(P, t).on, barAt(P, t).fill,
    ...P.slides.flatMap((s, i) => [wordsAt(P, i, t).on, ...(s.key ? [litAt(P, s, t).on, litAt(P, s, t).glow] : [])])]
    .map((x) => (typeof x === 'number' ? Math.round(x * 1e6) / 1e6 : x));
  expect(state(SECONDS)).toEqual(state(0));
});

test('a film that already loops is encoded without the fade', () => {
  const base = { frames: 'f', sound: 's.wav', out: 'o.mp4', fps: 60, seconds: 18 };
  expect(encodeArgs(base).join(' ')).toContain('xfade');
  const plain = encodeArgs({ ...base, fade: false });
  expect(plain.join(' ')).not.toContain('xfade');
  expect(plain.filter((x) => x === '-i')).toHaveLength(2);
  expect(plain[plain.length - 1]).toBe('o.mp4');
});

test('the page draws the words and the map', async ({ page }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route('http://shorts.local/**', (r) => (new URL(r.request().url()).pathname === '/plan.js'
    ? r.fulfill({ contentType: 'text/javascript', body: read('countries-plan.js') })
    : r.fulfill({ contentType: 'text/html; charset=utf-8', body: read('countries.html') })));
  await page.goto('http://shorts.local/');
  await page.evaluate(([p, g]) => window.setup(p, g), [P, JSON.parse(read('countries-map.json'))]);
  await page.evaluate(() => window.render(0));                                 // the very first frame says it all
  await expect(page.locator('#price')).toHaveText('£0a month');
  await expect(page.locator('#s0 .name')).toBeVisible();
  await expect(page.locator('#s0')).toContainText('Luxembourg');
  await page.evaluate((t) => window.render(t), P.uk + 3);
  await expect(page.locator('#price')).toHaveText('£562a month');
  await expect(page.locator('#s5')).toContainText('Just Reading to London.');
  await expect(page.locator('#s0 .name')).toBeHidden();
  // London and Reading sit on the picture, Reading to the west.
  const [r, l] = await Promise.all(['#reading', '#london'].map((s) => page.locator(s).boundingBox()));
  expect(r.x).toBeGreaterThan(60); expect(l.x + l.width).toBeLessThan(1020); expect(r.x + r.width).toBeLessThan(l.x);
  expect(errors).toEqual([]);
});
