// Video 2, part 2: the public page a shared plane opens (live facts, no exact
// position), for the aircraft tapped in the last planes recording.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { BASE } = require('../lib/recorder');

module.exports = async function planesShare(rec, shape) {
  const meta = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'out', 'clips', `planes-${shape}`, 'clip.json'), 'utf8'));
  const id = meta.facts.map(f => /^share id: (\S+)/.exec(f)?.[1]).find(Boolean);
  if (!id) throw new Error('record the planes scene first');
  // The link-preview card the site makes for this share, for the pop-in.
  const card = await rec.page.request.get(`${BASE}/live/${encodeURIComponent(id)}/card.png`).catch(() => null);
  if (card && card.ok()) fs.writeFileSync(path.join(rec.outDir, 'card.png'), await card.body());
  await rec.goto(`/live/${encodeURIComponent(id)}`, 4000);
  rec.fact(`share page ${id}: ${(await rec.page.evaluate(() => document.body.innerText.slice(0, 600))).replace(/\s+/g, ' ')}`);
  await rec.start();
  rec.mark('share');
  await rec.wait(4500);
  rec.mark('end');
};
