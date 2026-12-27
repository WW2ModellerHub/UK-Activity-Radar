#!/usr/bin/env node
// Draws the two live thumbnails: node docs/youtube/live-thumbnails.js
const { chromium } = require('playwright'), http = require('node:http'), fs = require('node:fs'), path = require('node:path');
const ROOT = path.join(__dirname, '../..'), T = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json' };
(async () => {
  const s = http.createServer((q, a) => { const f = path.join(ROOT, path.normalize(q.url.split('?')[0])); if (!f.startsWith(ROOT) || !fs.existsSync(f)) { a.writeHead(404); a.end(); return; } a.writeHead(200, { 'Content-Type': T[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(a); });
  await new Promise((r) => s.listen(0, '127.0.0.1', r)); const b = await chromium.launch();
  try { const p = await b.newPage({ viewport: { width: 1920, height: 1080 } }); p.on('pageerror', (e) => console.error(e.message));
    for (const live of ['trains', 'satellites']) { await p.goto(`http://127.0.0.1:${s.address().port}/docs/youtube/live-thumbnails.html?live=${live}`); await p.evaluate(() => window.ready); await p.screenshot({ path: path.join(__dirname, `live-${live}.jpg`), type: 'jpeg', quality: 92 }); }
  } finally { await b.close(); s.close(); }
})();
