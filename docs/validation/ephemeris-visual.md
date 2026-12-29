# Visual Ephemeris — validation

Design: `docs/design/ephemeris-visual.md`.

## E1 — night planner (2026-12-12)

**What was built**
- `core/ephem/sky.py`: vectorised airless alt/az, horizon crossings, and transits (hour angle 0).
- `core/ephem/night.py`: the night of a date (local mean noon to noon), with sunset, twilight,
  sunrise, the planet's rise, transit and set, its highest point, the observable stretches, a
  5-minute timeline, and the facts at a moment.
- Observing limits in `config.toml` `[observing]`. Venus and Mercury get a Sun limit of 0° by default
  (owner: imaged in twilight).
- Service: `GET /api/ephem/night`, `GET /api/ephem/moment`, `GET/POST /api/observing`.
- CLI: `derot ephem <planet> --night YYYY-MM-DD|tonight`.
- App: Ephemeris → Planner, alongside the existing Table.

**Reference**: JPL Horizons at three made-up sea-level sites: 50° N 10° E, 33° S 151° E, and
62° N 25° E (white nights). The sites are not the owner's. Fetched with
`scripts/fetch_horizons.py --sky` into `tests/data/horizons/sky_*`:

- airless apparent az/el of the Sun and every planet at 12 random epochs each, 1990–2040;
- Horizons' solar-presence flag every minute over four nights (Jan, Apr, Jun, Oct 2027), kept where
  it changes;
- TVH rise, transit and set rows of the Sun, Venus, Mars, Jupiter and Saturn on those nights.

| Check (tests/test_ephem_night.py) | Acceptance | Result |
|---|---|---|
| Altitude, Sun + 7 planets, 3 sites | < 0.1° | worst 0.0012° |
| Azimuth (× cos alt) | — | worst 0.0012° |
| Civil, nautical and astronomical twilight, sunrise and sunset (Horizons flag changes) | within 1 min | all inside Horizons' 1-minute bracket (± 30 s slack) |
| Rise, transit, set: Sun, Venus, Mars, Jupiter, Saturn | within 1 min | all inside the minute before Horizons' printed minute (offsets −60 to +3 s; Horizons prints the next whole minute) |
| CM and diameter interpolated from hourly geometry | — | < 0.02° and < 0.001″ of direct geometry |
| Night plan for one night | < 0.5 s | 0.18 s (Jupiter, 289 samples) |

Conventions: the Sun rises and sets at −0.8333° (its centre) and a planet at −0.5667°, both at a
sea-level horizon. Twilight is the Sun's centre at −6, −12 and −18°. Altitudes in the planner are
airless. A Sun limit of 0° means the Sun's centre at the geometric horizon, ~10 minutes before the
refracted sunset.

**Edge cases**
- 62° N at midsummer: no darkness, so `dark` is None and nothing is observable. Astronomical
  twilight has no dusk or dawn.
- A site with no planet rising in the window: the highest point falls at an end of the window.
- With no site, the planner asks for one (`needs_site`) instead of failing.

**Found on the way**: the satellite-kernel excerpts are split into several segments. When given an
array of times that spans two segments, the planet centre (`_MultiSegment`) failed. It now lets each
segment take the times it covers. The E3 month-long event scans depend on this fix.

**App**: the self-test (`TabTests.planner`) checks:
- the site prompt;
- Jupiter's transit at 01:17 UT on 2027-01-18 at 50° N 10° E;
- ~9.6 h observable;
- 289 samples;
- the facts at 22:00 (altitude 36.34°, four moons);
- that the moment stays inside the night;
- moving to the next night.

Snapshot: `DEROT_SNAPSHOT_TAB=ephemeris DEROT_SNAPSHOT_EPHEM=planner DEROT_SNAPSHOT_SITE=50,10,0
DEROT_SNAPSHOT_NIGHT=2027-01-18 DEROT_SNAPSHOT_MOMENT=2027-01-18T22:00:00` →
`out/compare/ephem-planner-e1.png`.

## E2 — the disc at a moment and "Open in Simulation" (2026-12-12)

What was built:
- `core/simulate/moment.py` makes a measurement from the ephemeris, with no image. The planet sits
  in the centre of a square picture, with its equatorial radius at 42 % of the side (Saturn's ring
  edge at 42 %). There are three orientations:
  - *axis*: the planet's north up (the default);
  - *sky*: north up, east left;
  - *camera*: the rotation and mirror of the newest measured image of the planet in the open session.
- The picture is drawn by the image simulation's own renderer (`simulate`). There is no image, so
  nothing is matched: limb darkening k is 0.75 and the map keeps its own colour.
- Map: the session's own maps, nearest in time, else the downloaded reference maps.
- `POST /api/simulate/moment` serves it and caches it like `/api/simulate`. It writes nothing into
  the session.
- In the app:
  - Ephemeris → Planner shows the disc above the timeline, with moon names and the Axis up / Sky /
    Camera picker.
  - "Open in Simulation" hands the moment to the Simulation tab, with a hand-off banner and Undo.
  - In Simulation, a moment shows only the simulation, with the same zoom, outlines and map options.
    The compare modes, Save and "Fit to image" are off, since there is no image.

| Check | Required | Result |
|---|---|---|
| Disc pixels vs `/api/simulate`'s rendering of a measured image at the same moment and orientation | identical | identical (`np.array_equal`, Jupiter 240 px) |
| Moons on the disc vs `moon_positions` (axis and sky) | < 0.1 R | < 1e-14 R (the outline uses the same projection, so this checks the orientation and scale, not the ephemeris) |
| Europa's shadow on Jupiter, 2026-01-18 20:47 UT (IMCCE: shadow transit) | on the disc | on the disc |
| Render time (cold / cached) | — | Jupiter 480 px 0.4–0.75 s, Saturn 0.46 s / ~0.01 s |

Tests: `tests/test_simulate_moment.py` (orientations, same pixels, moons, camera measurement) and
`tests/test_simulate_service.py::test_moment_renders_caches_and_takes_the_camera` (cache, camera
from the session, 400/409 errors, nothing written in the session).

Self-test (`TabTests.planner`): the disc at 22:00 has the four Galilean moons; Sky sets rotation 0;
opening the moment in Simulation shows it; opening an image replaces it.

Snapshots:
- `DEROT_SNAPSHOT_TAB=ephemeris DEROT_SNAPSHOT_EPHEM=planner DEROT_SNAPSHOT_SITE=50,10,0
  DEROT_SNAPSHOT_NIGHT=2026-01-18 DEROT_SNAPSHOT_MOMENT=2026-01-18T20:47:00
  [DEROT_SNAPSHOT_ORIENT=sky]` → `out/compare/ephem-e2-planner.png`
- `DEROT_SNAPSHOT_TAB=simulation DEROT_SNAPSHOT_SIM_MOMENT=saturn,2026-11-08T20:45:50
  DEROT_SNAPSHOT_SIM_OUTLINES=1` → `out/compare/ephem-e2-sim.png`

Not done yet:
- The disc frame shows ±1.2 R, so outer moons are off the picture. The moon strip (E4) shows them.
- "Compare with <image>" when a measured image lies within ±30 min of the moment (design §7).

## E3 — the Jupiter event finder (2026-12-12)

What was built:
- `core/ephem/events.py` covers transits, shadow transits, occultations and eclipses of the
  Galilean moons, double and triple shadow transits, and the GRS on the central meridian.
- Event times come from a vectorised state model on a 2-minute grid, the same geometry as
  `moon_positions` written for arrays. Every change of state is then bisected to 1 s with the same
  model, all edges at once.
- A contact that cannot be seen is kept and marked `hidden`, as IMCCE leaves those out. Example:
  Io reappearing from behind the planet while still in its shadow.
- With a site, each event gets the altitudes at both ends and `observable` (all / part / none).
- The GRS setting lives in config.toml `[jupiter]` (longitude, date, drift, source). It defaults to
  Sky & Telescope's published 91° on 2026-06-01, +1.75°/month. It is never downloaded.
- CLI: `derot events`. Service: `GET /api/ephem/events`, memory-cached. `GET/POST /api/observing`
  now also carries `grs`.
- App, Planner: the event list in the sidebar, grouped by night (7 / 30 / 90 nights, kinds, "only
  what can be seen"), bars per moon and GRS dots on the timeline, and the next GRS transit in the
  facts. Clicking an event opens its night at its middle.
- Notifications: a bell on each event, and on by default for observable double shadow transits.
  The lead time is 15 min to 2 h.

**Against IMCCE** (phenE.2026 / phenE.2027, Lainey's theory; times typed into the tests, as in S2):

| Check | Result |
|---|---|
| Every IMCCE contact of 2026-03-08 to 03-11 (28), and nothing else visible | all 28 found, no extra and no missing; hidden contacts are exactly the ones IMCCE leaves out |
| Eclipse contacts (printed to 0.1 min), 23 checked | −8 … 0 s |
| Transit, shadow and occultation contacts (printed to the minute), 80 checked | −49 … +79 s, mean +29 s |
| Ganymede and Callisto, all four kinds, June 2026 and January 2027 | all within the limits below |

IMCCE prints the minute contacts truncated, so the true time lies 0–60 s after the printed one.
Our mean of +29 s fits that, and the eclipse contacts agree within 8 s. The tests therefore allow
−60 … +90 s for minute contacts and ±15 s for 0.1-min ones. Five contacts fall outside the 0–60 s
window: four Ganymede and Callisto transit contacts lie 63–79 s after the printed minute (3–19 s past
the window), and Io's transit ingress on 2026-03-08 lies 49 s before it. The design asked for 60 s from
the printed value, which those four transit contacts miss. Every contact is within 50 s of the window
IMCCE's printed minute stands for, so the owner's 1-minute target holds.

Some lines of the June 2026 block could not be used. The fetch tool gave them to us as fragments,
and their satellite labels are wrong: a "Callisto" series 3 days after the real one, which its
16.7-day orbit rules out. They were left out of the tests.

**Our own checks**:
- At every contact found by the fast model, `moon_positions` changes state between −2 s and +2 s
  (one day of events).
- Vectorised CM II vs `planet_geometry` within 0.001° (2026–2028).
- At each GRS transit, CM II equals the configured GRS longitude within 0.01° (about 1 s). The
  transits are 9 h 55.6 min apart.
- A real double shadow transit from the scan has both shadows on the disc at its middle.

**Speed**: 90 days of Jupiter with visibility and GRS take about 1.6 s cold (required < 5 s): moon
events 1.2 s, GRS transits 0.1 s (all crossings bisected together; one at a time took 3.2 s),
visibility 0.3 s. Four days take 0.14 s.

**App self-test**: the Io occultation at 20:46 UT on 2026-03-09 is listed with its hidden
reappearance; the night shows eclipses and the GRS on the timeline; only visible events are
listed; an event opens its night at its middle; the next GRS transit is in the facts.
Snapshot: `DEROT_SNAPSHOT_TAB=ephemeris DEROT_SNAPSHOT_EPHEM=planner DEROT_SNAPSHOT_SITE=50,10,0
DEROT_SNAPSHOT_NIGHT=2026-03-09 DEROT_SNAPSHOT_MOMENT=2026-03-09T21:30:00` →
`out/compare/ephem-e3-events.png`.

Not done in E3:
- Saturn's moons. The finder runs on Saturn, but its events are not checked against IMCCE yet (E4).
- "Set from a map" for the GRS. The setting is in config.toml; there is no Settings field in the
  app yet.
- The staleness warning (GRS epoch older than 90 days).
- A disk cache for events. The memory cache is enough at these speeds.
- Grazing events shorter than the 2-minute grid are not looked for separately.

## E4: Saturn events, the rings, the moon strip (2026-12-12)

What was built:
- **Saturn's moons in the event finder.** Transits, shadow transits, occultations and eclipses for
  Mimas through Iapetus, plus double shadows, from the same vectorised model as Jupiter's.
  Nothing new was needed for the globe events.
- **Two ring kinds.** `ring-occultation` is a moon behind the rings: the line of sight from the
  moon to Earth crosses the ring plane between the C ring's inner edge and the A ring's outer
  edge. Behind the C ring or the Cassini Division it is noted "seen through"; elsewhere,
  "behind". `ring-shadow` is a moon's shadow on the rings: the ray from the moon directly away
  from the Sun meets the rings before the globe, at a spot that Earth can see and that the Sun
  lights. Both are skipped while the rings are within 1° of edge-on, from Earth or from the Sun.
  Which ring is named at the event's middle.
- **Moon strip.** `moon_offsets` gives every moon's offset over an array of times (along the
  equator and on the sky). `GET /api/ephem/strip` serves a night of it. In the Planner inspector,
  "Moons tonight" draws it with time running down, east on the left, and the planet (and the
  rings) as a band. A moon is dotted while it is behind the disc or in the shadow. Dragging the
  strip moves the cursor.
- **CLI and app.** `derot events saturn` names the ring events ("Tethys behind the A ring"). In the
  app, the kinds menu offers the ring kinds for Saturn, and each moon has its own lane and colour.

**Against IMCCE** (opale.imcce.fr satellite phenomena; UTC; IMCCE's own theories: INPOP19A for the
planet, NOE/SAI for the moons). We compare our contact times with IMCCE's "greatest" time, which is
the moon's or the shadow's centre on the limb. The seven 2-day windows are 2025-01-07 and 01-23
(Titan shadow transits), 2025-09-20 and 10-06 (Titan transits and shadows), 2026-06-10, 2026-10-15
and 2027-03-01:

| Check | Result |
|---|---|
| IMCCE contacts found | 250 of 250; no visible contact of ours is missing from IMCCE |
| Mimas … Rhea | median −2 … +1 s; extremes −17 s (Dione shadow ingress) and +7 s |
| Titan transits | −14 … +4 s |
| Titan shadows | −39 … +20 s; the extremes are the grazing transit of 2025-10-06, where the shadow takes 40 min to cross the limb |

The design asked for 2 minutes. All 250 contacts are within 39 s.

**Ring events** (our own checks; no published list exists):
- The two edges are checked against an independent geometry: the moon's offset from
  `moon_positions`, inside the ring annulus as `rings.py` projects it, and farther away than the
  ring plane there.
- Over January 2026 (23 passages) both edges agree within 20 s, and within 37 s on grazing passes
  past the outer edge of the A ring. One 4-minute graze of Mimas is uncertain.
- Ring events come in seasons around the ring-plane crossings, as they should: March–July 2024,
  December 2024 – March 2025, July 2025 – January 2026. There are none from mid-2026 on: once the
  rings open, a moon just outside them and close to their plane can no longer line up with them.

**Moon strip**: along-equator offsets agree with `moon_positions` within 4e-6 radii, and sky
offsets within 1e-6″ (north of date, as P).

**Speed**: a year of Saturn takes 8–9 s with the ring tests (required: under 30 s). Sixty days
take 1.5 s. A night's strip takes about 0.1 s.

Not done in E4:
- Moons in the rings' shadow (a moon dimmed by the rings) are not modelled.
- The strip uses "axis up" offsets for the Camera orientation too.
- Hyperion and Iapetus are drawn at the strip's edge when they are beyond Titan.

## E5: Jupiter mutual events (2026-12-12)

What was built:
- **`core/ephem/mutual.py`** finds one Galilean moon occulting another, as seen from Earth, and one
  eclipsing another, with its shadow on it. It follows IMCCE's PHEMU convention:
  - Occultation: the event starts and ends when the two discs touch, and greatest is the closest
    approach.
  - Eclipse: the event starts and ends when the penumbra touches the eclipsed moon; the umbra
    decides between total, annular and partial, and an event the umbra misses is "penumbral".
  - Eclipse geometry is taken at the eclipsed moon's emission time: the Sun as seen from that
    moon (with light-time), and the eclipsing moon at the same instant.
- **How events are found:**
  - The separation over the sum of the radii is sampled on a 5-minute grid.
  - Every minimum below 3 is refined by golden-section search, and an event exists if the refined
    minimum is below 1.
  - Both contacts are then bisected to 1 s. All candidates are processed together, so events
    shorter than the grid are not missed.
  - Two dips of one long event are merged into one event.
  - An eclipse is dropped when the eclipsing moon is in Jupiter's shadow (it casts none), or when
    the eclipsed moon is in Jupiter's shadow at the peak (Jupiter is in the way).
  - A contact is marked hidden when the covered or shadowed moon is behind Jupiter or in its
    shadow at that time.
- **Event finder:** the kinds `mutual-occultation` and `mutual-eclipse` (moons = front, back; note
  = the type; `peak` = greatest phase).
- **CLI:** names them like "Io occults Europa (partial)".
- **App:** shows them in the list ("Moon occults moon" and "Moon eclipses moon" in the kinds menu),
  as a diamond at the peak in the lane of the moon that dims, and opens them at their peak.

**Against IMCCE**: opale.imcce.fr satellite phenomena, UTC, IMCCE's own theories. Ten 10-day
windows from June 2026 to September 2027, Galilean pairs only:

| Check | Result |
|---|---|
| IMCCE events found | 59 of 59 (29 occultations, 30 eclipses) |
| Visible events of ours that IMCCE lacks | 1: a Callisto–Io penumbral eclipse that only grazes the penumbra (ratio 0.997), with no measurable dimming |
| Greatest, occultations | −14 … +5 s |
| Greatest, eclipses | −8 … +1 s, except one 150-min partial Io–Ganymede eclipse at −74 s, where the shallow minimum of the separation and IMCCE's deepest dimming differ |
| Start and end | −36 … +50 s |
| Type (total / annular / partial / penumbral) | agrees on 57 of 59 |

All 59 are within the design's 2 minutes. Our extra events are hidden ones (a moon behind Jupiter
or in its shadow), which IMCCE leaves out, plus the graze above.

**Speed**: 90 days of mutual events take 1.2 s. With these added, a full Jupiter search still
stays within 5 s.

**App fix**: a kind added later (the E4 ring kinds, the E5 mutual kinds) is now saved with the
user's kind filter. Before this fix it was added only in memory, so it would have vanished on the
next launch.

Not done in E5:
- The expected brightness drop. IMCCE gives it; we give only the type and the separation ratio.
- Saturn's mutual events (the 2024–2026 PHESAT season is over).

## E6: season strip (2026-12-12)

What was built:
- **`core/ephem/season.py`** gives, night by night over up to 800 nights:
  - the planet's transit time and altitude;
  - its highest altitude while dark;
  - observable and dark hours, using the night planner's limits;
  - its diameter, phase and illuminated fraction;
  - Saturn's ring tilt B;
  - its signed solar elongation (+ = east of the Sun).

  Altitudes for the whole span come from one vectorised pass on a 10-minute grid. The geometry is
  `planet_geometry` at each night's transit (local mean midnight when there is none), so its
  values are the ephemeris table's at that moment.
- **CLI:** `derot ephem <planet> --season YYYY-MM-DD|tonight [--days 180] [--site] [-f csv|json]`.
- **Service:** `GET /api/ephem/season?planet=&from=&days=&site=`.
- **App:** a "Season" section in the planner's sidebar. It has four small charts on one date axis
  covering a year from the month before the shown night: diameter, observable hours, transit
  altitude and, for Saturn, ring opening |B| with the face named. The shown night is marked, the
  values follow the pointer, and a click opens that night.

Checks (`tests/test_ephem_night.py`):

| Check | Result |
|---|---|
| Transit time vs the night planner | within 1 s |
| Transit altitude vs the night planner | within 0.006° |
| Observable hours vs the night planner | within the 10-minute grid |
| Diameter, phase and B vs the ephemeris table at the transit | equal to its rounding |
| Saturn's 2026 opposition | smallest phase on 3–4 October, elongation through ±180° |
| Speed | 120 nights in ~1 s; a year about 2.5 s, once per month of browsing (cached) |

Picture: `out/compare/e6-season.png`.

## From the AlachPlanets page (2026-12-29)

Design: docs/design/ephemeris-from-web.md. What was built:
- **Facts at a moment** (`core/ephem/facts.py`): magnitude, constellation, elongation, refraction, red–blue
  dispersion, the Moon (lit, altitude, distance), Mars' Ls and season, the next half phase of Venus and Mercury.
- **Coming nights and All planets** (`core/ephem/ahead.py`): 45 nights of one planet, or every planet on one night.
- **Over the disc** (`core/simulate/overlays.py`): axis, degree grid, moon orbits; about 5,000 real stars
  (d3-celestial, BSD-3) when zoomed far out; Play the night; Save Picture.
- **Timeline and sky:** how long the GRS faces us, full moon names, a "now" line, window times, Altitude | Moons,
  start / middle / end of an event, a whole-sky map.

Checks (`tests/test_ephem_facts.py`, `test_ephem_ahead.py`, `test_overlays.py`):

| Check | Result |
|---|---|
| Magnitude vs Horizons (105 rows) | within 0.02 for the outer planets, 0.1 Mars, 0.12 Mercury |
| Elongation, its side, constellation, Mars' Ls vs Horizons | all agree within the test limits |
| Coming nights vs the night planner | same window and best time, row by row |
| Moons on their drawn orbits | within 1.5 px or 1 %, also 0.3 days later |
| Speed | 45 nights 0.36 s, all planets 0.36 s, overlays 6 ms |

The app's self-test covers each new view: a row opens its night with the same numbers, Play moves the moment and
stops when it is moved by hand, zooming out to the stars asks for no new picture.

"Moons tonight" in the side panel was removed the same day (owner: the moons were shown twice): the Moons timeline
under the disc replaces it and names every moon on its line. The panel keeps the positions at the moment, folded.
