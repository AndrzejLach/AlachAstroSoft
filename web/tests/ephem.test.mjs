// The browser's ephemeris code against the Python core (tests/data/web/golden.json, written by
// `derot web golden`). Tolerances: CM 0.001 deg, P/De 1e-4 deg, moons 0.001 arcsec (1 % of the
// phase-1 limits); altitudes 0.01 deg; rise / set / twilight / transit within 20 s; events exact.
// Run: node web/tests/ephem.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { Pack, Ephemeris, altaz, nightPlan, geometry, moonsAt, grsTransits, msFromJd, constellation, magnitude, moonRaDec, tonightOf, sunAltLow, jdFromMs, dispersionArcsec, refractionDeg, marsLs, elongation } from '../js/ephem.js';

const here = dirname(fileURLToPath(import.meta.url));
const gdir = join(here, '..', '..', 'tests', 'data', 'web');
const golden = JSON.parse(readFileSync(join(gdir, 'golden.json'), 'utf8'));

function load(stem) {
  const h = JSON.parse(readFileSync(join(gdir, 'packs', stem + '.json'), 'utf8'));
  const b = readFileSync(join(gdir, 'packs', stem + '.bin'));
  return new Ephemeris([new Pack(h, b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength))]);
}
const ang = (a, b) => Math.abs(((a - b + 540) % 360) - 180);
const secs = (a, b) => (a === null || b === null ? (a === b ? 0 : Infinity) : Math.abs(a - b) * 86400);

for (const c of golden.cases) {
  const eph = load(c.pack);

  test(`${c.planet} ${c.night}: geometry and moons`, () => {
    for (const r of c.geometry) {
      const g = geometry(eph, r.jd);
      for (const [s, v] of Object.entries(r.cm)) assert.ok(ang(g.cm[s], v) < 1e-3, `CM ${s} ${g.cm[s]} vs ${v}`);
      assert.ok(ang(g.P, r.P) < 1e-4, `P ${g.P} vs ${r.P}`);
      assert.ok(Math.abs(g.De - r.De) < 1e-4, 'De');
      assert.ok(Math.abs(g.eqd - r.eqd) < 1e-4, 'diameter');
      assert.ok(ang(eph.v('ra', r.jd), r.ra) < 1e-4 && Math.abs(eph.v('dec', r.jd) - r.dec) < 1e-4, 'RA/Dec');
      if (r.moons) {
        const rad = r.eqd / 2;
        for (const m of moonsAt(eph, r.jd, g)) {
          const [x, y, z] = r.moons[m.name];
          assert.ok(Math.abs(m.x - x) * rad < 1e-3 && Math.abs(m.y - y) * rad < 1e-3, `${m.name} offset`);
          assert.ok(Math.abs(m.z - z) < 1e-3, `${m.name} depth`);
        }
      }
    }
  });

  test(`${c.planet} ${c.night}: night plans at three sites`, () => {
    const [y, mo, d] = c.night.split('-').map(Number);
    for (const s of c.sites) {
      const site = { lat: s.site[0], lon: s.site[1], elev: s.site[2] };
      const p = nightPlan(eph, [y, mo, d], site, -12, 20);
      assert.ok(Math.abs(p.start - s.start) < 1e-9);
      for (let i = 0; i < s.samples.jd.length; i++) {
        const j = s.samples.jd[i];
        const [alt, az] = altaz(eph, 'planet', j, site), salt = altaz(eph, 'sun', j, site)[0];
        assert.ok(Math.abs(alt - s.samples.alt[i]) < 0.01, `alt ${alt} vs ${s.samples.alt[i]}`);
        if (s.samples.alt[i] > -80 && s.samples.alt[i] < 85) assert.ok(ang(az, s.samples.az[i]) < 0.02, `az ${az} vs ${s.samples.az[i]}`);
        assert.ok(Math.abs(salt - s.samples.sun_alt[i]) < 0.01, `sun ${salt} vs ${s.samples.sun_alt[i]}`);
      }
      const near = (a, b, what) => assert.ok(secs(a, b) < 20, `${what} ${a} vs ${b} (${secs(a, b).toFixed(1)} s) at ${s.site}`);
      near(p.sunset, s.sunset, 'sunset'); near(p.sunrise, s.sunrise, 'sunrise');
      near(p.rise, s.rise, 'rise'); near(p.set, s.set, 'set'); near(p.transit, s.transit, 'transit');
      for (const k of Object.keys(s.twilight)) { near(p.twilight[k][0], s.twilight[k][0], k + ' dusk'); near(p.twilight[k][1], s.twilight[k][1], k + ' dawn'); }
      assert.equal(p.observable.length, s.observable.length, 'observable stretches');
      p.observable.forEach((iv, i) => { near(iv[0], s.observable[i][0], 'obs start'); near(iv[1], s.observable[i][1], 'obs end'); });
      assert.ok(Math.abs(p.maxAlt - s.max_alt) < 0.01);
    }
  });

  if (c.events) test(`${c.planet} ${c.night}: events are the core's`, () => {
    const mine = eph.events(eph.start, eph.end).filter(e => e.a >= eph.start && e.a < eph.end)
      .map(e => [e.k, e.m, e.a, e.b]).sort((p, q) => p[2] - q[2] || (p[0] < q[0] ? -1 : 1));
    assert.equal(mine.length, c.events.length);
    mine.forEach((e, i) => {
      assert.equal(e[0], c.events[i][0]); assert.deepEqual(e[1], c.events[i][1]);
      assert.ok(secs(e[2], c.events[i][2]) < 0.1 && secs(e[3], c.events[i][3]) < 0.1);
    });
  });

  if (c.events) test(`${c.planet} ${c.night}: shadows drawn on the disc during shadow transits`, () => {
    for (const e of c.events.filter(e => e[0] === 'shadow')) {
      const mid = (e[2] + e[3]) / 2, m = moonsAt(eph, mid).find(m => m.name === e[1][0]);
      assert.ok(m.shadow, `${e[1][0]} shadow at ${new Date(msFromJd(mid)).toISOString()}`);
      for (const t of [e[2] - 3 / 1440, e[3] + 3 / 1440]) assert.equal(moonsAt(eph, t).find(m => m.name === e[1][0]).shadow, null);
    }
    for (const e of c.events.filter(e => e[0] === 'transit')) {
      const m = moonsAt(eph, (e[2] + e[3]) / 2).find(m => m.name === e[1][0]);
      assert.ok(m.transit);
    }
  });

  if (c.grs) test(`${c.planet} ${c.night}: GRS transits`, () => {
    const mine = grsTransits(eph, c.grs, c.grs.range[0], c.grs.range[1]);
    assert.equal(mine.length, c.grs.transits.length);
    mine.forEach((t, i) => assert.ok(secs(t, c.grs.transits[i]) < 2, `GRS ${secs(t, c.grs.transits[i])} s`));
  });
}

// Constellation and magnitude against Skyfield (load_constellation_map, planetary_magnitude) at 70 random
// moments 2020-2032 (tests/data/web/constellations.json). Saturn and Uranus need sub-latitudes: not checked here.
test('constellation and magnitude match Skyfield', () => {
  globalThis.window = globalThis;
  new Function(readFileSync(join(here, '..', 'js', 'constellations.js'), 'utf8'))();
  const rows = JSON.parse(readFileSync(join(gdir, 'constellations.json'), 'utf8'));
  for (const [p, jd, ra, dec, con, r, d, ph, mag] of rows) {
    assert.equal(constellation(ra, dec, jd), con, `${p} at JD ${jd}`);
    if (mag !== null && p !== 'saturn' && p !== 'uranus')
      assert.ok(Math.abs(magnitude(p, r, d, ph, { year: 2000 + (jd - 2451545) / 365.25 }) - mag) < (p === 'mercury' ? 0.2 : 0.05), `${p} mag at JD ${jd}`);
  }
});

// Saturn (rings included) and Uranus against Skyfield's planetary_magnitude, with the core's sub-latitudes
// (Saturn planetocentric, as the page passes them) at 30 random moments each 2020-2032 (tests/data/web/magnitudes.json)
test('Saturn and Uranus magnitudes match Skyfield', () => {
  const rows = JSON.parse(readFileSync(join(gdir, 'magnitudes.json'), 'utf8'));
  for (const [p, jd, r, d, ph, sunLat, earthLat, mag] of rows) {
    const m = magnitude(p, r, d, ph, { year: 2000 + (jd - 2451545) / 365.25, sunLat, earthLat });
    assert.ok(Math.abs(m - mag) < 0.03, `${p} mag at JD ${jd}: ${m} vs ${mag}`);
  }
});

// The low-precision Moon against Skyfield at 40 random moments 2020-2032 (tests/data/web/moon.json): within 0.3 deg
// on the sky and 1 % in distance (enough for its phase, altitude and distance from the planet)
test('Moon position matches Skyfield', () => {
  const rows = JSON.parse(readFileSync(join(gdir, 'moon.json'), 'utf8')), r = Math.PI / 180;
  for (const [jd, ra, dec, dist] of rows) {
    const [a, d, km] = moonRaDec(jd);
    const c = Math.sin(d * r) * Math.sin(dec * r) + Math.cos(d * r) * Math.cos(dec * r) * Math.cos((a - ra) * r);
    const off = Math.acos(Math.min(1, c)) / r;
    assert.ok(off < 0.3, `Moon at JD ${jd} off by ${off.toFixed(3)} deg`);
    assert.ok(Math.abs(km / dist - 1) < 0.01, `Moon distance at JD ${jd}`);
  }
});

test('tonight moves to the coming night once the Sun is up (Warsaw, 16 Dec 2026, sunrise ~06:43 UT)', () => {
  const site = { lat: 52.23, lon: 21.01 }, at = iso => tonightOf(jdFromMs(Date.parse(iso)), site).join('-');
  assert.equal(at('2026-12-16T05:30:00Z'), '2026-12-15');   // before sunrise: still last night
  assert.equal(at('2026-12-16T07:30:00Z'), '2026-12-16');   // after sunrise: the coming night
  assert.equal(at('2026-12-16T13:00:00Z'), '2026-12-16');   // afternoon
  assert.equal(at('2026-12-16T23:30:00Z'), '2026-12-16');   // the night itself
  // the low-precision Sun: rises between 06:30 and 06:55 UT that day
  const alt = iso => sunAltLow(jdFromMs(Date.parse(iso)), site);
  assert.ok(alt('2026-12-16T06:30:00Z') < -0.8333 && alt('2026-12-16T06:55:00Z') > -0.8333);
});

test('imaging facts: dispersion as the app core, refraction, Mars Ls, Venus elongation', () => {
  // the core's dispersion_arcsec: 1.1434" at 30 deg (sea level), 2.3220" at 15 deg from 500 m
  assert.ok(Math.abs(dispersionArcsec(30) - 1.143444) < 1e-4);
  assert.ok(Math.abs(dispersionArcsec(15, 500) - 2.321962) < 1e-4);
  // Saemundsson: about 29' at the horizon, 1' at 45 deg
  assert.ok(Math.abs(refractionDeg(0) * 60 - 29.0) < 0.5);
  assert.ok(Math.abs(refractionDeg(45) * 60 - 1.0) < 0.05);
  // Allison & McEwen (2000), their worked example: 2000 Jan 6 0h UT, Ls 277.18758
  assert.ok(Math.abs(marsLs(2451549.5) - 277.18758) < 0.01);
  // Venus 2026-05-11 0h UT: Skyfield gives 29.8133 deg east of the Sun
  const e = elongation(load('venus-2026-05-09'), 2461170.5);
  assert.ok(Math.abs(e.deg - 29.8133) < 0.01, String(e.deg)); assert.equal(e.side, 'east');
});
