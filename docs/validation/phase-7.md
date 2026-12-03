# Phase 7a - collimation helper (watched folder + simulator)

Design: [docs/design/collimation.md](../design/collimation.md). Concept: the Star Test Bench artifact.

## What was built

- `core/collimate/`: `measure` (donut reading), `calibrate` (response fit, parity included),
  `solve` (screw turns, Σ = 0), `session` (segments, averaging, guide, log), `sources` (frames from
  PNG/TIFF/FITS/JPG/BMP, short SER/AVI, folder watcher), `synth` (renderer + hidden-rig simulator).
- `derot collimate analyse <frames|folders> [--json]`, `derot collimate watch <folder>`.
- `/api/collimate/*` (service), Collimate tab (⌘7) with live stage overlay, offset HUD, cell
  diagram, calibration steps, convergence chart, manual turn entry, undo, night-vision mode.

## Measurement accuracy (synthetic truth, `tests/test_collimate.py`)

Seven donuts (radius 45-250 px, 3 or 4 vanes up to 5 px, blur up to 3 px, noise up to 120 counts,
a 40 % coma-like brightness tilt, a 1936 x 1096 full frame): offset within **0.5 % of R** in both
axes (the concept's 15 %-right case: 15.00 %), radius within 1 %, obstruction within 1.5 points.
Also checked: 8-bit RGB, an unbalanced Bayer mosaic, FITS row order, off-axis and saturation warnings,
and that empty / in-focus / unresolved frames say why. 11-28 ms per frame.

## Calibration and convergence

- Two probes recover the hidden rig exactly (12 random rigs: gain, rotation, mirror parity), and
  the advised turns null the offset with Σ turns = 0.
- Simulated sessions with seeing (1.2 % per frame), star drift, blur jitter, and a person who turns
  with 10 % scale error and 5° of slop: **40 of 40 rigs end below 3 %**, median 2 corrections.
- The app's self-test drives the same loop through the UI store against the embedded service.

## Findings worth knowing at the telescope

- A 1/16 turn moves the shadow by roughly gain/16 (simulator: 4-9 % of R); the final corrections
  are a few degrees of screw rotation, so the advice shows degrees as well as fractions.
- The response is learned, not assumed: camera rotation, cell clocking, a barlow or a diagonal
  never need to be entered. Every applied correction refines the fit.
- Not yet validated on real frames from the owner's telescope. First real session: save ASICap
  snapshots into a watched folder; the session log (`<folder>/collimation/*.collimate.json`) keeps
  every reading and turn for review.

# Phase 7b - live window (ScreenCaptureKit), 2026-12-01

- Collimate tab → Live window…: lists other apps' windows (ASICap, ASIStudio, FireCapture, SharpCap
  first), streams the chosen one at 5 fps; Select region (drag around the star), Whole window,
  Follow the star.
- Service: source `stream`, `POST /api/collimate/push` (8-bit grey, base64); readings skip the
  display-level and off-axis warnings.
- Tests: `test_service_stream_push` (a clipped 8-bit display of a donut: offset within 0.6 % of R,
  no level warnings). App self-test, through the same grey conversion as the stream: a fake
  capture-program window with bright labels and title text around the star measures 15.0 %
  (truth 15 %) on the whole window and on a region crop; frames are binned to at most 900 px.
- Real window (2026-12-01, release build, Screen Recording allowed): a synthetic donut (truth
  -12 %, +8 % = 14.42 % down-left, radius 150 px) open in Preview ("Podgląd") captured as a whole
  window, toolbar included: 110 frames in ~25 s (~4.4 fps), **14.4 % down-left**, ±0.0 % (still
  image). Screenshot: out/compare/collimate-live.png. Still to do: ASICap with a real star.

## Not done

7c direct ZWO SDK (optional: the owner keeps ASICap open).
