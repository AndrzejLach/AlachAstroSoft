# UX audit 2: colour and inspectors (2026-12-12)

The first audit ([ux-audit.md](ux-audit.md)) reorganised the app into Observe / Night / Explore with a
step bar, a guided Night Overview and Simple/Advanced inspectors. The owner's main complaint about the
result, in their words: **"red color is overused and is very distracting"**. This second audit looks at
colour first, then at the inspectors (the right-hand options panel of every view, Simple and Advanced),
then at anything else the snapshots showed.

**What changed in this branch:** the colour fix (section 1, "Fixed"). **What did not:** every
inspector and other UX item (sections 2–3) is a proposal waiting for the owner's OK.

**Method.** Dev app (`native/AlachAstroMac/build_app.sh`), dark appearance, 1320 × 820, scratch copy of
Saturn 2026-11-08 (16 measured `_conv` stacks, one derotation and one map made with `derot night
--preset single-mid` and `derot map`) in `out/ux2/saturn-1108`. Every view was shot with the inspector
open; the six views that have Simple/Advanced were shot in both (`-advanced.<tab> YES|NO` on the
command line, so no preference was written). Script: `out/ux2/shots.sh <app> <outdir>`. Pictures:

- `out/compare/ux-audit-2/before/` — `main` as merged (e70f1ab)
- `out/compare/ux-audit-2/after/` — this branch
- downscaled pairs committed in [img/ux-audit-2/](img/ux-audit-2/)

Names: `<view>-simple.png`, `<view>-advanced.png`, and `collimate`, `night`, `maps`, `ephemeris`
(no Simple/Advanced there); side-by-side pairs `out/compare/ux-audit-2/pair-*.png`.

**Window focus matters.** AppKit draws `controlAccentColor` and prominent tints only in the **key**
window; an inactive window draws every control grey. The snapshot app is not always made key (macOS
does not hand focus to a launched app while another one is in front), so each picture's state is listed:

- key in *before*: collimate, derotate-advanced, ephemeris, maps, night, process-*, simulation-* (the rust
  as the owner sees it); inactive: capture-*, measure-*, stack-*, derotate-simple
- key in *after*: capture-*, measure-*, and `after/derotate-advanced-key.png` (same build, chart band
  0.12 instead of 0.08); the rest inactive, so they show layout but are no evidence about colour

Committed pairs (fair or stricter for *after*): `derotate-advanced` (key / key), `measure-advanced` and
`capture-advanced` (before inactive, after key: the after side is the harder case and still shows one
accent). Re-shooting the rest as key / key needs P13's snapshot change (O3).

Severity: **4** blocks or loses work · **3** causes errors or abandonment · **2** slows or confuses ·
**1** cosmetic.

## 0. Which accent the code uses

`CLAUDE.md`'s decisions log has two entries dated 2026-12-06: "Mars rust" #FF7A59 / #B83E1E and
"Arctic" #8ED6FF / #0B6E9E. The log lists rust first and Arctic second, so a reader would think Arctic
won. **The code uses Mars rust**: `Theme.astroPair = (0xFF7A59, 0xB83E1E)`, `onAstro = 0x3D1206`,
`astroOnPlate = 0xFF7A59`, with the comment "Mars rust (2026-12-06; was Arctic, before that teal)".
The Python image outputs agree: `core/maps/sheet.py ACCENT = (255, 122, 89)`, the chart score dots
(`core/analysis/chart.py`), the coverage strip (`core/maps/session.py`), the review overlay
(`core/measure/review.py`) and the ring-map plot (`core/maps/ringmap.py`) are all rust; the chart's
altitude line is Arctic blue. The Arctic entry is therefore the older one; the log should say so (see P1).

The first audit's Phase 0 (finding F6) **put the rust accent on every control on purpose**, to get rid
of system blue: a root `.tint(Theme.astro)` on every tab (`App.swift`) and `Theme.installAccent()`,
which swaps `NSColor.controlAccentColor` for the accent, so every AppKit-drawn switch, checkbox,
segmented control, slider track, `.glass` button and toolbar toggle turned rust. That is the root cause
of the complaint.

## 1. Colour findings

| # | Sev | Where | Finding | Fix | Status |
|---|----:|-------|---------|-----|--------|
| C1 | 3 | all views: `derotate-advanced`, `simulation-advanced`, `process-*`, `maps`, `collimate` | `installAccent()` + root `.tint(Theme.astro)` turn every switch, checkbox, segment, slider, toolbar toggle and glass button rust. Simulation Advanced has 4 rust switches + 2 rust segments + 2 rust buttons + 4 rust zoom buttons on one screen; Derotate Advanced 15 rust checkboxes in the frame list. | Controls become neutral graphite (`Theme.control`, #8C979F dark / #5F6A72 light): `installAccent()` now swaps in that colour, tabs get `.controlTint()` at the root. The accent stays on `alachTint()` (prominent primary buttons), the current step and selections. | Fixed |
| C2 | 3 | every image stage (`*-advanced`, `maps`, `collimate`) | The four zoom buttons on the image (`.buttonStyle(.glass)`) were filled with the root tint: four bright rust slabs beside the planet. With a neutral root tint they became four grey slabs. | `.glass` buttons get `.tint(nil)`: clear glass, as the comment in `ImageStage.swift` intended ("never the accent"). 17 places. | Fixed |
| C3 | 3 | `measure-*` | Every measured frame row carries a rust check badge (16 per night), the "measured" status colour was the accent. | Measured = secondary grey check; review stays amber; manual = ink. | Fixed |
| C4 | 2 | `night` | Two rust "Process night" buttons on one screen (toolbar + card). | Toolbar button plain (still ⌘↩); the card's button is the one accent. | Fixed |
| C5 | 2 | step bar (every Night view) | "Done" steps drew a rust check; with the current step's rust wash a finished night was a row of rust. | Done = ink check; current step keeps its accent wash (it is the selection); review / stale stay amber. | Fixed |
| C6 | 2 | `capture-*` | Status read-outs in the accent: "peak 62 %", "96 % of the last minute's best", seeing trace line, histogram target band, focus trend. "Good" values look like warnings. | Good = ink (primary text), needs a look = amber, otherwise grey; traces and bands ink. | Fixed |
| C7 | 2 | charts in the app: focus run, collimation convergence, map-combine coverage, Derotate session chart dots | Data marks in the accent compete with the selection (window band, reference line). | Data marks ink; selection (window band, keep band, reference / keep / tolerance / best-focus rules) stays accent, bands lighter (0.12 → 0.08, 0.18 → 0.10). Stack's orange keep rule → accent (one warm hue fewer). | Fixed |
| C8 | 2 | Capture toolbar, recording HUD | Record and Stop recording were tinted `.red`; the recording HUD had a red glass wash. Red is for errors and destructive actions. | Record / Stop neutral; the HUD's pulsing red dot stays (an "on air" light, the only red while recording). | Fixed — owner may prefer a red Record button (camera convention): one line to restore |
| C9 | 2 | warnings | Amber `run` #FFA62B sat 1.3:1 from the rust accent and read as "more red". `.orange` was used ad hoc (PSF note, animation frame count). | `run` calmer: #E2B65C dark / #8A5A00 light (light 6:1 on the panel); `runOnPlate` the same; `.orange` → `Theme.run`. | Fixed |
| C10 | 1 | hand-off banner, Collimate notice, Welcome, Equipment "Saved", Map combine "Saved"/suggested star, window picker, ADC done, job "done", Night group done / bullets / empty icon | Informational things tinted with the accent. | Plain glass / ink / secondary. | Fixed |
| C11 | 1 | Ephemeris "Moons", Measure "Mirrored", Process step switches, Venus slider, Derotate reference slider, outline sliders, Process slider fill | Explicit `.tint(Theme.astro)` on ordinary controls. | Removed (Process slider fill: `Theme.control`). | Fixed |
| C12 | 2 | `measure-*`, `derotate-*`, `capture-*`, `simulation` overlays (`astroOnPlate`, `runOnPlate`) | Overlays on the photo are rust (limb outline, AP grid, terminator, CM, shadows) and amber (moons, expected disc). On Saturn/Jupiter/Mars, which are themselves warm, a rust outline has little contrast; the rust also reads as "the accent again". | Proposal P2 (not done: it changes how measuring looks). | Proposal |
| C13 | 1 | Python image outputs: annotated maps, session chart, coverage strip, review overlay | Rust title, equator and footer brand; rust score dots. Not wrong: they are on a dark sheet, one accent per picture. | Left unchanged (task: change outputs only if clearly wrong). | Kept |
| C14 | 1 | Night Overview "Change…", Night advanced links | `.buttonStyle(.link)` draws system blue: the only blue text in the app. | Proposal P3. | Proposal |
| C15 | 1 | Collimate "I turned A 1/8" button, turn chips | Amber = clockwise, blue = counter-clockwise (2026-12-01 decision): meaning, not decoration. With the calmer amber it now matches warnings in hue. | Kept; P4 suggests checking it at night with the owner. | Kept |

Red (`Theme.err`) is now used only for errors: error banners (Measure, Collimate, Shell), failed jobs,
the Night log's error lines, Equipment validation and Map combine failures. The histogram's red channel
and the R in RGB are data. The night-vision filter is red on purpose.

**Rule now in the code** (`Theme.swift`): accent = the one primary action of a view (`alachTint()` on a
prominent button), the current selection (current step, selected camera/setup, keep band, reference
window) and drag-drop target; focus ring = `Theme.sel` teal (unchanged); ordinary controls =
`Theme.control` graphite; warnings = amber `Theme.run`; errors and destructive = red `Theme.err`.

Before → after in [img/ux-audit-2/](img/ux-audit-2/): `derotate-advanced.jpg` (15 rust checkboxes, 4 rust
zoom buttons, rust segments/slider/buttons → one rust "Derotate now" + the selected window),
`measure-advanced.jpg` (rust frame badges and reset arrows → grey; one rust "Accept & next"),
`capture-advanced.jpg` (rust read-outs and traces → ink).

## 2. Inspector findings (proposals)

Counted on the snapshots at 1320 × 820 (visible without scrolling).

| # | Sev | View | Finding | Proposed fix |
|---|----:|------|---------|--------------|
| I1 | 3 | Derotate Simple (`derotate-simple`) | Simple is not simple: the recommendation card shows the whole rule log (8–10 bullet reasons, warnings) above everything, then three buttons (Apply / Edit / Derotate now) and a rating picker before the reference slider. The inspector has two "Preview"s (toolbar + inspector) and two primaries (Derotate now, Save image). | Simple: one line ("20:50 UT · ±30 min · 13 of 16 stacks") + **Derotate** (primary) + "Why?" disclosure for the reasons; rating only after a result exists; Preview only in the toolbar; Save image becomes the primary after a preview. |
| I2 | 2 | Derotate Simple vs Advanced | The top half of both modes is identical; Advanced only appends sections, so switching mode moves nothing the eye can find. | Advanced shows the recommendation collapsed; Simple shows nothing Advanced-only. |
| I3 | 2 | Process Advanced (`process-advanced`) | Two segmented controls stacked (Simple/Advanced, then Clean/Sharpen/Tone/Colour), each step header with a switch on the left and an "Auto" checkbox on the right; the disabled values in grey still take full rows. | Put the tool groups in a sidebar-style list or a single `Picker` menu; one header row per step (switch + title + Auto); collapse a step's rows while it is off. |
| I4 | 2 | Simulation Advanced (`simulation-advanced`) | Output options ("Save pictures": outlines on, side by side, swipe, blink switches + button) sit between view options (Surface, Compare) and Light; the inspector mixes "what I see" with "what gets written". | Order: Surface → Light → Compare/overlays → (divider) Save pictures in a sheet behind one "Save pictures…" button. |
| I5 | 2 | Maps (`maps`) | "Make map" (the main action) is a plain glass button and is disabled with a session open, while "Combine nights…" (rarer) looked primary. In the snapshot the stage also said "No map yet" although the session has a map (`maps/…_map_III.tif`); check whether Maps loads an existing map at all. | Make map = primary (accent) when enabled, Combine nights secondary; load the session's latest map on first visit (as Derotate does for its result). |
| I6 | 2 | Measure Advanced (`measure-advanced`) | Each outline slider has a reset arrow, plus "Reset outline" below them: two ways to do the same, five reset controls in one group. Accept & next sits after Auto-fit, below the fold on smaller windows. | Keep one "Reset outline"; drop the per-slider arrows (double-click the value to reset). Pin Accept & next / Auto-fit at the top of the inspector. |
| I7 | 2 | Capture Simple (`capture-simple`) | Simple shows 18 controls (Exposure, Gain, Offset, ROI, Bit depth, Bin, Flip, Centre, Target, Highest, Reset, Limit, Seconds, Folder, Follow, Ingest, Stretch…). Offset, Bin, Flip and Reset are once-per-setup settings. | Simple: Exposure, Gain, ROI, Target, Limit, Folder, Follow. Offset, Bit depth, Bin, Flip, Reset preset, Ingest move to Advanced. |
| I8 | 2 | Stack Advanced (`stack-advanced`) | With no captures, Advanced still shows the full option list over an empty stage; Simple vs Advanced differ by two rows. | Hide the inspector's options until captures are found (show the empty-state help instead); merge Simple/Advanced if they stay this close. |
| I9 | 1 | all inspectors | Section headers differ: "Recommended preset" / "Reference" (Derotate), "Surface" / "Compare" / "Save pictures" (Simulation), "Make a map" (Maps), none above Process steps; the Simple/Advanced control is left-aligned in some views and centred in Process. | One header style; Simple/Advanced always the first row, same alignment; a short "what this view does" caption only in Simple. |
| I10 | 1 | Collimate (`collimate`) | No Simple/Advanced although it has 5 sections (Telescope, Advice, Record a turn, Settings…); "Record" / "Undo last" / "Start over" share a row with equal weight. | Advice + Record a turn in Simple; Telescope + Settings in Advanced. "Start over" as a destructive (red text) button with a confirmation. |
| I11 | 1 | Ephemeris (`ephemeris`) | Column headers are raw keys ("planet", "utc", "diam eq\"", "De (graphic)"); the planet column repeats one value on every row. | Title-case labels with units (CM I (°), Diameter eq. (″)…), drop the planet column (it is in the title), UTC formatted like elsewhere. |

## 3. Other findings (proposals)

| # | Sev | Where | Finding | Proposed fix |
|---|----:|-------|---------|--------------|
| O1 | 2 | Night Overview | The page is a single card in a large empty window; the inspector toggle shows nothing useful. | Show the groups' thumbnails / last results under the card, or narrow the content column. |
| O2 | 1 | Capture | "ZWO driver not fetched (dev: …)" in the sidebar of a dev build only (fine), but it is cut off. | Two lines or a help tooltip. |
| O3 | 1 | snapshots | `DEROT_SNAPSHOT_*` cannot open the inspector in a given mode or make the window key. | `DEROT_SNAPSHOT_ADVANCED=1` and `makeKeyAndOrderFront` before capture, so before/after sets are comparable. |

## 4. Proposal list

The owner said "do all" (2026-12-12); P2–P13 are now done on this branch except P4's choice of hue.
What was built, per proposal:

- **P2** `Theme.astroOnPlate` is pale Arctic #8ED6FF (outline, AP grid, crosses, CM, terminator, moon
  shadows, swipe divider); moon marks and the expected disc in `skyInk`; Simulation's longitude 0 amber
  instead of red; help texts no longer say "orange".
- **P3** Night Overview links are `.borderless` (no system blue).
- **P4** Not switched: an Arctic build was snapshotted next to rust in `out/compare/ux-audit-2/arctic/`
  (Overview, Measure, Derotate, Process). Owner kept rust (2026-12-12).
- **P5/P6** Derotate: recommendation in one line (reference, window, stacks) with warnings and a "Why"
  disclosure; Edit only in Advanced; rating only once a result exists; "Derotate now" plain; Preview (⌘↩)
  and Save image (the one accent) in the Reference section; toolbar Preview removed. Process: toolbar
  "Auto all" plain, the inspector's Auto is the accent.
- **P7** Process inspector is one Form like the others: mode switch first, Advanced picks the tool group
  from a menu, steps that are off collapse to their header.
- **P8** Simulation: Surface → Light/Rings/Moons/Look → Compare; "Save pictures…" opens a sheet with
  the pictures and outlines (toolbar button too).
- **P9** Maps: loads the night's newest saved map on its first visit; Make map is the accent only in
  the inspector.
- **P10** Measure: Auto-fit / Accept & next first; no reset arrow per slider (double-click the row,
  Reset outline for all).
- **P11** Camera Simple: Exposure, Gain, ROI, Target, Limit, Folder, Follow; Offset, Bit depth, Bin,
  Flip, preset Reset and Ingest in Advanced. Stack: a one-line empty state until captures are found.
- **P12** Collimate: Simple (source, advice, record a turn) / Advanced (telescope, calibration,
  settings); "Start over" destructive with a confirmation. Process now uses the shared `InspectorMode`.
- **P13** Ephemeris readable column labels, planet column hidden; Night Overview "Where this night
  stands" card (each step, its state, Open; summary sheet inline); snapshots activate the app and make
  the window key 1.5 s before capture (Advanced per launch: `-advanced.<tab> YES`). Launched from a
  shell the window still rendered inactive in the 2026-12-12 runs (macOS keeps the terminal frontmost), so
  accent buttons look grey in those PNGs; open the app from Finder to judge accents. A folder given on the command line opens only Measure, not the
  session (App.swift), so the Overview's step card shows after ⌘O but not in scripted snapshots.

| # | What (as proposed) | Size |
|---|------|------|
| P1 | Done in this branch: `CLAUDE.md` decisions log has a 2026-12-12 colour entry (rule C1–C11, rust is the accent in use). Left for the owner: whether to edit the old Arctic entry itself. | — |
| P2 | Photo overlays (C12): outline, AP grid, CM/terminator in a cool colour that contrasts with warm planets (e.g. the focus teal #3EE0D0 or a pale cyan), moons in white/ink; keep amber only for "needs a look". | ½ day, check on Saturn/Jupiter/Mars/Venus |
| P3 | Link buttons (C14) in ink/secondary instead of system blue. | 15 min |
| P4 | Accent hue itself: if rust still feels "red" with it reduced to one button per view, try Arctic #8ED6FF (the alach.pl astro accent) as the app accent, side-by-side snapshots first. Owner's call. | 1 h |
| P5 | One primary action per view: Derotate (I1), Maps (I5), Process (Auto all in toolbar + Auto in Simple). | ½ day |
| P6 | Derotate Simple rework (I1, I2). | 1 day |
| P7 | Process Advanced layout (I3). | 1 day |
| P8 | Simulation inspector order + Save pictures sheet (I4). | ½ day |
| P9 | Maps: primary Make map, load the session's map (I5). | ½ day |
| P10 | Measure resets + pinned actions (I6). | ½ day |
| P11 | Capture Simple trimmed to 7 controls (I7); Stack inspector empty state (I8). | ½ day |
| P12 | Inspector consistency: header style, mode switch alignment, Collimate Simple/Advanced (I9, I10). | 1 day |
| P13 | Ephemeris table labels (I11), Night Overview layout (O1), snapshot env vars (O3). | ½ day |

## 5. Checks

- `./scripts/build_native_app.sh` (release build, clean-env self-test, tab-switch budget): **passed** —
  `SELFTEST OK (254 checks)`, `TABBENCH OK` (best revisits 132–221 ms, budget 250 ms; first visits ≤ 346 ms).
- No Python changed, so `uv run pytest` was not run.
- After P2–P13 (2026-12-12): release build passed again: `SELFTEST OK (254 checks)`, `TABBENCH OK`
  (best revisits 122–185 ms; first visits ≤ 348 ms). Snapshots of every view in
  `out/compare/ux-audit-2/after2/`, the Arctic trial in `out/compare/ux-audit-2/arctic/` (git-ignored).
