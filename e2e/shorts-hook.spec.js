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
  await page.route('**/__shorts/*.js', (r) => r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(root, 'scripts/shorts', path.basename(new URL(r.request().url()).pathname))) }));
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

function festiveRecording(festive) {
  const T0 = Date.parse('2026-12-19T07:00:00Z');
  return {
    mode: 'area', theme: 'brand', view: { center: [51.49, -0.36], zoom: 10, drift: 0 }, tracks: [], ...(festive ? { festive: true } : {}),
    samples: [0, 1].map((i) => ({ t: T0 + i * 60000, stats: [{ value: '0', label: 'took off' }] })), speedup: 160,
    story: { name: 'test', hook: { tag: 'CHRISTMAS GETAWAY', title: 'x' }, hud: { kicker: 'k', title: 't' },
      end: { title: '78 take-offs', sub: 's', ...(festive ? { greeting: 'Merry Christmas' } : {}) } },
  };
}

test('a festive film snows and twinkles, wears a hat, and wishes a Merry Christmas; a plain one does none of it', async ({ page }) => {
  await serve(page, 'lapse');
  const look = () => {
    window.render(46.5);
    const d = document.getElementById('frost').getContext('2d').getImageData(0, 0, 1080, 1920).data;
    let inked = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) inked += 1;
    const shown = (sel) => getComputedStyle(document.querySelector(sel)).display !== 'none';
    return { frost: shown('#frost'), inked, hat: shown('.brand .hat'), greet: shown('#end-greet') ? document.getElementById('end-greet').textContent : null };
  };
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 45), festiveRecording(true));
  const merry = await page.evaluate(look);
  expect(merry.frost).toBe(true);
  expect(merry.inked).toBeGreaterThan(2000);                             // snow and lights drawn
  expect(merry.hat).toBe(true);
  expect(merry.greet).toBe('Merry Christmas');
  await page.reload();
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 45), festiveRecording(false));
  const plain = await page.evaluate(look);
  expect(plain).toMatchObject({ frost: false, inked: 0, hat: false, greet: null });
});

test('the snow and lights never jump: the same moment draws the same picture, and each flake moves a few pixels a frame', async ({ page }) => {
  await serve(page, 'lapse');
  await page.evaluate((r) => window.setup('https://tiles.test/{z}/{x}/{y}.png', r, [], 45), festiveRecording(true));
  const result = await page.evaluate(() => {
    const picture = (t) => { window.render(t); return Array.from(document.getElementById('frost').getContext('2d').getImageData(0, 0, 1080, 400).data).join(','); };
    const same = picture(12.3) === (picture(30), picture(12.3));
    // Every frame of a 49-second film: a flake moves at most a few pixels, unless it
    // is going round from the bottom to the top, out of the picture both times.
    let worst = 0, seenJump = false;
    for (let f = 0; f < 49 * 30; f += 1) {
      const a = window.snowAt(f / 30), b = window.snowAt((f + 1) / 30);
      a.forEach((p, i) => {
        const d = Math.hypot(b[i][0] - p[0], b[i][1] - p[1]);
        const outside = (y) => y < -10 || y > 1930;
        if (d > 20) { if (!outside(p[1]) || !outside(b[i][1])) seenJump = true; } else worst = Math.max(worst, d);
      });
    }
    // Bulbs brighten and dim gently: never more than a tenth of the way in one frame.
    let flicker = 0;
    for (let f = 0; f < 49 * 30; f += 1) {
      const a = window.bulbsAt(f / 30), b = window.bulbsAt((f + 1) / 30);
      a.forEach((x, i) => { flicker = Math.max(flicker, Math.abs(b[i][3] - x[3])); });
    }
    return { same, worst, seenJump, flicker, flakes: window.snowAt(0).length };
  });
  expect(result.same).toBe(true);
  expect(result.seenJump).toBe(false);
  expect(result.worst).toBeLessThan(6);
  expect(result.flicker).toBeLessThan(0.1);
  expect(result.flakes).toBe(150);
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
