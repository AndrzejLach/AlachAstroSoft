# Ephemerides on the web — concept

Status: **W0 + most of W1 built and published 2026-12-14 as AlachPlanets at https://www.alach.pl/planets/** (alach-site
repo folder `planets/`, data 2020–2032, one-column phone layout below 1024 px). Owner: "build it" (the recommended answers to §8
taken as the defaults). Code: `src/derot/web/` (packs, site build, golden values), `derot web build|golden`,
page in `web/` (plain ES modules, no build step: TypeScript + Vite were dropped as needless for ~1 000
lines; the `node:test` suite runs on the Node in CI). Validation: docs/validation/ephemeris-web.md.
Still open from W1: city search, Lighthouse check; fonts as WOFF2 (219 KB of TTF; needs fonttools). Each later
publish needs the owner's "publish".
Concept mock: https://claude.ai/artifact/A1f5W1ytEp3MeA2YoYP3KR (source `out/web-concept/index.html`, git-ignored).

Owner's request: "make online / browser version of ephemerides — just plan and present concept".

## 0. Recommendation in one paragraph

A **static page on alach.pl** (`alach.pl/astrosoft/tonight`, name to decide) that answers *"can I image
Jupiter tonight from where I am, when, and what will it look like?"*. The heavy astronomy stays in the
Python core: at build time `derot` writes compact **Chebyshev "ephemeris packs"** (site-independent,
geocentric quantities: planet and Sun positions, CM in every system, P, De, Ds, diameters, phase, ring B,
moon offsets, and the moon-event list), one small file per planet per year. In the browser a **small
TypeScript evaluator** reads the packs and does only the site-dependent part (alt/az, twilight,
rise/transit/set, "observable" windows, which events can be seen) plus the drawing (timeline, a
three.js globe with the moons). No server, no Python in the browser, no API to run. Accuracy is the
Python core's, checked by golden-value tests in CI. This is option (a) done with fitted polynomials
instead of tables, plus a thin slice of (d).

## 1. Who it is for and what it covers

| Audience | What they want | In the MVP |
|---|---|---|
| The owner at the telescope, on a phone or laptop away from the Mac | Tonight's window, events, the disc, without starting the app | yes |
| Other planetary imagers (forum friends, testers of the app) | Same, from their own site; a link to share ("GRS transit tonight at 21:40 UT") | yes |
| Visitors of alach.pl/astro | "What does Jupiter look like now", a taste of AlachAstroSoft, a path to the download | yes (same page) |
| Precise work (derotation, measurement) | Not on the web: that needs images and the app | no |

**MVP contents** (follows the planner hierarchy proposed in `docs/design/ephemeris-audit.md`, branch
`claude/ephem-audit`, so the app and the web read alike):
1. **Verdict** for the chosen night and site: "6.8 h observable", the window, the best moment.
2. **Night timeline**: altitude curve, twilight bands, altitude limit, labelled event lanes, a cursor.
3. **Disc at the cursor moment**: phase, P, moons and their shadows, Saturn's rings, feature names
   (belts, zones, GRS); "axis up" or "sky" orientation.
4. **Facts at the moment**: altitude, airmass, CM I/II/III, diameter, P, De, ring B.
5. **Events**: Jupiter TR/SH/OC/EC, double shadows, GRS on the CM; Saturn moon events and ring
   occultations; each marked observable or not from the site.
6. **Planets**: Mercury–Neptune for the planner and facts; moons and events for Jupiter and Saturn
   (Uranus/Neptune moons opt-in later, as in the app).

**Later**: season strip, moon strip, mutual events, a month calendar of events, offline (PWA), shared
links with a moment.

**Not on the web**: anything with images (measure, derotate, stack, maps from your own data),
notifications in the background, accounts.

## 2. Architecture options

Sizes measured on the owner's kernels (2026-12-13): `de440s.bsp` 32.7 MB; satellite excerpts
1990–2040: `jup365` 23.3 MB, `sat441` 37.7 MB, `ura111xl-*` 12.5 MB, `nep097` 4.5 MB, `mar099` 60.5 MB (Phobos, Deimos; added 2026-12-14). Total ≈ 165 MB.

### (a) Static site with precomputed data + client rendering

Python computes, per planet, the quantities that do not depend on the observer's site and writes them as
data; JS interpolates and adds the site-dependent part.

- **Why site-independence holds**: going from Earth's centre to a site moves Jupiter by ≤ 2″ (parallax)
  and changes the light time by ≤ 21 ms. The effect on CM is < 0.001°, on P/De/Ds < 0.0001°, on moon
  offsets relative to the planet < 0.001″. All far inside CLAUDE.md's Phase 1 tolerances (CM 0.1°,
  P/De/Ds 0.01°, moons 0.1″). Alt/az need the site, but only from the planet's and Sun's RA/Dec, which
  is short, well-known spherical astronomy (sidereal time, refraction-free altitude like `sky.py`).
- **Tables vs fitted polynomials**: hourly tables + linear interpolation would miss Io's motion (it
  curves noticeably within an hour; quadratic error ~0.05″ at 10-min steps). **Chebyshev segments**
  (what the JPL kernels themselves use) give the same accuracy as the source at a fraction of the size:
  fit each quantity per segment and keep the fit residual below 1/100 of the tolerance.
- **Size** (estimate, to be confirmed in W0): geometry ≈ 12 quantities × daily segments × 8 coefficients
  ≈ 150 KB/planet/year; Galilean offsets ≈ 4 moons × 3 axes × half-day segments × 12 coefficients
  ≈ 400 KB/year; Saturn's 8 moons ≈ 600 KB/year; Sun ≈ 20 KB/year. Gzipped Float32 → roughly
  **0.2–0.5 MB per planet-year**, loaded only for the year shown. A rolling window (last year → +5
  years) is ≈ 10 MB on the server for all planets; the whole 1990–2040 ≈ 60–80 MB, still fine for static
  hosting but not needed at first.
- **Events** (moon events, GRS on the CM, ring occultations) are precomputed by `core/ephem/events.py`
  as lists of geocentric times (a year of Jupiter ≈ 2 000 contacts ≈ 30 KB). The browser only marks
  which are observable from the site. GRS times are recomputed in JS from CM II and the GRS longitude,
  so a user's own GRS value works.
- Accuracy: **as the Python core** (± the fit residual, tested). Cost: **zero** (FTP static hosting).
  Hosting: the existing alach.pl pipeline. Maintenance: rebuild packs once a year or when a kernel or a
  rotation model changes; the JS evaluator is small and stable.

### (b) Python in the browser (Pyodide) running the real core

- Pyodide 0.27 ships numpy, scipy, astropy, opencv-python; skyfield and jplephem are pure Python and
  install with micropip. **numba does not run** (no LLVM JIT in WASM): the renderer's numba paths need
  their pure-numpy fallbacks. astropy's IERS auto-download must be off (no network to IERS).
- First load: Pyodide core ~10 MB + numpy/scipy/astropy ~35 MB + kernels (de440s alone 33 MB; Jupiter
  + Saturn excerpts another 61 MB). Even trimmed to ±5 years this is **~60–80 MB and 15–40 s before the
  first number**, worse on a phone at the telescope; memory 300–600 MB, which iOS Safari may kill.
- Accuracy: identical to the app (same code). Cost: zero (static). Maintenance: low code-wise, but a
  fragile stack (Pyodide versions, wheels for astropy, no numba), and a slow page that most visitors
  will leave.
- **Verdict: no** for a public page. It is a good *test harness* idea, not a product.

### (c) Small hosted API running `derot` + a JS front end

- `derot serve`'s ephemeris routes (`/api/ephem/night|events|moment|season|strip`,
  `/api/simulate/moment`) already return what the page needs; a public variant would drop the token and
  every non-ephemeris route.
- cyber_Folks shared hosting does not run long-lived Python with 110 MB kernels, so it needs another
  host: a VPS (~€5/month, patching is the owner's job) or serverless (Cloud Run / Fly.io: free-ish at low
  traffic, cold starts of 5–10 s with kernels loaded, a container to maintain).
- Accuracy: identical. Cost: small but recurring; a second deployment target; rate limiting and abuse
  handling; **the user's location goes to a server** (privacy note, GDPR text needed). The page stops
  working when the server does.
- **Verdict: not for the MVP.** Worth it only if the web later needs things that cannot be precomputed
  (e.g. rendering with the owner's own maps on demand).

### (d) Port the hot paths to JS or Rust→WASM, Python as the reference

- A full port means re-implementing SPK reading, light-time iteration, aberration, IAU rotation models,
  the satellite geometry and the event search: about 3 000 lines of the core, in a second language,
  forever kept in step. Rust→WASM adds a toolchain for code that is not CPU-bound in a browser.
- Accuracy: achievable but must be re-proven for each change. Cost: zero to host. Maintenance: **highest**.
- **Verdict: port only the thin site-dependent slice** (alt/az, twilight, rise/set, observability,
  GRS times from CM II, orthographic projection for the disc) — ≈ 400 lines of TypeScript — and keep the
  rest in Python behind the packs.

### Comparison

| | (a) packs + JS | (b) Pyodide | (c) hosted API | (d) full port |
|---|---|---|---|---|
| Accuracy vs Horizons | as core (fit < 1 % of tolerance) | as core | as core | re-proven |
| First page load | ~1 MB, < 1 s | 60–80 MB, 15–40 s | ~0.5 MB + API calls | ~1 MB |
| Works offline at the telescope | yes (cached / PWA) | after a big first load | no | yes |
| Hosting | alach.pl FTP as today | alach.pl FTP | new host, €0–5/month | alach.pl FTP |
| Privacy (location) | never leaves the browser | never leaves | sent to the server | never leaves |
| Maintenance | yearly pack rebuild + small JS | Pyodide/wheels upkeep | server + container upkeep | two codebases |
| **Recommendation** | **yes** | no | later, if ever | slice only |

## 3. Data and licences

| Data | Licence / rule | On the web |
|---|---|---|
| JPL DE440s, NAIF satellite kernels (jup365, sat441, ura111xl, nep097) | US government work, public domain; credit as courtesy | Never served raw; only derived packs. Footer: "Positions: NASA/JPL DE440 and satellite ephemerides, via AlachAstroSoft". |
| IAU WGCCRE rotation models (Archinal et al. 2018), Jupiter System I/II, Saturn III, Venus "Clouds" | published formulas | Baked into the packs (CM in each system). |
| Map textures for the globe: Hubble OPAL Jupiter/Saturn/Uranus/Neptune (CC BY 4.0), Solar System Scope (CC BY 4.0) | attribution required, changes indicated | Downscaled (2048×1024 WebP, ~200 KB) and served from alach.pl with the credit line from `refmaps.json` under the globe and on an About panel ("reprojected and downscaled"). Mercury/Venus/Mars: SSS, or plain shaded disc. |
| GRS longitude | the owner's setting, **never downloaded** (decision 2026-12-12) | The page ships with the owner's current value as a default (written into the event pack when it is built, with its date and source "from the author's maps"); a visitor can type their own, kept in their browser. GRS times are computed in the browser from CM II. |
| Observer's location | personal data | Three ways, all local: browser geolocation (only on a click, never on load), a city search from a small bundled list (~5 000 cities, GeoNames CC BY 4.0, credited), or typed lat/lon. Rounded to 0.1° before use (≈ 10 km; changes altitudes by < 0.1°), kept in localStorage, never in the URL unless the visitor shares a link and ticks "include site". No server ever sees it — there is no server. |
| Analytics | alach.pl's choice | If the site uses analytics, the page sends no location or event data to it. |

## 4. Reusing the design

- **Look**: the AlachAstroSoft page on alach.pl and the app: Geist, dark-first tokens (bg #121518,
  panel #171b1f, ink #e7eaec, muted #93a0a8, line #2a3036), Mars rust accent only for the one primary
  action and the current selection (2026-12-12 colour rule), amber for warnings, teal focus ring.
  Dark in both themes (a night tool), with a red night-vision switch like the app's Collimate.
- **Layout** (owner, 2026-12-14): the planet is the page. The disc (later the three.js globe) fills the
  screen as the background, centred between the top bar and the bottom panel; everything else floats
  on it in translucent glass panels. Top bar: planet chips, Axis up / Sky, Names, night vision.
  Top left: the verdict (night stepper, "10 h 02 m observable", window, best moment, sunset / dark /
  rises / transit / dawn, site). Top right: a panel with two tabs, **Events** first (tonight's events, two lines
  each: time UT + local and observable or not, then the event; click one to go there; the GRS
  longitude under the list) and **Moment** (altitude, airmass, Sun, CM I/II/III, disc numbers, next
  two events); the tab chosen is remembered. Below the planet, one full-width panel **Tonight's sky**
  with two tabs on one time axis and one cursor (drag anywhere; the tab chosen is remembered):
  **Altitude**, the chart as in the app (noon to noon, day → twilights → night shading, the
  observable part bold with a fill under it, the dashed limit, event dots above, the cursor pill
  "01:07 UT · 42°", the app's legend); and **Moons**, the app's Moons tonight strip turned
  horizontal (east up, west down as on the sky, ±28 radii, the planet as a band with shadow transits
  dark on it and GRS diamonds, moons dashed behind it, Io/Eu/Ga/Ca in the app's colours, its own
  legend). Time labels UT / local / CM II under both. On a phone: top bar, planet, verdict, the
  Events/Moment panel, tonight's sky, stacked.
- **Globe**: SceneKit → three.js. The app already builds its mesh and texture coordinates in Swift from
  the map convention (body (x, z, −y), longitudes increasing to the left, planetographic latitudes);
  the same ~150 lines port to a `BufferGeometry` with the true spheroid flattening. Phase by a sun
  direction uniform in a small shader (Lambert + the app's limb darkening mu^k); moon shadows as
  projected ellipses in the same shader (≤ 4 uniforms). Rings: one textured annulus with the globe's
  shadow computed in the shader, as the Python renderer does it. three.js r160 ≈ 150 KB gzipped.
  A 2D canvas fallback (orthographic disc, no texture) for old phones and as the test reference.
- **Tonight's sky + moon graph**: SVG; the sky chart ports the app's planner timeline one to one;
  the moon graph ports the app's moon strip turned to run across.
- **Names on the disc**: belts/zones from `core/maps/features.py`'s nominal latitudes, GRS from the
  GRS longitude, moons by name — same labels as the app's Simulation "Names".

## 5. Validation (CI)

The Python core is the reference; Horizons stays the truth it is tested against (as today).

1. **Pack fit test (Python, pytest)**: for each planet and quantity, evaluate the Chebyshev pack at
   1 000 random epochs per year and compare with the direct core call; fail above 1 % of the Phase 1
   tolerance (CM 0.001°, P/De/Ds 0.0001°, moon offsets 0.001″, diameter 0.001″).
2. **Golden fixtures (committed)**: `web/tests/golden/*.json`: a few hundred epochs × sites with the core's
   output (alt/az, twilight, rise/transit/set, observable window, CM, P, moon offsets, event list with
   observability). Made by `derot web golden` on a machine with kernels; small (< 200 KB).
3. **JS tests (vitest, Node, in CI)**: the TypeScript evaluator reads the sample packs committed for the
   golden epochs and must match the golden values within the same budgets (alt/az 0.01°, events ±1 s
   after the browser's refinement, rise/set ±30 s like the app's minute).
4. **Horizons spot check (existing fixtures)**: the golden script also checks a few epochs against
   `tests/data/horizons/` so the chain Horizons → core → pack → JS is tested end to end.
5. **Render check (Playwright, optional in CI)**: the 2D disc's limb ellipse, terminator and moon/shadow
   positions at three moments against `core/simulate/moment.py` outlines (positions within 0.5 px at
   400 px), not pixel colours.
6. CI: a new job `web` on ubuntu-latest (Node 22 + uv): steps 1 (only when kernels are cached; skipped
   cleanly otherwise, as today's kernel tests), 3 and 5. Full packs are built locally by
   `derot web build` and deployed with the alach-site workflow.

## 6. Where the code lives

- `web/` in this repo: TypeScript (Vite, no framework or a tiny one such as Preact), `web/tests/`.
- `src/derot/web/` (or `core/ephem/packs.py`): pack writer + `derot web build|golden` CLI.
- Build output `out/web/` → copied into the alach-running repo's `astrosoft/tonight/` by the existing
  alach-site skill (FTP deploy as today). This repo never pushes to the site repo by itself.

## 7. Phases and effort

Effort in focused working days (Claude sessions with the owner's review), not calendar time.

| Phase | Contents | Done when | Effort |
|---|---|---|---|
| **W0 spike** | Pack format (Float32 Chebyshev + JSON header), writer for Jupiter geometry + Galilean offsets + Sun; TS evaluator; fit and golden tests | Jupiter 2027 pack < 600 KB gz; all golden values within budget | 2–3 d |
| **W1 MVP** | Site (geolocation / city / typed), night maths (alt/az, twilight, rise/set, observable window), verdict, timeline, 2D disc with moons + shadows + Saturn rings, facts, Jupiter + Saturn events with observability, all planets' planner; Alach look; deploy to alach.pl | Owner's nights in `docs/validation/ephemeris-visual.md` reproduced to the minute; Lighthouse ≥ 90 on mobile | 7–10 d |
| **W2** | three.js globe with OPAL/SSS textures, feature names, GRS (default + own value), shareable links | Globe outlines match the 2D disc / Python within 0.5 px | 4–6 d |
| **W3** | Season strip, moon strip, mutual events, month calendar of events | Same numbers as the app's Season and strip | 3–4 d |
| **W4** | Offline (PWA, packs cached), night-vision red mode, Polish UI | Works in flight mode after one visit | 2–3 d |

MVP (W0 + W1) ≈ **2 working weeks**; everything ≈ 4–5 weeks.

## 8. Decisions for the owner

1. **Go with (a) static packs + TypeScript** (recommended), or prefer (c) a hosted API?
2. **Address and name**: `alach.pl/astrosoft/tonight` (recommended), `/astro/tonight`, or a subdomain.
   Owner, 2026-12-14: **alach.pl/planets**, named AlachPlanets.
3. **Audience**: public and linked from /astro and /astrosoft (recommended), or unlisted for you and testers.
4. **Years covered at launch**: rolling last year → +5 years (recommended), or the full 1990–2040.
5. **GRS default**: ship your current value from your own maps (recommended), or no default (visitor
   must type one; GRS lane hidden until then).
6. **Map textures**: OPAL/SSS downscaled with credits (recommended), or a plain shaded disc only.
7. **Language**: English (recommended, like the app and the sessions tables), Polish later, or both at once.
8. **Code location**: `web/` in this repo, build copied to the site repo (recommended), or a separate repo.

## 9. As built (2026-12-14)

Accent (owner, 2026-12-14): the astro page's accent, Arctic `#8ED6FF` (rgb 142,214,255), text on it `#06283A` (Rose #F28DB2, Iris #A78BFA, Ice violet #B9A3FF tried before) (`--acc` / `--onacc`; the page's own colour next to
AstroSoft's rust and Astro's Arctic; clear of warn amber, focus teal, the pale-blue labels and Io's gold).
Name (owner): **AlachPlanets** (page title "AlachPlanets"; was "AlachAstro Planets", before that "Planet tonight").

- **Packs** (`src/derot/web/packs.py`): per planet per UTC year, `<planet>-<year>.json` (header, layout,
  that year's moon events from the core's event finder) + `.bin` (float32 Chebyshev coefficients).
  Geometry in 1-day segments, 10 coefficients: RA/Dec of date, distance, diameters, CM per system,
  P, De, Ds, phase, illuminated fraction, bright limb, ring B, Sun RA/Dec/distance, and GAST minus
  the IAU 1982 GMST formula (so the browser's sidereal time equals Skyfield's). Moons (Jupiter,
  Saturn): x / y / depth in equatorial radii, segments of 1/6 orbit, 12 coefficients. Fit error far
  under 1 % of the phase-1 tolerances (tests/test_web_packs.py). Seven planets x three years: 10 MB,
  ~30 s to build on 6 cores; a night loads one planet's year (~0.7 MB for Jupiter).
  Constellation and magnitude are worked out in the browser: the IAU boundaries as Skyfield's B1875
  lookup grid (`web/js/constellations.js`, 21 kB, from `scripts/build_constellations.py`; RA/Dec of
  date -> mean (main nutation term) -> precessed to B1875), magnitudes from Mallama & Hilton (2018)
  as in Skyfield's magnitudelib; both equal Skyfield on 280 random moments 2020-2032 (Mercury within
  0.15 mag from the page's phase angle, the rest within 0.03).
- **Browser maths** (`web/js/ephem.js`): pack evaluation, alt/az with diurnal parallax, crossings
  bisected to 1 s, night plan as `core/ephem/night.py`, GRS transits from CM II, moon states and
  shadows from ray hits on the spheroid (the shadow is drawn where the moon's shadow falls, its
  times come from the core's events). `web/tests/ephem.test.mjs` compares it with the core on three
  nights x three sites (`tests/data/web/golden.json`, from `derot web golden`).
- **Page** (`web/index.html`, `js/app.js`, `css/tonight.css`): the concept's layout. Disc drawn per
  pixel from the reference map (OPAL / Solar System Scope, 2048 x 1024 JPEG with credit), Minnaert
  shading, phase, moon shadows; Jupiter's map is shifted in System II so its GRS sits at the GRS
  setting; Saturn's rings with globe/ring shadows (nominal ring brightness, not a ring map).
  Map colours: OPAL's ice giants and Saturn 2026a are not true colour (green, a hue per band), so
  their mean colour is set to the usual look (`TINT`) and Saturn keeps only 25 % of its own band
  hues (`CHROMA_KEEP`); its equatorial zone, clipped at white, gets a soft shoulder (`KNEE`). Site,
  night, planet, tabs, orientation in localStorage; planet and night also in the URL (never the site).
  One time everywhere (verdict, facts, events, moment, chart axis): local time of the site's time zone
  (IANA zone kept with the site, the device's own until one is picked in the site form; a hint when it is
  far from the site's longitude; "Use my location" resets it to the device's), UT by the UT / Local switch.
  Audit round (2026-12-15): now line on the chart, Best jumps to its moment, observable curve tinted by the
  planet; Copy link (`?t=YYYY-MM-DDTHH:MMZ`, UT; share sheet on phones); Plan ahead dialog (45 coming nights
  of the planet with events and shadow transits, or every planet on the night; rows open that night/planet);
  Moon row in the Moment panel (low-precision formulae of the Astronomical Almanac, within 0.3 deg of Skyfield;
  amber when > 50 % lit, up and < 15 deg away); capture limit = Dawes(116/aperture mm) / (pi D CMrate), aperture in
  Settings (default 200 mm); events open to Add to calendar (.ics in UT, 30-min reminder); seeing link to
  meteoblue's seeing page with the rounded site; event times marked +- 1 min; GRS value dated, amber after
  3 months; Venus caveat under the disc (cloud tops 3.5-5 days). Speed: lighter disc pass (440 px) while the
  moment moves, sharp 150 ms after; stars.js loaded after the first picture; Geist subset to Latin
  (84 -> 39 kB); `.htaccess` caches packs/maps/fonts 30 days (manifest, page and sw.js no-cache) and
  compresses JSON/JS/CSS (.bin packs compress only 3 %: left alone); `sw.js` keeps the page and every night
  already opened offline (code network-first, data cache-first with a background refresh). Settings in two
  groups (View, On the disc); the disc canvas carries a spoken description (moons, transits, shadows).
  Browser tests also cover Saturn/Uranus magnitudes and the Moon (`scripts/web_magnitudes_fixture.py`).
  Star background (owner, as on the AlachAstroSoft page): web/js/stars.js (copy of alach.pl running/stars.js,
  5,000 brightest stars, Yale BSC via d3-celestial, BSD-3), azimuthal equidistant around the planet's RA/Dec at
  the moment, at the planet's true scale (disc radius = its angular radius; owner, 2026-12-15), turned by -P in
  Axis up; zoom out to 90 deg across the window, where the planet is a named dot among the stars (moons on it and
  their names left out). No parallax: the field glides to the new place when the moment changes (fades in after
  more than two screens, jumps with reduced motion); faint names of ~70 bright stars
  and the Pleiades, pinned to the nearest catalogue star.
  Moons (2026-12-14): Mars (Phobos, Deimos; core kernel mar099, Horizons test within 0.1"), Jupiter, Saturn,
  Uranus (5), Neptune (Triton) on the disc and in the Moons chart; events only for Jupiter and Saturn.
  Mars feature names (20 albedo features / landforms, IAU Gazetteer centres, approximate) with Names on.
  Disc zoom 5-180 % (5 % shows Callisto at greatest elongation between the panels; belt labels hidden below 70 px radius) (- / + buttons, - + 0 keys, pinch), remembered; default about a third of the
  space between the panels.
  Geist from the repository (OFL), no third-party requests. Footer: one small line (data years,
  build date, "How it works" and "Planet map" dialogs with the credits).
- **Resolution**: OPAL's Uranus and Neptune maps are 721 x 361 (2 px/deg), all Hubble gets from a
  3.7″ / 2.3″ disc; the page cannot show more than that. Jupiter and Saturn are 10 px/deg.
- **Map textures** (`texture_levels`): the reference maps' own colours (no grey-world balance: it
  lifted Mars' white point to the blue polar cap and turned Neptune grey), white at the 99.5th
  percentile of the seen brightness; nearly flat maps (Uranus, Neptune) stretched to 0.45..0.85;
  unimaged caps (Neptune north of +40, Uranus south of the equator) take the colour of the band beside
  them, the last 3 deg of streaky rows dropped and the data faded in over 10 deg (no cut on the disc); Uranus (one filter) and Neptune (OPAL's green)
  get their usual mean colour, noted in the credit.
- **Build**: `uv run derot web build [--years 2020-2032] [--planets ...]` (default this year ±6) -> `out/web/` (page, fonts,
  data/, maps/ from the reference maps installed in Application Support). Preview:
  `python3 -m http.server -d out/web`.
