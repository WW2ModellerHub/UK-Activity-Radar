// Video 1: "Every train in Britain, live".
// National map with trains coloured by lateness -> zoom into a busy area with
// a late train -> tap it -> calling points, platforms, minutes late.
'use strict';
const { pickTrain, findLateTrain } = require('../lib/pick');

module.exports = async function trains(rec, shape) {
  const v = shape === 'vertical';
  const page = rec.page;
  await rec.goto(`/?lat=${v ? 54.3 : 54.1}&lon=${v ? -2.6 : -2.2}&zoom=6&layer=train`, 9000);
  if (!v) await page.locator('#workspace-collapse').click().catch(() => {});
  await rec.wait(1500);
  rec.fact(`trains drawn at national zoom: ${await page.evaluate(() => document.getElementById('map')?.dataset.activityCount)}`);

  let target = await findLateTrain(page) || await findLateTrain(page, { minDelay: 2 });
  if (!target) throw new Error('no late passenger train in any hub right now');
  rec.fact(`aiming for ${target.name} (${target.operator}) ${target.delay_minutes} min late near ${target.hub}`);

  await rec.start();
  rec.mark('national');
  await rec.wait(3200);
  rec.mark('zoom');
  // Centre the train a little above the middle so the detail sheet does not cover it.
  const dy = v ? 0.004 : 0;
  await rec.zoomSteps(target.lat - dy, target.lon + (v ? 0 : 0.01), v ? 14 : 13, 850);
  rec.mark('busy');
  await rec.wait(2200);

  const margin = v ? { top: 190, bottom: 260 } : { right: 380 };
  let t = null;
  for (let i = 0; i < 8 && !t; i++) {
    for (const [minDelay, gap] of [[target.delay_minutes, v ? 22 : 30], [3, v ? 30 : 40], [1, v ? 26 : 34], [0, v ? 26 : 34]]) {
      t = t || await pickTrain(page, { minDelay, margin, gap, km: 10, id: target.id });
    }
    if (!t) await rec.wait(700);
  }
  if (!t) throw new Error('no passenger train clear to tap');
  rec.fact(`tapped ${t.name} ${t.operator} ${t.origin} -> ${t.destination}, ${t.delay_minutes} min late (API at tap time)`);
  rec.mark('tap');
  await rec.tap(t.x, t.y);
  await page.waitForSelector('.detail-panel.has-selection.is-train', { timeout: 8000 });
  rec.mark('detail');
  await rec.wait(3800);
  // The panel's own "Why is it late?" box, for the screenshot pop-in.
  await rec.snap('.detail-panel .delay-why', 'why');
  rec.fact(`detail panel: ${(await page.$eval('.detail-panel', e => e.innerText.slice(0, 900))).replace(/\s+/g, ' ')}`);
  rec.mark('stops');
  if (v) await rec.scrollEl('.detail-panel', 140, 1400);
  else await page.locator('.detail-panel').hover().then(() => rec.scrollEl('.detail-panel', 120, 1400)).catch(() => {});
  await rec.wait(4500);
  rec.mark('end');
};
