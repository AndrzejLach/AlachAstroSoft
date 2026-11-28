# Native macOS UI with Liquid Glass: options, recommendation, migration plan

Status: investigation + working prototype (2026-11-28). The PySide6 app is unchanged.

## Question

Can AlachAstroSoft look and feel like a native macOS 26 app, with Liquid Glass?

Short answer: **only SwiftUI or AppKit can draw the real Liquid Glass material.** Qt can get
close to an ordinary native Mac app, but not to Liquid Glass. The recommended path is a SwiftUI
shell that talks to the existing Python core through a small local service. That service also
gives the planned browser UI its API. A prototype of that path runs today (screenshots below).

## Screenshots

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

## Options

### (a) Keep PySide6 and make it feel native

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

### (b) SwiftUI shell + Python core behind a local service (`derot serve`)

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

### (c) Hybrid

There are two ways to mix them:

1. **SwiftUI window around embedded Qt views:** not practical. Qt and SwiftUI do not share a
   run loop or view hierarchy cleanly across processes, and you get two event loops in one process.
2. **Incremental (b):** ship the SwiftUI shell tab by tab and keep `derot-ui` (Qt) installed for
   tabs not yet ported. A toolbar button in the native app opens the folder in the Qt app.
   - **Effort:** the same total as (b), spread out.
   - **Packaging:** both UIs in one bundle (+~150 MB for Qt) during the transition.
   - **Image throughput:** (b) for ported tabs, in-process for Qt ones.

Option (c2) is not really a third architecture. It is the rollout strategy for (b).

### Comparison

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

## Recommendation

**Option (b), rolled out incrementally as (c2).** Only (b) delivers what the owner asked for,
real Liquid Glass and current macOS controls. It also produces the service the browser version
needs. The core stays untouched, and accuracy-critical code stays in one tested place. Image
throughput is not a blocker at planetary frame sizes.

Do **not** spend time on (a). It costs 1–2 weeks and the result still looks like a
pre-Tahoe Qt app with a blurred sidebar.

## Prototype (on this branch)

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

## Migration plan by tab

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
