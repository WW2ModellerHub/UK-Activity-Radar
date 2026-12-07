// What each video shows and says. Segment times are named marks from the
// recording ("tap-0.9"); caption times are seconds into their segment, or a
// mark. A caption can be a function of the take's recorded facts (the text
// the page showed), so live figures are never typed in by hand. Re-read each
// take's clip.json before posting.
'use strict';

const MAP = 'Map © Mapbox © OpenStreetMap';
const RAIL = 'Contains Network Rail / National Rail data';
const pick = (re, f, i = 1) => (re.exec(f) || [])[i];

module.exports = {
  '01-trains': {
    title: 'Every train in Britain, live',
    endLine: 'Every train in Britain, live',
    credit: `${RAIL} · ${MAP}`,
    segments: [
      { clip: 'trains', from: 'national', to: 'busy+1.2' },
      // punch: zoom on the tap (its position comes from the take; x/y only
      // for takes recorded before taps were logged).
      { clip: 'trains', from: 'tap-0.9', to: 'end', tr: 'circleopen', punch: { x: 0.536, y: 0.477 } },
    ],
    landscape: {
      segments: [
        { clip: 'trains', from: 'national', to: 'busy+1.2' },
        { clip: 'trains', from: 'tap-0.9', to: 'end', tr: 'circleopen', punch: { x: 0.358, y: 0.317 } },
      ],
      pops: [{ seg: 1, at: 6.4, dur: 3.2, from: 'tap+5.5', crop: [0.695, 0.545, 0.295, 0.15], label: 'Why it’s late', maxW: 760 }],
    },
    // A "screenshot" of the panel's own explanation, flown in.
    pops: [{ seg: 1, at: 6.4, dur: 3.2, from: 'tap+5.5', crop: [0.02, 0.515, 0.96, 0.19], label: 'Why it’s late' }],
    captions: [
      { seg: 0, at: 0, dur: 3.1, kind: 'hook', text: 'Every train in Britain. *Live.*' },
      { seg: 0, at: 3.3, dur: 3.8, text: 'Coloured by lateness', sub: 'Green on time · amber late · red very late' },
      { seg: 1, at: 0.1, dur: 2.2, text: 'Tap any train' },
      { seg: 1, at: 2.4, dur: 4.2, text: f => {
        const late = pick(/detail panel: .*?(\d+) min late/, f);
        return late && late !== '0' ? `Every stop, platform and *${late} min late*` : 'Every stop, platform and *minutes late*';
      } },
      { seg: 1, at: 6.8, dur: 3.6, text: f => /Why is it late\?/.test(f) ? '…and *why* it’s late' : 'Free. No app to install.' },
    ],
    thumb: 'detail+0.5',
  },

  '02-planes': {
    title: 'What’s that plane overhead?',
    endLine: 'Live planes, trains and more over the UK',
    credit: `Aircraft: FlyItalyADSB (CC BY-SA 4.0) · adsb.lol (ODbL) · ${MAP}`,
    segments: [
      { clip: 'planes', from: 'national', to: 'busy+1.0' },
      { clip: 'planes', from: 'tap-0.8', to: 'end', tr: 'circleopen', punch: {} },
      { clip: 'planes-share', from: 'share', to: 'end', tr: 'slideup' },
    ],
    // The share card the site made for this plane (saved by the share scene).
    // Check the card for a photo credit before posting.
    pops: [{ seg: 2, at: 1.6, dur: 2.8, clip: 'planes-share', file: 'card.png', label: 'Share card' }],
    captions: [
      { seg: 0, at: 0, dur: 3.1, kind: 'hook', text: 'What’s that plane *overhead?*' },
      { seg: 0, at: 3.3, dur: 3.0, text: f => `${pick(/aircraft markers in national view: (\d+)/, f) || 'Hundreds of'} aircraft over the UK *right now*` },
      { seg: 1, at: 0.1, dur: 2.0, text: 'Tap one' },
      { seg: 1, at: 2.3, dur: 4.4, text: f => {
        const m = /panel: \S+ (?:Route )?× (.+?) \([A-Z]{3}\) → (.+?) \([A-Z]{3}\)/.exec(f);
        return m ? `*${m[1]} → ${m[2]}*` : 'Where it’s going';
      }, sub: 'Route, height and speed, live' },
      { seg: 2, at: 0.3, dur: 3.8, text: 'Share it', sub: 'Live facts. *Never the exact position.*' },
    ],
    thumb: 'detail+0.3',
  },

  '03-timetable': {
    title: 'New timetable on 13 December: will it deliver?',
    endLine: 'Timetable Change Tracker · activityradar.uk/timetable-change',
    credit: `${RAIL}`,
    capPos: 'right',
    segments: [
      { clip: 'timetable', from: 'national', to: 'table+2.6' },
      { clip: 'timetable', from: 'se-0.2', to: 'routes+2.6' },
      { clip: 'timetable', from: 'tl', to: 'end' },
    ],
    captions: [
      { seg: 0, at: 0, dur: 3.0, kind: 'hook', text: 'New rail timetable: *Sunday 13 Dec*' },
      { seg: 0, at: 3.1, dur: 3.6, text: f => {
        const d = pick(/against [\d,]+ now \((\+[\d,]+)\)/, f);
        return d ? `*${d}* weekday trains booked across Britain` : 'Every operator: trains added and cut';
      } },
      { seg: 1, at: 0.2, dur: 3.0, text: f => {
        const d = pick(/southeastern:.*?now: (\+[\d,]+)/i, f);
        return d ? `Southeastern: *${d}* trains a weekday` : 'Southeastern’s new timetable';
      }, sub: 'As booked, before it starts' },
      { seg: 1, at: 'deliver+0.1', dur: 3.6, text: 'Will it deliver?', sub: f => {
        const p = pick(/last four weeks: ([\d.]+%) on time/, f);
        return p ? `Now: *${p}* on time. We’ll track every train.` : 'We’ll track every train from day one';
      } },
      { seg: 1, at: 'routes+0.1', dur: 2.6, text: 'Route by route', sub: 'Which stations gain and lose trains' },
      { seg: 2, at: 0.2, dur: 3.2, text: f => {
        const n = pick(/thameslink: .*?(\d+) new direct routes/i, f);
        return n ? `Thameslink: *${n} new direct routes* booked` : 'Thameslink: new direct routes booked';
      } },
      { seg: 2, at: 3.6, dur: 3.0, text: 'Check yours', sub: '*activityradar.uk/timetable-change*' },
    ],
    pops: [{ seg: 0, at: 'table+0.3', dur: 2.8, from: 'table+0.5', crop: [0, 0.34, 1, 0.56], label: 'Every operator, booked' }],
    landscape: { pops: [{ seg: 0, at: 'table+0.3', dur: 2.8, from: 'table+0.5', crop: [0.02, 0.24, 0.6, 0.62], label: 'Every operator, booked', maxW: 820 }] },
    thumb: 'deliver+0.4',
    still: 2.0,
  },

  '04-route': {
    title: 'Is my route actually running today?',
    capPos: 'right',
    endLine: 'Live trains, buses and closures for your route',
    credit: `${RAIL} · ${MAP}`,
    segments: [
      { clip: 'route', from: 'route', to: 'buses+3.0' },
      { clip: 'route', from: 'results-0.4', to: 'end' },
    ],
    captions: [
      { seg: 0, at: 0, dur: 3.0, kind: 'hook', text: 'Is my train *actually running* today?' },
      { seg: 0, at: 'works+0.1', dur: 3.4, text: 'Engineering works?', sub: f => {
        const d = pick(/Replacement buses run between .+? on (.+?)\. Some/, f);
        const short = d && d.replace(/ (January|February|March|April|May|June|July|August|September|October|November|December)/g, '').replace(/\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*day/g, '$1').replace(/,? and /, ', ');
        return short ? `Replacement buses: ${short}` : 'Replacement buses, before you travel';
      } },
      { seg: 0, at: 'buses+0.1', dur: 2.8, text: 'Every *replacement bus* today' },
      { seg: 1, at: 0.3, dur: 4.2, text: 'Then plan it, live', sub: f => /min late/.test(pick(/planner: (.*)/, f) || '') ? 'Lateness, platforms and fares' : 'Platforms and fares' },
    ],
    pops: [{ seg: 0, at: 'buses+0.4', dur: 2.6, from: 'buses+0.5', crop: [0.02, 0.28, 0.96, 0.5], label: 'Replacement buses' }],
    landscape: { pops: [{ seg: 0, at: 'buses+0.4', dur: 2.6, from: 'buses+0.5', crop: [0.04, 0.16, 0.92, 0.84], label: 'Replacement buses', maxW: 820 }] },
    thumb: 'buses+0.4',
  },

  '05-roads': {
    title: 'Roads, floods and closures near you',
    endLine: 'Roads, rail, floods and more, live',
    credit: `Powered by National Highways · Incidents © TomTom · Environment Agency flood data · ${MAP}`,
    segments: [
      { clip: 'roads', from: 'national', to: 'detail+4.2', punch: { x: 0.5, y: 0.35 } },
      { clip: 'roads', from: 'floodzoom-0.6', to: 'end-1.3', tr: 'slideup' },
    ],
    // Vertical take: a roadside camera still loads at detail+3.6 (licence
    // unclear), so this shot ends before it.
    vertical: {
      segments: [
        { clip: 'roads', from: 'national', to: 'detail+3.0', punch: { x: 0.5, y: 0.35 } },
        { clip: 'roads', from: 'floodzoom-0.6', to: 'end-0.5', tr: 'slideup' },
      ],
    },
    pops: [{ seg: 0, at: 'detail+0.7', dur: 2.2, from: 'detail+1.5', crop: [0, 0.375, 1, 0.3], label: 'When it clears' }],
    landscape: {
      segments: [
        { clip: 'roads', from: 'national', to: 'detail+4.2', punch: { x: 0.36, y: 0.49 } },
        { clip: 'roads', from: 'floodzoom-0.6', to: 'end-1.8', tr: 'slideup' },
      ],
      pops: [{ seg: 0, at: 'detail+1.2', dur: 2.8, from: 'detail+1.5', crop: [0.69, 0, 0.3, 0.43], label: 'When it clears', maxW: 640 }],
    },
    captions: [
      { seg: 0, at: 0, dur: 3.0, kind: 'hook', text: 'Roadworks and closures *near you*' },
      { seg: 0, at: 'lines+0.2', dur: 3.0, text: 'Drawn along the road', sub: 'Red severe · orange major · grey dashed planned' },
      { seg: 0, at: 'detail+0.1', dur: 2.9, text: 'Lanes closed, why, and when it clears' },
      { seg: 1, at: 0.3, dur: 4.0, text: 'Plus flood alerts', sub: 'From the Environment Agency, live' },
    ],
    thumb: 'lines+0.5',
  },
};
