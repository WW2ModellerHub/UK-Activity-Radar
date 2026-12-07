// Video 3: "New timetable on 13 December: will it deliver?".
// National tracker -> Southeastern (trains added, routes gaining, the
// "Will it deliver?" baseline) -> Thameslink (booked new direct routes).
'use strict';

async function scrollTo(rec, selector, offset = 0, ms = 1500) {
  const y = await rec.page.evaluate(([sel, off]) => {
    const all = [...document.querySelectorAll('h1,h2,section,table,p')];
    const el = all.find(e => e.textContent.trim().startsWith(sel)) || (() => { try { return document.querySelector(sel); } catch { return null; } })();
    return el ? el.getBoundingClientRect().top + off : 0;
  }, [selector, offset]);
  await rec.scrollEl(null, y, ms);
}

module.exports = async function timetable(rec, shape) {
  const v = shape === 'vertical';
  await rec.goto('/timetable-change', 3000);
  await rec.page.addStyleTag({ content: 'html{scroll-behavior:auto!important}' });
  rec.fact(`national: ${(await rec.page.$eval('main, body', e => e.innerText.slice(0, 700))).replace(/\s+/g, ' ')}`);
  // Landscape: the text pages are laid out for reading, not video. Scale up.
  const bigger = () => v ? null : rec.page.addStyleTag({ content: 'body{zoom:1.2} main,.top,footer{max-width:640px;margin-left:24px;margin-right:0}' });
  await bigger();
  await rec.start();
  rec.mark('national');
  await rec.wait(2500);
  await scrollTo(rec, 'table', v ? -260 : -170, 1800);
  rec.mark('table');
  await rec.wait(3000);

  await rec.navigate('/timetable-change/southeastern', 600);
  await rec.page.addStyleTag({ content: 'html{scroll-behavior:auto!important}' });
  await bigger();
  rec.fact(`southeastern: ${(await rec.page.$eval('main, body', e => e.innerText.slice(0, 1400))).replace(/\s+/g, ' ')}`);
  rec.mark('se');
  await rec.wait(2800);
  await scrollTo(rec, 'Will it deliver?', v ? -230 : -150, 1600);
  rec.mark('deliver');
  await rec.wait(3500);
  await scrollTo(rec, 'Trains a day, by route', v ? -200 : -120, 1400);
  rec.mark('routes');
  await rec.wait(3000);

  await rec.navigate('/timetable-change/thameslink', 600);
  await rec.page.addStyleTag({ content: 'html{scroll-behavior:auto!important}' });
  await bigger();
  rec.fact(`thameslink: ${(await rec.page.$eval('main, body', e => e.innerText.slice(0, 900))).replace(/\s+/g, ' ')}`);
  rec.mark('tl');
  await rec.wait(1500);
  await scrollTo(rec, 'Booked new direct trains', v ? -230 : -140, 1600);
  rec.fact(`thameslink new direct: ${(await rec.page.evaluate(() => { const h = [...document.querySelectorAll('h2')].find(e => /new direct/i.test(e.textContent)); return h ? h.textContent + ' ' + h.nextElementSibling.innerText.slice(0, 500) : 'none'; })).replace(/\s+/g, ' ')}`);
  rec.mark('direct');
  await rec.wait(3500);
  rec.mark('end');
};
