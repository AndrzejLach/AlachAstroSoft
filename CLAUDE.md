# AlachAstroSoft — a modern WinJUPOS replacement for macOS

## Goal
A native macOS tool (Apple Silicon) for planetary imagers that covers the WinJUPOS features
the owner actually uses, with a modern UI and first-class **bulk processing**.

Why: WinJUPOS is Windows-only (runs on Mac only through an emulator), has a dated, unfriendly
UI and no batch operations.

## Scope (MVP)
1. **Ephemerides** for all planets (Mercury–Neptune).
2. **Image measurement**: fit the outline frame (limb ellipse) to a planet image.
3. **Image derotation**: combine images taken at different times into one, with
   position, moon and Saturn ring correction.
4. **Video measurement**: measure SER/AVI captures. *(not needed, see Phase 4)*
5. **Video derotation**: write derotated SER output for stacking in AutoStakkert!3,
   with position, moon and ring correction. *(not needed, see Phase 4)*
6. **Bulk**: every operation works on a whole folder or night session, via both the UI and the CLI.

### Out of scope for now (keep the architecture open for them)
Drift charts, projection maps, observation planning, measurement CSV databases beyond simple export.

## Ground rules
- **Never copy or decompile WinJUPOS.** It is closed-source. Implement everything from
  published sources (IAU WGCCRE rotation models, JPL ephemerides, Explanatory Supplement to
  the Astronomical Almanac, peer-reviewed papers). Use WinJUPOS **only** as a reference to
  compare outputs against.
- Accuracy first, then speed, then UI polish.
- All astronomy formulas get a unit test against JPL Horizons values.
- Never modify files in `testdata/`. Write outputs to `out/` (git-ignored).
- Raw data can be multi-GB: stream SER frames and never load a whole video into memory.

## Tech stack
- Python 3.12+, managed with `uv`. `pyproject.toml` is the single source of truth.
- Core: `numpy`, `opencv-python`, `scipy`, `numba` (hot loops), `astropy` (FITS, time, units),
  `skyfield` + JPL `de440s.bsp` (planet positions). Satellite kernels (e.g. `jup365`, `sat441`)
  via `spiceypy` or Skyfield's SPK support.
- UI: SwiftUI app (`native/AlachAstroMac`, macOS 26, Liquid Glass) talking to the Python core through
  `derot serve` (local HTTP + token). The PySide6 app was retired on 2026-11-30.
- CLI: `typer`.
- Tests: `pytest`. Lint/format: `ruff`. Types: `mypy` (strict on `core/`).
- Packaging: the SwiftUI app with the core embedded as a PyInstaller-built `derot-service`
  (`scripts/build_native_app.sh` → `dist/AlachAstroSoft.app`). Optional signing and notarization
  with an Apple Developer account.
- CI: GitHub Actions (`.github/workflows/ci.yml`, uv): ruff, mypy on `core/` (strict), `service/` and `cli/`, pytest
  (macos-latest); a second job on macos-26 (Xcode 26) builds the SwiftUI app and runs `scripts/native_selftest.sh`.

## Project layout
```
src/derot/
  core/
    ephem/        # positions, CM longitudes, pole angle, De/Ds, phase, rings, moons
    io/           # SER, AVI, FITS, TIFF, PNG readers/writers; timestamp parsing
    measure/      # limb detection, ellipse fitting, measurement model
    derotate/     # planetographic projection, reprojection, stacking, moon/ring handling
    stack/        # capture ingest, frame grading, alignment and stacking
    postprocess/  # recipes: sharpening, denoise, colour, animations, map processing
    analysis/     # session analysis and frame metrics
    recommend/    # rule-based recommendations
    maps/         # planet maps, ring map, 3D globe, combined nights, shared ray tracing (render3d)
    simulate/     # simulated image of a measured moment, comparison sheets, reference maps
    venus/        # UV + IR: filter tags, ghost removal, colour, maps
    collimate/    # collimation helper
    capture/      # equipment setups, camera catalog, ADC setup
    video/        # empty: Phase 4 (video derotation) closed as not needed
    batch/        # job queue, folder scanning, presets
    config.py, appdirs.py  # site/user config, Application Support folders
  cli/            # typer app: `derot ephem|measure|derotate|video ...`
  service/        # `derot serve`: local HTTP API + jobs for the SwiftUI app
native/AlachAstroMac/  # SwiftUI app (Swift package), fonts in Resources/fonts
tests/
testdata/         # owner-supplied samples + WinJUPOS reference outputs (read-only)
out/              # generated output (git-ignored)
```

## Domain notes
- **Time**: everything internally in UTC as `astropy.time.Time`; light-time correction is applied
  (planet seen as it was at t − Δ/c). Timestamp sources, in priority order: SER per-frame
  timestamps → FITS `DATE-OBS` → FireCapture/SharpCap file-name patterns → file mtime (flag as
  uncertain).
- **Central meridian systems**: Jupiter System I, II, III; Saturn System III (also support I);
  Mars, Mercury, Venus, Uranus and Neptune via IAU WGCCRE (Archinal et al. 2018). Jupiter System II
  drifts relative to real features (e.g. the Great Red Spot), so the longitude reference
  must be configurable.
- **Geometry per epoch**: apparent diameter (equatorial and polar), flattening, pole position angle P,
  De (sub-Earth latitude), Ds (sub-Solar latitude), phase angle, illuminated fraction, Saturn ring
  tilt B and ring ellipse axes, moon offsets (in arcsec and in planet radii).
- **Measurement model** (sidecar JSON in a `measurements/` folder next to each image/video, e.g. `measurements/foo.png.derot.json`):
  target, UTC time and its source, centre x/y, equatorial radius in px, image rotation angle (sky north
  vs image up, including mirror flip), fit method (auto/manual), fit quality score, software version.
- **Limb detection**: gradient/edge detection → robust ellipse fit (RANSAC) with flattening fixed
  from ephemerides and phase-aware (ignore the terminator side). Must fall back gracefully to a
  manual frame in the UI.
- **Derotation**: map pixels → planetographic lat/lon (orthographic, with phase), shift longitude
  to the reference epoch, re-project, then weighted stack (weights from quality score and
  distance from limb). Feather the limb and handle limb darkening so no seams appear.
- **Moons**: mask moons and their shadows in the sources and re-insert them at their reference-epoch
  positions from the best-quality source.
- **Saturn rings**: derotate the globe only. Take the rings from the reference-epoch image (their
  appearance barely changes over minutes) and composite them with correct ring/globe occlusion.
- **Video**: per-frame centroid tracking + measurement carried over from a reference frame
  (refined per N frames). Output is a derotated SER that AS!3 can stack.

## Phases and acceptance criteria
| # | Phase | Done when |
|---|-------|-----------|
| 0 | Groundwork: repo, tooling, readers for SER/FITS/TIFF/PNG, timestamp parsing | All files in `testdata/` load; parsed UTC times match the owner's notes |
| 1 | Ephemerides + `derot ephem` CLI + ephemeris table in the UI | CM longitudes within 0.1° and P, De, Ds within 0.01° of JPL Horizons over 1990–2040 for all planets; moon offsets within 0.1″ |
| 2 | Image measurement (auto + manual) + batch auto-measure | Centre within 0.3 px on synthetic images and limb residuals centred (< 0.1 px) on real ones, within 3.5 px of WinJUPOS (hand-placed frames); radius within 0.5% of WinJUPOS where it follows the limb, session scale consistent to ±1%; ≥90% of good-seeing images need no manual correction (amended 2026-11-28) |
| 3 | Image derotation + moons + rings | Visual parity or better against WinJUPOS outputs; no limb seams or ghost moons; documented side-by-side comparisons in `docs/validation/` |
| 4 | Video measurement + derotation (closed 2026-12-31, not needed) | AS!3 stacks the output; stack sharpness ≥ the WinJUPOS-derotated equivalent on the test captures |
| 5 | Bulk queue, presets, progress UI, packaging | One command or click processes a full night's folder; `.app` launches on a clean Mac |

Work one phase at a time. At the end of each phase: update this file's "Status" section,
add a short validation note in `docs/validation/phase-N.md`, and commit.

## Test data conventions
```
testdata/
  <target>/<YYYY-MM-DD>/
    raw/              # SER/AVI captures and/or single images
    winjupos/         # .ims measurement files and derotated outputs from WinJUPOS
    notes.md          # telescope, camera, focal length, orientation/flip, observer location, UT notes
```
Large files are git-ignored. Only `notes.md` and the small WinJUPOS outputs are committed.

## Commands (fill in as they are created)
- Setup: `uv sync`
- Tests: `uv run pytest`
- Lint/format: `uv run ruff check . && uv run ruff format .`
- CLI: `uv run derot --help`
  - `uv run derot info <files|folders> [-r]` — size, bit depth, frames, UTC time and its source
  - `uv run derot kernels download` — DE440s + 1990–2040 moon kernels (~110 MB, outside the repo)
  - `uv run derot ephem saturn --time 2026-11-08T20:45:50 [--moons] [--site lat,lon] [-f csv]`
  - `uv run derot ephem --files <folder>` — geometry at each file's capture time
  - disc at a moment (no image): service `POST /api/simulate/moment {planet, time, size, zoom, orientation axis|sky|camera, session}`
    (reply `features`: named belts/zones, GRS, Mars/Mercury landmarks, poles in picture px, core/simulate/features.py);
    snapshots `DEROT_SNAPSHOT_ORIENT=sky` (ephemeris), `DEROT_SNAPSHOT_SIM_MOMENT=jupiter,2026-01-18T20:47:00[,axis]` (simulation)
  - `uv run derot events jupiter [--from 2027-01-01|tonight] [--nights 30] [--kinds shadow,double-shadow,grs] [--site lat,lon] [--all] [-f csv|json]`
    — moon events + GRS transits by night ([hh:mm] hidden contact, (hh:mm) not observable; Saturn adds ring-occultation,
    ring-shadow; Jupiter adds mutual-occultation, mutual-eclipse); moon strip of a night: service `GET /api/ephem/strip?planet=&date=&site=&step=5m`; GRS longitude in config.toml
    `[jupiter] grs_lon_ii, grs_epoch, grs_drift_deg_per_month, grs_source` (service `POST /api/observing {grs: {...}}`)
  - `uv run derot ephem jupiter --night 2027-01-18|tonight [--site lat,lon] [--step 10m] [-f json|csv]` — night planner:
    twilight, rise/transit/set, observable hours (`[observing]` limits in config.toml), timeline
  - `uv run derot ephem saturn --season 2026-09-01|tonight [--days 180] [--site lat,lon] [-f csv|json]` — season strip:
    transit altitude, observable hours, diameter, phase, B, elongation night by night (service `GET /api/ephem/season`)
  - coming nights of a planet / all planets on one night / star catalogue: service `GET /api/ephem/ahead?planet=&from=&nights=45`,
    `GET /api/ephem/tonight?date=`, `GET /api/ephem/stars`; app: Ephemeris → Nights / Planets; snapshots
    `DEROT_SNAPSHOT_EPHEM=planner|nights|planets|table DEROT_SNAPSHOT_DISC_LINES=axis,grid,orbits,stars DEROT_SNAPSHOT_TIMELINE=altitude|moons`
    (on a locked screen the window draws itself: glass comes out blank, side panels go to `-inspector.png`, `-sidebar.png`)
  - `uv run derot measure <folder> [--mirrored] [--review] [--out DIR]` — auto-measure a night,
    writes `measurements/<image>.derot.json` sidecars (use `--out` for testdata/, which is read-only)
  - `uv run derot import-winjupos <folder>` — WinJUPOS .ims → sidecars
  - `uv run derot derotate <folder> [--ref 20:45:50] [--count 6 | --window 20m] [--every 2m]
    [--outputs raw,preview] [--conv-suffix _conv]` — derotated 16-bit TIFF(s) in `<folder>/derotated/`:
    `<time>-<Planet>_derot.tif` from raw stacks + `_derot_preview.tif/.png` from their `_conv` twins
- Link more owner nights into testdata: `uv run python scripts/link_testdata.py ~/Documents/Astrophotgraphy/2025/12-17`
- Refresh Horizons fixtures (rarely): `uv run python scripts/fetch_horizons.py`
- Post-process (colour, levels, deconvolution, wavelets, deringing, local contrast; manual or auto):
  `uv run derot process <images|folders> [--recipe auto|punchy|gentle|saturn-belts|jupiter-detail|my.json] [--png]`
  → `<name>_proc.tif` + `.process.json`; `--format tif|png|jpg` (or several: `tif,jpg`), `--out DIR`;
  `--finish NAME|file.json` adds a saved finish preset (Process → Finish);
  screenshot: `DEROT_SNAPSHOT_TAB=process DEROT_SNAPSHOT_FINISH=1|2|3` with the launch arguments `-recipeGroup Finish`
- Frame selection on derotate: `--exclude 2003_4 --include ... --min-sharpness 0.5 --all` (stored in derot.toml `[derotate]`)
- Rebuild the NASA reference palettes (rarely): `uv run python scripts/build_palettes.py`
- Session analysis + recommendation: `uv run derot analyze <folders> [--out DIR] [--family F] [--night D]`,
  `uv run derot recommend <folders>`, `uv run derot derotate <folder> --preset recommended`, `uv run derot rate <result> 1-5`
  (use `--out out/recommend` for testdata/, which is read-only)
- RGB: `uv run derot align-rgb <folder> [--out DIR]` (aligned `_rgb.tif` copies); derotation aligns each stack by default (`--no-align-rgb`)
- Rolling series (unprocessed, `rolling-N5/raw` + `/conv`): `uv run derot derotate <folder> --rolling 5 [--step 1]`;
  then `uv run derot process <folder>/derotated/rolling-N5/raw` and
  `uv run derot animate <that folder> [--fps 8] [--reverse] [--formats gif,apng,webp]`; night presets `rolling-5`, `rolling-5-anim`
- Phase 6 ingest (PIPP replacement): `uv run derot ingest <captures|folders> [--crop N] [--bayer RGGB] [--ser] [--out DIR] [--workers 4]`
  → `<capture folder>/stacks/ingest/<capture>.ingest.json` (+ cropped SER with timestamps); `derot info` reads AVI too
- Phase 6 grading (AS!3 analysis): `uv run derot grade <captures|folders> [--keep 25%|12.5%|800] [--noise-robust 6] [--out DIR]` → `<capture>.grade.json`;
  keep rules in recommend_rules.yaml `stack:` (`keep_pct` any %, or a fixed `keep_frames`)
- Phase 6 stacking (PIPP + AS!3 replacement): `uv run derot stack <captures|folders> [--keep 25%|12.5%|N] [--ap-size N] [--drizzle 1.5] [--no-conv] [--conv-blend 0-100] [--workers 4]`
  → `<capture folder>/stacks/AS_P<pct>/` (or `AS_F<n>/` for a frame count) `<mid UT>-<Planet>_lapl<k>_ap<n>[_conv].tif` + `.stack.json`;
  frame work on threads (`DEROT_THREADS`, default all cores, shared between `--workers`);
  whole night from captures: `uv run derot night <folder> --preset stack-and-derotate` (or `stack-only`);
  compare with AS!3: `uv run python scripts/compare_stacks.py <ours.tif> <as3.tif> --out out/compare/x.png`
- Link ASICap captures + their PIPP/AS!3 results into testdata (symlinks): `uv run python scripts/link_captures.py ~/ASICAP/Saturn/2026-11-27Z/<capture>.AVI ...`
- Recommender validation report: `uv run python scripts/recommend_report.py` → docs/validation/recommend.md
- Whole night: `uv run derot night <night folder> [--preset series-20m|single-mid|winjupos-like|measure-only] [--outputs raw,preview] [--dry-run]`
- Local service for native/browser UIs: `uv run derot serve [--port 0] [--parent-stdin]` (prints a JSON handshake, localhost + token)
- Dev build of the app (spawns `uv run derot serve` in this repo): `cd native/AlachAstroMac && ./build_app.sh`, then
  `open .build/AlachAstroMac.app --args <session folder>`; end-to-end check on a scratch copy:
  `DEROT_SELFTEST=1 .build/AlachAstroMac.app/Contents/MacOS/AlachAstroMac out/<copy>`; design + status in docs/design/native-ui.md
- Collimation (Phase 7a): `uv run derot collimate analyse <frames|captures|folders> [--json]`,
  `uv run derot collimate watch <folder>`; in the app: Collimate tab (watched folder or simulator)
- Collimation live checks: `DEROT_SNAPSHOT_TAB=collimate DEROT_SNAPSHOT_LIVE=ASICap|simulator [DEROT_SNAPSHOT_RUN=1]` on
  dist/AlachAstroSoft.app/Contents/MacOS/AlachAstroSoft (+ DEROT_SNAPSHOT=out.png, DEROT_SNAPSHOT_DELAY);
  record pushed live frames: `DEROT_COLLIMATE_RECORD=out/<dir> uv run derot serve`, attach the app with
  DEROT_SERVICE_URL + DEROT_SERVICE_TOKEN from its handshake
- Equipment (scope, camera, barlow, ADC): `uv run derot equipment list|show [setup]|use <setup>|set [--barlow 2|0] [--adc/--no-adc]`;
  camera catalog: `uv run derot equipment cameras [brand] [--find X]`;
  in the app: Settings (⌘,) and the setup menu beside the tabs; per night: derot.toml `[equipment] setup/barlow/adc`
- Camera SDKs (Capture tab; once, git-ignored): `uv run python scripts/camera_sdks.py fetch [zwo touptek playerone qhy svbony|all]`
  → `native/vendor/<vendor>/` (pinned indi-3rdparty + SHA-256, arm64; needs `brew install libusb`); `... camera_sdks.py list` shows
  which get bundled (licence cleared + driver); `./scripts/fetch_zwo_sdk.sh` = `fetch zwo`; QHY / SVBONY are downloaded by
  the app instead (`... camera_sdks.py swift` regenerates CameraSDKDownloads.swift after a pin change; network check of
  that path: `DEROT_CONTRACT_DOWNLOAD=1 DEROT_CAMERA_SDK_DIR=out/sdk-dl DEROT_SELFTEST=1 DEROT_SELFTEST_ONLY=capture` on the app binary)
- Capture checks: `DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_CAMERA=zwo|sim:planet [DEROT_SNAPSHOT_STATS=10]
  [DEROT_SNAPSHOT_EXPOSURE=5 DEROT_SNAPSHOT_GAIN=275 DEROT_SNAPSHOT_ROI=480] [DEROT_SNAPSHOT_RECORD=60 DEROT_SNAPSHOT_ROOT=out/capture-rec]`
  on the app binary (prints fps / dropped per second; records N seconds)
- ADC setup helper: Capture tab → ADC section ("Set up the ADC"; practice on the simulated planet camera);
  service `/api/adc/open|push|baseline|turned|save|close`, `GET /api/adc/state|predict`; lever log
  `adc-settings.jsonl` in Application Support; screenshot: `DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_ADC=1`
- Observing site: app Settings (⌘,) → Site, or `~/Library/Application Support/derot/config.toml` `[site] lat/lon/elevation_m`
  (`$DEROT_SITE=lat,lon[,elev]` overrides); service `GET/POST /api/site`
- Planet maps (Phase 10a): `uv run derot map <night folder> [--system II] [--proj cyl,north,south] [--res 0.25]
  [--source conv|raw] [--lon-right] [--no-grid] [--all] [--no-balance] [--no-annotate]` → `<night>/maps/<mid UT>-<Planet>_map_<system>[_north|_south].tif/.png`
  + `_coverage.png` + `.map.json` + `_annotated.png` (map and polar views: title, description, grid, degree labels); in the app: Derotate tab → Map
- Focus helper (Phase 10b): Capture tab toolbar "Focus helper" (live lucky sharpness / star HFD, focus run with
  parabola advice); self-test `DEROT_SELFTEST_ONLY=capture` drives it on the simulated focuser
- Globe (Phase 10c): `uv run derot globe <map.tif|night folder> [--lat de|deg] [--cm] [--shading limb|flat|phase]
  [--turn seen|full|none] [--frames 72] [--fps 24] [--formats webp,mp4,gif,apng] [--webp-quality 90|lossless] [--margin 0.12] [--no-balance]` → `<map>_globe.png` +
  `<map>_globe_<turn>-<fps>fps.<fmt>`; in the app: Derotate tab → Map → Show Globe (drag to turn, Export turn animation);
  screenshot: `DEROT_SNAPSHOT_TAB=derotate DEROT_SNAPSHOT_GLOBE=<map.tif> [DEROT_SNAPSHOT_GLOBE_CM=deg] [DEROT_SNAPSHOT_GLOBE_ZOOM=2] DEROT_SNAPSHOT_DELAY=14`; Combine nights sheet: `DEROT_SNAPSHOT_TAB=maps DEROT_SNAPSHOT_COMBINE=<folders,> [DEROT_SNAPSHOT_PLANET=jupiter]`
  (globe zoom: wheel / pinch / ⌘+ ⌘− ⌘0 / glass buttons, 0.5x-8x, preview only; image stages zoom from min(fit/2, 25 %) to 1600 %)
- Saturn rings (Phase 10d): `derot map` on a Saturn night also writes the ring map (`<map>_rings.tif/.png`,
  `_rings_filled.tif`, `_rings_plan.png`, `_rings_profile.png`, `.rings.json`; `--no-rings` to skip);
  `uv run derot globe <night> --rings auto|on|off`; in the app: Map stage "Ring map" / "Rings from above", globe "Rings" switch;
  process the ring map: `uv run derot process <night>/maps` (map + ring map) or `<map>_rings_filled.tif` →
  `_rings_filled_proc.tif` + PNGs, used by the globe with `--map processed`; in the app: Map → "Process rings…"
- Combine nights into one map: `uv run derot map-combine <folders> [--planet jupiter] [--coverage 99] [--max-days N]
  [--nights 03-04,03-05] [--out DIR] [--measure] [--dry-run]` → scans the nights, suggests the shortest run reaching the
  coverage, builds `<first folder>/combined/<planet>-<first>_<last>/` (links + measurement copies + derot.toml + combine.json)
  and maps it; sessions table of any map: `uv run derot map-sessions <map.json|maps folder> [--link PATTERN] [--show text|md|html]`
  → `<map>_sessions.md/.txt/.csv/.html` (also written by every `derot map`); photo links: Settings → Site or config.toml
  `[gallery] link = "https://.../#{date}-{planet}"`; in the app: Derotate tab → Map → Combine nights… / Copy sessions table
- Process a map (globe texture follows): `uv run derot process <night>/maps [--recipe ...]` or a map .tif →
  `<map>_proc.tif` + `.map.json` + PNG + polar views; `uv run derot globe <night> --map processed|original`;
  in the app: Derotate tab → Map → Process map… (Process tab in map mode), "Processed map" switch
- Venus UV + IR (V1, docs/design/venus-uvir.md): `uv run derot filters <folder> [--set 1749_0=IR] [--write]` → the filter
  of each stack (derot.toml `[filters]`, file/folder name, else suggested from the IR ghost); `--write` stores `[filters]`
  and links `<folder>/filters/UV|IR/`; `uv run derot deghost <uv folder | tagged folder> [--ir DIR] [--template auto|ir|self]`
  → `<uv folder>/deghost/` + `deghost.json` (night discovery then takes filters/ and deghost/ instead of the originals);
  colour (V2): `uv run derot compose <night | uv folder> [--ref HH:MM] [--window 30m --every 5m] [--g-ir 0.5] [--lum uv|none]
  [--source proc|derot] [--colour-glow] [--rederotate]` → `<night>/compose/<time>-Venus_UVIR[_preview].tif/.png` + compose.json
  (UV and IR derotations kept in compose/UV, compose/IR; `_proc` versions of them are used when present);
  maps (V3): `uv run derot map <night> --uvir` → UV map, IR map and `<night>/maps/<mid>-Venus_map_Clouds_UVIR.*`;
  whole night: `uv run derot night <folder> --preset venus-uvir` (stops with the suggestion table until filters are confirmed);
  in the app: Filters (Measure toolbar / Derotate → Colour), Derotate → Colour (UV + IR), Map → Map of Colour/UV/IR;
  screenshots: `DEROT_SNAPSHOT_TAB=derotate DEROT_SNAPSHOT_FILTERS=1` or `DEROT_SNAPSHOT_COLOUR=<png>`
- Frame preview of a capture (Stack → "All frames": slider, ← → / ⇧ ten, Space plays; quality or rejection per frame after
  Analyse): service `GET /api/video/info?path=`, `GET /api/video/frame?path=&index=[&centre=1]` (one white level per capture;
  the file stays open 20 s after the last request); screenshot `DEROT_SNAPSHOT_TAB=stack DEROT_SNAPSHOT_FRAME=1234`
- Tab-switch timing: `DEROT_TABBENCH=3 [DEROT_TABBENCH_TOOLBAR=1] [DEROT_TABBENCH_REBUILD=1] [DEROT_TABBENCH_BUDGET=250]
  [DEROT_TABBENCH_FIRST_BUDGET=2000]` (budgets: exit 3 when a tab's best revisit / first visit is slower; the release build
  runs it after the self-test, once more on failure) on the app binary with a
  session folder → per-switch ms, first visit vs kept (docs/design/performance.md)
- Simulation (S2): `uv run derot simulate <images|folders> [--map auto|none|PATH] [--processed] [--rings auto|map|nominal|off]
  [--compare side,overlay,swipe,blink] [--source conv|raw|both] [--lon-offset D] [--out DIR]` → `<folder>/simulated/`
  `<image>_sim.tif/.png`, `_compare_side.png`, `_compare_overlay.png`, `_compare_swipe.png`, `_compare_blink-1_5fps.webp`, `.sim.json`
  (use `--out` for testdata/, which is read-only); docs/validation/simulation.md
  service (S3): `GET /api/simulate/sources?image=`, `POST /api/simulate` (cache: Application Support/AlachAstroSoft/cache/simulate),
  `POST /api/simulate/save`, job `simulate` {paths|folder, source, compare, out_dir, options}
  reference maps: `uv run derot refmaps list|fetch <id|planet|all>|add <picture> --planet P --system S [--epoch ISO]|remove <id>`
  (Application Support/AlachAstroSoft/ReferenceMaps; network check `DEROT_REFMAPS_DOWNLOAD=1 uv run pytest tests/test_refmaps.py -k network`);
  service `GET /api/refmaps`, `POST /api/refmaps/remove`, job `refmaps-fetch`
  in the app: Simulation tab (⌘7); screenshot `DEROT_SNAPSHOT_TAB=simulation [DEROT_SNAPSHOT_SIM_OUTLINES=1] [DEROT_SNAPSHOT_SIM_MODE=side|blink|swipe|overlay]
  [DEROT_SNAPSHOT_SIM_ON=image|simulation|both] [DEROT_SNAPSHOT_SIM_ZOOM=3]`; `derot simulate ... --colour auto|map|image --outlines-on none|image|simulation|both
  --layers limb,terminator,grid,cm,lon0,rings,moons`; service `POST /api/simulate/fit-offset` (best map longitude offset)
- Session status (what each step has done for a night): service `GET /api/session/status?folder=`; Process
  simple sliders `POST /api/process/macros` (`controls.apply_macros`); `POST /api/winjupos/import`,
  `POST /api/refmaps/add`, `POST /api/night/preset/save` (service/extras_api.py)
- App self-test as CI runs it (dev app, fake camera SDKs, empty HOME): `scripts/native_selftest.sh`
- Build the app (the only build script): `./scripts/build_native_app.sh` → `dist/AlachAstroSoft.app` + zip (SwiftUI +
  embedded `derot-service`, bundle id pl.alach.alachastrosoft; Swift self-test in a clean env against the embedded service)

## Working agreements for Claude
- Before each phase, propose a short design (modules, data types, tests) and wait for an OK.
- Write the tests before or with the code. Never mark a phase done with failing tests.
- When an output disagrees with WinJUPOS, investigate which one is right (check Horizons and the
  formulas) before changing anything. WinJUPOS is a reference, not the truth.
- Keep the owner in the loop with images: save comparison PNGs to `out/compare/` for visual review.
- Small, focused commits with clear messages.

## Status
- [x] Phase 0 — Groundwork (2026-11-28; SER reader validated on synthetic files only — real ASICap SER still needed, see docs/validation/phase-0.md)
- [x] Phase 1 — Ephemerides (2026-11-28; all planets match Horizons far inside tolerance, see docs/validation/phase-1.md)
- [x] Phase 2 — Image measurement (2026-11-28; 302 frames / 9 nights, see docs/validation/phase-2.md)
- [x] Phase 3 — Image derotation (2026-11-28; parity or better vs WinJUPOS, no seams/ghosts, see docs/validation/phase-3.md)
- [x] Phase 4 — Video measurement & derotation — CLOSED, not needed (owner, 2026-12-31): the stacker's alignment points already
  remove the rotation within a capture; tested on a 180 s Jupiter SER, no gain (docs/validation/phase-4.md)
- [x] Phase 5 — Bulk & packaging (2026-11-28; `derot night`, Night tab, presets, AlachAstroSoft.app with clean-env self-test, see docs/validation/phase-5.md)
- [x] Raw + _conv pairs (2026-11-28): measure on the sharpened twin, derotate both (main + preview), see README "Recommended workflow"
- [x] Session analysis + rule-based recommendations, layers 1–2 (2026-11-28): see docs/validation/recommend.md; layer 3 (learning) only logged
- [x] Extras (2026-11-28): frame selection + sharpness scores, zoom in all previews, post-processing (Process tab, `derot process`, recipes, NASA palettes), see docs/validation/postprocess.md

- [x] Phase 6 — Capture pre-processing + lucky-imaging stacking (replace PIPP and AutoStakkert!3), 2026-11-30; see docs/validation/phase-6.md
  - [x] 6a Ingest (2026-11-30): AVI reader (ASICap's >2 GB files), ASICap log times, centre/crop/reject, `derot ingest`; see docs/validation/phase-6.md
  - [x] 6b Quality grading (2026-11-30): frame score (lapl<k> detail x edge, capture-normalised), keep rules, `derot grade`
  - [x] 6c Alignment + stacking (2026-11-30): reference, global + multi-point alignment, warp, local-sharpness weights, drizzle,
    RGB, AS!3-style raw + _conv output; Saturn stacks +2 to +15 % sharper than AS!3's (docs/validation/phase-6.md)
  - [x] 6d Whole night (2026-11-30): `derot stack`, night presets stack-and-derotate / stack-only, Stack tab in the app;
    21 AVIs (67 GB) -> derotated preview with one command in ~2.5 min
- [ ] Phase 7 — Collimation helper (GSO 8" CC primary): design docs/design/collimation.md
  - [x] 7a (2026-12-01): measure + learned response + advice, watched folder + simulator, Collimate tab, night vision;
    synthetic offsets within 0.5 % of R, 40/40 simulated rigs collimated (docs/validation/phase-7.md). Real frames still to test
  - [x] 7b (2026-12-01): live window via ScreenCaptureKit (region, follow star), `/api/collimate/push`; self-test on a fake
    capture window; real Preview window captured at ~4.4 fps, 14.4 % vs 14.42 % truth. ASICap + real star still to test
  - [x] Live without a star (2026-12-03): real ASICap window (indoors) gave false readings -> shape checks, preview
    crop, lost star clears the reading; simulator window practises the live path (11.5 % -> 2.2 %, truth 1.8 %)
  - [x] 7c Direct ZWO ASI SDK: done as Phase 8a's Collimate "Camera" source
- [ ] Phase 8 — Capture (replace ASICap): design docs/design/capture.md
  - [x] 8a (2026-12-03): ZWO SDK v1.41 arm64 via dlopen, camera controller, SimCamera, Capture tab (preview, histogram,
    controls), Collimate source "Camera" (= 7c); self-test on SimCamera. real ASI462MC 142.8 fps at 480x480 5 ms, 0 dropped (ASICap ~135), docs/validation/phase-8.md
  - [x] 8b (2026-12-03): SER recorder (pool + writer queue, UTC per frame, ASICap names, `.ser.capture.json`), limits, ROI
    follow; real ASI462MC 60 s at 480x480 / 5 ms: 8569 frames, 0 dropped, read by derot info / ingest (docs/validation/phase-8.md)
  - [x] 8c (2026-12-03): per-target presets, seeing trace, expected disc, "Highest" planet (needs a site), auto-ingest;
    self-test on SimCamera. Still to try on the sky: a real planet night captured, stacked and derotated without ASICap
- [x] Camera catalog + collimation per telescope type (2026-12-05): add cameras from the supported brands' catalog, from
  the connected camera or custom; Collimate follows the setup's scope type (Newtonian, SCT, Maksutov, CC, RC), asks for a
  setup when none, refuses refractors (docs/design/equipment.md, docs/design/collimation.md, docs/validation/equipment.md)
- [x] Equipment (2026-12-03): scopes, cameras, setups (barlow, ADC); image-scale check + measured barlow, ADC dispersion
  check, collimation obstruction check, SER header; Settings pane + setup menu (docs/design/equipment.md, docs/validation/equipment.md)
- [x] ADC setup helper (2026-12-04): live R-B meter from the camera, baseline -> rotate -> open/close advice, prediction
  from the site, lever log; simulated ADC set up to < 1 px in the self-test (docs/design/adc.md, docs/validation/phase-8.md)
- [ ] Phase 9 — Cameras beyond ZWO (ToupTek family incl. Altair, Player One, QHY, SVBONY; no DSLRs): design docs/design/cameras.md
  - [x] 9a (2026-12-05): vendor-neutral CamControl / CameraInfo / CameraError, CameraDriver + CameraRegistry (ZWO, simulator),
    settings and presets per vendor + model, camera contract checks in the self-test
  - [x] 9b (2026-12-05): scripts/camera_sdks.py (pinned fetch, arm64 thinning, licence gate, bundling + notices); ZWO
    fetched byte-identical; QHY and SVBONY wait for licence texts
  - [x] 9c (2026-12-05): ToupTek family driver (CToupcam shim, 7 brand libraries, RAW 8/16 bit MSB-aligned, ROI, binning,
    seq-gap drops), fake SDK (TestSupport/fake_toupcam.c) in the contract checks; bundled (+59 MB). Real cameras: testers
  - [x] 9d (2026-12-05): Player One driver (CPlayerOne shim, SDK 3.11.0, ZWO-like: ROI width % 4, RAW8/16, dropped count),
    fake SDK (TestSupport/fake_playerone.c); bundled (< 1 MB); release self-test 160 checks. Real cameras: testers
  - [x] 9e/9f (2026-12-05): QHY (live mode, built-in firmware) and SVBONY drivers; SDKs not bundled but downloaded by the
    app when such a camera is on USB (pinned URL + SHA-256, Application Support); fakes fake_qhy.c / fake_svbony.c. Real cameras: testers
- [ ] Phase 10 — Maps + focus (design docs/design/maps.md, docs/design/focus.md)
  - [x] 10a (2026-12-05): cylindrical + polar maps for every planet (Minnaert limb correction, night side, moons,
    Saturn rings + ring shadow masked), `derot map`, Derotate tab Map section; synthetic median error 0.25 %,
    longitudes exact (docs/validation/phase-10.md). Still to compare against a WinJUPOS map
  - [x] 10b (2026-12-05): focus helper in the Capture tab (band-pass detail / star HFD, lucky 2.5 s value, beep,
    focus run + parabola); simulator only so far
  - [x] 10c (2026-12-06): map on a 3D globe (true spheroid, limb/flat/phase shading, unseen grey), turn animations
    (full / seen swing; webp, apng, gif, mp4), `derot globe`, SceneKit globe in the Derotate tab with export;
    synthetic globe vs truth correlation > 0.99, features within 0.5 deg (docs/validation/phase-10.md)
  - [x] 10d (2026-12-06): Saturn ring map from the stacks (globe/shadow/moon masks, fill from the radial profile),
    flat ring maps (strip, plan view, profile), rings on the Python and SceneKit globes (auto for Saturn, switch);
    synthetic profile within 8 %, ring ellipse within 1.5 px (docs/validation/phase-10.md); ring-map processing
    (map mode, "Process rings…") and rings turning with the globe
- [ ] Venus UV + IR (design docs/design/venus-uvir.md)
  - [x] V1 (2026-12-07): filter tags + suggestion (`derot filters`), IR ghost removal (`derot deghost`), night discovery
    takes filters/ and deghost/; docs/validation/venus-uvir.md
  - [x] V2 (2026-12-07): UV + IR derotated to shared moments and one frame, colour mix with brightness from UV,
    `derot compose`; 2026-05-09 IR onto UV within 0.2 px (docs/validation/venus-uvir.md)
  - [x] V3 (2026-12-08): UV, IR and colour maps (`derot map --uvir`), `venus-uvir` night preset, app Filters sheet
    (table + ghost before/after), UV/IR chips, Derotate Colour section, Map of Colour/UV/IR; docs/validation/venus-uvir.md
  - [ ] V4 ghost-proof stacking + filter tag at capture (needs new captures)
- [ ] Simulation tab (design docs/design/simulation.md; ⌘7 after Process, side by side, public reference maps on demand)
  - [x] S1 (2026-12-10): `core/simulate/` + `core/maps/render3d.py` (shading split out of the globe, pictures unchanged):
    the image's measurement drives the view; phase, limb darkening, map texture, rings (ring map or nominal),
    moons and their shadows, outlines, look matching; synthetic truth + Horizons tests, 1000 px Saturn in 0.6 s
  - [x] S2 (2026-12-10): `derot simulate` + comparison sheets (side, overlay, swipe, blink); shadow transits within
    60 s of IMCCE, Europa's shadow on Jupiter 2026-01-18 within 0.7 px; ring brightness fitted on 9 Saturn nights
    (docs/validation/simulation.md)
  - [x] S3 (2026-12-10): service `GET /api/simulate/sources`, `POST /api/simulate` (cached PNGs in Application Support,
    nothing written beside the image), `POST /api/simulate/save`, job `simulate`; 480 px stack 0.36 s, cached 0.01 s
  - [x] S4 (2026-12-10): Simulation tab (⌘7; Ephemeris ⌘8, Collimate ⌘9, Fit planet ⇧⌘0): image and simulation side by
    side with one zoom, options inspector, facts, outlines, Save pictures; opens the last Measure/Derotate/Process outcome
    once per change; self-test (`DEROT_SELFTEST_ONLY=simulation`) and snapshot (`DEROT_SNAPSHOT_TAB=simulation`)
  - [x] S5 (2026-12-10): blink (hold Space), swipe (drag / arrows, horizontal switch), overlay (outlines with moon names,
    simulation blend), Save pictures with a choice of pictures; no service call when switching modes
  - [x] S6 (2026-12-10): public reference maps on request (`core/simulate/refmaps.py`, pinned catalogue `refmaps.json`, SHA-256
    at download and before use, conversion to the map convention), `derot refmaps`, auto after the night's own maps;
    Hubble OPAL Jupiter/Saturn/Uranus/Neptune pinned 2026-12-11 (conventions from their READMEs; Jupiter checked on
    2026-01-03: GRS where it is, offset +6.5 deg vs +6.2 predicted; Saturn's ~1 deg is one belt edge, not geometry)
  - [x] Maps of every planet (2026-12-12): Mercury, Venus (illustrative clouds), Mars from Solar System Scope (CC BY 4.0,
    stylised, layout checked on Olympus Mons / Kuiper / Debussy); one-filter maps (Uranus) coloured from the NASA palette,
    Uranus trusted from 8 N; download button on the Ephemeris disc (docs/validation/simulation.md)
- [x] Visual Ephemeris + event finder (design docs/design/ephemeris-visual.md; owner's answers in §9)
  - [x] E1 (2026-12-12): night planner (`core/ephem/sky.py`, `night.py`), `/api/ephem/night|moment`, `/api/observing`,
    `derot ephem --night`, Ephemeris → Planner (timeline, facts at a moment); altitudes within 0.0012 deg, twilight and
    rise/transit/set within Horizons' minute (docs/validation/ephemeris-visual.md)
  - [x] E2 (2026-12-12): disc at the moment (`core/simulate/moment.py`, `POST /api/simulate/moment`; axis up / sky / camera),
    Simulation "Moment" source + "Open in Simulation"; pixels identical to an image's simulation at that moment
  - [x] E3 (2026-12-12): Jupiter event finder (`core/ephem/events.py`: TR/SH/OC/EC, double shadows, GRS on the CM,
    hidden contacts), `derot events`, `/api/ephem/events`, Planner event list + timeline bars + notifications;
    all 28 IMCCE contacts of 4 days found and nothing else, eclipses within 8 s, 90 days in ~1.6 s
  - [x] E4 (2026-12-12): Saturn events (Mimas–Iapetus) + moons behind the rings / shadows on the rings,
    moon strip (`moon_offsets`, `/api/ephem/strip`, Planner timeline "Moons"); 250/250 IMCCE Saturn contacts
    within 39 s, nothing extra; a year of Saturn in ~9 s
  - [x] E5 (2026-12-12): Jupiter mutual events (`core/ephem/mutual.py`: moon occults / eclipses moon, PHEMU
    convention, type + peak), kinds `mutual-occultation`, `mutual-eclipse`; 59/59 IMCCE events, peaks within 15 s
    (one long partial 74 s), contacts within 50 s; 90 days in 1.2 s
  - [x] E6 (2026-12-12): season strip (`core/ephem/season.py`: transit altitude, observable hours, diameter,
    phase, B, elongation by night), `derot ephem --season`, `/api/ephem/season`, planner sidebar "Season";
    equal to the night planner and the table at the transit
- [x] AlachPlanets features in the Ephemeris (2026-12-29, docs/design/ephemeris-from-web.md): natural Saturn/Uranus/Neptune
  with the Encke gap, facts for imagers, Nights and Planets views, axis/grid/orbits/stars on the disc, Play the night,
  Save Picture, Moons timeline, whole-sky map (docs/validation/ephemeris-visual.md)
- [x] UX simplification (2026-12-12, docs/design/ux-audit.md): areas Observe / Night / Explore, one session
  with a step bar and hand-offs, guided Night Overview ("Process night"), Maps view, Simple/Advanced inspectors
  (Process macro sliders), job centre + notifications, undo in Measure/Process, Help menu, WinJUPOS import /
  own reference map / Save as preset in the app
- [x] Tester feedback (2026-12-28): Process night on video-only folders, capture ticks, Export…, stronger Sharpen + highlight
  protection (docs/validation/postprocess.md)
- [x] Frame preview (2026-12-30): Stack → "All frames", slide through any SER/AVI capture (`service/video_api.py`, `VideoPreview.swift`)
- [x] Finish tab (2026-12-28, last touch without Lightroom): tone + curve, texture / clarity, colours, frame, presets in
  Process → Finish (docs/design/finish.md, docs/validation/postprocess.md)
- [x] Retire the Qt UI (2026-11-30): SwiftUI only; `src/derot/ui`, `derot-ui`, PySide6 and the Qt build removed

## Decisions log
- 2026-11-28: Python + PySide6 + typer chosen for speed of development and mature scientific libraries.
  Native macOS on Apple Silicon is the primary target.
- 2026-11-28: Pixel convention: 0-based, origin at the centre of the top-left pixel (same as WinJUPOS XML).
- 2026-11-28: WinJUPOS binary `.ims` read for validation only; field map derived from data files
  against XML exports (docs/formats/winjupos-ims.md). Never written.
- 2026-11-28: Large test files live outside the repo and are symlinked into `testdata/` (git-ignored);
  only notes.md and the small .ims/.ims.xml files are committed.
- 2026-11-28: Ephemeris conventions follow JPL Horizons (sub-observer point without aberration,
  P from true-of-date north, De/Ds reported planetocentric with planetographic alongside).
- 2026-11-28: Satellite kernels are 1990–2040 excerpts; extend the range in kernels.py if needed.
- 2026-11-28: Orientation differs between nights: Saturn 2026-11-08 stacks are E-W mirrored, Jupiter
  2026-03-08 stacks are unmirrored but upside down (both from moons). WinJUPOS' mirror flag is set on
  both, so it is NOT a mirror indicator; derot decides orientation from moons (or derot.toml).
- 2026-11-28: UI follows the "Alach" design system (shared with alach.pl), artifact
  https://claude.ai/artifact/VVWoHEGVjPYjqyWTdTALEG: Geist, dark-first tokens (bg #121518, panel #171b1f,
  ink #e7eaec, muted #93a0a8, line #2a3036), accent `astro` teal (#33d1c1 dark / #0b7f74 light),
  chips that invert when pressed, 2px `sel` focus ring. Light theme follows the system setting.
- 2026-11-28: Measurement convention: rotation_deg = celestial north CCW from image-up + mirrored flag
  (core/measure/model.py). WinJUPOS' rotation follows the planet axis; never use it for orientation.
- 2026-11-28: Radius = physical limb from a blurred limb-darkened edge model; centre from edge points
  with the radius fixed by the session image scale. Owner's camera scale ≈ 0.155″/px (barlow ≈ 1.57×).
- 2026-11-28: Phase 2 centre criterion amended (owner approved): WinJUPOS frames are hand-placed and sit
  1–3 px off the limb, so centres are validated on synthetic truth and our own limb residuals.
- 2026-11-28: Derotation: exact orthographic body-fixed reprojection, limb-darkening correction
  (mu_out/mu_src)^k with k fitted per output, off-disc scene from sky-aligned stack with moon
  areas from the reference frame only. Default systems: Jupiter II, Saturn III.
- 2026-11-28: Phase 4 (video) put on hold by the owner; Phase 5 next. Keep the batch queue open for
  video jobs so Phase 4 slots in later.
- 2026-11-28: Packaging with PyInstaller in a separate env (.venv-build, no dev tools: astropy's hook
  breaks when pytest is present). Kernels and Geist bundled; ad-hoc signing (no Developer ID yet).
- 2026-11-28: App renamed AlachAstroSoft (window, AlachAstroSoft.app, bundle id pl.alach.alachastrosoft).
  The Python package and the CLI command stay `derot`.
- 2026-11-28: Orientation order: derot.toml → moons (≥2, or 1 tight match on a top-3 bright spot) →
  Saturn globe shadow on the rings → sunlit side; every frame votes and the whole session gets one
  orientation; a single frame overrides only with ≥2 matching moons.
- 2026-11-28: Post-processing lives in core/postprocess (ops → recipe → run). Fixed step order; every
  step manual or Auto (from noise, limb-profile seeing and SNR). Palettes are colour-by-brightness-rank
  tables from NASA true-colour images; downloaded originals stay in out/references/, only palettes.json is committed.
- 2026-11-28: Frame sharpness = DoG band-pass RMS / disc brightness, relative to the night's best;
  stacking weight = fit quality × sharpness; default selection drops < 0.5 and frames flagged for review.
- 2026-11-28: UI background work uses ui/worker.py (QThread subclass, no Qt parent, kept alive in a
  module set, gc.collect() in the GUI thread before each job). Never moveToThread worker QObjects and
  never name a signal `event` (it shadows QObject.event).
- 2026-11-28: Raw + sharpened stack pairs (owner's workflow): AS!3 `<name>.tif` + `<name>_conv.tif`
  (suffix configurable: derot.toml `[pairing] suffix`, `--conv-suffix`), paired only with identical
  dimensions (core/io/pairs.py). Measure on the _conv twin, copy the measurement to the raw stack
  (sidecar v2: `measured_on`, `pair`; time from the raw file, >1 s disagreement flags both).
  Derotation = plan_derotation (geometry from measurements only) + render (pixels); one plan
  renders raw (main `_derot.tif`) and _conv (`_derot_preview.tif` + PNG). Limb-darkening k and
  brightness gains are fitted on the raw stacks and reused for the preview. Never sharpen inside
  derotation. Missing raw -> preview only + warning; missing _conv -> main only.
- 2026-11-28: Session analysis (core/analysis) + rule-based recommender (core/recommend), layers 1–2.
  One sharpness score app-wide: sqrt(in-disc Laplacian detail x limb contrast), both / disc brightness
  (metric version 2; sidecars with v1 are re-scored). A session = one stack family, one size, one
  continuous night. Rules only in recommend_rules.yaml (defaults -> user file -> planet -> profile ->
  derot.toml [recommend]); every decision has a reason string. Window half = half_min x min(1, ref_px/D).
  Reference = weighted centre of the best-quality cluster. Recommendation output is a Preset (extended with
  reference, exclude, weights, fit_mode, moons, rings). fit_mode is recorded, not yet enforced by the
  measurer. Decisions (toggles, final settings, 1–5 ratings) go to Application Support/AlachAstroSoft/
  decisions.jsonl for layer 3; `Recommender` protocol is the seam for a learned model.
- 2026-11-28: Native app packaging: the derot service is a separate PyInstaller build (packaging/derot_service.spec,
  no Qt) embedded at Contents/Resources/derot-service; its entry must call multiprocessing.freeze_support()
  (parallel limb fits re-launch the binary). The Qt AlachAstroSoft.app stays until every tab is native.
- 2026-11-28: Architecture confirmed by the owner after weighing alternatives: SwiftUI (Liquid Glass, macOS 26)
  front end + Python core behind the local `derot serve` service. Not React/Tauri (would trade Liquid Glass
  for cross-platform reach) and no core rewrite (Rust was the only credible alternative). If Phase 4 video
  is too slow, measure first, then move only hot loops (Numba, then Rust via PyO3) with the Python results as
  the reference. Revisit only if a browser/iPad version or wide distribution becomes a goal.
- 2026-11-28: RGB alignment moved before stacking: every source stack's R/B are aligned to G (coarse whole-disc
  phase correlation, refined by per-channel edge correlation when within 1 px), using the running median over the
  7 nearest frames (single soft frames were off by up to 20+ px on Saturn 2025-11-22; real dispersion changes slowly).
  Shifts stored in sidecars (`fit.rgb_shift`); the analysis checks the spread against the zenith direction
  (parallactic angle). Process-tab RGB step stays for final touch-ups.
- 2026-11-28: Rolling batches (owner): consecutive N selected frames, step S, epoch = middle frame time (even N:
  halfway between the two middle frames), skipped frames excluded; outputs in derotated/rolling-N<n>[-s<s>]/.
  Animations (APNG/GIF/WebP via OpenCV imwriteanimation, no new dependency) only from processed frames.
- 2026-11-28: Raw twins may live in a sibling folder (owner's layout: raw/saturnConv + raw/saturnRaw). Auto-detected only
  when the sibling's name matches apart from a raw/conv-style word (a looser search grabbed unrelated folders), else
  `[pairing] raw_dir`. The session is the _conv folder: outputs, derot.toml, analysis stay there; borrowed raw folders
  are not night groups of their own.
- 2026-11-28: Limb-darkening correction = "profile" model: mu**k across the disc, and within ~3 blur widths of the limb the
  brightness-vs-mu falloff measured on each render's reference frame (blur from the outer side of the limb gradient).
  Pure mu**k up to the limb left a dark ring inside the limb on soft raw stacks (Saturn 2026-11-27: notch 3.3 -> 1.1, the
  reference frame alone 1.08); sharp synthetic truth also improved (limb error 1.9% -> 0.9%). Old model: ld_model="power".
- 2026-11-28: Local contrast (and the palette) act on the planet's surface only: globe minus Saturn's rings in front of it,
  local mean over that surface (masked blur), boost faded out over two radii toward its edges. Fixes the globe outline on
  the rings and the dark/bright rim at the limb (owner's report).
- 2026-11-29: Process additions (owner): Save image writes a new version (_proc, _proc_v2, ...; batch runs unchanged);
  "Background & glow" step (2nd-order sky gradient fit + glow = monotone median-by-distance profile outside the planet,
  faded in beyond an edge guard; moons survive the median) and "RGB balance" step (WaveSharp-like per-channel black =
  sky median, white = planet 99.5th percentile, mapped to the channels' mean span; colour auto gains then 1). Both
  opt-in, before alignment. Histogram (R/G/B/L + clipping) of the last render: GET /api/process/histogram. Hints for
  every step and control in core/postprocess/controls.py (STEP_HINTS, CONTROL_HINTS), served in /api/process/meta.
- 2026-11-29: Rolling writes derotated images only (no processing), raw stacks to rolling-N<n>/raw/ and _conv stacks to
  rolling-N<n>/conv/ (no PNG twins, so a folder holds exactly one image per batch). Animations are a separate step
  after processing (core/postprocess/animate.py; Process tab "Animation", `derot animate`): frames = newest `_proc`
  version per image, options fps and "reversed sequence at the end" (ping-pong without repeating the turning frames),
  output in <folder>/animation/. Native 100 % zoom = 1 image pixel per point (macOS Actual Size).
- 2026-11-29: Sidecars moved to `<folder>/measurements/<image>.derot.json` (owner: keep image folders clean). Older
  sidecars next to the image are still read and are removed when that image's sidecar is saved again; with `--out`
  sidecars stay flat in that folder. `measurements/` is never scanned as a night group or a raw-twin folder.
- 2026-11-29: Native app starts empty (no restored session); each tab loads the previous step's outcome when shown
  (Measure -> Derotate -> Process). Recipe tools are grouped in tabs (core/postprocess/controls.py GROUPS) for the UI
  only; the processing order stays fixed.
- 2026-11-29: Deringing also clamps steep edges on the disc (rings' shadow on the globe): luminance gradient per px >
  `edge_threshold` (default 0.12) x the planet's median brightness; belts (< 0.05) keep their sharpening. Owner's halo
  came from wavelet gains 4/3 on already-sharpened _conv stacks with deringing off.
- 2026-11-29: Animations: WebP written lossless (OpenCV's default lossy WebP: ~4 levels of error), APNG lossless, GIF
  with our own encoder (k-means palette shared by all frames, planet-weighted, changed-box frames): ~2 levels of error
  vs ~17 with OpenCV's GIF palette. Still no extra libraries.
- 2026-11-29: Auto never burns out highlights: after resolving, the full recipe is rendered and the auto white point raised
  until <= 0.01 % of planet pixels touch white in any channel (later steps push highlights past Levels).
- 2026-11-29: Deconvolution: methods RL / RL+TV (Dey et al. 2006) / Wiener; PSF auto (moon if usable) / Gaussian /
  Moffat / moon / file (core/postprocess/psf.py, deconv.py). Moon PSF: ephemeris candidates, rejections with reasons
  (Titan's disc, S/N < 15, near planet/rings), glow plane, centroid centring, wing smoothing + 0.5 sigma soft threshold,
  per channel only at S/N >= 40. Kernels are true convolutions. Derotated images: the moon PSF comes from the source
  stacks (derotation log): cut-outs reoriented to the output and co-added with the stacking weights, then made into one
  kernel. Deconvolution stays outside derotation (owner chose this over per-stack deconvolution). See
  docs/validation/deconvolution.md.
- 2026-11-29: Native start state (owner): first tab, 100 % zoom, Process starts neutral (every step off, values that
  leave the image unchanged) with Auto only on demand (opening an image never runs Auto).
- 2026-11-29: Denoise: method wavelet (original, unchanged with uniform noise and colour 0) | non-local means (OpenCV,
  strength 1 = h 2.5 sigma); noise model photon (sqrt stabilisation) | uniform; separate colour-noise reduction on
  (B-Y, R-Y). No new libraries (BM3D skipped for that reason). See docs/validation/postprocess.md.
- 2026-11-29: Owner decisions: (1) SwiftUI is the only UI. The PySide6 app (`derot-ui`, `src/derot/ui`,
  `AlachAstroSoft.app` Qt build) is retired; the Python core runs only behind `derot serve` and the CLI.
  (2) Phase 4 (video derotation) deferred. (3) New Phase 6: one tool for the whole planetary workflow —
  replace PIPP (SER/AVI ingest, debayer, centring/cropping, frame rejection, quality sort) and
  AutoStakkert!3 (frame quality grading, global + multi-point alignment, stacking, raw + _conv output with
  the same crop and AS!3-style naming so the existing pairing keeps working). Validate against PIPP and
  AS!3 outputs of the same captures from ~/ASICAP.
- 2026-11-29: Wavelets: default brightness-only sharpening (same change added to R, G, B) and edge-aware layers
  (edge-avoiding à trous, edge contrast 0.15 x planet brightness); classic B3 / per-channel still selectable;
  per-layer denoise sliders exposed. See docs/validation/postprocess.md.
- 2026-11-30: Qt UI retired (owner, 2026-11-29 decision): the SwiftUI app is `AlachAstroSoft.app` (bundle id
  pl.alach.alachastrosoft), built only by scripts/build_native_app.sh; the session chart for reports moved to
  core/analysis/chart.py (OpenCV), Geist fonts to native/AlachAstroMac/Resources/fonts (now also copied into the
  release bundle). Tests needing testdata/ or the JPL kernels skip cleanly; CI on GitHub Actions.

- 2026-11-30: Phase 6a: the owner's captures are ASICap AVI (+ .txt log), not SER. ASICap AVI > 2 GB is malformed (third part
  without its RIFF header, wrong first movi size): frames are found by walking chunks from the first movi to EOF, never by
  RIFF sizes. ASICap log times are local despite "Z": the reading matching the file name's UT stamp wins, else local is
  assumed. Frames are read with pread (memmap faulting was ~9x slower than the SSD). Ingest results go to
  <capture folder>/stacks/ingest/. Captures and PIPP/AS!3 references are symlinked into testdata/<planet>/<date>/captures/
  and references/ (git-ignored); capture notes live in docs/validation/phase-6.md (testdata/ stays read-only).
- 2026-11-30: Phase 6b: frame scores are normalised by the capture's typical brightness, not each frame's (per-frame
  normalisation ranked clouded frames' noise as detail). Ingest also rejects frames below 0.5 x the capture's clear
  flux (90th percentile): a long cloud fools a running median (Saturn 2026-11-27 1958_2 was clouded for ~3000 frames).
  Saved ingest results carry INGEST_VERSION and are made again when it changes.
- 2026-11-30: Phase 6c defaults chosen on the owner's captures against AS!3 (not on synthetic data, which did not show
  the AP gain): frame weight power 1, warp-field smoothing 1 AP spacing, brightness (not band-pass) AP matching, AP
  ~18 % of the planet's extent (12 % + 1.5x/3x grids since 2026-12-12). Stacks are named after the quality-weighted mid-time; output scaled to 70 % like AS!3.
  The _conv twin is our own gentler wavelet sharpening (AS!3's algorithm is unpublished); superseded 2026-12-04.
- 2026-11-30: Phase 6d: our stacks are measured on the RAW twin (`[pairing] measure = "raw"`, written by derot stack into each
  stacks folder): our gentle _conv made the limb model read the radius 6 % small (rim after derotation); raw is within 0.2 %
  of the ephemeris. Night presets stack-and-derotate / stack-only stack every capture first; a whole night (21 AVIs, 67 GB)
  runs in ~2.5 min.
- 2026-12-01: Phase 7 (collimation helper, concept: Star Test Bench artifact). Offsets in image axes (y down),
  fraction of the donut radius. The screw response is a similarity fitted from recorded steps (complex least squares,
  both mirror parities); two probes (A, B) are required, so camera rotation / cell clocking / extra mirrors are never
  entered and every correction refines the fit. Turns: + = clockwise seen from behind; amber = clockwise, blue =
  counter-clockwise. Owner keeps ASICap open, so live sources are a watched folder (7a) and the ASICap window via
  ScreenCaptureKit (7b); direct ZWO SDK is optional. Night vision = CIColorMatrix on the window frame view (covers
  toolbar and glass; a SwiftUI colorMultiply on the root broke the window layout). The service must never emit NaN
  in JSON (Swift's decoder rejects it): send null.
- 2026-12-01: Phase 7b: the app (not the Python service) captures the window, because only native code can use
  ScreenCaptureKit; frames go to the service as base64 8-bit grey in JSON (the service keeps JSON-only bodies), one in
  flight at a time. Regions are stored normalised to the window so they survive the stage showing a crop.
- 2026-12-03: A collimation reading must look like a defocused star (shape checks in core/collimate/measure.py); anything
  else is "not a defocused star", never an offset. Live windows are cropped to the capture program's preview (flat,
  non-black interface masked). A lost star clears the offset and advice. Practice runs through the live path via the
  app's own "Star simulator" window (the only own window live capture lists). Real frames recorded indoors stay in
  out/ (they show the owner's room), never in tests or git.
- 2026-12-03: Builds are signed with a stable identity (DEROT_SIGN_IDENTITY, else the self-signed "AlachAstroSoft Local"
  certificate in the login keychain, else ad hoc) so macOS permissions survive rebuilds; ad-hoc signatures tied the Screen
  Recording grant to one build. An app launched from a terminal/Claude borrows the parent's permission: verify grants by
  opening the app from Finder.
- 2026-12-03: Equipment lives in Application Support equipment.toml (setups = scope + camera + barlow + ADC, one active;
  derot.toml [equipment] pins one per night). Until saved, the owner's setup from the notes is used (until 2026-12-04). The nominal barlow is
  only a check (12 % tolerance): measured scales teach the real factor. The camera's colour is NOT a Bayer fallback (it
  debayered mono captures). Tests use a private DEROT_SUPPORT_DIR (tests/conftest.py). The app escapes "+" in queries.
- 2026-12-03: Phase 8 (owner): replace ASICap. Capture root stays ~/ASICAP (same layout), SER only, RAW8 default with
  RAW16 selectable. Real-time work stays in Swift (frames never cross the HTTP link); Python hears only of finished
  recordings. ZWO's SDK (MIT-style licence) is taken from INDI's copy of ZWO's binaries at a pinned commit + SHA-256
  (ZWO's site has no macOS download), libusb from Homebrew; both git-ignored, bundled in Contents/Frameworks, loaded
  with dlopen so builds and CI work without them. Every SDK call is made on the one capture thread.
- 2026-12-03: Phase 8b: our SER files are named after the UT start like ASICap's (not mid-capture); frame time = host
  arrival minus half the exposure; the sidecar `<capture>.ser.capture.json` holds every setting. Ingest needs nothing new:
  SER per-frame timestamps are its first time source.
- 2026-12-04: ADC helper (owner left the questions open): any ADC, optional typed lever value, camera only, inside the Capture
  tab. R-B by least squares with Fourier shifts on Bayer cells (phase correlation was off by up to 0.5 px with 1 % noise).
  Vectors are blue minus red in sensor px; the baseline (ADC at no correction) gives the atmosphere's axis; rotation advice
  from the axis error, its cw/ccw sense learned from the first turn. Simulator saves are never logged.
- 2026-12-04: The release "clean environment" self-test is not clean for preferences: UserDefaults go through cfprefsd by
  user, not $HOME, so it reads and writes the owner's AlachAstroSoft settings. Every capture test starts from
  CameraSettings() and restores what it changes. Choosing a smaller ROI (or a preset) after full sensor re-centres it.
- 2026-12-04: RGB shifts by least squares (`ops.ls_shift`, used by `rgb_shifts` everywhere: stacking, measure sidecars,
  derotation, align-rgb, Process Align Auto). Phase correlation missed ~2 px of dispersion on Saturn 2026-12-03 (red/blue
  fringes in our stacks; AS!3's were aligned to 0.2 px); now 0.04-0.08 px. Sidecars measured before keep their old
  `fit.rgb_shift` until the night is measured again. On that night 24 px APs (set by hand) cost ~12 % sharpness: use Auto.
- 2026-12-04: `_conv` (stack.conv_sharpen) = FFT filter on the brightness with AS!3 3.1.4's measured _conv/raw gain per
  frequency (`CONV_RESPONSE`, DC 0.82 for its levels), not the gentle wavelets (blurry, levels x1.26 next to AS!3); superseded 2026-12-08.
  Saturn 2026-12-03: sharpness 1.10-1.20x AS!3's _conv; sky noise 1.6x (glow from bad global shifts, fixed below).
- 2026-12-04: Stack global alignment (and the reference) by brightness centroid above 30 % of the planet, not phase
  correlation: on soft Saturn frames phase correlation threw 10 %+ of frames 10-4000 px off, which doubled the glow
  ("2x sky noise" vs AS!3) and dropped half the AP matches. Now glow = AS!3's, raw noise 1.1x, APs dropped 1 %.
  `StackOptions.global_align` keeps "ls" (same result, 5x slower) and "phase".

- 2026-12-04: Testers (owner chose unsigned builds, no Developer ID): nothing about the owner's machine is assumed. No equipment
  until the user adds it (`load_equipment` -> empty; `example_equipment()` for tests); a first-launch Getting Started sheet
  (equipment, capture folder, site; app menu reopens it; never in self-tests/snapshots); install guide docs/TESTERS.md
  (right-click Open / Open Anyway / xattr). The clean-env self-test starts as a new user and sets equipment up itself.
- 2026-12-04: Licence MPL-2.0 (owner; over MIT/GPL-3: file-level copyleft, fine with the closed ZWO SDK and the App Store).
  LICENSE = the standard text; pyproject `license = "MPL-2.0"`. Every build writes Contents/Resources/licenses/
  (LICENSE-AlachAstroSoft.txt + THIRD-PARTY-NOTICES.txt from scripts/third_party_notices.py over the build env + ZWO,
  libusb) and the About box copyright line.
- 2026-12-05: Phase 9 (owner): cameras from ToupTek (+ Altair, Omegon, OGMA, StarShootG, Mallincam, nncam: one driver, symbol
  prefix per brand), Player One, QHY, SVBONY in that order; no DSLR/mirrorless. Vendor SDKs are bundled in the app (arm64 slices,
  ~80 MB; offline at the telescope, no quarantined downloads), pinned from indi-3rdparty like ZWO's, each only after its licence is
  read. Colleagues test the real cameras. Capture settings and per-target presets are stored per vendor + model
  (`captureSettings.<vendor>/<model>`); ZWO and the simulator start from the pre-9a keys, other vendors from defaults.

- 2026-12-05: Phase 9c: ToupTek-family SDK calls that enumerate, open or close run on the main thread: the SDKs schedule
  USB/HID hot-plug watching on the calling thread's run loop and a worker thread's dead run loop crashed Altaircam_EnumV2.
  Frames come in RAW mode only (no SDK colour processing); 16-bit data is MSB-aligned like ZWO's (zero-padding option, else
  shifted). The Bayer pattern and bit depth are read when the camera opens (CameraInfo is updated by the device). Fake vendor
  SDKs live in native/AlachAstroMac/TestSupport and are built only for the self-test (DEROT_TOUPTEK_FAKE), never bundled.

- 2026-12-05: Phases 9e/9f (owner): QHY and SVBONY publish no redistribution terms and the owner will not ask, so their SDKs
  are never bundled: when their USB vendor id (0x1618 / 0xF266) shows up, the app downloads the vendor's library from the
  pinned indi-3rdparty URL (camera_sdks.py is the single source; CameraSDKDownloads.swift is generated from it), checks
  SHA-256 at install and before every load, and keeps it in Application Support/AlachAstroSoft/CameraSDKs. They link
  @rpath/libusb with no rpath: the app's libusb is dlopen'ed RTLD_GLOBAL first. QHY firmware is built into its SDK
  (OSXInitQHYCCDFirmwareArray), so nothing else is downloaded.

- 2026-12-05: Camera catalog (owner): nominal specs of the supported brands' planetary cameras in core/capture/camera_catalog.json;
  cameras can still be custom. A connected camera's SDK values win over the catalog (a differing saved camera is flagged).
  Collimation is driven by the active setup's scope type (core/collimate/profiles.py): profiles change words, side seen
  from, probe size, turn cap and checklist only; the response is still learned from probes. No setup -> ask to set one up;
  refractors (no obstruction) and "other" are refused with the reason.

- 2026-12-05: Phase 10 (owner approved the design): maps for every planet, not only Saturn. Map latitudes are planetographic,
  longitudes in the derotation system, increasing to the left like the disc. Samples are flattened with Minnaert
  I = I0 mu0^k mu^(k-1) (k = (p+1)/2 from each stack's own mu^p fit); weight = quality x smooth(mu) x smooth(mu0) x mu^2;
  later stacks are gain-matched to the mosaic. Polar views are resampled from the cylindrical map (east counter-clockwise
  in the north view, longitude 0 at the bottom). Synthetic map tests need phase shading (`SynthOptions.sun_shading`):
  frames shaded only by mu^ld made the gains drift 7 % per stack. The focus helper stays in Swift (no HTTP per frame):
  band-pass detail (3x3 box + spacing-2 Laplacian), since a per-pixel Laplacian was mostly noise.
- 2026-12-06: Orientation from surface motion (core/measure/motion.py), after moons and ring shadow, before the sunlit side:
  stacks minutes apart are reprojected onto each other (body-fixed, derotation's exact projection) for both half-turns;
  the half-turn that lines the surface up wins (median correlation gain >= 0.02, 70 % of pairs agree; pairs need >= 4 px
  of motion at the centre and <= 60 deg of turn). Motion cannot tell mirrored from unmirrored (that only flips latitudes):
  the mirror state comes from derot.toml or the sunlit side, else unmirrored is assumed and noted in the sidecar.
  Owner's report: Jupiter 2026-03-08 20:02-20:31 (23 stacks, no moon matched, phase too small for the sunlit side) was
  measured "unknown" at -4 deg instead of 176 deg, so derotation turned the surface the wrong way (double smear). Now 176.0.
  Derotation and maps warn when stacks have an unknown orientation.
- 2026-12-06: Phase 10c globe (owner approved): the Python renderer (core/maps/globe.py) is the reference and makes every
  exported still and animation; the app's SceneKit globe is a preview only, its export runs the Python job from the
  view on the stage. Its mesh and texture coordinates are built in Swift from the map's convention (scene = body
  (x, z, -y)), not SceneKit's sphere mapping. One set of levels (black = no light, white = p99.8 of the seen interior)
  for the still, every animation frame and the app's texture: the map's display black point clipped limb-dimmed areas
  and made the app texture far too contrasty.
- 2026-12-06: Map display colour balance (owner: "maps are blue"; the stacks were, R/G 0.82, B/G 1.08): map/polar PNGs,
  globe outputs and the app texture get grey-world gains (green kept, seen pixels within 60 deg of the equator); the
  TIFFs keep the stacks' colour, like derotation never changes colour. Gains in .map.json `display_balance`; on by default.
- 2026-12-06: Map pictures use the globe's levels (black = no light, white = p99.8 of the seen interior, maps.display_white):
  a black point at the darkest belt stretched colour differences into chocolate belts, blue zones and rainbow edges.
- 2026-12-06: Map processing (owner): maps are processed as maps (core/postprocess/mapmode.py), not as discs: the seen
  area is every planet mask (ops.fixed_mask), longitude wraps, unseen parts are filled while processing and 0 after;
  Background & glow and moons are off, black points 0. The processed map is a map again (`<map>_proc.tif` + its own
  .map.json, polar views remade) at its own colour and levels (no display balance or stretch); the globe and the
  Derotate tab use the newest processed version unless switched off. A processed globe still picture was rejected:
  the 3D view and animations come from the map.
- 2026-12-06: AlachAstroSoft accent (app + astrosoft page) changed to "Mars rust" (owner): #FF7A59 dark / #B83E1E light,
  text on it #3D1206 (dark) / white; Theme.astro, astroOnPlate, chart dots / review overlay / map coverage strip; the chart's
  altitude line moved from orange to Arctic blue. The astro and home pages keep Arctic. The focus ring (`sel`) stays teal.
  AppKit-drawn controls (switches, checkboxes, segments) ignore SwiftUI's `.tint` and the build has no actool for an
  AccentColor asset, so Theme.installAccent() exchanges NSColor.controlAccentColor for Theme.astro (+ root `.tint`).
- 2026-12-06: Astro accent changed from teal to "Arctic" (owner, with alach.pl): #8ED6FF dark / #0B6E9E light, text on it
  #06283A (dark) / white (light); Theme.astro, astroOnPlate and the image outputs (chart, review overlay, map coverage
  strip). The focus ring (`sel`) stays teal. The 2026-11-28 design-system entry's accent values are superseded.
- 2026-12-06: Phase 10d Saturn rings (owner approved the design): a ring map (radius x ring longitude from the observer
  direction, prograde) built from the same stacks as the map, beside it. Cells hidden by the globe, in its shadow, against
  the globe (C ring) or on moons are masked; unseen cells are filled from the ansa profile x a fitted azimuthal trend (no
  invented detail). Opacity comes from the profile. The globe shows rings automatically for Saturn when a ring map exists
  (`--rings`, app switch); the Python renderer is the reference (shadows), the SceneKit rings are a preview. Ring-map
  processing deferred.
- 2026-12-06: Ring-map processing + turning rings (owner): the ring map is processed in map mode (theta wraps, every cell
  seen, radius in ring rows); the globe uses the newest processed ring map with the processed map switch, at the original
  rings' brightness (so either may be processed alone). Ring longitude 0 is fixed to the night's mid CM, so the rings turn
  with the globe when dragged, spun or animated (they were fixed to the view).
- 2026-12-06: Venus (owner asked for 2026 Venus maps): UV cloud tops get their own longitude system "Clouds" (4.0-day
  retrograde solid body, W = 160.20 - 90.0 d), Venus' default for derotation and maps; IAU stays selectable and is the
  one checked against Horizons. Round planets with no rings/belts/moons (Venus, Mercury) take their orientation from the
  lit side: bright-limb direction refined by the light centroid, the session votes, mirror from derot.toml else assumed
  unmirrored (it cannot be seen). One map per night only: the clouds change within days. See docs/validation/phase-10.md.
- 2026-12-06: Globe turn animations write lossy WebP at quality 90 by default (owner): ~10x smaller than lossless (Jupiter
  288 frames at 600 px: 43.5 -> 4.2 MB) at ~1 level of mean error, no visible change at 2x; 80 softens festoons.
  `--webp-quality 1-100|lossless`, service `webp_quality`, app picker (Lossless/95/90/80). Rolling/processed animations
  (core/postprocess/animate.py callers other than the globe) stay lossless. Smooth turns need about 1 deg per frame
  (360 frames at 30 fps); the 72-frame default steps visibly at 600 px (owner kept the defaults).
- 2026-12-06: Globe exports leave more room around the planet (owner): `GlobeView.margin` = empty space each side as a
  fraction of the width (the globe, or Saturn's rings when shown). Exports (CLI `--margin`, service `margin`, app
  "Space around" Tight/Normal/Wide = 0.04/0.12/0.2) default to 0.12; internal renders (polar views, ring plan) keep 0.04.
  APNG has no lossy mode: lossless level 9 is only 5 % smaller than level 6 at 6x the time (Jupiter 288 frames at
  600 px: 56.9 vs 54.3 MB); fewer bits per channel before saving cut it to 29.4 MB (6 bits, error ~1) / 19.6 MB (5 bits).
- 2026-12-06: Annotated map pictures (owner, after an example sheet they liked): `derot map` and processed maps also write
  `<map>_annotated.png`, `_north_annotated.png`, `_south_annotated.png` (core/maps/sheet.py): dark sheet, title (planet,
  projection, system), time span + images + longitude coverage, grid (10 deg longitude / 10-20 deg latitude) with degree
  labels on every side, caption (system and direction, planetographic latitudes, projection); polar views with latitude
  circles labelled on the 180 deg meridian and longitudes round the rim; the map is cropped to the seen latitudes. No
  observation table (owner). Text by Pillow (new core dependency, owner's choice) in Geist, bundled in
  src/derot/resources/fonts (SIL OFL) and in the service build. The plain PNGs stay as they were (globe, processing).
- 2026-12-06: Combine nights (owner, after making the Jupiter/Saturn season maps by hand): `derot map-combine` and the app's
  "Combine nights…" (core/maps/combine.py). A night = one stack group (folder + family); folders whose stacks span several
  nights (earlier hand-made combinations) and `combine.json` folders are skipped, and the same captures found twice are kept
  once. Coverage per night comes from the stack times and the ephemeris (the map's own weight, at 0 and +-20 deg latitude),
  not from built maps: a season scans in seconds and lands within 1-2 % below the real maps. Suggestion = the shortest run
  of consecutive nights (by date) reaching the target (default 99 %); ties: more coverage, then more stacks; every night in
  the run is used. Each night is selected on its own (its derot.toml, sharpness relative to that night); the combined
  derot.toml lists what was left out with min_sharpness 0, since seeing and scale differ between nights. The combined
  folder holds symlinks + copies of the sidecars, never changes the nights' folders, and is refreshed in place.
  Sessions tables (core/maps/sessions_table.py, English only, owner): nights grouped by 8 h gaps, dated by their first stack (UT);
  columns Night / Stacks / UT / Longitudes (/ Photo when `[gallery] link` is set; empty by default so testers never link
  to the owner's site); HTML with inline styles on every cell (forum editors drop <style>); the app copies HTML + text to
  the clipboard. Map pictures (`_map_`, `_globe`) are never taken for stacks (pairs.DERIVED_MARKERS).
- 2026-12-07: Annotated maps, second look (owner, after mockups): header with the planet in the accent and a facts line
  (span, nights, stacks, coverage); grid antialiased and inked by the ground under it (dark on bright, light on dark),
  main lines solid at the labelled 30/20 deg, sub lines dashed every 5 deg, equator in the accent; labels only outside the
  map (none on polar views); unseen parts fade into the sheet; footer brand "Alach" white + "AstroSoft" accent. The
  cylindrical map's right margin names belts and zones found from the latitude profile (core/maps/features.py, nominal
  latitudes approximate). In-map feature labels (GRS, barges, festoons) were tried and dropped by the owner.

- 2026-12-07: Venus UV + IR, V1 (owner: UV/IR tagged by suggestion + confirmation, colour R=IR, G=IR/2+UV/2, B=L=UV; IR gets
  normal processing only). The ghost in UV stacks is IR light leaking through the UV filter, shifted by atmospheric
  dispersion (2026-05-09: fitted offsets track the predicted UV-IR dispersion, corr 0.999). It is removed by fitting the
  UV stack as two copies of the nearest IR stack (planet + ghost) plus a wider UV halo and sky; only the ghost copy is
  subtracted. A "light beside the disc is round" criterion was tried first and failed: the gibbous disc's terminator
  side falls off faster, so it over-subtracted there. The UV stack itself is the template only when a night has no IR.
  Filter suggestion per night: shape groups; UV group by evidence = (signed ghost fitted one way minus the other) / 0.1
  + doublings of the median ghost score (each alone failed on some nights); then every IR-group stack is fitted with the
  group's central stack (overlapping early-evening ghosts). Stacks of the whole season are never pooled: thresholds are
  per night. Originals never change: filters/<TAG>/ holds links + sidecar copies, deghost/ cleaned copies (refused fits
  linked unchanged). File-name times skip placeholder dates (PIPP's `0001-01-01-0000_0-` prefix).
- 2026-12-07: Stacking keeps any share of frames (owner): one parser (`quality.parse_keep`: "25%", "12.5%", "800") for the CLI,
  service, night presets (`stack_keep`, also a bare number in derot.toml) and rules (`keep_pct` any %, or `keep_frames`);
  folders like AS!3: `AS_P<pct>` (whole numbers as before, else up to 2 decimals, never AS_P0) or `AS_F<n>` for a frame count.
  Stack tab: Rules / Percent / Frames with quick values and the frames it keeps.
- 2026-12-07: Faster stacking without changing a byte (owner): per-frame work of ingest, grading and stacking runs on threads
  (core/stack/parallel.py: OpenCV/NumPy release the GIL; frames read in one thread, results in frame order, sums made in
  that order, bounded read-ahead), so outputs are identical for any thread count (tests compare bytes). Only the frames
  needed are read (the stack pass used to crop and debayer every used frame). The app's Stack job stacks captures in
  parallel processes like `derot stack`; `DEROT_THREADS` per capture = cores / parallel captures.
- 2026-12-07: The tab switcher follows the window's width (labels -> symbols -> pop-up menu): in the toolbar it was pushed
  into the ">>" overflow and vanished even at 1320 px with the sidebar and inspector open. Minimum window 900 x 600.
- 2026-12-07: Venus colour, V2 (owner: brightness from UV, processed versions preferred). UV and IR share a frame by
  derotating both with one output size and one scale (`DerotateOptions.scale_px_per_arcsec`), not by registering images;
  a limb phase correlation only nudges IR (> 1 px refused; since 2026-12-08 lit limb only, > 1 px skipped with a note). "mid" lies in the span both filters cover. Each filter is
  levelled to sky 0 / disc p99.5 = 1 before the mix. Brightness = UV by scaling RGB so linear Rec. 709 Y = UV (not Lab
  L, which works on gamma values and shifts the dim limb's hue). The glow beyond the limb fades to grey by 1.15 R (IR's
  wider halo turned it orange); blurring UV to IR's sharpness was tried and dropped (the difference is in the wings).
  Folders split by `derot filters --write` and `deghost/` now carry the parent's whole derot.toml minus `[filters]`
  (a file with only `[pairing]` hid planet, orientation and site, since the nearest derot.toml wins).
- 2026-12-08: Venus V3. The colour map mixes a UV map and an IR map made from all of each filter's stacks (same grid), not
  a map of the colour images: more coverage, each filter levelled once (white = p99.5 of its seen map, black 0). UV-only
  areas are grey UV, IR-only areas blank (UV gives the brightness); no grey-world display balance on it. The venus-uvir
  preset never takes unconfirmed filters: it reports the suggestion table (`needs-filters` event) and stops for that
  folder. `run_map` was split into build + `write_map` so mixed maps share the writer. The self-test session now holds a
  synthetic Venus night (venus/AS_P25), so the combine-nights check is pinned to Jupiter.
- 2026-12-08: Venus ghost fit beside the planet only (owner: the ghost was left on 2026-06-19): the IR planet's outline
  (blurred 3 px, down to 2 % of its brightness) gets no weight, since UV and IR differ for real inside the disc and the
  planet steered the ghost into a soft blob that left a dark crescent. `amp` = ghost / the planet's level inside the disc
  with the ghost taken off. Raw + `_conv` pairs clean better than `_conv` only (AS!3 clips ~21 % of the sky at 0).
  The filter suggestion keeps the old weighting (`outside_only=False`): an overlapping ghost is evidence there.
  The removal fit runs twice (whole image, then beside the planet from there, halo width held): one pass beside the
  planet wandered to the evaluation limit (~30 s a stack).
- 2026-12-08: `_conv` (stack.conv_sharpen) = AS!3's fixed 5x5 kernel (`CONV_KERNEL`, 1/5 x [60 centre, -1/-2 inner ring,
  -2/-3 outer ring], sum 0.8) on every channel, edges replicated; found by a least-squares fit to AS!3's raw/_conv pairs
  (same kernel on Saturn, Uranus, Jupiter nights; AS!3's own raw -> its _conv within 12/65535), not from AS!3's files.
  Replaces the 2026-12-04 FFT response filter. `--conv-blend %` = AS!3's "Blend RAW in" (default 0).

- 2026-12-08: App responsiveness (owner: "slow, long delay between switching tabs"; docs/design/performance.md). A profile of
  tab switching found ~1.4 s of main-thread work per switch: ~68 % SwiftUI laying out slider tick marks (on macOS 26
  `Slider(value:in:step:)` draws one mark per step: Derotate's reference slider had 1001, Capture's Gain 601), the rest
  rebuilding the tab's split view and bridged toolbar. Never give a system Slider a `step:`; use `SteppedSlider` (Shell.swift).
  Each tab now lives in its own NSHostingController (TabRoot), made on its first visit and kept; a switch swaps the window's
  content controller; its `sceneBridgingOptions` go off on the tab leaving and on again on the one coming in (a kept
  controller does not re-send its toolbar and title otherwise). A tab out of the window gets no keys and its `.task`s stop
  as before. Revisits 150-230 ms (were 1.2-4.3 s, growing with uptime). The service was not the bottleneck (1-90 ms per
  request, also during a job).
- 2026-12-09: Tab loads run once (performance plan step 3): a kept tab's `.task`s still run whenever it comes back, so every
  load checks first (Venus status once per folder, Collimate on an equipment revision, ADC prediction per target/setup or
  5 min, map version after a Process save, Process's derotated/ once per folder). Revisits send no requests.
- 2026-12-12: Performance steps 4–6 (docs/design/performance.md). Capture: live values in `CaptureLive`, set only on
  change (counters 5 Hz, preview per new frame), read only by leaf views (app CPU ~115 % -> ~60 % on the simulator).
  Service: frame size from the header; folder pairing and preview PNGs cached and keyed by the files' mtime + size
  (folder entries, siblings, twin folders, sidecars), never by time; Process drags at the stage's size. The release
  build fails when a tab's best revisit exceeds 250 ms (`DEROT_TABBENCH_BUDGET`, one retry).
- 2026-12-12: Stack APs (owner, after comparing with AS!3's overlapping AP sizes): auto size ~12 % of the planet's extent
  (was 18 %) plus 1.5x and 3x grids like AS!3's "double AP grid", matched largest first (each smaller size refines the
  field of the larger; "blend" in one kernel lost detail). High-quality Jupiter/Saturn SERs (split-half test): +1-3 % fine
  detail, fewer failed matches; ~2.5x stacking time. Stack tab overlay: one shade per size. docs/validation/phase-6.md.
- 2026-12-12: UX simplification (docs/design/ux-audit.md, all phases). Nine equal tabs became three areas
  (Observe: Camera, Collimate; Night: Overview, Stack, Measure, Derotate, Process; Explore: Maps, Simulation,
  Ephemeris); the toolbar shows the areas, the step bar under it the night's steps. `AppTab` order = ⌘ digits;
  the self-test and snapshots name views by `AppTab.key` ("capture" for Camera, "night" for Overview). One night
  is the session (⌘O); steps load their part once per session and say so in a hand-off banner with Undo. The
  Night Overview is the front door: captures -> "stack-and-derotate", stacks -> "recommended", plus Process Auto
  (`postprocess: "auto"` on the night job, results per group returned). Maps left Derotate's inspector for their
  own view with their own stage (`mapCamera`, `mapImage`), so a map never replaces Derotate's result. Inspectors
  are Simple by default (`advanced.<tab>` in UserDefaults). Process Simple = Auto + five macro sliders applied by
  the service to Auto's recipe (identity at the defaults). Every service job registers with `JobCenter` (toolbar
  activity, Dock badge, notification after 20 s in the background; none in automated runs).
- 2026-12-12: Colour (owner: "red color is overused and is very distracting"; docs/design/ux-audit-2.md). The accent in
  use is Mars rust (#FF7A59 / #B83E1E); the Arctic 2026-12-06 entry above is the older one. The accent is now only for
  a view's primary action (`alachTint()` on a prominent button), the current selection (current step, selected
  camera/setup, keep band, reference window) and drop targets; focus stays `Theme.sel` teal. Ordinary controls are
  neutral graphite `Theme.control` (#8C979F / #5F6A72): `installAccent()` swaps that into controlAccentColor and each
  tab root has `.controlTint()`; plain `.glass` buttons get `.tint(nil)` (clear glass). Warnings: calmer amber
  `Theme.run` #E2B65C / #8A5A00; red `Theme.err` only for errors and destructive actions (Record is no longer red; the
  recording HUD keeps its pulsing red dot). Status "good/done" is ink, data marks in app charts are ink. Image outputs
  (maps, chart, coverage strip) keep the rust accent. Follow-ups (owner: "do all"): photo overlays pale Arctic
  (`astroOnPlate` #8ED6FF) with moons in `skyInk`; one accented action per view; Collimate has Simple/Advanced
  (`advanced.collimate`); Night Overview lists each step's state. Accent hue: rust kept after an Arctic trial (owner, 2026-12-12).
- 2026-12-12: Layout (owner): the middle area is called "Develop" (was "Night"; code keeps `AppArea.process`). Every view
  has the second row under the toolbar (StepBar, centred): Develop's steps with their state, or the views of Observe /
  Explore with a short description; the toolbar keeps only the area switcher. One sidebar and inspector width on every
  view (`Columns`, `.sidebarColumn()`, `.inspectorColumn()`). Process has no Simple/Advanced: tabs Auto / Clean /
  Sharpen / Tone / Colour, with a line between tools that are off. Develop's first view is "Session" (was Overview); every step shows a subtitle (its state, else what it does).
- 2026-12-12: Visual Ephemeris + event finder (owner): observation planning comes into scope for one planet's night and
  its events (CLAUDE.md "out of scope" otherwise unchanged). Night = local mean noon to noon at the site; altitudes airless;
  Sun/planet rise and set at -0.8333 / -0.5667 deg (sea level), twilight = the Sun's centre at -6/-12/-18. Limits in
  config.toml `[observing]` (Sun < -12, planet > 20; Venus and Mercury Sun < 0, imaged in twilight). Shadows = umbra;
  event times = centre on the limb (IMCCE's convention), 1 min is enough; disc axis up by default; double shadow transits
  notified; ring occultations and mutual events in scope; notifications instead of .ics; local time beside UT. GRS
  longitude: Settings value seeded from Sky & Telescope's published L2 + drift, "Set from a map" on the owner's own
  maps, never downloaded (no source states reuse terms). The satellite-kernel segment wrapper takes time arrays spanning
  several segments (event scans need it).
- 2026-12-13: Ephemeris planner layout (owner approved docs/design/ephemeris-audit.md): verdict first ("9.7 h observable" /
  "Not observable this night" in amber, with the window or the reason), the night's times on one line (local beside UT);
  on a night with nothing observable the moment goes to the highest point in darkness, else twilight, never daylight,
  and a badge on the disc flags a poor moment. Sidebar: night, events, season (next observable night), limits last.
  Inspector: the moment ("At hh:mm UT"), sky, next events, CM, moons, disc folded. Event marks on the timeline are named.
- 2026-12-13: A Jupiter map from another date (Hubble OPAL, System III) is turned so the GRS stays where the GRS setting
  puts it: (its system's rate − System II's + the GRS drift) × days since the map's mid time; an offset set by hand or
  fitted replaces it. Without it the 2025-12-11 map drew the GRS ~30° off on 2026-03-09. Sharpening in Process fades
  out inside the limb over 6 × PSF sigma + 0.6 × wavelet boost (was a fixed 0.95-0.99 R that left a second edge).
- 2026-12-13: Ephemeris disc live globe (owner): while the zoom or moment differs from the shown picture, the app draws a
  SceneKit globe from the moment reply's `globe` (texture, body -> picture matrix, spin, Sun, map shift; core/simulate/live.py)
  and the service's picture replaces it when it arrives. The picture stays the reference (moons, shadows, exact shading).
- 2026-12-28: Tester feedback. The app's Process night never stacked: it passed the (empty) groups it had found, so
  `process_night` skipped stacking and video-only folders were refused. Presets with `stack` now always find their groups after
  stacking (min 1 stack, any span); with nothing to derotate each stack is processed itself. Captures have ticks
  (`SessionStore.unticked`, shared by Stack and Session; opening one SER/AVI ticks only that one); the job's `captures`
  reuses stacks newer than their capture (app only, the CLI always stacks). Export… (⇧⌘E, `/api/process/export`): TIFF/PNG 16 bit,
  JPEG q95, `_export` names are never taken for stacks. Sharpening: Auto gains follow S/N up to 2.6x on clean stacks,
  Sharpen to 300 %, highlight roll-off, contrast around the planet's median on brightness only, recipe `punchy`.
- 2026-12-28: Finish tab (owner: "all three stages"): a sixth Process tab, steps `finish_tone`, `finish_detail`, `finish_colour`,
  `frame` run last. Taste stays apart from measurement: Auto, recipes and the simple sliders never touch them
  (`keepingFinish` in ProcessStore). `frame` changes the size, so it runs outside `apply()` (run.py, service `framed`),
  is skipped on maps, and writes the framed `_proc` its own measurement; an unframed save removes that one again.
- 2026-12-28: Save and Apply to folder take a format (TIFF + PNG as before, TIFF, PNG, JPEG) and a folder (owner), set above the
  Save button and remembered. Beside the image: with settings file and framed measurement; a chosen folder gets pictures
  only. Maps always stay TIFFs in maps/. Save never reuses a name taken in any format; a repeated Apply also refreshes the
  same picture's other formats, so no twin goes stale. Export… stays for one file under a name of its own.
- 2026-12-29: AlachPlanets (alach.pl/planets) features moved into the app natively (owner: all five steps; Mars' moons and
  .ics left out), no web view. The Python core gives every number (facts.py, ahead.py, overlays.py), Swift only draws; stars
  and the sky map are the exception (a catalogue plus mean sidereal time, for looks, not measurement). Below zoom 0.25 the
  same picture is shown smaller. The verdict's best time is `plan.best`, the one the Nights rows show. UT stays first with
  local under it: the page's UT/Local switch was not taken over.
- 2026-12-29: Ephemeris planner cut off at 1320 pt (owner): a split view adds the sidebar's width to the middle column's minimum a second
  time, so the view asked for 1416 pt and was centred in the window. The middle column gives no minimum (`minWidth: 0`), the
  facts panel closes below 1200 pt (toolbar button). Measure with `DEROT_SNAPSHOT_FRAMES=1` (prints what each view asks for).
- 2026-12-31: Phase 4 closed as not needed (owner). Same frames of a 180 s Jupiter SER (~6 px of rotation) stacked whole vs in
  3 x 60 s derotated pieces: detail 0.97-1.00x, while the pieces without derotation lost up to 22 %. The APs follow the
  surface. Untested: captures over 3 min, poor seeing, best frames pooled across captures (docs/validation/phase-4.md).
- 2026-12-31: Auto denoise = non-local means at a fixed 1.0 (was wavelet, 0.6-0.95 by S/N; owner). Split halves of ten nights:
  error 0.77 vs 0.90 of no denoising, real 2-8 px detail kept 99 % vs 95 %; its smoothing already follows the measured noise,
  so no S/N rule. Wavelet stays selectable with its old Auto strength; saved recipes keep their method. No Mars or own-stacker
  stacks tested. Repeat with `scripts/compare_denoise.py` (docs/validation/postprocess.md).
