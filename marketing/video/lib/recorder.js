// Screen recorder for marketing clips of the live site.
//
// Frames come from Chrome's own screencast (CDP Page.startScreencast) at the
// device pixel size, each with its capture time, so the clip keeps real-time
// pacing and full resolution. lib/encode.js turns them into a 30 fps MP4.
//
// Nothing here changes data on the page. The only page tweaks are cosmetic:
// a tap ripple so viewers see where we tap, and hiding boxes that look broken
// in a headless browser (consent banner, install prompt, a photo that cannot
// load from the recording machine).
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const BASE = String(process.env.RADAR_BASE_URL || 'https://activityradar.uk').replace(/\/$/, '');

const SHAPES = {
  // 432x768 CSS px at 2.5x = 1080x1920: a large phone.
  vertical: { viewport: { width: 432, height: 768 }, deviceScaleFactor: 2.5, isMobile: true, hasTouch: true, out: [1080, 1920] },
  // 1280x720 CSS px at 1.5x = 1920x1080: a laptop.
  landscape: { viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1.5, isMobile: false, hasTouch: false, out: [1920, 1080] },
};

// Keep a handle on the Leaflet map so scenes can fly the camera smoothly.
const MAP_HOOK = `(() => {
  let realL;
  Object.defineProperty(window, 'L', { configurable: true, get(){ return realL; }, set(v){
    realL = v;
    if (v && v.map && !v.map.__wrapped) {
      const orig = v.map;
      const wrapped = function(el, opts){ const m = orig.call(this, el, opts); if (el === 'map' || (el && el.id === 'map')) window.__map = m; return m; };
      wrapped.__wrapped = true; Object.assign(wrapped, orig); v.map = wrapped;
    }
  }});
  try { localStorage.setItem('radar.seen', '1'); } catch {}
  // Read-only copy of what the live feed sends, so scenes can find a road
  // event's line or a flood's position (the map draws them on a canvas).
  window.__acts = new Map();
  const WS = window.WebSocket;
  window.WebSocket = function(...a){ const s = new WS(...a); s.addEventListener('message', e => { try {
    const p = JSON.parse(e.data);
    const walk = (o, d) => { if (!o || typeof o !== 'object' || d > 3) return; if (Array.isArray(o)) { for (const x of o) if (x && x.id && x.type) window.__acts.set(x.id, x); else walk(x, d + 1); } else for (const v of Object.values(o)) walk(v, d + 1); };
    walk(p, 0);
  } catch {} }); return s; };
  window.WebSocket.prototype = WS.prototype; Object.assign(window.WebSocket, WS);
})();`;

// Cosmetic only. Selectors are kept narrow so no data is hidden.
const RECORDING_CSS = `
  #analytics-consent, .analytics-consent, [data-analytics-consent] { display:none !important; }
  /* Site bug at national zoom on phones: says no trains while trains are drawn. */
  #nothing-in-view { display:none !important; }
  .rec-tap { position:fixed; z-index:2147483646; width:56px; height:56px; margin:-28px 0 0 -28px; border-radius:50%;
    background:rgba(84,215,165,.35); border:3px solid #54d7a5; pointer-events:none; animation:rec-tap .7s ease-out forwards; }
  @keyframes rec-tap { from { transform:scale(.4); opacity:1 } to { transform:scale(1.5); opacity:0 } }
  ::-webkit-scrollbar { display:none }
`;

class Recorder {
  constructor(shape, outDir) {
    if (!SHAPES[shape]) throw new Error(`Unknown shape ${shape}`);
    this.shape = shape; this.spec = SHAPES[shape]; this.outDir = outDir;
    this.facts = []; this.frames = []; this.marks = [];
  }

  async open() {
    this.browser = await chromium.launch({ args: ['--hide-scrollbars'] });
    const { viewport, deviceScaleFactor, isMobile, hasTouch } = this.spec;
    this.context = await this.browser.newContext({ viewport, deviceScaleFactor, isMobile, hasTouch, locale: 'en-GB', timezoneId: 'Europe/London' });
    this.page = await this.context.newPage();
    await this.page.addInitScript({ content: MAP_HOOK });
    await this.page.addInitScript({ content: `addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');s.id='rec-css';s.textContent=${JSON.stringify(RECORDING_CSS)};document.head.appendChild(s);});` });
    return this.page;
  }

  url(p) { return BASE + p; }

  async goto(p, settleMs = 6000) {
    // The site rate-limits heavy pages: back off and try again.
    for (let i = 0; i < 6; i++) {
      await this.page.goto(this.url(p), { waitUntil: 'domcontentloaded', timeout: 90000 });
      const busy = await this.page.evaluate(() => /Busy, try again shortly/.test(document.body?.innerText || ''));
      if (!busy) break;
      console.log('  site busy, waiting 30s');
      await this.page.waitForTimeout(30000);
    }
    await this.page.locator('#analytics-decline').click({ timeout: 4000 }).catch(() => {});
    await this.page.waitForTimeout(settleMs);
  }

  async start() {
    this.frameDir = path.join(this.outDir, 'frames');
    fs.rmSync(this.frameDir, { recursive: true, force: true });
    fs.mkdirSync(this.frameDir, { recursive: true });
    this.cdp = await this.context.newCDPSession(this.page);
    const [w, h] = this.spec.out;
    this.t0 = null; this.sessionTs = null;
    this.onFrame = async (f) => {
      // Frame times are exact within one screencast; each new screencast
      // (after a page load) is anchored to the wall clock.
      const ts = f.metadata.timestamp;
      if (this.t0 === null) { this.t0 = ts; this.wall0 = Date.now() / 1000; }
      if (this.sessionTs === null) { this.sessionTs = ts; this.sessionBase = this.frames.length ? Date.now() / 1000 - this.wall0 : 0; }
      const file = path.join(this.frameDir, `f${String(this.frames.length).padStart(6, '0')}.jpg`);
      this.frames.push({ file, t: this.sessionBase + (ts - this.sessionTs) });
      fs.writeFile(file, Buffer.from(f.data, 'base64'), () => {});
      this.cdp.send('Page.screencastFrameAck', { sessionId: f.sessionId }).catch(() => {});
    };
    this.sessionTs = null;
    this.cdp.on('Page.screencastFrame', this.onFrame);
    await this.cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: w, maxHeight: h, everyNthFrame: 1 });
    await this.addTicker();
    this.started = Date.now();
  }

  // Load another page mid-clip. Frame times carry on: each new screencast is
  // anchored to the wall clock.
  async navigate(p, settleMs = 0) {
    await this.page.goto(this.url(p), { waitUntil: 'load', timeout: 90000 });
    const [w, h] = this.spec.out;
    await this.cdp.send('Page.stopScreencast').catch(() => {});
    this.sessionTs = null;
    await this.cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: w, maxHeight: h, everyNthFrame: 1 });
    await this.addTicker();
    const before = this.frames.length;
    if (settleMs) await this.wait(settleMs);
    if (this.frames.length - before < 5) await this.wait(1500);
    if (this.frames.length - before < 5) throw new Error(`screencast stalled after loading ${p}`);
  }

  async addTicker() {
    // Keep the compositor producing frames even when nothing moves.
    // A 2 px dot in a corner whose colour flips every frame (invisible in
    // practice), plus a body repaint: static pages still give frames.
    await this.page.evaluate(() => { if (window.__recTick) return; window.__recTick = 1; let i = 0;
      const d = document.createElement('div'); d.style.cssText = 'position:fixed;right:0;bottom:0;width:2px;height:2px;z-index:2147483647;pointer-events:none';
      document.body.appendChild(d);
      (function f(){ i++; d.style.background = i % 2 ? 'rgba(255,255,255,.02)' : 'rgba(250,250,250,.03)'; document.body.style.outline = `${i % 2}px solid transparent`; requestAnimationFrame(f); })(); });
  }

  // A named point in the clip, used by the editor to line up captions.
  mark(name) { const t = (Date.now() - this.started) / 1000; this.marks.push({ name, t }); console.log(`  mark ${name} @ ${t.toFixed(2)}s`); }
  fact(text) { this.facts.push(text); console.log(`  fact: ${text}`); }

  async stop() {
    await this.cdp.send('Page.stopScreencast').catch(() => {});
    await new Promise((r) => setTimeout(r, 800));
    await this.browser.close();
    fs.writeFileSync(path.join(this.outDir, 'clip.json'), JSON.stringify({
      shape: this.shape, size: this.spec.out, recordedAt: new Date().toISOString(), base: BASE,
      marks: this.marks, facts: this.facts, frames: this.frames.map(f => ({ file: path.basename(f.file), t: f.t })),
    }, null, 1));
  }

  // Save what an element shows right now as <name>.png in the clip folder,
  // at full resolution, for a screenshot pop-in. Never scrolls the page (that
  // would show in the recording); skipped if the element is not in view.
  async snap(selector, name, pad = 6) {
    const box = await this.page.locator(selector).first().boundingBox().catch(() => null);
    const vp = this.spec.viewport;
    if (!box || box.y < 0 || box.y + box.height > vp.height || box.width < 20) { this.fact(`snap ${name}: not in view`); return null; }
    const clip = { x: Math.max(0, box.x - pad), y: Math.max(0, box.y - pad), width: Math.min(vp.width, box.width + 2 * pad), height: Math.min(vp.height - box.y + pad, box.height + 2 * pad) };
    const file = path.join(this.outDir, `${name}.png`);
    await this.page.screenshot({ path: file, clip });
    this.fact(`snap ${name}: saved`);
    return file;
  }

  // ---- helpers for scenes ----
  wait(ms) { return this.page.waitForTimeout(ms); }

  async tap(x, y) {
    await this.page.evaluate(([x, y]) => { const d = document.createElement('div'); d.className = 'rec-tap'; d.style.left = x + 'px'; d.style.top = y + 'px';
      document.body.appendChild(d); setTimeout(() => d.remove(), 800); }, [x, y]);
    // Where the tap landed, as fractions of the frame: the editor punches in on it.
    if (this.started) this.marks.push({ name: '@tap', t: (Date.now() - this.started) / 1000, x: x / this.spec.viewport.width, y: y / this.spec.viewport.height });
    await this.wait(180);
    if (this.spec.hasTouch) await this.page.touchscreen.tap(x, y); else { await this.page.mouse.move(x, y, { steps: 8 }); await this.page.mouse.click(x, y); }
  }

  async tapLocator(loc) {
    await loc.scrollIntoViewIfNeeded().catch(() => {});
    const b = await loc.boundingBox(); if (!b) throw new Error('nothing to tap');
    await this.tap(b.x + b.width / 2, b.y + b.height / 2);
  }

  // Smooth camera move with Leaflet's own animation.
  async fly(lat, lon, zoom, seconds = 3) {
    await this.page.evaluate(([lat, lon, zoom, s]) => { window.__map.flyTo([lat, lon], zoom, { duration: s, easeLinearity: 0.2 }); }, [lat, lon, zoom, seconds]);
    await this.wait(seconds * 1000 + 400);
  }

  // Zoom in one level at a time around a point: each step is a short, clean
  // animation, where one long flyTo blurs the rail lines.
  async zoomSteps(lat, lon, toZoom, stepMs = 900) {
    const z0 = await this.page.evaluate(() => window.__map.getZoom());
    for (let z = z0 + 1; z <= toZoom; z++) {
      await this.page.evaluate(([lat, lon, z]) => { window.__map.setView([lat, lon], z, { animate: true }); }, [lat, lon, z]);
      await this.wait(stepMs);
    }
  }

  async hide(selector) { await this.page.addStyleTag({ content: `${selector}{display:none !important}` }); }

  async scrollEl(selector, dy, ms = 1200) {
    await this.page.evaluate(([sel, dy, ms]) => new Promise(res => {
      const el = typeof sel === 'string' ? document.querySelector(sel) : null; const target = el || document.scrollingElement;
      const from = target.scrollTop, t0 = performance.now();
      (function step(t){ const k = Math.min(1, (t - t0) / ms); const e = k < .5 ? 2*k*k : 1 - Math.pow(-2*k + 2, 2) / 2;
        target.scrollTop = from + dy * e; if (k < 1) requestAnimationFrame(step); else res(); })(t0);
    }), [selector, dy, ms]);
  }
}

module.exports = { Recorder, SHAPES, BASE };
