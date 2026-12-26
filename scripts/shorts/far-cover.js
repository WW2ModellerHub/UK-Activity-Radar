#!/usr/bin/env node
// Cover for the furthest-from-a-train-station Short.   node scripts/shorts/far-cover.js OUT.jpg
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'); const { chromium } = require('playwright');
const ROOT = path.resolve(__dirname, '../..'), out = path.resolve(process.argv[2] || 'far-cover.jpg');
(async () => {
  const server = http.createServer((q, a) => { const f = path.join(ROOT, decodeURIComponent(q.url.split('?')[0])); if (!f.startsWith(ROOT) || !fs.existsSync(f)) { a.writeHead(404); a.end(); return; } a.writeHead(200, { 'Content-Type': { '.html': 'text/html', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.json': 'application/json' }[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(a); }).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r)); const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/far.html`); await page.evaluate(() => window.ready);
  await page.evaluate(() => {
    // The whole country in station lights, and the ring that has to stretch 137 miles. The name stays a secret.
    const mid = [MX(-3.9), (MY(60.15) + MY(50.1)) / 2], w = (MY(60.15) - MY(50.1)) * 1080 / 985; view = () => [mid[0], mid[1] + w * 0.065, w]; render(2);
    const at = [60.153, -1.144], [x, y] = S(...at); g.globalAlpha = 1; g.beginPath(); for (let i = 0; i <= 120; i += 1) { const q = S(...from(at, 136.7, i / 120 * 2 * Math.PI)); if (i) g.lineTo(...q); else g.moveTo(...q); }
    g.fillStyle = '#ffd16633'; g.fill(); g.strokeStyle = '#ffd166'; g.lineWidth = 11; g.stroke(); text('???', x, y + 46, '900 150px Inter', '#ffd166', 26);
    document.querySelectorAll('.shade,h1,#says,.card,#src').forEach((e) => e.remove());
    document.body.insertAdjacentHTML('beforeend', '<style>.k{position:absolute;left:56px;font-weight:900;letter-spacing:-.05em;line-height:1;text-shadow:0 0 24px #030a14}</style><div class="k" style="top:140px;font-size:168px;color:#ffd166">FURTHEST</div><div class="k" style="top:308px;font-size:118px">from a train?</div>');
  });
  await page.screenshot({ path: out, type: 'jpeg', quality: 93 }); await browser.close(); server.close();
})();
