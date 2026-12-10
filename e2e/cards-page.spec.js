const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');

const script = fs.readFileSync(path.resolve(__dirname, '..', 'app/static/cards.js'));
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
const page_ = `<!doctype html><section class="share-card" data-card="/sky-now/card.png?fit=post&at=1" data-link="http://radar.test/sky-now?at=202612100700">
<textarea>UK sky at 07:00 http://radar.test/sky-now?at=202612100700</textarea>
<button data-share hidden>Share picture and words</button><button data-copy>Copy words</button>
<a data-x href="https://x.com/intent/post?text=UK" target="_blank">Post on X</a></section><script src="/static/cards.js"></script>`;

async function open(page, { files }) {
  await page.addInitScript(canShare => {
    window.matchMedia = query => ({ matches: query.includes('coarse'), addEventListener() {}, removeEventListener() {} });
    window.__shared = null;
    navigator.canShare = () => canShare;
    navigator.share = data => { window.__shared = { text: data.text, files: (data.files || []).map(f => [f.name, f.type, f.size]) }; return Promise.resolve(); };
  }, files);
  await page.context().route('https://x.com/**', route => route.fulfill({ contentType: 'text/html', body: 'x' }));
  await page.route('**/cards', route => route.fulfill({ contentType: 'text/html', body: page_ }));
  await page.route('**/static/cards.js', route => route.fulfill({ contentType: 'text/javascript', body: script }));
  await page.route('**/sky-now/card.png**', route => route.fulfill({ contentType: 'image/png', body: png }));
  await page.goto('/cards');
}

test('Post on X on the cards page hands X the picture, not just the words', async ({ page }) => {
  await open(page, { files: true });
  await expect(page.locator('[data-share]')).toBeVisible();     // the picture is in hand
  await page.locator('[data-x]').click();
  const shared = await page.evaluate(() => window.__shared);
  expect(shared.text).toContain('UK sky at 07:00');
  expect(shared.files).toHaveLength(1);
  expect(shared.files[0][1]).toBe('image/png');
});

test('without picture sharing, Post on X is still the plain X link', async ({ page }) => {
  await open(page, { files: false });
  const [popup] = await Promise.all([page.waitForEvent('popup'), page.locator('[data-x]').click()]);
  await popup.waitForURL(/x\.com\/intent\/post/);
  expect(await page.evaluate(() => window.__shared)).toBeNull();
});
