// What every Short does in its first and last second: the words are on the
// very first frame (most watch muted and decide in a second), and the last
// half second fades into that first frame, so the loop has no seam.
const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const { encodeArgs, LOOP_SECONDS } = require('../scripts/shorts/encode');

const root = path.resolve(__dirname, '..');

async function serve(page, name) {
  await page.setViewportSize({ width: 1080, height: 1920 });
  await page.route(`**/__${name}`, (r) => r.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(root, `scripts/shorts/${name}.html`)) }));
  await page.route('**/static/vendor/leaflet/leaflet.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.js')) }));
  await page.route('**/static/vendor/leaflet/leaflet.css', (r) => r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(root, 'app/static/vendor/leaflet/leaflet.css')) }));
  await page.route(/tiles\.test/, (r) => r.fulfill({ status: 404, body: '' }));
  await page.goto(`/__${name}`);
}

test('a live story Short says what it is about on its very first frame', async ({ page }) => {
  await serve(page, 'story');
  const story = {
    kinds: 't', hook: { tag: 'RIGHT NOW · 21:15', title: 'This train is **53 minutes** late.', sub: "Here's what's holding it up." }, end: { title: 'End', sub: '' },
    focus: { lat: 50.85, lon: -1.18, zoom: 11, tone: 'red', label: '1T49', match: '1T49' },
    cards: [{ big: '1T49', title: 'London Waterloo to Portsmouth Harbour' }, { kicker: 'Why is it late?', title: 'A signal fault' }],
  };
  await page.evaluate((s) => window.setup('https://tiles.test/{z}/{x}/{y}.png', [], { national: [], detail: [] }, s), story);
  const first = await page.evaluate(() => {
    window.render(0);
    const on = (id) => Number(getComputedStyle(document.getElementById(id)).opacity);
    return { hook: on('hook'), sub: on('hook-sub'), visible: getComputedStyle(document.getElementById('hook')).visibility };
  });
  expect(first).toEqual({ hook: 1, sub: 1, visible: 'visible' });
});

test('a time-lapse Short says what it is about on its very first frame', async ({ page }) => {
  await serve(page, 'lapse');
  const T0 = Date.parse('2026-12-18T16:00:00Z');
  const recording = {
    mode: 'area', theme: 'brand', view: { center: [51.15, -0.18], zoom: 10, drift: 0 }, tracks: [],
    samples: [0, 1].map((i) => ({ t: T0 + i * 60000, stats: [{ value: '0', label: 'landed' }] })), speedup: 120,
    story: { name: 'test', hook: { tag: '1 HOUR IN 30 SECONDS', title: 'A plane lands at **Gatwick** every 2.3 minutes' },
      hud: { kicker: 'k', title: 't' }, end: { title: 'e', sub: 's' } },
  };
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 30), recording);
  const hook = await page.evaluate(() => { window.render(0); return Number(getComputedStyle(document.getElementById('hook')).opacity); });
  expect(hook).toBe(1);
  expect(await page.locator('#hook-title').innerText()).toBe('A plane lands at Gatwick every 2.3 minutes');
});

test('a long time-lapse tag stays on one line, a size smaller, and a short one keeps its size', async ({ page }) => {
  await serve(page, 'lapse');
  const T0 = Date.parse('2026-12-19T07:00:00Z');
  const recording = (tag) => ({
    mode: 'area', theme: 'brand', view: { center: [51.49, -0.36], zoom: 10, drift: 0 }, tracks: [],
    samples: [0, 1].map((i) => ({ t: T0 + i * 60000, stats: [{ value: '0', label: 'took off' }] })), speedup: 160,
    story: { name: 'test', hook: { tag, title: 'A plane takes off from **Heathrow** every 92 seconds' }, hud: { kicker: 'k', title: 't' }, end: { title: 'e', sub: 's' } },
  });
  const measure = () => {
    const el = document.getElementById('hook-tag');
    return { size: parseFloat(getComputedStyle(el).fontSize), height: el.offsetHeight, fits: el.offsetWidth <= document.getElementById('hook').clientWidth };
  };
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 45), recording('1 HOUR IN 30 SECONDS'));
  const short = await page.evaluate(measure);
  expect(short.size).toBe(30);
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 45), recording('CHRISTMAS GETAWAY · 2 HOURS IN 45 SECONDS'));
  const long = await page.evaluate(measure);
  expect(long.fits).toBe(true);
  expect(long.size).toBeLessThan(30);
  expect(long.size).toBeGreaterThanOrEqual(22);
  expect(long.height).toBeLessThan(short.height * 1.2);                 // one line, not two
});

test('the film ends by fading into its own first frame, so the loop has no seam', () => {
  const args = encodeArgs({ frames: '/f', sound: '/f/sound.wav', out: '/o.mp4', fps: 30, seconds: 34 });
  const graph = args[args.indexOf('-filter_complex') + 1];
  expect(LOOP_SECONDS).toBe(0.5);
  // The second input is the first frame, held for the fade.
  expect(args.slice(args.indexOf('-loop'), args.indexOf('-loop') + 7)).toEqual(['-loop', '1', '-framerate', '30', '-t', '0.5', '-i']);
  expect(args).toContain(path.join('/f', '00000.jpg'));
  expect(graph).toContain('xfade=transition=fade:duration=0.5:offset=33.500');
  // Still the full length, sound and all.
  expect(args.slice(args.indexOf('-t', args.indexOf('-map')), args.indexOf('-t', args.indexOf('-map')) + 2)).toEqual(['-t', '34']);
  expect(args).toContain('2:a');
});
