# Simulation tab: an image beside the simulated planet (proposal)

Status (2026-12-10): owner's answers in (see "Decisions"). **S1 (Python renderer) and S2 (`derot simulate`,
comparison pictures, validation on the owner's nights) and S3 (service routes, cache, bulk job) built**,
plus **S4 (the SwiftUI tab, side by side)** and **S5 (blink, swipe, overlay, Save pictures)**: tests 1–16
pass, docs/validation/simulation.md has the results, and the app's self-test covers the tab. S6 (public
reference maps) is built; its catalogue entries wait for the owner's OK before they can be
downloaded (see "As built in S6").

## Goal
Show one of the user's planet images next to a simulated image of the same planet **at the same moment,
orientation and scale**, so features can be identified and checked: which belt is which, where the GRS or
a moon shadow should be, where the ring shadow falls, whether a spot is a moon or a satellite shadow, and
whether the measurement is right (a limb or terminator that does not line up shows a bad measurement at
once).

The simulation is built from published geometry only (the ephemeris in `core/ephem`, IAU rotation models,
JPL kernels). Surface detail comes from a map: the user's own `derot map` output or a public reference map
downloaded on demand.

## What is already there (and is reused)

| Piece | Where | Use in the simulation |
|-------|-------|----------------------|
| Exact pixel ↔ body projection driven by a `Measurement` | `core/derotate/project.py` (`frame_geometry`, `pixels_to_body`, `body_to_pixels`) | The camera. The same code that derotation and maps use, so the simulated limb sits where the measurement's outline is |
| Map sampling, Minnaert phase and limb shading, ring texture, ring shadow on the globe, globe shadow on the rings | `core/maps/globe.py` (`render_globe`, `_sample`, `rings_for`), `core/maps/ringmap.py` (`sample_rings`, `ray_hits_spheroid`) | The surface and rings. `render_globe` has its own camera (cm, lat, axis on a square canvas), so its shading part is split out and shared (see "Rendering") |
| Sun direction in body axes at emission time, μ0 | `core/maps/build.py` (`_sun_body`, `_mu0`) | Phase and terminator |
| Ring geometry (B, B′, edges in radii) | `core/ephem/rings.py`, `SATURN_RINGS` | Nominal rings when there is no ring map |
| Moon positions, transit / occultation / eclipse flags, shadow position | `core/ephem/moons.py` | Moons and their shadows |
| Limb darkening fit, limb blur | `core/derotate/engine.py` (`fit_limb_darkening`, `limb_blur_px`) | Match the simulation's look to the image |
| Synthetic renderers with known truth | `core/measure/synth.py` (`render_textured`, `render_ringed`) | Test truth; `render_ringed` is already most of the geometry, as a test helper |

## What the simulation shows

Every layer can be switched on and off. All geometry is computed at the image's UTC time (light-time
corrected, as everywhere else).

1. **Globe**: the true spheroid (x² + y² + (z/k)² = 1), with the flattening, pole angle P and De from
   the ephemeris, seen orthographically through the image's measurement.
2. **Phase and terminator**: Minnaert shading I = I0·μ0^k·μ^(k−1) with the Sun direction at emission time
   (Ds, phase angle, bright limb PA follow from it). The night side is black. This matters for Mars, Venus
   and Mercury, and for the slight phase of Jupiter and Saturn.
3. **Limb darkening**: by default k is fitted from the image's own disc (`fit_limb_darkening` → p, k = (p+1)/2,
   as in maps), so the simulated brightness profile matches the image. Alternatives: the map's median k, or
   a fixed value.
4. **Surface texture** (optional, in this order when "Auto"):
   - the night's own map (`<night>/maps/…_map_<system>.tif`, also `maps/<night>/` one level down). The
     original is the default: the processed map changed the colours (Jupiter match 0.997 → 0.999 with the
     original). The processed version is a switch (`--processed`). The map already holds the stacks' seeing,
     so only the limb, the sky, the rings and the moons are blurred to the image's sharpness. The disc's
     interior is kept sharp;
   - a combined map (`derot map-combine`) that covers the image's time;
   - a **public reference map** downloaded on demand (see "Public reference maps"), or one the user adds
     (any equirectangular image plus a small `.map.json`: planet, system, longitude direction, epoch);
   - none: a plain shaded disc (the graticule is a switch, off by default) so belts and zones can still be
     named.
   Unseen parts of a map are drawn grey, as on the globe. A **longitude offset** (degrees) shifts a map made
   on another date; for Jupiter System II a drift rate (°/day) can be given instead, so the GRS lands where
   it is now.
5. **Saturn's rings**: in the equatorial plane, hiding and hidden by the globe; the globe's shadow on the
   rings and the rings' shadow on the globe, and the unlit face when Earth and Sun are on opposite sides of
   the ring plane. Texture: the night's ring map when there is one (`rings_for`), else **nominal rings**
   from `SATURN_RINGS` with published normal optical depths (C ≈ 0.1, B ≈ 2, Cassini Division ≈ 0.1,
   A ≈ 0.5; opacity along the line of sight 1 − exp(−τ/|sin B|)). Brightness is a Lommel–Seeliger layer,
   I/F = w μ0/(μ+μ0)(1 − exp(−τ(1/μ+1/μ0))) with μ = |sin B| and μ0 = |sin B′|. w is fitted on the owner's
   Saturn nights (B 1.13, A 0.75, C and Cassini 0.67, relative to the globe's centre). The ansae match to
   ±11 % (B), ±21 % (A) and ±27 % (C); see docs/validation/simulation.md. Nominal rings are marked "nominal"
   in the facts: they show where the rings and their shadow are, not their detail.
6. **Moons**: limb-darkened discs at the ephemeris position and true angular size (`MoonData.radius_km`),
   brightness from the geometric albedo (a new `albedo` field on `MoonData`, published values), drawn in
   front of the disc when in transit, hidden when occulted, dark when eclipsed.
7. **Moon shadows**: computed on the surface, not stamped: for every surface point the Sun ray is tested
   against each moon's sphere (moon position in body axes at emission time, a new `moon_vectors()` in
   `moons.py`), and the shaded fraction is the covered part of the Sun's disc (two-circle overlap), which
   gives the umbra and a correct penumbra and lets shadows stretch towards the limb. Only for moons whose
   shadow can reach the visible disc (`MoonPosition.shadow`). The shadow centre is checked against
   `moons.py`'s own shadow offset (independent code path) in the tests.
8. **Graticule** (optional): latitude/longitude lines every 10/15/30°, the central meridian highlighted, in
   the image's longitude system; on the simulation, and optionally drawn over the real image.

Out of scope: Uranus's and Neptune's rings, moon surface detail, atmospheric dispersion (the image's RGB is
already aligned by the time it is measured).

## The measurement drives the view (pixel for pixel)

The simulated image has exactly the image's width and height and is rendered through the image's
`Measurement` (sidecar `measurements/<image>.derot.json`):

- `time` → all ephemeris geometry (CM in the chosen system, De, Ds, P, phase, moons, B, B′);
- `center_x`, `center_y`, `eq_radius_px` → where and how large;
- `rotation_deg`, `mirrored` → sky north vs image up and the flip (via `Measurement.image_to_sky`, which
  already handles both);
- the pixel convention is the project's (0-based, origin at the centre of the top-left pixel).

Each output pixel is mapped by `pixels_to_body` to the visible surface point (2 × 2 supersampled, as in
`render_textured`), so the simulated limb, terminator, rings and moons fall exactly where derotation and
maps think they are. If the simulation does not line up with the image, the measurement is wrong, not the
simulation: the tab shows a **match score** (normalised cross-correlation of image and simulation over the
disc, and the median limb residual from the image's gradient along the simulated limb) and a link "Fix in
Measure" when it is poor or the sidecar is flagged for review.

Which measurement belongs to an image:

1. its own sidecar (stacks, derotated outputs: `derot derotate` already writes one for each output);
2. a processed image (`_proc*.tif`): the sidecar of the source named in its `.process.json`;
3. a raw/_conv pair: `pair_measurement` (as the service does today);
4. none: the tab says "not measured" and offers the Measure tab. No guessing.

The sidecar's `image_size` must equal the image's size (a crop or resize would shift everything); a
mismatch is refused with a reason.

**Look matching** (on by default, each switchable): k fitted from the image (above); per-channel gains so the
simulated disc's median and 99.5th percentile match the image's (pixels with μ > 0.3, moons masked); a
Gaussian blur of `limb_blur_px` so a sharp map does not look unlike a seeing-blurred stack. Without a map,
the even surface takes the image's mean disc colour.

## Ways to compare

All modes share one camera, so zoom and pan are always in step (the app's `SharedZoom` / `StageCamera`,
which already keeps one zoom for every stage).

| Mode | What it does |
|------|--------------|
| **Side by side** | Two stages, image left and simulation right (swap button); pointer position mirrored as a small crosshair on the other side, with lat/lon of the point under it in the status line |
| **Blink** | One stage alternating image and simulation; rate 0.2–2 s (`SteppedSlider`), or hold Space to show the simulation |
| **Swipe** | One stage, the simulation drawn over the image up to a draggable divider (vertical by default, ⌥-drag to turn it); ← → nudge it |
| **Overlay** | The image with the simulation's outlines as vectors: limb, terminator, ring edges, ring shadow edge, moon and shadow circles with names, graticule and CM line; optional simulation blend with an opacity slider (0–100 %, `SteppedSlider`) |

As built in S5:
- Side by side: a Swap button. The mirrored crosshair with lat/lon under the pointer is **not built**: it
  needs pointer tracking in the stage and an image → lat/lon lookup (a service route, or the projection
  in Swift). It is left for later.
- Blink: 0.2–2 s per picture, and holding Space keeps the simulation up (`StageHandlers.keyUp`, new).
- Swipe: drag moves the divider, the arrow keys nudge it (⇧ by 10 px), and "Horizontal divider" turns it.
  It is a switch, not ⌥-drag as planned, because ⌥-drag already pans in every stage.
- Overlay: the image, outlines with moon and shadow names, and the simulation blended at 0–100 %. The
  outline layers (limb, terminator, CM, grid, rings, moons) are switched in the inspector. These modes
  never call the service.
- Save pictures: choose any of side, overlay, swipe and blink; the `.sim.json` and `_sim.tif/.png` are
  always written.

Outlines are sent as polylines in image pixels and drawn by Swift (crisp at any zoom, like Measure's
`OutlineLayer`), so changing the overlay set needs no new render.

## Where the rendering lives

### Python core: `core/simulate/` (new), `core/maps/render3d.py` (split out of `globe.py`)

`render_globe` mixes its camera with the shading. The shading part moves to `core/maps/render3d.py` and both the
globe and the simulation call it; the globe keeps its camera and its outputs must not change (test below).

As built in S1 (2026-12-10):

- `core/maps/render3d.py`: `Hits` (ray starts, direction, on-globe mask, distance, surface point, normal, mu) from
  `spheroid_hits(p0, d, k)`; `shade(hits, shading, ld_k, sun)`; `ring_shadow_factor`; `sample_map` (moved
  from globe.py); `ring_layer` (ring texture value and opacity along each ray, the globe's shadow on the
  rings, the unlit face); `downsample`. `render_globe` uses them; its pictures are unchanged (largest
  difference 6e-8 against `tests/data/globe_baseline.npz`, rendered before the split).
- `core/simulate/`: `SimOptions` (texture auto/none/path, processed map, longitude offset or drift, system,
  shading, ld_k fit/map/number, rings auto/map/nominal/off, moons, moon shadows, match levels, blur
  match/sigma, graticule spacing, supersample); `measurement_for_image`; `find_texture` → `TextureChoice`;
  `nominal_rings`; `moon_shadow_factor`; `render` (image, layers disc/seen/rings/moons/shadows, geometry);
  `outlines` (limb, terminator, graticule, CM, ring edges, ring shadow edges, moons, shadows);
  `match_look`, `matched_blur`, `match_score`; `simulate` and `simulate_image` (read, look up, render, match).
- `core/ephem`: `MoonData.albedo` (published geometric albedos) and `moon_vectors()` (moon and Sun positions
  around the planet at emission time) for the shadows.
- Blur matching runs derotation's `limb_blur_px` on the image and on the blurred simulation and searches the
  sigma that makes them agree: the estimator alone reads ~0.5 px high on a limb-darkened disc
  (2.5 px for a true 2 px), and that bias cancels this way.

Rays are built like `pixels_to_body` does (`Measurement.image_to_sky` on the `frame_geometry` sky axes),
with the ray start and distance kept for the rings and moons, so the only new geometry is the moon-shadow
test and the nominal rings.

### Service (`service/simulate_api.py`, routes added to `api.py`/`server.py`)

JSON request bodies only, no NaN in JSON (null instead), as the rest of the service.

- `GET /api/simulate/sources?image=<path>` → the measurement found (or why not), the textures available
  (night map, processed map, combined maps, reference maps) with what "auto" would pick and why, ring map
  available, the image's planet/time.
- `POST /api/simulate` body `{image, ...SimOptions, max_size?}` → `{png, png_tif?, outlines, facts, match,
  warnings, cache_key}`. Synchronous: a typical stack (≤ 1000 × 1000 px) should render in < 1 s on Apple
  Silicon at 2× supersampling (target checked in step S1; if not met, it becomes a job with progress like
  `globe`). The PNG goes to a cache (`Application Support/AlachAstroSoft/cache/simulate/<key>.png`, key =
  image path + mtime + sidecar mtime + options hash; oldest entries pruned past 500 MB), never next to the
  image, so opening the tab never writes into a session folder (or `testdata/`).
- `POST /api/simulate/save` body `{image, ...SimOptions, compare: [...]}` → writes the CLI's files into
  `<folder>/simulated/` (or `out_dir`), returns the paths.
- Job `simulate` for a whole folder (the bulk path, same as the CLI).

As built in S3 (`service/simulate_api.py`):
- Options come top-level in the body (or under `options`), are checked by `core.simulate.sim_options`
  (unknown keys ignored, wrong types and values → 400). A missing measurement or a cropped image → 409.
- `POST /api/simulate` stays synchronous: a 480 × 480 stack renders in 0.36 s, or 0.01 s from the cache.
  It returns `image_png` and `sim_png`, two cached PNGs at the same display levels (taken from the image)
  so blink and swipe never shift brightness. It also returns `width`, `height`, `outlines` (image px),
  `facts`, `match`, `warnings`, `options`, `cache_key` and `cached`. `max_size` is not implemented: the
  stacks are small enough.
- The cache key also covers the chosen map and every file beside it with its stem (ring maps), so a
  remade map gives a new render. Entries used again are touched, and the oldest go first past 500 MB.
- `GET /api/simulate/sources` lists every map near the image (`core.simulate.map_candidates`: kind,
  days from the image, system, newest processed version, ring map), plus "auto" and its reason.
- `images_to_simulate` moved to `core/simulate/sheet.py`, so the CLI and the job pick the same images.

### CLI (`cli/simulate.py`)

```
uv run derot simulate <images|folders> [--map auto|none|PATH] [--processed/--original]
    [--system II] [--lon-offset DEG | --drift DEG_PER_DAY] [--shading phase|limb|flat]
    [--ld-k fit|map|K] [--rings auto|map|nominal|off] [--no-moons] [--no-shadows]
    [--no-match] [--blur match|0|SIGMA] [--grid 15] [--compare side,swipe,overlay,blink]
    [--out DIR]
```

Outputs in `<folder>/simulated/` (use `--out` for `testdata/`, which is read-only, as with `derot measure`):

| File | Content |
|------|---------|
| `<image>_sim.tif` | 16-bit simulation at the image's size and scale |
| `<image>_sim.png` | 8-bit, the image's display levels |
| `<image>_compare_side.png` | image and simulation side by side, titles and facts line |
| `<image>_compare_overlay.png` | image with the simulated outlines (+ graticule) |
| `<image>_compare_swipe.png` | half / half at the centre |
| `<image>_compare_blink.webp` | two-frame lossless animation |
| `<image>.sim.json` | options, facts, match score, texture used |

Folders: every measured image. Of a raw + `_conv` pair, `--source conv|raw|both` picks which (default conv).
Derotated outputs are included; earlier simulation outputs and other derived pictures are not. Unmeasured
images are listed and skipped. The outputs go to `<image folder>/simulated/` (`--out DIR` for testdata/), a
folder that is never scanned as stacks or twins. The blink animation is `_compare_blink-1_5fps.webp`.

## The Simulation tab (SwiftUI)

### Place and shortcut
Decided (owner): Capture, Night, Stack, Measure, Derotate, Process, **Simulation**, Ephemeris, Collimate,
i.e. right after Process (it compares Process's output), ⌘7, with Ephemeris ⌘8 and Collimate ⌘9. ⌘9 is
"Fit planet" in the stages today, so Fit planet moves to ⇧⌘0 (button and double-click unchanged). Symbol:
`square.split.2x1`. The tab switcher's width thresholds (labels from 1640 px, symbols from 1000 px) are
measured again with nine tabs.

### Layout
- **Sidebar**: the images of the loaded folder (like Process), each with its measurement state and the match
  score once simulated.
- **Stage**: the compare mode (segmented control: Side by side / Blink / Swipe / Overlay; **side by side is
  the default**, owner) and the image(s).
- **Inspector**: Texture (Auto / None / a map, processed switch, longitude offset or drift with
  `SteppedSlider`), Shading (Phase / Limb / Flat, k), Rings (Auto / Ring map / Nominal / Off), Moons and
  shadows, Graticule spacing, Match look (levels, blur), Overlay layers (checkboxes), Facts (CM, De, Ds, P,
  phase, B/B′, texture used and its date, match score), Save comparison….

As built in S4 (`SimulationView.swift`):
- The side-by-side panes share one `StageCamera`, so zoom and pan move both. Only the left pane sets the
  camera's view size (`ImageStage(drivesCamera:)`): two panes a pixel apart resized each other until
  AppKit stopped with a layout-loop exception.
- The store caches by image + options, with the options encoded with sorted keys (Swift dictionaries
  encode in no fixed order). A finished render was missed until that was fixed.
- The load runs when the tab is shown and again when Process's `savedGen`, Derotate's `outcomeGen` or
  Measure's `outcomeGen` changes. Each one opens only once (`processGen`/`derotateGen`/`measureGen`).
- Toolbar: Outlines (limb, terminator, CM, grid, rings, moons and shadows on both panes) and Save pictures
  (`/api/simulate/save`). Process's Save image now records `lastSaved`, which the tab opens.
- New route `GET /api/simulate/files?folder=`: the folder's images as the CLI picks them, each with
  whether it is measured.
- ⇧⌘0 is Fit planet in every stage (key code 29, since ⇧0 types ")"); ⌘7 is Simulation, ⌘8 Ephemeris,
  ⌘9 Collimate.

### Loading (each tab loads the previous step's outcome; loads run once)
- When the tab is shown, it opens the newest outcome of the steps before it: Process's last save
  (`ProcessStore.savedGen`), else Derotate's (`outcomeGen`), else Measure's folder (`outcomeGen`). Each store's
  generation is remembered (`handedGen` per source, as Process does with Derotate), so a revisit with nothing
  new sends no request. A folder opened by hand stays until a step produces something new.
- Simulations are cached by `cache_key` in the store (and on disk by the service): going back to an image
  shows it at once.
- Option changes are debounced (250 ms), one request in flight, the newest wins.

### Performance rules
- The tab lives in its own kept `NSHostingController` (`TabRoot`, new `case .simulation`); nothing is
  rebuilt on a switch.
- No `Slider(value:in:step:)` anywhere: blink rate, opacity, longitude offset and k use `SteppedSlider`.
- Images are decoded once per cache key; blink and swipe only change which layer is shown or its mask (no
  re-decode, no service call).
- `DEROT_TABBENCH` covers the new tab; revisit target < 250 ms like the others.

### Checks in the app
- Snapshot: `DEROT_SNAPSHOT_TAB=simulation [DEROT_SNAPSHOT_SIM_MODE=side|blink|swipe|overlay]`.
- Self-test (`DEROT_SELFTEST_ONLY=simulation`, also in the full run): on the synthetic Jupiter session, the tab
  loads Measure's outcome, a simulation arrives, the overlay's limb matches the sidecar's limb polygon within
  0.5 px, each compare mode renders, and a revisit sends no request (`TabTests`).

## Tests

Python (`tests/test_simulate.py`, `tests/test_render3d.py`); "truth" = `synth.render_textured` /
`render_ringed` with the same `Measurement`, no blur or noise.

| # | Test | Pass |
|---|------|------|
| 1 | Globe refactor: `render_globe` outputs before/after the split (stored small arrays for 3 views incl. Saturn with rings, phase shading) | max difference < 1e-5 |
| 2 | Geometry identity: flat texture vs `render_textured` disc for 4 cases (rotation 0/37°, mirrored or not) | disc masks differ only in the 1-px edge band; light centroid within 0.05 px |
| 3 | Texture: map sampled from a known texture function vs `render_textured(sun_shading=True)` | correlation > 0.99, median error < 1 % |
| 4 | Round trip through a real map: synthetic night → `build_map` → simulate at one stack's measurement vs that stack | correlation > 0.95 |
| 5 | Sub-observer point and pole: the simulated CM line passes through the centre; the north pole at `axis_angle_deg` | CM within 0.05°, pole within 0.05° |
| 6 | Horizons: illuminated fraction of the simulated disc and the bright-limb PA (Mars, Venus, Mercury at large phase; fixtures in `tests/data/horizons`) | fraction within 0.5 %, PA within 0.5° |
| 7 | Rings: outer A and inner C edge of the simulated ring alpha vs `saturn_rings` ellipse axes | within 0.3 px |
| 8 | Ring shadow and globe shadow vs `render_ringed` and the analytic shadow latitude on the central meridian | edge within 0.5 px |
| 9 | Moon positions in px vs `moon_positions` (Horizons-checked in Phase 1) | within 0.1 px |
| 10 | Moon shadow centre vs `moons.py`'s shadow offset (independent code); umbra radius vs the analytic cone | within 0.02 R; umbra within 0.3 px |
| 11 | Shadow transit timing: a published Galilean shadow ingress (IMCCE event fixture) vs the moment the simulated umbra centre crosses the limb | within 30 s |
| 12 | Look matching: synthetic image × 0.7 + offset, blurred σ = 2 | levels within 1 %, blur 2 ± 0.3 px |
| 13 | Measurement lookup: own sidecar, `_proc` via `.process.json`, pair, none (reason), size mismatch refused | as listed |
| 14 | Service: sources and simulate routes, no NaN in JSON, cache hit on a repeat, nothing written next to the image | as listed |
| 15 | CLI: a folder in `--out`, files listed above, unmeasured images skipped with a note | as listed |
| 16 | Speed: 1000 × 1000 at 2× supersampling | < 1 s (reported, not a CI failure) |
| 17 | Reference catalogue: every entry has URL, SHA-256, size, epoch, system, credit, licence note; read terms recorded | all present |
| 18 | Download from a local test server (no network in CI): stored, checked, `.map.json` written; wrong SHA-256 refused and nothing kept | as listed |
| 19 | Conversion: a synthetic map in the source's convention (east-positive, planetocentric, System III) → our convention → simulate | features within 0.25° of truth |
| 20 | System change at the map epoch + Jupiter drift: a spot at known System III longitude lands at the expected System II longitude on a later date | within 0.1° |

Swift: the self-test checks above; TabBench numbers in `docs/design/performance.md`.

Validation note `docs/validation/simulation.md`: owner nights side by side (Jupiter 2026-03-08 with a moon
shadow if one is in the session, Saturn 2026-11-27 with ring shadow, a Venus or Mars phase), comparison PNGs
in `out/compare/simulation/`, and one comparison against WinJUPOS's own simulated view where available
(reference only).

## Public reference maps (owner: pulled on demand)

Nothing is bundled (app size, and maps go stale); the app downloads a public map when the user asks, the way
QHY/SVBONY SDKs are fetched: one pinned catalogue, a SHA-256 check at download and before every use.

- **Catalogue**: `src/derot/core/simulate/refmaps.json`, one entry per map: planet, source, URL, SHA-256, size,
  epoch (UTC of the observations), the source's conventions (longitude system and direction, planetocentric
  or planetographic latitude, grid), credit line and licence note. Like the camera SDKs, an entry is added
  only after its terms are read; the credit is shown in the facts and written into saved comparison pictures.
- **Candidates** (URLs, terms and conventions to be checked in S6 before pinning):
  - Jupiter, Saturn, Uranus, Neptune: Hubble OPAL global maps (STScI high-level science products, one set a
    year); the newest per planet.
  - Mars: a global colour mosaic from USGS Astrogeology (Viking-based, public domain).
  - Mercury: the MESSENGER MDIS global mosaic (USGS, public domain).
  - Venus: none (the clouds change within days); geometry only, or the user's own UV map.
- **Where**: `Application Support/AlachAstroSoft/ReferenceMaps/<planet>/`, converted once to the project's map
  convention (16-bit TIFF + `.map.json`: planetographic latitude, longitude increasing to the left, the
  source's system and epoch), so `load_map` and the simulation read it like any `derot map` output.
- **Longitudes**: a map is moved into the image's system at its own epoch (lon_S = lon_src + CM_S − CM_src at
  the map epoch), then the user's longitude offset or Jupiter System II drift is applied for the time between
  the map and the image. The facts show the map's age; past 60 days (Jupiter, Saturn) a note says that
  belts and spots may have changed.
- **When**: only on request: the inspector shows "Download reference map (N MB, source, year)" when the
  planet has a catalogue entry and none is on disk; once downloaded it works offline. "Auto" order stays:
  the night's map → a combined map → the reference map → none.
- **Interfaces**: `uv run derot refmaps list|fetch [planet|all]|remove`; service `GET /api/refmaps`,
  `POST /api/refmaps/fetch` (a job with progress) and `/remove`; network check of the real URLs like the SDK
  one: `DEROT_REFMAPS_DOWNLOAD=1 uv run pytest tests/test_refmaps.py -k network` (skipped otherwise).
- **Module**: `core/simulate/refmaps.py` (`RefMapEntry`, `catalogue()`, `fetch(entry, dest, progress)`,
  `convert(entry, raw) -> PlanetMap`, `installed(planet)`).

As built in S6:
- `core/simulate/refmaps.py` + `core/simulate/refmaps.json`. An entry can be downloaded only when it is `pinned` with
  its SHA-256, size, epoch and conventions filled in. The download is streamed to a temp file in the
  store folder and checked against the size and SHA-256 (a mismatch keeps nothing). It is then
  converted with bilinear sampling (longitude wraps; a source's sign convention and planetocentric
  rows are handled) to a 16-bit TIFF + `.map.json` at 0.1°/px. The converted file's SHA-256 is
  stored and checked every time the maps are listed, so a changed file is never used.
- Longitudes: a reference map is rendered in its own system with that system's CM at the image's
  time, so there is no system conversion. Drift since the map's epoch is handled by the longitude offset or
  `drift_deg_per_day`. The facts show the map's age (with a note past 60 days for Jupiter and
  Saturn) and its credit. The credit is also written on saved comparison sheets.
- Auto order: the night's map, then a combined map, then a reference map (or one the user added),
  each group nearest in time first.
- `derot refmaps list|fetch|add|remove`. `add` stores the user's own equirectangular map with its
  conventions given on the command line.
- Service: `GET /api/refmaps[?planet=]`, `POST /api/refmaps/remove {id}`, job `refmaps-fetch {id}`;
  `/api/simulate/sources` carries `refmaps`. The inspector shows "Download <title> (N MB)" only
  for downloadable entries that are not on disk yet.
- Catalogue state (pinned 2026-12-11, owner's OK to download): Hubble OPAL Jupiter 2025a, Saturn 2026a,
  Uranus 2026a and Neptune 2026a, CC BY 4.0 (doi:10.17909/T9G593). The conventions come from each planet's
  README (the FITS headers carry no map coordinates):
  - Jupiter and Saturn: System III W longitude, 360° at the left edge, planetographic.
  - Uranus: E longitude (IAU), 0° at the right edge.
  - Neptune: W longitude, 360° at the left edge.
  - Uranus and Neptune: 721 × 361 grids, with pixel centres on the edges.
  Each epoch is the mid time of the mosaic's FITS (EXPSTART..EXPEND). Only latitudes free of limb streaks are
  used (`lat_valid_min/max`): Uranus north of the equator, Neptune south of +40°.
  Checks against the owner's own maps:
  - Jupiter 2026-01-03: the latitude profile matches at lag 0.00° as planetographic (0.74; planetocentric
    0.44). The GRS is at System III 322.3° = System II 80.0°, where it is that night. On the 20:35 stack the
    best simulation offset is +6.5°, against +6.22° for features fixed in System II over the 23.4 days.
    Picture: out/compare/simulation/refmaps/.
  - Saturn: planetographic fits better (0.62 vs 0.48 on 2026-09-27). The whole profiles put OPAL's belt
    edges about 1° north of ours, but band by band the offset sits in one southern belt edge, and moving
    our centres makes the match worse. So it is not a convention or geometry error (closed 2026-12-11; see
    docs/validation/simulation.md, "Reference maps").
  - Uranus and Neptune longitudes could not be checked against the owner's data; their features drift
    fast anyway, so use the longitude offset.
  Downloads use certifi's CA bundle, like the kernel downloader. Mars (USGS Viking) and Mercury (USGS
  MESSENGER) are not listed, because astrogeology.usgs.gov refused automated page reads.

## Plan

| Step | Work | Done when |
|------|------|-----------|
| S1 ✓ | `core/maps/render3d.py` split out of `globe.py`; `core/simulate/` geometry (globe, phase, limb darkening, nominal rings, ring map, moons, moon shadows), measurement lookup, look matching | Tests 1–13 and 16 pass; ruff, mypy strict on `core/`. Done 2026-12-10 except test 11 (moved to S2 with the validation note); 1000 × 1000 Saturn in 0.61 s |
| S2 ✓ | `derot simulate` CLI + comparison pictures; validation note with owner nights | Tests 11 and 15 pass; docs/validation/simulation.md; pictures in `out/compare/simulation/validation/` for the owner's review. Done 2026-12-10 |
| S3 ✓ | Service routes + cache + `simulate` job | Test 14 passes (tests/test_simulate_service.py). Done 2026-12-10 |
| S4 ✓ | Simulation tab: sidebar, side by side with synced zoom, inspector, hand-off, loads once | Self-test + snapshot; revisit < 250 ms; app rebuilt with `./scripts/build_native_app.sh`, self-test result reported |
| S5 ✓ | Blink, swipe, overlay outlines, Save comparison | Snapshots of every mode; self-test |
| S6 ✓ | Public reference maps (catalogue, download, conversion), user-added maps, longitude offset / Jupiter drift | Tests 17–20; a reference map shifts features to the expected longitude on a test night; network check passes |

Each step ends with tests green and a focused commit (only when the owner asks).

## Decisions (owner, 2026-12-10)
1. The tab goes right after Process as **⌘7** (Ephemeris ⌘8, Collimate ⌘9, Fit planet moves to ⇧⌘0).
2. **Public reference maps are pulled on demand** (section above).
3. **Side by side** is the default compare mode.
4. Without a map (not answered; default chosen): a plain shaded disc, graticule off by default, one switch away.

## Owner feedback, 2026-12-11 (as built)

- **Grid placement**: Options → Compare → Outlines → "On": Image / Simulation / Both (side by side and blink;
  swipe draws across both halves, the overlay always on the image). Saved pictures have their own
  "Outlines on" (None / Image / Simulation / Both) and use the outline layers chosen in the tab
  (`derot simulate --outlines-on … --layers …`; service `outlines_on`, `layers`).
- **Longitude 0**: a red line (`lon0` outline) wherever the system's 0° meridian faces the observer; on by
  default. The central meridian line is still available, off by default.
- **Longitude offset**: "Reset" (back to 0) and "Fit to image" (`POST /api/simulate/fit-offset`,
  `fit_lon_offset`): the map is turned to the best match score, searched at a ~90 px disc radius in 15°,
  3° and 0.5° steps (about 3–5 s). It reports "flat" when the score barely changes. Jupiter 2026-01-03
  with OPAL: +6.5°, the same as the earlier hand check.
- **Sharper when zoomed**: `SimOptions.scale` (1–4). The tab renders 2× past 150 % zoom and 4× past 300 %
  (at most ~16 M rays). Levels, blur and the match score are fitted at the image's size and applied to the
  finer render. Saved files are always at the image's size, and the simulation is drawn with smooth scaling.
- **Colour**: `SimOptions.colour` = auto | map | image. Image = the map's brightness in the image's own
  colour (per-channel levels match on a grey map). Auto uses image colour for reference and added maps:
  OPAL's narrow filters (395/502/631 nm) as B/G/R made Saturn's equatorial zone yellow. The night's own
  maps keep their colour.
