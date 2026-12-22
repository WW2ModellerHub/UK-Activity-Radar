// When everything happens in "A month of trains, country by country", and
// where the camera is: pure functions of the time, shared by the page that
// draws it (countries.html), the film maker (countries.js) and the tests.
(function (root) {
  const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
  const smooth = (x) => { x = clamp(x); return x * x * x * (x * (6 * x - 15) + 10); };
  const span = (t, a, b) => clamp((t - a) / (b - a));
  const SECONDS = 18, QUICK = 7, EACH = 2, MINT = [84, 215, 165], RED = [255, 90, 77];
  // Where the camera looks for each (x: longitude, y: Mercator degrees, z: pixels a degree).
  const VIEWS = {
    LU: { x: 6.13, y: 57.66, z: 250 }, PT: { x: -7.7, y: 43.2, z: 100 }, ES: { x: -3.2, y: 44.1, z: 76 }, DE: { x: 10.4, y: 60.5, z: 64 }, AT: { x: 13.2, y: 54.5, z: 104 },
    GB: { x: -2.4, y: 65.4, z: 58 }, LINE: { x: -0.57, y: 60.1, z: 560 }, ALL: { x: 3.7, y: 55.3, z: 32.5 },
    NEAR: { x: 10.4, y: 60.3, z: 92 }, SOUTH: { x: -0.6, y: 60.0, z: 760 }, BOTH: { x: 5.7, y: 61.2, z: 56 },
  };
  const CENTRES = { LU: [6.13, 57.66], PT: [-8.2, 43.6], ES: [-3.7, 44.6], DE: [10.2, 59.9], AT: [14.2, 54.3], GB: [-1.6, 61] };
  const PINS = { LU: [6.13, 57.6], PT: [-8.1, 43.4], ES: [-3.6, 44.2], DE: [10.3, 60.0], AT: [14.2, 54.4], GB: [-1.4, 61.6] };
  const pounds = (eur, rate) => Math.round(eur / rate);
  const money = (n) => Math.round(n).toLocaleString('en-GB');

  function plan(prices) {
    const list = prices.countries, gb = prices.britain, slides = [], moves = [], pins = [];
    list.forEach((c, i) => {
      const start = i * EACH, gbp = pounds(c.eur, prices.eur_per_gbp);
      slides.push({ key: c.key, ask: 'A month of trains in', name: c.name, flag: c.flag, covers: c.covers, ticket: c.ticket, gbp, unit: 'a month', start, centre: CENTRES[c.key] });
      if (i) moves.push({ from: start - (i === 1 ? 0.9 : 0.65), to: start + (i === 1 ? 0.95 : 0.85), view: VIEWS[c.key] });   // the first leg is the longest
      pins.push({ text: `£${gbp}`, at: PINS[c.key], in: start + EACH - 0.3 });
    });
    const uk = list.length * EACH, pass = uk + 4, back = SECONDS - 0.9;
    slides.push({ key: gb.key, red: true, ask: 'A month of trains in', name: gb.name, flag: gb.flag, covers: gb.covers, ticket: gb.ticket, gbp: gb.gbp, unit: 'a month', start: uk, roll: 1.1, centre: CENTRES.GB });
    slides.push({ red: true, ask: gb.pass.ask, name: gb.pass.name, flag: '', covers: gb.pass.covers, ticket: gb.pass.ticket, gbp: gb.pass.gbp, unit: '', start: pass, roll: 0.6 });
    moves.push({ from: uk - 0.65, to: uk + 0.85, view: VIEWS.GB }, { from: uk + 0.85, to: uk + 2.35, view: VIEWS.LINE },
      { from: pass - 0.5, to: pass + 1.1, view: VIEWS.ALL }, { from: SECONDS - 1.7, to: SECONDS, view: VIEWS.LU });
    pins.push({ text: `£${gb.gbp}`, red: true, at: PINS.GB, in: pass + 0.5 });
    return {
      seconds: SECONDS, middle: 1160, slides, moves, pins, first: VIEWS.LU, uk, pass, back, fade: [back - 0.1, back + 0.6],
      line: { draw: [uk + 0.6, uk + 1.9], towns: [uk + 1.7, uk + 2.1], townsOut: [pass - 0.4, pass - 0.05], out: [back, back + 0.6] },
    };
  }

  // The quick hit: one whole country against one line, and what that comes to.
  function quick(prices) {
    const de = prices.countries.find((c) => c.key === 'DE'), gb = prices.britain, gbp = pounds(de.eur, prices.eur_per_gbp);
    const uk = 1.9, pass = 4.5, back = QUICK - 0.75, times = Math.floor(gb.gbp / gbp);
    return {
      // Moving from the very first frame: the glide back to Germany at the end carries on over the join.
      seconds: QUICK, middle: 1240, first: VIEWS.NEAR, over: { from: QUICK - 1.15, to: QUICK + 1.2, view: VIEWS.NEAR }, uk, pass, back, fade: [back - 0.1, back + 0.3], again: [pass, pass + 0.4], breaths: 1, pulses: 7, bar: false,
      slides: [
        { key: 'DE', ask: 'Every local train in', name: de.name, flag: de.flag, covers: 'And every tram and bus.', ticket: de.ticket, gbp, unit: 'a month', start: 0, centre: CENTRES.DE, steps: { ask: 0.3, covers: 0.65, ticket: 0.95 } },
        { key: 'GB', red: true, ask: 'One train line in', name: gb.name, flag: gb.flag, covers: gb.covers, ticket: gb.ticket, gbp: gb.gbp, unit: 'a month', start: uk, roll: 0.45, pop: 0.07, centre: CENTRES.GB, steps: { ask: 0, covers: 0.45, ticket: 0.8 } },
        { red: true, ask: 'One line costs the same as', name: `${times} Germanys`, flag: '', covers: `<span class="flags">${de.flag.repeat(times)}</span>`, ticket: '', gbp: times, label: `${times}×`, unit: '', start: pass, roll: 0.3, pop: 0.12 },
      ],
      moves: [{ from: uk - 0.5, to: uk + 1.05, view: VIEWS.SOUTH }, { from: pass - 0.5, to: pass + 0.95, view: VIEWS.BOTH }],
      pins: [{ text: `£${gbp}`, at: PINS.DE, in: pass + 0.25 }, { text: `£${gb.gbp}`, red: true, at: PINS.GB, in: pass + 0.25 }],
      line: { draw: [uk + 0.15, uk + 0.9], towns: [uk + 0.55, uk + 0.85], townsOut: [pass - 0.3, pass - 0.05], out: [back, back + 0.4] },
    };
  }

  // The smoothest way from one view to another (van Wijk and Nuij, 2003): it
  // draws back as it goes and closes in as it arrives, so the picture never
  // rushes past. k is 0 to 1 along the way.
  function glide(a, b, k) {
    const RHO = 1.05, w0 = 1080 / a.z, w1 = 1080 / b.z, dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy);
    if (d < 1e-6) { const w = w0 * Math.exp(Math.log(w1 / w0) * k); return { x: a.x, y: a.y, z: 1080 / w }; }
    const r2 = RHO * RHO, b0 = (w1 * w1 - w0 * w0 + r2 * r2 * d * d) / (2 * w0 * r2 * d), b1 = (w1 * w1 - w0 * w0 - r2 * r2 * d * d) / (2 * w1 * r2 * d);
    const r0 = Math.log(Math.sqrt(b0 * b0 + 1) - b0), r1 = Math.log(Math.sqrt(b1 * b1 + 1) - b1), S = (r1 - r0) / RHO, s = k * S;
    const u = (w0 / (r2 * d)) * (Math.cosh(r0) * Math.tanh(RHO * s + r0) - Math.sinh(r0));
    return { x: a.x + u * dx, y: a.y + u * dy, z: (1080 * Math.cosh(RHO * s + r0)) / (w0 * Math.cosh(r0)) };
  }
  const swing = (x) => 0.5 - 0.5 * Math.cos(Math.PI * clamp(x));

  // The camera, gliding from view to view, with a slow breath in the zoom.
  function cameraAt(P, t) {
    let from = P.first, c = { ...from };
    const over = P.over, late = over && t < over.to - P.seconds ? t + P.seconds : t;
    if (over && late > over.from) c = glide(P.moves[P.moves.length - 1].view, over.view, swing(span(late, over.from, over.to)));
    else for (const m of P.moves) {
      if (t >= m.to) { from = m.view; c = { ...from }; continue; }
      if (t > m.from) c = glide(from, m.view, swing(span(t, m.from, m.to)));
      break;
    }
    c.z *= 1 + 0.012 * Math.sin((2 * Math.PI * (P.breaths || 4) * t) / P.seconds);
    return c;
  }

  // How lit a country is: `on` its railway spreading out, `glow` while it is the one being talked about.
  function litAt(P, s, t) {
    const i = P.slides.indexOf(s), next = P.slides[i + 1], end = next ? next.start : P.seconds;
    if (i === 0) {
      const again = smooth(span(t, ...(P.again || [P.back + 0.1, P.seconds])));        // lit again for the loop
      return { on: 1, glow: Math.max(1 - smooth(span(t, end - 0.1, end + 0.5)), again) };
    }
    const off = smooth(span(t, P.fade[0], P.fade[1]));
    return { on: smooth(span(t, s.start - 0.05, s.start + 0.95)) * (1 - off), glow: smooth(span(t, s.start, s.start + 0.5)) * (1 - smooth(span(t, end - 0.1, end + 0.5))) };
  }

  // The words of slide i: in as its turn starts, out just before the next.
  function wordsAt(P, i, t) {
    const s = P.slides[i], next = P.slides[i + 1], end = next ? next.start : P.back;
    const shown = (a, b) => { const up = smooth(span(t, a, a + 0.28)), down = smooth(span(t, b - 0.2, b)); return { on: up * (1 - down), y: 34 * (1 - up) - 26 * down }; };
    if (i === 0 && t > P.back) return shown(P.back - 0.03, P.seconds + 9);
    if (i === 0) return shown(-1, end);
    return shown(s.start - 0.03, end);
  }

  // A line of a slide's words (ask, covers, ticket): the number and the country
  // first, then the rest slides in a line at a time. All there at once without steps.
  function lineAt(P, i, line, t) {
    const s = P.slides[i], wait = s.steps && s.steps[line];
    if (wait == null) return { on: 1, x: 0 };
    const k = i === 0 && t > P.back ? 0 : smooth(span(t, s.start + wait, s.start + wait + 0.25));
    return { on: k, x: -46 * (1 - k) };
  }

  // The big number, rolling on from the last price to the next.
  function priceAt(P, t) {
    let i = P.slides.length - 1;
    while (i > 0 && t < P.slides[i].start) i -= 1;
    let s = P.slides[i], was = i ? P.slides[i - 1] : s, start = s.start;
    if (t >= P.back) { was = P.slides[P.slides.length - 1]; s = P.slides[0]; start = P.back; }
    const roll = s.roll || 0.5, first = i === 0 && t < P.back;
    const k = first || s.label || was.label ? 1 : smooth(span(t, start, start + roll)), land = first ? 1 : span(t, start + roll - 0.12, start + roll + 0.25);
    const a = was.red ? RED : MINT, b = s.red ? RED : MINT;
    return {
      // Words in place of a sum of money ("10×") change over at once, with the pop.
      label: s.label || null,
      value: money(was.gbp + (s.gbp - was.gbp) * k), unit: k > 0.5 ? s.unit : was.unit,
      rgb: a.map((v, j) => Math.round(v + (b[j] - v) * smooth(k * 1.6))), scale: 1 + (s.pop || 0.05) * Math.sin(Math.PI * land),
    };
  }

  // The bar filling up to Britain, and the seconds left.
  function barAt(P, t) {
    if (P.bar === false) return { fill: 0, text: '', on: 0 };
    const left = P.uk - t;
    const on = t > P.back ? smooth(span(t, P.back + 0.2, P.seconds)) : 1 - smooth(span(t, P.uk - 0.05, P.uk + 0.35));
    return { fill: t > P.back ? 0 : span(t, 0, P.uk), text: `Britain in ${t > P.back ? Math.ceil(P.uk) : Math.max(1, Math.ceil(left - 1e-6))}`, on };
  }

  const api = { plan, quick, glide, cameraAt, litAt, wordsAt, lineAt, priceAt, barAt, pounds, SECONDS, QUICK, VIEWS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else Object.assign(root, api);
}(typeof window === 'undefined' ? globalThis : window));
