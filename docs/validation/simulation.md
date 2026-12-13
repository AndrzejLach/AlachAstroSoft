# Simulation (S1 + S2) — validation

The simulation renders the planet as it was at the image's time, using the image's own measurement
(centre, radius, rotation, mirror). Design: docs/design/simulation.md. Pictures from
`uv run derot simulate ... --out out/compare/simulation/validation` (git-ignored). The owner reviewed
them on 2026-12-10, including Europa's shadow on 2026-01-18 and the Saturn rings.

## Synthetic truth (tests/test_simulate.py)
| Check | Result |
|---|---|
| Disc identity across 4 rotation/mirror cases | < 2e-3, centroid < 0.05 px |
| Map texture with phase vs truth | corr > 0.99, median error < 1 % |
| CM through the centre, pole at the axis angle | < 0.05 px, < 0.05° |
| Lit fraction and bright-limb PA vs Horizons (Venus, Mercury, Mars) | < 0.5 %, < 0.5° |
| Ring edge; ring shadow and globe shadow | < 0.3 px; > 99.5 % / > 99 % agreement |
| Moon positions; Io shadow centre and size | < 0.1 px; < 0.02 R, size within 5 % |
| Look matching (blur 2 px, k 0.75) | blur ±0.3 px, k ±0.08, p99.5 within 0.5 %, match > 0.98 |
| 1000 px Saturn with rings and moons | 0.6 s (limit 20 s) |

## Shadow transit times against IMCCE (test 11)
IMCCE's 2026 Galilean phenomena (phenE.2026, Lainey 2021 theory) give mid-event times (umbra centre on
the limb, TT, to the minute). Ours are found by bisecting when the umbra centre crosses the visible limb:

| Event (2026-03-09, TT) | IMCCE | Ours | Difference |
|---|---|---|---|
| Io shadow ingress | 00:36 | 00:36:10 | +10 s |
| Io shadow egress | 02:52 | 02:52:19 | +19 s |
| Europa shadow ingress | 14:44 | 14:44:55 | +55 s |
| Europa shadow egress | 17:34 | 17:34:54 | +54 s |

These are inside the 60 s test limit. IMCCE prints whole minutes, so ±30 s comes from rounding alone.
Europa's steady +55 s offset (ingress and egress agree) is about 0.0025 R along its track. That points
to the satellite theories (JPL jup365 against Lainey's), not to the shadow geometry.

## The owner's nights
| Night | Stack | Map (auto) | Match | Notes |
|---|---|---|---|---|
| Jupiter 2026-03-08 | 20:17 `_conv` | same night, II | 0.999 | belts line up |
| Jupiter 2026-01-18 | 20:47 `_conv` | same night, II | 0.999 | Europa and its shadow in transit |
| Saturn 2026-11-27 | 20:03 `_conv` | same night, III | 0.904 | geometry exact; nominal rings |
| Venus 2026-05-01 (IR) | 17:50 `_conv` | same night, Clouds | 0.995 | phase 87.8 % lit, terminator lines up |

**Europa's shadow, 2026-01-18 (8 stacks, 20:41–20:51 UT, R = 95 px).** A Gaussian was fitted to
image − simulation (rendered without moons) and to the simulated shadow. Image minus prediction:
dx −0.73 ± 0.66 px, dy +0.12 ± 0.42 px. That is 0.008 R, inside the stack-to-stack spread.

**Saturn ring brightness.** At first the nominal rings were 1.6–2.5× too dark in the C ring and 0.4–0.6×
in A and B. The brightness model is now single-scattering Lommel–Seeliger,
I/F = w μ0/(μ+μ0) (1 − exp(−τ(1/μ+1/μ0))) with μ = |sin B| and μ0 = |sin B′|. τ is the published normal
optical depth (C 0.1, B 2.0, Cassini Division 0.1, A 0.5). w is fitted on the middle stack of 9 nights,
2026-08-09 to 11-27 (B −9.0° to −6.1°, B′ −6.9° to −8.5°): B 1.13, A 0.75, C 0.67. The Cassini
Division takes C's value; it was not fitted. 12-03 was left out (blur 8 px).

Image/simulation at the ansae after the change:

| Night | B ring | A ring | C ring |
|---|---|---|---|
| 08-09 | 0.90 | 0.86 | 1.07 |
| 08-27 | 0.99 | 0.91 | 1.16 |
| 09-27 | 1.11 | 1.00 | 1.18 |
| 09-29 | 1.11 | 1.05 | 1.23 |
| 10-17 | 1.08 | 1.03 | 1.13 |
| 10-24 | 0.99 | 0.90 | 1.27 |
| 11-04 | 1.00 | 1.03 | 0.94 |
| 11-08 | 0.97 | 1.06 | 0.77 |
| 11-27 | 0.91 | 0.79 | 1.04 |

The B ring is within ±11 % and A within ±21 %. C is within ±27 %; its seeing-blurred ansa takes light
from B. This calibration only covers the owner's ring openings. The model follows B′ outside them,
but nothing checks it there. A ring map from the same night replaces the nominal rings whenever one exists.

Saturn's 0.90 match comes from the globe, not from the geometry. Its single-night map covers only the
longitudes seen, and the band behind the rings is unseen, so it is filled with the mean.

## Fixes found on real images
- Map samples are divided by the interpolated seen fraction. Unseen map pixels (0) had been darkening
  their neighbours, which drew dark fringes along Saturn's ring band.
- Moons and their shadows always get the image's blur. With a map, the disc interior is otherwise kept
  sharp, so Europa's shadow was drawn as a hard dot.
- A moon's shadow is also drawn when its centre is just off the visible disc (half on at the limb).
- The automatic map lookup also searches `maps/<night>/` (the owner's season layout).
- The original map is the default texture. The processed map changed the colour (Jupiter match
  0.997 → 0.999 with the original).


## Reference maps: Saturn latitudes against Hubble OPAL (2026-12-11)

Whole latitude profiles of OPAL Saturn 2026a against the owner's maps put OPAL's belt edges about 1° north
of ours (planetographic; planetocentric would be 1.5°). What was checked:

| Check | Result |
|---|---|
| Lag band by band (OPAL vs maps of 08-27, 09-27, 10-17, 11-27, 12-03) | Not uniform: −1.75 to −2.5° in −35..−15° (correlation 0.66–0.87), +0.25 to +0.75° in −15..0° on four nights (12-03 −2.75°), other bands weak. A convention or centre error would shift every band alike |
| Same on Jupiter (control; whole profile at lag 0.00°) | Band lags of up to 3° too (e.g. 0..+15°: −3.0° on 01-03, −0.75° on 01-18): belts change and look different in OPAL's narrow filters |
| Saturn per colour channel | −35..−15°: R −0.75 / −2.25°, G −1.75 / −2.0° (09-27 / 11-27); B noisy |
| OPAL blurred by 1.5–4.5° (our seeing) | Lags wander and often hit the ±3° search limit; blur alone doesn't explain it |
| Our centres moved onto the ring ansae (09-27, scratch copy) | OPAL agreement drops from 0.64 (unshifted control built the same way) to 0.25: the limb-fitted centres are the better ones |

Verdict: not a convention or geometry error on either side. The offset sits in one southern belt edge
and is the size of the band differences seen on Jupiter, where our latitudes match Hubble's. It is
recorded, not corrected.

Found on the way: on 08-27, 09-27 and 10-17 the ring ansae in the stacks sit 2–5 px south (planet frame)
of the limb-fitted centre, and the two ansae of one stack by different amounts (08-27: −4.7 / −2.0 px);
11-27 is within about 1 px. A rigid centre error can't move the two ansae differently, so this looks like
the stacks themselves (multi-point alignment warping the rings against the globe). The simulation's ring
outline therefore sits up to a few pixels off the rings in those stacks. Not investigated further.

## Maps of every planet (2026-12-12)

Every planet from Mercury to Neptune now has a public map in the catalogue
(`core/simulate/refmaps.json`). The Ephemeris planner's disc offers to download it in one click
("Download … (0.9 MB)", the same checked job as Simulation's), and Simulation shows the same
offer.

- **New maps: Mercury, Venus, Mars.** Solar System Scope 2k textures (CC BY 4.0, "based on NASA
  elevation and imagery data"), pinned with SHA-256 and size. They are stylised: the maker says
  colours are made more saturated and some gaps are filled with invented terrain. They have no
  date (`static` entries).
- **Their layout.** Left edge 180° W, east longitude growing to the right. Checked on known
  features:

  | Planet | Feature | Where it landed |
  |---|---|---|
  | Mars | Olympus Mons | 133.8° W, within 0.5° |
  | Mars | Syrtis Major | in the middle of the disc at CM 286° |
  | Mercury | Kuiper | column 149.4° (148.5° expected) |
  | Mercury | Debussy | column 192.7° (192.5° expected) |

- **Venus.** Its "clouds" texture is an illustration: real cloud tops change within days, so its
  longitudes mean nothing. Your own UV map (`derot map --uvir`) stays the real thing and is used
  first when it exists.
- **Uranus fix** (owner's report: a grey, almost white disc with dark streaks at the bottom limb).
  - The OPAL 2026a map is one filter (F547M) with ~13 % contrast, so it rendered grey.
  - Maps taken through one filter now get the planet's colour from its NASA true-colour palette
    (`refmaps.planet_tint`; Uranus gains R 0.47, G 0.95, B 1).
  - The map's limb streaks reach ~6° N, so Uranus is trusted from 8° N (was 0°).
  - Both fixes apply when a downloaded map is loaded (`refmaps.loaded_fixups`), so maps
    downloaded before need no new download. The Simulation cache key includes the catalogue.

USGS maps (Mars Viking MDIM, TES albedo; MESSENGER MDIS) remain the calibrated choice. They could
not be read from here (HTTP 403) and can replace the stylised entries once pinned.

## Jupiter reference maps follow the GRS (2026-12-13)

Owner's report: on 2026-03-09 the planner disc drew the GRS about 30° from its label. The Hubble OPAL map
(2025-12-11) is in System III; Jupiter's clouds follow System II, which System III gains 0.266°/day on,
and the GRS drifts in System II on top (1.75°/month in the GRS setting). A map from another date is now
turned by (rate of its system − System II + GRS drift) × days since its mid time (`renderer.auto_drift`).
A longitude offset set by hand or fitted ("best map longitude offset", now searched with no drift
under it) replaces the automatic drift; other planets get none.

| Date | GRS on the disc vs its label (600 px, R 252 px) |
|---|---|
| 2026-01-03 | 30 px → 7 px (the earlier check measured +6.5°, predicted +6.2° from System II alone) |
| 2026-03-09 | 121 px → 6 px |

## Live globe on the Ephemeris disc (2026-12-13)

While the disc's zoom or moment differs from the shown picture's, the app draws the planet itself
(SceneKit, `LiveGlobe.swift`) and swaps the service's picture back in when it arrives. The reply's
`globe` (core/simulate/live.py, computed per request, ~50 ms on a cached picture) gives the map texture
(the map's own colour, cached per map version), a body → picture matrix, the spin
(M(t + dt) = M(t) Rz(spin dt)), the Sun and the map's longitude shift. No moons, no ring or moon shadows.

| Check (self-test, grey correlation inside the disc) | Result |
|---|---|
| Jupiter 2026-03-09, globe vs picture | 0.994 |
| Mirrored copy vs the flipped picture | 0.994 |
| Globe turned 40 min vs the picture 40 min later | 0.994 (unturned 0.947) |
| Saturn with nominal rings vs its picture | 0.958 (ring shadows only in the picture) |

Python: the matrix places body points within 1e-6 px of the derotation projection (4 planets and
orientations); the spin predicts the matrix 3 h later within 2e-4.

Moons (2026-12-13, owner: "moons are still cropped", "moons and shadows also while the globe turns"):
the reply's `moon_track` gives every moon and its shadow in picture pixels every 15 min, 12 h either side
(kept per time slot, so a night's drags reuse it). The app draws moons outside the square picture
always, and every moon and shadow while the live globe stands in. Europa and its shadow on
2026-01-18 20:47 within 0.3 / 0.5 px of the renderer; self-test: track 40 min on vs the new picture's
moons, worst 0.26 px.
