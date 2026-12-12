# App responsiveness: audit and plan (2026-12-08)

Owner's report: the app feels slow and unresponsive, and switching tabs takes a long time.

## How it was measured
- The running release app (0.13.1) was sampled with `sample` (1 ms) for 25 s while switching
  Measure → Derotate → Capture → Stack → Measure → Derotate → Process (about 9 switches).
- The light service calls each tab makes when it appears were timed with curl against `derot serve`
  on a real night (Saturn 2026-11-08, 59 files), with no job running and with one running.

## Findings

### 1. Slider tick marks take most of the time (the main cause)
Main thread: 20.8 s sampled, 8.0 s idle, **12.8 s busy for ~9 tab switches** (about 1.4 s each). Of that
busy time **8.7 s (~68 %) is in SwiftUI's `SliderMarkLabels.LabelLayout`**, the layout of a slider's
tick marks. On macOS 26 `Slider(value:in:step:)` gives the slider one tick mark per step, and the
layout cost grows faster than the number of marks:

| Slider | Marks |
|---|---|
| Derotate → reference (`step: 0.001`, DerotateView.swift:733) | 1001 |
| Capture → Gain (`0…600, step: 1`, CaptureView.swift:760) | 601 |
| Capture → WB red / blue (CaptureView.swift:817, 820) | 99 each |
| Capture → USB limit (CaptureView.swift:804) | 61 |
| Venus → G from IR (VenusUVIR.swift:381) | 21 |

They are laid out again every time their tab is built, so the Derotate and Capture tabs are the slow
ones. The Process tab is not affected: it already uses its own `ValueSlider`.

### 2. Every tab switch rebuilds the whole window
`RootView` (Shell.swift) uses a `switch` with `.id(tab …)`, so each switch throws away the tab's whole
`NavigationSplitView`, its sidebar list, inspector and bridged toolbar, then builds them again. The
toolbar goes through AppKit every time (`NSPerformVisuallyAtomicChange`, constraint updates). That is
about 0.4 s for each switch, with no slider work. Without the slider work the slow switch is still noticeable.

### 3. Every tab's `.task` runs again when it is shown
Because each tab is built again, the `.task` blocks run on every switch: Measure and Derotate
`uvir.refresh` (POST /api/uvir/status, which pairs the whole folder), Capture `loadPlanets` +
`watchUSB`, Ephemeris `loadDefaults`, Night `loadPresets`, Derotate map `refreshMapVersion`. Each one
is quick (0.5–40 ms; the first one after start ~40 ms), but together they make the screen change
again after it appears (status, chips, toolbar items like "Filters" appear late).

### 4. The service is not the bottleneck for tab switches
| Request | First | Again |
|---|---|---|
| GET /api/session | 15 ms | 6 ms |
| GET /api/frame | 48 ms | 5 ms |
| GET /api/preview (moons) | 90 ms | 81 ms |
| POST /api/uvir/status | 38 ms | 4.5 ms |
| POST /api/derotate/open | 7 ms | 6 ms |
| process meta, night presets, ephem defaults | < 3 ms | < 1 ms |

With an `analyse` job running, light requests stayed at 6 ms (the job releases the GIL in NumPy/OpenCV).
Weak spots that will show on big images (drizzled stacks, maps) rather than on tab switches:
- `api.frame` reads the whole image only to get its width and height.
- `pair_of` lists and pairs the whole folder for every frame / preview request.
- `preview_png` works on float64 and takes two full `np.percentile` sorts; nothing is cached, so the
  same preview (moons / edges / raw) is made again each time it is asked for.
- Process: every drag of a slider re-renders in Python and sends back a full PNG.

### 5. Smaller things on the Swift side
- `CaptureStore` polls the camera every 40 ms and sets `stats` (and `image`) even when they have not
  changed, so every view that reads them is redrawn 25 times a second while a camera is open, on any tab.
- `NSImage(data:)` decodes previews lazily on the main thread at first draw (fine at 200 KB, not at
  several MB).
- Several big view bodies (DerotateView 1196 lines, CollimateView 1065, CaptureView 895) read many
  store properties, so one change redraws large parts of the tab.

## Done (2026-12-08): steps 1 and 2

`DEROT_TABBENCH=3 AlachAstroSoft <night>` (TabBench.swift) switches through every tab three times and prints the
main-thread time per switch until the new tab is laid out and drawn; Saturn 2026-11-08, dev builds, same machine:

| Tab | Before: first visit | Before: later visits | After: first visit | After: later visits |
|---|---|---|---|---|
| Measure | 406 ms | 384 ms | 429 ms | 199 ms |
| Derotate | 4544 ms | 3262 ms | 597 ms | 231 ms |
| Capture | 761 ms | 4282 ms | 247 ms | 199 ms |
| Stack | 295 ms | 1885 ms | 282 ms | 178 ms |
| Process | 342 ms | 2162 ms | 338 ms | 203 ms |
| Night | 280 ms | 1774 ms | 256 ms | 174 ms |
| Ephemeris | 207 ms | 1300 ms | 215 ms | 153 ms |
| Collimate | 256 ms | 1181 ms | 241 ms | 191 ms |

Before, switches got slower the longer the app ran (later visits 1.2–4.3 s), which matches "the app gets slow".

- Step 1: `SteppedSlider` (Shell.swift) for the five stepped sliders: no tick marks, same snapping.
- Step 2: one `NSHostingController` per tab (`TabRoot` / `TabHost`), made on the first visit and kept; a switch
  swaps the window's content controller. A kept controller bridges its toolbar and title only when they change,
  so `sceneBridgingOptions` is turned off on the tab that leaves and on again on the one that comes in (without it
  the window kept the previous tab's toolbar and title; `DEROT_TABBENCH_TOOLBAR=1` prints them after each switch).
  That re-bridging is most of the ~150–230 ms left on a revisit (kept tabs without it: 50–130 ms).
  A tab out of the window behaves as before: its `.task`s stop and run again when it comes back (watchUSB, loads),
  it gets no keys; its view state (inspector open, scroll, zoom) now survives the switch.
- `DEROT_TABBENCH_REBUILD=1` throws each tab away before it is shown, for comparison (later visits 190–500 ms:
  the slider fix alone).

## Done (2026-12-12): steps 4–6

### Step 4 — Capture polling
`CaptureStore.pull` (40 ms) used to assign `stats` and a new `NSImage` every time, so the whole Capture tab
(toolbar, inspector, sidebar list) was redrawn 25 times a second while a camera was open, on any tab. Now the
live values sit in `CaptureLive` (its own `@Observable`) and are set only when they changed: counters (fps,
frames, dropped, temperature) at most every 0.2 s, the preview image and its analysis (histogram, peak, target,
sharpness) once per new preview frame (CGImage identity), the recording on change, `isRecording` and
`hasTarget` only when they flip. Only leaf views read them (`CaptureStage`, `RateHUD`, `CaptureNowRows`,
`CaptureMeters`, `LiveRecordingHUD`). ROI follow, the seeing trace and the focus meter run per new preview
frame. `CaptureStore.stats` keeps the latest full snapshot for code and checks (not observed). The capture
thread, the SER recorder and error reporting are unchanged.

Simulated planet camera (`DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_CAMERA=sim:planet DEROT_SNAPSHOT_STATS=26`,
480 × 480, CPU time of the app between the 5th and 25th stats line, two runs each):

| | Rate | Dropped | App CPU over 20 s |
|---|---|---|---|
| Before | 71.4 fps | 0 | 23.6 s, 21.9 s (~115 %) |
| After | 71.4 fps | 0 | 12.5 s, 11.9 s (~60 %) |

A 10 s recording during the check: 715 frames, 0 dropped. Not tried on a real camera.

### Step 5 — Service previews
- `api.frame` takes width, height and dtype from the TIFF / PNG header (`io.images.image_info`; FITS and
  palette PNGs are still read).
- `folder_pairs` is cached per folder; the entry holds what the pairing read (every file of the folder with
  mtime and size, so derot.toml, .ims.xml and stacks rewritten in place count; the sibling folders; an
  explicit `[pairing] raw_dir`; the raw-twin folders it used) and is made again when any of it differs.
- `preview_png` is an LRU (64 entries, 96 MB) keyed by path, the image's mtime + size, max size, mode and,
  with moons, the pair's sidecars (path + mtime + size); older versions of a changed file are dropped.
- `to_display` works in float32 and takes its levels from a regular subsample (~4 M values) on large images
  (small images: every value, as before).
- Process drags render at the stage's size: a power-of-2 scale from the stage's points per image pixel
  (0.5 at most, 300 px at least).
- Tests: tests/test_service_cache.py (header vs full read for 7 formats; pairing after a file added, a twin
  rewritten at another size, derot.toml changed, files removed, a twin folder appearing / changing; previews
  after the image or the sidecar changed; LRU limits; levels from the subsample).

Same requests over HTTP (in-process `derot serve`), first call / median of 5 more, ms:

| Request | Before | After |
|---|---|---|
| Saturn 2026-11-08 (16 stacks): session | 11.8 / 2.8 | 12.2 / 0.6 |
| frame | 4.0 / 2.7 | 0.5 / 0.5 |
| preview | 22.3 / 21.1 | 18.2 / 0.4 |
| preview moons | 23.6 / 23.6 | 17.3 / 0.5 |
| Moon 2026-03-29 stack, 2696 × 1504 RGB16: frame | 7.2 / 2.6 | 0.5 / 0.5 |
| preview | 366 / 318 | 208 / 1.9 |
| preview moons | 318 / 321 | 200 / 2.1 |
| Jupiter map (6 MB): preview | 48 / 43 | 38 / 0.4 |

Process drag frame on that Moon stack (gentle recipe after Auto): full size 2584 ms, scale 0.5 669 ms,
0.25 167 ms, 0.125 43 ms. Fitted into the stage it now drags at 0.25 (was 0.5).
JPEG / raw RGBA drag frames were not needed: at these sizes PNG encoding is a small part.

### Step 6 — Regression guard
`DEROT_TABBENCH_BUDGET=<ms>` checks each tab's fastest later visit (a slow slider or view costs every visit;
noise rarely hits all of them), `DEROT_TABBENCH_FIRST_BUDGET=<ms>` its first visit; the app prints
`TABBENCH OK` or `TABBENCH SLOW …` lines and exits with 3. `scripts/build_native_app.sh` runs it after the
self-test in the same clean environment (3 rounds, 250 ms / 2000 ms, one retry) and fails the build when it
stays over. Dev build on Saturn 2026-11-08 (with the test suite running alongside): best revisits 136–218 ms
(Derotate the slowest), first visits 196–413 ms.

Measurement fix (2026-12-12, after the merge): on the merged main the budget failed in another session's runs
(round 2 Ephemeris 650–675 ms, Collimate 750–850 ms, then every round-3 switch 650–1200 ms; no service requests).
The code was the same; the app was running behind other windows. About 30 s after its window stops being
visible, App Nap throttles the main run loop (reproduced by hiding the app at round 1 Night: Collimate in
round 3 754 ms), and a hidden window measures 20–40 ms slower per switch even before that. TabBench now holds a
`ProcessInfo` activity (user-initiated, latency-critical) for the whole run, and before each switch it unhides
the app and brings its window to the front if it is not visible; each round line says "(window not visible)"
if it still was. Hidden twice during the run: TABBENCH OK, best revisits 155–233 ms.

## Plan (in order; each step measured before and after with the same `sample` run)

### Step 1 — Sliders without tick marks (largest gain, small change)
- One shared `PlainSlider` (or the existing `ValueSlider` moved to a shared file) that snaps to a step
  without marks; or call `Slider(value:in:)` and round the value in the binding.
- Replace the five sliders above. The keyboard / accessibility steps stay the same.
- Check: a sample of the same switch run; `SliderMarkLabels` should be gone. Expected: Derotate and
  Capture switches from ~1.4 s to ~0.4 s.

### Step 2 — Keep tabs alive instead of rebuilding them
- Build each tab the first time it is shown and then keep it: a `ZStack` with every visited tab, the
  current one shown, the others hidden (`opacity(0)`, `allowsHitTesting(false)`, `accessibilityHidden`),
  or one shared `NavigationSplitView` whose sidebar / detail / inspector change with the tab.
- Toolbars: only the shown tab may add toolbar items (`.toolbar` only on the visible tab, or
  `toolbar(removing:)`/`.toolbarVisibility` on hidden ones). This is the delicate part, and the reason
  for the `.id(...)` workaround (the tab switcher stuck in the ">>" overflow): keep the `.id` only for
  the switcher's style, not the tab.
- Live work (camera preview, collimation, globe) must pause when its tab is hidden: drive it from
  the tab being visible, not from `onAppear` / `.task`.
- Check: switching back to a visited tab < 100 ms; self-test and TabTests pass; toolbar snapshots match.

### Step 3 — Load once, refresh when something changed (done 2026-12-09)
A kept tab's `.task`s still run each time it comes back into the window, so each load now checks
whether anything changed first:
- Venus UV/IR status (Measure, Derotate): `UvirStore.refreshIfNeeded` reads once per folder; the store's own
  jobs and the Filters sheet call `refresh`, which always reads.
- Collimate: the setup is checked again only when the equipment revision changed.
- ADC prediction: again for another target or setup, or after 5 minutes (the planet moves).
- Derotate map version: read again only after the Process tab saved something (`ProcessStore.savedGen`,
  bumped by Save image and Apply to folder).
- Process: the Derotate folder's `derotated/` is opened on its own once per folder (a folder without
  images was listed again on every visit).
- Already once: Ephemeris defaults, Night presets, Process meta, Capture planets (5 min). The hand-over
  from the previous step (`outcomeGen`) stays in the views: it is a local check with no request.

Saturn 2026-11-08, `DEROT_TABBENCH=3`: requests after the first round 0 (were ~8 per round: Venus status
x2, collimate profile, ADC prediction, process files + animation, ...). Switch times unchanged (~150–250 ms,
mostly the toolbar re-bridging); what goes away is the tab changing again after it appears.

### Step 4 — Capture polling
- Set `stats` / `image` only when the frame number changed; give the HUD its own small observable so
  the big Capture view is not redrawn 25 times a second.

### Step 5 — Service: cheap previews
- `api.frame`: image size from the file header (tifffile / cv2 header read), not the whole image.
- An LRU cache (path, mtime, mode) for `preview_png` and for the folder pairing (`folder_pairs` by
  folder + mtime).
- `to_display`: float32 and percentiles from a subsample (every 4th pixel) or a histogram.
- Process drags: render the preview at the stage's size (the view is rarely at 100 %), JPEG/raw RGBA
  for the drag frames, PNG only for the final render.
- Check with the curl timings above on a large drizzled stack and a map.

### Step 6 — Guard against regressions
- `DEROT_TABBENCH=1`: the app switches through every tab N times and prints the time from the switch
  to the next idle run loop per tab (signposts too, for Instruments). Run in the release self-test with
  a budget (e.g. < 250 ms per switch) so a slow slider or view cannot come back unnoticed.

## Not planned
- No change of architecture: SwiftUI + `derot serve` is fine; the delays are in the SwiftUI layer.
- No new libraries.
