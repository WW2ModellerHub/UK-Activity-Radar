#!/usr/bin/env node
// Cover for the million satellites Short: the same real view, tonight and in 2040.   node scripts/shorts/sky-cover.js OUT.jpg [globe]
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'); const { chromium } = require('playwright');
const ROOT = path.resolve(__dirname, '../..'), out = path.resolve(process.argv[2] || 'sky-cover.jpg');
(async () => {
  const server = http.createServer((q, a) => { const f = path.join(ROOT, decodeURIComponent(q.url.split('?')[0])); if (!f.startsWith(ROOT) || !fs.existsSync(f)) { a.writeHead(404); a.end(); return; } a.writeHead(200, { 'Content-Type': { '.html': 'text/html', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.json': 'application/json' }[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(a); }).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r)); const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  await page.goto(`http://127.0.0.1:${server.address().port}/scripts/shorts/sky.html`); await page.evaluate(() => window.ready);
  await page.evaluate((globeOne) => {
    const strip = () => document.querySelectorAll('.shade,h1,#says,#hud,.card,#src').forEach((e) => e.remove()), css = '<style>.k{position:absolute;left:56px;font-weight:900;letter-spacing:-.045em;line-height:1}.tag{background:#020610e6;border-radius:20px;padding:12px 26px 16px;font-size:92px}</style>', note = '<div style="position:absolute;left:56px;top:1700px;font-size:30px;font-weight:650;color:#a9bccb">Simulated, if all 1 million satellites fly</div>';
    if (globeOne) { globe(11, 500); strip(); document.body.insertAdjacentHTML('beforeend', `${css}<div class="k" style="top:140px;font-size:170px;color:#ffd166">1 MILLION</div><div class="k" style="top:312px;font-size:112px">satellites?</div>${note}`); return; }
    const half = (n) => { ground(20, n); const e = document.createElement('canvas'); e.width = 1080; e.height = 1920; e.getContext('2d').drawImage($('c'), 0, 0); return e; }, now = half(0), then = half(1e6);
    // Both halves show the sky from the same height down to the rooftops.
    g.drawImage(now, 0, 910, 1080, 640, 0, 400, 1080, 640); g.drawImage(then, 0, 910, 1080, 640, 0, 1040, 1080, 640); g.fillStyle = '#020610'; g.fillRect(0, 0, 1080, 400); g.fillRect(0, 1680, 1080, 240); g.fillStyle = '#ffd166'; g.fillRect(0, 1033, 1080, 14);
    strip();
    document.body.insertAdjacentHTML('beforeend', `${css}
      <div class="k" style="top:150px;font-size:124px">Your night sky<br>in <span style="color:#ffd166">2040?</span></div><div class="k tag" style="top:440px;color:#9fd4ff">TONIGHT</div><div class="k tag" style="top:1080px;color:#ff8a5c">2040</div>${note}`);
  }, process.argv[3] === 'globe');
  await page.screenshot({ path: out, type: 'jpeg', quality: 93 }); await browser.close(); server.close();
})();
