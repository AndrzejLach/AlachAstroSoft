# Native macOS UI (SwiftUI, Liquid Glass)

Status (2026-11-30): **SwiftUI is the only UI.** The app is `AlachAstroSoft.app` (bundle id
`pl.alach.alachastrosoft`), built by `scripts/build_native_app.sh` with the Python core embedded as
`Contents/Resources/derot-service`. The PySide6 app (`derot-ui`, `src/derot/ui`, the Qt
`AlachAstroSoft.app`) was retired on 2026-11-30 (owner's decision of 2026-11-29), once all five tabs
(Night, Measure, Derotate, Process, Ephemeris) were native.

## Today

- Source: `native/AlachAstroMac` (Swift package, macOS 26). Fonts: `native/AlachAstroMac/Resources/fonts`
  (Geist, SIL OFL), copied into the bundle.
- Core: `derot serve` (local HTTP on 127.0.0.1 + token, jobs with progress and cancel); the dev build
  spawns `uv run derot serve` in the repo, the release build the embedded service.
- Self-test: `DEROT_SELFTEST=1 <app>/Contents/MacOS/AlachAstroSoft <session>`; run by the build script in a
  clean environment (empty HOME, no uv).
- Navigation (2026-12-12, docs/design/ux-audit.md): three areas in the toolbar, Observe (Camera,
  Collimate) · Night (Overview, Stack, Measure, Derotate, Process, moved through with the step bar) ·
  Explore (Maps, Simulation, Ephemeris). `AppTab` raw values give ⌘1–⌘9 and are stored (Getting
  Started's start view), so new views are appended. One night is the session (`SessionStore`,
  `GET /api/session/status`); each step opens its part of it once when shown (`take`). Every view keeps
  its own hosting controller as before; the step bar is a leaf view refreshed only when a job ends or a
  session opens (never polled).
- The rounds below record how the app got here, newest last.

## History

The sections below are the original decision record (2026-11-28) and the migration rounds. They
compare the then-current PySide6 app with the SwiftUI prototype; the Qt app no longer exists.

### Question

Can AlachAstroSoft look and feel like a native macOS 26 app, with Liquid Glass?

Short answer: **only SwiftUI or AppKit can draw the real Liquid Glass material.** Qt can get
close to an ordinary native Mac app, but not to Liquid Glass. The recommended path is a SwiftUI
shell that talks to the existing Python core through a small local service. That service also
gives the planned browser UI its API. A prototype of that path runs today (screenshots below).

### Screenshots

Same session (Saturn 2026-11-08, `saturnPiPPConv`, 16 `_conv` stacks) and same frame
(20:38:18 UT), in a 1240×780 window.

| Current PySide6 Measure tab | SwiftUI prototype, dark | SwiftUI prototype, light |
|---|---|---|
| ![Qt](img/qt-measure-current.jpg) | ![dark](img/native-swiftui-measure-dark.jpg) | ![light](img/native-swiftui-measure-light.jpg) |

The full-resolution PNGs are in `out/compare/` (`qt-measure-current.png`,
`native-swiftui-measure-dark.png`, `native-swiftui-measure-light.png`). The SwiftUI shots are real window captures
made with ScreenCaptureKit, so the glass is rendered exactly as on screen. The window was captured
inactive, which is why the sidebar text is dimmed.

What the prototype shows: a floating glass sidebar (`NavigationSplitView`), a unified toolbar
with glass button groups and a segmented tab switcher, SF Symbols, a native inspector
(`.inspector`, grouped `Form`), and floating glass HUD chips (`GlassEffectContainer` +
`.glassEffect`) over the black image stage. The same outline frame as the Qt app is drawn on
top: limb and axes in astro teal, rings and moons in run orange.

Tab switcher at any window size (2026-12-07): the switcher lives in each tab's toolbar (principal
item) beside the tab's own buttons. When they did not all fit, AppKit moved items into the toolbar's
">>" overflow menu and the switcher went with them; with the sidebar and inspector open this already
happened at 1320 px. `TabPicker` now follows the window's width (`AppModel.windowWidth`, from the
window's resize notifications): labelled segments + setup name (wide), symbol segments + setup icon
(medium), one pop-up menu + setup icon (narrow). The tab's own buttons may still go to ">>" on narrow
windows, as usual on macOS; the switcher stays. The tab view is rebuilt when the style changes (`.id`): AppKit
never brought an item back from the overflow when it got narrower (window shrunk 1800 -> 1320 px in one step).
Minimum window 900 x 600. `DEROT_TABS_STYLE=labels|symbols|menu`
forces one style for snapshots. Snapshots before/after: `out/compare/toolbar/`.

### Options

#### (a) Keep PySide6 and make it feel native

- **How:** drop the custom dark QSS for the `macos` style on native widgets, use
  `QMainWindow.setUnifiedTitleAndToolBarOnMac(True)` for a unified title bar and toolbar, and put
  an `NSVisualEffectView` behind the sidebar via pyobjc (`winId()` → `NSView`, insert a
  `.sidebar`-material effect view below it, make the Qt widget transparent). SF Symbols come from
  `NSImage(systemSymbolName:)` converted to `QIcon`, or are pre-rendered to PNGs at build time.
- **How close to Liquid Glass:** about a macOS 11–15 "vibrancy" look at best. The real Liquid
  Glass material (lensing, specular edges, morphing between shapes, the floating sidebar and
  toolbar groups) comes from SwiftUI's `glassEffect` and AppKit's `NSGlassEffectView`, which are
  composited by the system for native views. A Qt widget tree is one layer that Qt paints itself,
  so glass can only sit *behind* the whole Qt surface, never on individual controls. Qt 6 also has
  no macOS 26 style: buttons, sliders and lists stay pre-Tahoe. It would also need fragile hacks
  (transparent Qt windows over NSViews, z-order), and every Qt upgrade risks breaking them.
- **Effort:** small (1–2 weeks for the theme, toolbar, sidebar vibrancy and icons).
- **Packaging:** unchanged (PyInstaller, one process). pyobjc adds about 15 MB.
- **Image throughput:** best of the three. NumPy goes to `QImage` in-process with no copy or encode.
- **Requirements:** whatever Qt 6 supports (macOS 12+), Apple Silicon or Intel.

#### (b) SwiftUI shell + Python core behind a local service (`derot serve`)

- **How:** a SwiftUI app (macOS 26 SDK) owns all UI. It starts the Python core as a child process
  and talks JSON over HTTP on `127.0.0.1` with a per-launch random token. The core stays exactly
  where it is (`src/derot/core`); the service is a thin adapter (`src/derot/service`).
- **Look:** the real thing. Liquid Glass sidebar, toolbar, sheets, inspectors, `glassEffect` on
  overlays, native lists, `Table`, `Form`, `Charts`, menus, keyboard shortcuts, Dark Mode,
  accessibility and localisation all come with it.
- **Effort:** largest. About 4–8 weeks to reach parity with the current tabs, because every view
  is rewritten in Swift. The interactive overlay editor (drag, nudge, rotate, wheel radius) and the
  job progress UI are the biggest pieces. The service API grows tab by tab (see the plan below).
- **Packaging:** the Swift binary is the app executable. The PyInstaller build of `derot`
  (the whole current .app is 355 MB, Qt included; the service-only build drops PySide6) goes into `Contents/Resources/derot-service/` and is started as
  `derot-service serve --parent-stdin`. The prototype already looks there first. Both binaries get
  the same ad-hoc signature now and Developer ID + hardened runtime + notarisation later (sign the
  embedded Python tree inside-out, then the app). Builds need only the Command Line Tools: SwiftPM
  builds the prototype without Xcode (`native/AlachAstroMac/build_app.sh`).
- **Image throughput:** previews are 8-bit PNG over localhost. Measured with the same stretch as
  the Qt UI (`to_display`, worst-case noise images): 640×480 is 19 + 14 ms (stretch + PNG, the
  owner's stacks), 1936×1096 is 140 + 103 ms, and 4K is 450 + 400 ms. For the owner's 640×480 Saturn
  stacks a frame plus outline loads in under 0.3 s. The full 16-bit data never needs to cross the
  boundary for viewing. When it does (e.g. a 16-bit histogram or a loupe), the plan is:
  1. **Shared files (default).** The service writes `float32`/`uint16` planes into a per-session
     cache under `~/Library/Caches/pl.alach.alachastrosoft/` and returns path + shape + dtype. Swift
     memory-maps the file (`Data(contentsOf:options:.alwaysMapped)`) into a `CGImage`/Metal texture.
     Writing raw 16-bit is about 130 ms for 4K and the read is zero-copy.
  2. **POSIX shared memory** (`multiprocessing.shared_memory` ↔ `shm_open`/`mmap` in Swift) if
     the cache file proves too slow. This is not needed for planetary-sized frames.
  3. Progressive previews (downscaled first, then full), using the `max=` parameter that already exists.
  Heavy compute (measure, derotate, process) never moves: it stays in Python and only results
  cross the boundary.
- **Requirements:** macOS 26 Tahoe for Liquid Glass APIs (`glassEffect`, `GlassEffectContainer`,
  `.buttonStyle(.glass)`, `ToolbarSpacer`). Apple Silicon is the primary target, and a universal build
  is possible. Optionally `#available` fallbacks to `.material` backgrounds would allow macOS 14–15.
- **Bonus:** the same service is the backend for the planned browser UI (`fetch` + `<canvas>`),
  and for scripting.

#### (c) Hybrid

There are two ways to mix them:

1. **SwiftUI window around embedded Qt views:** not practical. Qt and SwiftUI do not share a
   run loop or view hierarchy cleanly across processes, and you get two event loops in one process.
2. **Incremental (b):** ship the SwiftUI shell tab by tab and keep `derot-ui` (Qt) installed for
   tabs not yet ported. A toolbar button in the native app opens the folder in the Qt app.
   - **Effort:** the same total as (b), spread out.
   - **Packaging:** both UIs in one bundle (+~150 MB for Qt) during the transition.
   - **Image throughput:** (b) for ported tabs, in-process for Qt ones.

Option (c2) is not really a third architecture. It is the rollout strategy for (b).

#### Comparison

| | (a) Native-feeling Qt | (b) SwiftUI + service | (c) Hybrid (incremental b) |
|---|---|---|---|
| Real Liquid Glass | No (vibrancy behind the window only) | **Yes** | Yes, in ported tabs |
| macOS 26 controls | No (Qt-drawn) | **Yes** | Partly |
| Effort | 1–2 weeks | 4–8 weeks | 4–8 weeks, shippable each step |
| Packaging | 1 process, unchanged | Swift app + embedded PyInstaller service | Both UIs during transition |
| 16-bit image path | In-process NumPy → QImage | PNG previews now; mmap'd cache files when needed | Mixed |
| OS / CPU | macOS 12+, any | macOS 26 (14+ with fallbacks), Apple Silicon | macOS 26 |
| Browser UI reuse | None | **Same API** | Same API |
| Python core changes | None | None (adapter only) | None |

### Recommendation

**Option (b), rolled out incrementally as (c2).** Only (b) delivers what the owner asked for,
real Liquid Glass and current macOS controls. It also produces the service the browser version
needs. The core stays untouched, and accuracy-critical code stays in one tested place. Image
throughput is not a blocker at planetary frame sizes.

Do **not** spend time on (a). It costs 1–2 weeks and the result still looks like a
pre-Tahoe Qt app with a blurred sidebar.

### Prototype (on this branch)

- `src/derot/service/api.py`: pure functions returning JSON-ready dicts: `health`,
  `session(folder)` (one row per raw/_conv pair, the same pairing and sidecar lookup as the Measure tab),
  `frame(path)` (measurement, ephemeris snapshot, and outline polylines in image pixels: limb,
  equator, central meridian, Saturn A/B ring edges, moon positions), and `preview_png(path, max)`.
- `src/derot/service/server.py` + `derot serve`: stdlib `ThreadingHTTPServer`, 127.0.0.1 only,
  rejects foreign `Host` headers (DNS rebinding) and requires `X-Derot-Token`. The first stdout
  line is a JSON handshake `{"url", "token"}`. With `--parent-stdin` the service exits when its parent dies.
  It is read-only for now. Tests: `tests/test_service.py`.
- `native/AlachAstroMac/`: a SwiftPM app (Swift 6, macOS 26). It lists a session folder's
  frames in a glass sidebar and shows one frame with its outline, plus glass HUD, zoom controls and an
  inspector. It starts `uv run derot serve` in development or the embedded service in a bundle, and
  can also attach to `DEROT_SERVICE_URL` + `DEROT_SERVICE_TOKEN`.

```bash
cd native/AlachAstroMac && ./build_app.sh
```

```bash
open native/AlachAstroMac/.build/AlachAstroMac.app --args ~/Documents/Astrophotgraphy/2026/11-08/raw/saturnPiPPConv
```

Screenshots: `DEROT_SNAPSHOT=out.png DEROT_SNAPSHOT_DARK=1 .build/AlachAstroMac.app/Contents/MacOS/AlachAstroMac <folder>`
captures the app's own window with ScreenCaptureKit (`SCShareableContent.currentProcess` needs no
Screen Recording permission) and quits.

Lessons from the prototype:
- The main window is created by AppKit (`NSWindow` + `NSHostingController`, `sceneBridgingOptions
  = [.toolbars, .title]`). A SwiftUI `Window`/`WindowGroup` scene did not present its window when
  the app was launched in the background, which looks like macOS 26 cooperative activation.
- `NSView.cacheDisplay` cannot capture glass (it renders blank or placeholder layers). Use
  ScreenCaptureKit.
- The service child must die with the app: a stdin pipe held by the app plus `--parent-stdin`
  covers crashes too, and `applicationWillTerminate` closes it on a normal quit.

### Migration round 1: groundwork + editable Measure tab (2026-11-28)

| Dark | Light, with an unsaved edit | Auto-measure all running |
|---|---|---|
| ![dark](img/native-measure-dark.jpg) | ![light](img/native-measure-light.jpg) | ![job](img/native-measure-job-dark.jpg) |

Full size: `out/compare/native-measure-dark.png`, `native-measure-light.png`,
`native-measure-job-dark.png`. They were captured from a scratch copy of the Saturn 2026-11-08 session
(`out/native-demo/`), so the owner's original sidecars were never touched. The window was captured
inactive, so the sidebar and accents are dimmed; when the window is active, rows and accent buttons are
fully coloured.

**Service (`src/derot/service`, tests in `tests/test_service.py`):**
- Jobs (`jobs.py`): `POST /api/jobs {kind, params}` → id; `GET /api/jobs/<id>/events?after=n`
  is a Server-Sent Events stream (replays from `n`, keep-alive every 15 s); `GET /api/jobs/<id>`
  returns the state; `DELETE /api/jobs/<id>` cancels cooperatively through the same `threading.Event` that
  `measure_session` already checks. Job kind `measure` is the Qt "Auto-measure all": `measure_pairs`,
  then all sidecars written as in the Qt tab, and nothing written on cancel. Its two passes (fit,
  refit) are mapped onto one 0–100 % progress bar.
- Editing: `frame` also returns the full `sidecar`. The client sends it back as `base` with only
  the outline `edits` (centre, radius, north, mirrored). `POST /api/outline` returns the polylines for
  the edited outline without saving. `PUT /api/measurement` saves both twins of the pair with `save_pair`
  (moved to `core/measure/pairing.py` with `measure_pairs`; the Qt tab imports them from there,
  so its behaviour is unchanged). A real edit makes the measurement `manual` and clears
  `needs_review`, exactly like the Qt editor.
- `POST /api/autofit {path, hint}`: the Qt "Auto-fit this frame" (hint = current mirrored/north),
  not saved.
- `GET /api/preview?moons=1`: the moon-lift view (`to_display_moons`) with the pair's measurement.
- Per-epoch ephemeris parts of the overlay (rings, moon offsets) are cached, so an outline
  request is a few ms.

**Swift (`native/AlachAstroMac`):**
- `Theme.swift`: Alach tokens from `ui/theme.py` (dark and light, resolved per appearance), plus
  Geist registered from `src/derot/ui/fonts` (or the bundle) for headings and numbers, while native
  controls keep SF.
- `ImageStage.swift`: a reusable stage for every tab. It uses a pixel-exact camera
  (`view = (px + 0.5)·scale + offset`) and overlay layers in image pixels. Mouse wheel zooms at the
  cursor, trackpad scroll pans, pinch zooms, and ⌥-drag, right-drag or middle-drag pans.
  Double-click or ⌘9 fits, ⌘0 shows 100 % (1 image px = 1 screen px), and glass zoom controls show
  the zoom %. The view size comes from the AppKit layer, because SwiftUI's geometry `onChange` did not
  fire on window resizes in an `NSHostingController`.
- `JobProgress.swift`: a glass progress capsule with cancel, fed by the SSE stream.
- Measure tab (`MeasureView.swift`, `MeasureStore.swift`):
  - Sidebar: one row per pair, with quality/review/manual/unmeasured badges, "raw + conv", and an
    orange dot for unsaved edits.
  - Draggable outline: drag moves the centre, ⇧-scroll changes the radius (×1.002 per notch), arrows
    nudge 0.25 px (⇧ 1 px), +/− change the radius by 0.1, `[ ]` rotate by 0.5°, M mirrors, and ↩ (or
    ⌘↩ anywhere) is Accept & next.
  - Inspector: centre/radius/north sliders with exact fields and per-value reset, Mirrored, Reset
    outline, Auto-fit this frame, Accept & next, ephemeris, and the shortcut help.
  - Toolbar: Raw, Moons, Outline, and Auto-measure all.
  - Geometry stays in Python. While a request is in flight, the last polylines are moved by the
    edit's similarity transform (shift, scale, rotation; this is exact, and the self-test checks it
    against the service), so dragging feels instant. A mirror flip waits for the service.
- `SelfTest.swift`: `DEROT_SELFTEST=1 AlachAstroMac <scratch session>` drives the store against
  the real service: edit, overlay, local-vs-exact transform, accept (sidecar contents), auto-fit,
  moon preview, job cancel, and job run with streamed progress. All 14 checks pass on the Saturn copy.

**Not at parity yet:**
- Preview cache: previews are cached per session, so images changed on disk outside the app are
  not re-read until the folder is reopened (Qt re-reads on every row change).
- Auto-measure all drops unsaved drafts when it finishes (the Qt tab also replaces in-memory
  measurements, but it does not warn). Neither UI asks first.
- Status line: Qt shows the session scale (″/px) and pairing notes after measuring. Here the
  subtitle shows counts, and the job capsule shows measured/review/failed/orientation for a few seconds.
  Scale and pairing notes are not shown.
- Error dialogs: errors show as a glass banner over the stage instead of a modal box. For example, the
  fit error "Cannot tell the planet" appears there.
- ~~Only the Measure segment is active.~~ All tabs are ported (round 2).
- Packaging: done (2026-11-28). `scripts/build_native_app.sh` builds
  `dist/AlachAstroSoft-Native.app` with the service embedded (PyInstaller, no Qt,
  `Contents/Resources/derot-service/`). The Swift self-test (14 checks) runs in a clean
  environment against it. Ad-hoc signed; Developer ID and notarisation come later.
- No undo (⌘Z) for outline edits in either UI. Reset per value and Reset outline cover it for now.
- Swift has no XCTest target (the Command Line Tools ship no XCTest). The self-test above is the
  automated check for the Swift side.

### Migration round 2: the whole app (2026-11-28)

One commit per tab: Ephemeris `31262a8`, Night `37c5995`, Derotate `60530d4`, Process `4b71331`.
Every tab segment is live (⌘1–⌘5). Each tab has its own store, split view, toolbar and inspector,
and they all share one service process.

Screenshots (dark and light, full size in `out/compare/native-<tab>-dark|light.png`; small copies
in `img/`):

| Tab | Dark | Light |
|---|---|---|
| Night | ![](img/native-night-dark.jpg) | ![](img/native-night-light.jpg) |
| Measure | ![](img/native-measure-dark.jpg) | ![](img/native-measure-light.jpg) |
| Derotate | ![](img/native-derotate-dark.jpg) | ![](img/native-derotate-light.jpg) |
| Process | ![](img/native-process-dark.jpg) | ![](img/native-process-light.jpg) |
| Ephemeris | ![](img/native-ephemeris-dark.jpg) | ![](img/native-ephemeris-light.jpg) |

**Service additions:** one module per tab in `src/derot/service/` (registered through
`server.extension_routes`), with tests for every endpoint in `tests/test_service.py`.
- `ephem_api`: `GET /api/ephem/defaults`, `GET /api/ephem` (JSON or `format=csv`).
- `night_api`: presets, `POST /api/night/plan`, job `night`, `GET /api/image`.
- `derotate_api`: per-folder session (`open`, `state`, `select`, `label`, `analysis`, `apply`,
  `log`, `rate`, `result`), plus jobs `analyse` and `derotate` (preview | save | series).
- `process_api`: `meta`, `files`, `open`, `builtin`, `auto`, `render` (full or downscaled),
  `original`, `save`, `recipe/save|load`, plus job `process-folder`.

Three helpers moved out of Qt files into core so both UIs share them (the Qt tabs import them;
their behaviour is unchanged): `run_plan` → `core/batch/night.py`, `CONTROLS`/`TITLES` →
`core/postprocess/controls.py`, and (round 1) `measure_pairs`/`save_pair` →
`core/measure/pairing.py`. All numbers still come from Python.

**Self-test:** `DEROT_SELFTEST=1` now covers every tab (Measure 14, Ephemeris 5, Night 7,
Derotate 13, Process 16 checks; 55 in all). `DEROT_SELFTEST_ONLY=<tab>` runs one tab.
`scripts/build_native_app.sh` runs all of it in a clean environment against the embedded service.

#### Parity by tab

| Tab | At parity with the Qt tab | Not at parity / different |
|---|---|---|
| **Ephemeris** | Planet, From/To (UT), step, site, moons; geometry + moon tables (the same rows from `ephemeris_rows`, 5000-epoch limit); CSV export of the shown table; ⌘C copy | Date pickers have minute precision (Qt: seconds). ⌘C copies whole selected rows as TSV (Qt: a rectangular cell range). Integer-valued floats show without ".0" (JSON does not keep the distinction). New: sortable columns. |
| **Night** | Add/drop folders, preset list incl. `recommended` with descriptions, Clear, groups table (planet, frames incl. raw + conv count, span, size, folder), pairing/skip notes, Process with progress and Cancel, streaming log (night/step/progress/note/error/✓ lines), summary contact sheet, Reveal in Finder | The summary sits in the inspector (Qt: the main pane). The current step shows in the progress capsule, not in a bar label. New: Outputs picker (raw / preview / both), Dry run, and removing one folder (context menu). |
| **Measure** | See round 1 | See round 1 ("Not at parity yet") |
| **Derotate** | Open measured folder; reference slider (1000 steps) + UT label; window, series step, system (Jupiter II default), view, outputs; Preview / Save image / Save series as jobs with progress; frame list with Use ticks, Score, Fit, raw + conv badge and tooltips; click a frame to preview it with its outline; Auto select; min score; selection saved to `derot.toml`; result shows the preview first, with Show raw and Moons; session analysis in the background; score chart with the window shaded, current and recommended reference, altitude on a second axis, click to toggle; recommendation card (reference, window, stacks, fit mode, moons/rings, reasons, left-out reasons, warnings) with Apply / Edit / Derotate now; 1–5 rating; decisions logged with the same calls and at the same moments (toggle, reference on slider release, window, final, rating) | Frames are a list in the sidebar, not a table. The **window** is logged 1 s after the last change (Qt: on editingFinished), so the timing of that one record can differ. Chart: no hover highlight or tooltip; a click picks the stack nearest in time (Qt hit-tests the dot); altitude is scaled to the session's highest altitude. The viewer has no ″/px readout. If the Measure tab has a folder open, Derotate opens the same folder. |
| **Process** | Open image / folder, file list, recipe picker (built-ins), Auto all, all 9 steps (incl. Highlight moons) with enable switch + Auto, sliders with exact fields and reset to the Auto defaults (`SliderSpin` defaults), palette menu incl. reference image, live preview with a 250 ms debounce, Show original, Save image (TIFF + PNG + settings), Apply to folder (now a job with progress), Save/Load recipe | While dragging, images wider than 400 px render at half size with pixel parameters scaled. That is close but not exact (wavelet layer scales are not adjusted); the render on release is exact. Qt renders full size, just debounced. New: a slow Auto result can no longer overwrite a newer recipe. If Derotate has a folder with `derotated/`, Process opens it. |

**App-wide gaps:**
- No ⌘Z undo, in either UI.
- Errors show as a glass banner (Qt: modal boxes).
- Window size and position are remembered, but tab state is not, apart from the last tab.
- No Developer ID signing or notarisation yet (ad hoc, like the Qt app).
- The screenshots were captured with the window inactive, so the sidebar and accent buttons look
  dimmed.

#### Round 3: rolling batches + RGB alignment (2026-11-28, mirrors `main` 54f21fd)

![Derotate after Save rolling, RGB edges on](img/native-derotate-rolling-dark.jpg)

- **Service:**
  - `GET /api/preview?edges=1` and `/api/derotate/result?edges=1` return the RGB-edges view
    (`review.to_display_edges`).
  - Derotate frame rows carry `rgb` (|B−R| px) and `rgb_tip` (R/B shifts), the same as the Qt RGB
    column.
  - The derotate job has `mode: rolling` (`batch_size`, `batch_step`, `animate`, `fps`). It runs
    `run_rolling` with recipe `auto` when animating, logs "final" like the other saves, and returns
    the folder, the animations, and the last image as the result.
  - The Night presets list picks up `rolling-5` / `rolling-5-anim` on its own.
  - RGB alignment itself is on by default in the core (`DerotateOptions.align_rgb`). As in the
    Qt tab, there is no switch for it in the UI.
- **Swift:**
  - An RGB column (tooltip with the shifts) in the Derotate frame list.
  - An **RGB edges** toggle in the Derotate and Measure toolbars.
  - A **Rolling** section: batch, step, animation (none / APNG / GIF / WebP / all three), and
    **Save rolling** as a job with progress and cancel. Below it, the animation files (double-click
    opens one) and Reveal in Finder.
- **Self-test:** the Derotate checks add the RGB-edges view and a rolling run with a GIF (52 checks
  in all).
- **Not at parity:** none known. The analysis's dispersion warnings appear in the recommendation
  card the same way as the others. `derot align-rgb` and the rolling CLI flags are CLI-only, as on
  `main`.

#### Round 4: Process histogram, hints, new steps (2026-11-29, follows `main` 73abd78)

![Process with Background & glow and RGB balance on, histogram panel](img/native-process-histogram-dark.jpg)

- **Histogram:** a glass panel over the Process stage (toolbar toggle **Histogram**) draws R, G, B
  and luminance on a sqrt count scale, with the clipped-black and clipped-white percentages in
  orange when they get large. It comes from `GET /api/process/histogram` and refreshes after every
  render (half size while dragging, full size on release). With **Show original** on, it shows
  `which=original`.
- **Hints:** each step header and each control label shows its `hint` from `/api/process/meta`
  on hover.
- **New steps:** **Background & glow** and **RGB balance** come through the generic step UI as-is
  (plain and indexed controls; 40 distinct slider rows in all). The half-size drag preview now
  also scales `background.protect_px`.
- **Versioned saves:** Save image reports the new version's file name (`_proc_v2.tif`, …),
  which the self-test checks.
- **Self-test:** Process adds checks for 11 steps, hints, the render histogram, and the histogram
  following Show original (55 checks in all).

#### Can the native app replace the Qt app?

**This is the owner's decision.** It is not decided here, and nothing was renamed or removed:
`AlachAstroSoft.app` (Qt) and `AlachAstroSoft-Native.app` both build and ship.
- **Technically:** every tab is ported, and the gaps above are small. Ephemeris precision and
  the Derotate window-log timing are the only behavioural differences in recorded data.
- **Suggested way to decide:** use the native app for a full night (Night → Measure → Derotate →
  Process). If nothing sends you back to Qt, retire `derot-ui` in a later, separate change.
- CLAUDE.md was **not** updated with this decision. It is the owner's to record, and the request
  to note it came from another agent session, not from the owner directly.

### Migration plan by tab

Shared groundwork first (about 1 week):
- **Service:** job API for long work. `POST /api/jobs {kind, params}` returns an id, then
  `GET /api/jobs/{id}/events` streams progress (Server-Sent Events, the same `emit` events
  `derot night` already produces) with cancel support. Add write endpoints (`PUT /api/measurement`)
  and settings (`derot.toml`).
- **Service:** move display helpers the Qt tabs keep inline (outline geometry, list badges)
  into `core`/`service`, so the Qt and Swift UIs share them during the transition.
- **Swift:** a shared `ImageStage` (zoom/pan with pixel-exact transform, overlay layers), a job
  progress view, a design-token file (astro/run/sel colours, Geist via `Font.custom`), and app
  packaging with the embedded service in `scripts/build_app.sh`.

| Tab | What moves to the service | SwiftUI view | Notes / effort |
|---|---|---|---|
| **Measure** (first) | prototype endpoints, then `PUT` measurement (save pair sidecars), `POST` auto-measure job, `POST` auto-fit one frame, moon-lift preview | Sidebar list with status badges (done), `ImageStage` with draggable outline: drag = centre, ⇧-scroll = radius, `[ ]` rotate, arrows nudge, M mirror, Enter accept & next; inspector with sliders + reset; raw/conv toggle | The editor's interaction is the largest single piece. Keep geometry math in Python: Swift sends edited centre/radius/rotation and gets back polylines (≈ 1 ms), so the overlay never diverges from the core. About 1.5 weeks |
| **Night** | `POST /api/jobs night` (preset, outputs, dry-run), presets list, event stream | Folder drop target, preset picker, streaming log as a native `List`, glass progress HUD, Finder reveal of outputs | Mostly plumbing on top of the job API. About 3 days |
| **Derotate** | plan endpoint (reference time, count/window/every, frame selection with sharpness), render job, preview PNGs of outputs | `Table` of frames with include toggles + sharpness bars (`Charts`), reference-time scrubber, before/after compare slider over `ImageStage` | Frame selection is plain data, which suits `Table`. About 1 week |
| **Process** | recipe get/set, `POST /api/process/preview` (downscaled, debounced), full render job, palettes list | Recipe inspector with sliders (Auto toggles per step), live preview, split-view compare, recipe presets menu | Live preview needs latency of 200 ms or less. Use downscaled previews while dragging and full size on release. About 1 week |
| **Ephemeris** | `GET /api/ephem?planet&time&site&moons` (wraps `core/ephem/table.py`) | `Table` with sortable columns, date/time picker, planet picker in the toolbar, moon offsets section, CSV export via `fileExporter` | Simplest tab, and a good second port to exercise the API. About 2 days |

Order: Measure → Ephemeris → Night → Derotate → Process. Until each tab is ported, the Qt
app keeps working unchanged. Retire `derot-ui` once all five ship and the owner has used the native
app for a full night.

Risks and mitigations:
- **macOS 26 only:** the owner is on 26.5. Add `#available` material fallbacks only if another
  user needs older systems.
- **Two languages:** keep Swift strictly presentation. Every number comes from Python, and the
  service has tests the way `core` does.
- **Startup time:** the PyInstaller service takes about 1–2 s to import numpy, astropy and cv2. Start it at launch
  and show the window immediately (the prototype already does this).
- **Signing and notarisation:** the embedded Python tree needs inside-out signing and the
  hardened-runtime entitlement `com.apple.security.cs.disable-library-validation` if any
  unsigned dylibs remain. Validate this when the Developer ID arrives.

#### Round 4: rolling without processing + animation in Process (2026-11-29)

- **Derotate → Rolling:** batch, step and *Save rolling* only; the animation picker is gone. Output: `rolling-N<n>/raw`
  and `/conv`, listed under the button with *Process & animate* (opens the folder in the Process tab) and Reveal in Finder.
- **Derotate → Reference:** labelled "Reference time" with the value on the right, the slider full width with the first
  and last frame times under it, and the window explained as "stacks within ±W/2 min of the reference".
- **Process → Animation** (toolbar popover): processed-image count, frame rate, *Add reversed sequence at the end*,
  format, *Make animation* (job `animate`; `GET /api/process/animation` counts frames and lists animations).
- **Zoom:** 100 % = 1 image pixel per point (macOS Actual Size); nearest-neighbour from 100 % up.

#### Round 5: empty start, step hand-off, recipe tabs (2026-11-29)

- **Start empty:** only a folder passed on the command line is opened; the last session is no longer restored (it was
  often the self-test's synthetic Jupiter session).
- **Hand-off:** each step loads the previous step's outcome when its tab is shown. Derotate reopens Measure's folder
  whenever Measure opened a folder or saved measurements (`outcomeGen`). Process opens what Derotate saved last
  (the raw `_derot.tif`, else the preview; rolling: its raw/, else conv/ folder). A folder opened by hand stays until
  the previous step produces something new.
- **Recipe panel:** tools in four tabs (Clean, Sharpen, Tone, Colour, from `GROUPS` in core/postprocess/controls.py,
  served as `group` in /api/process/meta), each tab label counts active tools. A switched-off tool keeps its sliders,
  dimmed and disabled, so nothing moves. One-row sliders (name, slim slider with a tick at the Auto value, value,
  reset); double-click a slider to jump to the tick. The processing order is unchanged (shown in the tabs' tooltip).
- **Tool tips** after 0.25 s (`NSInitialToolTipDelay`), on whole rows and tool headers.
- **Shared zoom (2026-11-29):** zooming anywhere (buttons, ⌘+/−/0, pinch, scroll) sets one zoom for every stage in
  every tab: new images and other tabs show the same scale and the same place on the planet (view centre kept as an
  offset from the planet's centre). Fit planet (button, ⌘9, double-click) returns to fitting each image.
  `SharedZoom` + `StageCamera.show/fitPlanet/syncZoom` in ImageStage.swift.
- **Start state (2026-11-29):** the app always opens on the first tab (Night) at 100 % zoom (`SharedZoom.scale = 1`).
  The Process tab starts neutral (`Recipe.neutral()`, served as `neutral` in /api/process/meta): every step off and
  manual, values that leave the image unchanged (gains 1, strengths 0, 0 iterations); reset buttons return there until
  Auto runs. Auto runs only on demand: Auto all (from an all-off start it first switches on the usual steps), a step's
  Auto box, or a built-in recipe.

#### Round 6: Stack tab (2026-11-30, Phase 6d)
Tabs are now Night, Stack, Measure, Derotate, Process, Ephemeris. The Stack tab lists a folder's SER/AVI captures,
shows the best frame or the stack (AP grid overlay) and the quality curve, and runs Analyse / Stack as service
jobs (`service/stack_api.py`). Finished stacks are handed to Measure (newest `stacks/AS_P<pct>` or `AS_F<n>`).

