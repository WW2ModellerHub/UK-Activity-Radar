// Video 4: "Is my route actually running today?".
// A route page with rail replacement buses booked today -> the journey
// planner for the same trip, with live lateness, platforms and notices.
// Pick the route from /engineering-today on the day; set ROUTE_FROM/ROUTE_TO.
'use strict';
const FROM = process.env.ROUTE_FROM || 'Middlesbrough';
const TO = process.env.ROUTE_TO || 'Redcar Central';
const slug = s => s.toLowerCase().replace(/&/g, 'and').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

async function scrollToText(rec, text, offset) {
  const y = await rec.page.evaluate(([t, off]) => {
    const el = [...document.querySelectorAll('h1,h2,h3,section,p,table')].find(e => e.textContent.trim().startsWith(t));
    return el ? el.getBoundingClientRect().top + off : 0;
  }, [text, offset]);
  await rec.scrollEl(null, y, 1500);
}

module.exports = async function route(rec, shape) {
  const v = shape === 'vertical';
  const path = `/trains/${slug(FROM)}-to-${slug(TO)}`;
  await rec.goto(path, 3000);
  const text = (await rec.page.evaluate(() => document.body.innerText)).replace(/\s+/g, ' ');
  rec.fact(`route page ${path}: ${text.slice(0, 1200)}`);
  if (!/replacement bus/i.test(text)) throw new Error(`no replacement buses on ${path} today: pick another route from /engineering-today`);

  // Landscape: the text pages are laid out for reading, not video. Scale up.
  const bigger = () => v ? null : rec.page.addStyleTag({ content: 'body{zoom:1.2} main,.top,footer{max-width:640px;margin-left:24px;margin-right:0}' });
  await bigger();
  await rec.start();
  rec.mark('route');
  await rec.wait(3000);
  await scrollToText(rec, 'Engineering works', v ? -240 : -140);
  rec.mark('works');
  await rec.wait(3200);
  await scrollToText(rec, 'Replacement buses today', v ? -220 : -120);
  rec.mark('buses');
  await rec.wait(3500);

  // The planner, filled in and run by its own deep link.
  await rec.navigate(`/?from=${encodeURIComponent(FROM)}&to=${encodeURIComponent(TO)}&mode=train`, 1500);
  rec.mark('planner');
  await rec.page.waitForSelector('#journey-dialog[open]', { timeout: 15000 }).catch(() => {});
  await rec.page.waitForFunction(() => /journey options|No journeys|no trains/i.test(document.querySelector('#journey-dialog')?.innerText || ''), null, { timeout: 40000 });
  // The station suggestions can stay open over the results after a deep
  // link: close them, then bring the first journey into view.
  await rec.page.evaluate(() => document.querySelectorAll('.journey-suggest').forEach(l => l.classList.add('hidden')));
  await rec.page.evaluate(() => { const o = document.querySelector('#journey-dialog .journey-option-head'); const box = o?.closest('[class*=scroll], dialog, #journey-dialog');
    if (o) o.scrollIntoView({ behavior: 'smooth', block: 'start' }); });
  rec.mark('results');
  await rec.wait(4000);
  rec.fact(`planner: ${(await rec.page.evaluate(() => (document.querySelector('#journey-dialog') || document.body).innerText.slice(0, 1500))).replace(/\s+/g, ' ')}`);
  rec.mark('extras');
  await rec.page.evaluate(() => { const o = [...document.querySelectorAll('#journey-dialog .journey-legs')][0]; if (o) o.scrollIntoView({ behavior: 'smooth', block: 'center' }); });
  await rec.wait(3500);
  rec.mark('end');
};
