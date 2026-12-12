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
