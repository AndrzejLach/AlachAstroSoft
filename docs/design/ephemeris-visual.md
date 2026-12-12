# Visual Ephemeris and event finder — design

Status: **proposal; the owner answered the open questions on 2026-12-12 (§9). Waiting for the OK to start E1.** Nothing here is built. The only
code so far is a throwaway spike in the scratchpad, used to check speed and accuracy (numbers below).

Mockup: `out/compare/ephemeris-visual-mockup.png` (git-ignored). Real data: Jupiter on 2026-01-18
from the site in Settings, rendered by the existing simulator (S1) with the Hubble OPAL 2025 map. The
event list is a 2-minute coarse scan, and the GRS longitude is a placeholder.

## 1. Why

The Ephemeris view (Explore → Ephemeris) is a table today: geometry rows and moon rows over a time
range, with CSV export. That answers "what is P at 21:14?". It does not answer the questions an
observer has when planning a night:

- When is the planet high enough, and is it dark by then?
- What will the disc look like, and which side faces me?
- Is anything happening tonight, or in the next few weeks, that is worth staying up for?
  (a shadow transit, a moon close to the limb, the GRS on the central meridian)

The view keeps the table and becomes a **night planner** built around one chosen moment, plus an
**event finder** that lists what is coming up.

## 2. What exists (checked 2026-12-12)

| Piece | Where | Notes for this design |
|---|---|---|
| Planet geometry (CM per system, P, De, Ds, diameters, phase, bright limb, RA/Dec) | `core/ephem/geometry.py` `planet_geometry` | Horizons-validated. **No altitude**: `PlanetGeometry` has no alt/az. |
| Moon positions, transit / occulted / eclipsed flags, shadow on the disc | `core/ephem/moons.py` `moon_positions` | Skyfield + DE440s + `jup365` / `sat441` / `ura111xl` / `nep097` excerpts for 1990–2040. Exact ray–spheroid tests (moon → Sun for eclipses, Sun → moon for shadows). Flags are **centre-based**: the moon's centre inside the limb. |
| Saturn rings B, B′, ring ellipses | `core/ephem/rings.py` | Rings are not tested for occulting moons or catching their shadows. |
| Longitude systems, GRS-style drifting system | `core/ephem/rotation.py` `feature_system()` | Exists but **nothing configures the GRS**: no setting holds its longitude or drift. |
| Alt/az, airmass, parallactic angle | `core/analysis/context.py` `alt_az`, `sky_context` | Scalar, geometric (no refraction). Fine for planning. |
| Site | `core/config.py` `default_site()`, service `GET/POST /api/site` | `$DEROT_SITE` overrides. |
| Table API | `service/ephem_api.py` `GET /api/ephem`, `/api/ephem/defaults` | Column lists plus rows, at most 5000 epochs, CSV. |
| Simulated disc (phase, limb darkening, map texture, rings, moons, shadows, outlines) | `core/simulate/renderer.py` `render(meas, opts, texture, rings)` | Needs only a `Measurement`. A synthetic one built from planet + time (as `tests/test_simulate.py::meas` does) renders with no image. |
| Simulation API and tab | `service/simulate_api.py` `POST /api/simulate`, `Simulation/SimulationStore.swift` | **Image-driven only**: every request names an `image`, and the tab opens files. There is no "planet at a moment" mode yet. |
| Reference maps | `core/simulate/refmaps.py`, Application Support `ReferenceMaps/` | OPAL Jupiter and Saturn present on the owner's Mac. |
| IMCCE check | `tests/test_simulate.py::test_shadow_transit_times_match_imcce` | 4 Galilean shadow events (phenE.2026) within 60 s, by bisecting `moon_positions`. |

## 3. Visual Ephemeris

### 3.1 What to show, and why

All four candidates help, but not equally. The ranking is by how often each one changes a decision
at the telescope:

1. **Night timeline** (altitude curve over the night, twilight bands, an altitude limit line,
   event bars, a cursor). This is *the* planning question: when to image. The cursor sets the
   moment shown everywhere else. **Build first.**
2. **Disc at the moment** (rendered by the existing simulator: phase, P, moons and their
   shadows, rings, an optional reference or own map in the planet's longitude system). It shows
   what you will actually see and which features face you. It also lets you check an event
   visually. Because the renderer exists, it is cheap to build. **Build first.**
3. **Facts panel** (alt/az, CM in every system, diameters, P / De / Ds, phase, ring B, GRS on the
   CM tonight). These are the table's numbers for the cursor moment, readable at a glance. **Build first.**
4. **Moon strip** in the style of the Jupiter-moon diagram: time runs down, east–west offset
   runs across, and the planet is a band. It shows the whole night's moon traffic in one look, so
   it is better than a single disc for "when is Io close to the limb". It is cheap, because one
   vectorised call gives every offset. **Second.** Jupiter and Saturn only. Uranus and Neptune
   moons are too faint to plan around, so they are opt-in.
5. **Charts of CM and diameter over the night.** CM is a straight ramp and the diameter barely
   changes in a night, so they add little. Instead, the CM shows as tick labels under the
   timeline, and the diameter shows over **months** in an optional "season" strip: diameter,
   altitude at transit and B against date. That strip helps choose which weeks to image.
   **Later, optional.**

The geometry and moon tables stay as a third view ("Table") with CSV export unchanged.

### 3.2 Layout (see the mockup)

```
┌ Explore: Maps | Simulation | [Ephemeris] ─────────────────────────────────────────────┐
│ Sidebar: Events          │ Stage                               │ Inspector             │
│ [Jupiter][30 nights]     │  ┌───────────────────────────┐      │ Jupiter · 18 Jan 20:47│
│ [Sun<−12°][alt>20°]      │  │  rendered disc, N up E ←  │      │ alt/az  53.8° / 144°  │
│ ○ Shadow ○ Transit ...   │  │  moons + shadows, labels  │      │ CM I/II/III ...       │
│ Night of Sun 18 Jan      │  │      [Open in Simulation] │      │ P / De / Ds ...       │
│ ● Europa shadow transit  │  └───────────────────────────┘      │ GRS on CM 04:26 (16°) │
│   20:45–23:35 UT 54°→58° │  Night of 18 Jan · Sun < −12°       │ ── Moons tonight ──   │
│              [Simulate]  │  ░▒▓ twilight │ altitude curve │ ▓▒░ │  Ga Eu Ca Io          │
│ ...                      │  ═══ event bars   │ cursor          │  (time-down strip)    │
│                          │  14 16 18 20 22 00 02 04 06 08 UT   │                       │
└──────────────────────────┴─────────────────────────────────────┴───────────────────────┘
 toolbar: planet · date (night of) · [Now] · ◀ ▶ (step) · orientation: Sky | Camera | Axis up · [Planner | Table]
```

- **Moment**: drag the timeline cursor, use ◀ ▶ (1 / 5 / 15 min, ⌥ for an hour), or press "Now". A
  selected event moves the cursor to its mid-time.
- **Orientation** of the disc and strip:
  - *Sky*: north up, east left, as seen with no optics.
  - *Camera*: the active equipment setup's orientation, or the last measured night's rotation and
    mirror, so the disc looks like the capture screen.
  - *Axis up* (**default**, owner): the planet's north up, as maps show it.
- **Texture**: the newest own map of the planet if one exists, else a reference map, else plain
  bands. The longitude system follows the planet default (Jupiter II). A map from another date is
  shifted by the configured drift, as Simulation does.
- Units: UT first, with local time beside it in the event list and as a second label row in the timeline (owner).
- The view follows the colour rules of 2026-12-12. Accent only for "Open in Simulation" (the one
  primary action), the selected event and the cursor. Graphite controls. Amber `Theme.run` for the
  altitude-limit line. Event bars use per-moon tints from the photo-overlay palette.

## 4. Event finder ("catcher")

### 4.1 Events

| Planet | Events | Notes |
|---|---|---|
| Jupiter | transit (TR), shadow transit (SH), occultation (OC), eclipse (EC) for Io, Europa, Ganymede, Callisto | IMCCE's phenomena classes. Shadow transit and eclipse are the same geometry seen from the Sun. |
| Jupiter | **GRS on the CM** (System II, configurable longitude + drift) | Times when CM II = GRS L2. One per ~9 h 56 min. |
| Jupiter | double / triple shadow transits | Derived: overlaps of SH intervals. Highlighted because they are rare and popular. |
| Saturn | TR / SH / OC / EC for Mimas … Iapetus (Titan the headline) | Only when the geometry allows. In 2026 the scan finds Mimas, Enceladus, Tethys, Dione and Rhea, and no Titan events (B ≈ −4° … −9°). In 2027 only Mimas, Enceladus and Tethys remain. The finder simply reports what the geometry gives, so "when ring tilt allows" needs no special rule. |
| Saturn | moon **occulted by / shadow on the rings** | Not modelled today (globe only). Proposed for a later phase (§7, E4). |
| Jupiter | **mutual events** (moon occults / eclipses moon) | Jupiter's equinox season runs from 2026 to 2027, so these will happen. Separate phase (E5), optional. |
| Uranus, Neptune, Mars | none at first | Their moons don't transit visibly in amateur images. |

Each event carries:

- start and end (ingress, egress), with the moment of the moon's (or shadow's) centre on the limb
  as the primary time, the convention IMCCE uses;
- for shadows, the **umbra** (the dark core; owner) is the shadow: its centre on the limb gives the times, and the
  penumbra is not reported;
- the planet's altitude and the Sun's altitude at start and end, and whether each end is
  observable;
- the CM (default system) at mid-event, and the moon's and shadow's latitude on the disc;
- a stable id `(planet, moon, kind, start rounded to the minute)`, for the "Simulate" link and caching.

### 4.2 Visibility filter

An event is listed when **any part** of it falls inside the observable window: the Sun below the
twilight limit and the planet above the altitude limit, both at the site. Ends outside the window
show in parentheses (as in the mockup), and the list can be set to show only fully observable
events. Limits are user settings, with defaults Sun < −12° (nautical) and planet > 20°, except **Venus and
Mercury, which are listed in twilight** (owner): their default Sun limit is 0° (Sun below the horizon), and the planet only has
to be above the altitude limit. They are
stored in the app's settings beside the site. With no site set, the finder lists geocentric events
and says that visibility needs a site, with a link to Settings → Site.

### 4.3 Computing events fast and right

**Speed spike** (scratchpad, M-series Mac, 2026-12-12):

| Method | Cost |
|---|---|
| `moon_positions` per epoch, as today | Jupiter 5.1 ms, Saturn 9.1 ms. 90 days at 5 min = **132 s / 237 s**: too slow. |
| Vectorised coarse scan (one Skyfield call per moon over an array of times; ray–spheroid tests in NumPy), 2-min grid | Jupiter 90 days (64 800 epochs × 4 moons): **0.30 s**. Saturn 365 days (262 800 × 8): **1.3 s**. |
| Sun / planet altitude, vectorised `altaz()` | 2-min grid over a year: 5–6 s. A 10-min grid with interpolation over 90 days: ~0.3 s. Twilight and altitude are smooth. |
| Exact refinement of one edge (bisecting `moon_positions` to 1 s) | 49 ms (Jupiter), 81 ms (Saturn). |

So the plan is:

1. **Coarse scan** on a 2-minute grid, vectorised. This finds every state change of
   in-transit / occulted / shadow-on-disc / eclipsed per moon. A 2-minute grid cannot miss an event:
   the shortest ones (grazing Callisto, Mimas near the limb) last tens of minutes, and Mimas's
   shortest are still over an hour. Grazing events that are shorter than the grid are found by a
   second test on the minimum perpendicular distance (a local minimum below 1.05 R gets a fine look).
2. **Visibility filter** on the coarse events: Sun and altitude on a 10-minute grid, interpolated.
3. **Exact refinement** only of the events that survive, by bisection on the exact
   `moon_positions` flags (the same functions the IMCCE test checks), to 1 s. A month of Jupiter
   events visible from the site is about 30–50 edges, which is about 2 s. It runs as a service job
   with progress and is cached.

Totals: 30 nights of Jupiter ≈ 3 s on the first run. A Saturn season (6 months) is under 30 s,
and instant from the cache after that.

**Accuracy spike** on 2026-03-09, coarse scan + exact refinement, centre-on-limb (TT):

| Event | IMCCE phenE.2026 | Ours | Δ |
|---|---|---|---|
| Io shadow ingress | 00:36 | 00:36:09 | +9 s |
| Io shadow egress | 02:52 | 02:52:18 | +18 s |
| Europa shadow ingress | 14:44 | 14:44:54 | +54 s |
| Europa shadow egress | 17:34 | 17:34:54 | +54 s |

These match the existing IMCCE test (S2), so the coarse → exact chain finds the same instants. The
spike also showed that the coarse model is off by up to ~2 min when it leaves out the Sun's light-time
and aberration. The refinement bracket must therefore be ±1 grid step around the coarse edge, not
just the step itself. Topocentric parallax shifts the planet and its moons almost equally (< 0.01″
differentially), so event times are geocentric. Only the altitudes depend on the site.

**Required accuracy**: ingress and egress within **60 s** of IMCCE (the same limit as S2). Europa's
steady +54 s is the gap between JPL's jup365 and Lainey's theory, not geometry. It sits close to
the limit. The owner accepts 1 minute (§9).

### 4.4 Reference data for the tests

- **IMCCE** Galilean phenomena (`ftp.imcce.fr/pub/ephem/satel/phenjupiter`, `phenE.<year>`, Lainey
  theory), published, centre-on-limb, TT, to the minute. Used as **reference only**: the tests keep
  a handful of instants typed in by hand, as `test_simulate.py` does. No file is committed or copied
  wholesale.
- **IMCCE Saturn phenomena** (their Saturn phenomena pages and the PHESAT campaigns) for Saturn,
  same rule.
- **JPL Horizons** for altitudes, rise and set, and twilight at a site (already the reference for
  everything in Phase 1). New fixture via `scripts/fetch_horizons.py`: Jupiter and the Sun, alt/az
  from a fixed test site (not the owner's).
- **Sky & Telescope's Jupiter moon tool / GRS transit times**: used only by hand, to sanity-check
  that the display looks right. Never in tests, never copied.
- **GRS**: the test checks our own arithmetic (CM II = configured longitude at the listed time, within
  1 min). It does not test the GRS's real longitude, which is the user's setting.

## 5. Modules and data types

```
core/ephem/
  sky.py        NEW  vectorised alt/az for planet and Sun over a time array; night windows
                     (sunset/sunrise, civil/nautical/astro twilight) via skyfield.almanac;
                     transit time and max altitude. Scalar alt_az moves here from analysis/context.py
                     (re-exported there).
  events.py     NEW  coarse vectorised scan + exact refinement; Event, EventKind; GRS transits;
                     double-shadow detection.
  night.py      NEW  NightPlan: timeline samples (time, alt, sun alt, CM per system) + events for
                     one night; season strip (diameter, transit altitude, B by date).
  moons.py           + moon_offsets(planet, times[]) vectorised (for the strip and the coarse scan),
                     sharing the ray–spheroid code with the exact path.
  rotation.py        + grs_system(config) built on feature_system().
core/config.py       + [jupiter] grs_lon_ii, grs_drift_deg_per_day, grs_epoch (UTC date);
                     + [observing] sun_limit_deg = -12, min_altitude_deg = 20.
```

```python
class EventKind(StrEnum):
    TRANSIT = "transit"; SHADOW = "shadow"; OCCULTATION = "occultation"; ECLIPSE = "eclipse"
    GRS = "grs"; DOUBLE_SHADOW = "double-shadow"

@dataclass(frozen=True)
class EventEnd:
    time: Time            # centre on the limb (UTC)
    planet_alt_deg: float | None
    sun_alt_deg: float | None
    observable: bool

@dataclass(frozen=True)
class Event:
    id: str               # "jupiter:Europa:shadow:2026-01-18T20:45"
    planet: Planet
    kind: EventKind
    moon: str | None      # None for GRS
    start: EventEnd       # for GRS, start == end == the CM crossing
    end: EventEnd
    mid_cm_deg: dict[str, float]
    observable: str       # "all" | "part" | "none"

@dataclass(frozen=True)
class NightWindow:
    sunset: Time; dark_start: Time; dark_end: Time; sunrise: Time
    planet_rise: Time | None; planet_transit: Time | None; planet_set: Time | None
    max_alt_deg: float
```

## 6. Service endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/ephem/night?planet=&date=&site=&step=5m` | NightWindow + timeline samples (alt, sun alt, CM per system, diameter) + that night's events (refined). < 0.5 s. |
| `GET /api/ephem/moment?planet=&time=&site=` | Facts for one moment: geometry row + alt/az + moon rows + GRS. Cheap, called while dragging (debounced). |
| `GET /api/ephem/strip?planet=&date=&site=` | Moon offsets over the night, every 5 min, in planet radii and arcsec. |
| `POST /api/simulate/moment` `{planet, time, size, orientation, texture, rings, moons, outlines}` | Disc PNG from the simulator with a synthetic measurement (no image). Shared by the Ephemeris stage and the Simulation tab's new "Moment" source. Cached like `/api/simulate`. |
| job `events` `{planet, from, nights, site, kinds, sun_limit, min_alt, contacts}` | The finder: coarse scan → filter → refine with progress. Result cached in Application Support/AlachAstroSoft/cache/events, keyed by planet, month, site, limits and kernel files. |
| `GET /api/ephem/events?planet=&from=&nights=` | Cached result if fresh, else `{job: id}`. |
| `GET/POST /api/observing` | Sun limit, altitude limit, GRS longitude, drift and epoch (Settings). |
| unchanged | `GET /api/ephem` table + CSV, `/api/ephem/defaults`, `/api/site`. |

CLI parity (CLAUDE.md: every operation in the UI and the CLI):
`derot events jupiter --from 2027-01-01 --nights 30 [--kinds shadow,transit] [--sun -12] [--alt 20] [-f csv|ics]`
and `derot ephem jupiter --night 2027-01-18` (night summary). No `.ics` export (owner chose notifications instead, see E3).

## 7. "Open in Simulation"

The Simulation tab is driven by an image today. It gains a second source, **Moment** (planet +
time, no image). The stage shows only the simulation, using the same inspector options (map,
offset, rings, outlines) and the same zoom. The Compare modes are disabled, with the reason given:
there is no image to compare. The Ephemeris "Simulate" button and "Open in Simulation" hand over
`(planet, time, orientation)` the same way the Develop steps hand over results (hand-off banner,
Undo). If a measured image of that planet lies within ±30 min of the moment in the open session,
the banner offers "Compare with <image>" instead.

## 8. Phases and acceptance criteria

Each phase gets a short design check with the owner before it starts (CLAUDE.md).

| # | Phase | Done when |
|---|---|---|
| E1 | `core/ephem/sky.py` + `night.py`, `/api/ephem/night`, `/moment`; Ephemeris **Planner** view: timeline + facts + cursor; table kept as "Table" | Sun and planet altitudes within 0.1° of Horizons at a test site (1990–2040 sample). Sunset, sunrise and twilight within 1 min of Horizons. Rise, transit and set within 1 min. Tab-switch budget (250 ms) still met. |
| E2 | `POST /api/simulate/moment`, disc on the stage, orientation modes; Simulation "Moment" source; "Open in Simulation" | Disc pixels identical to `/api/simulate`'s rendering of a synthetic measurement at the same moment. Moon positions on the disc within 0.1 R of `moon_positions`. Self-test opens a moment in Simulation. |
| E3 | `core/ephem/events.py` (Jupiter: TR/SH/OC/EC + double shadows + GRS), job `events`, cache, sidebar list, timeline bars, `derot events` | ≥ 12 IMCCE phenE events (2 years, all four moons, all four kinds) within 60 s. No IMCCE event in a test month missed, and none invented. GRS crossing times within 1 min of our own CM II. 90 days of Jupiter for a site in < 5 s cold, < 0.2 s cached. |
| E4 | Saturn: TR/SH/OC/EC for Mimas–Iapetus; moon strip for Jupiter + Saturn; moons hidden by or seen through the rings, and moon shadows on the rings (owner: yes) | IMCCE Saturn phenomena (a handful, incl. a Titan shadow transit from the last season, e.g. 2025) within 2 min (the Saturn theories are looser). A year of Saturn in < 30 s cold. |
| E5 | Jupiter mutual events 2026–27 (owner: yes) | Within 2 min of IMCCE PHEMU predictions for a sample. |
| E6 (optional) | Season strip (diameter, transit altitude, B by date) | Values match the table to its rounding. |

## 9. Owner's decisions (2026-12-12)

| # | Question | Decision |
|---|---|---|
| 1 | Twilight and altitude limits | Sun < −12°, planet > 20°, but **Venus and Mercury are listed in twilight** (Sun limit 0°). |
| 2 | Ingress/egress | Shadows: the **umbra (dark core)**. Times are the centre on the limb (IMCCE's convention). |
| 3 | Accuracy | **Within 1 minute** is enough. The list shows times to the minute. |
| 4 | GRS longitude | "Find a source". See §9.1. |
| 5 | Disc orientation | **Planet axis up** by default. Sky and Camera stay selectable. |
| 6 | Default events, notification | Shadow transits and GRS on by default. **Double shadow transits: yes, highlighted and notified.** |
| 7 | How far ahead | Not answered. Default 30 nights, adjustable up to the whole apparition. |
| 8 | Saturn rings hiding moons, moon shadows on the rings | **Yes**, in E4. |
| 9 | Jupiter mutual events | **Yes**, E5 (season 2026–27). |
| 10 | Calendar / notification | **Notification before an event**, no `.ics`. A macOS notification N minutes before the start of a selected event (default 30 min; per-event bell in the list and an "all double shadows" switch), scheduled by the app with `UNUserNotificationCenter`, so it fires even when the service is not running. |
| 11 | Local time | **Yes**, beside UT. |

Not asked explicitly: CLAUDE.md lists observation planning as out of scope. Answering these questions
is taken as the owner widening that scope to this per-planet night view and the event list. On approval,
the Decisions log in CLAUDE.md gets an entry.

### 9.1 GRS longitude: sources found (2026-12-12)

Every published GRS longitude comes from **JUPOS** amateur measurements. None of them can be
downloaded under stated terms, and none is current to the day:

| Source | What | Latest | Use |
|---|---|---|---|
| [Sky & Telescope GRS transit tool](https://skyandtelescope.org/observing/interactive-sky-watching-tools/transit-times-of-jupiters-great-red-spot/) | States its assumption: L2 = 91° on 2026-06-01, drift +1.75°/month (from JUPOS trends). | 2026-06 | Seed value for the default (a published number with its date, not copied content). |
| [Project Pluto `grs_lon.txt`](https://mail.projectpluto.com/grs_lon.txt) (Bill Gray, for Guide) | Text table of L2 by date, 1831–2025. JUPOS since 2010. | 2025-12-01 (unwrapped 439°, i.e. 79°). Notes about +16°/year in late 2025. | Cross-check only. No licence stated, so it is neither fetched nor bundled. |
| [IMCCE JGRS web service](https://ssp.imcce.fr/webservices/vo-tools/jgrs) | REST/SOAP; GRS transits and the GRS longitude from a JUPOS-based series. | Series ends 2025-01-01. | Not usable for current dates. |
| [BAA Jupiter Section reports](https://britastro.org/section_information_/jupiter-section-overview/baa-guide-to-jupiter) | Drift rates in System II per apparition. | Each apparition | Cross-check of the drift. |
| JUPOS itself | The primary measurements. | Live | Linked from Settings for the user to read. |
| **The owner's own maps** | System II maps of Jupiter nights (Phase 10). | Each night imaged | The best source: it is the GRS on the owner's own images. |

Both published values agree: S&T's 91° in June 2026 and Project Pluto's 79° in December 2025 plus
16°/year give ~87° in June 2026. At +1.75°/month, December 2026 gives **≈ 102°**. The mockup's 77° was a
placeholder and is too low. One degree of longitude is ~2 min of transit time, so a value a few
months old is still within the 1-minute target only if the drift is right. This is why the setting
carries a date.

**Proposal:**
- **Settings**: `[jupiter] grs_lon_ii`, `grs_drift_deg_per_month`, `grs_epoch`, `grs_source` (text).
- **Default seed**: S&T's published 91° at 2026-06-01, +1.75°/month, with the source named.
- **Set from a map**: in Maps, click the GRS on one of the owner's System II maps to store its
  longitude and the map's date. With two or more such points a month or more apart, the drift is
  fitted from them.
- **Staleness**: when the epoch is over 90 days old, the GRS events and the facts panel say so, with the
  value and its date, and offer "Set from a map".
- No automatic download, since no source states terms for reuse. Revisit if JUPOS publishes a feed.

## 10. Not in scope

Weather, seeing forecasts, and observation scheduling across several planets (CLAUDE.md:
observation planning stays out of the MVP). This design only adds the per-planet night view and
the event list.
