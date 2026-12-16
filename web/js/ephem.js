// Ephemerides in the browser: evaluate the packs written by `derot web build` (src/derot/web/packs.py)
// and add the observer's site. Pure functions only (no DOM), so Node tests run the same code.
// Times are UTC Julian dates (jd); the packs are geocentric, from the Horizons-tested Python core.

export const D = Math.PI / 180;
const RE_KM = 6378.137, AU_KM = 149597870.7;
export const SUN_HORIZON = -0.8333, PLANET_HORIZON = -0.5667;
export const TWILIGHT = { civil: -6, nautical: -12, astronomical: -18 };

export const jdFromMs = ms => ms / 864e5 + 2440587.5;
export const msFromJd = jd => (jd - 2440587.5) * 864e5;

// --- packs ----------------------------------------------------------------------------------------

export class Pack {
  constructor(header, buffer) {
    this.h = header;
    this.data = new Float32Array(buffer);
    this.start = header.start;
    this.end = header.end;
  }
  has(name) { return name in this.h.q; }
  covers(jd) { return jd >= this.start && jd <= this.end; }
  value(name, jd) {
    const q = this.h.q[name];
    if (!q) return NaN;
    const i = Math.min(q.nseg - 1, Math.max(0, Math.floor((jd - this.start) / q.seg)));
    const x = 2 * (jd - (this.start + (i + 0.5) * q.seg)) / q.seg;
    const o = q.offset + i * q.n, c = this.data;
    let b1 = 0, b2 = 0;
    for (let k = q.n - 1; k >= 1; k--) { const t = 2 * x * b1 - b2 + c[o + k]; b2 = b1; b1 = t; }
    const v = x * b1 - b2 + c[o];
    return q.wrap ? ((v % 360) + 360) % 360 : v;
  }
}

// Several packs of one planet (years); picks the one that covers the moment.
export class Ephemeris {
  constructor(packs) {
    this.packs = packs.slice().sort((a, b) => a.start - b.start);
    this.info = packs[0].h.info;
    this.planet = packs[0].h.planet;
  }
  get start() { return this.packs[0].start; }
  get end() { return this.packs[this.packs.length - 1].end; }
  pack(jd) {
    for (const p of this.packs) if (jd < p.end) return p;
    return this.packs[this.packs.length - 1];
  }
  covers(jd) { return jd >= this.start && jd <= this.end; }
  v(name, jd) { return this.pack(jd).value(name, jd); }
  has(name) { return this.packs[0].has(name); }
  events(a, b) {
    const out = [];
    for (const p of this.packs) for (const e of p.h.events) if (e.b >= a && e.a <= b) out.push(e);
    return out;
  }
  systems() { return Object.keys(this.packs[0].h.q).filter(k => k.startsWith('cm_')).map(k => k.slice(3)); }
  moons() { return this.info.moons.filter(m => this.has(`moon_${m.name}_x`)); }
}

// --- the sky at a site -------------------------------------------------------------------------------

// Sidereal time: the IAU 1982 GMST formula of UTC plus the pack's correction to Skyfield's GAST.
export function gast(eph, jd) {
  const g = 18.697374558 + 24.06570982441908 * (jd - 2451545.0) + eph.v('dgast', jd) / 3600;
  return ((g % 24) + 24) % 24;
}

// Airless altitude and azimuth (deg) of the planet or the Sun, with the site's parallax.
export function altaz(eph, body, jd, site) {
  const sun = body === 'sun';
  const ra = eph.v(sun ? 'sun_ra' : 'ra', jd), dec = eph.v(sun ? 'sun_dec' : 'dec', jd);
  const dist = eph.v(sun ? 'sun_dist' : 'dist', jd);
  const H = (gast(eph, jd) * 15 + site.lon - ra) * D, f = site.lat * D, d = dec * D;
  const sa = Math.sin(f) * Math.sin(d) + Math.cos(f) * Math.cos(d) * Math.cos(H);
  let alt = Math.asin(Math.max(-1, Math.min(1, sa)));
  const az = Math.atan2(-Math.cos(d) * Math.sin(H), Math.sin(d) * Math.cos(f) - Math.cos(d) * Math.sin(f) * Math.cos(H));
  alt -= Math.asin((RE_KM / (dist * AU_KM)) * Math.cos(alt)); // diurnal parallax
  return [alt / D, ((az / D) + 360) % 360];
}

// --- the Moon -------------------------------------------------------------------------------------------
// Low-precision Moon (Astronomical Almanac, "low-precision formulae": ~0.3 deg, enough for its phase, altitude
// and distance from the planet), geocentric RA/Dec of date (deg) and distance (km).
export function moonRaDec(jd) {
  const T = (jd - 2451545) / 36525, s = x => Math.sin(x * D), c = x => Math.cos(x * D);
  const l = 218.32 + 481267.881 * T + 6.29 * s(135.0 + 477198.87 * T) - 1.27 * s(259.3 - 413335.36 * T)
    + 0.66 * s(235.7 + 890534.22 * T) + 0.21 * s(269.9 + 954397.74 * T) - 0.19 * s(357.5 + 35999.05 * T) - 0.11 * s(186.5 + 966404.03 * T);
  const b = 5.13 * s(93.3 + 483202.02 * T) + 0.28 * s(228.2 + 960400.89 * T) - 0.28 * s(318.3 + 6003.15 * T) - 0.17 * s(217.6 - 407332.21 * T);
  const par = 0.9508 + 0.0518 * c(135.0 + 477198.87 * T) + 0.0095 * c(259.3 - 413335.36 * T) + 0.0078 * c(235.7 + 890534.22 * T) + 0.0028 * c(269.9 + 954397.74 * T);
  const e = 23.439 - 0.0130 * T, x = c(b) * c(l), y = c(e) * c(b) * s(l) - s(e) * s(b), z = s(e) * c(b) * s(l) + c(e) * s(b);
  return [((Math.atan2(y, x) / D) + 360) % 360, Math.asin(z) / D, RE_KM / Math.sin(par * D)];
}
const sep = (r1, d1, r2, d2) => Math.acos(Math.max(-1, Math.min(1, Math.sin(d1 * D) * Math.sin(d2 * D) + Math.cos(d1 * D) * Math.cos(d2 * D) * Math.cos((r1 - r2) * D)))) / D;
// The Moon at a moment and site: altitude (deg, with its large parallax), lit fraction, distance from the planet (deg)
export function moonInfo(eph, jd, site) {
  const [ra, dec, dist] = moonRaDec(jd);
  const H = (gast(eph, jd) * 15 + site.lon - ra) * D, f = site.lat * D, d = dec * D;
  let alt = Math.asin(Math.max(-1, Math.min(1, Math.sin(f) * Math.sin(d) + Math.cos(f) * Math.cos(d) * Math.cos(H))));
  alt -= Math.asin((RE_KM / dist) * Math.cos(alt));
  const elong = sep(ra, dec, eph.v('sun_ra', jd), eph.v('sun_dec', jd));
  return { alt: alt / D, lit: (1 - Math.cos(elong * D)) / 2, away: sep(ra, dec, eph.v('ra', jd), eph.v('dec', jd)), ra, dec };
}

export function hourAngle(eph, jd, site) {
  const h = gast(eph, jd) * 15 + site.lon - eph.v('ra', jd);
  return ((h + 180) % 360 + 360) % 360 - 180;
}

export function parallactic(eph, jd, site) {
  const ha = hourAngle(eph, jd, site) * D, f = site.lat * D, d = eph.v('dec', jd) * D;
  return Math.atan2(Math.sin(ha), Math.tan(f) * Math.cos(d) - Math.sin(d) * Math.cos(ha)) / D;
}

export function airmass(alt) { // Kasten & Young (1989)
  return alt <= 0 ? null : 1 / (Math.sin(alt * D) + 0.50572 * Math.pow(alt + 6.07995, -1.6364));
}

// Moments in [a, b] where f(jd) - level changes sign, bisected to a second.
export function crossings(f, a, b, level, stepMin = 10) {
  const n = Math.max(2, Math.ceil((b - a) * 1440 / stepMin) + 1), out = [];
  let x0 = a, y0 = f(a) - level;
  for (let i = 1; i < n; i++) {
    const x1 = a + (b - a) * i / (n - 1), y1 = f(x1) - level;
    if (Math.sign(y0) * Math.sign(y1) < 0) {
      let lo = x0, hi = x1, flo = y0;
      while ((hi - lo) * 86400 > 1) {
        const m = (lo + hi) / 2, fm = f(m) - level;
        if (Math.sign(fm) === Math.sign(flo)) { lo = m; flo = fm; } else hi = m;
      }
      out.push({ jd: (lo + hi) / 2, rising: y0 < 0 });
    }
    x0 = x1; y0 = y1;
  }
  return out;
}

// Night of a date (its evening): local mean noon to noon at the site's longitude.
export function nightBounds(y, m, d, site) {
  const noon = jdFromMs(Date.UTC(y, m - 1, d, 12)) - site.lon / 360;
  return [noon, noon + 1];
}

export function nightOf(jd, site) { // [y, m, d] of the night a moment belongs to
  const dt = new Date(msFromJd(Math.floor(jd + site.lon / 360))); // JD days start at noon
  return [dt.getUTCFullYear(), dt.getUTCMonth() + 1, dt.getUTCDate()];
}

// The Sun's altitude (deg) from the Astronomical Almanac's low-precision formulas (about 0.01 deg), no data needed
export function sunAltLow(jd, site) {
  const n = jd - 2451545, L = 280.46 + 0.9856474 * n, g = (357.528 + 0.9856003 * n) * D;
  const lam = (L + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * D, eps = (23.439 - 4e-7 * n) * D;
  const ra = Math.atan2(Math.cos(eps) * Math.sin(lam), Math.cos(lam)), dec = Math.asin(Math.sin(eps) * Math.sin(lam));
  const H = (280.46061837 + 360.98564736629 * n + site.lon) * D - ra, f = site.lat * D;
  return Math.asin(Math.sin(f) * Math.sin(dec) + Math.cos(f) * Math.cos(dec) * Math.cos(H)) / D;
}

// "Tonight": the night a moment belongs to, but once the Sun is up in the morning, the coming night
export function tonightOf(jd, site) {
  const ymd = nightOf(jd, site), local = jd + site.lon / 360 - Math.floor(jd + site.lon / 360); // 0 = local noon
  if (local < 0.5 || sunAltLow(jd, site) <= SUN_HORIZON) return ymd;
  const d = new Date(Date.UTC(ymd[0], ymd[1] - 1, ymd[2] + 1));
  return [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
}

function intervals(f, level, a, b, below) {
  const cuts = crossings(f, a, b, level).map(c => c.jd), edges = [a, ...cuts, b], out = [];
  for (let i = 0; i + 1 < edges.length; i++) {
    const x = edges[i], y = edges[i + 1], v = f((x + y) / 2);
    if (below ? v < level : v > level) {
      if (out.length && Math.abs(out[out.length - 1][1] - x) < 1e-9) out[out.length - 1][1] = y;
      else out.push([x, y]);
    }
  }
  return out;
}

function intersect(xs, ys) {
  const out = [];
  for (const x of xs) for (const y of ys) {
    const a = Math.max(x[0], y[0]), b = Math.min(x[1], y[1]);
    if (b - a > 1e-6) out.push([a, b]);
  }
  return out.sort((p, q) => p[0] - q[0]);
}

// The night planner (core/ephem/night.py): twilight, rise / transit / set, observable stretches.
export function nightPlan(eph, ymd, site, sunLimit, minAlt, stepMin = 5) {
  const [a, b] = nightBounds(...ymd, site);
  const palt = j => altaz(eph, 'planet', j, site)[0], salt = j => altaz(eph, 'sun', j, site)[0];
  const first = (xs, rising) => { const c = xs.find(c => c.rising === rising); return c ? c.jd : null; };
  const sc = crossings(salt, a, b, SUN_HORIZON);
  const twilight = {};
  for (const [k, lvl] of Object.entries(TWILIGHT)) {
    const cs = crossings(salt, a, b, lvl);
    twilight[k] = [first(cs, false), first(cs, true)];
  }
  const darkList = intervals(salt, sunLimit, a, b, true);
  const pc = crossings(palt, a, b, PLANET_HORIZON);
  const tr = crossings(j => hourAngle(eph, j, site), a, b, 0, 30).filter(c => c.rising);
  const transit = tr.length ? tr[0].jd : null;
  const high = intervals(palt, minAlt, a, b, false);
  const observable = intersect(darkList, high);
  const n = Math.round((b - a) * 1440 / stepMin) + 1, samples = [];
  for (let i = 0; i < n; i++) {
    const j = a + (b - a) * i / (n - 1), [alt, az] = altaz(eph, 'planet', j, site);
    samples.push({ jd: j, alt, az, sun: salt(j) });
  }
  let maxJd, maxAlt;
  if (transit !== null) { maxJd = transit; maxAlt = palt(transit); }
  else { const s = samples.reduce((p, q) => (q.alt > p.alt ? q : p)); maxJd = s.jd; maxAlt = s.alt; }
  const dark = darkList.length ? darkList.reduce((p, q) => (q[1] - q[0] > p[1] - p[0] ? q : p)) : null;
  return {
    start: a, end: b, sunLimit, minAlt,
    sunset: first(sc, false), sunrise: first(sc, true), twilight, dark,
    rise: first(pc, true), transit, set: first(pc, false),
    maxAlt, maxJd, observable, samples,
    observableMinutes: observable.reduce((s, i) => s + (i[1] - i[0]) * 1440, 0),
  };
}

// --- the disc: orientation, moons and their shadows ------------------------------------------------

// Geometry at a moment (deg, arcsec), as the app's facts panel shows it.
export function geometry(eph, jd) {
  const g = {
    eqd: eph.v('eqd', jd), pold: eph.v('pold', jd), P: eph.v('P', jd), De: eph.v('De', jd),
    Ds: eph.v('Ds', jd), phase: eph.v('phase', jd), illum: eph.v('illum', jd),
    blimb: eph.v('blimb', jd), dist: eph.v('dist', jd), cm: {},
  };
  for (const s of eph.systems()) g.cm[s] = eph.v(`cm_${s}`, jd);
  if (eph.has('ringB')) g.ringB = eph.v('ringB', jd);
  return g;
}

// Direction to the Sun from the planet in the disc frame: x along the equator (+east),
// y along the projected pole (+north), z away from the observer.
export function sunDir(g) {
  const a = g.phase * D, chi = (g.blimb - g.P) * D;
  return [Math.sin(a) * Math.sin(chi), Math.sin(a) * Math.cos(chi), -Math.cos(a)];
}

// First hit of the ray p + s*u (s > 0) on the planet (unit equatorial radius, polar k), or null.
function hit(p, u, k) {
  const A = u[0] * u[0] + (u[1] / k) ** 2 + u[2] * u[2];
  const B = 2 * (p[0] * u[0] + p[1] * u[1] / (k * k) + p[2] * u[2]);
  const C = p[0] * p[0] + (p[1] / k) ** 2 + p[2] * p[2] - 1;
  const disc = B * B - 4 * A * C;
  if (disc < 0) return null;
  const s = (-B - Math.sqrt(disc)) / (2 * A);
  return s > 0 ? [p[0] + s * u[0], p[1] + s * u[1], p[2] + s * u[2]] : null;
}

// Every moon at a moment: offsets in equatorial radii, its state and its shadow on the disc.
export function moonsAt(eph, jd, g = geometry(eph, jd)) {
  const k = g.pold / g.eqd, sun = sunDir(g), anti = sun.map(x => -x), out = [];
  for (const m of eph.moons()) {
    const p = [eph.v(`moon_${m.name}_x`, jd), eph.v(`moon_${m.name}_y`, jd), eph.v(`moon_${m.name}_z`, jd)];
    const onDisc = p[0] ** 2 + (p[1] / k) ** 2 < 1;
    const sh = hit(p, anti, k);
    out.push({
      name: m.name, r: m.radius_km / eph.info.eq_radius_km, x: p[0], y: p[1], z: p[2],
      transit: onDisc && p[2] < 0, occulted: onDisc && p[2] > 0, eclipsed: !!hit(p, sun, k),
      shadow: sh && sh[2] < 0 ? [sh[0], sh[1]] : null,
    });
  }
  return out;
}

// --- events at a site -------------------------------------------------------------------------------

// GRS on the central meridian: CM II crosses the GRS longitude (drifting from its epoch).
export function grsLon(grs, jd) {
  return (((grs.lon_ii + grs.drift_deg_per_month * (jd - grs.epoch_jd) / (365.25 / 12)) % 360) + 360) % 360;
}

export function grsTransits(eph, grs, a, b) {
  const d = j => ((eph.v('cm_II', j) - grsLon(grs, j) + 540) % 360) - 180;
  const out = [], step = 10 / 1440;
  let x0 = a, y0 = d(a);
  for (let x1 = a + step; x1 <= b + step; x1 += step) {
    const y1 = d(x1);
    if (y0 < 0 && y1 >= 0) {
      let lo = x0, hi = x1;
      for (let i = 0; i < 14; i++) { const m = (lo + hi) / 2; if (d(m) >= 0) hi = m; else lo = m; }
      const t = (lo + hi) / 2;
      if (t >= a && t <= b) out.push(t);
    }
    x0 = x1; y0 = y1;
  }
  return out;
}

// Events of a night with the site's view: altitudes at both ends and whether any / all is observable.
export function nightEvents(eph, a, b, site, sunLimit, minAlt, grs) {
  const evs = eph.events(a, b).map(e => ({ kind: e.k, moons: e.m, a: e.a, b: e.b, hiddenA: !!e.ha, hiddenB: !!e.hb, note: e.note || '' }));
  if (grs && eph.has('cm_II') && eph.planet === 'jupiter')
    for (const t of grsTransits(eph, grs, a, b)) evs.push({ kind: 'grs', moons: [], a: t, b: t, note: `GRS at L2 ${grsLon(grs, t).toFixed(0)}°` });
  for (const e of evs) {
    const n = Math.max(2, Math.ceil((e.b - e.a) * 1440 / 5) + 1);
    let any = false, all = true;
    for (let i = 0; i < n; i++) {
      const j = e.a + (e.b - e.a) * i / (n - 1);
      const ok = altaz(eph, 'sun', j, site)[0] < sunLimit && altaz(eph, 'planet', j, site)[0] > minAlt;
      any = any || ok; all = all && ok;
    }
    e.altA = altaz(eph, 'planet', e.a, site)[0];
    e.observable = all ? 'all' : any ? 'part' : 'none';
  }
  return evs.sort((p, q) => p.a - q.a || (p.kind < q.kind ? -1 : 1));
}

// --- constellation and brightness ------------------------------------------------------------------------
// Precession (IAU 1976, Lieske et al. 1977) from the equator and equinox of jd0 to those of jd1: RA/Dec in degrees.
export function precess(ra, dec, jd0, jd1) {
  const T = (jd0 - 2451545) / 36525, t = (jd1 - jd0) / 36525, as = D / 3600;
  const zeta = ((2306.2181 + 1.39656 * T - 0.000139 * T * T) * t + (0.30188 - 0.000344 * T) * t * t + 0.017998 * t ** 3) * as;
  const z = ((2306.2181 + 1.39656 * T - 0.000139 * T * T) * t + (1.09468 + 0.000066 * T) * t * t + 0.018203 * t ** 3) * as;
  const th = ((2004.3109 - 0.8533 * T - 0.000217 * T * T) * t - (0.42665 + 0.000217 * T) * t * t - 0.041833 * t ** 3) * as;
  const a0 = ra * D + zeta, d0 = dec * D;
  const A = Math.cos(d0) * Math.sin(a0);
  const B = Math.cos(th) * Math.cos(d0) * Math.cos(a0) - Math.sin(th) * Math.sin(d0);
  const C = Math.sin(th) * Math.cos(d0) * Math.cos(a0) + Math.cos(th) * Math.sin(d0);
  return [((Math.atan2(A, B) + z) / D % 360 + 360) % 360, Math.asin(Math.max(-1, Math.min(1, C))) / D];
}
const B1875 = 2405889.258550475;
const firstAbove = (arr, x, right) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (right ? arr[m] <= x : arr[m] < x) lo = m + 1; else hi = m; } return lo; };
// The constellation a position of date lies in (IAU boundaries, as Skyfield's lookup): needs constellations.js.
export function constellation(ra, dec, jd) {
  const C = globalThis.CONSTELLATIONS;
  if (!C) return '';
  // true equator of date -> mean (main nutation term only, ~17"), then precess to B1875
  const T = (jd - 2451545) / 36525, Om = (125.04452 - 1934.136261 * T) * D, eps = 23.4393 * D;
  const dpsi = -17.2 / 3600 * Math.sin(Om), deps = 9.2 / 3600 * Math.cos(Om), a = ra * D, dd = dec * D;
  const ram = ra - ((Math.cos(eps) + Math.sin(eps) * Math.sin(a) * Math.tan(dd)) * dpsi - Math.cos(a) * Math.tan(dd) * deps);
  const decm = dec - (Math.sin(eps) * Math.cos(a) * dpsi + Math.sin(a) * deps);
  const [r, d] = precess(ram, decm, jd, B1875);
  const i = firstAbove(C.ra, r / 15, false), j = firstAbove(C.dec, d, true);
  const runs = C.rows[i];
  for (let k = 0, n = 0; k < runs.length; k += 2) { n += runs[k + 1]; if (j < n) return C.names[runs[k]]; }
  return '';
}
// Apparent V magnitude (Mallama & Hilton 2018, as in Skyfield's magnitudelib; Mars without its rotation and
// season terms). r, delta in au, phase in degrees; Saturn and Uranus need the sub-Earth and sub-Sun latitudes.
export function magnitude(planet, r, delta, ph, o = {}) {
  const L5 = 5 * Math.log10(r * delta), y = o.year || 2026;
  switch (planet) {
    case 'mercury': return -0.613 + L5 + 6.328e-2 * ph - 1.6336e-3 * ph ** 2 + 3.3644e-5 * ph ** 3 - 3.4265e-7 * ph ** 4 + 1.6893e-9 * ph ** 5 - 3.0334e-12 * ph ** 6;
    case 'venus': return ph < 163.7
      ? -4.384 + L5 - 1.044e-3 * ph + 3.687e-4 * ph ** 2 - 2.814e-6 * ph ** 3 + 8.938e-9 * ph ** 4
      : -4.384 + L5 + 236.05828 + 4.384 - 2.81914 * ph + 8.39034e-3 * ph ** 2;
    case 'mars': return ph <= 50 ? -1.601 + L5 + 2.267e-2 * ph - 1.302e-4 * ph ** 2 : -0.367 + L5 - 0.02573 * ph + 0.0003445 * ph ** 2;
    case 'jupiter': {
      if (ph <= 12) return -9.395 + L5 + (6.16e-4 * ph - 3.7e-4) * ph;
      const p = ph / 180;
      return -9.428 + L5 - 2.5 * Math.log10(((((-1.876 * p + 2.809) * p - 0.062) * p - 0.363) * p - 1.507) * p + 1);
    }
    case 'saturn': {
      const prod = (o.sunLat || 0) * (o.earthLat || 0), b = prod >= 0 ? Math.sqrt(prod) : 0, s = Math.sin(b * D);
      return ph <= 6.5 && b <= 27 ? -8.914 + L5 - 1.825 * s + 0.026 * ph - 0.378 * s * Math.exp(-2.25 * ph) : NaN;
    }
    case 'uranus': return -7.11 + L5 - 0.00084 * (Math.abs(o.sunLat || 0) + Math.abs(o.earthLat || 0)) / 2 + (ph > 3.1 ? (1.045e-4 * ph + 6.587e-3) * ph : 0);
    case 'neptune': {
      const m = Math.min(-6.89, Math.max(-7, -6.89 - 0.0054 * (y - 1980))) + L5;
      return ph > 1.9 ? m + 7.944e-3 * ph + 9.617e-5 * ph ** 2 : m;
    }
  }
  return NaN;
}

// --- for imagers: atmosphere and seasons --------------------------------------------------------------

// n - 1 of dry air (Edlen 1966 standard air, scaled to P and T), as the app's ADC helper uses
export function refractivity(um, hPa = 1013.25, tC = 10) {
  const s2 = (1 / um) ** 2;
  return (8342.13 + 2406030 / (130 - s2) + 15997 / (38.9 - s2)) * 1e-8 * (hPa / 1013.25) * (288.15 / (273.15 + tC));
}
// red and blue images of a point pulled apart by the air (arcsec) at that altitude, a colour camera's B (0.47 um) and R (0.62 um)
export function dispersionArcsec(alt, elevM = 0, blueUm = 0.47, redUm = 0.62) {
  const p = 1013.25 * Math.exp(-elevM / 8434), a = Math.max(alt, 3);
  return (refractivity(blueUm, p) - refractivity(redUm, p)) / Math.tan(a * D) * 206264.806;
}
// refraction (deg) for an airless altitude, Saemundsson (1986), 10 C and 1010 hPa
export function refractionDeg(alt) {
  if (alt < -1.5) return 0;
  return 1.02 / Math.tan((alt + 10.3 / (alt + 5.11)) * D) / 60;
}
// Mars' areocentric solar longitude Ls (deg), Allison & McEwen (2000), good to about 0.01 deg
export function marsLs(jd) {
  const t = jd - 2451545, M = (19.3871 + 0.52402073 * t) * D, a = 270.3871 + 0.524038496 * t;
  const A = [0.0071, 0.0057, 0.0039, 0.0037, 0.0021, 0.002, 0.0018], tau = [2.2353, 2.7543, 1.1177, 15.7866, 2.1354, 2.4694, 32.8493];
  const phi = [49.409, 168.173, 191.837, 21.736, 15.704, 95.528, 49.095];
  let pbs = 0; for (let i = 0; i < 7; i++) pbs += A[i] * Math.cos((0.985626 * t / tau[i] + phi[i]) * D);
  const eq = (10.691 + 3e-7 * t) * Math.sin(M) + 0.623 * Math.sin(2 * M) + 0.05 * Math.sin(3 * M) + 0.005 * Math.sin(4 * M) + 0.0005 * Math.sin(5 * M) + pbs;
  return (((a + eq) % 360) + 360) % 360;
}
export function marsSeason(ls) {
  const n = ['northern spring', 'northern summer', 'northern autumn', 'northern winter'][Math.floor(ls / 90) % 4];
  return ls >= 180 && ls <= 330 ? n + ' · dust storm season' : n;
}
// angle between the planet and the Sun as seen from Earth (deg), east (evening) or west (morning)
export function elongation(eph, jd) {
  const ra = eph.v('ra', jd) * D, de = eph.v('dec', jd) * D, rs = eph.v('sun_ra', jd) * D, ds = eph.v('sun_dec', jd) * D;
  const c = Math.sin(de) * Math.sin(ds) + Math.cos(de) * Math.cos(ds) * Math.cos(ra - rs);
  const east = Math.sin(ra - rs) > 0;
  return { deg: Math.acos(Math.max(-1, Math.min(1, c))) / D, side: east ? 'east' : 'west' };
}
// dichotomy: the next moment (within the data loaded) when the disc is half lit
export function dichotomy(eph, jd, days = 250) {   // the next one only
  let best = null;
  for (const dir of [1]) {
    let a = jd, fa = eph.covers(a) ? eph.v('illum', a) - 0.5 : null;
    for (let k = 1; k <= days && fa !== null; k++) {
      const b = jd + dir * k; if (!eph.covers(b)) break;
      const fb = eph.v('illum', b) - 0.5;
      if (fa * fb <= 0) {
        let lo = a, hi = b, flo = fa;
        for (let i = 0; i < 30; i++) { const m = (lo + hi) / 2, fm = eph.v('illum', m) - 0.5; if (flo * fm <= 0) hi = m; else { lo = m; flo = fm; } }
        const t = (lo + hi) / 2; if (best === null || Math.abs(t - jd) < Math.abs(best - jd)) best = t; break;
      }
      a = b; fa = fb;
    }
  }
  return best;
}
