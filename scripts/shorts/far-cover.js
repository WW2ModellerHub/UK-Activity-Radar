#!/usr/bin/env node
// Cover for the furthest-from-a-train-station Short.   node scripts/shorts/far-cover.js OUT.jpg
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'); const { chromium } = require('playwright');
const ROOT = path.resolve(__dirname, '../..'), out = path.resolve(process.argv[2] || 'far-cover.jpg');
(async () => {
  const server = http.createServer((q, a) => { const f = path.join(ROOT, decodeURIComponent(q.url.split('?')[0])); if (!f.startsWith(ROOT) || !fs.existsSync(f)) { a.writeHead(404); a.end(); return; } a.writeHead(200, { 'Content-Type': { '.html': 'text/html', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.json': 'application/json' }[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(a); }).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r)); const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/far-cover.html`); await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: out, type: 'jpeg', quality: 93 }); await browser.close(); server.close();
})();
