// "LIVE on YouTube" in the map's top bar, only while the stream is on air,
// with how many are watching: the site's visitors are the stream's best
// audience. Quietly does nothing if YouTube is not set up or not live.
(function () {
  const pill = document.getElementById('live-pill');
  if (!pill) return;
  async function check() {
    try {
      const r = await fetch('/api/tv/youtube', { cache: 'no-store' });
      const yt = r.ok ? await r.json() : null;
      const live = Boolean(yt && yt.configured && yt.live);
      pill.hidden = !live;
      const count = pill.querySelector('[data-watching]');
      if (count) count.textContent = live && typeof yt.viewers === 'number' && yt.viewers > 0 ? ` · ${yt.viewers.toLocaleString('en-GB')} watching` : '';
    } catch (_) { /* leave it as it is */ }
  }
  check();
  setInterval(check, 120000);
})();
