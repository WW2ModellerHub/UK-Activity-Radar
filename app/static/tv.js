/* The live TV screen (/tv): a fixed 1920x1080 stage, scaled to the window,
   made to be captured by OBS (or any browser source) and streamed. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const AREA_SECONDS = 40, PANEL_SECONDS = 12, POSITIONS_SECONDS = 10, SNAPSHOT_SECONDS = 30;

  // --- the stage keeps its 16:9 shape at any window size
  function fit() {
    const scale = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
    const stage = $('stage');
    stage.style.transform = `scale(${scale})`;
    stage.style.left = `${(window.innerWidth - 1920 * scale) / 2}px`;
    stage.style.top = `${(window.innerHeight - 1080 * scale) / 2}px`;
  }
  window.addEventListener('resize', fit);
  fit();

  // --- clock, in UK time whatever the capturing machine's zone
  const clockFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  const dateFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
  function tick() {
    const now = new Date();
    $('clock').textContent = clockFmt.format(now);
    $('date').textContent = dateFmt.format(now);
  }
  setInterval(tick, 1000);
  tick();

  // --- the map
  const map = L.map('map', { zoomControl: false, attributionControl: false, preferCanvas: true,
    zoomSnap: 0.1, fadeAnimation: true, inertia: false }).setView([54.4, -3.2], 5.6);
  const renderer = L.canvas({ padding: 0.3 });
  const dots = L.layerGroup().addTo(map);

  fetch('/api/map/config').then((r) => r.json()).then((config) => {
    if (config && config.configured && config.tile_url) {
      // The same Mapbox account and token as the site, dark style for television.
      L.tileLayer(config.tile_url.replace('/light-v11/', '/dark-v11/'), {
        tileSize: Number(config.tile_size || 512), zoomOffset: Number(config.zoom_offset ?? -1),
        maxZoom: 18, crossOrigin: true, keepBuffer: 4,
      }).addTo(map);
    } else {
      L.tileLayer('/api/map/tile/{z}/{x}/{y}.png?style=street-light', { maxZoom: 18 }).addTo(map);
    }
    if (config && config.aircraft_attribution) {
      const tmp = document.createElement('div');
      tmp.innerHTML = config.aircraft_attribution;
      $('credit').textContent = `© OpenStreetMap © Mapbox · ${tmp.textContent.trim()}`;
    }
  }).catch(() => {});

  function trainColour(delay) {
    if (typeof delay !== 'number') return '#7f93ab';
    if (delay >= 15) return '#ff5a5a';
    if (delay >= 5) return '#f5b83d';
    return '#3fd18b';
  }

  let lastRows = [];
  function drawPositions(rows) {
    lastRows = rows;
    dots.clearLayers();
    const zoom = map.getZoom();
    const radius = zoom >= 9 ? 5.5 : zoom >= 7 ? 4 : 2.6;
    for (const row of rows) {
      if (row[0] === 't') {
        L.circleMarker([row[1], row[2]], { renderer, radius, stroke: true, color: '#0b1017', weight: 1,
          fillColor: trainColour(row[3]), fillOpacity: 0.95, interactive: false }).addTo(dots);
      }
    }
    for (const row of rows) {   // aircraft on top of trains
      if (row[0] !== 'a') continue;
      const flag = row[4];
      L.circleMarker([row[1], row[2]], { renderer, radius: flag ? radius + 2.5 : radius,
        stroke: true, color: flag === 'e' ? '#ff5a5a' : '#0b1017', weight: flag === 'e' ? 3 : 1,
        fillColor: flag === 'm' || flag === 'e' ? '#ff7ad9' : flag === 's' ? '#ffe066' : '#5ec8ff',
        fillOpacity: 0.95, interactive: false }).addTo(dots);
    }
    areaCard(rows);
  }

  function areaCard(rows) {
    const view = map.getBounds();
    const inView = rows.filter((r) => view.contains([r[1], r[2]]));
    const trains = inView.filter((r) => r[0] === 't');
    const known = trains.filter((r) => typeof r[3] === 'number');
    const onTime = known.filter((r) => r[3] < 5).length;
    const worst = known.reduce((m, r) => Math.max(m, r[3]), 0);
    $('area-trains').textContent = trains.length.toLocaleString('en-GB');
    $('area-ontime').textContent = known.length ? `${Math.round(100 * onTime / known.length)}%` : '–';
    $('area-air').textContent = inView.filter((r) => r[0] === 'a').length.toLocaleString('en-GB');
    $('area-worst').textContent = worst ? `${worst} min` : '–';
  }

  async function loadPositions() {
    const b = map.getBounds().pad(0.15);
    const q = new URLSearchParams({
      w: Math.max(-11.9, b.getWest()).toFixed(2), s: Math.max(48.1, b.getSouth()).toFixed(2),
      e: Math.min(5.9, b.getEast()).toFixed(2), n: Math.min(61.9, b.getNorth()).toFixed(2),
    });
    try {
      const r = await fetch(`/api/tv/positions?${q}`, { cache: 'no-store' });
      if (r.ok) drawPositions((await r.json()).rows || []);
    } catch (_) { /* the next round tries again */ }
  }
  setInterval(loadPositions, POSITIONS_SECONDS * 1000);
  map.on('zoomend', () => drawPositions(lastRows));

  // --- moving between areas
  let areas = [], areaIndex = -1;
  function nextArea() {
    if (!areas.length) return;
    areaIndex = (areaIndex + 1) % areas.length;
    const area = areas[areaIndex];
    const card = $('area');
    card.style.opacity = '0';
    map.flyTo([area.lat, area.lon], area.zoom, { duration: 4 });
    map.once('moveend', () => {
      $('area-name').textContent = area.name;
      card.style.opacity = '1';
      loadPositions();
    });
  }

  // --- the right-hand side
  const n = (v) => Number(v || 0).toLocaleString('en-GB');
  function tiles(data) {
    for (const [key, tile] of Object.entries(data.tiles || {})) {
      const el = $(`tile-${key}`);
      if (!el) continue;
      el.querySelector('b').textContent = tile.big + (tile.unit || '');
      el.querySelector('.label').textContent = tile.label;
      el.querySelector('small').textContent = tile.detail || '';
      if (key === 'on_time') {
        const v = Number(tile.big);
        el.className = `tile ${v >= 85 ? 'good' : v >= 70 ? 'meh' : 'poor'}`;
      }
    }
  }

  const panels = [
    { title: 'Train companies right now', html(d) {
      if (!(d.operators || []).length) return '<p class="empty">Waiting for the railway feeds.</p>';
      return '<div class="bars">' + d.operators.map((o) => {
        const colour = o.on_time >= 85 ? 'var(--ok)' : o.on_time >= 70 ? 'var(--late)' : 'var(--bad)';
        return `<div class="bar"><span class="name">${esc(o.operator)}</span><div class="track"><div class="fill" style="width:${o.on_time}%;background:${colour}"></div></div><b>${o.on_time}%</b></div>`;
      }).join('') + '</div><p class="empty" style="margin-top:16px;font-size:16px">Share of each company\'s trains on time or under 5 minutes late</p>';
    } },
    { title: 'Most delayed trains', html(d) {
      if (!(d.delayed || []).length) return '<p class="empty">No trains badly delayed right now.</p>';
      return '<div class="rows">' + d.delayed.map((t) => `<div class="row"><div>${esc(t.train || 'Train')}${t.destination ? ` to ${esc(t.destination)}` : ''}<small>${esc(t.operator)}</small></div><b class="${t.minutes >= 15 ? 'bad' : 'late'}">+${t.minutes} min</b></div>`).join('') + '</div>';
    } },
    { title: 'In the sky', html(d) {
      if (!(d.sky_rows || []).length) return '<p class="empty">Waiting for aircraft.</p>';
      return '<div class="rows">' + d.sky_rows.map((r) => `<div class="row"><div><span class="k">${esc(r.label)}</span><br>${esc(r.text)}<small>${esc(r.detail)}</small></div></div>`).join('') + '</div>';
    } },
    { title: 'Roads and floods', html(d) {
      if (!(d.disruption || []).length) return '<p class="empty">No disruption reported.</p>';
      return '<div class="rows">' + d.disruption.map((r) => `<div class="row"><div><span class="k">${esc(r.label)}</span><br>${esc(r.headline)}<small>${esc(r.detail)}</small></div></div>`).join('') + '</div>';
    } },
  ];
  let panelIndex = -1, data = null;
  function showPanel() {
    if (!data) return;
    panelIndex = (panelIndex + 1) % panels.length;
    const panel = panels[panelIndex];
    $('panel-title').textContent = panel.title;
    const body = $('panel-body');
    body.innerHTML = panel.html(data);
    body.style.animation = 'none'; void body.offsetWidth; body.style.animation = '';
    $('dots').innerHTML = panels.map((_, i) => `<i class="${i === panelIndex ? 'on' : ''}"></i>`).join('');
  }

  // --- the ticker scrolls at a steady speed whatever its length
  let tickerLines = [], tickerX = 0, tickerWidth = 0, lastFrame = 0;
  function setTicker(lines) {
    if (JSON.stringify(lines) === JSON.stringify(tickerLines)) return;
    tickerLines = lines;
    if (tickerWidth && tickerX > -tickerWidth / 2) return;   // swap when the current run is half through
    buildTicker();
  }
  function buildTicker() {
    const run = $('ticker');
    const once = tickerLines.map((l) => `<span>${esc(l)}</span>`).join('');
    run.innerHTML = once + once;           // twice, so the loop is seamless
    tickerWidth = run.scrollWidth;
    tickerX = 0;
  }
  function frame(t) {
    const dt = lastFrame ? Math.min(100, t - lastFrame) : 16;
    lastFrame = t;
    if (tickerWidth) {
      tickerX -= dt * 0.11;                // about 110 px a second
      if (tickerX <= -tickerWidth / 2) buildTicker();
      $('ticker').style.transform = `translateX(${tickerX}px)`;
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  async function loadSnapshot() {
    try {
      const r = await fetch('/api/tv', { cache: 'no-store' });
      if (!r.ok) return;
      const first = !data;
      data = await r.json();
      tiles(data);
      setTicker(data.ticker || []);
      if (!tickerWidth) buildTicker();
      if (first) {
        areas = data.areas || [];
        showPanel();
        nextArea();
      }
    } catch (_) { /* keep the last picture on screen */ }
  }
  loadSnapshot();
  setInterval(loadSnapshot, SNAPSHOT_SECONDS * 1000);
  setInterval(showPanel, PANEL_SECONDS * 1000);
  setInterval(nextArea, AREA_SECONDS * 1000);
  // A stream runs for days: start afresh every six hours so nothing builds up.
  setTimeout(() => location.reload(), 6 * 3600 * 1000);
}());
