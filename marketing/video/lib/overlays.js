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

  // Frames of a CSS animation, stepped (not real time) so every frame is
  // exact. With clip, only that box is captured: { x, y, w, h }.
  async frames(html, { w, h, seconds, fps = 30, name, clip = null, measure = null, bg = 'transparent' }) {
    const key = crypto.createHash('sha1').update(html + w + h + seconds + fps + JSON.stringify(clip) + measure).digest('hex').slice(0, 10);
    const dir = path.join(this.cacheDir, `${name}-${key}`);
    const n = Math.max(1, Math.round(seconds * fps));
    const done = path.join(dir, 'frames.json');
    if (fs.existsSync(done)) return JSON.parse(fs.readFileSync(done, 'utf8'));
    fs.mkdirSync(dir, { recursive: true });
    const page = await this.browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    await page.setContent(`<!doctype html><html><head><style>${FONT_CSS} html,body{background:${bg}}</style></head><body>${html}</body></html>`);
    await page.evaluate(() => document.fonts.ready);
    await page.evaluate(() => Promise.all([...document.images].map(i => i.decode().catch(() => {}))));
    await page.evaluate(() => document.getAnimations().forEach(a => a.pause()));
    let box = clip;
    if (!box && measure) {
      // The box the element fills once it is fully in, with room for its motion.
      box = await page.evaluate(([sel, at]) => {
        document.getAnimations().forEach(a => { a.currentTime = at; });
        const r = document.querySelector(sel).getBoundingClientRect();
        return { x: r.left, y: r.top, w: r.width, h: r.height };
      }, [measure, 1000]);
      const m = 90;
      const x0 = Math.max(0, Math.floor((box.x - m) / 2) * 2), y0 = Math.max(0, Math.floor((box.y - m) / 2) * 2);
      const x1 = Math.min(w, Math.ceil((box.x + box.w + m) / 2) * 2), y1 = Math.min(h, Math.ceil((box.y + box.h + m) / 2) * 2);
      box = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
    }
    for (let i = 0; i < n; i++) {
      await page.evaluate((ms) => document.getAnimations().forEach(a => { a.currentTime = ms; }), (i / fps) * 1000);
      await page.screenshot({ path: path.join(dir, `f${String(i).padStart(4, '0')}.png`), omitBackground: bg === 'transparent', ...(box ? { clip: { x: box.x, y: box.y, width: box.w, height: box.h } } : {}) });
    }
    await page.close();
    const out = { dir, fps, n, pattern: path.join(dir, 'f%04d.png'), x: box ? box.x : 0, y: box ? box.y : 0 };
    fs.writeFileSync(done, JSON.stringify(out));
    return out;
  }

  // A caption that builds itself: the box springs up, the words land one by
  // one, highlighted words get a green sweep, then it lifts away.
  async kinetic(shape, { text, sub = '', kind = 'cap', pos = '' }, seconds) {
    const L = { ...LAYOUT[shape] };
    if (pos === 'right' && shape === 'landscape') L.cap = 'right:56px;bottom:84px;max-width:780px;align-items:flex-end !important';
    const hook = kind === 'hook';
    const size = hook ? L.hook : L.size;
    const out = Math.max(0.5, seconds - 0.3);
    // "*Live.*" spans become highlighted words; every word lands on its own.
    const tokens = [];
    String(text).split(/(\*[^*]+\*)/).forEach(part => {
      const hi = /^\*.*\*$/.test(part);
      part.replace(/\*/g, '').split(/\s+/).filter(Boolean).forEach(word => tokens.push({ word, hi }));
    });
    const words = tokens.map(({ word, hi }, i) => {
      const d = (hook ? 0.06 : 0.1) + i * (hook ? 0.09 : 0.05);
      return `<span class="w${hi ? ' hi' : ''}" style="animation-delay:${d.toFixed(2)}s${hi ? `,${(d + 0.25).toFixed(2)}s` : ''}">${esc(word)}</span>`;
    });
    const html = `<style>
      .c{position:absolute;display:flex;flex-direction:column;align-items:flex-start;gap:14px;${L.cap};animation:leave .3s cubic-bezier(.5,0,.9,.4) ${out.toFixed(2)}s both}
      .b{position:relative;background:rgba(7,16,25,.93);color:#fff;border-radius:${Math.round(size * .42)}px;padding:${Math.round(size * .32)}px ${Math.round(size * .45)}px ${Math.round(size * .36)}px ${Math.round(size * .6)}px;
         font-weight:800;font-size:${size}px;line-height:1.12;letter-spacing:-.015em;box-shadow:0 14px 44px rgba(0,0,0,.32);overflow:hidden;
         animation:boxin .42s cubic-bezier(.2,1.35,.4,1) both;transform-origin:0 100%}
      .bar{position:absolute;left:0;top:0;bottom:0;width:${Math.round(size * .16)}px;background:#54d7a5;transform-origin:50% 100%;animation:bar .35s ease-out .05s both}
      .w{display:inline-block;margin-right:.24em;animation:${hook ? 'slam .34s cubic-bezier(.2,1.5,.35,1)' : 'word .32s cubic-bezier(.2,1.4,.4,1)'} both}
      .w.hi{color:#54d7a5;background:linear-gradient(#54d7a5,#54d7a5) 0 92%/0% .09em no-repeat;animation-name:${hook ? 'slam' : 'word'},sweep;animation-duration:${hook ? '.34s' : '.32s'},.4s;animation-timing-function:cubic-bezier(.2,1.4,.4,1),ease-out;animation-fill-mode:both,both}
      .s{background:#fff;color:#071019;border-radius:18px;padding:12px 22px;font-weight:700;font-size:${L.sub}px;box-shadow:0 8px 30px rgba(0,0,0,.22);animation:subin .4s cubic-bezier(.2,1.3,.4,1) ${(0.25 + words.length * 0.05).toFixed(2)}s both}
      .s em{font-style:normal;color:#0b6bcb}
      @keyframes boxin{from{transform:translateY(46px) scale(.86);opacity:0}to{transform:none;opacity:1}}
      @keyframes bar{from{transform:scaleY(0)}to{transform:none}}
      @keyframes word{from{transform:translateY(.55em);opacity:0}to{transform:none;opacity:1}}
      @keyframes slam{from{transform:scale(1.9);opacity:0;filter:blur(6px)}to{transform:none;opacity:1;filter:none}}
      @keyframes sweep{from{background-size:0% .09em}to{background-size:100% .09em}}
      @keyframes subin{from{transform:translateX(-40px);opacity:0}to{transform:none;opacity:1}}
      @keyframes leave{to{transform:translateY(-26px) scale(.97);opacity:0}}
    </style><div class="c"><div class="b"><i class="bar"></i>${words.join('')}</div>${sub ? `<div class="s">${rich(sub)}</div>` : ''}</div>`;
    return this.frames(html, { w: L.w, h: L.h, seconds, name: `kcap-${shape}`, measure: '.c' });
  }

  // A "screenshot" card that flies in over the footage, tilts, holds and
  // flies out. img: a PNG file. side: 'center' | 'right' | 'left'.
  async popin(shape, { img, label = '', seconds = 3, side = 'center', maxW, maxH }) {
    const L = LAYOUT[shape];
    const v = shape === 'vertical';
    const mw = maxW || (v ? 960 : 900), mh = maxH || (v ? 1050 : 700);
    const src = `data:image/png;base64,${fs.readFileSync(img).toString('base64')}`;
    const place = side === 'right' ? `right:${v ? 60 : 110}px` : side === 'left' ? `left:${v ? 60 : 110}px` : 'left:50%';
    const cx = side === 'center' ? 'translateX(-50%) ' : '';
    const out = Math.max(0.8, seconds - 0.38);
    const html = `<style>
      body{width:${L.w}px;height:${L.h}px;position:relative;overflow:hidden}
      .p{position:absolute;top:50%;${place};transform-origin:50% 60%;animation:pin .55s cubic-bezier(.18,1.45,.4,1) both, pout .38s cubic-bezier(.6,0,.9,.5) ${out.toFixed(2)}s forwards}
      .card{background:#fff;padding:${v ? 14 : 12}px;border-radius:${v ? 30 : 24}px;box-shadow:0 30px 80px rgba(0,0,0,.5),0 0 0 4px rgba(84,215,165,.9)}
      .card img{display:block;width:${mw}px;max-height:${mh}px;object-fit:contain;border-radius:${v ? 18 : 14}px}
      .tag{position:absolute;top:-${v ? 30 : 26}px;left:${v ? 28 : 24}px;background:#54d7a5;color:#071019;font-weight:800;font-size:${v ? 34 : 28}px;padding:${v ? '8px 20px' : '6px 16px'};border-radius:999px;
           box-shadow:0 8px 24px rgba(0,0,0,.3);animation:tag .35s cubic-bezier(.2,1.5,.4,1) .35s both}
      @keyframes pin{from{transform:${cx}translateY(-50%) translateY(260px) scale(.3) rotate(-14deg);opacity:0}to{transform:${cx}translateY(-50%) rotate(-2.5deg);opacity:1}}
      @keyframes pout{from{transform:${cx}translateY(-50%) rotate(-2.5deg);opacity:1}to{transform:${cx}translateY(-50%) translateX(${v ? 1100 : 1500}px) rotate(12deg);opacity:.2}}
      @keyframes tag{from{transform:scale(0) rotate(-10deg)}to{transform:none}}
    </style><div class="p"><div class="card"><img src="${src}"></div>${label ? `<div class="tag">${esc(label)}</div>` : ''}</div>`;
    return this.frames(html, { w: L.w, h: L.h, seconds, name: `pop-${shape}` });
  }

  // The end card: logo, URL and follow line.
  async endCard(shape, { seconds = 3, fps = 30, line = 'Free live map of the UK' } = {}) {
    const L = LAYOUT[shape];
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
      .url{font-weight:800;font-size:${v ? 64 : 58}px;color:#071019;background:#54d7a5;border-radius:20px;padding:12px 34px;margin-top:${v ? 18 : 6}px;animation:up .6s ease-out .55s both, glow 1.2s ease-in-out 1.2s infinite alternate}
      .follow{font-weight:700;font-size:${v ? 44 : 38}px;animation:up .6s ease-out .7s both}
      .follow b{color:#54d7a5}
      @keyframes pop{from{transform:scale(.4) rotate(-20deg);opacity:0}to{transform:none;opacity:1}}
      @keyframes up{from{transform:translateY(30px);opacity:0}to{transform:none;opacity:1}}
      @keyframes ring{0%{transform:scale(1);opacity:.7}100%{transform:scale(1.35);opacity:0}}
      @keyframes glow{from{box-shadow:0 0 0 0 rgba(84,215,165,.0)}to{box-shadow:0 0 0 14px rgba(84,215,165,.18)}}
    </style><div class="w"><div class="logo">${LOGO}<div class="ring"></div></div>
      <div class="name">UK Activity Radar</div><div class="line">${esc(line)}</div>
      <div class="url">activityradar.uk</div><div class="follow">Follow <b>@ActivityRadarUK</b></div></div>`;
    return this.frames(html, { w: L.w, h: L.h, seconds, fps, name: `endcard-${shape}`, bg: '#071019' });
  }
}

module.exports = { OverlayMaker, LAYOUT };
