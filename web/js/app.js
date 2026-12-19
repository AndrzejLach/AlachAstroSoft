// AlachPlanets (was "AlachAstro Planets", "Planet tonight"): the page. Layout and look from the approved concept (docs/design/ephemeris-web.md §4);
// numbers from ephem.js over the packs that `derot web build` writes into data/.
import {
  D, Pack, Ephemeris, jdFromMs, msFromJd, nightOf, tonightOf, nightPlan, altaz, airmass, parallactic,
  geometry, moonsAt, sunDir, nightEvents, grsLon, SUN_HORIZON, gast, constellation, magnitude, moonInfo,
  dispersionArcsec, refractionDeg, marsLs, marsSeason, elongation, dichotomy,
} from './ephem.js';

const $ = id => document.getElementById(id);
const NAMES = { mercury: 'Mercury', venus: 'Venus', mars: 'Mars', jupiter: 'Jupiter', saturn: 'Saturn', uranus: 'Uranus', neptune: 'Neptune' };
const MOON_COLOURS = { Io: '#E8B54D', Europa: '#e7eaec', Ganymede: '#8ED6FF', Callisto: '#93a0a8' };
const PALETTE = ['#E8B54D', '#e7eaec', '#8ED6FF', '#93a0a8', '#c9a7ff', '#E2B65C', '#7fd1a6', '#d98c6a'];
const KIND = {
  transit: 'transit', shadow: 'shadow transit', occultation: 'occultation', eclipse: 'eclipse',
  'double-shadow': 'double shadow transit', grs: 'GRS on the central meridian',
  'ring-occultation': 'behind the rings', 'ring-shadow': 'shadow on the rings',
};
// Natural colours of the moons on the disc (approximate true colour; the label colours stay the chart's)
const MOON_NATURAL = {
  Io: [236, 214, 120], Europa: [236, 228, 212], Ganymede: [184, 170, 150], Callisto: [132, 120, 104],
  Mimas: [200, 198, 194], Enceladus: [246, 248, 250], Tethys: [236, 235, 230], Dione: [222, 220, 214],
  Rhea: [210, 204, 194], Titan: [222, 166, 84], Hyperion: [182, 158, 128], Iapetus: [168, 154, 134],
  Phobos: [128, 116, 104], Deimos: [156, 142, 124],
  Miranda: [196, 196, 196], Ariel: [214, 214, 216], Umbriel: [138, 138, 142], Titania: [192, 186, 180], Oberon: [172, 160, 148],
  Triton: [226, 212, 206],
};
const rgb = (c, k) => `rgb(${c.map(v => Math.round(Math.min(255, v * k))).join(',')})`;
const PLAIN = { mercury: [168, 160, 150], venus: [232, 220, 190], mars: [200, 120, 80], jupiter: [225, 205, 175], saturn: [220, 200, 160], uranus: [170, 215, 220], neptune: [110, 150, 220] };
const BELTS = [['NTB', 24], ['NEB', 12], ['EZ', 0], ['SEB', -14], ['STB', -27]];
const GRS_LAT = -22.5;
// Mars: the classical albedo features and big landforms an imager sees, [name, lat N, lon E] (planetocentric,
// approximate centres from the IAU Gazetteer of Planetary Nomenclature); the CM is west longitude, so W = 360 - E
const MARS_FEATURES = [
  ['Syrtis Major', 8.4, 69.5], ['Hellas', -42.4, 70.5], ['Isidis', 13.9, 87.6], ['Utopia', 46.7, 117.5],
  ['Mare Tyrrhenum', -20, 105], ['Elysium', 24.8, 146.9], ['Mare Cimmerium', -22, 145], ['Amazonis', 25.6, 196],
  ['Mare Sirenum', -30, 205], ['Olympus Mons', 18.7, 226.2], ['Tharsis', 0, 247], ['Solis Lacus', -26, 270],
  ['Valles Marineris', -13.9, 300.8], ['Mare Erythraeum', -25, 320], ['Argyre', -49.7, 316], ['Chryse', 28.4, 320],
  ['Mare Acidalium', 46.7, 330], ['Sinus Meridiani', -5, 0], ['Sinus Sabaeus', -8, 20], ['Arabia', 22.8, 5],
];
// the page's accent, from the CSS (--acc), so the chart follows a colour change
const ACC = getComputedStyle(document.documentElement).getPropertyValue('--acc').trim() || '#8ED6FF';
const ZOOM = [1e-7, 1.8]; // the disc's zoom range (1 = default size); the real floor is zoomMin(): ~90 deg of sky across the window
const FIELD_MAX = 90; // deg across the window at the furthest zoom-out

const params = new URLSearchParams(location.search);
// embed=1: shown inside another page (the Astro gallery's overlay). It reads the visitor's settings but never
// writes them (changes live for this view only), takes the site from lat/lon, asks for no location
const EMBED = params.get('embed') === '1';
const mem = {};
const store = {
  get(k, d) { if (k in mem) return mem[k]; try { const v = localStorage.getItem('pt.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { if (EMBED) { mem[k] = v; return; } try { localStorage.setItem('pt.' + k, JSON.stringify(v)); } catch { /* private mode */ } },
};
const siteParam = (() => { const la = parseFloat(params.get('lat')), lo = parseFloat(params.get('lon')); return Math.abs(la) <= 90 && Math.abs(lo) <= 180 ? { lat: la, lon: lo } : null; })();

let manifest = null, eph = null, plan = null, events = [], strip = null;
const ephs = {}, textures = {};
const DEV_ZONE = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch { return 'UTC'; } })();
const st = {
  planet: params.get('p') || store.get('planet', 'jupiter'),
  site: siteParam || store.get('site', { lat: 52.0, lon: 20.0 }),
  ymd: null, cur: null, sky: store.get('sky', true), names: store.get('names', true), orbits: store.get('orbits', true), grid: store.get('grid', true), axis: store.get('axis', true),
  showOut: false, openEv: null, grs: null, alim: (v => (Number.isFinite(v) ? v : null))(store.get('alim', null)), tz: store.get('tz', 'local') === 'ut' ? 'ut' : 'local', zone: store.get('zone', null) || DEV_ZONE, zoom: Math.min(ZOOM[1], Math.max(ZOOM[0], store.get('zoom', 1))), skyMode: store.get('skyMode', 'a'), tab: store.get('tab', 'e'), mt: '',
};

// --- formatting ---------------------------------------------------------------------------------------
const dicho = {};   // next dichotomy per planet and 10-day span (Moment panel)
const pad = n => String(n).padStart(2, '0');
// One time everywhere: UT or the browser's local time (the time setting in the top bar).
// "local time" is the site's time zone (an IANA zone kept with the site; this device's zone until one is chosen),
// so planning for another place shows that place's clock
const zoneFmt = {};
const zoneOff = (zone, ms) => { // the zone's offset from UT at that instant, in ms
  try {
    const f = zoneFmt[zone] ||= new Intl.DateTimeFormat('en-US', { timeZone: zone, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' });
    const p = Object.fromEntries(f.formatToParts(new Date(ms)).map(x => [x.type, +x.value]));
    return Date.UTC(p.year, p.month - 1, p.day, p.hour % 24, p.minute, p.second) - Math.floor(ms / 1000) * 1000;
  } catch { return -new Date(ms).getTimezoneOffset() * 6e4; }
};
const offMs = ms => (st.tz === 'local' ? zoneOff(st.zone, ms) : 0);
const zoneShort = z => z.split('/').pop().replace(/_/g, ' ');
const hm = jd => { const ms = msFromJd(jd) + 30e3, d = new Date(ms + offMs(ms)); return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()); };
const tzName = () => (st.tz === 'local' ? (st.zone === DEV_ZONE ? 'local time' : `${zoneShort(st.zone)} time`) : 'UT');
const day = jd => { const ms = msFromJd(jd); return new Date(ms + offMs(ms)).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }); };
const span = days => { const m = Math.round(days * 1440); return Math.floor(m / 60) + ' h ' + pad(m % 60) + ' m'; };
const dateLabel = ymd => new Date(Date.UTC(ymd[0], ymd[1] - 1, ymd[2])).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
const iso = ymd => `${ymd[0]}-${pad(ymd[1])}-${pad(ymd[2])}`;
const addDays = (ymd, n) => { const d = new Date(Date.UTC(ymd[0], ymd[1] - 1, ymd[2] + n)); return [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()]; };
const twi = sa => sa > SUN_HORIZON ? 'day' : sa > -6 ? 'civil twilight' : sa > -12 ? 'nautical twilight' : sa > -18 ? 'astronomical twilight' : 'dark';
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const label = e => e.kind === 'grs' ? KIND.grs : `${e.moons.join(' + ')} ${KIND[e.kind] || e.kind}`;
const cmSys = () => (eph.systems().includes('II') ? 'II' : eph.systems().includes('III') ? 'III' : eph.systems().includes('Clouds') ? 'Clouds' : eph.systems()[0]);
const limits = () => {
  const o = manifest.observing;
  return { sun: o.twilight_planets.includes(st.planet) ? 0 : o.sun_limit_deg, alt: st.alim ?? o.min_altitude_deg };
};
const moonColour = (name, i) => MOON_COLOURS[name] || PALETTE[i % PALETTE.length];

// moons' orbital periods (days), as in packs.py: one period is sampled for the orbit lines
const MOON_PERIOD = { Io: 1.769, Europa: 3.551, Ganymede: 7.155, Callisto: 16.689, Mimas: 0.942, Enceladus: 1.370,
  Tethys: 1.888, Dione: 2.737, Rhea: 4.518, Titan: 15.945, Hyperion: 21.28, Iapetus: 79.32, Phobos: 0.319, Deimos: 1.262,
  Miranda: 1.413, Ariel: 2.520, Umbriel: 4.144, Titania: 8.706, Oberon: 13.463, Triton: 5.877 };
// each moon's path over one period centred on the moment, in planet radii (x, y on the sky, z > 0 behind the planet);
// kept per planet and quarter day (the shape barely changes within a night). Parts outside the loaded packs are left out.
let orbitCache = { key: '', paths: [] };
function orbitPaths(j) {
  const key = st.planet + Math.round(j * 4);
  if (orbitCache.key === key) return orbitCache.paths;
  const paths = eph.moons().map(m => {
    const P = MOON_PERIOD[m.name] || 10, n = 180, pts = [];
    for (let i = 0; i <= n; i++) {
      const t = j - P / 2 + P * i / n;
      if (!eph.covers(t)) continue;
      pts.push([eph.v(`moon_${m.name}_x`, t), eph.v(`moon_${m.name}_y`, t), eph.v(`moon_${m.name}_z`, t)]);
    }
    return { name: m.name, pts };
  });
  orbitCache = { key, paths };
  return paths;
}

// --- data ---------------------------------------------------------------------------------------------
// loading indicator: a thin bar at the top and a spinner where the disc is, shown only if a load takes > 150 ms
let pending = 0, busyT = 0;
function busy(p) {
  pending++; loadState();
  return p.finally(() => { pending--; loadState(); });
}
function loadState() {
  clearTimeout(busyT);
  if (pending > 0) busyT = setTimeout(() => document.body.classList.add('loading'), 150);
  else document.body.classList.remove('loading');
}
function fetchPack(stem) { return busy(fetchPack1(stem)); }
async function fetchPack1(stem) {
  const [h, b] = await Promise.all([
    fetch(`data/${stem}.json`).then(r => { if (!r.ok) throw new Error(stem); return r.json(); }),
    fetch(`data/${stem}.bin`).then(r => r.arrayBuffer()),
  ]);
  return new Pack(h, b);
}

async function ephemerisFor(planet, a, b) {
  const years = new Set();
  for (const j of [a - 1, a, b, b + 1]) years.add(new Date(msFromJd(j)).getUTCFullYear());
  const want = [...years].map(y => `${planet}-${y}`).filter(s => manifest.packs.includes(s));
  const cache = ephs[planet] || (ephs[planet] = {});
  await Promise.all(want.filter(s => !cache[s]).map(async s => { cache[s] = await fetchPack(s); }));
  const packs = want.map(s => cache[s]);
  return packs.length ? new Ephemeris(packs) : null;
}

function yearsOf(planet) {
  const ys = manifest.packs.filter(s => s.startsWith(planet + '-')).map(s => +s.split('-')[1]);
  return ys.length ? [Math.min(...ys), Math.max(...ys)] : null;
}

async function texture(planet) {
  if (planet in textures) return textures[planet];
  const meta = manifest.textures[planet];
  textures[planet] = null;
  if (!meta) return null;
  const img = new Image();
  img.src = meta.file;
  try { await busy(img.decode()); } catch { return null; }
  const c = document.createElement('canvas');
  c.width = img.naturalWidth; c.height = img.naturalHeight;
  const x = c.getContext('2d', { willReadFrequently: true });
  x.drawImage(img, 0, 0);
  textures[planet] = { meta, w: c.width, h: c.height, d: x.getImageData(0, 0, c.width, c.height).data };
  schedule();
  return textures[planet];
}

// --- computing a night -------------------------------------------------------------------------------
async function full(keepCur = false) {
  const site = st.site, lim = limits();
  $('vh').textContent = 'Loading…';
  const nb = [jdFromMs(Date.UTC(st.ymd[0], st.ymd[1] - 1, st.ymd[2], 12)) - site.lon / 360];
  nb.push(nb[0] + 1);
  eph = await ephemerisFor(st.planet, nb[0], nb[1]);
  texture(st.planet);
  const yr = yearsOf(st.planet);
  if (!eph || !eph.covers(nb[0]) || !eph.covers(nb[1])) {
    plan = null;
    $('vh').textContent = 'No data for this night'; $('vh').className = 'no';
    $('vw').textContent = yr ? `This page covers ${yr[0]}–${yr[1]}.` : ''; $('vb').textContent = '';
    $('facts').innerHTML = ''; $('ev').innerHTML = ''; $('sky').innerHTML = '';
    nightLabel();
    return;
  }
  plan = nightPlan(eph, st.ymd, site, lim.sun, lim.alt);
  events = eph.moons().length || st.planet === 'jupiter'
    ? nightEvents(eph, plan.start, plan.end, site, lim.sun, lim.alt, st.planet === 'jupiter' ? st.grs : null) : [];
  strip = moonStrip();
  const now = jdFromMs(Date.now());
  if (!keepCur || st.cur === null || st.cur < plan.start || st.cur > plan.end)
    st.cur = now >= plan.start && now <= plan.end ? now : best();
  header(); evlist(); schedule();
  // a new planet or night fades in (CSS .swap); dragging the moment or retyping the site does not
  const key = st.planet + st.ymd.join('-');
  if (key !== lastKey) { if (lastKey) swapIn(['disc', 'vbox', 'ev', 'sky']); lastKey = key; }
}
let lastKey = '';
function swapIn(ids) {
  // the disc crossfades: the old picture stays on top in a copy and fades out while the new one fades in
  const dc = $('disc');
  if (ids.includes('disc') && dc.width && !matchMedia('(prefers-reduced-motion:reduce)').matches) {
    for (const g of document.querySelectorAll('canvas.discghost')) g.remove();
    const g = document.createElement('canvas'); g.className = 'discghost'; g.width = dc.width; g.height = dc.height;
    g.getContext('2d').drawImage(dc, 0, 0); dc.after(g);
    g.addEventListener('animationend', () => g.remove());
  }
  for (const id of ids) { const el = $(id); if (!el) continue; el.classList.remove('swap'); void el.offsetWidth; el.classList.add('swap'); }
}

function best() { return bestOf(plan); }
function bestOf(plan) {
  if (plan.observable.length) {
    const w = plan.observable.reduce((p, q) => (q[1] - q[0] > p[1] - p[0] ? q : p));
    const s = plan.samples.filter(s => s.jd >= w[0] && s.jd <= w[1]);
    if (plan.transit && plan.transit >= w[0] && plan.transit <= w[1]) return plan.transit;
    return s.length ? s.reduce((p, q) => (q.alt > p.alt ? q : p)).jd : (w[0] + w[1]) / 2;
  }
  const dark = plan.samples.filter(s => s.sun < plan.sunLimit);
  return (dark.length ? dark : plan.samples).reduce((p, q) => (q.alt > p.alt ? q : p)).jd;
}

function moonStrip() {
  if (!eph.moons().length) return null;
  const n = 480, out = { jd: [], moons: {} };
  for (const m of eph.moons()) out.moons[m.name] = [];
  for (let i = 0; i <= n; i++) {
    const j = plan.start + (plan.end - plan.start) * i / n;
    out.jd.push(j);
    for (const m of moonsAt(eph, j)) out.moons[m.name].push(m);
  }
  return out;
}

// --- panels ----------------------------------------------------------------------------------------------
function nightLabel() {
  $('nightlbl').textContent = 'Night of ' + dateLabel(st.ymd);
  const yr = yearsOf(st.planet);
  // the last night with data is 30 Dec of the last year (the night of 31 Dec ends in the next year)
  const n = st.ymd[0] * 10000 + st.ymd[1] * 100 + st.ymd[2];
  $('prev').disabled = !!yr && n <= yr[0] * 10000 + 101;
  $('next').disabled = !!yr && n >= yr[1] * 10000 + 1230;
}

// small line icons for the night's facts (sun on the horizon, moon, planet rising / at the top, dawn)
const FICON = {
  sunset: '<path d="M2 12.5h12" /><path d="M4.5 12.5a3.5 3.5 0 0 1 7 0" /><path d="M8 3.5v3M5.8 7.3 6.6 8M10.2 7.3 9.4 8" /><path d="M6.6 4.9 8 6.3l1.4-1.4" />',
  dark: '<path d="M10.8 2.6A5.6 5.6 0 1 0 13.4 11 4.6 4.6 0 0 1 10.8 2.6z" /><path d="M13 3.2v1.6M12.2 4h1.6" />',
  rise: '<path d="M2 12.5h12" /><circle cx="8" cy="7.5" r="2.4" /><path d="M8 1.8v1.4" /><path d="M6.6 2.9 8 1.5l1.4 1.4" />',
  transit: '<path d="M2 13.5c2-6 10-6 12 0" stroke-dasharray="1.6 1.6" /><circle cx="8" cy="5" r="2.2" /><path d="M8 8.5v4" />',
  dawn: '<path d="M2 12.5h12" /><path d="M4.5 12.5a3.5 3.5 0 0 1 7 0" /><path d="M8 6.3v-3M5.8 7.3 6.6 8M10.2 7.3 9.4 8" /><path d="M6.6 4.9 8 3.5l1.4 1.4" />',
};

function header() {
  nightLabel();
  const vh = $('vh'), lim = limits(), name = NAMES[st.planet];
  if (plan.observable.length) {
    const w = plan.observable.reduce((p, q) => (q[1] - q[0] > p[1] - p[0] ? q : p)), b = best();
    vh.textContent = span(plan.observableMinutes / 1440) + ' observable'; vh.className = 'yes';
    $('vw').innerHTML = `<strong>${hm(w[0])} – ${hm(w[1])}</strong> ${tzName()}` +
      (plan.observable.length > 1 ? ` · ${plan.observable.length} stretches` : '');
    const ab = altaz(eph, 'planet', b, st.site)[0], am = airmass(ab);
    const dsp = dispersionArcsec(ab, st.site.elev || 0);
    $('vb').innerHTML = `<button class="linkbtn" data-go="${b}" title="Show this moment">Best ${hm(b)}</button> · ${ab.toFixed(0)}° high` + (am ? ` · airmass ${am.toFixed(2)}` : '')
      + ` · <span title="How far the air pulls red and blue apart at this altitude (colour camera R and B)${dsp > 0.5 ? '; an ADC corrects it' : ''}">dispersion ${dsp.toFixed(1)}″</span>`;
  } else {
    vh.textContent = `${name} is not observable this night`; vh.className = 'no';
    const b = best(), ab = altaz(eph, 'planet', b, st.site)[0];
    $('vw').textContent = `In darkness it reaches ${ab.toFixed(0)}° at ${hm(b)} ${tzName()} · limit ${lim.alt}°, Sun below ${lim.sun}°`;
    $('vb').textContent = '';
  }
  // context: where it is among the stars and how bright and big, at the best moment (or the middle of the night)
  {
    const j = plan.observable.length ? best() : (plan.start + plan.end) / 2, g = geometry(eph, j);
    const ra = eph.v('ra', j), dec = eph.v('dec', j), con = constellation(ra, dec, j);
    const kk = (eph.info.polar_radius_km / eph.info.eq_radius_km) ** 2, cen = x => Math.atan(kk * Math.tan(x * D)) / D;
    const mg = magnitude(st.planet, eph.v('sundist', j), eph.v('dist', j), g.phase ?? eph.v('phase', j),
      { year: 2000 + (j - 2451545) / 365.25, sunLat: st.planet === 'saturn' ? cen(g.Ds) : g.Ds, earthLat: st.planet === 'saturn' ? cen(g.De) : g.De });
    const sz = g.eqd >= 10 ? g.eqd.toFixed(1) : g.eqd.toFixed(2);
    $('vc').textContent = [con && `${name} in ${con}`, isFinite(mg) && `mag ${mg < 0 ? '−' : ''}${Math.abs(mg).toFixed(1)}`, `${sz}″ across`].filter(Boolean).join(' · ');
  }
  const dark = plan.dark;
  const rows = [['Sunset', plan.sunset], [lim.sun === 0 ? 'Sun down' : 'Dark', dark && dark[0] > plan.start ? dark[0] : null],
    ['Rises', plan.rise], ['Transit', plan.transit], [lim.sun === 0 ? 'Sunrise' : 'Dawn', lim.sun === 0 ? plan.sunrise : dark && dark[1] < plan.end ? dark[1] : null]];
  const ic = [FICON.sunset, FICON.dark, FICON.rise, FICON.transit, FICON.dawn];
  // the Sun's events warm, darkness cool, the planet's own events in the accent
  const tint = ['#F2A15F', '#7C93E8', 'var(--acc)', 'var(--acc)', '#EFC77A'];
  $('facts').innerHTML = rows.map(([k, v], i) => `<div><dt><svg viewBox="0 0 16 16" aria-hidden="true" style="color:${tint[i]}">${ic[i]}</svg>${k}</dt><dd>${v ? hm(v) : '–'}</dd></div>`).join('');
}

function moment() {
  if (!plan) return;
  const j = st.cur, g = geometry(eph, j), [a, z] = altaz(eph, 'planet', j, st.site), sa = altaz(eph, 'sun', j, st.site)[0], lim = limits();
  $('mh').textContent = 'At ' + hm(j);
  // the disc in words, for screen readers: where each moon is
  const ms = eph.moons().length ? moonsAt(eph, j, g).map(m => m.transit ? `${m.name} in front of the planet`
    : m.occulted ? `${m.name} behind the planet` : `${m.name} ${Math.abs(m.x).toFixed(1)} radii ${m.x > 0 ? 'east' : 'west'}`
      + (m.eclipsed ? ', in the shadow' : '')).concat(moonsAt(eph, j, g).filter(m => m.shadow).map(m => `${m.name}'s shadow on the planet`)) : [];
  $('disc').setAttribute('aria-label', `${NAMES[st.planet]} at ${hm(j)} ${tzName()}, ${a.toFixed(0)}° high` + (ms.length ? '. ' + ms.join('; ') + '.' : '.'));
  $('ms').textContent = tzName() + ' · ' + day(j);
  // three groups (where the planet is, what the air does to the picture, the disc), one short value per line and
  // any detail after it, muted; the explanation of each row on hover
  const am = airmass(a), dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'], up = a > -1, rf = up ? refractionDeg(a) : 0;
  const rows = [['#', 'Sky'],
    ['Altitude', a.toFixed(1) + '°', a < lim.alt, up ? `+${(rf * 60).toFixed(1)}′ refraction` : '', 'Airless altitude; the air lifts what you see by the refraction'],
    ['Airmass', am ? am.toFixed(2) : '–', a < lim.alt],
    ['Azimuth', z.toFixed(0) + '°', false, dirs[Math.round(z / 45) % 8]],
    ['Sun', sa.toFixed(0) + '°', sa > lim.sun, twi(sa)]];
  // the Moon: a bright one near the planet brightens the sky around it
  const mo = moonInfo(eph, j, st.site);
  rows.push(['Moon', (mo.lit * 100).toFixed(0) + ' % lit', mo.alt > 0 && mo.lit > 0.5 && mo.away < 15,
    `${mo.alt > 0 ? mo.alt.toFixed(0) + '° high' : 'down'} · ${mo.away.toFixed(0)}° away`, 'Moon phase, altitude and distance from the planet']);
  // for imagers: the air spreads the colours (an ADC takes that out) and turns the picture against the sky
  if (up) {
    const dsp = dispersionArcsec(a, st.site.elev || 0);
    rows.push(['#', 'Imaging'],
      ['Dispersion', dsp.toFixed(2) + '″', dsp > 1.5, `${(dsp / g.eqd * 100).toFixed(0)} % of disc${dsp > 0.5 ? ' · use ADC' : ''}`, 'Red to blue (0.62 to 0.47 µm) spread from the atmosphere; above ~0.5″ an ADC helps'],
      ['Parallactic', parallactic(eph, j, st.site).toFixed(1) + '°', false, '', 'Angle between celestial north and the zenith direction: the axis of dispersion']);
  }
  rows.push(['#', 'Disc'],
    ...Object.entries(g.cm).map(([s, v]) => [`CM ${s}`, v.toFixed(1) + '°', false, '', `Central meridian longitude, System ${s}`]),
    ['Diameter', g.eqd.toFixed(2) + '″', false, '', 'Equatorial diameter'],
    ['Pole angle P', g.P.toFixed(2) + '°', false, '', 'Position angle of the north pole, from celestial north through east'],
    ['De · Ds', `${g.De.toFixed(2)}°`, false, `${g.Ds.toFixed(2)}°`, 'Sub-Earth and sub-Solar latitudes']);
  if (g.ringB !== undefined) rows.push(['Ring tilt B', g.ringB.toFixed(2) + '°']);
  if (g.illum < 0.995) rows.push(['Phase', (g.illum * 100).toFixed(1) + ' % lit', false, `angle ${g.phase.toFixed(1)}°`, 'Illuminated fraction and phase angle']);
  if (st.planet === 'mars') { const ls = marsLs(j); rows.push(['Season Ls', ls.toFixed(1) + '°', false, marsSeason(ls).replace('northern ', 'N ').replace(' · dust storm season', ' · dust storms'), 'Areocentric longitude of the Sun; dust storms mostly at Ls 180–330°']); }
  if (st.planet === 'venus' || st.planet === 'mercury') {
    const el = elongation(eph, j); rows.push(['Elongation', el.deg.toFixed(1) + '°', false, `${el.side === 'east' ? 'E · evening' : 'W · morning'} sky`, 'Angle from the Sun']);
    // the next dichotomy can be in next year's data: loaded once, then the panel is drawn again
    const key = st.planet + Math.floor(j / 10), dc = dicho[key];
    if (dc === undefined) { dicho[key] = null; ephemerisFor(st.planet, j, j + 250).then(e => { dicho[key] = e ? dichotomy(e, j) : null; if (dicho[key] !== null) moment(); }); }
    else if (dc !== null) { const d = day(dc).split(' '); rows.push(['Dichotomy', d.slice(1, 3).join(' '), false, d[3], 'The next half-lit phase (theory; observed a few days off)']); }
  }
  $('mkv').innerHTML = rows.map(([k, v, w, n, t]) => k === '#' ? `<dt class="kvg">${v}</dt><dd class="kvg" aria-hidden="true"></dd>`
    : `<dt${t ? ` title="${t}"` : ''}>${k}</dt><dd class="${w ? 'warn' : ''}">${v}${n ? `<small>${n}</small>` : ''}</dd>`).join('');
  const nx = events.filter(e => e.a > j).slice(0, 2);
  $('mnext').innerHTML = nx.length ? nx.map(e => `<dt>${esc(label(e))}</dt><dd>in ${span(e.a - j)}</dd>`).join('') : '<dt>Nothing more tonight</dt><dd></dd>';
  const b = $('badge');
  const show = t => { b.textContent = t; b.style.display = 'block'; };
  if (a < 0) show('Below the horizon at this moment');
  else if (sa > lim.sun) show(`${twi(sa)[0].toUpperCase() + twi(sa).slice(1)} · Sun ${sa.toFixed(0)}° at this moment`);
  else if (a < lim.alt) show(`Low · ${a.toFixed(0)}° (limit ${lim.alt}°)`);
  else b.style.display = 'none';
  $('sky').setAttribute('aria-valuetext', hm(j) + ' ' + tzName());
  for (const li of document.querySelectorAll('#ev li[data-i]')) {
    const e = events[+li.dataset.i];
    li.classList.toggle('on', j >= e.a - 1 / 1440 && j <= e.b + 1 / 1440);
  }
}

// Event symbols drawn like the app's (SF Symbols there): one small glyph per kind, in the moon's colour
const ICON = {
  transit: '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="8" cy="8" r="2.8" fill="none" stroke="currentColor" stroke-width="1.4"/>',
  shadow: '<circle cx="8" cy="8" r="6.5" fill="currentColor"/>',
  occultation: '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8 1.8a6.2 6.2 0 0 0 0 12.4z" fill="currentColor"/>',
  eclipse: '<path d="M10.6 1.9A6.3 6.3 0 1 0 14.1 10 5 5 0 0 1 10.6 1.9z" fill="currentColor"/>',
  'double-shadow': '<circle cx="4.6" cy="8" r="3.6" fill="currentColor"/><circle cx="11.4" cy="8" r="3.6" fill="currentColor"/>',
  'mutual-occultation': '<circle cx="8" cy="6.5" r="4.6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M1.5 14h13" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
  'mutual-eclipse': '<circle cx="5.6" cy="8" r="4.4" fill="currentColor" opacity=".55"/><circle cx="10.4" cy="8" r="4.4" fill="currentColor"/>',
  'ring-occultation': '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="2.4 1.9"/>',
  'ring-shadow': '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M1.8 8a6.2 6.2 0 0 0 12.4 0z" fill="currentColor"/>',
  grs: '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="8" cy="8" r="2.6" fill="currentColor"/>',
};
const evTint = e => {
  if (e.kind === 'grs') return '#C98B6B';
  if (e.kind === 'double-shadow') return '#e7eaec';
  const who = e.kind.startsWith('mutual') ? e.moons[e.moons.length - 1] : e.moons[0];
  return moonColour(who, Math.max(0, eph.moons().findIndex(m => m.name === who)));
};
const evIcon = e => `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true" style="color:${evTint(e)}">${ICON[e.kind] || ICON.grs}</svg>`;

function evlist() {
  const hasMoons = eph.moons().length > 0;
  $('grsrow').hidden = st.planet !== 'jupiter';
  $('evnote').textContent = !hasMoons ? `${NAMES[st.planet]} has no moons.` : events.length ? 'Tonight · times ± 1 min · click one to go there' : 'Tonight';
  $('evnote').title = hasMoons ? 'Times are the centre of the moon or shadow on the limb, as IMCCE gives them, good to about a minute' : '';
  const obs = e => e.observable === 'all' ? '<span class="ok">observable</span>' : e.observable === 'part' ? '<span class="part">partly observable</span>' : '<span class="ko">not observable</span>';
  const hid = (e, end) => (end ? e.hiddenB : e.hiddenA) ? ' title="this contact is hidden behind the planet"' : '';
  // the number of events that can be watched (wholly or partly) tonight, as a badge on the Events tabs
  const nObs = events.filter(e => e.observable === 'all' || e.observable === 'part').length;
  for (const c of document.querySelectorAll('[data-evcnt]')) {
    c.textContent = nObs; c.hidden = !nObs;
    c.parentElement.setAttribute('aria-label', nObs ? `Events, ${nObs} observable` : 'Events');
  }
  // events in the observable window first; the rest under a divider, folded to one line until opened
  // an event with a duration opens to its start, middle and end: each with the planet's altitude, a tap goes there
  // only events of 5 minutes or more open: the times are good to about a minute, so a shorter one (a double shadow of
  // a minute) would show three nearly equal times
  const span3 = e => e.b - e.a >= 5 / 1440;
  const detail = e => {
    const pt = (name, t, hidden) => {
      const al = altaz(eph, 'planet', t, st.site)[0], sun = altaz(eph, 'sun', t, st.site)[0], lim = limits();
      const ok = al > lim.alt && sun < lim.sun;
      const cur = Math.abs(st.cur - t) < 30 / 86400 ? ' cur' : '';
      return `<button data-t="${t}" class="${ok ? 'pt-ok' : 'pt-no'}${cur}"><b>${name}</b><span>${hm(t)}</span><small>${al < 0 ? 'below horizon' : `${al.toFixed(0)}° high`}${hidden ? ' · hidden' : ''}</small></button>`;
    };
    return `<div class="evx">${pt('Start', e.a, e.hiddenA)}${pt('Middle', (e.a + e.b) / 2, false)}${pt('End', e.b, e.hiddenB)}</div>`
      + `<button class="linkbtn evics" data-ics="${evKey(e)}">Add to calendar</button>`;
  };
  const row = (e, i) => `<li data-i="${i}" class="s-${e.observable === 'all' ? 'ok' : e.observable === 'part' ? 'part' : 'ko'}${span3(e) ? ' exp' : ''}${st.openEv === evKey(e) ? ' open' : ''}"${span3(e) ? ` aria-expanded="${st.openEv === evKey(e)}"` : ''}>${evIcon(e)}<span class="t"><span${hid(e, 0)}>${hm(e.a)}</span>${e.b > e.a + 1e-6 ? `–<span${hid(e, 1)}>${hm(e.b)}</span>` : ''}</span>${obs(e)}<span class="what">${esc(label(e))}${e.note && e.kind !== 'grs' ? `<small>${esc(e.note)}</small>` : ''}</span>${st.openEv === evKey(e) && span3(e) ? detail(e) : ''}</li>`;
  const inW = [], outW = [];
  events.forEach((e, i) => (e.observable === 'none' ? outW : inW).push(row(e, i)));
  const fold = outW.length ? `<li class="outhdr"><button id="outbtn" aria-expanded="${st.showOut}">${inW.length ? 'Outside the window' : 'Not observable tonight'} · ${outW.length} ${outW.length === 1 ? 'event' : 'events'}<span class="chev" aria-hidden="true">${st.showOut ? '▴' : '▾'}</span></button></li>` : '';
  $('ev').innerHTML = (inW.join('') + fold + (st.showOut ? outW.join('') : '')) ||
    (hasMoons ? (st.planet === 'uranus' || st.planet === 'neptune'
      ? `<li class="none">No moon events this night: ${NAMES[st.planet]}'s moons pass in front of it only around its equinoxes, years apart.</li>`
      : '<li class="none">No events this night.</li>') : '');
}

// --- tonight's sky ---------------------------------------------------------------------------------------
const skyEl = $('sky');
// below 1024 px: one column (top bar, disc, then one panel); the night, events, moment and the two charts are tabs of it
const MQ = matchMedia('(max-width:1023px)');
// phones: only the tab bar shows at the bottom; a tab opens as a sheet over the page ('' = closed)
function setMt(t) {
  st.mt = t; document.body.dataset.mt = t;
  $('mscrim').hidden = !t;
  for (const b of document.querySelectorAll('#mtabs button[data-mt]')) b.setAttribute('aria-selected', b.dataset.mt === t);
  if (!t) return;
  $('skybody').scrollTop = 0;
  if (t === 'events' || t === 'moment') showTab(t === 'moment');
  if (t === 'alt' || t === 'moons') setSky(t === 'moons' ? 'o' : 'a');
  schedule();
}
function placePanels() {
  const v = $('vbox'), m = document.querySelector('.moment'), sky = document.querySelector('.stage>.sky');
  if (MQ.matches) { const sb = $('skybody'); sb.insertBefore(v, skyEl); sb.insertBefore(m, skyEl); setMt(st.mt || ''); }
  else { document.querySelector('.row2').append(v, m); delete document.body.dataset.mt; showTab(st.tab === 'm'); setSky(st.skyMode); }
}
const mix = (a, b, k) => '#' + [0, 2, 4].map(i => Math.round(parseInt(a.substr(i + 1, 2), 16) * (1 - k) + parseInt(b.substr(i + 1, 2), 16) * k).toString(16).padStart(2, '0')).join('');

function drawSky() {
  if (!plan) return;
  const hasMoons = !!strip, alt = st.skyMode === 'a' || !hasMoons;
  // the plot spans the content width (owner: aligned with the header above it; phones: edge to edge with the page's
  // padding), so the axis labels and lane names sit inside it, on the left, with a dark halo
  const nar = MQ.matches, W = skyEl.clientWidth, H = skyEl.clientHeight, L = nar ? 14 : 0, R = nar ? 14 : 0, t0 = plan.start, t1 = plan.end;
  const AX = `x="${L + 6}" text-anchor="start" paint-order="stroke" stroke="#121518" stroke-width="3"`;
  if (!W || !H) return; // the chart's tab is not shown (phone layout)
  const lim = limits(), RG = st.planet === 'saturn' ? 22 : 28;
  // event lanes above the chart, as in the app: GRS, one per moon, double shadows last (only lanes with events)
  const laneOf = e => e.kind === 'grs' ? -1 : e.kind === 'double-shadow' ? 999
    : Math.max(0, eph.moons().findIndex(m => m.name === (e.kind.startsWith('mutual') ? e.moons[e.moons.length - 1] : e.moons[0])));
  // the lanes sit above the altitude chart only; the moon chart takes their room too (owner: more height for the moons)
  const inNight = events.filter(e => e.b >= t0 && e.a <= t1);
  const lanes = [...new Set(inNight.map(laneOf))].sort((p, q) => p - q), LH = nar ? 13 : 15;
  const top = !alt ? 10 : lanes.length ? 14 + lanes.length * LH : 26, bot = H - 44;
  const X = t => L + (t - t0) / (t1 - t0) * (W - L - R), Y = a => bot - Math.max(0, Math.min(90, a)) / 90 * (bot - top);
  const MY = x => top + (RG - x) / (2 * RG) * (bot - top);
  const S = plan.samples, dx = (W - L - R) / (S.length - 1);
  // the plot has rounded corners (a clip), the observable stretch a green wash fading to the horizon
  let o = `<defs><linearGradient id="obs" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6FD39A" stop-opacity=".34"/><stop offset=".6" stop-color="#6FD39A" stop-opacity=".1"/><stop offset="1" stop-color="#6FD39A" stop-opacity=".02"/></linearGradient>`
    + `<clipPath id="plot"><rect x="${L}" y="${top}" width="${W - L - R}" height="${bot - top}" rx="8"/></clipPath></defs><g clip-path="url(#plot)">`;
  o += S.map(s => `<rect x="${(X(s.jd) - dx / 2).toFixed(1)}" y="${top}" width="${(dx + .6).toFixed(1)}" height="${bot - top}" fill="${mix('#3b4652', '#1c1f23', Math.min(1, Math.max(0, (-s.sun - .833) / 17.2)))}"/>`).join('');
  if (alt) {
    for (const a of [30, 60]) o += `<line x1="${L}" x2="${W - R}" y1="${Y(a)}" y2="${Y(a)}" stroke="rgba(255,255,255,.06)"/>`;
    for (const w of plan.observable) {
      const ws = S.filter(s => s.jd >= w[0] && s.jd <= w[1]);
      o += `<path d="M${X(w[0])} ${Y(0)}${ws.map(s => 'L' + X(s.jd).toFixed(1) + ' ' + Y(s.alt).toFixed(1)).join('')}L${X(w[1])} ${Y(0)}Z" fill="url(#obs)"/>`;
    }
    // twilight names in their bands, faint, along the top of the plot (only where there is room)
    const band = sun => sun > -0.833 ? 0 : sun > -6 ? 1 : sun > -12 ? 2 : sun > -18 ? 3 : 4, BN = ['', 'civil', 'nautical', 'astro', 'night'];
    for (let i = 0; i < S.length;) {
      const k = band(S[i].sun); let e = i; while (e + 1 < S.length && band(S[e + 1].sun) === k) e++;
      const xa = X(S[i].jd), xb = X(S[e].jd);
      if (k && xb - xa > (k === 4 ? 40 : BN[k].length * 6.5 + 10)) o += `<text x="${(xa + xb) / 2}" y="${top + 13}" fill="rgba(147,160,168,.5)" font-size="10.5" text-anchor="middle">${BN[k]}</text>`;
      i = e + 1;
    }
    o += '</g>';
    // inside the plot: 90° below its top edge, 0° above the time axis
    for (const a of [0, 30, 60, 90]) o += `<text ${AX} y="${a === 90 ? Y(a) + 14 : a === 0 ? Y(a) - 5 : Y(a) + 4}" fill="#93a0a8" font-size="12">${a}°</text>`;
    // the observable window's start and end, in green on the time axis
    for (const w of plan.observable) for (const [t, anc] of [[w[0], 'end'], [w[1], 'start']]) {
      const x = X(t);
      o += `<line x1="${x}" x2="${x}" y1="${bot - 6}" y2="${bot + 5}" stroke="#6FD39A" stroke-width="1.5"/>`;
      if (!nar) o += `<text x="${x + (anc === 'end' ? -4 : 4)}" y="${bot - 8}" fill="#6FD39A" font-size="11" font-weight="600" text-anchor="${anc}">${hm(t)}</text>`;
    }
    o += `<line x1="${L}" x2="${W - R}" y1="${Y(lim.alt)}" y2="${Y(lim.alt)}" stroke="#E2B65C" stroke-dasharray="5 4" opacity=".8"/><text x="${L + 34}" y="${Y(lim.alt) - 6}" fill="#E2B65C" font-size="12" paint-order="stroke" stroke="#121518" stroke-width="3">limit ${lim.alt}°</text>`;
    let d = '', prev = false;
    for (const s of S) { const up = s.alt > -1; d += up ? (prev ? 'L' : 'M') + X(s.jd).toFixed(1) + ' ' + Y(s.alt).toFixed(1) : ''; prev = up; }
    o += `<path d="${d}" fill="none" stroke="#7d878e" stroke-width="1.2"/>`;
    for (const w of plan.observable) {
      const ws = S.filter(s => s.jd >= w[0] && s.jd <= w[1]);
      o += `<path d="${ws.map((s, i) => (i ? 'L' : 'M') + X(s.jd).toFixed(1) + ' ' + Y(s.alt).toFixed(1)).join('')}" fill="none" stroke="${mix(PLANET_COL[st.planet] || '#f3f5f6', '#f3f5f6', 0.35)}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`;
    }
    if (plan.maxAlt > 0) o += `<circle cx="${X(plan.maxJd)}" cy="${Y(plan.maxAlt)}" r="3" fill="#e7eaec"/>`;
    const short = n => n.slice(0, 2), clip = t => Math.max(t0, Math.min(t1, t));
    const labelled = new Set();
    // a faint guide line along each lane, under its bars, so a label and its events read as one row
    for (let li = 0; li < lanes.length; li++) o += `<line x1="${L}" x2="${W - R}" y1="${6 + li * LH + 3.5}" y2="${6 + li * LH + 3.5}" stroke="rgba(231,234,236,.11)" stroke-width="1"/>`;
    for (const e of inNight.sort((p, q) => p.a - q.a)) {
      const li = lanes.indexOf(laneOf(e)), y = 6 + li * LH, c = evTint(e), tt = `<title>${hm(e.a)}${e.b > e.a + 1e-6 ? '–' + hm(e.b) : ''} ${esc(label(e))}</title>`;
      const xa = X(clip(e.a)), xb = X(clip(e.b));
      // the GRS: a faint bar while it is on the side facing us (a quarter turn either side of the transit, from
      // System II's rate) and the dot at the transit
      if (e.kind === 'grs') {
        const q = 90 / (Math.abs(eph.v('cm_II', e.a + 0.01) - eph.v('cm_II', e.a)) / 0.01 || 870.27);
        const va = X(clip(e.a - q)), vb = X(clip(e.a + q));
        o += `<rect x="${va}" y="${y}" width="${Math.max(0, vb - va)}" height="7" rx="3.5" fill="${c}" opacity=".3"><title>GRS on the visible side ${hm(e.a - q)}–${hm(e.a + q)}</title></rect>`
          + `<circle cx="${xa}" cy="${y + 3.5}" r="3.5" fill="${c}">${tt}</circle>`;
      }
      else if (e.kind.startsWith('mutual')) o += `<path d="M${X(clip((e.a + e.b) / 2))} ${y - 1}l4 4.5-4 4.5-4-4.5z" fill="${c}">${tt}</path>`;
      else o += `<rect x="${xa}" y="${y}" width="${Math.max(7, xb - xa)}" height="7" rx="3.5" fill="${c}" opacity="${e.kind === 'shadow' || e.kind === 'double-shadow' || e.kind === 'ring-shadow' ? 1 : 0.5}">${tt}</rect>`;
      if (!labelled.has(li)) { // the lane's name: in the left margin on wide screens, else just before its first event
        labelled.add(li);
        const one = e.kind.startsWith('mutual') ? e.moons[e.moons.length - 1] : e.moons[0];
        const n = e.kind === 'grs' ? 'GRS' : e.kind === 'double-shadow' ? e.moons.map(short).join('+') : nar ? short(one) : one;
        // just before the lane's first event (at the left edge when it starts there)
        // just before the lane's first event, or right after it when it starts at the left edge
        // (after every bar of the lane that overlaps from there, so the name never sits on one)
        const lw = n.length * 6.6, before = xa - 4 >= L + lw;
        let ex = e.kind === 'grs' ? xa + 6 : Math.max(xb, xa + 7) + 4;
        if (!before && e.kind !== 'grs') for (const f of inNight) if (laneOf(f) === laneOf(e) && X(clip(f.a)) <= ex) ex = Math.max(ex, X(clip(f.b)) + 4);
        o += `<text x="${before ? xa - 4 : ex}" y="${y + 7}" fill="${c}" font-size="11.5" font-weight="500" text-anchor="${before ? 'end' : 'start'}" paint-order="stroke" stroke="#121518" stroke-width="3">${n}</text>`;
      }
    }
  } else {
    const k = eph.info.polar_radius_km / eph.info.eq_radius_km;
    o += `<rect x="${L}" y="${MY(1)}" width="${W - L - R}" height="${MY(-1) - MY(1)}" fill="rgba(231,234,236,.16)"/>`;
    if (st.planet === 'saturn') o += `<rect x="${L}" y="${MY(2.27)}" width="${W - L - R}" height="${MY(-2.27) - MY(2.27)}" fill="rgba(231,234,236,.06)"/>`;
    for (const e of events) if (e.kind === 'shadow') o += `<rect x="${X(e.a)}" y="${MY(1)}" width="${Math.max(1, X(e.b) - X(e.a))}" height="${MY(-1) - MY(1)}" fill="#0b0d0f"><title>${esc(label(e))} ${hm(e.a)}–${hm(e.b)}</title></rect>`;
    for (const e of events) if (e.kind === 'grs') o += `<path d="M${X(e.a)} ${MY(1) - 10}l4 4-4 4-4-4z" fill="#c46a4a"><title>${hm(e.a)} GRS on the CM</title></path>`;
    eph.moons().forEach((m, mi) => {
      const c = moonColour(m.name, mi), arr = strip.moons[m.name];
      let vis = '', hid = '', pv = null;
      arr.forEach((p, i) => {
        if (Math.abs(p.x) > RG) { pv = null; return; }
        const behind = p.z > 0 && p.x * p.x + (p.y / k) ** 2 < 1, pt = X(strip.jd[i]).toFixed(1) + ' ' + MY(p.x).toFixed(1);
        if (pv && pv.b === behind) { if (behind) hid += ' L' + pt; else vis += ' L' + pt; }
        else if (pv) { if (behind) hid += ' M' + pv.pt + ' L' + pt; else vis += ' M' + pv.pt + ' L' + pt; }
        else if (behind) hid += ' M' + pt; else vis += ' M' + pt;
        pv = { b: behind, pt };
      });
      o += `<path d="${vis}" fill="none" stroke="${c}" stroke-width="1.6"/><path d="${hid}" fill="none" stroke="${c}" stroke-width="1.3" stroke-dasharray="2 3"/>`;
    });
    o += '</g>';
    o += `<text ${AX} y="${top + 11}" fill="#e7eaec" font-size="12" font-weight="600">E</text><text ${AX} y="${MY(0) + 4}" fill="#93a0a8" font-size="11">±${RG} R</text><text ${AX} y="${bot - (nar ? 4 : 0)}" fill="#e7eaec" font-size="12" font-weight="600">W</text>`;
  }
  const sys = cmSys(), every = W < 600 ? 4 : 2;
  for (let t = Math.ceil(msFromJd(t0) / 36e5) * 36e5 - 36e5; t <= msFromJd(t1) + 36e5; t += 18e5) {
    const tl = t + offMs(t); // a whole hour of the chosen time
    if (tl % 36e5) continue;
    const h = new Date(tl).getUTCHours(), j = jdFromMs(t);
    if (h % every || j < t0 || j > t1) continue;
    const x = X(j);
    o += `<line x1="${x}" x2="${x}" y1="${bot}" y2="${bot + 4}" stroke="#3a434b"/>`;
    // hour labels at the plot's ends lean inwards so they stay within the content
    const ta = x - 22 < L ? 'start' : x + 22 > W - R ? 'end' : 'middle', tx = ta === 'start' ? Math.max(x, L) : ta === 'end' ? Math.min(x, W - R) : x;
    o += `<text x="${tx}" y="${bot + 17}" fill="#e7eaec" font-size="12" text-anchor="${ta}">${pad(h)}:00</text><text x="${tx}" y="${bot + 32}" fill="#7c8890" font-size="11" text-anchor="${ta}">${sys} ${eph.v('cm_' + sys, j).toFixed(0)}°</text>`;
  }
  // now, when it falls in this night: a quiet dashed line labelled "now"
  const jn = jdFromMs(Date.now());
  if (jn > t0 && jn < t1) {
    const xn = X(jn);
    o += `<line x1="${xn}" x2="${xn}" y1="${top}" y2="${bot}" stroke="rgba(231,234,236,.55)" stroke-dasharray="2 3"/><text x="${xn}" y="${bot - 6}" fill="rgba(231,234,236,.75)" font-size="10.5" text-anchor="middle" paint-order="stroke" stroke="#121518" stroke-width="3">now</text>`;
  }
  const j = st.cur, cx = X(j), ca = altaz(eph, 'planet', j, st.site)[0];
  o += `<line x1="${cx}" x2="${cx}" y1="${top}" y2="${bot}" stroke="${ACC}" stroke-width="1.5"/>`;
  if (alt) o += `<circle cx="${cx}" cy="${Y(ca)}" r="5.5" fill="${ACC}" stroke="#121518" stroke-width="1.5"/>`;
  else for (const [mi, m] of moonsAt(eph, j).entries()) if (Math.abs(m.x) < RG) o += `<circle cx="${cx}" cy="${MY(m.x)}" r="3.5" fill="${moonColour(m.name, mi)}" stroke="#121518"/>`;
  // the moment: an accent pill on the line with the time, altitude and central meridian
  const lbl = `${hm(j)} · ${ca.toFixed(0)}° · ${sys} ${eph.v('cm_' + sys, j).toFixed(0)}°`, lw = lbl.length * 6.6 + 20;
  const lx = Math.min(Math.max(cx - lw / 2, L + 2), W - R - lw - 2), ly = alt ? Math.max(top + 2, Y(ca) - 32) : top + 4;
  o += `<rect x="${lx}" y="${ly}" width="${lw}" height="22" rx="11" fill="${ACC}"/><text x="${lx + lw / 2}" y="${ly + 15}" fill="#06283A" font-size="12" font-weight="600" text-anchor="middle">${lbl}</text>`;
  skyEl.innerHTML = o;
  skyEl._inv = px => t0 + (px - L) / (W - L - R) * (t1 - t0);
}

function setSky(m) {
  if (m === 'o' && !(eph && eph.moons().length)) m = 'a';
  st.skyMode = m; store.set('skyMode', m);
  $('tabA').setAttribute('aria-selected', m === 'a'); $('tabO').setAttribute('aria-selected', m === 'o');
  $('legA').hidden = m !== 'a'; $('legO').hidden = m !== 'o';
  schedule();
}
function moonTabs() {
  const has = eph && eph.moons().length > 0;
  $('tabO').disabled = !has;
  $('orbits').parentElement.hidden = !has; // no orbits to draw for Mercury and Venus
  document.querySelector('#mtabs [data-mt=moons]').disabled = !has;
  if (!has && MQ.matches && st.mt === 'moons') { setMt('alt'); return; }
  $('tabO').title = has ? '' : `No moons charted for ${NAMES[st.planet]}`;
  if (has) {
    $('mleg').innerHTML = eph.moons().map((m, i) => `<span><i style="background:${moonColour(m.name, i)}"></i>${m.name.slice(0, 3)}</span>`).join('');
    $('behindlbl').textContent = `dashed = behind ${NAMES[st.planet]}`;
    $('grslbl').hidden = st.planet !== 'jupiter';
  }
  setSky(st.skyMode);
}

// --- the planet -----------------------------------------------------------------------------------------
const cv = $('disc'), off = document.createElement('canvas');
const EAST_POSITIVE = new Set(['venus', 'uranus']);
const RINGS = [[1.239, 1.526, .22, .30], [1.526, 1.95, .95, .95], [1.95, 2.025, .10, .15], [2.025, 2.214, .70, .75], [2.214, 2.218, .15, .2], [2.218, 2.27, .66, .7]];
const ringAt = r => { for (const g of RINGS) if (r >= g[0] && r < g[1]) return g; return null; };

function layout(ringB) {
  const stg = cv.parentElement.getBoundingClientRect(), narrow = MQ.matches, sp = document.querySelector('.space').getBoundingClientRect();
  cv.style.height = narrow ? (sp.bottom - stg.top + 20) + 'px' : '';
  const ex = st.planet === 'saturn' ? 2.35 : 1, ey = ringB === undefined ? 1 : Math.max(1, 2.35 * Math.abs(Math.sin(ringB * D)));
  if (narrow) {
    const W = stg.width;
    if (st.mt) { // a sheet is open: centre the planet in what is left between the top bar and the sheet
      const t = Math.max(document.querySelector('.top').getBoundingClientRect().bottom, 0), b = document.querySelector('.stage>.sky').getBoundingClientRect().top;
      const h = Math.max(60, b - t);
      return { W, cx: W / 2, cy: (t + b) / 2 - stg.top, R: Math.min(W * .3 / ex, h * .36 / ey) * st.zoom };
    }
    return { W, cx: W / 2, cy: (sp.top + sp.bottom) / 2 - stg.top, R: Math.min(W * .3 / ex, sp.height * .36 / ey) * st.zoom };
  }
  const W = stg.width, topY = document.querySelector('.top').getBoundingClientRect().bottom - stg.top;
  const botY = document.querySelector('.sky').getBoundingClientRect().top - stg.top;
  const R = Math.min(W * .15 * (ex > 1 ? 1.42 : 1) / ex, Math.max(90, (botY - topY) * .33) / ey) * st.zoom;
  return { W, cx: W / 2, cy: (topY + botY) / 2 + 10, R };
}

// --- the real sky behind the page --------------------------------------------------------------------------
// The 5,000 brightest stars (Yale Bright Star Catalogue via d3-celestial, as on the AlachAstroSoft page), centred
// on the planet's true position at the moment, north up and east left (turned with the disc in "Axis up").
// A wide field (~100 deg across the window), so the stars around the planet are the real ones, not to its scale.
const starCv = $('stars'), starCat = [];
// the catalogue (77 kB) loads after the first picture is up; the sky fades in when it arrives
function loadStars() {
  const el = document.createElement('script'); el.src = 'js/stars.js';
  el.onload = () => { buildStars(); starKey = ''; schedule(); };
  document.head.append(el);
}
function buildStars() {
  const S = window.STAR_CAT_DATA || [];
  const T = [[-0.3,155,176,255],[0,202,215,255],[0.5,248,247,255],[1,255,214,165],[1.5,255,183,110],[2.2,255,150,80]];
  for (let i = 0; i < S.length; i += 4) {
    const m = S[i + 2] / 10, bv = S[i + 3] / 100;
    let k = 0; while (k < T.length - 2 && bv > T[k + 1][0]) k++;
    const t = Math.max(0, Math.min(1, (bv - T[k][0]) / (T[k + 1][0] - T[k][0])));
    const col = [1, 2, 3].map(n => Math.round(T[k][n] + (T[k + 1][n] - T[k][n]) * t));
    starCat.push({ ra: S[i] / 10 * D, de: S[i + 1] / 10 * D, m, col: `rgb(${col})`,
      r: Math.max(0.5, (6.3 - m) * 0.38), a: Math.min(1, 0.22 + (6.5 - m) * 0.11) });
  }
}
// Names of the brightest stars (and the Pleiades), J2000 RA in hours, Dec in degrees; each is pinned to the
// catalogue star nearest to it, so the label sits on the dot drawn.
const STAR_NAMES = [['Sirius',6.752,-16.716],['Canopus',6.399,-52.696],['Arcturus',14.261,19.182],['Rigil Kentaurus',14.660,-60.835],
  ['Vega',18.616,38.784],['Capella',5.278,45.998],['Rigel',5.242,-8.202],['Procyon',7.655,5.225],['Achernar',1.629,-57.237],
  ['Betelgeuse',5.919,7.407],['Hadar',14.064,-60.373],['Altair',19.846,8.868],['Acrux',12.443,-63.099],['Aldebaran',4.599,16.509],
  ['Antares',16.490,-26.432],['Spica',13.420,-11.161],['Pollux',7.755,28.026],['Fomalhaut',22.961,-29.622],['Deneb',20.690,45.280],
  ['Mimosa',12.795,-59.689],['Regulus',10.140,11.967],['Adhara',6.977,-28.972],['Castor',7.577,31.888],['Shaula',17.560,-37.104],
  ['Gacrux',12.519,-57.113],['Bellatrix',5.419,6.350],['Elnath',5.438,28.608],['Miaplacidus',9.220,-69.717],['Alnilam',5.604,-1.202],
  ['Alnair',22.137,-46.961],['Alnitak',5.679,-1.943],['Alioth',12.900,55.960],['Dubhe',11.062,61.751],['Mirfak',3.405,49.861],
  ['Wezen',7.140,-26.393],['Kaus Australis',18.403,-34.385],['Avior',8.375,-59.510],['Alkaid',13.792,49.313],['Menkalinan',5.992,44.948],
  ['Atria',16.811,-69.028],['Alhena',6.629,16.399],['Peacock',20.427,-56.735],['Polaris',2.530,89.264],['Mirzam',6.378,-17.956],
  ['Alphard',9.460,-8.659],['Hamal',2.120,23.462],['Algieba',10.333,19.842],['Diphda',0.726,-17.987],['Nunki',18.921,-26.297],
  ['Menkent',14.111,-36.370],['Alpheratz',0.140,29.091],['Mirach',1.162,35.621],['Saiph',5.796,-9.670],['Kochab',14.845,74.156],
  ['Rasalhague',17.582,12.560],['Algol',3.136,40.956],['Denebola',11.818,14.572],['Schedar',0.675,56.537],['Enif',21.736,9.875],
  ['Markab',23.079,15.205],['Scheat',23.063,28.083],['Mintaka',5.533,-0.299],['Zubenelgenubi',14.848,-16.042],['Zubeneschamali',15.283,-9.383],
  ['Unukalhai',15.738,6.426],['Eltanin',17.943,51.489],['Sadr',20.370,40.257],['Dschubba',16.006,-22.622],['Pleiades',3.791,24.105]];
for (const [name, rh, dd] of STAR_NAMES) {
  const ra = rh * 15 * D, de = dd * D; let best = null, bd = 0.7 * D;
  for (const s of starCat) {
    if (s.m > 3) continue;
    const c = Math.acos(Math.max(-1, Math.min(1, Math.sin(de) * Math.sin(s.de) + Math.cos(de) * Math.cos(s.de) * Math.cos(s.ra - ra))));
    if (c < bd) { bd = c; best = s; }
  }
  if (best) best.name = name;
}
// The field is drawn at the planet's place in the sky and at the planet's own scale (the disc's radius = its angular
// radius), so it follows the zoom and the planet's motion among the stars shows; when the moment changes it glides
// there (no mouse parallax).
let starKey = '', starLay = null, starView = null, starGoal = null, starRaf = 0;
const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
const wrapPi = a => Math.atan2(Math.sin(a), Math.cos(a));
addEventListener('scroll', () => renderStars(), { passive: true });
function drawStars(lay, g, j) {
  if (!starCv || !starCat.length) return;
  starLay = { cx: lay.cx, cy: lay.cy, f: lay.R / (g.eqd / 2 / 206264.8) }; // px per radian
  starGoal = { ra: eph.v('ra', j) * D, de: eph.v('dec', j) * D, rot: st.sky ? 0 : -g.P * D };
  // glide over up to two screens; a longer way (another night, another planet) fades the new field in instead
  const v = starView, far = !v || Math.hypot(wrapPi(starGoal.ra - v.ra) * Math.cos(starGoal.de), starGoal.de - v.de) * starLay.f > 2 * innerWidth;
  if (RM || far) {
    if (starRaf) { cancelAnimationFrame(starRaf); starRaf = 0; }
    if (v && !RM) { starCv.classList.remove('fadein'); void starCv.offsetWidth; starCv.classList.add('fadein'); }
    starView = { ...starGoal }; renderStars(); return;
  }
  if (!starRaf) starRaf = requestAnimationFrame(starStep);
}
function starStep() {
  starRaf = 0;
  const v = starView, t = starGoal, k = 0.14;
  const dra = wrapPi(t.ra - v.ra), dde = t.de - v.de, drot = wrapPi(t.rot - v.rot);
  const px = starLay ? starLay.f : 1e4; // settle when the step left is under a third of a pixel
  if (Math.hypot(dra * Math.cos(t.de), dde) * px < 0.3 && Math.abs(drot) * Math.min(innerWidth, 2000) < 0.3) { starView = { ...t }; renderStars(); return; }
  v.ra += dra * k; v.de += dde * k; v.rot += drot * k;
  renderStars();
  starRaf = requestAnimationFrame(starStep);
}
function renderStars() {
  if (!starView || !starLay) return;
  const lay = starLay, stg = cv.getBoundingClientRect(), W = innerWidth, H = innerHeight, dpr = Math.min(2, devicePixelRatio || 1);
  const { ra: ra0, de: de0, rot } = starView;
  const cx = stg.left + lay.cx, cy = stg.top + lay.cy;
  const f = lay.f, key = [W, H, dpr, (ra0 * f).toFixed(1), (de0 * f).toFixed(1), rot.toFixed(4), Math.round(cx), Math.round(cy), f.toFixed(1)].join();
  if (key === starKey) return;
  starKey = key;
  if (starCv.width !== Math.round(W * dpr) || starCv.height !== Math.round(H * dpr)) { starCv.width = Math.round(W * dpr); starCv.height = Math.round(H * dpr); }
  const c = starCv.getContext('2d');
  c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
  const cr = Math.cos(rot), sr = Math.sin(rot), maxC = Math.hypot(W, H) / f + 0.01; // nothing beyond the screen's corners
  const sd0 = Math.sin(de0), cd0 = Math.cos(de0), labels = [];
  for (const s of starCat) {
    const cosc = sd0 * Math.sin(s.de) + cd0 * Math.cos(s.de) * Math.cos(s.ra - ra0);
    const cc = Math.acos(Math.max(-1, Math.min(1, cosc)));
    if (cc > maxC) continue;
    const k = cc < 1e-6 ? 1 : cc / Math.sin(cc);           // azimuthal equidistant around the planet
    const x = -k * Math.cos(s.de) * Math.sin(s.ra - ra0);  // east left
    const y = -k * (cd0 * Math.sin(s.de) - sd0 * Math.cos(s.de) * Math.cos(s.ra - ra0)); // north up
    const X = cx + (x * cr - y * sr) * f, Y = cy + (x * sr + y * cr) * f;
    if (X < -60 || X > W + 6 || Y < -6 || Y > H + 6) continue;
    c.globalAlpha = s.a; c.fillStyle = s.col;
    c.beginPath(); c.arc(X, Y, s.r, 0, 7); c.fill();
    if (s.m < 1) { c.globalAlpha = s.a * 0.12; c.beginPath(); c.arc(X, Y, s.r * 2.2, 0, 7); c.fill(); }
    if (s.name) labels.push([s.name, X + s.r + 5, Y + 3.5]);
  }
  // names: small and faint, so they give the context without competing with the page
  c.globalAlpha = 1; c.fillStyle = 'rgba(190,202,212,.42)'; c.font = '500 10.5px Geist, system-ui, sans-serif'; c.textAlign = 'left';
  for (const [n, X, Y] of labels) c.fillText(n, X, Y);
}

// While the moment moves quickly (dragging, held keys, pinching) the disc is drawn from a smaller texture pass
// (~4x fewer pixels), and sharp again 150 ms after the last change: smooth on phones, sharp when you stop.
let discLast = 0, discSettle = 0, discLay = null; // discLast: when the last main render's rays were done
// quick renders (dragging, Play the night): their size follows a time budget, from the cost per pixel of the last ones
const QUICK_MS = 22;
let quickK = 0;
// T (optional): draw into another canvas instead of the page's disc - {ctx, W, H, cx, cy, R, jd, dpr, layers} with
// layers {disc, moons, grid, axis, names, outline}; always north up, east left, no sky, no glow (the Astro gallery's
// comparison with a photo, through window.AlachPlanets in embed mode)
function drawDisc(T) {
  if (!plan) return;
  const main = !T;
  let quick = false;
  if (main) {
    const tNow = performance.now(); quick = tNow - discLast < 120; // a redraw soon after the last one (dragging, playing)
    clearTimeout(discSettle);
    if (quick) discSettle = setTimeout(() => { discLast = 0; drawDisc(); }, 150);
  }
  const lay = main ? layout(eph.has('ringB') ? eph.v('ringB', st.cur) : undefined) : null, dpr0 = main ? Math.min(1.5, window.devicePixelRatio || 1) : (T.dpr || 1);
  const sky = main ? st.sky : true;
  const Ly = main ? { disc: true, glow: true, moons: true, orbits: st.orbits, grid: st.grid, axis: st.axis, names: st.names } : T.layers;
  let NW, NH;
  if (main) {
    discLay = { ...lay, dpr: dpr0 };
    $('spin').style.left = lay.cx + 'px'; $('spin').style.top = lay.cy + 'px';
    NW = Math.round(lay.W * dpr0); NH = Math.round(cv.clientHeight * dpr0);
    if (cv.width !== NW || cv.height !== NH) { cv.width = NW; cv.height = NH; }
  } else { NW = T.W; NH = T.H; }
  const j = main ? st.cur : T.jd, g = geometry(eph, j), k = eph.info.polar_radius_km / eph.info.eq_radius_km;
  const kd = g.pold / g.eqd, sun = sunDir(g), saturn = st.planet === 'saturn';
  const ext = saturn ? 2.3 : 1;
  let R = main ? lay.R * dpr0 : T.R, scale = 1;
  const maxPx = main ? (quick ? (quickK ? Math.min(1400, Math.max(440, Math.sqrt(QUICK_MS / quickK))) : 440) : 1400) : 1800;
  if (R * ext > maxPx / 2) { scale = (R * ext) / (maxPx / 2); }
  const Rr = R / scale, B = Math.ceil(Rr * ext) + 2, N = 2 * B;
  off.width = off.height = N;
  const ctx = off.getContext('2d'), img = ctx.createImageData(N, N), d = img.data;
  const de = g.De * D, pole = [0, Math.cos(de), -Math.sin(de)], obs = [0, -Math.sin(de), -Math.cos(de)];
  const tex = textures[st.planet], sys = tex ? tex.meta.system : null;
  let cmTex = 0;
  if (tex) {
    cmTex = g.cm[sys] ?? g.cm[Object.keys(g.cm)[0]];
    if (st.planet === 'jupiter' && st.grs && tex.meta.grs_lon_ii !== undefined && g.cm.II !== undefined) {
      // put the map's GRS where the GRS setting says it is: shift the map in System II
      const shift = grsLon(st.grs, j) - tex.meta.grs_lon_ii;
      cmTex = g.cm.II - shift - tex.meta.to_ii_offset;
    }
  }
  // retrograde rotators (Venus, Uranus) have east-positive planetographic longitudes (core: bodies.east_positive):
  // their longitudes grow to the right on the disc, so the surface turns right to left
  const lsg = EAST_POSITIVE.has(st.planet) ? -1 : 1;
  const base = PLAIN[st.planet], moons = moonsAt(eph, j, g);
  const shadowMoons = moons.filter(m => m.shadow);
  const B_ring = g.ringB !== undefined ? g.ringB * D : de, np = [0, Math.cos(B_ring), -Math.sin(B_ring)];
  const ringLit = g.ringB === undefined || Math.sign(g.De) === Math.sign(g.Ds) ? 1 : 0.3;
  const ringCol = [214, 196, 160];
  const mk = 0.75; // Minnaert
  // one ray through (x, y) in planet radii: sets sR, sG, sB, sA (colour and coverage) and sK, sRr, sRq (what the ray
  // hit, its ring-plane radius, and the radius of the ring that shades the globe there) for the edge search below
  let sR = 0, sG = 0, sB = 0, sA = 0, sK = 0, sRr = 0, sRq = 0;
  const shade = (x, y) => {
    const q = x * x + (y / kd) ** 2;
    let r = 0, gg = 0, b = 0, a = 0, zg = Infinity, kk = 0, rq = 0, rr = 0;
    if (q < 1) {
      const uz = -Math.sqrt(1 - q), u = [x, y / kd, uz];
      zg = uz; kk = 1;
      const sl = u[0] * pole[0] + u[1] * pole[1] + u[2] * pole[2];
      const lc = Math.asin(Math.max(-1, Math.min(1, sl)));
      const lg = Math.atan(Math.tan(lc) / (k * k)) / D;
      const dl = Math.atan2(u[0], u[0] * obs[0] + u[1] * obs[1] + u[2] * obs[2]) / D;
      let c = base;
      if (tex) {
        const lon = (((cmTex + lsg * dl) % 360) + 360) % 360;
        const col = Math.min(tex.w - 1, Math.floor((tex.meta.lon_increasing === 'left' ? 360 - lon : lon) / 360 * tex.w) % tex.w);
        const row = Math.min(tex.h - 1, Math.max(0, Math.floor((90 - lg) / 180 * tex.h)));
        const o = (row * tex.w + col) * 4;
        c = [tex.d[o], tex.d[o + 1], tex.d[o + 2]];
      }
      const mu = Math.max(0.03, -uz), mu0 = u[0] * sun[0] + u[1] * sun[1] + u[2] * sun[2];
      let I = mu0 > 0 ? Math.pow(mu0, mk) * Math.pow(mu, mk - 1) : 0;
      I = Math.min(1.4, I) * (tex ? 1.05 : 0.95);
      const P3 = [x, y, uz];
      for (const m of shadowMoons) {
        const v = [m.x - P3[0], m.y - P3[1], m.z - P3[2]], t = v[0] * sun[0] + v[1] * sun[1] + v[2] * sun[2];
        if (t > 0 && v[0] * v[0] + v[1] * v[1] + v[2] * v[2] - t * t < (m.r * 1.05) ** 2) { I *= 0.06; kk |= 2; }
      }
      if (saturn) { // the rings' shadow on the globe
        const t = -(np[0] * P3[0] + np[1] * P3[1] + np[2] * P3[2]) / (np[0] * sun[0] + np[1] * sun[1] + np[2] * sun[2]);
        if (t > 0) { const Q = [P3[0] + t * sun[0], P3[1] + t * sun[1], P3[2] + t * sun[2]]; rq = Math.hypot(...Q); const rg = ringAt(rq); if (rg) I *= 1 - rg[3] * 0.85; }
      }
      r = c[0] * I; gg = c[1] * I; b = c[2] * I; a = 1; // a hard limb: the edge pass below smooths it
    }
    if (saturn && Math.abs(np[2]) > 1e-4) {
      const zr = (np[0] * x + np[1] * y) / -np[2];
      rr = Math.hypot(x, y, zr); const rg = ringAt(rr);
      if (rg && (q >= 1 || zr < zg)) {
        kk |= 4;
        let I = rg[2] * ringLit;
        const sh = (() => { // the globe's shadow on the rings
          const p = [x, y, zr], A = sun[0] ** 2 + (sun[1] / k) ** 2 + sun[2] ** 2, Bq = 2 * (p[0] * sun[0] + p[1] * sun[1] / (k * k) + p[2] * sun[2]), C = p[0] ** 2 + (p[1] / k) ** 2 + p[2] ** 2 - 1, disc = Bq * Bq - 4 * A * C;
          return disc > 0 && (-Bq - Math.sqrt(disc)) / (2 * A) > 0;
        })();
        if (sh) { I *= 0.05; kk |= 8; }
        const al = rg[3];
        r = ringCol[0] * I * al + r * (1 - al); gg = ringCol[1] * I * al + gg * (1 - al); b = ringCol[2] * I * al + b * (1 - al); a = Math.max(a, al);
      }
    }
    sR = r; sG = gg; sB = b; sA = a; sK = kk; sRr = rr; sRq = rq;
  };
  const tRays = performance.now();
  // pass 1: one ray through each pixel's centre. Only where the globe or the rings can be: a row's rays outside
  // both (most of Saturn's square, the rings being a thin ellipse) would hit nothing, so they are left empty
  // (their ring radius set beyond the rings, as a ray there would give)
  const NN = N * N, kind = new Uint8Array(NN), rad = saturn ? new Float32Array(NN).fill(1e9) : null, radq = saturn ? new Float32Array(NN) : null;
  const ringSin = saturn && Math.abs(np[2]) > 1e-4 ? Math.abs(np[2]) : 0, rOut = RINGS[RINGS.length - 1][1];
  for (let jj = 0; jj < N; jj++) {
    const y = (B - jj - 0.5) / Rr, gy = 1 - (y / kd) ** 2, ry = ringSin ? rOut * rOut - (y / ringSin) ** 2 : 0;
    const xm = Math.sqrt(Math.max(0, gy, ry));
    if (xm === 0) continue;
    const i0 = Math.max(0, Math.floor(B - 0.5 - xm * Rr) - 2), i1 = Math.min(N - 1, Math.ceil(B - 0.5 + xm * Rr) + 2);
    for (let ii = i0, o = jj * N + i0; ii <= i1; ii++, o++) {
      shade(-(ii - B + 0.5) / Rr, y);
      const p = o * 4; d[p] = sR; d[p + 1] = sG; d[p + 2] = sB; d[p + 3] = 255 * sA;
      kind[o] = sK; if (saturn) { rad[o] = sRr; radq[o] = sRq; }
    }
  }
  // pass 2: pixels with an edge in them (the limb, a ring edge or gap, the rings passing in front of the globe, a
  // shadow's edge) are marked: what the ray hit differs from a neighbour's, or a ring edge lies between the two rays
  // (that also catches gaps narrower than a pixel, which single rays turn into dashes)
  const mark = new Uint8Array(NN), RB = [...new Set(RINGS.flatMap(g => [g[0], g[1]]))];
  const across = (a1, a2) => {
    const lo = Math.min(a1, a2), hi = Math.max(a1, a2);
    if (hi < RB[0] || lo > RB[RB.length - 1]) return false;
    for (const e of RB) if (e >= lo && e <= hi) return true;
    return false;
  };
  for (let jj = 0, o = 0; jj < N; jj++) for (let ii = 0; ii < N; ii++, o++) {
    const kd0 = kind[o];
    if (ii + 1 < N && (kind[o + 1] !== kd0 || (saturn && ((kd0 & 4 || kind[o + 1] & 4) && across(rad[o], rad[o + 1]) || (kd0 & 1 && kind[o + 1] & 1 && across(radq[o], radq[o + 1])))))) mark[o] = mark[o + 1] = 1;
    if (jj + 1 < N && (kind[o + N] !== kd0 || (saturn && ((kd0 & 4 || kind[o + N] & 4) && across(rad[o], rad[o + N]) || (kd0 & 1 && kind[o + N] & 1 && across(radq[o], radq[o + N])))))) mark[o] = mark[o + N] = 1;
  }
  // pass 3: SS x SS rays through each marked pixel, averaged by coverage (every zoom: the image is made at about
  // the screen's pixel size, so edges come out smooth whatever the scale)
  const SS = quick ? 2 : 4, n2 = SS * SS;
  for (let o = 0; o < NN; o++) {
    if (!mark[o]) continue;
    const ii = o % N, jj = (o - ii) / N;
    let ar = 0, ag = 0, ab = 0, aa = 0;
    for (let sy = 0; sy < SS; sy++) for (let sx = 0; sx < SS; sx++) {
      shade(-(ii - B + (sx + 0.5) / SS) / Rr, (B - jj - (sy + 0.5) / SS) / Rr);
      ar += sR * sA; ag += sG * sA; ab += sB * sA; aa += sA;
    }
    const p = o * 4;
    if (aa > 0) { d[p] = ar / aa; d[p + 1] = ag / aa; d[p + 2] = ab / aa; } else { d[p] = d[p + 1] = d[p + 2] = 0; }
    d[p + 3] = 255 * aa / n2;
  }
  if (main) { // learn the cost per pixel (a full render's, with more rays at edges, is a safe first guess)
    const kq = (performance.now() - tRays) / NN;
    if (quick) quickK = quickK ? 0.7 * quickK + 0.3 * kq : kq; else if (!quickK) quickK = kq;
  }
  if (main) discLast = performance.now();
  ctx.putImageData(img, 0, 0);
  const m = main ? cv.getContext('2d') : T.ctx, cx = main ? lay.cx * dpr0 : T.cx, cy = main ? lay.cy * dpr0 : T.cy;
  if (main) {
    const bg = m.createRadialGradient(cx, cy, R * .9, cx, cy, Math.max(NW, NH) * .8);
    bg.addColorStop(0, 'rgba(26,32,38,.55)'); bg.addColorStop(1, 'rgba(7,9,11,0)');
    m.clearRect(0, 0, NW, NH); m.fillStyle = bg; m.fillRect(0, 0, NW, NH);
    drawStars(lay, g, j);
  }
  m.save(); m.translate(cx, cy);
  if (sky) m.rotate(-g.P * D);
  if (Ly.glow) { // a soft glow round the disc (as through a telescope), so the planet does not look cut out of the black sky
    const glow = m.createRadialGradient(0, 0, R * .96, 0, 0, R * 2.1);
    glow.addColorStop(0, 'rgba(233,220,196,.13)'); glow.addColorStop(.35, 'rgba(233,220,196,.045)'); glow.addColorStop(1, 'rgba(233,220,196,0)');
    m.fillStyle = glow; m.beginPath(); m.arc(0, 0, R * 2.1, 0, 7); m.fill();
  }
  // orbits (option): the half behind the planet first, so the disc hides it; the front half after the disc
  const orbits = Ly.orbits ? orbitPaths(j) : [];
  const orbit = front => orbits.forEach((o, i) => {
    m.strokeStyle = moonColour(o.name, i); m.globalAlpha = front ? .22 : .2; m.lineWidth = (front ? 0.8 : 1) * dpr0;
    m.setLineDash(front ? [] : [3 * dpr0, 4 * dpr0]);
    m.beginPath(); let on = false;
    for (const p of o.pts) {
      if ((p[2] < 0) !== front) { on = false; continue; }
      const x = -p[0] * R, y = -p[1] * R;
      if (on) m.lineTo(x, y); else { m.moveTo(x, y); on = true; }
    }
    m.stroke();
  });
  orbit(false); m.globalAlpha = 1; m.setLineDash([]);
  m.imageSmoothingEnabled = true;
  if (Ly.disc) m.drawImage(off, -B * scale, -B * scale, N * scale, N * scale);
  if (Ly.outline) { // the limb, the terminator and Saturn's ring edges as lines (the comparison's outlines)
    m.save(); m.lineWidth = 1.3 * dpr0; m.strokeStyle = 'rgba(142,214,255,.9)';
    m.beginPath(); m.ellipse(0, 0, R, kd * R, 0, 0, 7); m.stroke();
    const sn = Math.hypot(...sun), s3 = sun.map(v => v / sn), a0 = Math.abs(s3[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
    const cr = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
    let e1 = cr(s3, a0); const n1 = Math.hypot(...e1); e1 = e1.map(v => v / n1); const e2 = cr(s3, e1);
    m.strokeStyle = 'rgba(232,181,77,.9)'; m.setLineDash([5 * dpr0, 4 * dpr0]); m.beginPath(); let on = false;
    for (let i = 0; i <= 360; i++) {
      const f = i * D, u = [0, 1, 2].map(c => Math.cos(f) * e1[c] + Math.sin(f) * e2[c]);
      if (u[2] >= 0) { on = false; continue; } // the far side
      const X = -u[0] * R, Y = -u[1] * kd * R;
      if (on) m.lineTo(X, Y); else { m.moveTo(X, Y); on = true; }
    }
    m.stroke(); m.setLineDash([]);
    if (saturn && Math.abs(np[2]) > 1e-4) {
      let f1 = cr(np, [1, 0, 0]); const nf = Math.hypot(...f1); f1 = f1.map(v => v / nf); const f2 = cr(np, f1);
      m.strokeStyle = 'rgba(142,214,255,.75)';
      for (const rr of [2.27, 1.53]) {
        m.beginPath(); let on2 = false;
        for (let i = 0; i <= 360; i++) {
          const f = i * D, p3 = [0, 1, 2].map(c => rr * (Math.cos(f) * f1[c] + Math.sin(f) * f2[c])), q = p3[0] ** 2 + (p3[1] / kd) ** 2;
          if (q < 1 && p3[2] > -Math.sqrt(1 - q)) { on2 = false; continue; } // behind the globe
          const X = -p3[0] * R, Y = -p3[1] * R;
          if (on2) m.lineTo(X, Y); else { m.moveTo(X, Y); on2 = true; }
        }
        m.stroke();
      }
    }
    // the moons' shadows on the globe, dashed
    for (const mo of moons) if (mo.shadow) {
      m.beginPath(); m.arc(-mo.shadow[0] * R, -mo.shadow[1] * R, Math.max(3 * dpr0, mo.r * R) + 2 * dpr0, 0, 7); m.setLineDash([3 * dpr0, 2.5 * dpr0]);
      m.strokeStyle = 'rgba(232,181,77,.95)'; m.stroke(); m.setLineDash([]);
    }
    m.restore();
  }
  // grid (option): planetographic latitude every 15 deg, longitude every 30 deg in the page's CM system, on the
  // visible hemisphere only and under Saturn's rings where they pass in front of the globe
  if (Ly.grid && R > 40 * dpr0) {
    const cm0 = g.cm[cmSys()] ?? 0, ex = [1, 0, 0];
    const pt = (lgDeg, dlDeg) => {
      const lc = Math.atan(k * k * Math.tan(lgDeg * D)), dl = dlDeg * D, cl = Math.cos(lc), sl0 = Math.sin(lc);
      const u = [0, 1, 2].map(i => cl * (Math.cos(dl) * obs[i] + Math.sin(dl) * ex[i]) + sl0 * pole[i]);
      if (u[2] >= -0.02) return null; // far side
      const x = u[0], y = u[1] * kd;
      if (saturn && Math.abs(np[2]) > 1e-4) {
        const zr = (np[0] * x + np[1] * y) / -np[2], rg = ringAt(Math.hypot(x, y, zr));
        if (rg && rg[3] > 0.3 && zr < u[2]) return null;
      }
      return [-x * R, -y * R, -u[2]];
    };
    const line = (pts, al) => {
      let prev = null;
      for (const p of pts) {
        if (p && prev) { m.globalAlpha = al * Math.min(1, Math.min(p[2], prev[2]) * 4); m.beginPath(); m.moveTo(prev[0], prev[1]); m.lineTo(p[0], p[1]); m.stroke(); }
        prev = p;
      }
    };
    const steps = n => Array.from({ length: n + 1 }, (_, i) => i);
    const parallel = lat => steps(180).map(i => pt(lat, -180 + i * 2)), meridian = dl => steps(90).map(i => pt(-90 + i * 2, dl));
    // dark ink: the disc is bright, white lines vanished on it. Latitude every 5 deg, longitude every 10 deg;
    // the labelled lines (every 30 deg) stronger and wider than the ones between, the equator strongest
    const first = Math.ceil((cm0 - 180) / 10) * 10;
    m.strokeStyle = '#0b0e12';
    for (const major of [false, true]) {
      m.lineWidth = (major ? 0.9 : 0.6) * dpr0;
      for (let lat = -85; lat <= 85; lat += 5) if ((lat % 30 === 0) === major) line(parallel(lat), !lat ? 0.34 : major ? 0.24 : 0.1);
      for (let L = first; L < cm0 + 180; L += 10) if ((L % 30 === 0) === major && L % 360) line(meridian(lsg * (L - cm0)), major ? 0.24 : 0.1);
    }
    // longitude 0 in the accent
    m.strokeStyle = ACC; m.lineWidth = 1.1 * dpr0; line(meridian(-lsg * cm0), 0.75);
    // coordinates: latitudes along the central meridian, longitudes along the equator (Saturn: a parallel clear of the rings)
    if (R > 70 * dpr0) {
      m.globalAlpha = 1; m.font = `500 ${Math.round(10 * dpr0)}px Geist,system-ui,sans-serif`; m.textAlign = 'center'; m.textBaseline = 'middle';
      const tag = (t, p) => {
        if (!p || p[2] < 0.35) return;
        m.save(); m.translate(p[0], p[1]); if (sky) m.rotate(g.P * D);
        m.strokeStyle = 'rgba(7,9,11,.7)'; m.lineWidth = 3 * dpr0; m.strokeText(t, 0, 0);
        m.fillStyle = 'rgba(231,234,236,.85)'; m.fillText(t, 0, 0); m.restore();
      };
      for (let lat = -60; lat <= 60; lat += 30) if (lat) tag(`${Math.abs(lat)}°${lat > 0 ? 'N' : 'S'}`, pt(lat, 0));
      const latL = saturn ? (g.De >= 0 ? 45 : -45) : 0;
      for (let L = Math.ceil((cm0 - 75) / 30) * 30; L <= cm0 + 75; L += 30) tag(`${((L % 360) + 360) % 360}°`, pt(latL, lsg * (L - cm0)));
    }
    m.globalAlpha = 1;
  }
  // rotation axis (option): through the poles and out past the limb, N at the north end; the pole facing us pierces
  // the disc, the far one starts at the limb
  if (Ly.axis && R > 12 * dpr0) {
    const yn = Math.cos(de) * kd * R, out = R * (saturn ? 1.35 : 1.28), limb = kd * R;
    const north = de >= 0, mm = m.getTransform();
    // thin accent line with a soft dark casing: visible on bright discs (Venus, Uranus, Saturn) without shouting;
    // the part over the disc (near pole to limb) fainter than the part out on the sky
    const sgn = north ? -1 : 1;
    const draw = (a0, a1, al) => {
      m.globalAlpha = al; m.strokeStyle = 'rgba(7,9,11,.4)'; m.lineWidth = 2.6 * dpr0; m.beginPath(); m.moveTo(0, a0); m.lineTo(0, a1); m.stroke();
      m.strokeStyle = ACC; m.lineWidth = 1.1 * dpr0; m.beginPath(); m.moveTo(0, a0); m.lineTo(0, a1); m.stroke();
    };
    m.save(); m.lineCap = 'round';
    draw(sgn * yn, sgn * limb, .5);                 // near pole to the limb, over the disc
    draw(sgn * limb, sgn * out, .85);               // near side, out on the sky
    draw(-sgn * limb, -sgn * out, .85);             // far pole's side, from the limb
    m.globalAlpha = .75; m.fillStyle = ACC; m.beginPath(); m.arc(0, sgn * yn, 1.8 * dpr0, 0, 7); m.fill(); // the pole facing us
    m.globalAlpha = .9; m.font = `600 ${Math.round(11 * dpr0)}px Geist,system-ui,sans-serif`; m.textAlign = 'center'; m.textBaseline = 'middle';
    m.translate(0, -out - 10 * dpr0); if (sky) m.rotate(g.P * D);
    m.strokeStyle = 'rgba(7,9,11,.6)'; m.lineWidth = 2.6 * dpr0; m.strokeText('N', 0, 0); m.fillText('N', 0, 0);
    m.restore(); m.setTransform(mm);
  }
  orbit(true); m.globalAlpha = 1; m.setLineDash([]);
  m.font = `600 ${Math.round(13.5 * dpr0)}px Geist,system-ui,sans-serif`; m.textBaseline = 'middle'; m.lineJoin = 'round';
  // labels and moons stay readable on a bright disc: a dark halo under every name, a dark rim round every moon
  const halo = (t, x, y) => { m.strokeStyle = 'rgba(7,9,11,.85)'; m.lineWidth = 4 * dpr0; m.strokeText(t, x, y); m.fillText(t, x, y); };
  // zoomed far out (true scale among the stars): the planet is a dot with its name; moons too close to it are left out
  const dotR = 3 * dpr0, tiny = R < dotR;
  if (tiny) {
    m.beginPath(); m.arc(0, 0, dotR, 0, 7); m.fillStyle = PLANET_COL[st.planet] || '#e7eaec'; m.fill();
    m.save(); if (sky) m.rotate(g.P * D);
    m.fillStyle = 'rgba(231,234,236,.9)'; m.textAlign = 'left';
    halo(NAMES[st.planet], dotR + 7 * dpr0, 0);
    m.restore();
  }
  const sd = sunDir(g), sl = Math.hypot(sd[0], sd[1]) || 1;
  // a moon name that would sit on the page's text (night summary, events) is drawn faint
  const cvR = cv.getBoundingClientRect(), csx = cv.width / (cvR.width || 1);
  const busy = !main || MQ.matches ? [] : [...document.querySelectorAll('.row2 .verdict > :not(.allsky), .row2 .allsky, .row2 .moment > :not([hidden])')]
    .map(e => e.getBoundingClientRect()).filter(r => r.width && r.height);
  const onText = (t, cx0, cy0) => { // label centred at (cx0, cy0) in the current transform
    if (!busy.length) return false;
    const T = m.getTransform(), w = m.measureText(t).width / 2, h = 9 * dpr0;
    const pts = [[cx0 - w, cy0 - h], [cx0 + w, cy0 - h], [cx0 - w, cy0 + h], [cx0 + w, cy0 + h]]
      .map(([u, v]) => [cvR.left + (T.a * u + T.c * v + T.e) / csx, cvR.top + (T.b * u + T.d * v + T.f) / csx]);
    const L = Math.min(...pts.map(q => q[0])), Rr = Math.max(...pts.map(q => q[0])), Tp = Math.min(...pts.map(q => q[1])), Bt = Math.max(...pts.map(q => q[1]));
    return busy.some(r => L < r.right && Rr > r.left && Tp < r.bottom && Bt > r.top);
  };
  const lx = -sd[0] / sl, ly = -sd[1] / sl; // screen direction of the Sun (east is left)
  moons.forEach((mo, i) => {
    if (mo.occulted || !(Ly.moons || Ly.names)) return;
    const x = -mo.x * R, y = -mo.y * R;
    if (Math.abs(x) > NW || Math.abs(y) > NH) return;
    const near = Math.hypot(x, y);
    if (R < 6 * dpr0 && near < 9 * dpr0) return; // sits on the planet's dot at this scale
    const mr = Math.max(3.5 * dpr0, mo.r * R);
    // a lit sphere: highlight toward the Sun (as projected on the sky), darker towards the limb
    const hx = x + lx * mr * 0.4, hy = y + ly * mr * 0.4;
    const gr = m.createRadialGradient(hx, hy, mr * 0.05, x, y, mr);
    if (mo.eclipsed) { gr.addColorStop(0, '#5a636a'); gr.addColorStop(1, '#2a3036'); }
    else {
      const c = MOON_NATURAL[mo.name] || [214, 218, 221];
      gr.addColorStop(0, rgb(c, 1.15)); gr.addColorStop(0.55, rgb(c, 0.95)); gr.addColorStop(1, rgb(c, 0.45));
    }
    if (Ly.moons) { m.beginPath(); m.arc(x, y, mr, 0, 7); m.fillStyle = gr; m.fill(); }
    else if (Ly.outline) { m.save(); m.beginPath(); m.arc(x, y, mr + 2 * dpr0, 0, 7); m.lineWidth = 1.3 * dpr0; m.strokeStyle = moonColour(mo.name, i); m.stroke(); m.restore(); }
    if (Ly.names && (R >= 6 * dpr0 || near > 60 * dpr0)) { // no names crowding round a dot
      m.save(); m.translate(x, y); if (sky) m.rotate(g.P * D);
      m.fillStyle = moonColour(mo.name, i); m.textAlign = 'center';
      const txt = mo.name + (mo.eclipsed ? ' (eclipsed)' : '');
      if (onText(txt, 0, -(mr + 12 * dpr0))) m.globalAlpha = 0.2;
      halo(txt, 0, -(mr + 12 * dpr0));
      m.restore();
    }
  });
  if (Ly.names && st.planet === 'jupiter' && R > 70 * dpr0) { // belt and GRS labels only when the disc is big enough
    m.fillStyle = 'rgba(142,214,255,.95)';
    const lab = (t, x, y, al) => { m.save(); m.translate(x, y); if (sky) m.rotate(g.P * D); m.textAlign = al; halo(t, 0, 0); m.restore(); };
    for (const [n, la] of BELTS) {
      const lc = Math.atan(k * k * Math.tan(la * D)), yy = Math.sin(lc) * Math.cos(de) * k;
      lab(n, R + 14 * dpr0, -yy * R, 'left');
    }
    if (st.grs) { // the GRS label where it is, when on the visible side
      const dl = (grsLon(st.grs, j) - g.cm.II) * D, lc = Math.atan(k * k * Math.tan(GRS_LAT * D));
      const u = [Math.cos(lc) * Math.sin(dl), 0, 0], sl = Math.sin(lc), cl = Math.cos(lc) * Math.cos(dl);
      const P = [u[0], pole[1] * sl + obs[1] * cl, pole[2] * sl + obs[2] * cl];
      if (P[2] < -0.15) lab('GRS', -P[0] * R, -P[1] * k * R + 18 * dpr0, 'center');
    }
  }
  if (Ly.names && st.planet === 'mars' && R > 70 * dpr0) { // surface feature names on the visible, lit side
    m.fillStyle = 'rgba(142,214,255,.95)';
    m.font = `500 ${Math.round(11.5 * dpr0)}px Geist,system-ui,sans-serif`;
    const cm = g.cm.IAU ?? g.cm[Object.keys(g.cm)[0]];
    for (const [n, la, lonE] of MARS_FEATURES) {
      const dl = ((360 - lonE) - cm) * D, lc = la * D;
      const sl = Math.sin(lc), cl = Math.cos(lc) * Math.cos(dl);
      const P = [Math.cos(lc) * Math.sin(dl), pole[1] * sl + obs[1] * cl, pole[2] * sl + obs[2] * cl];
      if (P[2] > -0.35) continue; // keep off the limb
      const pt = [-P[0], -P[1] * k];
      m.save(); m.translate(pt[0] * R, pt[1] * R); if (sky) m.rotate(g.P * D);
      m.beginPath(); m.arc(0, 0, 1.6 * dpr0, 0, 7); m.fill();
      m.textAlign = 'center'; halo(n, 0, -9 * dpr0); m.restore();
    }
  }
  m.restore();
  if (main) credits();
}

// --- wiring ----------------------------------------------------------------------------------------------
let raf = 0;
function schedule() { if (!raf) raf = requestAnimationFrame(() => { raf = 0; drawSky(); moment(); drawDisc(); drawAllSky(); }); }

function planets() {
  const box = $('planets'), keep = box.scrollLeft;
  box.innerHTML = manifest.planets.map(p => `<button data-p="${p}" aria-pressed="${p === st.planet}" style="--pc:${PLANET_COL[p]}"><i class="pdot" aria-hidden="true"></i>${NAMES[p]}</button>`).join('');
  box.scrollLeft = keep;
  // phones: the planets scroll sideways; keep the chosen one in view
  const on = box.querySelector('[aria-pressed=true]');
  if (on && box.scrollWidth > box.clientWidth) {
    const l = on.offsetLeft - box.offsetLeft, r = l + on.offsetWidth, pad = 16;
    if (l - pad < box.scrollLeft) box.scrollLeft = l - pad;
    else if (r + pad > box.scrollLeft + box.clientWidth) box.scrollLeft = r + pad - box.clientWidth;
  }
}
// --- plan ahead: this planet's coming nights, or every planet on this night ---------------------------------
let plTab = 'season', plRun = 0;
// coming nights start from tonight (the night shown is marked and scrolled to), unless it lies beyond them;
// a night's events open under its row (plOpen; every night with plAll); the list keeps its scroll per view
let plFromShown = true, plAll = false, plScroll = null, plBusy = false;
const plOpen = new Set(), plEvs = {};
// the night as a strip on one clock scale for every row (15:00 to 09:00 local): twilight, darkness, the observable
// window and the best moment, so the window can be seen moving from night to night
const PL_H0 = 15, PL_SPAN = 18;
const plX = jd => { const ms = msFromJd(jd), d = new Date(ms + offMs(ms)), h = d.getUTCHours() + d.getUTCMinutes() / 60;
  return Math.max(0, Math.min(100, ((h - PL_H0 + 24) % 24) / PL_SPAN * 100)); };
const plSeg = (a, b, cls, title = '') => { if (a == null || b == null) return ''; const x = plX(a), w = Math.max(0, plX(b) - x);
  return w ? `<i class="${cls}" style="left:${x.toFixed(2)}%;width:${w.toFixed(2)}%"${title ? ` title="${title}"` : ''}></i>` : ''; };
const plRow = (key, head, p, extra, cur = false, o = {}) => {
  const w = p.observable.length ? p.observable.reduce((x, y) => (y[1] - y[0] > x[1] - x[0] ? y : x)) : null;
  const b = bestOf(p), ab = altaz(plEph, 'planet', b, st.site)[0], mins = p.observableMinutes;
  const strip = plSeg(p.sunset, p.sunrise, 'tw') + (p.dark ? plSeg(p.dark[0], p.dark[1], 'dk') : '')
    + p.observable.map(o => plSeg(o[0], o[1], 'ob', `${hm(o[0])}–${hm(o[1])} observable`)).join('')
    + (mins ? `<b style="left:${plX(b).toFixed(2)}%" title="Best ${hm(b)}, ${ab.toFixed(0)}°"></b>` : '')
    + (o.evs || []).map(e => `<u style="left:${plX((e.a + e.b) / 2).toFixed(2)}%;--ec:${evTint(e)}" title="${hm(e.a)} ${esc(label(e))}"></u>`).join('');
  return `<button class="plrow${mins ? '' : ' none'}${cur ? ' cur' : ''}" data-k="${key}"${cur ? ` aria-current="true" title="${key.startsWith('p:') ? 'The planet' : 'The night'} shown on the page"` : ''}><span class="plh">${head}${cur ? '<em class="plcur">shown</em>' : ''}${o.top ? '<i class="pltop" title="One of the 3 best nights here (at least 5 nights apart): high, large and long enough">★</i>' : ''}</span>`
    + `<span class="pltl" aria-hidden="true">${strip}</span>`
    + `<span class="plv">${mins ? span(mins / 1440) : '<span title="Not observable" aria-label="Not observable">—</span>'}</span>`
    + `<span class="plw">${w ? hm(w[0]) + '–' + hm(w[1]) : ''}</span>`
    + `<span class="plb">${mins ? hm(b) + ' · ' + ab.toFixed(0) + '°' : ''}</span>${extra}</button>`;
};
let plEph = null;
async function planFill() {
  const run = ++plRun, site = st.site, lim = limits(), tab = $('pltable');
  $('plS').setAttribute('aria-selected', plTab === 'season'); $('plP').setAttribute('aria-selected', plTab === 'planets'); $('plY').setAttribute('aria-selected', plTab === 'year');
  if (plTab === 'year') return planYear(run);
  plBusy = true; tab.innerHTML = '<p class="note">Working…</p>';
  await new Promise(r => setTimeout(r, 20));
  let html = '';
  if (plTab === 'season') {
    const tn = tonightOf(jdFromMs(Date.now()), st.site), N = 45, msOf = y => Date.UTC(y[0], y[1] - 1, y[2]);
    const ahead = Math.round((msOf(st.ymd) - msOf(tn)) / 864e5), from = ahead >= 0 && ahead < N ? tn : plFromShown ? st.ymd : tn;
    const d0 = msOf(from), a0 = jdFromMs(d0), isTn = iso(st.ymd) === iso(tn);
    const e = await ephemerisFor(st.planet, a0, a0 + N + 1);
    $('plnote').innerHTML = `${NAMES[st.planet]}, ${N} nights from ${iso(from) === iso(tn) ? 'tonight' : day(a0 + 0.5)} · ${tzName()}`
      + (isTn ? '' : ` · <button class="linkbtn" id="pltn" title="Show tonight on the page${iso(from) === iso(tn) ? '' : ' and list the nights from tonight'}">Tonight</button>`);
    const moons = e && (e.moons().length || st.planet === 'jupiter');
    let mon = -1;
    const rows = [], all = [];
    for (let i = 0; i < N && e; i++) {
      const d = new Date(d0 + i * 864e5), ymd = [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
      const nb = jdFromMs(Date.UTC(ymd[0], ymd[1] - 1, ymd[2], 12)) - site.lon / 360;
      if (!e.covers(nb) || !e.covers(nb + 1)) break;
      plEph = e;
      const p = nightPlan(e, ymd, site, lim.sun, lim.alt), g = geometry(e, p.maxJd);
      const ev = moons ? nightEvents(e, p.start, p.end, site, lim.sun, lim.alt, st.planet === 'jupiter' ? st.grs : null).filter(x => x.observable !== 'none') : [];
      const sh = ev.filter(x => x.kind === 'shadow' || x.kind === 'double-shadow').length;
      // a month heading where the month changes; weekday dimmed, weekend nights (Fri, Sat) brighter
      const pre = ymd[1] !== mon ? `<div class="plmon">${d.toLocaleDateString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</div>` : ''; mon = ymd[1];
      const wd = d.toLocaleDateString('en-GB', { weekday: 'short', timeZone: 'UTC' }), we = d.getUTCDay() === 5 || d.getUTCDay() === 6;
      const lbl = `<span class="wd${we ? ' we' : ''}">${wd}</span>${ymd[2]} ${d.toLocaleDateString('en-GB', { month: 'short', timeZone: 'UTC' })}`;
      const evt = ev.length ? `${ev.length} event${ev.length > 1 ? 's' : ''}${sh ? `, ${sh} with a shadow on the disc` : ''}` : 'No events';
      const isCur = ymd[0] === st.ymd[0] && ymd[1] === st.ymd[1] && ymd[2] === st.ymd[2];
      // a night's worth for imaging: high (seeing goes with airmass), large, and observable long enough (2 h)
      const ab = p.observableMinutes ? altaz(e, 'planet', bestOf(p), site)[0] : 0;
      const score = p.observableMinutes ? Math.sin(ab * D) * g.eqd * Math.min(1, p.observableMinutes / 120) : 0;
      plEvs[ymd.join('-')] = ev.slice().sort((x, y) => x.a - y.a);
      rows.push({ pre, key: ymd.join('-'), lbl, p, isCur, score, evs: ev.filter(x => x.observable !== 'none'),
        extra: `<span class="ple">${g.eqd.toFixed(1)}″</span>`
        + (moons ? `<span class="plx"${ev.length ? ` role="button" tabindex="0" data-x="${ymd.join('-')}" aria-expanded="${plAll || plOpen.has(ymd.join('-'))}" title="${evt}: show them"` : ` title="${evt}"`}>${ev.length ? `<span class="evn">${ev.length}</span>` : ''}${sh ? `<b class="shd">${sh}</b>` : ''}${ev.length ? '<i class="chev" aria-hidden="true"></i>' : ''}</span>` : '') });
      all.push(...ev);
      if (i % 8 === 7) { await new Promise(r => setTimeout(r, 0)); if (run !== plRun) return; }
    }
    // the 3 best nights get a star (only when there is a choice)
    const good = rows.filter(r => r.score > 0);
    // best first, at least 5 nights apart, so the three are real alternatives (weather!) rather than one run
    const top = new Set(), picked = [];
    if (good.length > 3) for (const r of [...good].sort((x, y) => y.score - x.score)) {
      const i = rows.indexOf(r);
      if (picked.every(k => Math.abs(k - i) >= 5)) { picked.push(i); top.add(r.key); }
      if (picked.length === 3) break;
    }
    plEph = e;
    for (const r of rows) html += r.pre + plRow(r.key, r.lbl, r.p, r.extra, r.isCur, { top: top.has(r.key), evs: r.evs }) + ((plAll || plOpen.has(r.key)) && plEvs[r.key].length ? plEvList(r.key) : '');
    // every event of these nights into a calendar at once
    if (all.length) {
      $('plnote').insertAdjacentHTML('beforeend', ` · <button class="linkbtn" id="plall" aria-pressed="${plAll}">${plAll ? 'Hide' : 'Show'} all events</button> · <button class="linkbtn" id="plics">Add all ${all.length} to calendar</button>`);
      $('plall').onclick = () => { plAll = !plAll; if (!plAll) plOpen.clear(); plScroll = { key: plScrollKey(), top: $('pltable').scrollTop }; planFill(); };
      $('plics').onclick = () => icsSave(all.map(x => icsEvent(x, e)), `${st.planet}-${N}-nights-from-${st.ymd.join('-')}.ics`);
    }
  } else {
    $('plnote').textContent = `Every planet on the night of ${day(plan ? plan.start + 0.3 : jdFromMs(Date.now()))} · ${tzName()}`;
    const nb = jdFromMs(Date.UTC(st.ymd[0], st.ymd[1] - 1, st.ymd[2], 12)) - site.lon / 360;
    for (const pl of manifest.planets) {
      const e = await ephemerisFor(pl, nb, nb + 1);
      if (run !== plRun) return;
      if (!e || !e.covers(nb) || !e.covers(nb + 1)) continue;
      plEph = e;
      const p = nightPlan(e, st.ymd, site, lim.sun, lim.alt), g = geometry(e, p.maxJd);
      html += plRow('p:' + pl, `<i class="pdot" style="--pc:${PLANET_COL[pl]}"></i>${NAMES[pl]}`, p, `<span class="ple">${g.eqd.toFixed(1)}″</span>`, pl === st.planet);
      if (run !== plRun) return;
    }
  }
  // one header row; the season has an Events column (shadow transits after ●) when the planet has moons
  const evc = plTab === 'season' && (eph && (eph.moons().length || st.planet === 'jupiter'));
  tab.className = 'pltable' + (evc ? ' evc' : '');
  const head = `<div class="plrow plhead" aria-hidden="true"><span>${plTab === 'season' ? 'Night' : 'Planet'}</span><span class="pltl ax">${[18, 0, 6].map(h => `<em style="left:${((h - PL_H0 + 24) % 24) / PL_SPAN * 100}%">${pad(h)}:00</em>`).join('')}</span><span class="plv">Observable</span><span>Window</span><span>Best · alt</span><span class="ple">Size</span>${evc ? '<span class="plx">Events</span>' : ''}</div>`;
  if (run !== plRun) return;
  tab.innerHTML = html ? head + html : '<p class="note">No data for these nights.</p>';
  if ($('pltn')) $('pltn').onclick = async () => { plFromShown = false; st.ymd = tonightOf(jdFromMs(Date.now()), st.site); urlState(); await full(); plScroll = null; planFill(); };
  // back where it was when this view was last open, else the night shown on the page in view
  if (plScroll && plScroll.key === plScrollKey()) tab.scrollTop = plScroll.top;
  else { tab.scrollTop = 0; const c = tab.querySelector('.plrow.cur'); if (c && c.offsetTop > tab.clientHeight * .6) tab.scrollTop = c.offsetTop - tab.clientHeight / 3; }
  setTimeout(() => { if (run === plRun) plBusy = false; }, 120);   /* the rebuild's own scroll events have passed */
}
const plScrollKey = () => `${plTab}|${st.planet}|${iso(tonightOf(jdFromMs(Date.now()), st.site))}`;
// a night's events under its row: time (span for longer ones), what happens; a tap opens that night at that moment
function plEvList(key) {
  return `<div class="plevs" role="list">${plEvs[key].map(e => { const long = e.b - e.a >= 5 / 1440;
    return `<button role="listitem" class="plev${e.observable === 'partial' ? ' part' : ''}" data-k="${key}" data-j="${((e.a + e.b) / 2).toFixed(6)}" style="--ec:${evTint(e)}">`
      + `<span class="t">${hm(e.a)}${long ? '–' + hm(e.b) : ''}</span><span class="l">${esc(label(e))}</span></button>`; }).join('')}</div>`;
}
$('planbtn').onclick = () => { plFromShown = true; $('dlgPlan').showModal(); planFill(); };
// remembered while scrolling (a closed dialog reads 0); not while the list is being made again
$('pltable').addEventListener('scroll', () => { if ($('dlgPlan').open && !plBusy) plScroll = { key: plScrollKey(), top: $('pltable').scrollTop }; }, { passive: true });
$('plS').onclick = () => { plTab = 'season'; planFill(); };
$('plP').onclick = () => { plTab = 'planets'; planFill(); };
$('plY').onclick = () => { plTab = 'year'; planFill(); };

// Season: the planet over a year around the chosen night, every 3rd night - observable hours (area), altitude at the
// best moment (line) and disc size (line, own scale); opposition / largest disc marked; a click opens that night
async function planYear(run) {
  const site = st.site, lim = limits(), tab = $('pltable'), STEP = 3;
  const d0 = Date.UTC(st.ymd[0], st.ymd[1] - 1, st.ymd[2]) - 120 * 864e5, N = Math.floor(366 / STEP), a0 = jdFromMs(d0);
  const e = await ephemerisFor(st.planet, a0, a0 + N * STEP + 1);
  if (run !== plRun) return;
  const pts = [];
  for (let i = 0; i < N && e; i++) {
    const d = new Date(d0 + i * STEP * 864e5), ymd = [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
    const nb = jdFromMs(Date.UTC(ymd[0], ymd[1] - 1, ymd[2], 12)) - site.lon / 360;
    if (!e.covers(nb) || !e.covers(nb + 1)) continue;
    const p = nightPlan(e, ymd, site, lim.sun, lim.alt, 10), b = p.observableMinutes ? bestOf(p) : p.maxJd;
    pts.push({ ymd, ms: d.getTime(), h: p.observableMinutes / 60, alt: p.observableMinutes ? altaz(e, 'planet', b, site)[0] : null, size: geometry(e, p.maxJd).eqd });
    if (i % 10 === 9) { await new Promise(r => setTimeout(r, 0)); if (run !== plRun) return; }
  }
  if (!pts.length) { tab.innerHTML = '<p class="note">No data for this year.</p>'; return; }
  const W = 700, H = 250, L = 34, R = 40, T = 14, B = 28, X = i => L + i / (pts.length - 1) * (W - L - R);
  const maxH = Math.max(6, Math.ceil(Math.max(...pts.map(q => q.h)) / 2) * 2), Yh = v => H - B - v / maxH * (H - T - B), Ya = v => H - B - v / 90 * (H - T - B);
  const s0 = Math.min(...pts.map(q => q.size)), s1 = Math.max(...pts.map(q => q.size)), Ys = v => H - B - (v - s0) / ((s1 - s0) || 1) * (H - T - B) * 0.9;
  let o = `<svg class="season" viewBox="0 0 ${W} ${H}" role="img" aria-label="${NAMES[st.planet]} over the year: observable hours, altitude and size">`;
  for (const v of [0, maxH / 2, maxH]) o += `<line x1="${L}" x2="${W - R}" y1="${Yh(v)}" y2="${Yh(v)}" class="sg"/><text x="${L - 6}" y="${Yh(v) + 4}" class="sl" text-anchor="end">${v} h</text>`;
  for (const v of [30, 60]) o += `<text x="${W - R + 6}" y="${Ya(v) + 4}" class="sl sa">${v}°</text>`;
  pts.forEach((q, i) => { if (q.ymd[2] <= STEP) o += `<text x="${X(i)}" y="${H - 8}" class="sl" text-anchor="middle">${new Date(q.ms).toLocaleDateString('en-GB', { month: 'short', timeZone: 'UTC' })}</text><line x1="${X(i)}" x2="${X(i)}" y1="${T}" y2="${H - B}" class="sg"/>`; });
  o += `<path class="sh" d="M${X(0)} ${Yh(0)} ${pts.map((q, i) => `L${X(i).toFixed(1)} ${Yh(q.h).toFixed(1)}`).join(' ')} L${X(pts.length - 1)} ${Yh(0)}Z"/>`;
  let dA = '', pen = false; pts.forEach((q, i) => { if (q.alt === null) { pen = false; return; } dA += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Ya(q.alt).toFixed(1)} `; pen = true; });
  o += `<path class="sa2" d="${dA}"/><path class="ss" d="${pts.map((q, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)} ${Ys(q.size).toFixed(1)}`).join(' ')}"/>`;
  const im = pts.reduce((m, q, i) => (q.size > pts[m].size ? i : m), 0), ic = pts.reduce((m, q, i) => (Math.abs(q.ms - Date.UTC(st.ymd[0], st.ymd[1] - 1, st.ymd[2])) < Math.abs(pts[m].ms - Date.UTC(st.ymd[0], st.ymd[1] - 1, st.ymd[2])) ? i : m), 0);
  o += `<line x1="${X(ic)}" x2="${X(ic)}" y1="${T}" y2="${H - B}" class="snow"/>`;
  if (im > 0 && im < pts.length - 1) o += `<circle cx="${X(im)}" cy="${Ys(pts[im].size)}" r="4" class="smax"/><text x="${X(im)}" y="${Ys(pts[im].size) - 9}" class="sl smaxl" text-anchor="middle">${pts[im].size.toFixed(1)}″ · ${new Date(pts[im].ms).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })}</text>`;
  pts.forEach((q, i) => { o += `<rect x="${(X(i) - (W - L - R) / pts.length / 2).toFixed(1)}" y="${T}" width="${((W - L - R) / pts.length).toFixed(1)}" height="${H - T - B}" class="shit" data-k="${q.ymd.join('-')}"><title>${new Date(q.ms).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })}: ${q.h ? q.h.toFixed(1) + ' h observable, ' + q.alt.toFixed(0) + '° at best' : 'not observable'}, ${q.size.toFixed(1)}″</title></rect>`; });
  o += '</svg>';
  const key = `<div class="skey"><span><i class="kh"></i>observable hours</span><span><i class="ka"></i>altitude at the best moment</span><span><i class="ks"></i>disc size ${s0.toFixed(1)}–${s1.toFixed(1)}″</span><span><i class="kn"></i>shown night</span></div>`;
  $('plnote').textContent = `${NAMES[st.planet]} over a year, every ${STEP}rd night · click a night to open it`;
  tab.className = 'pltable seasonv';
  if (run === plRun) tab.innerHTML = o + key;
}
function plToggle(x) {
  const k = x.dataset.x, row = x.closest('.plrow'), open = x.getAttribute('aria-expanded') === 'true';
  if (open) { plOpen.delete(k); const n = row.nextElementSibling; if (n && n.classList.contains('plevs')) n.remove(); }
  else { plOpen.add(k); row.insertAdjacentHTML('afterend', plEvList(k)); }
  x.setAttribute('aria-expanded', !open);
}
$('pltable').addEventListener('keydown', ev => { const x = ev.target.closest('[data-x]'); if (x && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); ev.stopPropagation(); plToggle(x); } });
$('pltable').addEventListener('click', async ev => {
  const x = ev.target.closest('[data-x]'); if (x) { ev.stopPropagation(); plToggle(x); return; }
  const pe = ev.target.closest('.plev');
  if (pe) { $('dlgPlan').close(); st.ymd = pe.dataset.k.split('-').map(Number); urlState(); await full(); goTo(+pe.dataset.j); return; }
  const b = ev.target.closest('.plrow,.shit'); if (!b) return;
  $('dlgPlan').close();
  const k = b.dataset.k;
  if (k.startsWith('p:')) { st.planet = k.slice(2); store.set('planet', st.planet); planets(); credits(); urlState(); await full(true); moonTabs(); setZoom(st.zoom); }
  else { st.ymd = k.split('-').map(Number); urlState(); await full(); }
});
$('planets').addEventListener('click', async ev => {
  const b = ev.target.closest('button[data-p]');
  if (!b || b.dataset.p === st.planet) return;
  st.planet = b.dataset.p; store.set('planet', st.planet);
  planets(); credits(); urlState();
  await full(true); moonTabs(); setZoom(st.zoom);
});

function urlState() {
  const u = new URL(location.href);
  u.searchParams.set('p', st.planet); u.searchParams.set('n', iso(st.ymd)); u.searchParams.delete('t');
  history.replaceState(null, '', u);
  // the tab names the planet (the static <title> stays for search engines and links)
  document.title = `${NAMES[st.planet]} · AlachPlanets`;
}

function credits() {
  const t = manifest.textures[st.planet];
  const o = (st.sky ? 'North up · east left' : `${NAMES[st.planet]}'s north up · east left`)
    + (st.planet === 'venus' ? ' · cloud tops turn in ~4 days (3.5–5): the map is a guide' : '');
  const open = $('credit').classList.contains('open');
  $('credit').innerHTML = `<span class="ori">${o}</span>` + (t ? `<button class="cinfo" id="cinfo" aria-expanded="${open}" aria-controls="cmap" title="Map credit">i</button>`
    + `<span class="cmap" id="cmap">Map: ${esc(t.title)} · ${esc(t.credit.split(';')[0])} · ${esc(t.licence.split(' (')[0])}</span>` : '');
  if (t) $('cinfo').onclick = () => { const on = $('credit').classList.toggle('open'); $('cinfo').setAttribute('aria-expanded', on); };
  $('mapcredit').innerHTML = t ? `<p>${esc(t.title)}. ${esc(t.credit)}.</p><p>Licence: ${esc(t.licence)}; ${esc(t.changes)}.</p><p>It shows the surface as it was then: features move, so the disc is a guide, not a forecast.</p>` : `<p>No map for ${NAMES[st.planet]}: the disc is a plain shaded globe.</p>`;
}

const evKey = e => e.kind + e.a.toFixed(6);
$('ev').addEventListener('click', ev => {
  if (ev.target.closest('#outbtn')) { st.showOut = !st.showOut; evlist(); return; }
  const ic = ev.target.closest('[data-ics]');
  if (ic) { const e = events.find(x => evKey(x) === ic.dataset.ics); if (e) ics(e); return; }
  const bt = ev.target.closest('.evx button');
  if (bt) { st.cur = +bt.dataset.t; evlist(); schedule(); return; }
  const li = ev.target.closest('li[data-i]'); if (!li) return;
  const e = events[+li.dataset.i];
  // a tap goes to the middle; an event with a duration also opens (or closes) its start / middle / end
  if (e.b - e.a >= 5 / 1440) st.openEv = st.openEv === evKey(e) ? null : evKey(e);
  st.cur = (e.a + e.b) / 2; evlist(); schedule();
});
// an event as a calendar file (.ics, times in UT): opens in Calendar, Outlook, Google Calendar
const icsT = j => new Date(msFromJd(j) + 30e3).toISOString().replace(/[-:]/g, '').slice(0, 13) + '00Z';
function icsEvent(e, ephX = eph) {
  const t = `${NAMES[st.planet]}: ${label(e)}`, al = altaz(ephX, 'planet', e.a, st.site)[0];
  return ['BEGIN:VEVENT',
    `UID:${st.planet}-${e.kind}-${icsT(e.a)}@alach.pl/planets`, `DTSTAMP:${icsT(jdFromMs(Date.now()))}`, `DTSTART:${icsT(e.a)}`,
    `DTEND:${icsT(Math.max(e.b, e.a + 5 / 1440))}`, `SUMMARY:${t.replace(/[,;]/g, '\\$&')}`,
    `DESCRIPTION:${NAMES[st.planet]} ${al.toFixed(0)}° high at the start. Times ± 1 min. https://www.alach.pl/planets/`,
    'BEGIN:VALARM', 'TRIGGER:-PT30M', 'ACTION:DISPLAY', `DESCRIPTION:${t}`, 'END:VALARM', 'END:VEVENT'];
}
function icsSave(vevents, name) {
  const body = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//alach.pl//AlachPlanets//EN', ...vevents.flat(), 'END:VCALENDAR'].join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([body], { type: 'text/calendar' }));
  a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
function ics(e) { icsSave([icsEvent(e)], `${st.planet}-${e.kind}-${icsT(e.a).slice(0, 13)}.ics`); }
let drag = false;
const setFrom = ev => { const r = skyEl.getBoundingClientRect(); st.cur = Math.min(plan.end, Math.max(plan.start, skyEl._inv(ev.clientX - r.left))); schedule(); };
skyEl.addEventListener('pointerdown', ev => { if (!plan) return; drag = true; skyEl.setPointerCapture(ev.pointerId); setFrom(ev); });
skyEl.addEventListener('pointermove', ev => { if (drag) setFrom(ev); });
skyEl.addEventListener('pointerup', () => { drag = false; });
skyEl.addEventListener('keydown', ev => {
  const step = { ArrowLeft: -5, ArrowRight: 5 }[ev.key];
  if (step && plan) { st.cur = Math.min(plan.end, Math.max(plan.start, st.cur + step * (ev.shiftKey ? 6 : 1) / 1440)); ev.preventDefault(); schedule(); }
});
$('tabA').onclick = () => setSky('a'); $('tabO').onclick = () => setSky('o');
const showTab = mom => {
  st.tab = mom ? 'm' : 'e'; store.set('tab', st.tab);
  $('tabE').setAttribute('aria-selected', !mom); $('tabM').setAttribute('aria-selected', mom);
  $('paneE').hidden = mom; $('paneM').hidden = !mom; schedule();
};
$('tabE').onclick = () => showTab(false); $('tabM').onclick = () => showTab(true);
// calendar: the night label opens a small month view (Monday first), limited to the years the data covers
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const cal = { y: 0, m: 0, min: [2025, 1, 1], max: [2027, 12, 31] };
const ymdNum = y => y[0] * 10000 + y[1] * 100 + y[2];
function calDraw() {
  const today = tonightOf(jdFromMs(Date.now()), st.site), first = new Date(Date.UTC(cal.y, cal.m - 1, 1));
  const lead = (first.getUTCDay() + 6) % 7, days = new Date(Date.UTC(cal.y, cal.m, 0)).getUTCDate();
  const canPrev = ymdNum([cal.y, cal.m, 1]) > ymdNum(cal.min), canNext = ymdNum([cal.y, cal.m, days]) < ymdNum(cal.max);
  let o = `<div class="calh"><button data-c="-1" aria-label="Previous month"${canPrev ? '' : ' disabled'}>‹</button>` +
    `<strong>${MONTHS[cal.m - 1]} ${cal.y}</strong><button data-c="1" aria-label="Next month"${canNext ? '' : ' disabled'}>›</button></div>` +
    '<div class="calg">' + ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map(d => `<span class="wd">${d}</span>`).join('');
  for (let i = 0; i < lead; i++) o += '<span></span>';
  for (let d = 1; d <= days; d++) {
    const y = [cal.y, cal.m, d], n = ymdNum(y), off = n < ymdNum(cal.min) || n > ymdNum(cal.max);
    const cls = [n === ymdNum(st.ymd) ? 'sel' : '', n === ymdNum(today) ? 'today' : ''].join(' ').trim();
    o += `<button data-d="${d}" class="${cls}"${off ? ' disabled' : ''}${cls.includes('sel') ? ' aria-current="date"' : ''}>${d}</button>`;
  }
  o += `</div><div class="calf"><button data-t="1">Tonight</button></div>`;
  $('cal').innerHTML = o;
}
function calOpen(open) {
  $('cal').hidden = !open; $('nightlbl').setAttribute('aria-expanded', open);
  if (open) { [cal.y, cal.m] = st.ymd; calDraw(); $('cal').querySelector('.sel,button[data-d]:not([disabled])')?.focus(); }
}
$('nightlbl').onclick = e => { e.stopPropagation(); calOpen($('cal').hidden); };
$('cal').onclick = e => {
  e.stopPropagation();
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  if (b.dataset.c) { cal.m += +b.dataset.c; if (cal.m < 1) { cal.m = 12; cal.y--; } if (cal.m > 12) { cal.m = 1; cal.y++; } calDraw(); return; }
  st.ymd = b.dataset.t ? tonightOf(jdFromMs(Date.now()), st.site) : [cal.y, cal.m, +b.dataset.d];
  calOpen(false); urlState(); full();
};
document.addEventListener('click', () => { if (!$('cal').hidden) calOpen(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('cal').hidden) { calOpen(false); $('nightlbl').focus(); } });
$('prev').onclick = () => { st.ymd = addDays(st.ymd, -1); urlState(); full(); };
$('next').onclick = () => { st.ymd = addDays(st.ymd, 1); urlState(); full(); };
// Tonight: this night, at the present moment when it falls in it
$('tonight').onclick = async () => {
  st.ymd = tonightOf(jdFromMs(Date.now()), st.site); urlState(); await full();
  const jn = jdFromMs(Date.now()); if (plan && jn > plan.start && jn < plan.end) goTo(jn);
};
function goTo(j) { st.cur = j; evlist(); schedule(); }
// a link that opens this planet, night and moment (UT in the link, shown in the reader's own settings)
// Play the night: the moment runs from where it is (or dusk) to dawn in ~15 s; any drag, key or the button stops it
let playRaf = 0;
function playStop() { cancelAnimationFrame(playRaf); playRaf = 0; $('play').querySelector('span').innerHTML = 'Play<b> the night</b>'; $('play').setAttribute('aria-pressed', 'false'); $('play').style.setProperty('--p', 0); }
$('play').onclick = () => {
  if (playRaf) return playStop();
  if (!plan) return;
  const a = plan.observable.length ? plan.observable[0][0] : plan.start, z = plan.observable.length ? plan.observable[plan.observable.length - 1][1] : plan.end;
  if (st.cur >= z - 5 / 1440 || st.cur < a) st.cur = a;
  const rate = (z - a) / 15000; let t0 = performance.now(), j0 = st.cur;
  $('play').querySelector('span').textContent = 'Pause'; $('play').setAttribute('aria-pressed', 'true');
  const step = t => { st.cur = Math.min(z, j0 + (t - t0) * rate); schedule(); $('play').style.setProperty('--p', ((st.cur - a) / (z - a)).toFixed(4)); if (st.cur >= z) return playStop(); playRaf = requestAnimationFrame(step); };
  playRaf = requestAnimationFrame(step);
};
skyEl.addEventListener('pointerdown', () => { if (playRaf) playStop(); }, true);
document.addEventListener('keydown', ev => { if (playRaf && ev.key !== ' ' && ev.target !== $('play')) playStop(); });
// Save picture: the disc (cropped around the planet) on the dark sky with planet, date, time and site underneath
$('savepng').onclick = () => {
  if (!discLay) return;
  const d = discLay.dpr, ext = st.planet === 'saturn' ? 2.4 : 1.35, half = Math.round(discLay.R * ext * d), cx = discLay.cx * d, cy = discLay.cy * d;
  const size = 2 * half, foot = Math.round(Math.max(28, size * 0.07)), o = document.createElement('canvas');
  o.width = size; o.height = size + foot;
  const c = o.getContext('2d'); c.fillStyle = '#0b0e11'; c.fillRect(0, 0, o.width, o.height);
  c.drawImage(cv, cx - half, cy - half, size, size, 0, 0, size, size);
  c.fillStyle = '#93a0a8'; c.font = `${Math.round(foot * 0.42)}px Geist, system-ui, sans-serif`; c.textBaseline = 'middle';
  const ut = new Date(msFromJd(st.cur) + 30e3).toISOString().slice(0, 16).replace('T', ' ');
  c.fillText(`${NAMES[st.planet]} · ${ut} UT · ${st.site.lat.toFixed(1)}° ${st.site.lon.toFixed(1)}°`, foot * 0.4, size + foot / 2);
  c.textAlign = 'right'; c.fillStyle = '#e7eaec'; c.fillText('alach.pl/planets', size - foot * 0.4, size + foot / 2);
  o.toBlob(b => { const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = `${st.planet}-${ut.replace(/[ :]/g, '').replace(/-/g, '')}UT.png`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); }, 'image/png');
};
$('share').onclick = async () => {
  const u = new URL(location.href), d = new Date(msFromJd(st.cur) + 30e3);
  u.searchParams.set('t', d.toISOString().slice(0, 16) + 'Z');
  const url = u.toString();
  try {
    if (navigator.share && MQ.matches) await navigator.share({ title: `${NAMES[st.planet]} at ${hm(st.cur)}`, url });
    else { await navigator.clipboard.writeText(url); $('share').textContent = 'Link copied'; setTimeout(() => { $('share').textContent = 'Copy link'; }, 1600); }
  } catch { /* share sheet closed */ }
};
$('vb').addEventListener('click', ev => { const b = ev.target.closest('[data-go]'); if (b) goTo(+b.dataset.go); });
// the site and limit as one quiet line; "Edit" opens the inputs
function siteText() {
  const la = st.site.lat, lo = st.site.lon;
  $('sitetxt').textContent = `${Math.abs(la).toFixed(1)}° ${la < 0 ? 'S' : 'N'}  ${Math.abs(lo).toFixed(1)}° ${lo < 0 ? 'W' : 'E'} · ${zoneShort(st.zone)} · limit ${limits().alt}°`;
}
$('siteedit').onclick = () => {
  const on = $('vbox').classList.toggle('editsite');
  $('siteedit').setAttribute('aria-expanded', on); $('siteedit').textContent = on ? 'Done' : 'Edit';
  if (on) $('lat').focus();
};
function zoneUI() {
  const sel = $('zone');
  if (!sel.options.length) {
    let zones = []; try { zones = Intl.supportedValuesOf('timeZone'); } catch { zones = [DEV_ZONE, 'UTC']; }
    if (!zones.includes(st.zone)) zones.unshift(st.zone);
    sel.innerHTML = zones.map(z => `<option value="${z}">${z.replace(/_/g, ' ')}</option>`).join('');
  }
  sel.value = st.zone;
  // a site far from its zone's offset is probably somewhere else: say so
  const off = zoneOff(st.zone, Date.now()) / 36e5, guess = st.site.lon / 15;
  $('zonehint').hidden = Math.abs(off - guess) < 2.5;
}
$('zone').addEventListener('change', () => { st.zone = $('zone').value; store.set('zone', st.zone); zoneUI(); setTz(st.tz); siteText(); });
function siteChanged() {
  st.site = { lat: Math.round(st.site.lat * 10) / 10, lon: Math.round(st.site.lon * 10) / 10 };
  $('lat').value = st.site.lat.toFixed(1); $('lon').value = st.site.lon.toFixed(1);
  $('alim').value = limits().alt;
  store.set('site', st.site); zoneUI(); siteText(); full(true);
}
for (const id of ['lat', 'lon']) $(id).addEventListener('change', () => {
  const v = parseFloat($(id).value.replace(',', '.'));
  if (isFinite(v)) { if (id === 'lat') st.site.lat = Math.max(-89.9, Math.min(89.9, v)); else st.site.lon = ((v + 540) % 360) - 180; }
  siteChanged();
});
// altitude limit (default from the build's [observing], 20 deg); empty = back to the default
$('alim').addEventListener('change', () => {
  const t = $('alim').value.trim(), v = parseFloat(t.replace(',', '.'));
  st.alim = t === '' || !isFinite(v) ? null : Math.round(Math.max(0, Math.min(80, v)));
  store.set('alim', st.alim); $('alim').value = limits().alt; siteText(); full(true);
});
// The visitor's location: used silently when the browser already allows it, asked for once on the first visit
// (nothing saved yet), else only on "Use my location". Failures say why, so they can be fixed in the settings.
function locate(auto) {
  if (!navigator.geolocation) { if (!auto) $('geonote').textContent = 'This browser cannot give a location: type it.'; return; }
  if (!auto) $('geonote').textContent = 'Asking your browser…';
  store.set('geoAsked', true);
  navigator.geolocation.getCurrentPosition(p => {
    const lat = Math.round(p.coords.latitude * 10) / 10, lon = Math.round(p.coords.longitude * 10) / 10;
    $('geonote').textContent = 'Your location, rounded to 0.1° and kept in this browser only.';
    if (lat === st.site.lat && lon === st.site.lon) return; // the same place: nothing to redo
    st.site = { lat, lon }; st.zone = DEV_ZONE; store.set('zone', null); // where you are: this device's clock
    if (!params.get('n')) st.ymd = tonightOf(jdFromMs(Date.now()), st.site); // "tonight" where you are
    siteChanged();
  }, err => {
    if (auto && err.code === 1) return; // declined on the first visit: keep the typed or default site quietly
    $('geonote').textContent = err.code === 1
      ? 'Location not allowed: allow it for this site in the browser (on a phone also Settings → Privacy → Location for the browser), or type it.'
      : err.code === 3 ? 'No location fix within 15 s: try again, or type it.'
      : 'The browser has no location (location services may be off on this device): type it.';
  }, { maximumAge: 36e5, timeout: 15e3 });
}
$('geo').onclick = () => locate(false);
async function autoLocate() {
  if (!navigator.geolocation || EMBED) return;
  let state = 'prompt';
  try { state = (await navigator.permissions.query({ name: 'geolocation' })).state; } catch { /* no Permissions API: treat as not asked */ }
  if (state === 'granted' || (state === 'prompt' && !store.get('geoAsked', false) && store.get('site', null) === null)) locate(true);
}
$('grs').addEventListener('change', () => {
  const v = parseFloat($('grs').value.replace(',', '.'));
  if (!isFinite(v)) return;
  // the visitor's value holds from today, with the default drift
  const drift = manifest.grs ? manifest.grs.drift_deg_per_month : 0;
  st.grs = { lon_ii: ((v % 360) + 360) % 360, epoch_jd: jdFromMs(Date.now()), drift_deg_per_month: drift, source: 'yours' };
  store.set('grs', st.grs); grsNote(); full(true);
});
// the GRS longitude as one quiet line, like the site; "Edit" opens the input
function grsNote() {
  if (!st.grs) { $('grs').value = ''; $('grstxt').textContent = 'GRS longitude not set · type one for GRS times'; $('grstxt').title = ''; return; }
  $('grs').value = grsLon(st.grs, st.cur ?? jdFromMs(Date.now())).toFixed(0);
  const src = st.grs.source || 'the author\'s maps';
  // short in the line; the whole source on hover
  const from = st.grs.source === 'yours' ? 'your value' : /Sky ?& ?Telescope/i.test(src) ? 'from S&T' : 'from author';
  // how old the measured value is: the drift model ages, so after ~3 months say so
  // the warning goes by the last check against the source (S&T keeps one baseline for months), else by the epoch
  const ep = st.grs.epoch_jd, ck = st.grs.checked_jd || ep, age = ck ? (jdFromMs(Date.now()) - ck) : 0;
  const ckTxt = st.grs.checked_jd && st.grs.source !== 'yours' ? ` · checked ${new Date(msFromJd(st.grs.checked_jd)).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })}` : '';
  const when = ep ? new Date(msFromJd(ep)).toLocaleDateString('en-GB', { month: 'short', year: 'numeric', timeZone: 'UTC' }) : '';
  $('grstxt').textContent = `GRS at ${$('grs').value}° II · ${from}${when ? ', ' + when : ''}`;
  $('grstxt').classList.toggle('old', age > 92);
  $('grstxt').title = (st.grs.source === 'yours' ? 'Your value' : `From ${src}`) + ckTxt + (age > 92 ? ` · last checked ${Math.round(age / 30.4)} months ago: the GRS drifts, check a recent value` : '');
}
$('grsedit').onclick = () => {
  const on = $('grsrow').classList.toggle('editing');
  $('grsedit').setAttribute('aria-expanded', on); $('grsedit').textContent = on ? 'Done' : 'Edit';
  if (on) $('grs').focus();
};
for (const b of document.querySelectorAll('[data-open]')) b.onclick = () => $(b.dataset.open).showModal();
// every dialog closes on a click outside it (a click on the backdrop lands on the dialog element, outside its box)
for (const d of document.querySelectorAll('dialog')) d.addEventListener('click', ev => {
  if (ev.target !== d) return;
  const r = d.getBoundingClientRect();
  if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) d.close();
});
function setTz(tz) {
  st.tz = tz; store.set('tz', tz);
  $('tzUT').setAttribute('aria-pressed', tz === 'ut'); $('tzLocal').setAttribute('aria-pressed', tz === 'local');
  $('axisA').textContent = 'Times in ' + tzName();
  $('axisO').textContent = $('axisO').dataset.base + ' · times in ' + tzName();
  if (plan) { header(); evlist(); }
  schedule();
}
$('tzUT').onclick = () => setTz('ut'); $('tzLocal').onclick = () => setTz('local');

// The furthest zoom-out shows FIELD_MAX deg of sky across the window, at the planet's true scale (the stars use it
// too), so the planet becomes a dot among the stars; it depends on the planet's size tonight and the window.
function zoomMin() {
  if (!eph || st.cur === undefined) return 0.05;
  const g = geometry(eph, st.cur), R1 = layout(eph.has('ringB') ? eph.v('ringB', st.cur) : undefined).R / st.zoom;
  return (innerWidth * (g.eqd / 2 / 206264.8)) / (R1 * FIELD_MAX * D);
}
// the window's width in sky degrees (or arcminutes) at this zoom
function fieldText() {
  if (!eph || st.cur === undefined) return '';
  const g = geometry(eph, st.cur), R = layout(eph.has('ringB') ? eph.v('ringB', st.cur) : undefined).R;
  const deg = innerWidth / R * (g.eqd / 2) / 3600;
  return deg >= 1 ? `${deg < 10 ? deg.toFixed(1) : Math.round(deg)}° across` : `${Math.max(1, Math.round(deg * 60))}′ across`;
}
const pct = z => { const p = z * 100; return (p >= 10 ? Math.round(p) : p >= 1 ? p.toFixed(1) : +p.toPrecision(2)) + ' %'; };
function setZoom(z) {
  const lo = zoomMin();
  st.zoom = Math.min(ZOOM[1], Math.max(lo, z));
  $('zout').disabled = st.zoom <= lo * 1.0001; $('zin').disabled = st.zoom >= ZOOM[1];
  const f = fieldText();
  $('zpct').textContent = pct(st.zoom) + (f ? ' · ' + f : '');
  $('zin').title = `Zoom in (${pct(st.zoom)})`; $('zout').title = `Zoom out (${pct(st.zoom)})`;
  schedule();
}
// finer steps near the default size, bigger ones when zoomed far out
const zstep = z => (z < 0.02 ? 2 : z < 0.5 ? 1.5 : 1.2);
$('zin').onclick = () => setZoom(st.zoom * zstep(st.zoom)); $('zout').onclick = () => setZoom(st.zoom / zstep(st.zoom / 1.2));
$('zout').ondblclick = $('zin').ondblclick = ev => { ev.preventDefault(); };
// wheel / trackpad pinch over the disc zooms; a plain wheel only while the page itself does not scroll (desktop fit)
document.addEventListener('wheel', ev => {
  // anywhere over the disc's stage, but not over a panel, the chart, the header or a popup (they scroll or have their own use)
  if (ev.target.closest('.glass, .sky, .top, .cal, dialog, .foot') || !ev.target.closest('.stage')) return;
  const pageScrolls = document.documentElement.scrollHeight > innerHeight + 1;
  if (!ev.ctrlKey && pageScrolls) return;
  ev.preventDefault();
  const d = ev.deltaY * (ev.deltaMode === 1 ? 33 : ev.deltaMode === 2 ? innerHeight : 1);
  setZoom(st.zoom * Math.exp(-d * (ev.ctrlKey ? 0.01 : 0.0015)));
}, { passive: false });
// two-finger pinch over the disc's stage zooms (phones, tablets). Touches land on the stage's empty space, not on the
// canvas, so this listens on the document with the wheel's filter; that space allows only vertical panning (CSS), so
// the browser does not zoom the page itself
{
  const pts = new Map(); let pinch = null;
  const gap = () => { const [a, b] = [...pts.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  const onStage = t => t.closest('.stage') && !t.closest('.glass, .sky, .top, .cal, dialog, .foot, .mtabs');
  document.addEventListener('pointerdown', ev => {
    if (ev.pointerType !== 'touch' || !onStage(ev.target)) return;
    pts.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (pts.size === 2) pinch = { d: gap(), z: st.zoom };
  });
  document.addEventListener('pointermove', ev => {
    if (!pts.has(ev.pointerId)) return;
    pts.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (pinch && pts.size === 2 && pinch.d > 10) setZoom(pinch.z * gap() / pinch.d);
  });
  const up = ev => { pts.delete(ev.pointerId); if (pts.size < 2) pinch = null; };
  for (const t of ['pointerup', 'pointercancel']) document.addEventListener(t, up);
  // Safari (iOS) sends its own gesture events too: keep them from zooming the page over the stage
  for (const t of ['gesturestart', 'gesturechange']) document.addEventListener(t, ev => { if (onStage(ev.target)) ev.preventDefault(); }, { passive: false });
}
addEventListener('keydown', ev => {
  if (ev.target.closest('input')) return;
  if (ev.key === '+' || ev.key === '=') setZoom(st.zoom * 1.2);
  else if (ev.key === '-') setZoom(st.zoom / 1.2);
  else if (ev.key === '0') setZoom(1);
});
$('nvbtn').onclick = () => { const on = document.documentElement.classList.toggle('nv'); $('nvbtn').setAttribute('aria-pressed', on); };
const ori = v => { st.sky = v; store.set('sky', v); $('oAxis').setAttribute('aria-pressed', !v); $('oSky').setAttribute('aria-pressed', v); schedule(); };
$('oAxis').onclick = () => ori(false); $('oSky').onclick = () => ori(true);
$('axis').onclick = () => { st.axis = !st.axis; store.set('axis', st.axis); $('axis').setAttribute('aria-pressed', st.axis); schedule(); };
$('grid').onclick = () => { st.grid = !st.grid; store.set('grid', st.grid); $('grid').setAttribute('aria-pressed', st.grid); $('axis').setAttribute('aria-pressed', st.axis); schedule(); };
$('orbits').onclick = () => { st.orbits = !st.orbits; store.set('orbits', st.orbits); $('orbits').setAttribute('aria-pressed', st.orbits); $('grid').setAttribute('aria-pressed', st.grid); schedule(); };
$('names').onclick = () => { st.names = !st.names; store.set('names', st.names); $('names').setAttribute('aria-pressed', st.names); schedule(); };

async function start() {
  manifest = await busy(fetch('data/manifest.json').then(r => r.json()));
  if (!manifest.planets.includes(st.planet)) st.planet = manifest.planets.includes('jupiter') ? 'jupiter' : manifest.planets[0];
  const n = params.get('n');
  st.ymd = n && /^\d{4}-\d\d-\d\d$/.test(n) ? n.split('-').map(Number) : tonightOf(jdFromMs(Date.now()), st.site);
  st.grs = store.get('grs', null) || manifest.grs;
  $('lat').value = st.site.lat.toFixed(1); $('lon').value = st.site.lon.toFixed(1); $('alim').value = limits().alt; zoneUI(); siteText();
  $('axisO').dataset.base = $('axisO').textContent; setTz(st.tz); setZoom(st.zoom); ori(st.sky); $('names').setAttribute('aria-pressed', st.names); $('orbits').setAttribute('aria-pressed', st.orbits);
  planets(); credits(); grsNote();
  if (st.tab === 'm') showTab(true);
  const ys = manifest.packs.map(s => +s.split('-').pop());
  $('span').textContent = `Data ${Math.min(...ys)}–${Math.max(...ys)}`;
  cal.min = [Math.min(...ys), 1, 1]; cal.max = [Math.max(...ys), 12, 30];
  $('built').textContent = `built ${manifest.built.slice(0, 10)}`;
  await full(); moonTabs(); setZoom(st.zoom);
  // a shared moment (?t=2026-12-17T03:55Z, UT): shown when it falls in the night
  const tq = Date.parse((params.get('t') || '').replace(/Z?$/, 'Z'));
  if (isFinite(tq)) { const jt = jdFromMs(tq); if (jt >= plan.start && jt <= plan.end) goTo(jt); }
  urlState();
  requestAnimationFrame(() => setTimeout(loadStars, 0));
  // offline at the telescope: the page and the nights already opened are kept (sw.js)
  if (EMBED) {
    // for the Astro gallery's comparison: the disc at any moment of this night into a canvas, and its facts
    window.AlachPlanets = {
      async ready() { for (let i = 0; i < 300 && !plan; i++) await new Promise(r => setTimeout(r, 50)); if (plan) await texture(st.planet); return !!plan; },
      render(o) {
        const c = document.createElement('canvas'); c.width = o.W; c.height = o.H;
        drawDisc({ ctx: c.getContext('2d'), W: o.W, H: o.H, cx: o.cx ?? o.W / 2, cy: o.cy ?? o.H / 2, R: o.R, jd: o.jd ?? st.cur, dpr: o.dpr || 1, layers: o.layers || { disc: true, moons: true } });
        return c;
      },
      facts(jd = st.cur) { const g = geometry(eph, jd); return { planet: st.planet, jd, cm: g.cm, P: g.P, De: g.De, eqd: g.eqd, polarRatio: g.pold / g.eqd, ringB: g.ringB, illum: g.illum, moons: moonsAt(eph, jd, g).map(mm => ({ name: mm.name, x: mm.x, y: mm.y, transit: mm.transit, occulted: mm.occulted, eclipsed: mm.eclipsed, shadow: mm.shadow })) }; },
    };
    // the brand opens the full page in a new tab (same planet, night and moment, the visitor's own settings)
    document.documentElement.classList.add('embed');
    const a = document.querySelector('.brand a'), u = () => { const q = new URL(location.href); for (const k of ['embed', 'lat', 'lon']) q.searchParams.delete(k); return q.pathname + q.search; };
    a.target = '_blank'; a.rel = 'noopener'; a.title = 'Open AlachPlanets in a new tab'; a.href = u();
    a.addEventListener('pointerenter', () => { a.href = u(); }); a.addEventListener('focus', () => { a.href = u(); });
  }
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) navigator.serviceWorker.register('sw.js').catch(() => {});
  autoLocate();
  const ro = new ResizeObserver(() => schedule()); ro.observe(skyEl); ro.observe(cv.parentElement); ro.observe(document.querySelector('.stage>.sky'));
}
start().catch(e => { $('vh').textContent = 'Could not load the ephemerides'; $('vw').textContent = String(e); });

// two-way toggles: a thumb slides under the chosen side (CSS .seg::before reads --x / --w)
for (const seg of document.querySelectorAll('.seg')) {
  const place = () => {
    const b = seg.querySelector('button[aria-pressed=true]');
    if (!b) return;
    seg.style.setProperty('--x', b.offsetLeft + 'px'); seg.style.setProperty('--w', b.offsetWidth + 'px');
    seg.classList.add('ready');
  };
  new MutationObserver(place).observe(seg, { attributes: true, subtree: true, attributeFilter: ['aria-pressed'] });
  new ResizeObserver(place).observe(seg);
  place();
}

// site menu: the brand opens the alach.pl pages
function siteOpen(open) { $('sitemenu').hidden = !open; $('sitebtn').setAttribute('aria-expanded', open); }
$('sitebtn').onclick = e => { e.stopPropagation(); setOpen(false); siteOpen($('sitemenu').hidden); };
$('sitemenu').onclick = e => e.stopPropagation();
document.addEventListener('click', () => { if (!$('sitemenu').hidden) siteOpen(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('sitemenu').hidden) { siteOpen(false); $('sitebtn').focus(); } });

// settings menu (times, disc orientation, zoom, names, orbits, night vision)
function setOpen(open) { $('setmenu').hidden = !open; $('setbtn').setAttribute('aria-expanded', open); }
$('setbtn').onclick = e => { e.stopPropagation(); siteOpen(false); setOpen($('setmenu').hidden); };
$('setmenu').onclick = e => e.stopPropagation();
document.addEventListener('click', () => { if (!$('setmenu').hidden) setOpen(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('setmenu').hidden) { setOpen(false); $('setbtn').focus(); } });
for (const b of document.querySelectorAll('#mtabs button[data-mt]')) b.onclick = () => setMt(st.mt === b.dataset.mt ? '' : b.dataset.mt);
$('mclose').onclick = () => setMt('');
$('mscrim').onclick = () => setMt('');
document.addEventListener('keydown', e => { if (e.key === 'Escape' && MQ.matches && st.mt && $('cal').hidden && $('setmenu').hidden && $('sitemenu').hidden) setMt(''); });
MQ.addEventListener('change', placePanels);
placePanels();

// --- the whole sky above the site at the moment: zenith in the middle, horizon round the edge, north up, east left
// (as seen looking up); the real stars (Yale BSC) and the planet. Equal steps in altitude (azimuthal equidistant).
const PLANET_COL = { mercury: '#c9c1b5', venus: '#f1e6c6', mars: '#e5865c', jupiter: '#e6cda6', saturn: '#e9c983', uranus: '#aee2e8', neptune: '#7d97f2' };
const DIRS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
function drawAllSky() {
  const cv2 = $('allsky'), fig = cv2 && cv2.parentElement;
  if (fig && !MQ.matches) { // desktop: as big as the room left under the summary allows (up to 200 px), else hidden
    fig.style.display = ''; cv2.style.width = cv2.style.height = '200px';
    const room = document.querySelector('.stage>.sky').getBoundingClientRect().top - fig.getBoundingClientRect().top - 34;
    const size = Math.min(200, Math.floor(room));
    if (size < 130) { fig.style.display = 'none'; return; }
    cv2.style.width = cv2.style.height = size + 'px'; fig.style.width = size + 'px';
  } else if (fig) { cv2.style.width = cv2.style.height = fig.style.width = fig.style.display = ''; }
  if (!cv2 || !eph || !plan || !cv2.clientWidth) { if (cv2) $('allskycap').textContent = ''; return; }
  const j = st.cur, S = cv2.clientWidth, dpr = Math.min(2, devicePixelRatio || 1);
  // both sides: a fresh canvas is 300 x 150, so at 150 px on a 2x screen the width alone already looked right
  if (cv2.width !== Math.round(S * dpr) || cv2.height !== Math.round(S * dpr)) { cv2.width = cv2.height = Math.round(S * dpr); }
  const c = cv2.getContext('2d'); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, S, S);
  const cx = S / 2, cy = S / 2, R = S / 2 - 22;
  const P = (alt, az) => { const r = (90 - alt) / 90 * R, a = az * D; return [cx - r * Math.sin(a), cy - r * Math.cos(a)]; };
  // sky colour from the Sun: night, twilight, day
  const sun = altaz(eph, 'sun', j, st.site)[0], k = Math.max(0, Math.min(1, (sun + 18) / 18));
  // the dome: darkest at the zenith, a soft glow towards the horizon (day: only a faint blue-grey)
  const dome = c.createRadialGradient(cx, cy, 0, cx, cy, R);
  dome.addColorStop(0, mix('#080b0e', '#131a21', k)); dome.addColorStop(.75, mix('#0c1015', '#161f28', k)); dome.addColorStop(1, mix('#18212a', '#1d2731', k));
  c.fillStyle = dome; c.beginPath(); c.arc(cx, cy, R, 0, 2 * Math.PI); c.fill();
  c.strokeStyle = 'rgba(255,255,255,.07)'; c.lineWidth = 1;
  for (const a of [30, 60]) { c.beginPath(); c.arc(cx, cy, (90 - a) / 90 * R, 0, 2 * Math.PI); c.stroke(); }
  c.fillStyle = 'rgba(147,160,168,.45)'; c.font = '500 9px Geist, system-ui, sans-serif'; c.textAlign = 'left'; c.textBaseline = 'middle';
  for (const a of [30, 60]) c.fillText(a + '°', cx + 3, cy - (90 - a) / 90 * R + 6);
  for (let az = 0; az < 360; az += 45) { const [x, y] = P(0, az); c.beginPath(); c.moveTo(cx, cy); c.lineTo(x, y); c.stroke(); }
  // limit circle (the lowest altitude you image at)
  const lim = limits(); c.strokeStyle = 'rgba(226,182,92,.45)'; c.setLineDash([3, 4]);
  c.beginPath(); c.arc(cx, cy, (90 - lim.alt) / 90 * R, 0, 2 * Math.PI); c.stroke(); c.setLineDash([]);
  // stars
  if (k < 0.95) {
    const lst = gast(eph, j) * 15 + st.site.lon, f = st.site.lat * D, sf = Math.sin(f), cf = Math.cos(f);
    c.save(); c.beginPath(); c.arc(cx, cy, R, 0, 2 * Math.PI); c.clip();
    for (const s of starCat) {
      if (s.m > 5.2) continue;
      const H = lst * D - s.ra, sd = Math.sin(s.de), cd = Math.cos(s.de);
      const sa = sf * sd + cf * cd * Math.cos(H); if (sa < 0) continue;
      const alt = Math.asin(sa) / D, az = Math.atan2(-cd * Math.sin(H), sd * cf - cd * sf * Math.cos(H)) / D;
      const [x, y] = P(alt, az);
      c.globalAlpha = s.a * (1 - k); c.fillStyle = s.col; c.beginPath(); c.arc(x, y, Math.max(0.5, s.r * 0.55), 0, 2 * Math.PI); c.fill();
    }
    c.restore(); c.globalAlpha = 1;
  }
  // a soft horizon edge, then the compass (N in the accent)
  const edge = c.createRadialGradient(cx, cy, R - 6, cx, cy, R + 3);
  edge.addColorStop(0, 'rgba(142,214,255,0)'); edge.addColorStop(1, 'rgba(142,214,255,.22)');
  c.fillStyle = edge; c.beginPath(); c.arc(cx, cy, R + 3, 0, 2 * Math.PI); c.arc(cx, cy, R - 6, 0, 2 * Math.PI, true); c.fill();
  c.font = '600 12.5px Geist, system-ui, sans-serif'; c.textAlign = 'center'; c.textBaseline = 'middle';
  for (const [t, az] of [['N', 0], ['E', 90], ['S', 180], ['W', 270]]) { const [x, y] = P(-14, az); c.fillStyle = t === 'N' ? ACC : '#a9b4bb'; c.fillText(t, x, y); }
  // the planet
  const [pa, pz] = altaz(eph, 'planet', j, st.site);
  if (pa > 0) {
    const [x, y] = P(pa, pz);
    c.fillStyle = PLANET_COL[st.planet]; c.beginPath(); c.arc(x, y, 5, 0, 2 * Math.PI); c.fill();
    c.strokeStyle = ACC; c.lineWidth = 1.5; c.beginPath(); c.arc(x, y, 9, 0, 2 * Math.PI); c.stroke();
  }
  $('allskycap').textContent = pa > 0
    ? `${NAMES[st.planet]} at ${Math.round(pa)}° altitude, ${DIRS[Math.round(pz / 45) % 8]} · ${hm(j)}`
    : `${NAMES[st.planet]} below the horizon · ${hm(j)}`;
}

// tab underlines slide from tab to tab: one accent bar per tab list follows the selected tab
for (const tl of document.querySelectorAll('.tabs[role=tablist]')) {
  const bar = document.createElement('span'); bar.className = 'tabbar'; bar.setAttribute('aria-hidden', 'true'); tl.append(bar); tl.classList.add('slide');
  const place = () => {
    const on = tl.querySelector('button[aria-selected=true]');
    if (!on || !on.offsetWidth) { bar.style.opacity = 0; return; }
    bar.style.opacity = 1; bar.style.width = on.offsetWidth + 'px'; bar.style.transform = `translateX(${on.offsetLeft}px)`;
  };
  new MutationObserver(place).observe(tl, { subtree: true, attributes: true, attributeFilter: ['aria-selected'] });
  new ResizeObserver(place).observe(tl);
  place();
}
