#!/usr/bin/env node

const fs = require('node:fs/promises');
const path = require('node:path');
const process = require('node:process');
const { chromium } = require('@playwright/test');

const BASE_URL = String(process.env.PROMO_BASE_URL || 'https://activityradar.uk').replace(/\/$/, '');
const OUTPUT_DIR = path.resolve(process.env.PROMO_OUTPUT_DIR || 'promo-output');
const mode = process.argv.includes('--vertical') ? 'vertical' : 'landscape';
const size = mode === 'vertical' ? { width: 720, height: 1280 } : { width: 1280, height: 720 };

const scenes = [
  {
    name: '01-intro',
    title: 'UK Activity Radar',
    subtitle: 'See what is moving across Britain, live.',
    durationMs: 3200,
  },
  {
    name: '02-trains',
    title: 'Live trains',
    subtitle: 'Positions, lateness and routes in one map.',
    layer: /Trains Live positions and lateness/,
    durationMs: 5200,
  },
  {
    name: '03-buses',
    title: 'Live buses',
    subtitle: 'Follow services and find the next bus nearby.',
    layer: /Buses Live positions/,
    durationMs: 5200,
  },
  {
    name: '04-aircraft',
    title: 'Aircraft above you',
    subtitle: 'Track notable aircraft and live movements.',
    layer: /Aircraft Military, rescue and notable/,
    durationMs: 5200,
  },
  {
    name: '05-search',
    title: 'Search. Follow. Go.',
    subtitle: 'Find a train, bus, station or place in seconds.',
    search: 'Birmingham New Street',
    durationMs: 5200,
  },
];

async function pause(page, ms) {
  await page.waitForTimeout(ms);
}

async function clickIfVisible(locator) {
  if (await locator.count() && await locator.first().isVisible().catch(() => false)) {
    await locator.first().click({ timeout: 4000 }).catch(() => {});
    return true;
  }
  return false;
}

async function dismissConsent(page) {
  await clickIfVisible(page.locator('#analytics-decline'));
}

async function installOverlay(page, scene) {
  await page.evaluate(({ title, subtitle }) => {
    document.getElementById('promo-capture-overlay')?.remove();
    const overlay = document.createElement('div');
    overlay.id = 'promo-capture-overlay';
    overlay.innerHTML = `<div class="promo-kicker">UK ACTIVITY RADAR</div><div class="promo-title"></div><div class="promo-subtitle"></div>`;
    overlay.querySelector('.promo-title').textContent = title;
    overlay.querySelector('.promo-subtitle').textContent = subtitle;
    document.body.appendChild(overlay);
    const style = document.createElement('style');
    style.id = 'promo-capture-style';
    style.textContent = `
      #promo-capture-overlay {
        position: fixed; z-index: 2147483647; left: 28px; right: 28px; bottom: 30px;
        padding: 18px 22px 20px; color: #fff; pointer-events: none;
        border: 1px solid rgba(255,255,255,.24); border-radius: 18px;
        background: linear-gradient(115deg, rgba(5,31,39,.96), rgba(5,87,101,.88));
        box-shadow: 0 12px 38px rgba(0,0,0,.24); font-family: Inter, ui-sans-serif, system-ui, sans-serif;
      }
      #promo-capture-overlay .promo-kicker { font-size: 11px; letter-spacing: .16em; font-weight: 700; color: #74e7d0; margin-bottom: 5px; }
      #promo-capture-overlay .promo-title { font-size: clamp(24px, 4vw, 42px); line-height: 1.06; font-weight: 800; }
      #promo-capture-overlay .promo-subtitle { margin-top: 7px; font-size: clamp(13px, 1.6vw, 19px); line-height: 1.25; color: rgba(255,255,255,.84); }
    `;
    document.head.appendChild(style);
  }, { title: scene.title, subtitle: scene.subtitle });
}

async function showTitleCard(page, scene) {
  await page.setContent(`<!doctype html><html><body><main><div class="kicker">UK ACTIVITY RADAR</div><h1></h1><p></p></main><style>
    * { box-sizing: border-box; }
    html, body { margin: 0; width: 100%; height: 100%; overflow: hidden; }
    body { display: grid; place-items: center; color: white; background: linear-gradient(135deg, #041e27, #087b84); font-family: Inter, ui-sans-serif, system-ui, sans-serif; }
    main { width: min(84vw, 900px); padding: 42px; border: 1px solid rgba(255,255,255,.28); border-radius: 28px; background: rgba(3,27,35,.54); box-shadow: 0 24px 80px rgba(0,0,0,.24); }
    .kicker { color: #74e7d0; font-size: 13px; letter-spacing: .2em; font-weight: 800; }
    h1 { margin: 12px 0 8px; font-size: clamp(36px, 6vw, 78px); line-height: 1; }
    p { margin: 0; color: rgba(255,255,255,.84); font-size: clamp(18px, 2.4vw, 30px); }
  </style></main><script>document.querySelector('h1').textContent=${JSON.stringify(scene.title)};document.querySelector('p').textContent=${JSON.stringify(scene.subtitle)};</script></body></html>`);
  await pause(page, 650);
}

async function waitForLive(page) {
  await page.locator('#workspace-shell').waitFor({ state: 'visible', timeout: 30_000 }).catch(() => {});
  await page.waitForTimeout(2200);
}

async function enableLayer(page, pattern) {
  const checkbox = page.getByRole('checkbox', { name: pattern }).first();
  if (await checkbox.count() && await checkbox.isVisible().catch(() => false)) {
    await checkbox.check({ force: true, timeout: 2500 }).catch(async () => {
      await checkbox.click({ force: true, timeout: 2500 }).catch(() => {});
    });
    await pause(page, 1100);
  }
}

async function runPromo(browser) {
  const sceneDir = path.join(OUTPUT_DIR, 'scenes', mode);
  await fs.mkdir(sceneDir, { recursive: true });
  const context = await browser.newContext({
    viewport: size,
    deviceScaleFactor: 1,
    recordVideo: { dir: sceneDir, size },
    colorScheme: 'light',
  });
  const page = await context.newPage();
  const video = page.video();
  try {
    await showTitleCard(page, scenes[0]);
    await page.goto(BASE_URL, { waitUntil: 'domcontentloaded', timeout: 45_000 });
    await waitForLive(page);
    await dismissConsent(page);
    let activeLayer = null;
    for (const scene of scenes) {
      await installOverlay(page, scene);
      if (activeLayer && activeLayer !== scene.layer) {
        const previous = page.getByRole('checkbox', { name: activeLayer }).first();
        await previous.uncheck({ force: true, timeout: 2500 }).catch(() => {});
      }
      if (scene.layer) {
        await enableLayer(page, scene.layer);
        activeLayer = scene.layer;
      }
      if (scene.search) {
        const search = page.locator('#search');
        if (await search.count()) {
          await search.fill(scene.search);
          // The search action can trigger a long-lived client-side request on
          // mobile layouts. Do not let Playwright wait for a navigation that
          // never completes; the visible results are enough for the promo.
          await page.getByRole('button', { name: 'Go', exact: true }).click({ noWaitAfter: true, timeout: 2500 }).catch(() => {});
          await pause(page, 1400);
        }
      }
      await pause(page, scene.durationMs);
    }
  } finally {
    await context.close();
  }
  const recordedPath = await video.path();
  const destination = path.join(sceneDir, `full-${mode}.webm`);
  await fs.copyFile(recordedPath, destination);
  if (path.resolve(recordedPath) !== path.resolve(destination)) {
    await fs.rm(recordedPath, { force: true });
  }
  return destination;
}

async function main() {
  await fs.mkdir(OUTPUT_DIR, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  try {
    process.stdout.write(`Capturing ${mode} promo...\n`);
    await runPromo(browser);
  } finally {
    await browser.close();
  }
  process.stdout.write(`Captured ${scenes.length} ${mode} scenes in ${path.join(OUTPUT_DIR, 'scenes', mode)}\n`);
}

main().catch((error) => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
