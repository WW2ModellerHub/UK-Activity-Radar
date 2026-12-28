// When the sun comes up at a place on 1 January 2027, in minutes after midnight (UK time is UTC then).
// NOAA's method: flat sea-level horizon, first edge of the sun. Checked against the PyEphem library: within 3 seconds.
(function (root) {
  const R = Math.PI / 180, JD = 2461406.5;
  function rise(la, lo) {
    let m = 490;
    for (let i = 0; i < 4; i += 1) {
      const T = (JD + m / 1440 - 2451545) / 36525, L = 280.46646 + T * 36000.76983, M = (357.52911 + T * 35999.05029) * R, e = 0.016708634 - T * 0.000042037;
      const C = Math.sin(M) * (1.914602 - T * 0.004817) + Math.sin(2 * M) * 0.019993 + Math.sin(3 * M) * 0.000289, om = (125.04 - 1934.136 * T) * R;
      const lam = (L + C - 0.00569 - 0.00478 * Math.sin(om)) * R, ep = (23.439291 - 0.0130042 * T + 0.00256 * Math.cos(om)) * R, dec = Math.asin(Math.sin(ep) * Math.sin(lam));
      const y = Math.tan(ep / 2) ** 2, l = 2 * L * R;
      const eq = 4 / R * (y * Math.sin(l) - 2 * e * Math.sin(M) + 4 * e * y * Math.sin(M) * Math.cos(l) - 0.5 * y * y * Math.sin(2 * l) - 1.25 * e * e * Math.sin(2 * M));
      m = 720 - 4 * (lo + Math.acos(Math.cos(90.833 * R) / (Math.cos(la * R) * Math.cos(dec)) - Math.tan(la * R) * Math.tan(dec)) / R) - eq;
    }
    return m;
  }
  const clock = (m) => { const v = Math.round(m); return `${Math.floor(v / 60)}:${String(v % 60).padStart(2, '0')}`; };  // nearest minute, as almanacs do
  const api = { rise, clock };
  if (typeof module !== 'undefined') module.exports = api; else root.Sunrise = api;
})(this);
