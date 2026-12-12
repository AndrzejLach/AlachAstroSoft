# Phase 10 validation: planet maps (10a), focus helper (10b), globe (10c)

## 10a Planet maps

### Synthetic truth (tests/test_maps.py)
The synthetic planet is rendered by `render_textured` with a known spotty texture in system
longitude, the exact ephemeris geometry and physical phase shading (Minnaert mu0^k·mu^(k−1), Sun from
the ephemeris: `SynthOptions.sun_shading`). Without phase shading the synthetic frames disagreed with
the map's model at Jupiter's 10.6° phase, and the per-stack gains drifted by 7 % per stack.

| Check | Result |
|-------|--------|
| Single stack: longitude shift that best matches the truth | 0.0° (limit 0.5°) |
| Jupiter, 9 stacks over 5.3 h: longitudes seen | 93.1 % (half a rotation plus the disc width) |
| median relative error / 95th percentile | 0.25 % / 1.2 % (limits 1 % / 4 %) |
| correlation with the truth | 0.9994 |
| gains of later stacks | 0.96–0.99 |
| Saturn, rings in front + ring shadow masked: 98th percentile error | < 15 % |
| Polar views: longitude 0 at the bottom; north view east counter-clockwise | pass |
| `run_map` file set, service job, bad system → error | pass |

The weighted coverage centre of one stack sits 1.3° from the central meridian, toward the Sun.
This is expected at 10.6° phase: sunlight weighting pulls it that way. Positions are therefore
tested by matching against the texture, not by the coverage centre.

### Real night: Jupiter 2026-03-08 (48 `_conv` stacks, 1.5 h)
`derot map out/map-test/jupiter-2026-03-08` runs in 7 s at 0.25°. 56 % of longitudes are seen. k is
about 1.05 per stack, and gains are 0.96 (the night is evenly bright). The belts are continuous
across the stacks with no seams. The coverage strip shows the gap between the two capture runs.

![Jupiter 2026-03-08 map, System II](img/phase-10-jupiter-map.png)

Colours: this night's stacks are blue-heavy at the source (mean R 3770, G 4663, B 5077), and the map
keeps the inputs' colour.

### App
Derotate self-test: map written (6 files, 42 % seen on the 20-minute self-test session), the
cylindrical map on the stage (360×180 at 1°), and the polar view on the stage.

### Fix 2026-12-06: orientation from surface motion
The owner's map and derotation of Jupiter 2026-03-08 20:02-20:31 were smeared. The 23 stacks had been
measured with an unknown orientation: no moon was matched in that subset, and the phase is too small
for the sunlit side. North was therefore left near image-up (−4°) instead of 176°, and the rotation
correction turned the surface the wrong way. Stacks are now reprojected onto each other for both
half-turns (correlation 0.93–0.96 for the right one against 0.84–0.90), and the night measures 176.0°.
After the fix every stack lines up with the reference within about 1 px, with no drift over the 29 min.
Before/after: out/compare/jupiter-0308-derot-fix.png and out/compare/jupiter-0308-map-fix.png.

### Open
- No WinJUPOS map in testdata yet: the longitude direction convention is still to be compared.

## 10b Focus helper (simulator only)
Self-test `capture: focus`. A parabola fit is exact on synthetic points. "No turning point yet"
reports the right direction. HFD of a Gaussian star is 5.81 px against 5.89 expected. A simulated
run with best focus hidden at 3.4 gives meter readings 5.2 5.7 6.6 8.3 8.4 6.7 5.6 over steps 0–6.
The fit says 3.67, and the advice is "go back". A real camera and the beep are untested.

## 10c Globe and turn animation

### Synthetic truth (tests/test_globe.py)
- A map built from the synthetic night, put back on the globe at a frame's own CM and De, matches that
  frame rendered by `render_textured`: correlation > 0.99 inside the disc, a feature's position within
  0.5 degrees, disc area within 1 %.
- Limb shading equals flat at the centre and is darker toward the limb; phase shading darkens the
  night side; unseen surface is grey 48 and the sky black.
- North is up by default; axis 90 turns north to the left.
- Turns: `full` loops without a repeated frame and follows the planet's sense; `seen` stays 69+ degrees
  inside the seen longitudes and goes out and back.
- From a saved map: file names, frame count of the mp4, the first frame at the mid-time CM, the
  texture size; the service job and `/api/globe/info`.

### Real night: Jupiter 2026-03-08
`derot globe` on the night's map: still + seen-swing animation (webp, gif, mp4) in out/globe-test/;
48 frames at 600 px in about 12 s. At the derotation's CM the globe matches the derotated image feature
for feature (out/compare/globe-vs-derot.png).

### App
Derotate self-test: globe on the stage (texture written), dragging turns it (CM 9.8 → 23.8), a 12-frame
webp + mp4 export writes 3 files beside the map, back to the map. The SceneKit globe at CM II 306.2,
latitude 1.4 against the Python render of the same view: the same belts, festoons and oval in the same
places, north up, flattening right (img/phase-10-globe-python-vs-app.png; left Python, right the app).
The first app texture used the map's display levels (black point from the darkest belts) and looked
far too contrasty and blue; it now uses the globe's levels. SceneKit lights in linear light, so the
app's limb darkening is softer than the exported frames'.

### Display colour balance (2026-12-06)
Owner's report: the maps were blue. The cause was the stacks, not the map: the 2026-03-08 `_conv` stacks
have R/G 0.82 and B/G 1.08 on the planet (our derotated preview the same; the owner's WaveSharp
versions are balanced to 1.01/0.99). Map pictures and the globe are now balanced to a neutral mean colour
(gains 1.22, 1.00, 0.92 on that night, map PNG R/G 0.99, B/G 1.00); the TIFF keeps the stacks' colour.
Test: a map tinted 0.82/1.0/1.08 is shown neutral within 2 %, mono maps are left alone, the globe reads
the gains from .map.json or computes them for older maps. Before/after: img/phase-10-map-balance.png.
The far edge of a map's seen strip can still look slightly blue: those longitudes come only from the
stacks' limb, where colour is least reliable.

### Map picture levels (2026-12-06)
Owner's report: the balanced map still looked wrong next to the globe (chocolate belts, blue zones,
rainbow streaks at the edges). Same data, same gains: the map PNG set its black point at the darkest
belt (0.5th percentile) and stretched, which multiplied every colour difference. Map, polar and globe
pictures now share one rule: black = no light, white = the 99.8th percentile of the seen interior
(`maps.display_white`). The map now has the globe's colours (img/phase-10-map-levels.png); it is paler
than the globe because a flat map carries no limb darkening.


## Processing maps and the globe texture (2026-12-06)
Owner's request: post-processing for maps and the globe. A map is processed as a map (seen part =
planet, wrapped in longitude, unseen filled while processing); see docs/design/maps.md.

Tests (tests/test_map_process.py, synthetic map, no kernels):
- rolling the map by 180 degrees, processing and rolling back matches processing directly (max 2e-3):
  no seam at longitude 0/360;
- unseen pixels stay exactly 0, every seen pixel stays above 0; at the seen edge the strongly sharpened
  map stays within 1 % of the input (no rim);
- Auto on a map: Background & glow and moons off, moon PSF -> Gaussian, black point 0, radius = width/2 pi;
- `_proc.tif`, its `.map.json`, PNG and north/south views written; polar views at the map's brightness;
  versions `_proc`, `_proc_v2`; `find_map` / globe / texture pick the newest processed version, or the
  original when asked; service open (map mode, skipped steps), scaled and full render, Auto, save.

Real night, Jupiter 2026-03-08 (copy in out/map-proc): `derot process maps --recipe jupiter-detail`
took 6 s for the 1440x720 map; `derot globe` then used the processed map. No seam at 0/360, no rim at
the seen edge, the polar view remade from it (img/phase-10-map-processing.png). The sharpening also
brings out the east-west smear at high latitudes that was already in the map (few, slanted samples
there); the auto colour of that recipe makes the belts greyer than the neutral display colour.
Two bugs found on the real map, both fixed with tests: the globe and the polar views read the processed
TIFF as 16-bit counts but used 0..1 levels (white).


## 10d Saturn's rings: ring map, flat ring maps, rings on the globe (2026-12-06)
Owner's request: rings on the globe, filled in from the pictures, with and without rings, and a flat
ring map. Design in docs/design/maps.md ("Saturn's rings").

### Synthetic truth (tests/test_ringmap.py)
Frames from `synth.render_ringed`: true 3D rings (Cassini Division, globe hiding the far side, globe
shadow on the rings), 3 stacks 30 min apart.
- ring map against the true profile: median error < 8 % in the B and A rings, Cassini Division resolved;
- far side behind the globe: flagged unseen, filled from the profile within 12 %; seen 40-95 %;
- ringed globe: major axis and the near-side minor axis within 1.5 px of the ephemeris ring ellipse
  (`saturn_rings`); with rings off the globe is unchanged pixel for pixel;
- rings only for Saturn with a ring map: `run_map` writes the ring files, `find_map` never picks a ring
  TIFF, `--rings auto|on|off` (on without a ring map is an error), service `globe/info` reports the ring
  texture and the previews (`rings`, `rings_plan`), none once the files are gone.

### Real data: Saturn autumn 2026 (56 stacks, 2026-10-17 to 2026-11-08)
- 71.7 % of the ring cells seen, 85.6 % of the ring longitudes; per-stack radial stretch -2.85 to
  +0.35 % (scale differences between nights, matched to the best stack's ansae);
- azimuthal trend (fitted on trusted cells only) within 5 % of flat;
- the ring outline on the stacks matches the ephemeris (out/compare/ring-overlay-11-08.png);
- the profile is soft (about 65 px across the ansae with seeing): Cassini Division shows, the Encke
  gap does not.

![ring strip, rings from above, ringed globes](img/phase-10-rings.png)

Top: flat ring map (theta across, 0 = near side; dimmed = filled) and the rings seen from above the
south pole with the globe. Bottom: Python globe at the night's tilt (limb and phase shading, ring
shadow on the globe, globe shadow on the rings) and tipped 25 degrees.

### App
Derotate tab → Map: the stage chips add "Ring map" and "Rings from above"; the 3D globe has a "Rings"
switch for Saturn maps with a ring map (view widened to the rings), none for other planets; exported
animations follow the switch. Self-test: Rings switch for a Saturn globe (view 2.60 -> 1.12 without
rings), none for the Jupiter session. SceneKit preview checked on the autumn session
(out/compare/app-ring-globe.png): the near side of the rings in front of the globe, the far side
hidden by it. The preview draws no shadows (the exported Python globe does).

### Ring-map processing and turning rings (2026-12-06)
Owner: "add rings processing"; "rings should also rotate as globe itself".
- The ring map (`<map>_rings_filled.tif`) is processed like a map (core/postprocess/ringmode.py): ring
  longitude wraps, radius mirrored, every cell seen, Background & glow and moons off, the planet radius
  = one Saturn radius in ring rows. Output `<...>_rings_filled_proc[_vN].tif` + its flat ring map and
  rings from above (`_proc.png`, `_proc_plan.png`).
- The globe (Python and app) uses the newest processed ring map when processed maps are on: its detail
  and colour, at the original rings' overall brightness as drawn with the shown map (so rings and globe
  stay in step whether one or both were processed). Opacity stays the original's.
- Rings turn with the globe: ring longitude 0 (the near side when the ring map was made) is fixed to
  the night's mid central meridian, in the Python renderer and the SceneKit preview.
- Tests (tests/test_ringmap.py): rolling the ring map by half a turn commutes with processing (no seam
  at theta +-180, max 3e-3); `derot process` of a maps folder lists the map and its ring map; versions
  `_proc`, `_proc_v2`; the globe's processed rings keep the original's weighted brightness (1e-3) but not
  its pixels; previews and `map/versions` follow the switch; the Process tab opens the ring map in map
  mode; a wedge at theta 0 is on the near side at the night's CM and on the far side half a turn later.
- Real data (autumn 2026, `--recipe saturn-belts`, 2 s): Cassini Division and the A/B ring edges sharper;
  the recipe's colour makes the rings warmer. Sharpening also marks the boundary between seen and filled
  parts in the flat ring map (thin lines along the arcs); on the globe it is hardly visible.

![ring map before / after processing, globe with original / processed rings](img/phase-10-rings-processing.png)

### Open
- Spokes and other azimuthal detail are averaged away (the fill uses the radial profile).

## Venus in UV: cloud-top system and orientation from the lit side (2026-12-06)

Venus shows no surface in visible or UV light. Its UV cloud tops super-rotate retrograde once
in about 4 days, so the 243-day IAU spin is the wrong system for them. New system **Clouds**
(`VENUS_CLOUDS`, W = 160.20 − 90.0 d): a 4.0-day solid-body model, zero = IAU W at J2000.
It is Venus' default for derotation and maps; IAU is still selectable and is what the Horizons
test checks. The real cloud period varies (4–5 days, faster at mid-latitudes), but within a night
the model is off by at most about 0.3° per hour.

**Orientation.** Venus has no moons, belts or rings, so until now its orientation stayed
unknown at 0°. The lit side now sets it:
- the bright-limb direction is refined by the light's centre of mass, which leans from the
  disc centre toward the Sun;
- the rotation is chosen so the ephemeris' bright-limb PA points that way, and the night votes;
- the mirror state can't be seen (a mirror about the Sun line keeps the bright limb in place),
  so it comes from derot.toml or is assumed unmirrored, with a note in the sidecar.

On synthetic Venus at two rotations (tests/test_measure.py) the result is within 1°.

**Owner's 2026 UV nights** (`out/venus2026`, `_conv` stacks linked; 2026-04-11 to 06-19):
- Results:
  - 8 nights measured and mapped, one map per night, each covering 27–36 % of longitudes:
    the lit part of one hemisphere;
  - after the orientation fix, 04-11 went from 9 of 10 stacks needing review to none.
- Gaps:
  - 2026-03-21 is left out: at a 25° phase on a 50 px disc the stacks' lit-side votes disagree;
  - 06-19: only 2 of 8 stacks measured.
- What the maps show:
  - at UV resolution of ~50–70 px only the broad pattern is real: brighter polar regions and a
    darker low-latitude band (clearest 04-24, 05-01, 05-19);
  - finer texture is noise;
  - several nights' stacks show a ghost disc beside Venus: IR light leaking through the UV
    filter, shifted by atmospheric dispersion (not a reflection, corrected 2026-12-07); it did
    not throw the limb fit off. `derot deghost` removes it (docs/validation/venus-uvir.md).
- No multi-night mosaic: the clouds change within days, so one map per night is the honest
  product.

![Venus UV 2026: stack, map, contrast-stretched map](img/phase-10-venus-uv.png)

### WebP quality of globe turns (2026-12-06)

Lossless WebP made big files: the owner's Jupiter turn (288 frames at 600 px) was 43.5 MB.
Re-encoding the same frames:

| quality | size | mean / p99 error on the planet (levels) |
|---|---|---|
| lossless | 43.5 MB | 0 / 0 |
| 95 | 6.7 MB | 1.0 / 4 |
| 90 | 4.2 MB | 1.4 / 6 |
| 80 | 2.4 MB | 2.1 / 8 |
| 70 | 1.8 MB | 3.0 / 13 |

At 2× zoom, 95 and 90 look the same as lossless; 80 softens the festoons. Globe turns now default to 90
(`--webp-quality`, app picker); other animations stay lossless. Tests: tests/test_globe.py
(lossy smaller and within 2 levels), self-test (app export at 90 smaller than lossless).

### Annotated map pictures (2026-12-06)

`derot map` and processed maps now also write `<map>_annotated.png`, `_north_annotated.png` and
`_south_annotated.png` (core/maps/sheet.py), beside the plain PNGs, which are unchanged.

- **Map:** title, the time span with the number of images and the longitude coverage, a grid every
  10° of longitude and 10–20° of latitude with labels on all four sides, and a caption naming the
  system, the direction of increasing longitude, planetographic latitudes and the projection. The
  sheet is cropped to the latitudes that were seen.
- **Polar views:** "seen from above the north pole" / "below the south pole", latitude circles
  labelled on the 180° meridian, and longitudes every 10° round the rim.

Text is drawn by Pillow in Geist (bundled, SIL OFL). Test: tests/test_maps.py, which checks the
file list, that the grid falls every 10° of longitude, the crop to seen latitudes and the
description text. Real nights: Jupiter 2025-12 and Saturn 2026-08/11.

### Annotated map pictures, second look (2026-12-07)

Redesigned with the owner over several mockup rounds (out/compare/annotated-v2), then built into
core/maps/sheet.py with the same file names and callers:

- **Header** in one size: planet in the accent (Mars rust), kind and system; facts line below
  (span, nights grouped by 8 h gaps, stacks, longitude coverage, processed).
- **Grid** antialiased (masks at up to 4x, scaled down), coloured by the ground under it (dark on
  bright cloud, light on dark ground, like a printed atlas). Main lines solid at the labelled 30°
  of longitude / 20° of latitude, sub lines dashed and fainter every 5°; equator in the accent.
  Polar views: circles every 5° (solid every 20°), meridians every 10° (solid every 30°), no numbers
  on the planet. Unseen parts fade into the sheet.
- **Belt key** on the right of the cylindrical map (core/maps/features.py): the latitude brightness
  profile's minima/maxima named after the nearest standard band within 5°. Jupiter 2026-03: NPR,
  NNTB, NTB, NTrZ, NEB, EZ, SEB, STrZ, STB, SSTB, SPR, as expected. Saturn's bands are faint and the
  ring shadow hides the NEB, so its names are less certain. Nominal latitudes are approximate
  (Rogers 1995; ALPO Saturn) and still to be checked against the published tables.
- Tried and dropped by the owner: in-map labels of spots (GRS, barges, festoons, ovals) and region
  names along the bands; the key in the margin is all that stays.

Tests: tests/test_maps.py (solid lines every 30°, dashed sub lines, crop, header text, nights and
span, belts named from a synthetic profile and a missing belt left unnamed).

## Combine nights into one map (2026-12-06)

`derot map-combine` / Derotate tab → Map → **Combine nights…** (core/maps/combine.py) and sessions tables
(core/maps/sessions_table.py, `derot map-sessions`, Map → **Copy sessions table**).

### Coverage estimate vs the real maps

Coverage per night is computed from the stack times and the ephemeris (no map built). Jupiter December 2025, System II:

| Night | Estimate | Night's own map |
|---|---|---|
| 2025-12-16 | 46.4 % | 47.9 % |
| 2025-12-17 | 53.1 % | 54.6 % |
| 2025-12-24 | 49.2 % | 51.2 % |
| 2025-12-27 | 43.1 % | 45.1 % |
| 2025-12-28 | 42.8 % | 43.6 % |

The estimate is 1-2 % low (it samples the equator and +-20 deg only), so a suggested run never promises more than the map
delivers. Scanning 20 Jupiter 2026 nights (579 stacks) takes ~2 s.

### Suggestions on the owner's seasons (target 99 %)

| Season | Hand-made combination | Suggested run |
|---|---|---|
| Jupiter Dec 2025 | 5 nights, 12-16 to 12-28 (13 days), 136 stacks | 12-24, 12-27, 12-28 (4 days), 68 stacks, 100 % |
| Jupiter Mar 2026 | 4 nights, 03-04 to 03-09 (6 days), 185 stacks | 03-08 (two sets) + 03-09 (1 day), 122 stacks, 100 % |
| Saturn autumn 2026 | 4 nights, 10-17 to 11-27 | 10-17 to 11-27 (6 nights incl. 10-24 and 11-04 IR), 100 % |

Shorter runs mean less drift of the spots between the first and last night. The nights can still be chosen by hand
(`--nights`, the sheet's checkboxes).

### Tests

tests/test_mapcombine.py: suggestion (shortest run, ties, day limit), night picking, sessions table (nights across
midnight, wrap past 360 deg, every HTML cell styled inline, CSV, no photo column without a pattern), photo-link setting,
two synthetic Jupiter nights end to end (links, measurement copies, combine.json, map from 6 stacks covering more than
either night, nights' folders unchanged, refresh in place, refusal of a non-combined folder) and the service jobs. The
app's self-test checks the sessions table endpoint and a combine scan.
