// Captions, credit lines and the end card, drawn by Chromium from HTML in
// the site's own look (Inter, the logo green #54d7a5 on #071019 navy).
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '../../..');
const FONTS = path.join(ROOT, 'app/static/fonts');
const LOGO = fs.readFileSync(path.join(ROOT, 'app/static/brand/logo.svg'), 'utf8');

const FONT_CSS = `
@font-face{font-family:Inter;font-weight:400;src:url("file://${FONTS}/Inter-Regular.otf")}
@font-face{font-family:Inter;font-weight:700;src:url("file://${FONTS}/Inter-Bold.otf")}
@font-face{font-family:Inter;font-weight:800;src:url("file://${FONTS}/Inter-ExtraBold.otf")}
*{margin:0;padding:0;box-sizing:border-box} html,body{background:transparent;font-family:Inter,sans-serif;-webkit-font-smoothing:antialiased}
`;

const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
// *word* -> highlighted in the logo green.
const rich = (s) => esc(s).replace(/\*(.+?)\*/g, '<em>$1</em>');

// Layout per shape: where captions sit so they cover UI chrome, not the data.
const LAYOUT = {
  vertical: { w: 1080, h: 1920, cap: 'top:56px;left:48px;right:48px', size: 66, sub: 36, hook: 92, credit: 'left:0;right:0;bottom:162px;text-align:center' },
  landscape: { w: 1920, h: 1080, cap: 'left:56px;bottom:84px;max-width:1040px', size: 58, sub: 32, hook: 84, credit: 'left:56px;bottom:26px' },
};

class OverlayMaker {
  constructor(cacheDir) { this.cacheDir = cacheDir; fs.mkdirSync(cacheDir, { recursive: true }); }
  async open() { this.browser = await chromium.launch(); }
  async close() { await this.browser?.close(); }

  async render(html, w, h, name) {
    const key = crypto.createHash('sha1').update(html + w + h).digest('hex').slice(0, 12);
    const file = path.join(this.cacheDir, `${name}-${key}.png`);
    if (fs.existsSync(file)) return file;
    const page = await this.browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    await page.setContent(`<!doctype html><html><head><style>${FONT_CSS}</style></head><body>${html}</body></html>`);
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: file, omitBackground: true });
    await page.close();
    return file;
  }

  // A caption box. kind: 'hook' (big opener) or 'cap'.
  async caption(shape, { text, sub = '', kind = 'cap', pos = '' }) {
    const L = { ...LAYOUT[shape] };
    // Text pages in landscape keep their content on the left: caption on the right.
    if (pos === 'right' && shape === 'landscape') L.cap = 'right:56px;bottom:84px;max-width:780px;align-items:flex-end !important';
    const size = kind === 'hook' ? L.hook : L.size;
    const html = `<style>
      .c{position:absolute;display:flex;flex-direction:column;align-items:flex-start;gap:14px;${L.cap}}
      .b{background:rgba(7,16,25,.92);color:#fff;border-radius:${Math.round(size * .42)}px;padding:${Math.round(size * .32)}px ${Math.round(size * .45)}px ${Math.round(size * .36)}px;
         font-weight:800;font-size:${size}px;line-height:1.12;letter-spacing:-.015em;box-shadow:0 10px 40px rgba(0,0,0,.28);border-left:${Math.round(size * .16)}px solid #54d7a5}
      .b em{font-style:normal;color:#54d7a5}
      .s{background:#fff;color:#071019;border-radius:18px;padding:12px 22px;font-weight:700;font-size:${L.sub}px;box-shadow:0 8px 30px rgba(0,0,0,.2)}
      .s em{font-style:normal;color:#0b6bcb}
    </style><div class="c"><div class="b">${rich(text)}</div>${sub ? `<div class="s">${rich(sub)}</div>` : ''}</div>`;
    return this.render(html, L.w, L.h, `cap-${shape}`);
  }

  // Data attribution, shown wherever that data is on screen.
  async credit(shape, text, pos = '') {
    const L = { ...LAYOUT[shape] };
    if (pos === 'right' && shape === 'landscape') L.credit = 'right:56px;bottom:26px';
    const html = `<style>.k{position:absolute;${L.credit}}
      .k span{display:inline-block;background:rgba(7,16,25,.72);color:#e8eef3;font-weight:400;font-size:${shape === 'vertical' ? 24 : 21}px;padding:6px 14px;border-radius:10px}</style>
      <div class="k"><span>${esc(text)}</span></div>`;
    return this.render(html, L.w, L.h, `credit-${shape}`);
  }

  // The end card, as frames of a short CSS animation (stepped, not real time,
  // so every frame is exact). Returns the frame directory and the frame rate.
  async endCard(shape, { seconds = 3, fps = 30, line = 'Free live map of the UK' } = {}) {
    const L = LAYOUT[shape];
    const dir = path.join(this.cacheDir, `endcard-${shape}-${crypto.createHash('sha1').update(line + seconds).digest('hex').slice(0, 8)}`);
    const n = Math.round(seconds * fps);
    if (fs.existsSync(path.join(dir, `e${String(n - 1).padStart(4, '0')}.png`))) return { dir, fps, n };
    fs.mkdirSync(dir, { recursive: true });
    const v = shape === 'vertical';
    const logo = v ? 300 : 240;
    const html = `<style>
      body{width:${L.w}px;height:${L.h}px;background:radial-gradient(120% 80% at 50% ${v ? 38 : 45}%,#10263a 0%,#071019 62%);overflow:hidden}
      .w{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${v ? 34 : 24}px;color:#fff;text-align:center}
      .logo{width:${logo}px;height:${logo}px;position:relative;animation:pop .7s cubic-bezier(.2,1.4,.4,1) both}
      .logo svg{width:100%;height:100%;filter:drop-shadow(0 18px 50px rgba(84,215,165,.35))}
      .ring{position:absolute;inset:-6px;border-radius:30%;border:4px solid #54d7a5;opacity:0;animation:ring 1.6s ease-out .35s infinite}
      .name{font-weight:800;font-size:${v ? 76 : 70}px;letter-spacing:-.02em;animation:up .6s ease-out .25s both}
      .line{font-weight:400;font-size:${v ? 40 : 34}px;color:#a9bccb;animation:up .6s ease-out .4s both}
      .url{font-weight:800;font-size:${v ? 64 : 58}px;color:#071019;background:#54d7a5;border-radius:20px;padding:12px 34px;margin-top:${v ? 18 : 6}px;animation:up .6s ease-out .55s both}
      .follow{font-weight:700;font-size:${v ? 44 : 38}px;animation:up .6s ease-out .7s both}
      .follow b{color:#54d7a5}
      @keyframes pop{from{transform:scale(.4);opacity:0}to{transform:scale(1);opacity:1}}
      @keyframes up{from{transform:translateY(30px);opacity:0}to{transform:none;opacity:1}}
      @keyframes ring{0%{transform:scale(1);opacity:.7}100%{transform:scale(1.35);opacity:0}}
    </style><div class="w"><div class="logo">${LOGO}<div class="ring"></div></div>
      <div class="name">UK Activity Radar</div><div class="line">${esc(line)}</div>
      <div class="url">activityradar.uk</div><div class="follow">Follow <b>@ActivityRadarUK</b></div></div>`;
    const page = await this.browser.newPage({ viewport: { width: L.w, height: L.h }, deviceScaleFactor: 1 });
    await page.setContent(`<!doctype html><html><head><style>${FONT_CSS}</style></head><body>${html}</body></html>`);
    await page.evaluate(() => document.fonts.ready);
    await page.evaluate(() => document.getAnimations().forEach(a => a.pause()));
    for (let i = 0; i < n; i++) {
      await page.evaluate((ms) => document.getAnimations().forEach(a => { a.currentTime = ms; }), (i / fps) * 1000);
      await page.screenshot({ path: path.join(dir, `e${String(i).padStart(4, '0')}.png`) });
    }
    await page.close();
    return { dir, fps, n };
  }
}

module.exports = { OverlayMaker, LAYOUT };
