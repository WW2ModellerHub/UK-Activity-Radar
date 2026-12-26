/* The live TV screen (/tv): a full-screen map that goes where something is
   happening and says why. A fixed 1920x1080 stage, scaled to the window, for
   OBS (or any browser source) to capture and stream.

   Options in the address:
     ?music=macleod   credit Kevin MacLeod (incompetech.com), CC BY 4.0
     ?music=<words>   any other music credit to show
     ?sound=on        a short chime when something breaks (a stream's audio)
     ?night=on|off    force the night look on or off (by default it follows the sun)
     ?chat=off        hide the YouTube chat (the viewer count stays)
*/
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const REQUEST_AFTER = 8000;             // ms a scene stays on before a viewer's request takes over
  const SCENE_SECONDS = 34, NEWS_SECONDS = 44, POSITIONS_SECONDS = 9, FEED_SECONDS = 30;
  const KIND = {
    trains: { colour: '#129b55' }, buses: { colour: '#7c3aed' }, planes: { colour: '#c026d3' },
    airport: { colour: '#1a56db' }, floods: { colour: '#d7372f' }, weather: { colour: '#d98a00' },
    rain: { colour: '#0e7490' }, overview: { colour: '#0f1a2a' }, special: { colour: '#b45309' }, fact: { colour: '#0f766e' },
    late: { colour: '#d7372f' }, sky: { colour: '#c026d3' }, data: { colour: '#1a56db' },
    roads: { colour: '#e0301e' }, jams: { colour: '#f59e0b' }, camera: { colour: '#0f1a2a' }, london: { colour: '#e11d48' },
    race: { colour: '#9333ea' }, landings: { colour: '#1a56db' }, board: { colour: '#129b55' }, rare: { colour: '#a16207' }, chat: { colour: '#be123c' },
  };
  const params = new URLSearchParams(location.search);
  const SOUND = /^(1|on|yes)$/i.test(params.get('sound') || '');
  let night = false;                       // the night look (set from the feed, tv.css .night)
  const NIGHT = (params.get('night') || 'auto').toLowerCase();
  const CHAT = !/^(0|off|no)$/i.test(params.get('chat') || '');
  // The "subscribe" reminder: on whenever the stream's YouTube is set up
  // (?subscribe=on forces it, =off hides it, =quiet shows it without a sound).
  const SUBSCRIBE = (params.get('subscribe') || 'auto').toLowerCase();
  // ?shorts=1: a tall 1080 x 1920 stage for YouTube Shorts, TikTok and Reels
  // clips: the map on top, the card below it, no side widgets (tv.css .shorts).
  const SHORTS = /^(1|on|yes)$/i.test(params.get('shorts') || '');
  const W = SHORTS ? 1080 : 1920, H = SHORTS ? 1920 : 1080;
  // ?kinds=landings,late: only these kinds of scene, to film one sort of moment.
  const KINDS = new Set((params.get('kinds') || '').toLowerCase().split(',').map((k) => k.trim()).filter(Boolean));
  $('stage').classList.toggle('shorts', SHORTS);
  // ?shorts=1&live=1: the tall stage as a 24/7 vertical live stream, found in
  // YouTube's Shorts feed. Breaking alerts on; the card raised and shorter,
  // clear of the chat YouTube lays over the bottom of the player; and a line
  // inviting viewers to steer the map from the chat (tv.css .vlive).
  const VLIVE = SHORTS && /^(1|on|yes)$/i.test(params.get('live') || '');
  $('stage').classList.toggle('vlive', VLIVE);

  // --- the stage keeps its shape (16:9, or 9:16 for Shorts) at any window size
  // A window can report no size at all while it opens (a Chrome --app
  // window, a browser source): the stage would be scaled to nothing and
  // stay a blank page until the window changed size. So fit() is run again
  // every second, and does nothing until the window has a size.
  let fitted = '';
  function fit() {
    if (!(window.innerWidth > 0 && window.innerHeight > 0)) return;
    const size = `${window.innerWidth}x${window.innerHeight}`;
    if (size === fitted) return;
    fitted = size;
    const scale = Math.min(window.innerWidth / W, window.innerHeight / H);
    const stage = $('stage');
    stage.style.transform = `scale(${scale})`;
    stage.style.left = `${(window.innerWidth - W * scale) / 2}px`;
    stage.style.top = `${(window.innerHeight - H * scale) / 2}px`;
    // When the window is bigger than the 1920 x 1080 stage, the stage is blown
    // up and a one-to-one canvas would be too: draw the map's lines and dots
    // at twice the resolution then (Leaflet's canvases follow L.Browser.retina).
    if (window.L && L.Browser) L.Browser.retina = (window.devicePixelRatio || 1) * scale > 1.05;
  }
  window.addEventListener('resize', fit);
  window.addEventListener('load', fit);
  setInterval(fit, 1000);
  fit();

  // The totals that tick every second (widgets, below): set before the clock first ticks.
  let totals = null;
  const shownCount = {};

  // --- clock, in UK time whatever the capturing machine's zone
  const clockFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', hour12: false });
  const dateFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', weekday: 'long', day: 'numeric', month: 'long' });
  function tick() {
    const now = new Date(Date.now());
    $('clock').textContent = clockFmt.format(now);
    $('date').textContent = dateFmt.format(now);
    countdowns(now.getTime() / 1000);
    tickCounters(now.getTime() / 1000);
  }
  // A value with a time on it (a landing) counts down live: "4 min", then "0:42", then "Landing".
  function countdown(left) {
    if (left <= 15) return 'Landing';
    if (left < 120) return `${Math.floor(left / 60)}:${String(Math.floor(left % 60)).padStart(2, '0')}`;
    return `${Math.round(left / 60)} min`;
  }
  // A train's countdown: "4 min", then "Due".
  const untilTrain = (left) => (left < 30 ? 'Due' : `${Math.round(left / 60)} min`);
  function countdowns(now) {
    document.querySelectorAll('[data-at]').forEach((el) => {
      const text = countdown(Number(el.dataset.at) - now);
      if (el.textContent !== text) el.textContent = text;
    });
    document.querySelectorAll('[data-leaves]').forEach((el) => {
      const text = untilTrain(Number(el.dataset.leaves) - now);
      if (el.textContent !== text) el.textContent = text;
    });
  }
  setInterval(tick, 1000);
  tick();

  // --- credits
  const music = new URLSearchParams(location.search).get('music');
  const musicCredit = !music ? '' : music.toLowerCase() === 'macleod'
    ? 'Music: Kevin MacLeod (incompetech.com), licensed under Creative Commons: By Attribution 4.0'
    : `Music: ${music.slice(0, 140)}`;
  let aircraftCredit = 'Aircraft: ADSB.lol (ODbL)';
  let tempCredit = false, roadCredit = '', mapCredit = '© OpenStreetMap © Mapbox';
  function credits(rain) {
    $('credit').textContent = [mapCredit, aircraftCredit, 'Trains: Network Rail',
      rain ? 'Rain radar: EUMETNET OPERA, CC BY 4.0' : '', tempCredit ? 'Temperature: EUMETNET, CC BY 4.0' : '',
      roadCredit, musicCredit].filter(Boolean).join(' · ');
  }
  credits(false);

  // --- the map
  const map = L.map('map', { zoomControl: false, attributionControl: false, preferCanvas: true, zoomSnap: 0.1,
    inertia: false, keyboard: false }).setView([54.3, -2.6], 6);
  const renderer = L.canvas({ padding: 0.4 });
  // While the map flies between scenes the dot canvas is stretched with the
  // zoom (huge, blurry dots): fade it out for the flight, back once landed
  // and redrawn at the new size.
  function dotsVisible(on) {
    const canvas = renderer._container;
    for (const c of [canvas, trailCanvas]) if (c) { c.style.transition = 'opacity .35s'; c.style.opacity = on ? '1' : '0'; }
    if (!on) headcodeLayer.clearLayers();   // redrawn where it lands
  }
  // The railway network under everything: the map is never an empty
  // field, even on a quiet Sunday night. Its own canvas, below the dots.
  map.createPane('rail').style.zIndex = 350;
  const railRenderer = L.canvas({ pane: 'rail', padding: 0.4 });
  const railNational = L.layerGroup().addTo(map), railDetail = L.layerGroup();
  const railCells = new Map(), railDrawn = new Set();
  // Zoomed out to the whole country the lines go thin and faint, so the dots on them still read.
  const railWide = () => map.getZoom() < 7.5;
  const railStyle = () => {
    const wide = railWide();
    return night ? { color: '#6d8bbd', weight: wide ? 1.1 : 1.7, opacity: wide ? 0.35 : 0.5 }
      : { color: '#97a3b4', weight: wide ? 1.1 : 1.7, opacity: wide ? 0.4 : 0.55 };
  };
  function railLines(group, lines) {
    for (const line of lines || []) {
      if ((line.points || []).length < 2) continue;
      L.polyline(line.points, { ...railStyle(), renderer: railRenderer, pane: 'rail', interactive: false,
        lineCap: 'round', lineJoin: 'round' }).addTo(group);
    }
  }
  function restyleRail() {
    const style = railStyle();
    [railNational, railDetail].forEach((g) => g.eachLayer((l) => l.setStyle(style)));
  }
  // Flying in from the whole country, Leaflet only stretches the drawn canvas
  // (a 1 px line at zoom 6 is a 100 px smear by zoom 13) and redraws it on
  // landing. Redraw the railway every few frames of the flight instead, so it
  // stays sharp all the way down.
  let railRedrawAt = 0;
  // Leaflet keeps far-out map tiles on screen, stretched, until the close-up
  // ones arrive: a town name from zoom 7 is a metre-high smear at zoom 12.
  // Tiles from more than a level further out are hidden; behind them is the
  // map's own plain colour (tv.css), never a blur.
  function hideStretchedTiles() {
    for (const layer of [baseLayer]) {
      if (!layer || !layer._levels || layer._tileZoom === undefined) continue;
      for (const [z, level] of Object.entries(layer._levels)) {
        level.el.style.visibility = Number(z) < layer._tileZoom - 1 ? 'hidden' : '';   // shrunk close-ups stay sharp
      }
    }
  }
  map.on('zoomend moveend', hideStretchedTiles);
  map.on('zoom', () => {
    hideStretchedTiles();
    const now = performance.now();
    if (now - railRedrawAt < 120 || !railRenderer._map) return;
    railRedrawAt = now;
    try { railRenderer._reset(); } catch (_) { /* redrawn on landing */ }
  });
  fetch('/api/rail/lines/national').then((r) => r.json()).then((d) => railLines(railNational, d.lines)).catch(() => {});
  // Close in, the detailed lines for the half-degree cells in view.
  // Road scenes are about the roads: the railway goes, so the highlighted
  // problems are the only lines on the map.
  let railOff = false;
  function railShown(on) {
    railOff = !on;
    if (!on) { map.removeLayer(railNational); map.removeLayer(railDetail); return; }
    if (!map.hasLayer(railNational) && !map.hasLayer(railDetail)) (map.getZoom() >= 9.5 ? railDetail : railNational).addTo(map);
  }
  function railDetailFor(bounds, zoom) {
    if (railOff) return;
    const close = zoom >= 9.5;
    if (close && !map.hasLayer(railDetail)) { railDetail.addTo(map); map.removeLayer(railNational); }
    if (!close && map.hasLayer(railDetail)) { map.removeLayer(railDetail); railNational.addTo(map); }
    if (!close) return;
    for (let cx = Math.floor(bounds.getWest() / 0.5); cx <= Math.floor(bounds.getEast() / 0.5); cx += 1) {
      for (let cy = Math.floor(bounds.getSouth() / 0.5); cy <= Math.floor(bounds.getNorth() / 0.5); cy += 1) {
        const key = `${cx}:${cy}`;
        if (railCells.has(key)) continue;
        railCells.set(key, true);
        fetch(`/api/rail/lines/1/${cx}/${cy}`).then((r) => (r.ok ? r.json() : null)).then((d) => {
          if (!d) { railCells.delete(key); return; }
          railLines(railDetail, (d.lines || []).filter((l) => !railDrawn.has(l.id) && railDrawn.add(l.id)));
        }).catch(() => railCells.delete(key));
      }
    }
  }
  let railWasWide = null;
  map.on('moveend', () => {
    railDetailFor(map.getBounds(), map.getZoom());
    if (railWide() !== railWasWide) { railWasWide = railWide(); restyleRail(); }
  });
  const dotLayer = L.layerGroup().addTo(map);
  const planeLayer = L.layerGroup().addTo(map);
  const markLayer = L.layerGroup().addTo(map);
  const headcodeLayer = L.layerGroup().addTo(map);
  const markSvg = L.svg({ padding: 0.3 });   // road highlights: SVG, so they can glow and pulse
  let rainLayer = null;
  map.on('zoomend', () => softenRain());

  // The base map: day and night styles. Without the night style (no Mapbox
  // token) the day map is darkened in tv.css instead.
  let baseLayer = null, baseOptions = null, dayUrl = null, nightUrl = null;
  function base(url) {
    const layer = L.tileLayer(url, baseOptions);
    if (!baseLayer) { baseLayer = layer.addTo(map); return; }
    // The new style fades in over the old, which goes once the new one has drawn.
    const old = baseLayer;
    baseLayer = layer;
    layer.setOpacity(0).addTo(map).bringToBack();
    let done = false;
    const swap = () => {
      if (done) return;
      done = true;
      layer.setOpacity(1);
      setTimeout(() => map.removeLayer(old), 900);
    };
    layer.once('load', swap);
    setTimeout(swap, 6000);
  }
  function setNight(on) {
    if (NIGHT === 'on') on = true;
    if (NIGHT === 'off') on = false;
    if (on === night && baseLayer) return;
    night = on;
    $('stage').classList.toggle('night', night);
    $('stage').classList.toggle('night-dimmed', night && !nightUrl);
    restyleRail();
    if (dayUrl) base(night && nightUrl ? nightUrl : dayUrl);
  }
  fetch('/api/map/config').then((r) => r.json()).then((config) => {
    // Each tile is drawn a pixel larger than its slot (tv.css): where rows
    // meet on a half pixel, the page showed through as a white line.
    if (config && config.configured && config.tile_url) {
      const size = Number(config.tile_size || 512);
      // High-resolution tiles: between whole zoom levels a tile is drawn up
      // to 1.4 times its size, and the slot is a pixel bigger than the tile
      // (tv.css) — a standard tile went soft, a @2x one stays sharp.
      const sharp = (url) => (url && url.includes('api.mapbox.com') && !url.includes('@2x') ? url.replace('/{y}?', '/{y}@2x?') : url);
      document.documentElement.style.setProperty('--tv-tile', `${size}px`);
      baseOptions = { tileSize: size, zoomOffset: Number(config.zoom_offset ?? -1),
        maxZoom: 18, crossOrigin: true, keepBuffer: 4, className: 'tv-tile' };
      dayUrl = sharp(config.tile_url);
      nightUrl = sharp(config.night_tile_url) || null;
    } else {
      document.documentElement.style.setProperty('--tv-tile', '256px');
      baseOptions = { maxZoom: 19, crossOrigin: true, keepBuffer: 4, className: 'tv-tile' };
      dayUrl = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
      mapCredit = '© OpenStreetMap contributors';
      credits(Boolean(rainLayer));
    }
    const wanted = NIGHT === 'on' || (NIGHT !== 'off' && Boolean(feed && feed.night));
    night = !wanted;              // so setNight always draws the first map
    setNight(wanted);
    if (config && config.aircraft_attribution) {
      const tmp = document.createElement('div');
      tmp.innerHTML = config.aircraft_attribution;
      aircraftCredit = tmp.textContent.trim();
      credits(Boolean(rainLayer));
    }
  }).catch(() => {});

  // Deep purple disappears into the night map: the buses outside London
  // went unseen and the country looked like one blob. A lighter purple by night.
  const busColour = () => (night ? '#b197fc' : '#7c3aed');
  const trainColour = (d) => (typeof d !== 'number' ? '#8a97a8' : d >= 15 ? '#d7372f' : d >= 5 ? '#d98a00' : '#129b55');
  const planeColour = (flag) => (flag === 'e' ? '#d7372f' : flag === 'm' ? '#c026d3' : flag === 's' ? '#d98a00' : '#1a56db');
  const PLANE = (colour) => `<svg viewBox="0 0 24 24"><path fill="${colour}" stroke="#fff" stroke-width="1.2" d="M12 1.5c.9 0 1.5 1 1.5 2.3V9l8 4.6v2.1l-8-2.4v5.2l2.6 2v1.7L12 21l-4.1 1.2v-1.7l2.6-2v-5.2l-8 2.4v-2.1l8-4.6V3.8c0-1.3.6-2.3 1.5-2.3z"/></svg>`;

  let scene = null, layers = 'ta', planes = new Map();

  function drawDots(rows) {
    dotLayer.clearLayers();
    const z = map.getZoom();
    const r = z >= 10 ? 7 : z >= 8 ? 5 : 2.6;
    const ring = z >= 8 ? 2 : 0;          // the whole country: plain dots, no white rings to crowd it
    for (const row of rows) {
      if (row[0] === 't') {
        L.circleMarker([row[1], row[2]], { renderer, radius: r, color: '#fff', weight: ring, stroke: ring > 0, fillColor: trainColour(row[3]),
          fillOpacity: 1, interactive: false }).addTo(dotLayer);
      } else if (row[0] === 'b') {
        L.circleMarker([row[1], row[2]], { renderer, radius: Math.max(2.6, r - 1), color: '#fff', weight: ring ? 1.5 : 0, stroke: ring > 0,
          fillColor: typeof row[3] === 'number' && row[3] >= 5 && !(scene && scene.road) ? '#d98a00' : busColour(), fillOpacity: 1, interactive: false }).addTo(dotLayer);
      }
    }
  }

  // Headcodes beside the trains, the way rail fans read the map. Zoomed in to
  // a city, the rare workings first (test trains 1Q/2Q/3Q, railhead treatment
  // 3S/3J, light engines 0xxx, specials 1Z/5Z, freight 4/6/7), then the
  // latest; zoomed out a little, only the rare and the very late. Never on top
  // of each other or under a card, and never twice (a scene's own tag wins).
  const HEADCODE = /^\d[A-Z]\d{2}$/;
  // How rare a working is: test trains, then leaf-busters, light engines and
  // specials, then freight (0 for an everyday train).
  const rareWorking = (hc) => (/^[123]Q/.test(hc) ? 4 : /^3[SJ]/.test(hc) ? 3 : /^(?:0|1Z|5Z)/.test(hc) ? 2 : /^[467]/.test(hc) ? 1 : 0);
  const HEADCODE_ZOOM = 8.5, HEADCODE_ALL_ZOOM = 10;
  function drawHeadcodes(rows) {
    headcodeLayer.clearLayers();
    const z = map.getZoom();
    if (z < HEADCODE_ZOOM || !layers.includes('t') || (scene && scene.cameras)) return;   // (the cameras' map: their pins, not codes)
    const tagged = new Set(((scene && scene.marks) || []).map((m) => String(m.label || '').split(' ')[0]));
    // A station board's own trains come first and wear the board's colour,
    // so a row on the card can be found moving on the map.
    const onBoard = new Set((scene && scene.headcodes) || []);
    const trains = rows.filter((r) => r[0] === 't' && HEADCODE.test(r[4] || '') && !tagged.has(r[4]))
      .map((r) => ({ r, rare: rareWorking(r[4]), late: typeof r[3] === 'number' ? r[3] : 0, board: onBoard.has(r[4]) }))
      .filter((t) => z >= HEADCODE_ALL_ZOOM || t.rare > 0 || t.late >= 15 || t.board)
      .sort((a, b) => (b.board - a.board) || (b.rare - a.rare) || (b.late - a.late));
    // Clear of the cards, of the scene's own tags ("London Cannon Street" sat
    // over two), and above the bottom bar (one sat in the credits under it).
    const cards = panels(), most = z >= HEADCODE_ALL_ZOOM ? 24 : 12, size = map.getSize();
    const bar = document.querySelector('.bottom');
    const floor = bar ? Math.min(size.y, rectOf(bar)[1]) : size.y;
    const taken = [...cards, ...tagRects];
    let shown = 0;
    for (const t of trains) {
      if (shown >= most) break;
      const p = map.latLngToContainerPoint([t.r[1], t.r[2]]);
      if (cards.some((b) => overlaps([p.x - 4, p.y - 4, p.x + 4, p.y + 4], b))) continue;   // its train is under a card: no tag beside it
      const late = t.late >= 5 ? `+${Math.round(t.late)}` : '';
      const width = 18 + 8.5 * (t.r[4].length + (late ? late.length + 1 : 0));
      const box = [p.x + 8, p.y - 12, p.x + 8 + width, p.y + 12];
      if (box[0] < 0 || box[1] < 0 || box[2] > size.x || box[3] > floor) continue;    // never cut off at the edge
      if (taken.some((b) => overlaps(box, b))) continue;
      taken.push(box);
      shown += 1;
      const tone = t.board ? '#129b55' : t.rare ? '#ca8a04' : trainColour(t.r[3]);
      const html = `<span class="headcode${t.rare > 1 || t.board ? ' rare' : ''}" style="--tone:${tone}">${esc(t.r[4])}${late ? `<small>${late}</small>` : ''}</span>`;
      L.marker([t.r[1], t.r[2]], { interactive: false, keyboard: false,
        icon: L.divIcon({ className: '', html, iconSize: [0, 0], iconAnchor: [-8, 12] }) }).addTo(headcodeLayer);
    }
  }

  // Aircraft are placed once per scene and then hold still: a live plane
  // gliding between reports can slide miles when a report is late, so the
  // screen shows where each one was, not a guess at where it is going.
  let planesPlaced = false;
  function place(key, lat, lon, icon, html) {
    const known = planes.get(key);
    if (known) {
      known.marker.setLatLng([lat, lon]);
      if (known.html !== html) { known.marker.setIcon(icon); known.html = html; }
    } else {
      const marker = L.marker([lat, lon], { icon, interactive: false, keyboard: false }).addTo(planeLayer);
      planes.set(key, { marker, html });
    }
  }

  // Zoomed in on a region, a tagged plane is drawn the way a radar screen
  // shows it: the aircraft, a line to where it will be in one minute, and a
  // data block on a leader line: callsign, then level, climbing or
  // descending, and ground speed.
  const ATC_ZOOM = 9, ATC_SIZE = 24;
  function level(alt) {
    if (!alt) return '';
    return alt >= 6000 ? `FL${String(Math.round(alt / 100)).padStart(3, '0')}` : `${Math.round(alt / 100) * 100}ft`;
  }
  // --- airline badges: a small badge in the airline's colours with its
  // two-letter code, by the callsign's first three letters (BAW117: BA). Our
  // own badge, not the airline's logo. [code, colour, ink]
  const AIRLINES = {
    BAW: ['BA', '#071b3d', '#fff'], SHT: ['BA', '#071b3d', '#fff'], CFE: ['BA', '#071b3d', '#fff'], EFW: ['BA', '#071b3d', '#fff'],
    EZY: ['U2', '#ff6600', '#fff'], EJU: ['EC', '#ff6600', '#fff'], EZS: ['DS', '#ff6600', '#fff'],
    RYR: ['FR', '#073590', '#f1c933'], RUK: ['RK', '#073590', '#f1c933'], EXS: ['LS', '#d71920', '#fff'],
    TOM: ['BY', '#70cbf4', '#12243a'], VIR: ['VS', '#7b1230', '#fff'], LOG: ['LM', '#203864', '#fff'],
    WUK: ['W9', '#c6007e', '#fff'], WZZ: ['W6', '#c6007e', '#fff'], AUR: ['GR', '#0b3d91', '#fff'],
    EIN: ['EI', '#006a4e', '#fff'], EAI: ['EI', '#006a4e', '#fff'], BEE: ['BE', '#6c1d5f', '#fff'],
    UAE: ['EK', '#c8102e', '#fff'], QTR: ['QR', '#5c0632', '#fff'], ETD: ['EY', '#bd8b13', '#fff'], GFA: ['GF', '#8a7135', '#fff'],
    SVA: ['SV', '#006c35', '#fff'], PIA: ['PK', '#006c35', '#fff'], AIC: ['AI', '#da251d', '#fff'], ELY: ['LY', '#003b7f', '#fff'],
    THY: ['TK', '#c70a0c', '#fff'], SXS: ['XQ', '#f7a800', '#fff'], RAM: ['AT', '#c8102e', '#fff'], MSR: ['MS', '#00265d', '#fff'],
    ETH: ['ET', '#0a7f3f', '#fff'], KQA: ['KQ', '#c8102e', '#fff'], SAA: ['SA', '#00467f', '#fff'],
    DLH: ['LH', '#05164d', '#ffad00'], EWG: ['EW', '#a6005b', '#fff'], AUA: ['OS', '#e30613', '#fff'], SWR: ['LX', '#e30613', '#fff'],
    BEL: ['SN', '#00235f', '#fff'], AFR: ['AF', '#002157', '#fff'], KLM: ['KL', '#00a1de', '#fff'], TRA: ['HV', '#00d66c', '#fff'],
    TVF: ['TO', '#00d66c', '#fff'], IBE: ['IB', '#d7192d', '#ffcc00'], VLG: ['VY', '#ffcc00', '#4c4c4c'], AEA: ['UX', '#003a70', '#fff'],
    TAP: ['TP', '#00a26a', '#fff'], ITY: ['AZ', '#0f2d69', '#fff'], LOT: ['LO', '#11397e', '#fff'], SAS: ['SK', '#000f6e', '#fff'],
    FIN: ['AY', '#0b1560', '#fff'], NOZ: ['DY', '#d81939', '#fff'], NSZ: ['D8', '#d81939', '#fff'], ICE: ['FI', '#00205b', '#fff'],
    AAL: ['AA', '#0078d2', '#fff'], UAL: ['UA', '#002244', '#fff'], DAL: ['DL', '#003366', '#fff'], ACA: ['AC', '#d22630', '#fff'],
    WJA: ['WS', '#0d9ca8', '#fff'], JBU: ['B6', '#003876', '#fff'],
    SIA: ['SQ', '#1d4886', '#f4b223'], CPA: ['CX', '#006564', '#fff'], QFA: ['QF', '#e0001b', '#fff'], JAL: ['JL', '#cc0000', '#fff'],
    ANA: ['NH', '#13448f', '#fff'], KAL: ['KE', '#00256c', '#fff'], CCA: ['CA', '#c8102e', '#fff'], CES: ['MU', '#1a2e6c', '#fff'],
    CSN: ['CZ', '#007ac2', '#fff'], MAS: ['MH', '#00205b', '#fff'], THA: ['TG', '#5c2d91', '#fff'],
    FDX: ['FX', '#4d148c', '#ff6600'], UPS: ['5X', '#351c15', '#ffb500'], DHK: ['D0', '#ffcc00', '#d40511'], BCS: ['QY', '#ffcc00', '#d40511'],
  };
  function airline(callsign) {
    const m = /^([A-Z]{3})\d/.exec(String(callsign || '').trim().toUpperCase());
    return m ? AIRLINES[m[1]] || null : null;
  }
  // The code is drawn by CSS (::before): the callsign's own text is unchanged.
  function badge(callsign) {
    const a = airline(callsign);
    return a ? `<i class="air-badge" data-code="${a[0]}" style="background:${a[1]};color:${a[2]}"></i>` : '';
  }
  // A card row that starts with a callsign ("BAW117  Airbus A350"): its badge.
  const rowBadge = (main) => badge(String(main || '').trim().split(/\s+/)[0]);

  function atcTarget(lat, lon, heading, flag, callsign, alt, speed, trend, taken, note) {
    const colour = planeColour(flag), turn = ((heading || 0) * Math.PI) / 180, c = ATC_SIZE / 2;
    // One minute ahead, in pixels at this zoom: never longer than a thumb.
    const metresPerPixel = (40075016.686 * Math.cos((lat * Math.PI) / 180)) / 2 ** (map.getZoom() + 8);
    const ahead = speed ? Math.min(100, Math.max(14, (speed * 1852) / 60 / metresPerPixel)) : 0;
    const vx = Math.sin(turn) * ahead, vy = -Math.cos(turn) * ahead;
    const arrow = trend > 0 ? '↑' : trend < 0 ? '↓' : '';
    const line2 = [level(alt) + arrow, speed ? `${speed}kt` : ''].filter(Boolean).join(' ');
    // The block sits away from the way it is flying, so line and text never
    // cross; if another block is there already, the next corner that is clear.
    const away = [Math.sin(turn) > 0.15 ? -1 : 1, Math.cos(turn) > 0.5 ? 1 : -1];
    const line3 = note ? `Lands in ${note}` : '';
    const w = Math.max(callsign.length + (airline(callsign) ? 3.6 : 0), line2.length, line3.length) * 8.6 + 16, h = note ? 58 : 40;
    const at = map.latLngToContainerPoint([lat, lon]);
    // Four corners close in, then the same four a row further out along a
    // longer leader line, for a plane in a crowd.
    const box = ([sx, sy, out = 0]) => {
      const x = sx > 0 ? at.x + 30 : at.x - 30 - w, y = sy > 0 ? at.y + 14 + out : at.y - 14 - h - out;
      return [x, y, x + w, y + h];
    };
    // A few pixels of air between blocks, and none off the edge of the screen.
    const GAP = 6;
    const overlap = (r) => taken.reduce((sum, t) => sum + Math.max(0, Math.min(r[2], t[2]) + GAP - Math.max(r[0], t[0]))
      * Math.max(0, Math.min(r[3], t[3]) + GAP - Math.max(r[1], t[1])), 0);
    const near = [away, [away[0], -away[1]], [-away[0], away[1]], [-away[0], -away[1]]];
    const options = [...near, ...near.map(([a, b]) => [a, b, h + GAP])];
    const [side, lift, out = 0] = options.find((o) => !overlap(box(o))) || options.map((o) => [overlap(box(o)), o]).sort((a, b) => a[0] - b[0])[0][1];
    taken.push(box([side, lift, out]));
    const bx = side * 30, by = lift * (26 + out);
    const where = `${side > 0 ? 'left' : 'right'}:${c + 30}px;${lift > 0 ? 'top' : 'bottom'}:${c + 26 - 12 + out}px`;
    return `<svg class="atc-lines" width="${ATC_SIZE}" height="${ATC_SIZE}" viewBox="0 0 ${ATC_SIZE} ${ATC_SIZE}">`
      + (ahead ? `<line x1="${c}" y1="${c}" x2="${(c + vx).toFixed(1)}" y2="${(c + vy).toFixed(1)}" stroke="${colour}" stroke-width="2.5" stroke-linecap="round"/>` : '')
      + `<line x1="${c + side * 9}" y1="${c + lift * 7}" x2="${c + bx}" y2="${c + by}" stroke="currentColor" stroke-width="1.2"/></svg>`
      + `<div class="plane" style="width:${ATC_SIZE}px;height:${ATC_SIZE}px;transform:rotate(${heading || 0}deg)">${PLANE(colour)}</div>`
      + `<div class="atc-block${note ? ' landing' : ''}" style="${where};--tone:${colour}"><b>${badge(callsign)}${esc(callsign)}</b>`
      + `${line2 ? `<span>${esc(line2)}</span>` : ''}${note ? `<em>${esc(line3)}</em>` : ''}</div>`;
  }

  // Where the cards sit over the map, in map pixels (the stage may be scaled
  // to the screen): a data block placed under one could not be read.
  // Where an element sits on the map, in map pixels (the stage may be scaled to the window).
  function rectOf(el) {
    const box = map.getContainer().getBoundingClientRect(), scale = box.width / (map.getSize().x || 1);
    const r = el.getBoundingClientRect();
    return [(r.left - box.left) / scale, (r.top - box.top) / scale, (r.right - box.left) / scale, (r.bottom - box.top) / scale];
  }
  const overlaps = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
  function panels() {
    const box = map.getContainer().getBoundingClientRect(), scale = box.width / (map.getSize().x || 1);
    return [...document.querySelectorAll('#scene, .widgets, .topbar, .bottom, .locator:not([hidden])')].map((el) => {
      const r = el.getBoundingClientRect();
      // The card slides in from the right (.out is 680 px over), or for Shorts
      // up from below (1000 px): count it where it lands.
      const out = el.id === 'scene' && el.classList.contains('out');
      const dx = out && !SHORTS ? 680 : 0, dy = out && SHORTS ? 1000 : 0;
      return [(r.left - box.left) / scale - dx, (r.top - box.top) / scale - dy, (r.right - box.left) / scale - dx, (r.bottom - box.top) / scale - dy];
    }).filter((r) => r[2] > r[0] && r[3] > r[1]);
  }

  // On the ground: taxiing, or rolling out after landing. No data block (a
  // queue of them piles up on the runway), and no "Lands in" once down.
  const grounded = (alt, speed) => (typeof speed === 'number' && speed < 50)
    || (alt === 0 && (typeof speed !== 'number' || speed < 100));
  let lastPlanes = null;
  // An unidentified aircraft (flag "u"): the feed knows only that it is
  // military. Its place is a guess, so it is a "?", never a plane, and the
  // key says so while one is on the map.
  function unknownKey() {
    const on = keyed.includes('a') && (lastPlanes || []).some((r) => r[0] === 'a' && r[4] === 'u' && map.getBounds().contains([r[1], r[2]]));
    const shown = document.querySelector('#legend .unknown-key');
    if (on && !shown) $('legend').insertAdjacentHTML('beforeend', '<span class="unknown-key"><i>?</i>Unidentified</span>');
    else if (!on && shown) shown.remove();
  }
  function drawUnknown(row, small, taken, seen) {
    const [, lat, lon] = row, key = `?${lat.toFixed(2)},${lon.toFixed(2)}`, size = small ? 26 : 36;
    seen.add(key);
    // What it is, beside it, where there is room: the other side of it, or nothing.
    let tag = '';
    if (!small) {
      const p = map.latLngToContainerPoint([lat, lon]), w = 178, h = 42, gap = size / 2 + 8;
      const side = [1, -1].find((s) => { const x = s > 0 ? p.x + gap : p.x - gap - w, box = [x, p.y - h / 2, x + w, p.y + h / 2]; return !taken.some((t) => overlaps(box, t)) && taken.push(box); });
      if (side) tag = `<span class="unknown-tag${side < 0 ? ' left' : ''}"><b>Unidentified</b><small>Military. Place is a guess</small></span>`;
      taken.push([p.x - size / 2, p.y - size / 2, p.x + size / 2, p.y + size / 2]);
    }
    const html = `<div class="unknown" style="width:${size}px;height:${size}px;font-size:${Math.round(size * 0.68)}px">?</div>${tag}`;
    place(key, lat, lon, L.divIcon({ className: '', html, iconSize: [size, size], iconAnchor: [size / 2, size / 2] }), html);
  }
  function drawPlanes(rows) {
    lastPlanes = rows;
    const seen = new Set();
    const count = rows.filter((r) => r[0] === 'a').length;
    const labels = map.getZoom() >= 9 && layers === 'a' && count <= 45;   // more than that is clutter
    const small = map.getZoom() < 8;     // the whole country: small planes, no labels
    // The cards on screen, the runway's tag and the screen's edges, then each
    // block placed, so the next one goes where it is clear.
    const size = map.getSize(), far = 1e5;
    const taken = [...panels(), ...tagRects, [-far, -far, 0, far], [size.x, -far, far, far], [-far, -far, far, 0], [-far, size.y, far, far]];
    // "BAW117 · 2 min" on an arrivals scene: that plane's block says when it lands.
    const notes = new Map((scene && scene.marks || []).filter((m) => m.tone === 'air' && m.label)
      .map((m) => { const [who, ...rest] = m.label.split(' · '); return [who, rest.join(' · ')]; }));
    // A scene about one plane: that one stands out, the rest stay back (smaller, fainter, untagged).
    const focus = followed(scene);
    for (const row of rows) if (row[0] === 'a' && row[4] === 'u') drawUnknown(row, small, taken, seen);
    unknownKey();
    for (const row of rows) {
      if (row[0] !== 'a' || row[4] === 'u') continue;
      const [, lat, lon, heading, flag, callsign, alt, speed, trend] = row;
      const key = callsign || `${lat.toFixed(2)},${lon.toFixed(2)}`;
      seen.add(key);
      const down = grounded(alt, speed);
      const note = down || landed.has(callsign) ? '' : notes.get(callsign);
      const other = Boolean(focus) && String(callsign || '').trim() !== focus;
      const tagged = callsign && !small && !down && (other ? Boolean(note) : Boolean(focus) || labels || flag || Boolean(note));
      if (tagged && map.getZoom() >= ATC_ZOOM) {
        const html = atcTarget(lat, lon, heading, flag, callsign, alt, speed, trend, taken, note);
        const icon = L.divIcon({ className: '', html, iconSize: [ATC_SIZE, ATC_SIZE], iconAnchor: [ATC_SIZE / 2, ATC_SIZE / 2] });
        place(key, lat, lon, icon, html);
        continue;
      }
      const label = tagged ? `<span class="plane-label">${esc(callsign)}${alt ? `<small>${Math.round(alt / 100) * 100 >= 1000 ? `${Math.round(alt / 100) / 10}k ft` : `${alt} ft`}</small>` : ''}</span>` : '';
      const size = small ? (flag ? 18 : map.getZoom() < 7 ? 11 : 14) : down ? 18 : other && !flag ? 22 : 30;
      const html = `<div class="plane${other && !flag ? ' dim' : ''}" style="width:${size}px;height:${size}px;transform:rotate(${heading || 0}deg)">${PLANE(planeColour(flag))}</div>${label}`;
      place(key, lat, lon, L.divIcon({ className: '', html, iconSize: [size, size], iconAnchor: [size / 2, size / 2] }), html);
    }
    for (const [key, p] of planes) if (!seen.has(key)) { planeLayer.removeLayer(p.marker); planes.delete(key); }
    // The ring stays on the aircraft the scene is about. By its callsign when
    // the card has one: "the flagged plane nearest the ring" jumped to another
    // A380 once the first had landed. Otherwise the flagged one nearest where it was.
    if (ring && scene) {
      const call = followed(scene);
      if (call) {
        const me = rows.find((r) => r[0] === 'a' && String(r[5] || '').trim() === call);
        if (me) ring.setLatLng([me[1], me[2]]);
        ringOn(Boolean(me));
        if (me) liveStats(me);
        // Flying out of the clear map (or framed where it was a minute ago): bring it back into view.
        if (me && !switching && !clearBounds().contains([me[1], me[2]])) {
          const z = map.getZoom();
          map.panTo(map.unproject(map.project([me[1], me[2]], z).add(CLEAR_SHIFT), z), { duration: 2 });
        }
      } else {
        const near = rows.filter((r) => r[0] === 'a' && r[4] && r[4] !== 'u').sort((a, b) => dist(a, ring.getLatLng()) - dist(b, ring.getLatLng()))[0];
        if (near && dist(near, ring.getLatLng()) < 0.6) ring.setLatLng([near[1], near[2]]);
      }
    }
  }
  const dist = (row, ll) => Math.hypot(row[1] - ll.lat, (row[2] - ll.lng) * 0.6);
  let ring = null;
  // The planes a scene is about: the one it follows, or the ones queueing to land.
  function storyPlanes() {
    const calls = new Set((scene && scene.marks || []).filter((m) => m.tone === 'air' && m.label).map((m) => m.label.split(' · ')[0].trim()));
    const one = followed(scene);
    if (one) calls.add(one);
    return calls;
  }
  // The plane a scene is about, by the callsign on its card.
  const followed = (s) => (s && s.kind === 'planes' && String(((s.stats || []).find((st) => st.label === 'callsign') || {}).value || '').trim()) || '';
  function ringOn(on) {
    const el = ring && ring.getElement();
    if (el) el.style.opacity = on ? '' : '0';       // gone from the feed (landed, or out of range): no ring on nothing
  }
  // The card's height and speed follow the plane: "Landed" once it is down.
  function liveStats(row) {
    const [, , , , , , alt, speed] = row;
    const height = document.querySelector('#stats b[data-live="altitude"]');
    const pace = document.querySelector('#stats b[data-live="speed"]');
    const down = grounded(alt, speed);
    if (height && (down || typeof alt === 'number')) {
      const text = down ? (height.dataset.up === '1' ? 'Landed' : 'On the ground') : `${(Math.round(alt / 100) * 100).toLocaleString('en-GB')} ft`;
      if (height.textContent !== text) { height.textContent = text; height.classList.toggle('long', text.length > 8); }
    }
    if (pace && typeof speed === 'number') {
      const text = `${Math.round(speed)} kt`;
      if (pace.textContent !== text) pace.textContent = text;
    }
  }

  // A train scene's numbers count the trains the viewer can actually see:
  // the clear map between the widgets and the card, not a circle round the city.
  // The open map the viewer sees, as [left, top, right, bottom] of the stage:
  // between the widgets and the card, or for Shorts between the top bar and the card.
  const CLEAR_BOX = VLIVE ? [40 / W, 300 / H, 1040 / W, 780 / H] : SHORTS ? [40 / W, 240 / H, 1040 / W, 900 / H] : [468 / W, 116 / H, 1272 / W, 964 / H];
  function clearBounds() {
    const size = map.getSize(), [l, t, r, b] = CLEAR_BOX;
    return L.latLngBounds(map.containerPointToLatLng([size.x * l, size.y * t]), map.containerPointToLatLng([size.x * r, size.y * b]));
  }
  function onScreen(rows) {
    if (!scene || scene.kind !== 'trains') return;
    const clear = clearBounds();
    const seen = rows.filter((r) => r[0] === 't' && clear.contains([r[1], r[2]]));
    const known = seen.filter((r) => typeof r[3] === 'number');
    const late = known.filter((r) => r[3] >= 5).length;
    const pct = known.length ? Math.round(100 * (known.length - late) / known.length) : null;
    const stats = [
      { value: seen.length.toLocaleString('en-GB'), label: 'trains on screen' },
      { value: pct === null ? '–' : `${pct}%`, label: 'on time', tone: pct === null ? '' : pct >= 85 ? 'good' : pct >= 70 ? 'late' : 'bad' },
      { value: late.toLocaleString('en-GB'), label: '5+ min late', tone: late ? 'late' : 'good' },
    ];
    $('stats').innerHTML = stats.map((st) => `<div class="stat"><b class="${esc(st.tone || '')}${String(st.value).length > 8 ? ' long' : ''}">${esc(st.value)}</b><span>${esc(st.label)}</span></div>`).join('');
  }

  // A place with almost nothing moving (late at night, a quiet town) eases
  // out once to a wider view, so the screen always has life on it.
  const WIDEN = new Set(['trains', 'buses', 'fact']);
  let widenedFor = null;
  function widenIfEmpty(rows) {
    if (!scene || widenedFor === scene.key || !WIDEN.has(scene.kind) || switching || map.getZoom() <= 7.6) return;
    if (scene.kind === 'fact' && ((scene.marks || []).length || (scene.lines || []).length)) return;    // the ringed place is the picture, busy or not
    widenedFor = scene.key;
    const clear = clearBounds();
    if (rows.filter((r) => clear.contains([r[1], r[2]])).length >= 12) return;
    map.once('moveend', () => { planesPlaced = false; loadPositions(); });
    map.flyTo(map.getCenter(), Math.max(7.5, map.getZoom() - 1.6), { duration: 2.5, easeLinearity: 0.2 });
  }

  // A value that does not fit its box ("11h 35m" beside two other numbers)
  // steps down in size until it does, never cut to "11h 3...".
  function fitStats() {
    for (const b of document.querySelectorAll('#stats .stat b:not(.long)')) {
      b.style.fontSize = '';
      if (!b.clientWidth) continue;
      for (let size = 34; b.scrollWidth > b.clientWidth && size >= 20; size -= 2) b.style.fontSize = `${size}px`;
    }
  }
  new MutationObserver(fitStats).observe($('stats'), { childList: true });

  let retry = null;
  async function fetchRows(b, kinds, landing = '') {
    const q = new URLSearchParams({
      w: Math.max(-11.9, b.getWest()).toFixed(2), s: Math.max(48.1, b.getSouth()).toFixed(2),
      e: Math.min(5.9, b.getEast()).toFixed(2), n: Math.min(61.9, b.getNorth()).toFixed(2), kinds,
    });
    if (kinds.includes('t') || kinds.includes('a')) q.set('trails', '1');     // the server leaves them out of a wide view
    if (landing) q.set('landing', landing);                                    // with that airport's queue as it is now
    const r = await fetch(`/api/tv/positions?${q}`, { cache: 'no-store' });
    if (!r.ok) throw new Error(String(r.status));
    const got = await r.json(), rows = got.rows || [];
    if (got.story) rows.story = got.story;
    return rows;
  }
  const landingAt = (s) => (s && s.kind === 'landings' ? s.place || '' : '');
  function applyRows(rows) {
    if (!switching && queueNow(scene, rows)) fillCard(scene);   // (a reading sent mid-flight is of the last story's map)
    drawDots(rows);
    drawHeadcodes(rows);
    // A landing queue moves on every reading: the planes come in and touch
    // down. So does a single plane's scene: held still, its card said 13,400 ft
    // while the plane itself was rolling out on the runway.
    const live = scene && (scene.kind === 'landings' || scene.kind === 'planes');
    // Touchdowns first: a plane down on this reading loses its "Lands in" now, not a reading later.
    const down = touchdowns(rows);
    if (!planesPlaced || live) { drawPlanes(rows); planesPlaced = true; trailPlanes = rows.filter((r) => r[0] === 'a'); }
    trailTrains = rows.filter((r) => r[0] === 't');
    drawTrails();
    for (const callsign of down) showTouchdown(callsign, scene);
    profileRows(rows);
    journeyRows(rows);
    onScreen(rows);
    widenIfEmpty(rows);
  }
  // Only the latest request draws: one sent mid-flight and answered after
  // landing would place the planes for half-way there.
  let posSeq = 0;
  async function loadPositions() {
    if (layers === 'x') {          // a road scene: the speed colours alone
      dotLayer.clearLayers(); planeLayer.clearLayers(); headcodeLayer.clearLayers(); planes = new Map();
      return;
    }
    const seq = ++posSeq;
    try {
      const asked = map.getBounds().pad(0.1);
      const rows = await fetchRows(asked, layers, landingAt(scene));
      keep(rows, asked, layers);
      offline(false);
      if (seq === posSeq) applyRows(rows);
    } catch (_) {
      // A refused or lost request would leave the map bare until the next
      // round: draw what was last seen here and try again soon instead.
      if (seq !== posSeq) return;
      if (++failures >= 2) offline(true);
      const old = kept();
      if (old.length) { drawDots(old); if (!planesPlaced) { drawPlanes(old); planesPlaced = true; } }
      clearTimeout(retry);
      retry = setTimeout(loadPositions, failures > 5 ? 10000 : 2000);
    }
  }

  // While the server is away (a restart takes a few minutes) the screen keeps
  // the last dots it saw, a few minutes old, rather than a bare map under a
  // card about trains, and says it is reconnecting.
  // Each answer replaces what was kept for that area and those kinds, so a
  // moving train is kept once, where it was last seen.
  let stash = [];                  // [row, when]
  let failures = 0;
  function keep(rows, area, kinds) {
    const now = Date.now();
    stash = stash.filter(([r, when]) => now - when < 15 * 60000 && !(kinds.includes(r[0]) && area.contains([r[1], r[2]])))
      .concat(rows.map((r) => [r, now]));
    if (stash.length > 40000) stash = stash.slice(-40000);
  }
  function kept() {
    const b = map.getBounds().pad(0.1);
    return stash.map(([r]) => r).filter((r) => layers.includes(r[0]) && b.contains([r[1], r[2]]));
  }
  function offline(on) {
    if (!on) failures = 0;
    const el = $('offline');
    if (el) el.hidden = !on;
  }
  setInterval(() => { if (!switching) loadPositions(); }, POSITIONS_SECONDS * 1000);


  // --- light trails: a fading streak behind every train and plane, from the
  // server's last few minutes of where each has been (trails=1), so the map
  // reads as the country flowing, not dots ticking along. Its own canvas,
  // under the dots and over the railway lines.
  map.createPane('trails').style.zIndex = 380;
  map.getPane('trails').style.pointerEvents = 'none';
  const trailCanvas = L.DomUtil.create('canvas', 'trail-canvas', map.getPane('trails'));
  const TRAIL_ZOOM = 8.5;                       // further out, a trail is a pixel or two: none
  // How long a streak may be, on screen: a short tail says which way it is going (longer ones were a tangle).
  const TRAIL_PX = { train: 90, plane: 130 };
  let trailTrains = [], trailPlanes = [];
  const trailOf = (row) => { const t = row[row[0] === 't' ? 5 : 9]; return Array.isArray(t) ? t : null; };
  // The trail as screen points, head last, cut to a length that reads as a streak, not a scribble.
  function trailPoints(row, most) {
    const flat = trailOf(row);
    if (!flat || flat.length < 2) return [];
    const pts = [];
    for (let i = 0; i + 1 < flat.length; i += 2) pts.push(map.latLngToContainerPoint([flat[i], flat[i + 1]]));
    pts.push(map.latLngToContainerPoint([row[1], row[2]]));
    let length = 0, from = pts.length - 1;
    while (from > 0) {
      const step = pts[from].distanceTo(pts[from - 1]);
      if (step > most) break;                      // a jump across the map (a reset, a namesake): no trail through it
      if (length + step > most) { const k = (most - length) / step; pts[from - 1] = pts[from].add(pts[from - 1].subtract(pts[from]).multiplyBy(k)); from -= 1; break; }
      length += step;
      from -= 1;
    }
    return pts.slice(from);
  }
  function drawTrails() {
    const size = map.getSize(), ratio = Math.min(2, window.devicePixelRatio || 1);
    L.DomUtil.setPosition(trailCanvas, map.containerPointToLayerPoint([0, 0]));
    if (trailCanvas.width !== size.x * ratio || trailCanvas.height !== size.y * ratio) {
      trailCanvas.width = size.x * ratio; trailCanvas.height = size.y * ratio;
      trailCanvas.style.width = `${size.x}px`; trailCanvas.style.height = `${size.y}px`;
    }
    const g = trailCanvas.getContext('2d');
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, size.x, size.y);
    if (map.getZoom() < TRAIL_ZOOM) return 0;
    g.lineCap = 'round';
    g.globalCompositeOperation = night ? 'lighter' : 'source-over';
    const z = map.getZoom(), wide = z >= 10 ? 1.4 : 1;
    let drawn = 0;
    const rgba = (hex, a) => `rgba(${parseInt(hex.slice(1, 3), 16)},${parseInt(hex.slice(3, 5), 16)},${parseInt(hex.slice(5, 7), 16)},${a})`;
    // One stroke per trail, fading from nothing at the tail to bright at the head.
    const streak = (pts, colour, width) => {
      const tail = pts[0], head = pts[pts.length - 1];
      if (pts.length < 2 || tail.distanceTo(head) < 4) return;      // standing still: no streak
      drawn += 1;
      const path = () => { g.beginPath(); g.moveTo(tail.x, tail.y); for (let i = 1; i < pts.length; i += 1) g.lineTo(pts[i].x, pts[i].y); };
      for (const [w, a] of [[width * 2.6, 0.12], [width, 0.85]]) {
        const fade = g.createLinearGradient(tail.x, tail.y, head.x, head.y);
        fade.addColorStop(0, rgba(colour, 0)); fade.addColorStop(0.6, rgba(colour, a * 0.45)); fade.addColorStop(1, rgba(colour, a));
        g.strokeStyle = fade; g.lineWidth = w; g.lineJoin = 'round';
        path(); g.stroke();
      }
    };
    if (layers.includes('t')) for (const row of trailTrains) streak(trailPoints(row, TRAIL_PX.train * wide), trainColour(row[3]), 2.6 * wide);
    // A plane on the ground leaves none: a queue rolling out drew one bright bar down the runway.
    // Only the planes the scene is about leave a trail: one behind every plane was a screen of blue streaks.
    const story = storyPlanes();
    if (layers.includes('a')) {
      for (const row of trailPlanes) {
        if (!grounded(row[6], row[7]) && story.has(String(row[5] || '').trim())) streak(trailPoints(row, TRAIL_PX.plane * wide), planeColour(row[4]), 2.6 * wide);
      }
    }
    g.globalAlpha = 1;
    g.globalCompositeOperation = 'source-over';
    return drawn;
  }
  map.on('moveend zoomend resize', () => { drawTrails(); drawSun(); });

  // --- touchdown: on a landings scene, the moment a queued plane reaches the
  // runway the screen says so, with a flash on the runway. From the live
  // data (on the ground, or gone from the feed just short of the runway),
  // never from the countdown's guess.
  let approaching = new Map(), landed = new Set();
  const TOUCHDOWN_KM = 6, ON_RUNWAY_KM = 2;
  const kmTo = (lat, lon, s) => Math.hypot(lat - s.lat, (lon - s.lon) * Math.cos((s.lat * Math.PI) / 180)) * 111.2;
  function runwayOf(s) {
    const line = (s.lines || []).find((l) => l.tone === 'air' && (l.points || []).length);
    return line ? { lat: line.points[0][0], lon: line.points[0][1], label: line.label || '' } : { lat: s.lat, lon: s.lon, label: '' };
  }
  function touchdowns(rows, s = scene) {
    if (!s || s.kind !== 'landings') return [];
    const queued = new Set((s.marks || []).filter((m) => m.tone === 'air' && m.label).map((m) => m.label.split(' · ')[0].trim()));
    const runway = runwayOf(s), now = [];
    const seen = new Map(rows.filter((r) => r[0] === 'a' && queued.has(String(r[5] || '').trim())).map((r) => [String(r[5]).trim(), r]));
    for (const callsign of queued) {
      if (landed.has(callsign)) continue;
      const was = approaching.get(callsign);
      let r = seen.get(callsign);
      // A plane on the runway often reports no height at all. One without a
      // height further out keeps its last: gone next time, it still counts as low.
      const noHeight = r && (r[6] === null || r[6] === undefined);
      const down = r && ((kmTo(r[1], r[2], runway) <= TOUCHDOWN_KM && ((!noHeight && r[6] <= 200) || (r[7] && r[7] < 90)))
        || (noHeight && kmTo(r[1], r[2], runway) <= ON_RUNWAY_KM));
      if (noHeight && was) { r = [...r]; r[6] = was[6]; }
      // Planes on the ground drop out of the feed: one last seen low and close, now gone, has landed.
      const gone = !r && was && was[6] !== null && was[6] <= 1500 && kmTo(was[1], was[2], runway) <= 12;
      if (down || gone) { landed.add(callsign); now.push(callsign); }
      if (r) approaching.set(callsign, r);
    }
    return now;
  }
  // A story is up to two minutes old when it comes on, and planes move on: one
  // may have landed meanwhile. It is in no reading, so it was drawn where the
  // story had it, miles out, and marked "Landing" ahead of the planes really
  // next (Heathrow: DAL1 "landing" five miles out behind AFR38SJ, still in the
  // air). So each reading brings the story itself up to date: due by now and
  // in no reading, it is down, and leaves the slope, the list and the count;
  // the others' times come from where they are. True when the card must be redrawn.
  const DUE_SECONDS = 90, FINAL_KT = 145, THRESHOLD_KM = 1.5, HIGH_FT = 4000, DESCENT_FPM = 1200;
  const whoIs = (r) => String(r.main || '').trim().split(/\s+/)[0];
  function landsAt(km, kt) {               // the last ten kilometres are flown at landing speed
    const left = Math.max(0, km - THRESHOLD_KM), last = Math.min(left, 10);
    return Math.round(Date.now() / 1000 + ((last / Math.min(kt, FINAL_KT) + (left - last) / kt) / 1.852) * 3600);
  }
  // The queue as the server has it now, sent with each reading: planes that
  // joined since the story was made come in, and the side view has those now
  // on final. (Its chart was empty once those it came with were down, with a
  // plane five miles out on the map.) One seen to land here stays off.
  const queueOf = (s) => [(s.list || []).map(whoIs).sort(), ((s.profile && s.profile.planes) || []).map((p) => p.name).sort(),
    ((s.stats || []).find((st) => st.label === 'on the way in') || {}).value].join('|');
  function joinQueue(s, story) {
    if (!story || story.key !== s.key) return false;
    const was = queueOf(s), up = (name) => !landed.has(name), all = story.list || [];
    const fresh = JSON.parse(JSON.stringify(story));                       // two readings may share a copy
    // A countdown under way runs on: moved only when it is well out, as below.
    const before = new Map((s.list || []).map((row) => [whoIs(row), row.at])), final = new Map(((s.profile && s.profile.planes) || []).map((p) => [p.name, p.at]));
    for (const p of (fresh.profile && fresh.profile.planes) || []) if (final.has(p.name)) p.at = final.get(p.name);
    for (const row of fresh.list) {
      const at = final.has(whoIs(row)) ? final.get(whoIs(row)) : before.get(whoIs(row));
      if (typeof at === 'number' && (final.has(whoIs(row)) || Math.abs(at - row.at) <= 20)) row.at = at;
    }
    s.list = fresh.list.filter((row) => up(whoIs(row)));
    s.marks = fresh.marks.filter((m) => up(marked(m)));
    const off = all.length - s.list.length, less = (n) => String(Math.max(0, n - off));
    s.stats = fresh.stats.map((st) => (st.label === 'on the way in' && /^\d+$/.test(st.value) ? { ...st, value: less(st.value) } : st));
    s.why = fresh.why.replace(/^\d+(?= aircraft)/, less);
    const planes = ((fresh.profile && fresh.profile.planes) || []).filter((p) => up(p.name));
    s.profile = planes.length ? { ...fresh.profile, planes } : undefined;
    s.chart = planes.length ? 'approach' : undefined;
    if (!(s.lines || []).length) s.lines = fresh.lines;
    return queueOf(s) !== was;
  }
  // Planes joined or left while the card is up: its words and rows change in
  // place, and the side view is left alone, so the planes on it glide on.
  function moveUp(s) {
    $('why').textContent = s.why;
    for (const el of $('stats').querySelectorAll('.stat')) {
      const st = (s.stats || []).find((x) => x.label === el.querySelector('span').textContent), b = el.querySelector('b');
      if (st && typeof st.at === 'number') b.dataset.at = st.at;
      else if (st) b.textContent = st.value;
    }
    $('list').innerHTML = listRows(s.list);
    $('list-title').textContent = s.list.length ? s.list_title || '' : '';
    countdowns(Date.now() / 1000);
    fitCard();
  }
  const marked = (m) => (m.tone === 'air' ? String(m.label || '').split(' · ')[0].trim() : '');
  function queueNow(s, rows) {
    if (!s || s.kind !== 'landings' || !s.marks) return false;
    const chart = s.chart, joined = joinQueue(s, rows && rows.story);
    const live = new Map((rows || []).filter((r) => r[0] === 'a').map((r) => [String(r[5] || '').trim(), r]));
    if (!live.size) return false;                            // no planes at all: a gap in the feed, not a landing
    const flying = (s.profile && s.profile.planes) || [], list = s.list || [], due = new Map(), past = new Set();
    for (const p of flying) {
      const r = live.get(p.name), km = r && alongKm(r[1], r[2], s);
      for (const row of r ? list : []) {
        if (whoIs(row) === p.name && /^\d+ km out$/.test(row.sub || '')) row.sub = `${Math.max(1, Math.round(km))} km out`;
      }
      if (r && r[7] >= 90 && km > 0) {
        const at = landsAt(km, r[7]);
        if (Math.abs(at - p.at) > 20) {                      // less than that is only the speed's wobble
          p.at = at;
          for (const row of list) if (whoIs(row) === p.name) row.at = at;
        }
      }
      // Lined up to land, and now out the far side without climbing: carried on
      // from an old reading, it has landed.
      if (r && km < -1 && !(r[8] > 0)) past.add(p.name);
      due.set(p.name, p.at);
    }
    // One still high must come down first: at 9,000 ft it is not "Landing".
    for (const row of list) {
      const r = live.get(whoIs(row));
      if (typeof row.at !== 'number') continue;
      if (r && r[6] > HIGH_FT) row.at = Math.max(row.at, Math.round(Date.now() / 1000 + (r[6] / DESCENT_FPM) * 60));
      due.set(whoIs(row), row.at);
    }
    for (const p of flying) p.at = due.get(p.name);
    const now = Date.now() / 1000;
    const down = new Set([...due].filter(([name, at]) => !landed.has(name) && (past.has(name) || (!live.has(name) && !approaching.has(name) && at - now <= DUE_SECONDS))).map(([name]) => name));
    if (down.size) {                                         // with those that landed while the story was on: the card is drawn afresh
      const off = (name) => down.has(name) || landed.has(name);
      s.list = list.filter((row) => !off(whoIs(row)));
      const fewer = Math.max(down.size, list.length - s.list.length);
      s.marks = s.marks.filter((m) => !off(marked(m)));
      if (s.profile) s.profile.planes = flying.filter((p) => !off(p.name));
      for (const st of s.stats || []) if (st.label === 'on the way in' && /^\d+$/.test(st.value)) st.value = String(Math.max(0, st.value - fewer));
      s.why = String(s.why || '').replace(/^\d+(?= aircraft)/, (n) => String(Math.max(0, n - fewer)));
    }
    for (const m of s.marks) if (due.has(marked(m))) m.label = `${marked(m)} · ${Math.max(1, Math.round((due.get(marked(m)) - now) / 60))} min`;   // "Lands in" on the map
    if (s.list && (joined || cardScene !== s)) s.list.sort((a, b) => (a.at || 0) - (b.at || 0));
    const next = (s.list || []).filter((row) => typeof row.at === 'number' && !landed.has(whoIs(row))).reduce((a, row) => Math.min(a, row.at), Infinity);
    for (const st of s.stats || []) if (st.label === 'next touchdown' && next < Infinity) st.at = next;
    if (cardScene === s && !down.size && !joined) {          // the same planes: only their times on the card change
      for (const el of $('list').querySelectorAll('.row')) {
        const row = s.list.find((r) => whoIs(r) === whoIs({ main: el.querySelector('.main').textContent })), b = el.querySelector('b[data-at]');
        if (row && b) b.dataset.at = row.at;
        if (row && / km out$/.test(row.sub || '')) el.querySelector('small').textContent = row.sub;
      }
      for (const st of $('stats').querySelectorAll('.stat')) if (st.querySelector('span').textContent === 'next touchdown' && next < Infinity) st.querySelector('b').dataset.at = next;
    }
    if (cardScene !== s) return false;
    if (down.size || s.chart !== chart) return true;         // the side view comes, goes or is drawn afresh
    if (joined) moveUp(s);
    return false;
  }
  // A plane that is down leaves "Next to land" and the queue moves up: the
  // next one's row comes in, and the next touchdown counts down to it. (With
  // the side view on the card there may be room for one row only: that one
  // must not be a plane already on the ground.)
  function markLanded(callsign, s = scene) {
    const who = (r) => String(r.main || '').trim().split(/\s+/)[0];
    if (s && s.kind === 'landings' && (s.list || []).some((r) => who(r) === callsign)) {
      const queue = s.list.filter((r) => !landed.has(who(r)) && who(r) !== callsign);
      $('list').innerHTML = listRows(queue);
      $('list-title').textContent = queue.length ? s.list_title || '' : '';
      const next = queue.find((r) => typeof r.at === 'number');
      for (const b of $('stats').querySelectorAll('.stat')) {
        const label = b.querySelector('span').textContent, value = b.querySelector('b');
        if (label === 'next touchdown' && next) value.dataset.at = next.at;
        if (label === 'on the way in' && /^\d+$/.test(value.textContent)) {
          value.textContent = String(Math.max(0, Number(value.textContent) - 1));
          // The title says the same number as the tile under it ("12 aircraft lining up" over "11 on the way in").
          $('why').textContent = $('why').textContent.replace(/^\d+(?= aircraft)/, value.textContent);
        }
      }
      countdowns(Date.now() / 1000);
      fitCard();
      return;
    }
    document.querySelectorAll('#list .row').forEach((row) => {
      const main = row.querySelector('.main');
      if (!main || !main.textContent.trim().startsWith(callsign)) return;
      row.classList.add('landed');
      const b = row.querySelector('b');
      if (b) { b.removeAttribute('data-at'); b.className = 'landed'; b.textContent = 'Landed'; }
    });
  }
  let touchdownTimer = null;
  // Which runway it came down on. "09L and 09R": facing the way they land, L
  // is the left one, so north of the airport's middle landing east, south landing west.
  function runwayName(label, lat, s) {
    const m = /runway\s+(\d{2}[LRC]?)(?:\s+and\s+(\d{2}[LRC]?))?/i.exec(label || '');
    if (!m) return '';
    if (!m[2] || typeof lat !== 'number') return m[2] ? `${m[1]}/${m[2]}` : m[1];
    const eastward = Number(m[1].slice(0, 2)) * 10 < 180;
    const left = (lat > s.lat) === eastward;
    return [m[1], m[2]].find((r) => r.endsWith(left ? 'L' : 'R')) || m[1];
  }
  function showTouchdown(callsign, s) {
    const last = approaching.get(callsign);
    markLanded(callsign, s);
    const runway = runwayOf(s);
    const item = (s.list || []).find((x) => String(x.main || '').trim().startsWith(callsign)) || {};
    const type = String(item.main || '').slice(callsign.length).trim();
    const from = String(item.sub || '').replace(/^From\s+/i, '');
    const box = $('touchdown');
    const name = runwayName(runway.label, last && last[1], s);
    box.querySelector('b').textContent = `Touchdown at ${s.place || 'the runway'}${name ? ` · Runway ${name}` : ''}`;
    box.querySelector('span').innerHTML = badge(callsign) + esc([callsign, type, from ? `from ${from}` : ''].filter(Boolean).join(' · '));
    box.querySelector('small').textContent = landed.size > 1 ? `${landed.size} landed while we've been watching` : 'Live from the landing queue';
    if (VLIVE) box.style.top = `${belowPanels(400)}px`;
    box.hidden = false;
    requestAnimationFrame(() => box.classList.add('show'));
    L.marker([runway.lat, runway.lon], { interactive: false, keyboard: false, zIndexOffset: 800,
      icon: L.divIcon({ className: '', html: '<div class="touchdown-flash"><i></i></div>', iconSize: [160, 160], iconAnchor: [80, 80] }) }).addTo(markLayer);
    if (SOUND) tones([[660, 0], [990, 0.12], [1320, 0.24]]);
    clearTimeout(touchdownTimer);
    touchdownTimer = setTimeout(() => { box.classList.remove('show'); setTimeout(() => { box.hidden = true; }, 500); }, 7000);
  }

  // --- the sun: dawn sweeping west across Britain in the morning, dusk in
  // the evening. A soft line of light where the sun is just rising or setting,
  // the dark side shaded, and the place it has just reached.
  map.createPane('sun').style.zIndex = 300;
  map.getPane('sun').style.pointerEvents = 'none';
  const sunCanvas = L.DomUtil.create('canvas', 'sun-canvas', map.getPane('sun'));
  const sunLayer = L.layerGroup().addTo(map);
  const RAD = Math.PI / 180;
  // Where the sun is (NOAA's low-precision formulas): its declination, and
  // the equation of time in minutes, for a moment.
  function solar(date) {
    const d = date.getTime() / 864e5 - 10957.5;    // days since 2000-01-01 12:00 UTC
    const g = (357.529 + 0.98560028 * d) * RAD, q = 280.459 + 0.98564736 * d;
    const lambda = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RAD;
    const e = (23.439 - 0.00000036 * d) * RAD;
    const dec = Math.asin(Math.sin(e) * Math.sin(lambda));
    const ra = Math.atan2(Math.cos(e) * Math.sin(lambda), Math.cos(lambda)) / RAD;
    let eot = 4 * (((q - ra) % 360 + 540) % 360 - 180);
    return { dec, eot };
  }
  // The longitudes where the sun is just rising and just setting at this
  // latitude now (the sun's top on the horizon), or null in polar day or night.
  function sunLine(lat, date) {
    const { dec, eot } = solar(date);
    const cosH = (Math.sin(-0.833 * RAD) - Math.sin(lat * RAD) * Math.sin(dec)) / (Math.cos(lat * RAD) * Math.cos(dec));
    if (cosH < -1 || cosH > 1) return null;
    const h = Math.acos(cosH) / RAD;
    const minutes = date.getUTCHours() * 60 + date.getUTCMinutes() + date.getUTCSeconds() / 60;
    const wrap = (x) => ((x + 540) % 360) - 180;
    const base = 180 - (minutes + eot) / 4;
    return { rise: wrap(base - h), set: wrap(base + h) };
  }
  const SUN_PLACES = [['Lowestoft', 52.48, 1.75], ['Norwich', 52.63, 1.3], ['Ipswich', 52.06, 1.16], ['Dover', 51.13, 1.31], ['Hull', 53.74, -0.33],
    ['Newcastle', 54.97, -1.61], ['Aberdeen', 57.15, -2.09], ['Edinburgh', 55.95, -3.19], ['Glasgow', 55.86, -4.25], ['London', 51.51, -0.13],
    ['Brighton', 50.82, -0.14], ['Cambridge', 52.2, 0.12], ['Leeds', 53.8, -1.55], ['York', 53.96, -1.08], ['Sheffield', 53.38, -1.47],
    ['Manchester', 53.48, -2.24], ['Birmingham', 52.49, -1.9], ['Nottingham', 52.95, -1.15], ['Liverpool', 53.41, -2.98], ['Bristol', 51.45, -2.59],
    ['Southampton', 50.9, -1.4], ['Cardiff', 51.48, -3.18], ['Exeter', 50.72, -3.53], ['Plymouth', 50.37, -4.14], ['Penzance', 50.12, -5.54],
    ['Swansea', 51.62, -3.94], ['Aberystwyth', 52.41, -4.08], ['Inverness', 57.48, -4.22], ['Fort William', 56.82, -5.11], ['Stornoway', 58.21, -6.39],
    ['Belfast', 54.6, -5.93], ['Carlisle', 54.89, -2.93], ['Lerwick', 60.15, -1.15]];
  // Where the sun has just risen (or set): the place it reached most recently, within the last ten minutes.
  function sunJustAt(date, which) {
    let best = null;
    for (const [name, lat, lon] of SUN_PLACES) {
      const line = sunLine(lat, date);
      if (!line) continue;
      const behind = which === 'rise' ? lon - line.rise : line.set - lon;    // degrees since it passed: 1 degree is 4 minutes
      // Set: the line has passed west of the place, so the place is now dark.
      const ago = which === 'rise' ? behind : -behind;
      if (ago >= 0 && ago <= 2.5 && (!best || ago < best.ago)) best = { name, lat, lon, ago };
    }
    return best;
  }
  // labels: false while the camera is moving, redrawing every frame so the
  // line moves with the map; the sunrise or sunset tag comes back when it stops.
  let sunDate = new Date();
  function drawSun(date = new Date(), labels = true) {
    sunDate = date;
    const size = map.getSize(), ratio = Math.min(2, window.devicePixelRatio || 1);
    L.DomUtil.setPosition(sunCanvas, map.containerPointToLayerPoint([0, 0]));
    if (sunCanvas.width !== size.x * ratio || sunCanvas.height !== size.y * ratio) {
      sunCanvas.width = size.x * ratio; sunCanvas.height = size.y * ratio;
      sunCanvas.style.width = `${size.x}px`; sunCanvas.style.height = `${size.y}px`;
    }
    const g = sunCanvas.getContext('2d');
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, size.x, size.y);
    sunLayer.clearLayers();
    const b = map.getBounds(), south = Math.max(-80, b.getSouth() - 1), north = Math.min(80, b.getNorth() + 1);
    let shown = null;
    for (const which of ['rise', 'set']) {
      const pts = [];
      for (let i = 0; i <= 40; i += 1) {
        const lat = south + ((north - south) * i) / 40, line = sunLine(lat, date);
        if (line) pts.push(map.latLngToContainerPoint([lat, line[which]]));
      }
      if (pts.length < 2 || !pts.some((p) => p.x > -200 && p.x < size.x + 200)) continue;
      // The dark side: west of the dawn line, east of the dusk line.
      const edge = which === 'rise' ? -50 : size.x + 50;
      g.beginPath();
      g.moveTo(edge, pts[0].y); pts.forEach((p) => g.lineTo(p.x, p.y)); g.lineTo(edge, pts[pts.length - 1].y); g.closePath();
      g.fillStyle = 'rgba(8, 14, 34, 0.28)'; g.fill();
      // The line of light: a wide warm glow, then a thin bright edge.
      g.lineJoin = 'round'; g.lineCap = 'round';
      for (const [width, alpha] of [[90, 0.10], [36, 0.16], [10, 0.32], [3, 0.8]]) {
        g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo(p.x, p.y) : g.moveTo(p.x, p.y)));
        g.strokeStyle = `rgba(255, 179, 71, ${alpha})`; g.lineWidth = width; g.stroke();
      }
      if (!labels) continue;
      const at = sunJustAt(date, which);
      const where = at && b.contains([at.lat, at.lon]) ? at : null;
      const anchor = where ? [where.lat, where.lon] : (() => { const lat = map.getCenter().lat, line = sunLine(lat, date); return line ? [lat, line[which]] : null; })();
      if (!anchor || !b.contains(anchor)) continue;
      const word = which === 'rise' ? 'Sunrise' : 'Sunset';
      const text = where ? `${which === 'rise' ? "The sun's just risen over" : "The sun's just set over"} ${where.name}` : 'Sweeping west';
      // "Sunrise now", not "Sunrise · 07:24": the clock beside it gives the
      // sunrise where the map is ("Sunrise 08:28"), and two times clashed.
      const marker = L.marker(anchor, { interactive: false, keyboard: false, zIndexOffset: 400,
        icon: L.divIcon({ className: '', html: `<span class="sun-tag ${which}"><i></i><b>${esc(word)} now</b>${esc(text)}</span>`, iconSize: [0, 0], iconAnchor: [0, 0] }) }).addTo(sunLayer);
      // Not under a card: "The sun's just risen over Camb…" ran on under the
      // scene card. To the other side of the line, or not at all.
      const el = marker.getElement() && marker.getElement().firstElementChild;
      if (el) {
        const cards = panels(), width = map.getSize().x;
        const hit = () => { const r = rectOf(el); return r[0] < 0 || r[2] > width || cards.some((c) => overlaps(r, c)); };
        if (hit()) el.classList.add('west');
        if (hit()) el.style.visibility = 'hidden';
      }
      shown = { which, place: where ? where.name : '' };
    }
    return shown;
  }
  setInterval(() => { if (!switching) drawSun(); }, 60000);
  // Following the camera: drawn only at the end of a move, the line stayed
  // where it was on screen through the whole zoom, then jumped. Each frame
  // redraws the moment already on screen, so only the camera changes it.
  let sunFrame = 0;
  map.on('move zoom', () => {
    if (sunFrame) return;
    sunFrame = requestAnimationFrame(() => { sunFrame = 0; drawSun(sunDate, false); });
  });

  // The radar is about a kilometre a pixel: blur it by as much as each of its
  // pixels is stretched on screen, so close up it reads as a soft wash of
  // rain, not a grid of coloured squares.
  function softenRain() {
    if (!rainLayer || !rainLayer._image) return;
    const b = L.latLngBounds(rainLayer.getBounds());
    const width = map.latLngToLayerPoint(b.getNorthEast()).x - map.latLngToLayerPoint(b.getSouthWest()).x;
    const stretch = width / (rainLayer.radarWidth || 900);
    rainLayer._image.style.filter = stretch > 0.8 ? `blur(${Math.min(6, stretch * 0.7).toFixed(1)}px)` : '';
  }
  async function showRain(on) {
    if (rainLayer) { map.removeLayer(rainLayer); rainLayer = null; }
    credits(on);
    if (!on) return;
    try {
      const radar = await (await fetch('/api/weather/radar')).json();
      const last = (radar.frames || []).slice(-1)[0];
      if (!last) return;
      rainLayer = L.imageOverlay(`/api/weather/radar/${last.key}.png`, radar.bounds, { opacity: 0.75, interactive: false, className: 'rain-radar' }).addTo(map);
      rainLayer.radarWidth = 900;
      const img = new Image();
      img.onload = () => { if (rainLayer) { rainLayer.radarWidth = img.naturalWidth || 900; softenRain(); } };
      img.src = rainLayer._url;
      softenRain();
    } catch (_) { /* no rain picture this time */ }
  }

  let keyed = '';      // what the key is showing now: trains, buses, aircraft
  function legend(kinds) {
    const items = [];
    if (kinds === 'race') { items.push(['#129b55', 'Train route'], ['#e0301e', 'Car route']); kinds = ''; }
    else if (kinds.startsWith('roads')) {        // a road scene: what the highlights mean, then its buses
      items.push(['#d7372f', 'Closed, crash or long delay'], ['#d98a00', 'Lanes shut or works']);
      kinds = kinds.slice(5);
      if (kinds.includes('b')) { items.push([busColour(), 'Bus']); kinds = kinds.replace('b', ''); }   // amber here means road trouble, not a late bus
    }
    if (!kinds && !items.length) items.push(['#d7372f', 'Closed, crash or long delay'], ['#d98a00', 'Lanes shut or works']);
    if (kinds.includes('t')) items.push(['#129b55', 'On time'], ['#d98a00', '5–14 min late'], ['#d7372f', '15+ min late'], ['#8a97a8', 'Delay not known yet']);
    if (kinds.includes('b')) items.push([busColour(), 'Bus'], ['#d98a00', 'Bus running late']);
    if (kinds.includes('a')) items.push(['#1a56db', 'Aircraft'], ['#c026d3', 'Military'], ['#d98a00', 'Rare or special'], ['#d7372f', 'Emergency']);
    $('legend').innerHTML = items.map(([c, t]) => `<span><i style="background:${c}"></i>${esc(t)}</span>`).join('');
    keyed = kinds;
    unknownKey();
  }

  // --- scenes
  let feed = null, recent = [], sceneTimer = null, sceneStart = 0, sceneLength = 1;
  // Self-care (see selfCareOn): the version this page was served as, and when
  // the data and the stories last moved.
  const SELF_CARE = selfCareOn(params);
  const MY_BUILD = ((document.querySelector('meta[name="tv-build"]') || {}).content || '').trim();
  const FEED_STALL_MS = 4 * 60 * 1000;       // no live data for this long (it comes every 30 seconds)
  const SCENE_STALL_MS = 5 * 60 * 1000;      // one story on screen this long (each is 34-44 seconds)
  const FRESH_GAP_MS = 10 * 60 * 1000;       // never two self-reloads closer than this
  const FRESH_RETRY_MS = 60 * 1000;          // the server didn't answer: ask again after this
  const DAILY_MS = 20 * 3600 * 1000;         // up this long: a fresh start at the next small hours
  const CURTAIN_MS = 700;
  const lastFresh = Number(params.get('fresh')) || 0;
  let feedOkAt = performance.now(), sceneAt = performance.now(), newBuild = 0, freshening = false, freshTryAt = 0;
  if (params.has('fresh')) {                 // back from a self-reload: the curtain lifts with the first story
    $('curtain').hidden = false;
    $('curtain').classList.add('on');
    setTimeout(() => curtain(false), 20000);
  }

  // The screen takes turns: a place zoomed in, then a card (a graph, the
  // numbers, a "did you know"), then another place. Never the same kind twice
  // running (no plane after plane); news first within each turn.
  let lastCard = true, lastKind = '', sinceRoad = 2;
  const shownAt = new Map();         // scene key -> when it was last on screen
  let kinds = [];                    // the kinds of the last ten scenes
  // Breaking moments: something rare that the screen has not shown yet goes
  // straight on, ahead of the tour (and interrupts it when the feed brings it).
  // At most one every ten minutes, so the stream never becomes breaking
  // after breaking; an emergency squawk ("urgent") always goes straight on.
  const seenBreaking = new Map();
  const BREAKING_GAP = 10 * 60 * 1000;
  const lastBreaking = () => Math.max(0, ...seenBreaking.values());
  const unseenBreaking = () => ((feed && feed.scenes) || []).find((s) => s.breaking && !seenBreaking.has(s.key)
    && (s.urgent || Date.now() - lastBreaking() >= BREAKING_GAP));
  // A viewer's request from the chat goes on next, once: they are watching for it.
  const unseenRequest = () => !KINDS.size && ((feed && feed.scenes) || []).find((s) => s.request && !shownAt.has(s.key));   // not in a ?kinds= recording
  const FACT_GAP_MS = 10 * 60 * 1000;
  let factAt = -Infinity;
  function pick() {
    // Something booked to end ("until 21:24") is not shown after it has, even
    // when the server could not send a fresh list (a restart).
    const live = ((feed && feed.scenes) || []).filter((s) => (!s.until || !(Date.parse(s.until) <= Date.now()))
      && !(s.request && shownAt.has(s.key)));       // a request is shown once, not again in the tour
    // ?kinds=...: only those, while there are any (never a blank screen).
    const wanted = KINDS.size ? live.filter((s) => KINDS.has(s.kind)) : live;
    const list = wanted.length ? wanted : live;
    if (!list.length) return null;
    const asked = unseenRequest();
    if (asked && !(unseenBreaking() || {}).urgent) {   // only an emergency goes before a viewer's request
      lastCard = Boolean(asked.card); lastKind = asked.kind; sinceRoad += 1;
      shownAt.set(asked.key, Date.now()); kinds = [...kinds, asked.kind].slice(-10);
      return asked;
    }
    const urgent = unseenBreaking();
    if (urgent) {
      lastCard = Boolean(urgent.card); lastKind = urgent.kind; sinceRoad += 1;
      shownAt.set(urgent.key, Date.now()); kinds = [...kinds, urgent.kind].slice(-10);
      return urgent;
    }
    // A fair rotation, not "best first": every scene's claim grows the longer
    // it has waited (one point a minute, a scene not yet shown at the top),
    // news adds a little, and a kind already on a lot lately waits. Taking the
    // best unseen scene each time looped a dozen and never showed the rest.
    const now = Date.now();
    const rank = (s) => {
      const waited = shownAt.has(s.key) ? Math.min(60, (now - shownAt.get(s.key)) / 60000) : 90;
      return waited + (s.news ? Math.min(s.score, 80) / 8 : s.score / 16) - 6 * kinds.filter((k) => k === s.kind).length;
    };
    // Roads earn their turns like everything else (the server only sends
    // real trouble), but never two road scenes within four turns.
    const roadOk = (s) => !s.road || sinceRoad >= 3;
    // "Did you know?" is a treat, not every other card: with the cards taking
    // turns with the map, and facts one of the two kinds of card, one came up
    // every fourth story. Now one every ten minutes at most.
    const factOk = (s) => s.kind !== 'fact' || now - factAt >= FACT_GAP_MS;
    const fresh = list.filter((s) => !recent.includes(s.key) && s.kind !== lastKind && roadOk(s) && factOk(s));
    const other = list.filter((s) => s.kind !== lastKind && roadOk(s) && factOk(s));
    const pool = fresh.length ? fresh : other.length ? other : list;
    // Cards and map scenes take turns.
    const turn = pool.filter((s) => Boolean(s.card) !== lastCard);
    const chosen = (turn.length ? turn : pool).reduce((best, s) => (rank(s) > rank(best) ? s : best));
    shownAt.set(chosen.key, now);
    kinds = [...kinds, chosen.kind].slice(-10);
    sinceRoad = chosen.road ? 0 : sinceRoad + 1;
    if (chosen.kind === 'fact') factAt = now;
    lastCard = Boolean(chosen.card);
    lastKind = chosen.kind;
    return chosen;
  }

  const QR_TEXT = { board: 'This station live', planes: 'Follow this plane', special: 'Follow this train', rare: 'See these trains live', race: 'Plan this trip', landings: 'Watch them land',
    trains: 'See these trains live', late: 'See these trains live', buses: 'See these buses live', airport: 'Watch it live' };
  // The QR code comes from the server: while it cannot be reached (a
  // restart), the space stays empty rather than showing a broken picture,
  // and it tries again a few seconds later.
  let qrRetry = null;
  function qr(src, tries = 0) {
    const img = $('qr-img'), box = $('qr');
    clearTimeout(qrRetry);
    img.onload = () => { box.style.visibility = ''; };
    img.onerror = () => {
      box.style.visibility = 'hidden';
      if (tries < 20) qrRetry = setTimeout(() => qr(src, tries + 1), 5000);
    };
    img.src = tries ? `${src}&retry=${tries}` : src;
  }
  const atAttr = (x) => (typeof x.at === 'number' ? ` data-at="${x.at}"` : '');
  // "17 min to Gourock": counted from when the train goes, not when the board
  // was read. Once it has gone, the next train still to go takes its place.
  const leaves = (st) => (typeof st.leaves === 'number' ? ` data-leaves="${st.leaves}"` : '');
  function nextTrain(st, list) {
    if (typeof st.leaves !== 'number') return st;
    const now = Date.now() / 1000;
    if (st.leaves >= now - 60) return { ...st, value: untilTrain(st.leaves - now) };
    const next = list.find((r) => typeof r.leaves === 'number' && r.next && r.leaves >= now - 60);
    return next ? { ...st, value: untilTrain(next.leaves - now), label: next.next, leaves: next.leaves } : { ...st, value: 'Gone', leaves: undefined };
  }
  const listRows = (list) => list.map((r) => `<div class="row"><div class="main">${rowBadge(r.main)}${esc(r.main)}${r.sub ? `<small>${esc(r.sub)}</small>` : ''}</div>${r.value ? `<b class="${esc(r.tone || '')}"${atAttr(r)}>${esc(r.value)}</b>` : ''}</div>`).join('');
  function fillCard(s) {
    $('scene').style.setProperty('--kind', (KIND[s.kind] || KIND.overview).colour);
    // The red strip for breaking news; a viewer's request says who asked.
    const strip = s.breaking ? `Happening now · ${s.breaking}` : s.spotted ? 'Spotted live · posted in the chat' : s.request ? `Asked for in the chat by ${s.asked_by || 'a viewer'}` : '';
    $('breaking').hidden = !strip;
    $('breaking').classList.toggle('asked', Boolean(s.request && !s.breaking));
    $('breaking-text').textContent = strip;
    $('scene').classList.toggle('is-breaking', Boolean(s.breaking));
    $('scene').classList.toggle('is-asked', Boolean(s.request && !s.breaking));
    const link = typeof s.link === 'string' && s.link.startsWith('/') ? s.link : '/';
    qr(`/api/tv/qr.svg?path=${encodeURIComponent(link)}`);
    $('qr-text').textContent = QR_TEXT[s.kind] || 'Open the live map';
    $('kicker').textContent = s.kicker;
    $('why').textContent = s.why;
    const at = (x) => (typeof x.at === 'number' ? ` data-at="${x.at}"` : '');
    // A plane's height and speed are kept up to date from the live positions
    // ("data-up": it was flying when the card was made, so on the ground is "Landed").
    const live = (st) => (s.kind === 'planes' && (st.label === 'altitude' || st.label === 'speed')
      ? ` data-live="${st.label}"${st.label === 'altitude' && /[1-9]/.test(String(st.value)) ? ' data-up="1"' : ''}` : '');
    const gone = Date.now() / 1000 - 60;           // a train that left a minute ago is off the board
    const list = (s.list || []).filter((r) => !(typeof r.leaves === 'number' && r.leaves < gone));
    const stats = (s.stats || []).map((st) => nextTrain(st, list));
    $('stats').innerHTML = stats.map((st) => `<div class="stat"><b class="${esc(st.tone || '')}${String(st.value).length > 8 ? ' long' : ''}"${at(st)}${live(st)}${leaves(st)}>${esc(st.value)}</b><span>${st.label === 'callsign' ? badge(st.value) : ''}${esc(st.label)}</span></div>`).join('');
    $('list-title').textContent = list.length ? s.list_title : '';
    $('list').innerHTML = listRows(list);
    countdowns(Date.now() / 1000);
    $('scene').classList.toggle('is-fact', s.kind === 'fact');
    cameraWall(s);
    cardChart(s);
    // Measure the card as it will look: this scene's fact and source, and no
    // photo until this scene's own arrives. The last scene's photo still
    // showing here cut a board of seven departures down to one.
    $('photo').hidden = true;
    $('fact').hidden = !s.fact;
    $('fact-text').textContent = s.fact || '';
    $('source').textContent = s.source ? `Source: ${s.source}` : '';
    cardScene = s;
    fitCard();
    headerWeather(s);
    tempCredit = Boolean(s.temp);
    roadCredit = !s.road ? '' : [s.source ? `Roads: ${s.source}` : '',
      s.camera ? `Camera: ${s.camera.credit}` : ''].filter(Boolean).join(' · ');
    credits(Boolean(s.rain));
  }

  // The weather where the map is, in the top strip: the nearest big city's
  // temperature, and rain there if the radar shows it; the sun's next rise or
  // set under the date. Nothing for a view of the whole country.
  const ICON = {
    rain: '<svg viewBox="0 0 24 24"><path fill="#0e7490" d="M12 2.5c-.3 0-.6.2-.8.5C9.6 5.6 5.5 11 5.5 14.5a6.5 6.5 0 0 0 13 0C18.5 11 14.4 5.6 12.8 3c-.2-.3-.5-.5-.8-.5Z"/></svg>',
    temp: '<svg viewBox="0 0 24 24"><path fill="#d98a00" d="M14 14.8V5a2 2 0 1 0-4 0v9.8a4 4 0 1 0 4 0ZM12 20a2 2 0 0 1-1-3.7V11h2v5.3a2 2 0 0 1-1 3.7Z"/></svg>',
  };
  function headerWeather(s) {
    const w = s.weather || null;
    const place = w ? w.place : String(s.temp || '').replace(/\s+-?\d+°C$/, '');
    const temp = w ? `${w.temp_c}°C` : (String(s.temp || '').match(/-?\d+°C$/) || [''])[0];
    $('wx').hidden = !temp;
    $('wx-icon').innerHTML = w && w.rain ? ICON.rain : ICON.temp;
    $('wx-temp').textContent = temp;
    $('wx-place').textContent = place;
    $('local').textContent = (w && w.rain) || '';
    $('sun').textContent = s.sun || '';
  }

  // The card must end above the bottom bar: drop list rows, then shrink the
  // photo, then the fact, until it fits. Run again when a photo arrives.
  const CARD_MAX = VLIVE ? 560 : SHORTS ? 720 : 1080 - 116 - 116;
  function fitCard() {
    const card = $('scene');
    $('extra').hidden = true;                  // measured without: the story first, the extras in what is left
    $('extra').innerHTML = '';
    card.classList.remove('tight');
    const rows = () => $('list').querySelectorAll('.row');
    // A small photo before fewer rows: the list is what the card is for.
    if (card.scrollHeight > CARD_MAX && !$('photo').hidden) card.classList.add('tight');
    if (card.scrollHeight > CARD_MAX) journeyShorter();
    while (card.scrollHeight > CARD_MAX && rows().length > 3) rows()[rows().length - 1].remove();
    if (card.scrollHeight > CARD_MAX && !$('photo').hidden) $('photo').hidden = true;
    while (card.scrollHeight > CARD_MAX && rows().length > 1) rows()[rows().length - 1].remove();
    if (card.scrollHeight > CARD_MAX) card.classList.add('tight');
    if (card.scrollHeight > CARD_MAX && rows().length) rows()[0].remove();
    if (card.scrollHeight > CARD_MAX) $('fact').hidden = true;
    fillSpace();
  }

  // --- a short card fills its column. Under the story go live numbers that
  // suit it, as many as fit: the skies for a plane story, the weather for a
  // weather story, and for the rest how the trains have run today and the
  // trains running latest. "Every train running across Great Britain" was
  // three numbers over two thirds of an empty column.
  const AIR_KINDS = new Set(['planes', 'airport', 'landings', 'sky']);
  const WET_KINDS = new Set(['rain', 'floods', 'weather']);
  let cardScene = null;
  function extraRows(title, rows) {
    return rows.length >= 2 ? { least: 130, html: `<h3>${esc(title)}</h3><div class="list">${listRows(rows)}</div>` } : null;
  }
  function extraChart(field) {
    const line = LINES[field];
    const hist = steady(field === 'punctuality' && todays().length >= 2 ? todays() : history());
    if (hist.length < 6) return null;
    const title = field === 'punctuality' ? 'GB trains on time today' : 'Aircraft over the UK today';
    return { least: 170, chart: (tall) => `<h3>${title}</h3>${lineSvg(hist, line, tall)}` };
  }
  function lineSvg(hist, line, tall) {
    const values = hist.map((h) => h[line.field] || 0);
    const lo = line.unit === '%' ? Math.max(0, Math.floor((Math.min(...values) - 5) / 5) * 5) : 0;
    const hi = line.unit === '%' ? 100 : Math.ceil(Math.max(...values) * 1.1 / 50) * 50 || 1;
    const base = tall - 26, x = xByTime(hist, 48, 482), y = (v) => base - (v - lo) / (hi - lo) * (base - 12);
    const pts = hist.map((h, i) => [x(h), y(values[i])]);
    const grid = [lo, hi].map((v) => `<line x1="48" x2="530" y1="${y(v)}" y2="${y(v)}" stroke="#e3e8ef"/><text x="0" y="${y(v) + 5}" font-size="15" fill="#5d6b80">${fmt(v, line.unit)}</text>`).join('');
    return `<svg class="extra-chart" viewBox="0 0 540 ${tall}" style="height:${tall}px">${grid}${chartLine(hist, pts, base, line, 3)}`
      + `<text x="48" y="${tall - 4}" font-size="15" fill="#5d6b80">${when(hist[0].t)}</text><text x="530" y="${tall - 4}" font-size="15" fill="#5d6b80" text-anchor="end">now</text></svg>`;
  }
  function fillSpace() {
    const box = $('extra'), card = $('scene'), s = cardScene;
    box.hidden = true;
    box.innerHTML = '';
    if (!s || SHORTS || VLIVE) return;
    const w = (feed && feed.widgets) || {};
    const wx = w.weather || {};
    const ownChart = !$('card-chart').hasAttribute('hidden');
    const chart = (field) => () => (ownChart ? null : extraChart(field));
    const sky = () => extraRows('In the sky now', ((w.sky || {}).rows || []).map((r) => ({ main: r.label, sub: r.detail, value: r.value, at: r.at, tone: '' })));
    const late = () => extraRows('Running latest now', (w.delays || []).map((d) => ({ main: d.train, sub: d.operator, value: `+${d.minutes} min`, tone: 'bad' })));
    const rain = () => extraRows('Raining hardest now', (wx.wet || []).map((x) => ({ main: x.place, sub: '', value: `${x.mm_h} mm/h`, tone: '' })));
    const order = AIR_KINDS.has(s.kind) ? [sky, chart('aircraft')]
      : WET_KINDS.has(s.kind) ? [rain, chart('punctuality'), late]
        : [chart('punctuality'), late];
    for (const make of order) {
      const part = make();
      const free = CARD_MAX - card.scrollHeight - (box.hidden ? 36 : 0);   // the first brings the line above it
      if (!part || free < part.least) continue;
      box.hidden = false;
      const el = document.createElement('div');
      el.className = 'extra-part';
      el.innerHTML = part.chart ? part.chart(Math.min(230, free - 44)) : part.html;
      box.appendChild(el);
      const rows = () => el.querySelectorAll('.row');
      while (card.scrollHeight > CARD_MAX && rows().length > 2) rows()[rows().length - 1].remove();
      if (card.scrollHeight > CARD_MAX) el.remove();
      box.hidden = !box.children.length;
    }
    countdowns(Date.now() / 1000);
  }

  // A data card's graph: GB trains on time through the day, drawn big.
  const history = () => (feed && feed.widgets && feed.widgets.punctuality && feed.widgets.punctuality.history) || [];
  // Today's samples, from five in the morning: the whole 24 hours started
  // "how Britain's trains have run today" yesterday morning.
  const todays = () => (feed && feed.widgets && feed.widgets.punctuality && feed.widgets.punctuality.today) || history();
  // Along a chart by time, so a gap (the server restarting) is a gap.
  const timeOf = (h) => new Date(h.t).getTime();
  function xByTime(hist, left, width) {
    const first = timeOf(hist[0]), span = (timeOf(hist[hist.length - 1]) - first) || 1;
    return (h) => left + (timeOf(h) - first) / span * width;
  }
  // A gap in the samples (the server was off) is a gap in the line, not a
  // straight line drawn across hours nobody measured: a gap is more than
  // half an hour, and more than three times the usual spacing.
  const CHART_GAP_MS = 30 * 60 * 1000;
  // A reading or two, then hours of nothing (a restart before the feeds had
  // filled: 22 trains at 100% at 06:45, then nothing till noon), is left out:
  // the day's line sat squashed on the right with a lone dot far out left.
  function steady(hist) {
    let from = 0;
    for (let i = 1; i < hist.length; i += 1) {
      if (timeOf(hist[i]) - timeOf(hist[i - 1]) <= CHART_GAP_MS) continue;
      if (i - from < 3) from = i; else break;
    }
    return hist.length - from >= 2 ? hist.slice(from) : hist;
  }
  function chartLine(hist, pts, base, line, width) {
    const steps = hist.slice(1).map((h, i) => timeOf(h) - timeOf(hist[i])).sort((a, b) => a - b);
    const gap = Math.max(CHART_GAP_MS, 3 * (steps[Math.floor(steps.length / 2)] || 0));
    const runs = [];
    pts.forEach((q, i) => {
      if (!i || timeOf(hist[i]) - timeOf(hist[i - 1]) > gap) runs.push([]);
      runs[runs.length - 1].push(q);
    });
    const xy = (q) => `${q[0].toFixed(1)},${q[1].toFixed(1)}`;
    return runs.map((r) => (r.length < 2
      ? `<circle cx="${r[0][0].toFixed(1)}" cy="${r[0][1].toFixed(1)}" r="${width}" fill="${line.colour}"/>`
      : `<polygon points="${r[0][0].toFixed(1)},${base} ${r.map(xy).join(' ')} ${r[r.length - 1][0].toFixed(1)},${base}" fill="${line.fill}"/>`
        + `<polyline points="${r.map(xy).join(' ')}" fill="none" stroke="${line.colour}" stroke-width="${width}" stroke-linejoin="round"/>`)).join('');
  }
  // A time on a chart: "07:16", or "yesterday 07:16" for one before midnight.
  const dayFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', year: 'numeric', month: '2-digit', day: '2-digit' });
  const when = (t) => (dayFmt.format(new Date(t)) === dayFmt.format(new Date(Date.now())) ? '' : 'yesterday ') + clockFmt.format(new Date(t));
  // The best and worst of the day count only when enough trains are running:
  // 100% at 02:11 was a handful of night trains.
  function counted(hist, line) {
    if (line.unit !== '%') return hist.map((h, i) => i);
    const most = Math.max(0, ...hist.map((h) => h.trains || 0));
    const enough = hist.map((h, i) => ((h.trains || 0) >= Math.max(100, most * 0.3) ? i : -1)).filter((i) => i >= 0);
    return enough.length ? enough : hist.map((h, i) => i);
  }
  const LINES = { punctuality: { field: 'on_time', unit: '%', colour: '#129b55', fill: 'rgba(18,155,85,.12)', what: 'on time' },
    aircraft: { field: 'aircraft', unit: '', colour: '#1a56db', fill: 'rgba(26,86,219,.12)', what: 'aircraft up' } };
  const fmt = (v, unit) => `${Math.round(v).toLocaleString('en-GB')}${unit}`;
  // A tiny trend line for a number tile.
  function sparkline(values, colour) {
    if (values.length < 2) return '';
    const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
    const pts = values.map((v, i) => `${(i / (values.length - 1) * 150).toFixed(1)},${(36 - (v - lo) / span * 32).toFixed(1)}`).join(' ');
    return `<svg class="spark" viewBox="0 0 150 40" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${colour}" stroke-width="3" stroke-linejoin="round"/></svg>`;
  }
  function cardBars(s) {
    if (!s.bars) return;
    const colour = { good: '#129b55', late: '#d98a00', bad: '#d7372f', plane: '#1a56db' };
    $('list').innerHTML = `<div class="card-bars">${s.bars.map((b) => `<div class="cb"><span>${esc(b.label)}</span><div class="track"><div class="fill" style="width:${Math.max(3, b.value)}%;background:${colour[b.tone] || '#1a56db'}"></div></div><b>${esc(b.text)}</b></div>`).join('')}</div>`;
  }
  function cardRing(box, ring) {
    const parts = [['on_time', '#129b55'], ['late', '#d98a00'], ['cancelled', '#d7372f']];
    const total = parts.reduce((n, [k]) => n + (ring[k] || 0), 0) || 1;
    const r = 80, c = 2 * Math.PI * r;
    let at = 0;
    const arcs = parts.map(([k, colour]) => {
      const len = (ring[k] || 0) / total * c;
      const arc = `<circle cx="270" cy="115" r="${r}" fill="none" stroke="${colour}" stroke-width="34" stroke-dasharray="${len} ${c - len}" stroke-dashoffset="${-at}" transform="rotate(-90 270 115)"/>`;
      at += len;
      return arc;
    }).join('');
    box.innerHTML = `${arcs}<text class="ring-value" x="270" y="124" text-anchor="middle" font-size="34" font-weight="800" fill="#0f1a2a">${Math.round(100 * ring.on_time / total)}%</text><text x="270" y="150" text-anchor="middle" font-size="15" fill="#5d6b80">on time</text>`;
  }
  function cardSparks(hist) {
    const now = hist[hist.length - 1] || {};
    const tiles = [['trains', 'trains running', '#129b55', ''], ['on_time', 'on time', '#129b55', '%'], ['aircraft', 'aircraft up', '#1a56db', '']];
    $('stats').innerHTML = tiles.map(([k, label, colour, unit]) => `<div class="stat tile"><b>${now[k] === undefined ? '–' : fmt(now[k], unit)}</b><span>${label}</span>${sparkline(hist.map((h) => h[k]), colour)}</div>`).join('');
  }
  // --- the approach from the side: the last 30 km in to the runway, the glide
  // path (about 3 degrees: 172 ft a km, from the threshold about 1.5 km in from
  // the airport's middle) and each plane on it at its height. The planes glide
  // to each new reading; the next to land is picked out, with its countdown.
  const PROFILE_KM = 30, PROFILE_FT = 7000, SVGNS = 'http://www.w3.org/2000/svg';
  const px = (km) => 58 + Math.max(0, Math.min(km, PROFILE_KM)) / PROFILE_KM * 452;
  const py = (ft) => 192 - Math.max(0, Math.min(ft, PROFILE_FT)) / PROFILE_FT * 150;
  const SIDE_PLANE = 'M-16 0c1-3 5-3.6 10-3.6h15l5-8h3.4l-2 8.6c1.5.6 1.6 3 0 3.6l-26 1.4c-3 0-5.8-.6-5.4-2zM-3 .5h8l-5 7h-3.4z';
  let profileLive = new Map();          // callsign -> [km out, feet], from the live positions
  function drawProfile(s) {
    const box = $('card-chart');
    const runway = s.profile.runway ? `Runway ${s.profile.runway.replace(' and ', '/')}` : 'Runway';
    const miles = [5, 10, 15].map((mi) => `<line x1="${px(mi * 1.609)}" x2="${px(mi * 1.609)}" y1="188" y2="196" stroke="#9aa8bb"/><text x="${px(mi * 1.609)}" y="214" font-size="14" fill="#5d6b80" text-anchor="middle">${mi} mi</text>`).join('');
    const feet = [2000, 4000, 6000].map((ft) => `<line x1="58" x2="510" y1="${py(ft)}" y2="${py(ft)}" stroke="#e3e8ef"/><text x="52" y="${py(ft) + 5}" font-size="13" fill="#5d6b80" text-anchor="end">${ft / 1000}k ft</text>`).join('');
    box.innerHTML = `<text x="0" y="20" font-size="16" fill="#5d6b80" font-weight="800" letter-spacing="1">THE WAY IN · SEEN FROM THE SIDE</text>
      ${feet}<line x1="${px(1.5)}" y1="${py(0)}" x2="${px(PROFILE_KM)}" y2="${py((PROFILE_KM - 1.5) * 172)}" stroke="#1a56db" stroke-width="2.5" stroke-dasharray="6 7" opacity=".55"/>
      <line x1="40" x2="520" y1="194" y2="194" stroke="#9aa8bb" stroke-width="2"/>
      <rect x="${px(0) - 18}" y="190" width="${px(3.2) - px(0) + 18}" height="8" rx="2" fill="#334155"/>
      <text x="${px(0) - 18}" y="232" font-size="14" fill="#0f1a2a" font-weight="800">${esc(runway)}</text>${miles}
      <g class="profile-planes"></g>`;
    profileLive = new Map();
    updateProfile(s);
  }
  function updateProfile(s) {
    const layer = $('card-chart').querySelector('.profile-planes');
    if (!layer || !s.profile) return;
    const planes = s.profile.planes.map((p) => { const live = profileLive.get(p.name); return live ? { ...p, km: live[0], ft: live[1] } : p; })
      .filter((p) => p.km <= PROFILE_KM + 2 && !landed.has(p.name));
    const next = planes.reduce((a, p) => (!a || p.at < a.at ? p : a), null);
    const keep = new Set(), spots = [];
    for (const p of planes) {
      keep.add(p.name);
      let g = [...layer.children].find((c) => c.dataset.name === p.name);
      if (!g) {
        g = document.createElementNS(SVGNS, 'g');
        g.dataset.name = p.name;
        g.innerHTML = `<line class="drop" x1="0" x2="0" y1="6" stroke="#9aa8bb" stroke-dasharray="2 4"/><path d="${SIDE_PLANE}"/>
          <text class="cs" y="-16" font-size="15" font-weight="800" text-anchor="middle">${esc(p.name)}</text>
          <text class="when" y="-36" font-size="20" font-weight="900" text-anchor="middle" data-at="${p.at}"></text>`;
        layer.appendChild(g);
      }
      const x = px(p.km), y = py(p.ft || 0);
      g.classList.toggle('next', p === next);
      g.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
      g.querySelector('.drop').setAttribute('y2', String(Math.max(6, 192 - y)));
      g.querySelector('.when').dataset.at = p.at;
      spots.push({ g, p, x, y });
    }
    for (const g of [...layer.children]) if (!keep.has(g.dataset.name)) g.remove();
    profileLabels(spots, next);
    countdowns(Date.now() / 1000);
  }
  // Each plane's name (and over the next to land, its countdown) goes where it
  // is clear: above the plane, to its right or left, or below; never over the
  // title, another name or another plane. Two planes nose to tail a mile out
  // cannot both have a name: the one further out goes without.
  const PROFILE_TITLE = [0, 0, 360, 28], PROFILE_FLOOR = 188;
  function profileLabels(spots, next) {
    const area = (r, t) => Math.max(0, Math.min(r[2], t[2]) - Math.max(r[0], t[0])) * Math.max(0, Math.min(r[3], t[3]) - Math.max(r[1], t[1]));
    const words = [PROFILE_TITLE];
    const bodies = spots.flatMap(({ x, y }) => [[x - 18, y - 10, x + 26, y + 8], [x - 1, y + 6, x + 1, 192]]);   // the plane, its drop line
    const ordered = [...spots].sort((a, b) => (b.p === next) - (a.p === next) || a.x - b.x);
    for (const { g, p, x, y } of ordered) {
      const lead = p === next, w = Math.max(p.name.length * 9.6, lead ? 88 : 0);
      // [anchor, dx, name baseline, countdown baseline]
      const options = [['middle', 0, -16, -36], lead ? ['start', 28, 14, -4] : ['start', 28, 5, 0],
        lead ? ['end', -22, 14, -4] : ['end', -22, 5, 0], ['middle', 0, -34, -54], ['middle', 0, 26, 46]];
      const box = ([anchor, dx, cs, when]) => {
        const left = anchor === 'middle' ? x + dx - w / 2 : anchor === 'start' ? x + dx : x + dx - w;
        return [left, y + Math.min(cs - 12, lead ? when - 16 : Infinity), left + w, y + Math.max(cs + 3, lead ? when + 4 : -Infinity)];
      };
      const score = (o) => {
        const r = box(o), out = r[0] < 0 || r[2] > 540 || r[1] < 0 || r[3] > PROFILE_FLOOR ? 1e6 : 0;
        return { r, all: words.reduce((n, t) => n + area(r, t), 0) * 10 + out + bodies.reduce((n, t) => n + area(r, t), 0) };
      };
      const [o, s] = options.map((o) => [o, score(o)]).sort((a, b) => a[1].all - b[1].all)[0];
      const cs = g.querySelector('.cs'), when = g.querySelector('.when');
      for (const [el, baseline] of [[cs, o[2]], [when, o[3]]]) {
        el.setAttribute('text-anchor', o[0]);
        el.setAttribute('x', String(o[1]));
        el.setAttribute('y', String(baseline));
      }
      // Only the next to land must keep its name; any other with nowhere clear goes without.
      const shown = lead || s.all === 0;
      cs.style.display = shown ? '' : 'none';
      g.dataset.label = shown ? s.r.map(Math.round).join(',') : '';
      if (shown) words.push(s.r);
    }
  }
  // How far out along the approach: from the airport out the way they come
  // in, below 0 once past it. (Distance alone counted a plane that had flown
  // on over the runway as back out on its way in.)
  function alongKm(lat, lon, s) {
    const line = (s.lines || []).find((l) => l.tone === 'air' && (l.points || []).length > 1);
    if (!line) return kmTo(lat, lon, s);
    const [[lat0, lon0], [lat1, lon1]] = line.points, cos = Math.cos((lat0 * Math.PI) / 180);
    const ux = (lon1 - lon0) * cos, uy = lat1 - lat0, len = Math.hypot(ux, uy) || 1;
    return (((lon - lon0) * cos * ux + (lat - lat0) * uy) / len) * 111.2;
  }
  // Each reading moves the planes along: distance out and height, live. One
  // past the airport has come down (or gone round): it is not moved back out.
  function profileRows(rows) {
    if (!scene || scene.chart !== 'approach' || !scene.profile) return;
    const names = new Set(scene.profile.planes.map((p) => p.name));
    for (const r of rows) {
      const name = r[0] === 'a' && String(r[5] || '').trim();
      if (!name || !names.has(name) || typeof r[6] !== 'number') continue;
      const out = alongKm(r[1], r[2], scene);
      if (out >= -0.5) profileLive.set(name, [Math.max(0, out), r[6]]);
    }
    updateProfile(scene);
  }

  // --- a plane's journey: from and to, a bar with the plane along it, miles
  // flown and to go and when it lands, and (climbing or coming down) its height
  // these last minutes. The plane moves along the bar with each live reading.
  const gcKm = (lat1, lon1, lat2, lon2) => {
    const r = Math.PI / 180, dp = (lat2 - lat1) * r, dl = (lon2 - lon1) * r;
    const h = Math.sin(dp / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dl / 2) ** 2;
    return 2 * 6371 * Math.asin(Math.sqrt(h));
  };
  const miles = (n) => `${Math.round(n).toLocaleString('en-GB')} mi`;
  function journeyNow(j, lat, lon, kt) {
    const flown = lat === undefined ? j.flown_mi : gcKm(j.from.lat, j.from.lon, lat, lon) / 1.609344;
    const toGo = lat === undefined ? j.to_go_mi : gcKm(lat, lon, j.to.lat, j.to.lon) / 1.609344;
    const share = Math.max(0, Math.min(1, flown / ((flown + toGo) || 1)));
    let lands = '';
    if (toGo < 15) lands = 'Landing soon';
    else if (kt >= 120) {
      const at = new Date(Date.now() + (toGo * 1.609344) / (kt * 1.852) * 3600e3);
      lands = `Lands about ${at.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' })}`;
    }
    return { flown, toGo, share, lands };
  }
  // The two airports' names share one line: a short one leaves the other the
  // room it needs ("Cincinnati Northern Kentucky" opposite "Brussels" was cut
  // to "Cincinnati Northern Kentu…"), "Airport" is left off, and a name still
  // too long is cut at a word.
  function endNames(a, b, room = 52) {
    const tidy = (t) => String(t || '').replace(/\s+(International\s+)?Airport$/i, '').trim();
    const fit = (t, n) => {
      if (t.length <= n) return t;
      const cut = t.slice(0, n - 1), at = cut.lastIndexOf(' ');
      return `${(at > n / 2 ? cut.slice(0, at) : cut).replace(/[\s,/-]+$/, '')}…`;
    };
    const [x, y] = [tidy(a), tidy(b)], half = Math.floor(room / 2);
    return [fit(x, Math.max(half, room - Math.min(y.length, half))), fit(y, Math.max(half, room - Math.min(x.length, half)))];
  }
  function drawJourney(s) {
    const box = $('card-chart'), j = s.journey;
    const ends = endNames(j.from.name, j.to.name);
    const heights = j.heights || [];
    const tall = heights.length >= 3 ? 262 : 192;
    box.setAttribute('viewBox', `0 0 540 ${tall}`);
    let chart = '';
    if (heights.length >= 3) {
      const lo = Math.min(...heights), hi = Math.max(...heights), span = hi - lo || 1;
      const pts = heights.map((h, i) => [i / (heights.length - 1) * 540, 254 - (h - lo) / span * 40]);
      const line = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
      const way = heights[heights.length - 1] > heights[0] ? 'CLIMBING' : 'COMING DOWN';
      chart = `<g class="j-heights"><text x="0" y="200" font-size="14" fill="#5d6b80" font-weight="800" letter-spacing="1">${way} · THE LAST FEW MINUTES</text>
        <text x="540" y="200" font-size="15" fill="#5d6b80" font-weight="800" text-anchor="end">${Math.round(heights[0]).toLocaleString('en-GB')} → ${Math.round(heights[heights.length - 1]).toLocaleString('en-GB')} ft</text>
        <polygon points="0,256 ${line} 540,256" fill="rgba(26,86,219,.12)"/><polyline points="${line}" fill="none" stroke="#1a56db" stroke-width="3" stroke-linejoin="round"/></g>`;
    }
    box.innerHTML = `<text x="0" y="20" font-size="16" fill="#5d6b80" font-weight="800" letter-spacing="1">THE JOURNEY · LIVE</text>
      <text class="j-code" x="0" y="70">${esc(j.from.code || '')}</text><text class="j-code" x="540" y="70" text-anchor="end">${esc(j.to.code || '')}</text>
      <text class="j-name" x="0" y="94">${esc(ends[0])}</text><text class="j-name" x="540" y="94" text-anchor="end">${esc(ends[1])}</text>
      <line x1="6" x2="534" y1="126" y2="126" stroke="#e3e8ef" stroke-width="10" stroke-linecap="round"/>
      <rect class="j-flown" x="1" y="121" height="10" rx="5" width="10" fill="#1a56db"/>
      <g class="j-plane"><circle r="19" fill="#fff" stroke="#1a56db" stroke-width="3"/><g transform="rotate(90) translate(-12 -12)"><path fill="#1a56db" d="M12 1.5c.9 0 1.5 1 1.5 2.3V9l8 4.6v2.1l-8-2.4v5.2l2.6 2v1.7L12 21l-4.1 1.2v-1.7l2.6-2v-5.2l-8 2.4v-2.1l8-4.6V3.8c0-1.3.6-2.3 1.5-2.3z"/></g></g>
      <text class="j-miles" x="0" y="172"></text><text class="j-lands" x="540" y="172" text-anchor="end"></text>${chart}`;
    box.classList.toggle('has-heights', heights.length >= 3);
    updateJourney(s);
  }
  function updateJourney(s, lat, lon, kt = s.journey.speed_kt) {
    const box = $('card-chart');
    if (!box.classList.contains('journey')) return;
    const now = journeyNow(s.journey, lat, lon, kt);
    const x = 6 + now.share * 528;
    box.querySelector('.j-flown').style.width = `${Math.max(10, x + 5).toFixed(1)}px`;
    box.querySelector('.j-plane').style.transform = `translate(${Math.max(19, Math.min(521, x)).toFixed(1)}px, 126px)`;
    box.querySelector('.j-miles').innerHTML = `<tspan font-weight="900">${miles(now.flown)}</tspan> flown · <tspan font-weight="900">${miles(now.toGo)}</tspan> to go`;
    box.querySelector('.j-lands').textContent = now.lands;
  }
  // Each reading of the plane moves it along its journey.
  function journeyRows(rows) {
    if (!scene || scene.chart !== 'journey' || !scene.journey || !scene.journey.callsign) return;
    const r = rows.find((x) => x[0] === 'a' && String(x[5] || '').trim() === scene.journey.callsign);
    if (r) updateJourney(scene, r[1], r[2], typeof r[7] === 'number' ? r[7] : scene.journey.speed_kt);
  }
  // A card too tall for the screen drops the height chart before anything else.
  function journeyShorter() {
    const box = $('card-chart');
    if (!box.classList.contains('has-heights')) return false;
    box.classList.remove('has-heights');
    box.setAttribute('viewBox', '0 0 540 192');
    return true;
  }

  function cardChart(s) {
    const box = $('card-chart');
    const hist = steady(s.chart === 'punctuality' && todays().length >= 2 ? todays() : history());
    cardBars(s);
    box.setAttribute('viewBox', '0 0 540 240');
    box.classList.remove('journey', 'has-heights');
    if (s.chart === 'journey' && s.journey && s.journey.from && s.journey.to) {
      box.removeAttribute('hidden');
      box.classList.remove('profile');
      box.classList.add('journey');
      drawJourney(s);
      return;
    }
    if (s.chart === 'approach' && s.profile && s.profile.planes.length) {
      box.removeAttribute('hidden');
      box.classList.add('profile');
      drawProfile(s);
      return;
    }
    box.classList.remove('profile');
    if (s.chart === 'sparks') cardSparks(hist);
    const line = LINES[s.chart];
    const off = !(s.chart === 'ring' && s.ring) && !(line && hist.length >= 2);
    box.toggleAttribute('hidden', off);           // an <svg> has no .hidden property
    if (off) return;
    if (s.chart === 'ring') { cardRing(box, s.ring); return; }
    const values = hist.map((h) => h[line.field]);
    const lo = line.unit === '%' ? Math.max(0, Math.floor((Math.min(...values) - 5) / 5) * 5) : 0;
    const hi = line.unit === '%' ? 100 : Math.ceil(Math.max(...values) * 1.1 / 50) * 50 || 1;
    const x = xByTime(hist, 40, 490), y = (v) => 210 - (v - lo) / (hi - lo) * 190;
    const pts = hist.map((h) => [x(h), y(h[line.field])]);
    const grid = [lo, Math.round((lo + hi) / 2), hi].map((v) => `<line x1="40" x2="530" y1="${y(v)}" y2="${y(v)}" stroke="#e3e8ef"/><text x="0" y="${y(v) + 5}" font-size="15" fill="#5d6b80">${fmt(v, line.unit)}</text>`).join('');
    const fair = counted(hist, line);
    const best = fair.reduce((a, i) => (values[i] > values[a] ? i : a), fair[0]);
    const worst = fair.reduce((a, i) => (values[i] < values[a] ? i : a), fair[0]);
    const at = (i) => when(hist[i].t);
    box.innerHTML = `${grid}${chartLine(hist, pts, 210, line, 4)}
      <text x="40" y="236" font-size="15" fill="#5d6b80">${at(0)}</text><text x="530" y="236" font-size="15" fill="#5d6b80" text-anchor="end">now</text>`;
    $('stats').innerHTML = [[fmt(values[values.length - 1], line.unit), `${line.what} now`],
      [fmt(values[best], line.unit), `${line.unit === '%' ? 'best' : 'busiest'}, ${at(best)}`],
      [fmt(values[worst], line.unit), `${line.unit === '%' ? 'worst' : 'quietest'}, ${at(worst)}`]].map(([v, l]) => `<div class="stat"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join('');
  }

  let tagRects = [];   // where the scene's own tags sit, in map pixels
  function marks(s) {
    markLayer.clearLayers();
    tagRects = [];
    ring = null;
    // Each problem pulses, glows and carries its road's number, over the
    // live buses: a road scene is never a few thin squiggles on a dark map.
    // Tags take turns above and below their point: a queue of planes on one
    // approach is a straight line, and tags all on one side run into each other.
    const make = (ll, label, tone, below, west) => L.marker(ll, { interactive: false, keyboard: false, zIndexOffset: 500,
      icon: L.divIcon({ className: '', html: `<span class="road-tag ${tone}${below ? ' below' : ''}${west ? ' west' : ''}">${esc(label)}</span>`, iconSize: [0, 0], iconAnchor: [0, 0] }) }).addTo(markLayer);
    // A tag that lands on another goes to the other side of its point, or is
    // left off: two A380s over London had their tags one on top of the other.
    // Each one placed is kept in tagRects, for the planes' and trains' tags to keep clear of.
    const tag = (ll, label, tone, below, west) => {
      if (!label) return null;
      for (const side of [below, !below]) {
        const m = make(ll, label, tone, side, west), el = m.getElement() && m.getElement().firstElementChild;
        const r = el ? rectOf(el) : null;
        if (!r || !tagRects.some((t) => overlaps(r, t))) { if (r) tagRects.push(r); return m; }
        markLayer.removeLayer(m);
      }
      return null;
    };
    let turn = 0;
    for (const m of s.marks || []) {
      if (m.pin) {                    // a camera: its number, the one on its clip in the card
        const at = map.latLngToContainerPoint([m.lat, m.lon]);
        L.marker([m.lat, m.lon], { interactive: false, keyboard: false, zIndexOffset: 600,
          icon: L.divIcon({ className: '', html: `<div class="cam-pin">${esc(m.pin)}</div>`, iconSize: [44, 44], iconAnchor: [22, 22] }) }).addTo(markLayer);
        tagRects.push([at.x - 24, at.y - 24, at.x + 24, at.y + 24]);
        continue;
      }
      // An arriving plane is labelled by its own data block, which moves with
      // it: a ring left where it was would sit over the planes behind it.
      if (m.tone === 'air' && ATC_ZOOM <= (s.zoom || 0)) continue;
      const tone = ['bad', 'mil', 'air', 'place', 'rare'].includes(m.tone) ? m.tone : 'late';
      L.marker([m.lat, m.lon], { interactive: false, keyboard: false,
        icon: L.divIcon({ className: '', html: `<div class="road-pulse ${tone}"><i></i></div>`, iconSize: [60, 60], iconAnchor: [30, 30] }) }).addTo(markLayer);
      tag([m.lat, m.lon], m.label, tone, (turn++ % 2) === 1);
    }
    for (const line of s.lines || []) {
      const pts = line.points || [];
      if (pts.length < 2) continue;
      const tone = line.tone || (line.colour === '#d7372f' ? 'bad' : 'late');
      if (line.tone === 'air') {
        // A final approach is a path, not a thing: a line of dots flowing in
        // to the runway, the way the planes on it are going.
        L.polyline(pts, { renderer: markSvg, color: '#fff', weight: 9, opacity: 0.22, lineCap: 'round', interactive: false }).addTo(markLayer);
        L.polyline(pts, { renderer: markSvg, className: 'approach-flow', color: line.colour, weight: 5, opacity: 1, dashArray: '2 16',
          lineCap: 'round', interactive: false }).addTo(markLayer);
        // At the runway, on the side away from the planes; if a card is
        // there, the other side. Remembered, so no data block goes over it.
        const at = map.latLngToContainerPoint(pts[0]), w = String(line.label || '').length * 11.5 + 26, h = 36;
        const rect = (west) => (west ? [at.x - 14 - w, at.y + 14, at.x - 14, at.y + 14 + h] : [at.x + 14, at.y + 14, at.x + 14 + w, at.y + 14 + h]);
        const hits = (r) => panels().some((t) => r[0] < t[2] && t[0] < r[2] && r[1] < t[3] && t[1] < r[3]) || r[0] < 0 || r[2] > map.getSize().x;
        let west = pts[1][1] > pts[0][1];
        if (hits(rect(west)) && !hits(rect(!west))) west = !west;
        if (!tag(pts[0], line.label, tone, true, west)) tagRects.push(rect(west));

        continue;
      }
      L.polyline(pts, { renderer: markSvg, className: 'road-glow', color: line.colour, weight: 24, opacity: 0.35,
        lineCap: 'round', interactive: false }).addTo(markLayer);
      L.polyline(pts, { renderer: markSvg, color: '#fff', weight: 12, opacity: 0.85, lineCap: 'round', interactive: false }).addTo(markLayer);
      L.polyline(pts, { renderer: markSvg, color: line.colour, weight: 7, opacity: 1, lineCap: 'round', interactive: false }).addTo(markLayer);
      tag(pts[Math.floor(pts.length / 2)], line.label, tone);
    }
    if (s.kind === 'planes' || ((s.kind === 'special' || s.kind === 'rare') && s.follow)) {
      ring = L.marker([s.lat, s.lon], { icon: L.divIcon({ className: '', html: '<div class="focus-ring"></div>', iconSize: [90, 90], iconAnchor: [45, 45] }),
        interactive: false }).addTo(markLayer);
    }
  }

  // The clear map sits between the widgets (left) and the scene card (right),
  // about 100 px left of the screen's middle: aim there, not at the middle.
  // For Shorts it is the top half, above the card: aim 380 px above the middle
  // (the vertical live stream's raised card leaves a little less: 420 px).
  const CLEAR_SHIFT = VLIVE ? [0, 420] : SHORTS ? [0, 380] : [100, 0];
  const CLEAR = VLIVE ? L.point(80, H - 480) : SHORTS ? L.point(80, H - 660) : L.point(1920 - 820 + 120, 1080 - 800 + 140);
  function framing(s) {
    let target = L.latLng(s.lat, s.lon), zoom = s.zoom;
    // The map is the backdrop: show the region, or close enough to see the
    // ringed spot in its valley or city.
    if (s.kind === 'fact' && !s.stay && !(s.lines || []).length) zoom = Math.min(zoom, (s.marks || []).length ? 10.6 : 8.6);   // a drawn line sets its own view
    // A road closure with its stretch drawn: frame the whole stretch (its
    // own, not the trouble nearby, which may be off to one side).
    const stretch = (s.lines || []).filter((l) => l.own).flatMap((l) => l.points || []);
    if ((s.cameras || []).length > 1) {      // every camera's pin in the clear part of the map
      const bounds = L.latLngBounds(s.cameras.map((c) => [c.lat, c.lon]));
      zoom = Math.min(s.zoom, map.getBoundsZoom(bounds, false, CLEAR) - 0.2);
      target = bounds.getCenter();
    } else if (s.road && stretch.length > 1) {
      const bounds = L.latLngBounds([target, ...stretch]);
      zoom = Math.max(8, Math.min(s.zoom, map.getBoundsZoom(bounds, false, CLEAR) - 0.3));
      target = bounds.getCenter();
    } else if (s.anchor) {
      const bounds = L.latLngBounds([target, [s.anchor.lat, s.anchor.lon]]);
      zoom = Math.min(s.zoom, map.getBoundsZoom(bounds, false, CLEAR));
      target = bounds.getCenter();
    }
    const shifted = map.unproject(map.project(target, zoom).add(CLEAR_SHIFT), zoom);
    return [shifted, zoom];
  }

  // London live: six traffic cameras at once, each numbered as its pin on the
  // map. The still is there first; TfL's clip (ten seconds of the same view)
  // takes over once it is playing, and where it cannot, the still stays. The
  // last wall's clips are let go: a screen left on for days must not keep them.
  function cameraWall(s) {
    const box = $('cams'), cams = s.cameras || [];
    box.querySelectorAll('video').forEach((v) => { v.pause(); v.removeAttribute('src'); v.load(); });
    box.hidden = !cams.length;
    const t = Math.floor(Date.now() / 120000);
    box.innerHTML = cams.map((c, i) => `<figure><img src="${esc(c.url)}?t=${t}" alt="">${c.video ? `<video src="${esc(c.video)}?t=${t}" muted loop playsinline preload="auto"></video>` : ''}<figcaption><b>${i + 1}</b>${esc(c.name)}</figcaption></figure>`).join('');
    box.querySelectorAll('video').forEach((v) => {
      v.muted = true;
      v.addEventListener('playing', () => v.classList.add('on'), { once: true });
      Promise.resolve(v.play()).catch(() => {});
    });
  }

  function photo(s) {
    const figure = $('photo');
    figure.hidden = true;
    if (s.camera) {               // a live TfL camera: the picture itself, refreshed every few minutes
      const img = $('photo-img');
      img.onload = () => { if (scene === s) { figure.hidden = false; fitCard(); } };
      img.src = `${s.camera.url}?t=${Math.floor(Date.now() / 120000)}`;
      $('photo-credit').textContent = `${s.camera.name ? s.camera.name + ' · ' : ''}Live · ${s.camera.credit}`;
      return;
    }
    const url = s.kind === 'planes' && s.photo ? `/api/tv/photo/${encodeURIComponent(s.photo)}`
      : s.kind === 'fact' && s.place_photo ? `/api/tv/place-photo/${encodeURIComponent(s.place_photo)}` : null;
    if (!url) return;
    fetch(url).then((r) => r.json()).then((p) => {
      if (!p.ok || scene !== s) return;
      const img = $('photo-img');
      img.onload = () => { if (scene === s) { figure.hidden = false; fitCard(); } };
      img.src = p.url;
      $('photo-credit').textContent = (p.type_photo ? 'Same type of aircraft · ' : '') + p.credit;
    }).catch(() => {});
  }

  // A two-note chime for a breaking moment, with ?sound=on.
  let audio = null;
  function chime() {
    if (SOUND) tones([[880, 0], [1320, 0.18]]);
  }
  function tones(notes) {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      if (audio.state === 'suspended') audio.resume();
      const t = audio.currentTime;
      notes.forEach(([freq, delay]) => {
        const osc = audio.createOscillator(), gain = audio.createGain();
        osc.type = 'sine'; osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, t + delay);
        gain.gain.exponentialRampToValueAtTime(0.25, t + delay + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, t + delay + 0.5);
        osc.connect(gain).connect(audio.destination);
        osc.start(t + delay); osc.stop(t + delay + 0.55);
      });
    } catch (_) { /* no sound on this machine */ }
  }

  // --- a breaking story's takeover: a red band across the screen and a sting
  // while the camera flies there, then the card. Once per story; not in a
  // one-kind recording or a Short.
  const TAKEOVER_MS = 3200;
  const tookOver = new Set();
  let takeoverTimer = null;
  function takeover(s) {
    if (KINDS.size || (SHORTS && !VLIVE) || tookOver.has(s.key)) return;
    tookOver.add(s.key);
    const box = $('takeover');
    $('takeover-title').textContent = s.breaking;
    $('takeover-where').textContent = s.place && !String(s.breaking).includes(s.place) ? s.place : '';
    box.hidden = false;
    box.classList.remove('run');
    void box.offsetWidth;                       // start the animation again from the top
    box.classList.add('run');
    if (SOUND) tones([[587, 0], [784, 0.14], [1175, 0.3], [1568, 0.46]]);
    clearTimeout(takeoverTimer);
    takeoverTimer = setTimeout(() => { box.hidden = true; box.classList.remove('run'); }, TAKEOVER_MS);
  }

  // The old card has faded in half a second; the map sets off then.
  const CARD_OUT_MS = 500;
  let switching = false, ahead = null;
  function nextScene() {
    switching = true;
    if (SELF_CARE && canFreshen() && freshReason()) {   // a new version, or the daily fresh start: between two stories
      freshen(freshReason()).then((went) => { if (!went) nextScene(); });
      return;
    }
    const s = pick();
    if (!s) { switching = false; sceneTimer = setTimeout(nextScene, 3000); return; }
    recent = [...recent, s.key].slice(-8);
    scene = s;
    drawAsks();
    if (s.breaking && !seenBreaking.has(s.key)) takeover(s);
    $('scene').classList.add('out');
    setTimeout(() => {
      // The old dots stay until the new ones arrive: never a bare map.
      layers = s.layers || 'ta';
      railShown(!s.road);
      markLayer.clearLayers();
      // The card slides in as the map arrives, not once it has stopped: no
      // long empty stretch on the right between one story and the next.
      let revealed = false;
      const reveal = () => {
        if (revealed || scene !== s) return;
        revealed = true;
        fillCard(s);
        photo(s);
        $('scene').classList.remove('out');
        sceneStart = sceneAt = performance.now();
        curtain(false);
        sceneLength = (s.seconds || (s.news ? NEWS_SECONDS : SCENE_SECONDS)) * 1000;
        sceneTimer = setTimeout(nextScene, sceneLength);
      };
      let shown = false;
      const show = () => {
        if (shown) return;
        shown = true;
        legend(s.kind === 'race' ? 'race' : s.road && !s.card ? `roads${layers === 'x' ? '' : layers}` : layers);
        if (s.breaking && !seenBreaking.has(s.key) && !tookOver.has(s.key)) chime();   // (a takeover had its own sting)
        if (s.breaking) seenBreaking.set(s.key, Date.now());
        switching = false;
        marks(s);
        showRain(Boolean(s.rain));
        drawSun();
        approaching = new Map(); landed = new Set();
        trailPlanes = [];
        planesPlaced = false;
        dotsVisible(true);
        // The positions fetched while flying: on screen the moment it lands.
        const early = ahead && ahead.key === s.key && layers !== 'x' ? ahead.rows : null;
        ahead = null;
        if (early) {
          const seq = ++posSeq;
          early.then((rows) => { if (seq !== posSeq) return; if (rows) applyRows(rows); else loadPositions(); });
        } else loadPositions();
        reveal();
        // Once the map and card have settled, place the data blocks again from
        // the same positions: placed while it landed, one could sit under the card.
        setTimeout(() => { if (scene === s && lastPlanes && map.getZoom() >= ATC_ZOOM) drawPlanes(lastPlanes); }, 1500);
      };
      // A fact about the whole country needs no zoom when the map already
      // shows the country; after a close-up (one town) it zooms back out.
      if (s.stay && map.getZoom() <= 7.5) { show(); return; }
      map.once('moveend', show);
      const [centre, zoom] = framing(s);
      dotsVisible(false);
      try {                       // the railway lines and the planes for where it is going, ready when it lands
        const half = map.getSize().divideBy(2), c = map.project(centre, zoom);
        const target = L.latLngBounds(map.unproject(c.subtract(half), zoom), map.unproject(c.add(half), zoom));
        railDetailFor(target, zoom);
        if (layers !== 'x') {
          ahead = { key: s.key, rows: fetchRows(target.pad(0.1), layers, landingAt(s)).catch(() => null) };
          // The queue as it is now, before the card comes on (or on the card, if it was first).
          approaching = new Map(); landed = new Set();
          ahead.rows.then((rows) => { if (rows && scene === s && queueNow(s, rows)) fillCard(s); });
        }
      } catch (_) { /* fetched on landing instead */ }
      // A short hop is quick, across the country takes longer: never a long
      // slow drift to somewhere next door.
      const km = map.distance(map.getCenter(), centre) / 1000;
      const duration = Math.min(4, Math.max(1.8, 1.4 + km / 300 + Math.abs(map.getZoom() - zoom) * 0.12));
      map.flyTo(centre, zoom, { duration, easeLinearity: 0.2 });
      setTimeout(reveal, duration * 400);       // under halfway there: in place as the map settles
      setTimeout(show, duration * 1000 + 800);   // flying to where it already is may not end with a "moveend"
    }, CARD_OUT_MS);
  }
  function progress(t) {
    $('progress').style.width = `${Math.min(100, 100 * (t - sceneStart) / sceneLength)}%`;
    requestAnimationFrame(progress);
  }
  requestAnimationFrame(progress);

  // --- the national strip and the headlines
  function national() {
    const n = feed && feed.national;
    if (!n) return;
    $('national-text').textContent = `${n.trains.toLocaleString('en-GB')} trains · ${n.on_time ?? '–'}% on time · ${n.aircraft.toLocaleString('en-GB')} aircraft`;
  }
  // The news bar: one line that scrolls along, National Rail's incidents
  // first. The track holds the items twice and slides by half its width, so
  // it loops without a gap; new items go in at the end of a loop, never mid-way.
  const TICKER_PX_PER_SECOND = 85;
  let tickerKey = '';
  function newsItems() {
    const items = (feed && feed.news) || [];
    return items.length ? items : ((feed && feed.headlines) || []).map((text) => ({ tag: '', text }));
  }
  function buildTicker(force) {
    const items = newsItems();
    const key = JSON.stringify(items);
    if (!items.length || (key === tickerKey && !force)) return;
    tickerKey = key;
    const html = items.map((i) => `<span class="news-item">${i.tag ? `<b class="news-tag ${esc(i.tag.toLowerCase())}">${esc(i.tag)}</b>` : ''}${esc(i.text)}</span>`).join('');
    const track = $('ticker');
    track.innerHTML = html + html;
    track.style.animationDuration = `${Math.max(20, track.scrollWidth / 2 / TICKER_PX_PER_SECOND).toFixed(1)}s`;
    track.style.animationName = 'none';
    void track.offsetWidth;                 // restart from the beginning with the new items
    track.style.animationName = '';
  }
  $('ticker').addEventListener('animationiteration', () => buildTicker());
  function nextHeadline() { if (!tickerKey) buildTicker(); }

  // Breaking alerts: a serious new rail incident (the server marks it
  // `alert`) slides up over the bottom bar in red for a while, then the
  // ticker carries on. Each is shown once; a reload of the same tab
  // remembers what it has shown, so pressing F5 does not repeat them.
  const ALERT_SECONDS = 16, ALERT_GAP_SECONDS = 2;
  const alertQueue = [];
  let alertShowing = false;
  const alertSeen = (() => { try { return new Set(JSON.parse(sessionStorage.getItem('tv-alerts') || '[]')); } catch (e) { return new Set(); } })();
  function queueAlerts() {
    if (KINDS.size || (SHORTS && !VLIVE)) return;        // not in a one-kind recording or a Short (a vertical live stream, yes)
    for (const item of (feed && feed.news) || []) {
      if (!item.alert || alertSeen.has(item.text)) continue;
      alertSeen.add(item.text);
      alertQueue.push(item);
    }
    try { sessionStorage.setItem('tv-alerts', JSON.stringify([...alertSeen].slice(-50))); } catch (e) { /* private window: fine */ }
    showAlert();
  }
  function showAlert() {
    if (alertShowing || !alertQueue.length) return;
    const item = alertQueue.shift(), box = $('alert');
    alertShowing = true;
    if (VLIVE) box.style.top = `${belowPanels(380)}px`;
    $('alert-kind').textContent = item.tag === 'RAIL' ? 'National Rail · just in' : `${item.tag.toLowerCase()} · just in`;
    $('alert-text').textContent = item.text;
    box.hidden = false;
    void box.offsetWidth;
    box.classList.add('show');
    if (!SHORTS) {                                 // the chat and its requests step up above the alert while it shows
      $('stage').style.setProperty('--lift', `${Math.max(0, H - 116 + 12 - box.offsetTop)}px`);
      $('stage').classList.add('alerting');
    }
    setTimeout(() => {
      box.classList.remove('show');
      $('stage').classList.remove('alerting');
      setTimeout(() => { box.hidden = true; alertShowing = false; setTimeout(showAlert, ALERT_GAP_SECONDS * 1000); }, 600);
    }, ALERT_SECONDS * 1000);
  }

  // --- the chat's requests: each on the list the moment the server takes it
  // ("Up next"), "On now" while it is on, gone once this screen has shown it;
  // one that found nothing says so for a minute, so nobody is left wondering.
  function drawAsks() {
    const box = $('asks');
    const rows = (!KINDS.size && (!SHORTS || VLIVE) && feed && feed.asks) || [];
    let waiting = 0;
    // A tour's stops are request:{id}:2, :3 and on: its row is "On now" through all of them.
    const onNow = (r) => Boolean(scene && (scene.key === r.key || scene.key.startsWith(`${r.key}:`)));
    const html = rows.filter((r) => r.note || !shownAt.has(r.key) || onNow(r)).slice(0, 4).map((r) => {
      const on = onNow(r);
      const tail = r.note ? `<small>Sorry, ${esc(r.note)}</small>`
        : on ? '<em>On now</em>' : `<em>${waiting++ ? 'Waiting' : 'Up next'}</em>`;
      return `<div class="ask${r.note ? ' missed' : on ? ' on' : ''}"><b>${esc(r.name)}</b><code>${esc(r.ask)}</code>${tail}</div>`;
    }).join('');
    $('asks-list').innerHTML = html;
    box.hidden = !html;
    if (VLIVE) {
      const invite = $('invite');
      box.style.top = `${invite.hidden ? 244 : invite.offsetTop + invite.offsetHeight + 12}px`;
    } else if (!SHORTS) {
      $('chat').style.bottom = box.hidden ? '' : `${116 + box.offsetHeight + 12}px`;   // the chat stacks above it
    }
    if (VLIVE && alertShowing) $('alert').style.top = `${belowPanels(380)}px`;   // a list that grew under an alert pushes it down
  }
  // The vertical stream stacks its top panels (the invite, the chat's
  // requests): an alert or a touchdown goes below them, never over them.
  function belowPanels(top) {
    for (const id of ['invite', 'asks']) {
      const el = $(id);
      if (!el.hidden && el.offsetHeight) top = Math.max(top, el.offsetTop + el.offsetHeight + 16);
    }
    return top;
  }

  // Who's running the trains: a colour each, the same in the bar and the list.
  // Eight companies by name, each its own colour; the rest together in grey.
  const SHARE_COLOURS = ['#1a56db', '#129b55', '#d98a00', '#c026d3', '#0e7490', '#e11d48', '#65a30d', '#7c3aed'];
  const OTHERS_COLOUR = '#9aa8bb';
  // The names people use, short enough for the list: "Great Western Rail…" was cut off.
  const SHORT_NAMES = { 'Great Western Railway': 'GWR', 'South Western Railway': 'South Western', 'East Midlands Railway': 'East Midlands',
    'West Midlands Trains': 'West Midlands', 'TransPennine Express': 'TransPennine', 'Greater Thameslink Railway': 'Thameslink',
    'Govia Thameslink Railway': 'Thameslink', 'Transport for Wales': 'TfW Rail', 'London Overground': 'Overground' };
  function widgets() {
    const w = feed && feed.widgets;
    if (!w) return;
    drawTop();
    const share = w.share || { total: 0, parts: [] };
    $('w-share-total').textContent = (share.total || 0).toLocaleString('en-GB');
    const parts = share.parts || [];
    const colour = (p, i) => (p.operator === 'Others' ? OTHERS_COLOUR : SHARE_COLOURS[i % SHARE_COLOURS.length]);
    $('w-share-bar').innerHTML = parts.map((p, i) => `<i style="flex:${p.trains} 1 0;background:${colour(p, i)}" title="${esc(p.operator)}"></i>`).join('');
    $('w-share').innerHTML = parts.map((p, i) => {
      const note = p.operator === 'Others' ? `${p.companies || 'other'} more`
        : typeof p.on_time === 'number' ? `${p.on_time}% on time` : '';
      return `<div class="sh"><i style="background:${colour(p, i)}"></i><span>${esc(SHORT_NAMES[p.operator] || p.operator)}</span><small>${esc(note)}</small><b>${p.trains.toLocaleString('en-GB')} · ${p.share}%</b></div>`;
    }).join('');
    const freight = w.freight || { moving: 0, rows: [] };
    $('w-freight-moving').textContent = (freight.moving || 0).toLocaleString('en-GB');
    $('w-freight').innerHTML = (freight.rows || []).map((f) => `<div class="fr"><div class="fr-top"><code>${esc(f.headcode)}</code><span>${esc(f.from)} → ${esc(f.to)}</span></div>`
      + `<div class="fr-track"><i style="width:${Math.max(2, Math.min(98, f.along))}%"></i></div>`
      + `<small>${f.along}% of the way${f.miles ? ` · ${f.miles.toLocaleString('en-GB')} miles in all` : ''}${f.operator ? ` · ${esc(f.operator)}` : ''}</small></div>`).join('');
    const sky = w.sky || {};
    $('w-up').textContent = (sky.up || 0).toLocaleString('en-GB');
    $('w-mil').textContent = sky.military ? `${sky.military} military` : '';
    $('w-sky').innerHTML = (sky.rows || []).map((r) => `<div class="r"><span>${esc(r.label)}<small>${esc(r.detail)}</small></span><b${typeof r.at === 'number' ? ` data-at="${r.at}"` : ''}>${esc(r.value)}</b></div>`).join('');
    countdowns(Date.now() / 1000);
    const wx = w.weather || {};
    const rows = [
      ['Flood warnings', wx.flood_warnings ? `${wx.flood_warnings} in force` : 'None', wx.flood_alerts ? `${wx.flood_alerts} flood alerts too` : ''],
      ['Met Office warnings', wx.weather_warnings ? `${wx.weather_warnings} ${String(wx.worst_colour || '').toLowerCase()}`.trim() : 'None', ''],
      ['Raining now', `${wx.raining || 0} of ${wx.cities || 20} cities`, (wx.wet || []).length ? '' : wx.wettest ? `Wettest: ${wx.wettest.place}, ${wx.wettest.mm_h} mm/h` : ''],
      ...(wx.warmest && wx.coldest ? [['Warmest city', `${wx.warmest.temp_c}°C`, wx.warmest.place], ['Coldest city', `${wx.coldest.temp_c}°C`, wx.coldest.place]] : []),
    ];
    $('w-weather').innerHTML = rows.map(([k, v, d]) => `<div class="r"><span>${esc(k)}${d ? `<small>${esc(d)}</small>` : ''}</span><b>${esc(v)}</b></div>`).join('');
    // Where it is raining hardest: a bar each, in mm an hour.
    const wet = wx.wet || [];
    const hardest = Math.max(1, ...wet.map((x) => x.mm_h));
    $('w-wet-title').hidden = !wet.length;
    $('w-wet').innerHTML = wet.map((x) => `<div class="bar"><span>${esc(x.place)}</span><div class="track"><div class="fill" style="width:${Math.max(4, 100 * x.mm_h / hardest)}%;background:#0e7490"></div></div><b>${x.mm_h}</b></div>`).join('');

    const delays = w.delays || [];
    $('w-delays').innerHTML = delays.length
      ? delays.map((d) => `<div class="r"><span>${esc(d.train)}<small>${esc(d.operator)}</small></span><b class="bad">+${d.minutes} min</b></div>`).join('')
      : '<div class="r"><span>No train is 15 minutes late</span><b class="good">Good</b></div>';
    const st = w.stations || [];
    const most = Math.max(1, ...st.map((x) => x.trains));
    $('w-stations').innerHTML = st.map((x) => `<div class="bar"><span>${esc(x.station)}</span><div class="track"><div class="fill" style="width:${100 * x.trains / most}%;background:#1a56db"></div></div><b>${x.trains}</b></div>`).join('');
    const ap = w.airports || {};
    document.querySelector('.rpage[data-page="airports"]').dataset.title = `Airports · ${ap.since ? `since ${ap.since}` : 'last hour'}`;
    // Each airport's hour as a bar: landings, then take-offs, against the busiest.
    const aps = ap.rows || [];
    const busiest = Math.max(1, ...aps.map((a) => a.arr + a.dep));
    $('w-airports').innerHTML = aps.map((a) => `<div class="ap"><span>${esc(a.airport)}</span><div class="ap-track"><i class="arr" style="width:${100 * a.arr / busiest}%"></i><i class="dep" style="width:${100 * a.dep / busiest}%"></i></div><b>${a.arr} in · ${a.dep} out</b></div>`).join('');
    counters(w.counters);
    rotor(false);
  }

  // The panel under the graph: one at a time, a new one every few seconds,
  // a dot for each. A panel with nothing to say (no freight data) is skipped.
  const ROTOR_SECONDS = 12;
  let rotorAt = 0;
  function rotorPages() {
    const w = (feed && feed.widgets) || {};
    return [...document.querySelectorAll('.rpage')].filter((el) => {
      const name = el.dataset.page;
      if (name === 'share') return Boolean(w.share && (w.share.parts || []).length);
      if (name === 'freight') return Boolean(w.freight && (w.freight.rows || []).length);
      if (name === 'stations') return Boolean((w.stations || []).length);
      if (name === 'airports') return Boolean(w.airports && (w.airports.rows || []).length);
      return true;
    });
  }
  function rotor(advance) {
    const pages = rotorPages();
    if (!pages.length) return;
    const current = document.querySelector('.rpage.on');
    let i = Math.max(0, pages.indexOf(current));
    if (advance || !current || !pages.includes(current)) i = advance ? (i + 1) % pages.length : i;
    const page = pages[i];
    if (page !== current) {
      document.querySelectorAll('.rpage').forEach((el) => el.classList.toggle('on', el === page));
      rotorAt = performance.now();
    }
    $('w-rotor-title').textContent = page.dataset.title;
    $('w-pages').innerHTML = pages.map((el) => `<i${el === page ? ' class="on"' : ''}></i>`).join('');
    // A list only as long as its box: never a row cut in half at the bottom.
    // With two lists (the weather's rows, then its rain bars) the last gives way first.
    const card = $('w-rotor');
    page.style.setProperty('--spread', '0px');
    const lists = [...page.querySelectorAll('.bars, .mini, .share-list, .freight')].reverse();
    for (const list of lists) {
      while (list.children.length > 1 && card.scrollHeight > card.clientHeight + 1) list.lastElementChild.remove();
    }
    // Room left under a short list goes between its rows (a little each),
    // not left as an empty block at the bottom of the panel.
    const rows = lists.reduce((n, list) => n + list.children.length, 0);
    const spare = card.offsetTop + card.offsetHeight - 14 - (page.offsetTop + page.offsetHeight);
    if (rows && spare > 0) page.style.setProperty('--spread', `${Math.min(12, Math.floor(spare / rows / 2))}px`);
  }
  setInterval(() => { if (performance.now() - rotorAt > (ROTOR_SECONDS - 1) * 1000) rotor(true); }, 1000);

  // The totals that tick every second: from the last snapshot, on at the
  // rate the server measured, and never backwards when a new snapshot lands
  // a little under where the ticking had got to.
  function counters(c) {
    totals = c && (c.rows || []).length ? c : null;
    $('w-counters').hidden = !totals;
    if (!totals) return;
    for (const row of totals.rows) {
      const since = `since ${totals.since}${row.estimate ? ' · estimate' : ''}`;
      const el = $(`c-${row.key}-since`);
      if (el && el.textContent !== since) el.textContent = since;
    }
    tickCounters(Date.now() / 1000);
  }
  function tickCounters(now) {
    if (!totals) return;
    for (const row of totals.rows) {
      const el = $(`c-${row.key}`);
      if (!el) continue;
      const ahead = Math.max(0, Math.min(now - totals.at, 2 * FEED_SECONDS + 30));   // a lost feed does not run on for ever
      const value = Math.floor(row.value + (row.per_second || 0) * ahead);
      const shown = shownCount[row.key];
      const next = shown != null && shown <= value + 2000 && shown > value ? shown : value;   // hold, never step back
      shownCount[row.key] = next;
      const text = next.toLocaleString('en-GB');
      if (el.textContent !== text) el.textContent = text;
    }
  }

  // --- where the map is: Britain's outline, with a box round the view. Gone
  // for a view of the whole country (the map is the outline then).
  const UK_PATH = 'M150 299L145 304L141 304L143 297L149 290L151 296ZM191 399L183 402L176 407L170 407L162 400L154 401L157 397L150 394L145 394L138 399L133 396L130 389L134 385L150 377L156 372L160 364L158 361L158 357L157 353L157 349L151 350L143 353L144 350L153 340L165 334L175 332L181 336L179 330L181 329L185 334L189 334L185 332L181 326L185 317L182 315L182 313L182 310L185 308L186 299L179 301L169 288L169 284L172 275L177 270L182 268L170 268L160 275L156 275L153 272L147 276L140 272L138 279L133 272L132 267L133 266L135 267L144 246L142 241L138 237L140 228L146 227L140 223L141 218L138 224L134 225L131 229L131 222L136 215L127 224L127 234L123 250L121 253L118 251L120 240L124 233L121 233L123 214L132 193L121 202L116 201L113 196L109 194L119 189L116 186L122 178L123 172L117 163L118 161L122 159L119 154L120 148L122 144L129 143L132 144L126 136L128 128L136 127L134 123L134 117L136 113L138 112L140 113L143 116L148 113L149 116L177 110L182 110L180 120L178 124L160 140L159 145L163 147L158 153L156 157L162 156L173 151L182 153L205 152L209 156L211 162L206 171L200 188L192 201L188 204L182 206L176 209L186 208L191 211L190 214L188 216L183 217L174 224L164 221L169 224L182 227L187 224L192 224L203 229L214 243L224 278L237 286L251 302L248 306L256 322L247 317L238 317L246 319L256 328L259 333L261 340L254 350L260 353L262 353L266 347L278 347L286 350L292 355L293 358L294 366L290 381L284 386L282 385L283 390L281 392L276 392L271 395L274 396L274 401L263 405L266 404L269 408L274 409L286 408L286 415L278 420L276 425L271 424L258 431L248 429L235 431L220 426L222 429L218 431L206 432L207 436L205 437L198 435L196 437L188 433L183 433L173 436L167 450L164 451L155 444L142 448L136 453L133 457L131 458L126 455L121 457L121 454L123 452L128 450L138 439L146 430L147 423L152 421L155 415L163 413L180 414L196 394ZM155 333L158 334L157 336L151 341L146 336L146 331L152 330ZM193 83L191 83L192 81L197 80ZM229 23L226 19L228 13L230 14L230 15L229 17ZM222 22L223 26L224 25L226 28L228 27L225 47L223 53L221 52L223 40L222 39L218 39L218 37L215 36L214 34L221 32L219 25L216 24L221 19L223 19ZM235 9L234 15L232 15L232 9ZM179 103L176 104L174 98L176 98ZM184 105L182 102L185 102ZM181 92L181 94L187 95L188 96L188 98L186 99L183 97L178 97L177 94L175 95L175 91L177 87L182 89ZM189 85L187 86L186 83L182 79L183 78L189 83ZM98 200L97 200L99 197L101 197ZM133 248L128 246L127 241L128 237L132 239ZM118 210L105 212L106 210L108 210L109 204L105 201L106 199L110 197L114 202L118 204ZM109 228L111 237L105 241L106 234L101 237L102 233L104 230L105 231ZM113 232L112 233L111 229L115 226L113 225L114 223L119 220ZM108 122L105 130L100 135L103 135L103 138L89 150L87 147L92 142L88 139L89 136L87 135L87 131L89 128L92 131L95 130L94 125L107 116ZM106 184L104 184L102 181L105 180ZM109 160L109 169L120 171L114 180L112 180L112 174L105 174L102 168L97 167L95 163L96 161L99 160L98 158L104 156L104 153L107 154ZM84 153L87 155L85 159L82 159L77 156L78 154ZM83 177L80 177L79 166L83 166ZM79 184L76 184L77 182L80 182ZM107 303L97 304L97 300L94 298L89 290L84 294L85 297L81 301L75 301L69 298L68 295L62 288L71 283L68 278L76 276L80 265L84 262L87 264L90 259L101 256L109 257L116 270L119 274L119 276L115 279L115 281L122 280L124 282L125 289L120 284L121 291L123 292L122 296L117 297L112 304ZM228 434L224 437L216 434L222 430ZM20 310L20 311L17 308L13 307L15 306L19 306ZM84 262L80 265L76 276L68 278L71 283L62 288L68 295L69 298L75 301L81 301L85 297L84 294L89 290L94 298L97 300L97 304L105 303L108 304L109 306L105 306L104 309L109 323L109 332L112 349L109 356L107 364L102 371L105 375L99 377L94 376L92 378L90 375L89 378L77 381L74 385L69 387L64 391L62 391L59 389L56 389L57 390L57 394L47 400L35 403L31 402L23 404L26 399L30 396L16 400L28 389L17 393L11 392L10 389L21 380L10 379L10 376L16 374L20 375L24 375L21 369L27 363L47 358L42 355L38 360L33 361L29 359L21 363L31 353L33 350L31 348L35 342L44 338L39 336L30 337L28 333L22 332L24 330L17 330L17 327L16 324L25 322L21 320L21 317L29 314L29 311L21 312L22 303L20 303L19 299L17 300L17 298L19 295L29 294L35 295L39 298L42 295L53 297L51 293L55 289L60 286L62 281L55 282L48 279L57 271L56 265L59 260L65 258L71 259L71 256L73 256L76 261L74 267L78 264L77 256L82 254L80 251L82 251L90 256Z';
  const LOC = { west: -10.8, south: 49.8, east: 2.0, north: 61.0, w: 300, h: 466 };
  const mercY = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * 180 / Math.PI;
  function locXY(lat, lon) {
    const x = (lon - LOC.west) / (LOC.east - LOC.west) * LOC.w;
    const y = (mercY(LOC.north) - mercY(lat)) / (mercY(LOC.north) - mercY(LOC.south)) * LOC.h;
    return [x, y];
  }
  $('locator-svg').innerHTML = `<path class="land" d="${UK_PATH}"/><rect class="view" id="loc-view"/><circle class="spot" id="loc-spot" r="10"/>`;
  let locFrame = 0;
  function locate() {
    locFrame = 0;
    const box = $('locator');
    const view = clearBounds();
    const [x1, y1] = locXY(view.getNorth(), view.getWest()), [x2, y2] = locXY(view.getSouth(), view.getEast());
    const inside = view.getCenter().lat > LOC.south && view.getCenter().lat < LOC.north && view.getCenter().lng > LOC.west && view.getCenter().lng < LOC.east;
    box.hidden = SHORTS || map.getZoom() < 7 || !inside;
    if (box.hidden) return;
    const r = $('loc-view'), big = x2 - x1 >= 22 && y2 - y1 >= 22;
    // A close-up is a few pixels across on the outline: a dot says where, not a speck of a box.
    r.style.display = big ? '' : 'none';
    $('loc-spot').style.display = big ? 'none' : '';
    r.setAttribute('x', x1.toFixed(1)); r.setAttribute('y', y1.toFixed(1));
    r.setAttribute('width', (x2 - x1).toFixed(1)); r.setAttribute('height', (y2 - y1).toFixed(1));
    r.setAttribute('rx', 6);
    $('loc-spot').setAttribute('cx', ((x1 + x2) / 2).toFixed(1));
    $('loc-spot').setAttribute('cy', ((y1 + y2) / 2).toFixed(1));
  }
  map.on('move zoom moveend', () => { if (!locFrame) locFrame = requestAnimationFrame(locate); });
  locate();

  // The top graph takes turns too: trains on time, then aircraft in the sky.
  let topMode = 'punctuality';
  // The graph fills what the column leaves it: its drawing is made to that height, never stretched.
  function chartHeight() {
    const svg = $('w-chart'), box = svg.getBoundingClientRect(), scale = box.width / 380 || 1;
    const tall = Math.max(86, Math.round(box.height / scale)) || 86;
    svg.setAttribute('viewBox', `0 0 380 ${tall}`);
    return tall;
  }
  function drawTop() {
    const w = feed && feed.widgets;
    if (!w) return;
    const p = w.punctuality || {};
    const hist = steady(p.history || []);
    const line = LINES[topMode];
    const sky = topMode === 'aircraft';
    $('w-top-title').textContent = sky ? 'Aircraft over the UK' : 'GB trains on time';
    $('w-top-unit').textContent = sky ? 'in the sky now' : '% now';
    $('w-on-time').textContent = sky ? ((w.sky || {}).up || 0).toLocaleString('en-GB') : (p.now ?? '–');
    if (hist.length >= 2) {
      const values = hist.map((h) => h[line.field] || 0);
      const lo = sky ? 0 : Math.max(0, Math.min(...values) - 5), hi = sky ? Math.max(...values) * 1.1 || 1 : 100;
      const x = xByTime(hist, 0, 380);
      const tall = chartHeight();
      const pts = values.map((v, i) => [x(hist[i]), tall - 4 - (v - lo) / (hi - lo) * (tall - 10)]);
      $('w-chart').innerHTML = chartLine(hist, pts, tall, line, 3);
      $('w-from').textContent = when(hist[0].t);
    } else {
      $('w-chart').innerHTML = '<text x="0" y="50" fill="#5d6b80" font-size="15" font-weight="600">The chart fills in through the day</text>';
      $('w-from').textContent = '';
    }
  }

  // The top graph takes turns: trains on time, then aircraft in the sky.
  let topTurn = 0;
  setInterval(() => {
    topMode = topMode === 'punctuality' ? 'aircraft' : 'punctuality';
    const top = $('w-punctuality');
    top.classList.add('swap');
    setTimeout(() => { drawTop(); top.classList.remove('swap'); }, 400);
    topTurn = 1 - topTurn;
    document.querySelectorAll('#w-dots i').forEach((el, i) => el.classList.toggle('on', i === topTurn));
  }, 15000);

  async function loadFeed() {
    try {
      const r = await fetch('/api/tv', { cache: 'no-store' });
      if (!r.ok) return;
      const first = !feed;
      feed = await r.json();
      feedOkAt = performance.now();
      newBuild = MY_BUILD && feed.build && feed.build !== MY_BUILD ? newBuild + 1 : 0;
      if (dayUrl) setNight(Boolean(feed.night));
      national();
      widgets();
      drawAsks();
      queueAlerts();
      if (first) { nextHeadline(); nextScene(); }
      else if (!switching && unseenBreaking() && !(scene && scene.breaking)) {
        clearTimeout(sceneTimer);                  // something rare just happened: show it now
        nextScene();
      } else if (!switching && unseenRequest() && !(scene && (scene.breaking || scene.request))
        && performance.now() - sceneStart > REQUEST_AFTER) {
        clearTimeout(sceneTimer);                  // a viewer asked: on now, once this scene has had a fair go
        nextScene();
      }
      for (const [key, at] of seenBreaking) if (Date.now() - at > 3 * 3600 * 1000) seenBreaking.delete(key);
    } catch (_) { /* keep the last picture on screen */ }
  }
  loadFeed();
  setInterval(loadFeed, FEED_SECONDS * 1000);

  // --- Looking after itself: a 24/7 stream with nobody at the keyboard.
  // After a deploy the server has a new version of this screen (its build, in
  // /api/tv, against the one stamped in this page): the screen reloads itself
  // between two stories, behind a curtain, instead of waiting for someone to
  // press F5. If the stories stop changing or the live data stops coming, it
  // reloads itself too, once the server answers with a page again; until then
  // it keeps the last picture. And it starts fresh once a day in the small
  // hours (a browser left open for days grows slow). Never while filming
  // (?shorts=1 without live=1, ?kinds=) or testing; ?refresh=off turns it off.
  function selfCareOn(p) {
    const say = (p.get('refresh') || 'auto').toLowerCase();
    const tall = /^(1|on|yes)$/i.test(p.get('shorts') || ''), live = /^(1|on|yes)$/i.test(p.get('live') || '');
    return say === 'on' || (!/^(0|off|no)$/.test(say) && !p.has('test') && (!tall || live) && !(p.get('kinds') || '').trim());
  }
  function freshReason() {
    if (newBuild >= 2) return 'update';                       // seen twice: not a server mid-deploy
    if (performance.now() > DAILY_MS && [3, 4].includes(new Date().getHours())) return 'daily';
    return '';
  }
  function canFreshen() {
    return !freshening && Date.now() - lastFresh >= FRESH_GAP_MS && performance.now() >= freshTryAt;
  }
  async function freshen(reason) {
    if (!canFreshen()) return false;
    freshening = true;
    try {
      const r = await fetch(`/tv?probe=${Date.now()}`, { cache: 'no-store' });
      if (!r.ok || !(await r.text()).includes('id="stage"')) throw new Error(`answered ${r.status}`);
    } catch (_) {                                              // the server is not there yet: keep the picture, try again later
      freshening = false;
      freshTryAt = performance.now() + FRESH_RETRY_MS;
      return false;
    }
    const q = new URLSearchParams(location.search);
    q.set('fresh', String(Date.now()));
    q.set('why', reason);
    curtain(true);
    setTimeout(() => location.replace(`${location.pathname}?${q}`), CURTAIN_MS);
    return true;
  }
  function watchdog() {
    if (!SELF_CARE || freshening || document.hidden) return '';
    const now = performance.now();
    const why = now - feedOkAt > FEED_STALL_MS ? 'no-data' : feed && now - sceneAt > SCENE_STALL_MS ? 'stuck' : '';
    if (why) freshen(why);
    return why;
  }
  function curtain(on) {
    const el = $('curtain');
    if (on) {
      el.hidden = false;
      requestAnimationFrame(() => el.classList.add('on'));
    } else if (!el.hidden) {
      el.classList.remove('on');
      setTimeout(() => { if (!el.classList.contains('on')) el.hidden = true; }, CURTAIN_MS);
    }
  }
  document.addEventListener('visibilitychange', () => {        // a tab put away and back: its timers were held, not stuck
    if (!document.hidden) feedOkAt = sceneAt = performance.now();
  });
  setInterval(watchdog, 30000);

  // --- YouTube Live: how many are watching, and the chat popping up over the
  // map, one message at a time. Nothing shows until the stream is live.
  const shownChat = new Set(), chatQueue = [];
  let chatBusy = false;
  function nextChat() {
    const m = chatQueue.shift();
    if (!m) { chatBusy = false; return; }
    chatBusy = true;
    const box = $('chat');
    const el = document.createElement('div');
    el.className = `chat-msg${m.super ? ' super' : ''}${m.thanks ? ' thanks' : ''}`;
    el.dataset.id = m.id;
    // Kind words get a thank-you, by name, in the chat's own column.
    el.innerHTML = m.thanks ? `<i></i><div><b>Thank you, ${esc(m.name)}!</b><span>for the kind words in the chat</span></div>`
      : `<b>${esc(m.name)}</b><span>${esc(m.text)}</span>`;
    if (m.thanks && SOUND) tones([[784, 0], [1047, 0.12]]);
    box.appendChild(el);
    while (box.children.length > 3) box.firstElementChild.remove();
    setTimeout(() => { el.classList.add('gone'); setTimeout(() => el.remove(), 600); }, 14000);
    setTimeout(nextChat, chatQueue.length > 4 ? 2500 : 5000);   // a busy chat moves faster
  }
  async function loadYouTube() {
    try {
      const r = await fetch('/api/tv/youtube', { cache: 'no-store' });
      if (!r.ok) return;
      const yt = await r.json();
      if (!yt.configured) return;
      youtubeSetUp = true;
      const watching = yt.live && typeof yt.viewers === 'number';
      $('viewers').hidden = !watching;
      $('viewers-text').textContent = watching ? `${yt.viewers.toLocaleString('en-GB')} watching` : '';
      $('invite').hidden = !yt.live;                    // the vertical stream's "type !show Leeds": only while there is a chat to type in
      drawAsks();
      if (!CHAT) return;
      for (const m of yt.chat || []) {
        if (shownChat.has(m.id)) continue;
        shownChat.add(m.id);
        chatQueue.push(m);
      }
      // A thank-you goes after the kind words themselves, once.
      if (!KINDS.size) {
        for (const t of yt.thanks || []) {
          const id = `thanks:${t.id}`;
          if (shownChat.has(id)) continue;
          shownChat.add(id);
          chatQueue.push({ id, name: t.name, thanks: true });
        }
      }
      chatQueue.splice(0, Math.max(0, chatQueue.length - 8));      // never far behind the chat
      // A message a moderator removed leaves the screen too (and its thank-you).
      const live = new Set((yt.chat || []).map((m) => m.id));
      const kept = (id) => live.has(id) || (id.startsWith('thanks:') && live.has(id.slice(7)));
      for (let i = chatQueue.length - 1; i >= 0; i -= 1) if (!kept(chatQueue[i].id)) chatQueue.splice(i, 1);
      for (const el of [...$('chat').children]) if (!kept(el.dataset.id) && yt.chat.length < 8) el.remove();
      if (!chatBusy) nextChat();
    } catch (_) { /* no YouTube this time */ }
  }
  loadYouTube();
  setInterval(loadYouTube, 15000);
  // The vertical stream's invite takes turns through the chat's commands.
  const INVITES = [['!show Leeds', '!plane BAW117'], ['!london', '!steam'], ['!board York', '!weather'], ['!delay Glasgow', '!rare']];
  let inviteAt = 0;
  function nextInvite() {
    if (!VLIVE || $('invite').hidden) return;
    inviteAt = (inviteAt + 1) % INVITES.length;
    const [a, b] = INVITES[inviteAt];
    $('invite').innerHTML = `Steer the map: type <b>${esc(a)}</b> or <b>${esc(b)}</b> in the chat`;
    drawAsks();                               // the panels under it follow its height
  }
  if (VLIVE) setInterval(nextInvite, 12000);
  // For the browser tests (?test): choose scenes from a given list.
  if (params.has('test')) window.tvTest = { selfCare: { on: SELF_CARE, build: MY_BUILD, reason: freshReason, watchdog, modes: (q) => selfCareOn(new URLSearchParams(q)), stall: (ms) => { feedOkAt -= ms; sceneAt -= ms; }, feed: loadFeed }, pick, next: () => { clearTimeout(sceneTimer); nextScene(); }, frame: (s) => framing(s)[1], view: (lat, lon, z) => map.setView([lat, lon], z, { animate: false }), planes: drawPlanes, legend, use: (scenes, asks) => { feed = { ...(feed || {}), scenes, ...(asks ? { asks } : {}) }; }, positions: loadPositions, dots: () => dotLayer.getLayers().length, headcodes: (rows) => { if (rows) drawHeadcodes(rows); return [...document.querySelectorAll('.headcode')].map((e) => e.textContent); }, bare: () => dotLayer.clearLayers(), fill: fillCard, alertSeconds: () => ALERT_SECONDS, endNames, extras: () => [...document.querySelectorAll('#extra .extra-part h3')].map((h) => h.textContent), steady: (hist) => steady(hist),
    trails: (rows) => { trailTrains = rows.filter((r) => r[0] === 't'); trailPlanes = rows.filter((r) => r[0] === 'a'); return drawTrails(); },
    trailLength: (row) => { const pts = trailPoints(row, row[0] === 't' ? TRAIL_PX.train : TRAIL_PX.plane); let n = 0; for (let i = 1; i < pts.length; i += 1) n += pts[i].distanceTo(pts[i - 1]); return n; },
    touchdowns: (rows, s) => touchdowns(rows, s), landed: () => [...landed], scene: (s) => { scene = s; approaching = new Map(); landed = new Set(); },
    sunLine, sunJustAt: (iso, which) => sunJustAt(new Date(iso), which), sun: (iso) => drawSun(new Date(iso)), sunPicture: () => sunCanvas.toDataURL(),
    sunNow: () => drawSun(sunDate, false), moving: (lat, lon, z) => map._move(L.latLng(lat, lon), z), moved: () => map.fire('moveend'),
    queue: (rows, s) => { queueNow(s, rows); return s.list.map(whoIs); },
    touchdown: (callsign, s) => showTouchdown(callsign, s), asks: () => drawAsks(), takeover: (s) => takeover(s), nextInvite, airline,
    marks: (s) => { marks(s); return [...document.querySelectorAll('.road-tag')].map((e) => { const b = rectOf(e); return { text: e.textContent, box: b }; }); },
    ring: () => ring && { lat: ring.getLatLng().lat, lon: ring.getLatLng().lng, on: ring.getElement().style.opacity !== '0' },
    point: (x, y) => { const ll = map.containerPointToLatLng([x, y]); return [ll.lat, ll.lng]; },
    widgets: (w) => { feed = { ...(feed || {}), widgets: w }; widgets(); },
    rotor: (name) => { if (name) { const pages = rotorPages(); const at = pages.findIndex((el) => el.dataset.page === name); if (at >= 0) { document.querySelectorAll('.rpage').forEach((el) => el.classList.toggle('on', el === pages[at])); } } rotor(false); return document.querySelector('.rpage.on') && document.querySelector('.rpage.on').dataset.page; },
    counters: (now) => { tickCounters(now); return { miles: $('c-miles').textContent, journeys: $('c-journeys').textContent }; },
    locator: () => { locate(); const r = $('loc-view'); return { hidden: $('locator').hidden, box: r.style.display === 'none' ? null : ['x', 'y', 'width', 'height'].map((k) => Number(r.getAttribute(k))), spot: $('loc-spot').style.display !== 'none' }; },
    chart: () => ({ from: $('w-from').textContent, line: ($('card-chart').querySelector('polyline') || { getAttribute: () => '' }).getAttribute('points'),
      stats: [...document.querySelectorAll('#stats .stat')].map((e) => e.innerText.replace(/\s+/g, ' ').trim()),
      start: ($('card-chart').querySelector('text[y="236"]') || {}).textContent }),
    journey: (rows) => { if (rows) journeyRows(rows); const box = $('card-chart'), plane = box.querySelector('.j-plane');
      return { on: box.classList.contains('journey'), heights: box.classList.contains('has-heights'), viewBox: box.getAttribute('viewBox'),
        miles: (box.querySelector('.j-miles') || {}).textContent, lands: (box.querySelector('.j-lands') || {}).textContent,
        x: plane ? Number((plane.style.transform.match(/-?[\d.]+/) || [0])[0]) : null }; },
    profile: (rows) => { if (rows) profileRows(rows); return [...$('card-chart').querySelectorAll('.profile-planes g')].map((g) => {
      const [x, y] = (g.style.transform.match(/-?[\d.]+/g) || []).map(Number);
      return { name: g.dataset.name, next: g.classList.contains('next'), x, y, when: g.querySelector('.when').textContent,
        label: g.dataset.label ? g.dataset.label.split(',').map(Number) : null };
    }); } };

  // Every quarter of an hour, a friendly reminder to subscribe, with a soft
  // three-note chime: never over a breaking moment, never on a plain screen.
  const SUBSCRIBE_EVERY = 15 * 60 * 1000, SUBSCRIBE_SHOW = 12000;
  let youtubeSetUp = false;
  function subscribeNudge() {
    const on = SUBSCRIBE === 'on' || SUBSCRIBE === 'quiet' || (SUBSCRIBE === 'auto' && youtubeSetUp);
    if (!on) return;
    if (scene && scene.breaking) { setTimeout(subscribeNudge, 60000); return; }
    const box = $('subscribe');
    box.hidden = false;
    requestAnimationFrame(() => box.classList.add('in'));
    if (SUBSCRIBE !== 'quiet') tones([[660, 0], [880, 0.16], [1320, 0.32]]);
    setTimeout(() => { box.classList.remove('in'); setTimeout(() => { box.hidden = true; }, 700); }, SUBSCRIBE_SHOW);
  }
  setTimeout(() => { subscribeNudge(); setInterval(subscribeNudge, SUBSCRIBE_EVERY); }, 3 * 60 * 1000);
  // A stream runs for days: start afresh every six hours so nothing builds up.
  setTimeout(() => location.reload(), 6 * 3600 * 1000);
}());
