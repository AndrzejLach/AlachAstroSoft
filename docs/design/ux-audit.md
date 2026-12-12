# UX audit and simplification plan (2026-12-12)

The owner finds AlachAstroSoft complex to use. This document audits the SwiftUI app
(`native/AlachAstroMac/Sources/AlachAstroMac/`) as it is on `main` at 0.14.1, and proposes a plan to
simplify it. It is an audit and a plan only: no app code was changed.

**Method.** I read the code of every tab, Shell, Settings, Getting Started and the toolbar. I read
`CLAUDE.md`, `docs/design/*.md` and `docs/TESTERS.md`. I mapped seven journeys and counted their steps,
then scored the app against Nielsen's 10 heuristics and Apple's macOS HIG (sidebars, inspectors,
toolbars, Liquid Glass). I built the dev app (`native/AlachAstroMac/build_app.sh`) and took 16 dark and
light snapshots (`DEROT_SNAPSHOT_*`, under `caffeinate -d -u`) on a scratch copy of Saturn 2026-11-08
(16 measured `_conv` stacks). They are in `out/ux/` (git-ignored). Six of them, downscaled, are in
`docs/design/img/ux-audit/`. The window was the default 1320 × 820 unless noted.

Severity: **4** blocks or loses work · **3** causes errors or abandonment · **2** slows or confuses ·
**1** cosmetic. Frequency: **3** every session · **2** often · **1** sometimes. Priority = severity × frequency.

## Implementation status (2026-12-12, branch `claude/ux-audit-818956`)

All six phases are implemented on the branch (not pushed). What changed, by phase:

- **Phase 0, quick wins.** Rust accent on every toolbar toggle and prominent button (root `.tint`, F6);
  `Theme.err` red for errors, amber `run` darkened to #A35F00 in light mode (4.5:1 against the
  background); text on the primary actions; Process subtitle says "Original — no step on" or the recipe
  name; Derotate's frame-list footer gets a bar background; Measure's time source in words; "driver not
  fetched" messages for developers only (`BuildInfo`); Night presets have titles (`Preset.title`);
  Capture inspector in the order exposure → frame → record → display; ⌘S saves in Process; Getting
  Started asks what to do first and opens that view.
- **Phase 1, one session.** `SessionStore` + `GET /api/session/status` (service/session_api.py): one
  night for every step, opened with ⌘O (File → Open Session…, Open Recent Session) or a drop on
  Overview. A step bar under the toolbar of every Night view shows Overview → Stack → Measure → Derotate
  → Process with ✓ / ! / ↻ and a Next button. Hand-off banners ("Opened the stacks Stack just made ·
  Undo"). Capture → "Stack tonight's captures…" opens the recording folder as the session. A global
  `JobCenter` (every `runJob`): toolbar activity button with all jobs, elapsed time and an estimate,
  Dock badge, a notification for jobs over 20 s that end while the app is in the background.
- **Phase 2, three areas.** The toolbar switcher is Observe (Camera, Collimate) · Night (the step bar
  moves between steps) · Explore (Maps, Simulation, Ephemeris), ⌃⌘1–3; views ⌘1–⌘9 in the View menu
  (the second "View" CommandMenu is gone). The area remembers its last view. Maps is its own view: the
  map, polar views, ring maps and globe left Derotate's inspector and have their own stage (Derotate's
  result is never replaced by a map any more).
- **Phase 3, guided Night.** Night → Overview: drop zone + recent nights; "what was found" with the
  groups; the plan in one sentence (preset title + description; captures → "Stack and derotate the whole
  night", stacks → "As recommended"); "Also sharpen and colour each result (Process: Auto)"; one
  **Process night** button; results per group with fix links (to review in Measure with the review filter
  on, left-out stacks in Derotate, Open in Process, Make a map). Preset, outputs, more folders, dry run,
  log: Advanced.
- **Phase 4, simple and advanced.** Simple | Advanced at the top of the Capture, Stack, Measure,
  Derotate, Simulation and Process inspectors (remembered per view). Process Simple = Auto + five
  sliders (Sharpen, Noise reduction, Brightness, Contrast, Colour) mapped in
  `core/postprocess/controls.py` (`MACROS`, `apply_macros`, `POST /api/process/macros`); at their
  defaults Auto's recipe comes back unchanged (tests/test_process_macros.py).
- **Phase 5, accessibility, undo, help, CLI features.** VoiceOver labels on icon-only buttons, the step
  bar, job progress and charts (summaries); dimmed rows at ≥ 60 % opacity. Undo/redo (⌘Z / ⇧⌘Z) of
  outline edits in Measure and recipe changes in Process (a drag is one step). Help menu: workflow guide,
  keyboard shortcuts, command-line equivalents (Help.swift). File → Import WinJUPOS Measurements…,
  Simulation → "Use my own reference map…", Night → Advanced → "Save as preset…"
  (service/extras_api.py, tests/test_extras_api.py).

Not done: Derotate undo (its edits are ticks and a reference time; the recommendation's "Use" is the
reset), relative font sizes everywhere (Theme.brand sizes are still fixed points), a UI for the site in
Ephemeris (still its own field, F15).

---

## 1. Executive summary

AlachAstroSoft is powerful, accurate and fast. Each tab is well built on its own: tool tips are
everywhere, the empty states are friendly, jobs can be cancelled, and outputs never overwrite the
originals. The complexity the owner feels does not come from any one screen. It comes from the
**structure**: the app is a set of nine tools, one per phase of the project, laid side by side. It
is not shaped around the job a planetary imager actually does.

The five issues behind most of the friction:

1. **Nine equal tabs, shown as unlabelled icons.** At the default window width (1320 px) the tab
   switcher shows 9 bare symbols: labels appear only at ≥ 1640 px (`Shell.swift:180`). Their order
   mixes the night workflow (Stack → Measure → Derotate → Process) with tools you use once a season
   (Ephemeris, Collimate, Simulation). Nothing says which tabs are the main path.
2. **No visible pipeline.** The tabs pass results along silently (`outcomeGen` / `handedGen`), with
   gaps. Capture → Stack has no hand-off. Night hands off to nothing. A folder opened by hand is
   replaced without warning when an earlier step produces something new. There is no "Next step"
   button and no indication of where the folder on screen came from.
3. **Two ways to process a night, neither complete.** The Night tab runs a whole night but stops at
   unprocessed derotations, with presets named like CLI flags (`single-mid`, `series-20m`,
   `winjupos-like`). The tab-by-tab path takes about 4 tab switches, 2 folder dialogs, 3 waits and
   ~15 decisions.
4. **Everything is shown at once.** Inspectors show every control by default: Capture has 7 sections,
   Process 11 tools, and Derotate puts the recommendation, reference, rolling series, Venus colour,
   map and globe export in **one scrolling inspector**. Maps and globes, a headline feature, are
   hidden at the bottom of the Derotate inspector.
5. **The language is the developer's, not the user's.** On screen: `_conv`, `AS_P<pct>`, "lapl",
   "derot.toml [site]", "uv run python scripts/camera_sdks.py fetch zwo", "System III", "De / Ds",
   "Raw + preview", "Outputs", "drizzle", "AP size". They are accurate, but they presume you know the
   codebase or the tools it replaces (PIPP, AS!3, WinJUPOS).

There are also visual consistency defects that make the app feel less finished than it is. Since
the accent changed to Mars rust, success (rust) and warning/error (orange `#FFA62B`) are nearly the
same colour (contrast 1.31 : 1). Toolbar toggles and several prominent buttons still draw in **system
blue** next to rust ones. And there is **no undo** anywhere (no `UndoManager` in the app).

**The proposal** (§6) is phased. Each phase can ship on its own and keeps the performance rules of
`docs/design/performance.md`:

- **Phase 0, quick wins (≈ 3–4 days):** labels, colours, words, Measure "next to review", job-done
  notifications, Night presets in plain words, a sensible first tab.
- **Phase 1, one session and a step bar (≈ 1.5–2 weeks):** one session folder shared by every step,
  a Capture → Stack → Measure → Derotate → Process step bar with status and "Next", and visible
  hand-offs.
- **Phase 2, regrouped navigation (≈ 2 weeks):** three areas instead of nine tabs: *Observe*
  (Capture, Focus, ADC, Collimate), *Process* (the night pipeline) and *Explore* (Maps & Globe,
  Simulation, Ephemeris). Maps get their own view.
- **Phase 3, guided "Night" as the main path (≈ 2–3 weeks):** drop a folder (captures or stacks),
  see what was found and the recommendation, press one button, then review with direct "fix" links.
- **Phase 4, simple and advanced inspectors (≈ 1.5–2 weeks):** a short default set in Process,
  Stack, Derotate and Capture, with everything else under "Advanced".
- **Phase 5, accessibility, undo and polish (≈ 1–1.5 weeks).**

Target: a whole night from captures to a processed picture in **≤ 6 clicks and 1 dialog** (today
≈ 14 clicks, 2 dialogs, 4 tab switches), with no tab switch on the main path.

---

## 2. The app today, in one picture

| ⌘ | Tab | What it is for | How often the owner needs it |
|---|-----|----------------|------------------------------|
| ⌘1 | Capture | Live camera, record SER, focus helper, ADC helper | Every observing night |
| ⌘2 | Night | Batch: whole night with a preset | Every processing session (could be the main path) |
| ⌘3 | Stack | SER/AVI → stacks (PIPP + AS!3) | Every session |
| ⌘4 | Measure | Planet outline per stack | Every session (mostly to check) |
| ⌘5 | Derotate | Derotation **+ rolling + Venus colour + maps + globe** | Every session |
| ⌘6 | Process | Post-processing recipe, animations, map processing | Every session |
| ⌘7 | Simulation | Simulated view next to the image | Sometimes |
| ⌘8 | Ephemeris | Geometry table | Rarely |
| ⌘9 | Collimate | Collimation helper | A few times a season |
| ⌘, | Settings | Setups, scopes, cameras, site | Once, then rarely |

On top of that: the setup menu in the toolbar, Getting Started (app menu), the Venus Filters sheet,
the Combine-nights sheet, the window picker sheet and the star simulator window.

Hand-offs between steps that exist in code (`grep outcomeGen`):

```
Capture ──(none)──▶ Stack ──▶ Measure ──▶ Derotate ──▶ Process
                                  │            │            ▲
Night ──(none)                    └──▶ Simulation ◀──────────┘
```

---

## 3. Journeys

Counted from the code paths and checked against the snapshots. "Click" = a click or key press that
moves the task on. Scrolling and reading are not counted. "Decision" = a control the user must
understand to be confident in the result, even if the default is kept.

### J1. A whole night: captures → derotated, processed picture

**Path A, tab by tab (the path the tabs suggest).**

| # | Where | Action | Clicks | Dialogs | Decisions |
|---|-------|--------|-------:|--------:|----------:|
| 1 | Stack (⌘3) | Open (toolbar icon) → pick the captures folder | 2 | 1 | – |
| 2 | Stack | Keep rule (Rules/Percent/Frames), AP size, drizzle, `_conv` | 0 | – | 4 |
| 3 | Stack | "Stack all" (icon only) → wait | 1 | – | – |
| 4 | Measure (⌘4) | Tab switch: the newest `AS_P*` folder opens on its own (nothing says so) | 1 | – | – |
| 5 | Measure | "Auto-measure all" → wait; scan the list for "review" badges | 1 | – | 1 |
| 6 | Derotate (⌘5) | Tab switch; read the recommendation card (8–12 bullet reasons) | 1 | – | – |
| 7 | Derotate | Apply / Edit / **Derotate now** (or toolbar Preview, or Save image / Save series) | 1 | – | 3 (which button, outputs, view) |
| 8 | Process (⌘6) | Tab switch: the saved derotation opens on its own | 1 | – | – |
| 9 | Process | "Auto all" → look → maybe change a tool among 11 in 4 groups | 1 | – | 2+ |
| 10 | Process | "Save image" (icon only) | 1 | – | – |
| | | **Total** | **≈ 11–14** | **1** | **≈ 10–15** |

Plus 3 waits with no notification when the app is in the background, and 4 tab switches with 9
unlabelled icons to choose from.

Friction:
- Step 2: four stacking decisions before the user has seen a single frame. "AP size", "drizzle" and
  "Sharpened twin (_conv)" are AS!3 vocabulary (`StackView.swift:420-430`). See
  [05-stack](img/ux-audit/05-stack.jpg).
- Step 4: the hand-off is invisible, and the Measure title just says the folder name (e.g. `AS_P25`).
  If the user had opened another folder in Measure, it is silently replaced
  (`MeasureView.swift:24-39`).
- Step 5: there is no "show only frames to review" filter and no "next to review" command. "Accept &
  next" moves to the next frame in list order (`MeasureStore.acceptAndNext`).
- Step 7: the Derotate screen offers **seven** run-like buttons: toolbar Preview (eye icon), Apply,
  Edit, Derotate now, Preview, Save image, Save series ([08-derotate](img/ux-audit/08-derotate.jpg)). The
  recommendation card says "window ±30 min · 13 of 16 stacks" while the Reference section below shows
  "Window 20 min" and the subtitle "16 of 16 frames in use": the user cannot tell which one will run.
- Step 9: Process opens neutral (every step off) but the subtitle says "recipe auto"
  (`ProcessView.swift:24`, [09-process](img/ux-audit/09-process.jpg)).

**Path B, the Night tab.**

| # | Action | Clicks | Dialogs | Decisions |
|---|--------|-------:|--------:|----------:|
| 1 | Night (⌘2) → "Add night folder…" → pick | 2 | 1 | – |
| 2 | Preset: pick one of 9 names (`stack-and-derotate`, `single-mid`, `series-20m`, `winjupos-like`, `rolling-5-anim`…) whose description is cut to one line | 1 | – | 1 (hard) |
| 3 | Outputs: Raw + preview / Raw only (main) / Preview only (_conv) | 0–1 | – | 1 |
| 4 | Process (play icon) → wait; log in monospaced text | 1 | – | – |
| 5 | Switch to Process, Open folder… → find `derotated/` by hand (no hand-off from Night) | 3 | 1 | – |
| 6 | Auto all → Save image | 2 | – | 1+ |
| | **Total** | **≈ 9–10** | **2** | **≈ 4** |

Friction: the Night tab is the closest thing to the "one click" the project goal promises, but it is
the second tab, styled as an expert batch tool ([04-night](img/ux-audit/04-night.jpg)), ends before
processing, and leaves the result to be found by hand.

### J2. Stack only

Stack (⌘3) → Open → folder dialog → (Analyse) → Stack all → wait → Reveal in Finder (inspector).
**4–5 clicks, 1 dialog, 4 decisions.** It works. The friction is vocabulary and the icon-only toolbar:
"Analyse", "Stack selected" and "Stack all" are three similar stack icons, and the two toggles draw
in system blue next to a rust button. The empty-state copy ("Stacking replaces PIPP + AutoStakkert!3")
speaks to people who know those tools. If the folder holds stacks rather than captures, the user gets
"No captures" twice (sidebar and stage) with no pointer to the tab that wants this folder (Measure).

### J3. Measure a folder and fix one frame by hand

⌘O (or the Open Session icon) → dialog → Auto-measure all → wait → scroll the list for an orange
"review" badge → select it → drag the outline, ⇧-scroll for the radius, `[ ]` to rotate, or the four
sliders → ↩ (stage) or ⌘↩ (inspector) to accept.
**≈ 5 clicks + a visual scan of N rows, 1 dialog.**

Friction:
- No filter or sort by status and no "next frame to review" (⌘↓ or similar). On a 60-stack night
  this is the slowest part.
- The thumbnails (44 px) of every Saturn stack look the same. The time and the quality score are the
  only real differences ([07-measure-edit](img/ux-audit/07-measure-edit.jpg)).
- Number formats disagree: inspector fields follow the locale (`324,06`), the HUD and badges do not
  (`324.06 px`, `0.83`).
- The keyboard help is one long caption at the bottom of the inspector, cut off at 1320 × 820.
- "Reset outline" exists, but there is no undo of individual edits and no way to undo an accepted
  outline (the sidecar is written at once).
- The time source shows as "filename" in the header: correct, but it reads as a bug.

### J4. Make a map and a globe

Derotate (⌘5) → scroll the inspector past Recommended preset, Reference and Rolling → **Map**: tick
the projections, Resolution, From (`_conv`/raw), Grid, Neutral colour → Make map → wait → "Show" picker
→ the **Globe animation** section appears under it: Turn, Shading, fps, Size, Space around, formats,
WebP quality → Export → wait. Optional: "Process map…" (jumps to Process in map mode), "Process
rings…", "Processed map" switch, "Combine nights…" sheet, "Copy sessions table".
**≈ 4 clicks with defaults, ≈ 15 controls in view, all inside a tab called "Derotate".**

Friction: the feature cannot be found by name (no Map tab, no menu item, no toolbar button). It
lives in an inspector that is already long. The globe preview and its export settings sit in the same
scroll. "Process map…" sends the user to another tab, and coming back is manual.

### J5. Set up a capture with the camera

Capture (⌘1) → pick the camera in the sidebar → Start preview → Target (or "Highest") → exposure,
gain, ROI → (Focus helper toggle) → (Set up the ADC) → Record.
**≈ 6–8 clicks, 0 dialogs, 6–10 decisions.** This journey is in good shape: live HUD, histogram,
seeing trace, expected disc size and per-target presets ([03-capture-sim](../../out/ux/03-capture-sim.png)).

Friction:
- The inspector order is Record, **ADC**, Exposure, Frame, USB, White balance, Display. The ADC helper
  (a once-per-night setup task) sits above exposure (the thing you change constantly).
- The toolbar's Record / Preview / Focus helper / Night vision are icon-only.
- A developer instruction is shown to users in the camera list: "ZWO camera SDK not installed (run:
  uv run python scripts/camera_sdks.py fetch zwo)" (`ZWO.swift:30`, also `ToupTek.swift:72`,
  `PlayerOne.swift:48`; [02-capture-empty](img/ux-audit/02-capture-empty.jpg)).
- With no camera, the whole inspector is still shown and enabled, beside a "No camera" warning.
- Recordings do not hand off to Stack, although "Ingest + grade each recording" prepares them for it.

### J6. Collimation

Collimate (⌘9) → choose a source: Camera / Live window / Watch folder (three icon-only toolbar buttons)
→ (needs a setup with a scope type) → follow the probe instructions (turn A, record, turn B, record)
→ advice on the cell diagram → "I made these turns" → repeat.
**≈ 3 clicks to start, then 2 per iteration. Good guidance** ([12-collimate](../../out/ux/12-collimate.png)).

Friction: there are two ways to record a turn (the advice button "I turned A 1/8" and the "Record a
turn" section with Screw / Amount / Direction / Record), so it is unclear which to use. The camera
source depends on the Capture tab ("set exposure and gain in the Capture tab"), so you switch tabs
in the dark. The simulator, the best way to learn the tool, is an unlabelled cube icon.

### J7. First launch

The app opens on **Capture** (the first tab, `Shell.swift:105`), even for the many testers whose
camera is not supported or who only process. The Getting Started sheet lists three things
([01-welcome](../../out/ux/01-welcome.png)):

- Telescope and camera → opens Settings → Scopes, then Cameras, then Setups (3 panes and a Save
  button, in an order the user has to discover).
- Capture folder → **already ticked** (`Welcome.swift:24`, `done: true`), whether or not the user has
  chosen it.
- Observing site → Settings → Site.

Then "Get Started" closes the sheet and leaves the user on an empty Capture tab. Nothing asks the
question that decides the path: *do you want to capture, or to process files you already have?*

**Count:** ≈ 12–20 clicks to set up a scope, a camera and a setup. After that, the next step is not
obvious.

### Journey summary

| Journey | Clicks today | Dialogs | Tab switches | Decisions | Target (§6) |
|---------|-------------:|--------:|-------------:|----------:|-------------|
| J1 Whole night (tabs) | 11–14 | 1 | 4 | 10–15 | ≤ 6 clicks, 1 dialog, 0 switches, ≤ 3 decisions |
| J1 Whole night (Night tab) | 9–10 | 2 | 1 | 4 | same |
| J2 Stack only | 4–5 | 1 | 0 | 4 | 3 clicks, 1 decision |
| J3 Fix one frame | 5 + scan | 1 | 0 | 2 | 3 clicks, no scan (⌘↓ next to review) |
| J4 Map + globe | 4 (15 controls) | 0 | 0–2 | 6+ | 2 clicks from a Maps view |
| J5 Capture | 6–8 | 0 | 0 | 6–10 | same clicks, ≤ 5 controls shown |
| J6 Collimation | 3 + 2/iter | 0 | 0–1 | 3 | same, one way to record a turn |
| J7 First launch | 12–20 | 0 | – | 6 | ≤ 8 clicks; ends on the right tab |

---

## 4. Findings, ranked

Each finding: priority (S × F), heuristic or HIG reference, evidence, recommendation.
N# = Nielsen heuristic (1 visibility of status, 2 match with the real world, 3 user control and
freedom, 4 consistency, 5 error prevention, 6 recognition over recall, 7 flexibility, 8 minimalist
design, 9 error recovery, 10 help).

### F1. The pipeline is invisible; hand-offs are silent and incomplete — **12** (S4 × F3)
N1, N3, N6.
- Evidence: hand-offs only via `outcomeGen`/`handedGen` in `MeasureView.swift:24-39`,
  `DerotateView.swift:64-71`, `ProcessView.swift:63-75`; none from Capture or Night. A user's own
  folder is replaced without notice when the earlier step produces something new. No "Next" button
  anywhere. The title shows only a folder name (`session`, `AS_P25`).
- Recommendation: **one session per window** (Phase 1). Every step reads the same session folder
  (and its sub-folders: captures → `stacks/AS_P*` → `measurements/` → `derotated/` → `_proc`). Show a
  **step bar** under the toolbar: Capture · Stack · Measure · Derotate · Process, each with a status
  (not started / done / needs review / out of date) and a "Next: Derotate ▸" button at the end of each
  step. When a step loads a new outcome, say so ("Loaded 16 stacks from Stack · Undo"), never
  silently.

### F2. Nine equal tabs, unlabelled at the default width — **12** (S3 × F3, rises to S4 for new users)
N6, N8, HIG *Toolbars* (prefer text labels or tool tips when icons are not universally understood) and
*Segmented controls* (≈ 5–7 segments).
- Evidence: `TabPicker.labelsWidth = 1640` (`Shell.swift:180`); at 1320 px every snapshot shows 9
  icons. `circle.dashed` (Measure), `arrow.triangle.2.circlepath` (Derotate), `square.split.2x1`
  (Simulation) and `target` (Collimate) do not explain themselves. The order interleaves daily and
  seasonal tools.
- Recommendation: Phase 0, show labels for the **five pipeline tabs** and move Simulation, Ephemeris
  and Collimate into a "More" menu / their own area, so the labelled control fits at 1320 px. Phase 2,
  three areas (*Observe · Process · Explore*), each with its own short set of views (§5.2).

### F3. Two incomplete ways to process a night; Night presets in CLI language — **12** (S4 × F3)
N2, N5, N8.
- Evidence: `NightView.swift`: preset picker of raw names (`presets.py:70-120`), description on one
  truncated line ([04-night](img/ux-audit/04-night.jpg)); "Outputs: Raw + preview / Raw only (main) /
  Preview only (_conv)"; ends at derotation; `NightStore.reveal()` opens Finder, no hand-off to
  Process; the subtitle says "1 folders · 1 groups".
- Recommendation: Phase 0, plain preset names and descriptions shown in full ("Stack and derotate
  the whole night", "One picture at mid-session", "A series every 2 minutes", "Rolling animation",
  "Venus UV + IR", "Measure only"); hide "Outputs" under Advanced, default Raw + preview; hand the
  result to Process. Phase 3, make it the guided main path (§5.3).

### F4. Every control shown at once; maps hidden in Derotate — **9** (S3 × F3)
N8, HIG *Inspectors* (show what is relevant to the current selection; use disclosure for the rest).
- Evidence: Derotate inspector = Recommended preset + Reference + Rolling + (Venus) Colour + Map +
  Globe (`DerotateSidebar.swift:12-16`, `DerotateMapSection.swift`, `DerotateGlobeSection.swift`);
  Process shows 11 tools with every slider, dimmed when off (`RecipeInspector.swift`); Capture shows 7
  sections; Stack shows AP size, drizzle and `_conv` before any capture is analysed.
- Recommendation: Phase 2, move **Maps & Globe** to its own view (J4 by name). Phase 4, a *Simple*
  default per inspector (§5.4) with "Advanced" disclosure. Remember the user's choice per tab
  (`@AppStorage`).

### F5. Developer language on screen — **9** (S3 × F3)
N2, N10.
- Evidence (all visible in snapshots or strings): "ZWO camera SDK not installed (run: uv run python
  scripts/camera_sdks.py fetch zwo)" (`ZWO.swift:30`); "no observer location (derot.toml [site] or
  notes.md): altitude rules skipped" (recommendation card); "Sharpened twin (_conv)"; "Preview only
  (_conv)"; "Stacks go to AS_P<percent>"; "recommend_rules.yaml: 25 %…" in the Keep tool tip
  (`StackView.swift:352`); "lapl6_ap38" file names as the only list label in Process and Simulation;
  "System III"; "De (graphic)"; "Weights = (score/100)^2"; Ephemeris columns `planet`, `utc`.
- Recommendation: a short **glossary pass** (Phase 0) with a rule: file names, config keys and CLI
  commands never appear in UI text; use the domain word and put the technical one in the tool tip.
  Proposed words: `_conv` → "sharpened copy"; raw → "unsharpened"; AS_P25 → "best 25 %"; AP size →
  "Alignment detail (Auto)"; drizzle → "Upsample (drizzle)"; De/Ds → "Earth / Sun latitude (De / Ds)";
  System III → "Longitude system: III (radio)". The SDK message → "ZWO driver missing from this build"
  in user builds, with the CLI hint only in dev builds.

### F6. Colour semantics collapsed after the accent change; system blue leaks in — **9** (S3 × F3)
N4, HIG *Color* (do not use the same colour for different meanings; app accent consistently),
WCAG 1.4.1 / 1.4.11.
- Evidence: `Theme.astro` `#FF7A59` (accent, success ticks, primary buttons) vs `Theme.run` `#FFA62B`
  (review badges, unsaved, errors, warnings): contrast between them **1.31 : 1**, and both hues fall
  together for deuteranopes. `JobProgressView` shows done = rust tick and error = orange octagon
  (`JobProgress.swift:31-33`). Toolbar `Toggle`s draw **system blue** when on (Measure "Outline",
  Derotate "Session analysis", Stack "Show stack"/"AP grid", Process "Histogram": snapshots 05, 07,
  08, 09). `.borderedProminent` / untinted `.glassProminent` buttons are blue (Getting Started,
  Settings Save, empty-state "Open…" buttons: `Welcome.swift:37`, `EquipmentView.swift:306,353,669`,
  `StackView.swift:165`, `Capture/CaptureView.swift:27`…). Light theme: `run` `#C77700` on `#F2F2F2`
  is **3.09 : 1** (fails AA for the Night log's error text).
- Recommendation (Phase 0): give error/warning its own hue that is not orange (e.g. a red
  `#FF5C5C` dark / `#C62828` light, plus an icon, which is already there), keep amber only for "needs
  review"; tint every toolbar toggle and prominent button with `Theme.astro` (one modifier, e.g.
  `.alachTint()`), or check that `Theme.installAccent()` covers `NSSegmentedControl` / toolbar items.
  Raise `run` light to ≥ 4.5 : 1 (`#A35F00`).

### F7. Long jobs: feedback only in the tab that started them, no notification — **8** (S2 × F3 → S4 when a job is missed)
N1.
- Evidence: `JobProgressView` is an overlay inside each tab; no `UserNotifications` or Dock badge in
  the app (`grep` finds none). A Night or Stack job of minutes gives no sign in other tabs or when the
  app is in the background. The progress capsule shows no elapsed or remaining time.
- Recommendation (Phase 0–1): a global activity item in the toolbar (spinner + count, popover with all
  jobs and Cancel); elapsed time and an estimate from `fraction`; a user notification and Dock badge
  when a job of more than ~20 s ends or fails, with "Show result".

### F8. No undo; only "reset" — **8** (S4 × F2)
N3, N5, HIG *Undo and redo*.
- Evidence: no `UndoManager` anywhere. Measure writes the sidecar on accept; Process slider changes,
  recipe loads and "Auto all" cannot be undone except by "reset to neutral"; frame exclusions in
  Derotate cannot be undone.
- Recommendation (Phase 5, the Process part earlier): register undo for outline edits and accepts
  (keep the previous sidecar in memory), recipe changes (snapshot the recipe JSON per change, coalesced
  per drag) and Derotate selection. ⌘Z / ⇧⌘Z in the Edit menu.

### F9. Measure has no review queue — **6** (S2 × F3)
N7.
- Evidence: `FrameList` has no filter or sort; `acceptAndNext` goes to the next row.
- Recommendation (Phase 0): a status filter (All / To review / Manual) in the list header; "Next to
  review" ⌘↓ and "Accept & next to review"; review count in the subtitle ("16 measured · 2 to review").

### F10. Derotate: too many run buttons, recommendation vs settings unclear — **6** (S3 × F2)
N4, N5, N8.
- Evidence: [08-derotate](img/ux-audit/08-derotate.jpg): toolbar Preview + card Apply/Edit/Derotate now +
  Reference Preview/Save image/Save series; card "±30 min · 13 of 16" vs Window 20 min and "16 of 16
  frames in use". The window is ±half in one place and a full width in the other. The bottom bar of
  the frame list ("Auto select", "min score") overlaps the last row
  (`Derotate/DerotateFrameList.swift:41-46`).
- Recommendation: one **primary action** "Derotate" (⌘↩) that renders what is shown, and a menu
  next to it for "Save series" and "Rolling series…". The recommendation card becomes a banner at the
  top: "Recommended: 13 of 16 stacks, ±30 min around 20:50 — [Use] [Show why]". Once used, the settings
  below show the same numbers. Use one wording for the window (± minutes). Fix the overlap with a
  background on the inset bar.

### F11. First launch: wrong first tab, false tick, no "what next" — **6** (S3 × F2; F1 for the owner, F3 for testers)
N1, N2, HIG *Onboarding* (fast, optional, useful).
- Evidence: `AppModel.init` always selects `.capture` (`Shell.swift:105`); `select()` saves the tab in
  `UserDefaults` ("tab") but nothing reads it back (`Shell.swift:114-117`); "Capture folder" is ticked
  by default (`Welcome.swift:24`).
- Recommendation (Phase 0): Getting Started asks "What do you want to do first?" → *Capture with my
  camera* / *Process captures (SER/AVI)* / *Process stacks (TIFF)*, and opens that step. Only tick
  "Capture folder" after a choice or when the default folder exists. Return to the last used area on
  later launches (the decision to "start empty" concerns the session, not the tab). Settings: a
  single "Add my equipment" flow (scope → camera → barlow/ADC → saved setup) instead of three panes and
  a Save button.

### F12. Icon-only toolbar actions — **6** (S2 × F3)
N6, HIG *Toolbars*.
- Evidence: every tab's primary and secondary actions are icons with a tool tip (Night's
  Clear/Dry run/Reveal/▶; Stack's Analyse/Stack selected/Stack all; Process's Save/Apply to
  folder/Animation; Collimate's three sources). The prominent ▶ in Night does not say "Process".
- Recommendation (Phase 0): the one primary action per tab gets a text label (`.labelStyle(.titleAndIcon)`
  on the glassProminent button: "Process night", "Stack all", "Auto-measure", "Derotate", "Save");
  secondary actions move into a "…" menu where they read as words. Turn on "Icon and Text" in the
  toolbar's context menu (`toolbar(id:)` gives users customisation for free).

### F13. Folders opened per tab; ⌘O only opens Measure — **6** (S2 × F3)
N4, N7.
- Evidence: `Open Session…` (⌘O) calls `measure.chooseFolder()` whatever tab is shown (`App.swift:105-108`);
  Stack, Derotate, Process, Simulation, Night and Collimate each have their own Open; Stack opened on a
  folder of stacks says "No captures".
- Recommendation: Phase 0, ⌘O opens in the current step; a folder of the wrong kind offers the right
  step ("These are stacks. Open in Measure?"). Phase 1, one session per window (F1), with File → Open
  Recent.

### F14. Process: neutral start labelled "recipe auto"; file list of identical names — **4** (S2 × F2)
N1, N4.
- Evidence: `ProcessView.swift:24` subtitle `"recipe \(store.builtin)"` shows "auto" while every step
  is off; file lists in Process and Simulation show the long file name, cut after "Saturn_l…", with no
  time or thumbnail ([09-process](img/ux-audit/09-process.jpg)), while Measure and Derotate show "20:38:18 UT".
- Recommendation: subtitle "No processing yet · Auto all to start" until something is on; one shared
  `FrameRow` style (time, thumbnail, status) in every list.

### F15. Three sources for the observing site — **4** (S2 × F2)
N4.
- Evidence: Ephemeris shows a site as a raw "lat,lon,elev" text field
  ([11-ephemeris](../../out/ux/11-ephemeris.png)); the Derotate recommendation says "no observer location
  (derot.toml [site] or notes.md)"; Getting Started and Settings → Site use `api/site`.
- Recommendation: one site (Settings → Site); Ephemeris and the recommendation read it and say
  "Site: <name> (Settings)" with an override only under Advanced; the recommendation warning
  links to Settings → Site.

### F16. Collimation: two ways to record a turn — **3** (S1 × F3 during a session, S3 when wrong)
N4, N5.
- Evidence: "I turned A 1/8" in Advice and the "Record a turn" section (`CollimateInspector.swift`).
- Recommendation: one "I made this turn" button in the advice; manual entry under "Record another
  turn…" disclosure.

### F17. Capture inspector order and state — **4** (S2 × F2)
N8.
- Evidence: Record → ADC → Exposure → Frame → USB → White balance → Display (`CaptureInspector.swift:10-37`);
  every section enabled with no camera.
- Recommendation: Exposure → Frame → Record → Display; ADC, USB, white balance under "Setup &
  advanced"; disable or collapse the inspector until a preview runs.

### F18. Keyboard: no menu for actions; a second "View" menu — **4** (S2 × F2)
N7, HIG *The menu bar* (every command in a menu; standard menus not duplicated).
- Evidence: `CommandMenu("View")` adds a second View menu next to the system one (`App.swift:109`);
  tab actions (Auto-measure, Derotate, Save image, Auto all, Stack all, Record) are only toolbar
  buttons; ⌘↩ means "Accept & next", "Preview", "Process" or "Compute" depending on the tab; Process
  has no ⌘S.
- Recommendation: put tabs in the system View menu (`CommandGroup(replacing: .toolbar)` or `after:
  .sidebar`), add a per-step menu ("Night", "Frame", "Image") with the step's actions and shortcuts:
  ⌘S save (Process, Measure accept), ⌘R run the step, ⌘↓/⌘↑ next/previous frame, ⌘E export.

### F19. Accessibility: almost no VoiceOver labels — **4** (S2 × F2; S4 for a VoiceOver user)
WCAG 1.1.1, 4.1.2; HIG *Accessibility*.
- Evidence: `accessibility` appears in 5 places in the app (`ProcSlider.swift`, `GlobeView.swift`,
  `Shell.swift`). Canvas overlays (outline, AP grid, collimation donut), charts (session chart,
  seeing trace, histograms, quality curve) and status badges ("0.91", coloured dots, "unsaved" dot)
  have no labels or values. Fixed font sizes via `Theme.brand(13)` everywhere (no Dynamic Type; on
  macOS this means the system "text size" setting is ignored in lists). Disabled tool rows at 40 %
  opacity are below 3 : 1 ([09-process](img/ux-audit/09-process.jpg)).
- Recommendation (Phase 5): label every icon-only button (the `Label` already has a title: check
  `labelStyle(.iconOnly)` paths keep it); `.accessibilityValue` on badges ("quality 0.91, measured
  automatically"); `.accessibilityRepresentation` / `accessibilityChartDescriptor` for charts; use
  `.font(.body)` styles scaled from Geist via `Font.custom(_:size:relativeTo:)`; disabled rows at
  ≥ 60 % opacity.

### F20. Settings and paths — **3** (S1 × F3)
N2, N8.
- Evidence: Settings footer shows the full path `/Users/<name>/Library/Application Support/…/equipment.toml`
  ([13-settings](../../out/ux/13-settings.png)); explicit Save/Revert (macOS settings normally apply at
  once); the setups list is a narrow column in a wide empty pane.
- Recommendation: apply on change (keep validation), a "Show in Finder" link instead of the path, and
  the guided "Add equipment" flow (F11).

### F21. Features only in the CLI (discoverability) — **3** (S1 × F3)
N7, N10.
- CLI-only today: `import-winjupos` (WinJUPOS `.ims` → sidecars), `align-rgb` copies, `analyze` /
  `recommend` reports (`session.analysis.json`), user night presets (`presets.py save_user_preset`),
  `refmaps add/remove` (your own reference map), `map-sessions --link`, `kernels download`,
  `collimate watch`, `ingest --ser` (cropped SER).
- Recommendation: add the two that owners of WinJUPOS data need (Import WinJUPOS measurements… in
  File; "Use my own reference map…" in Simulation); "Save as preset…" in the Night area; a Help menu
  item "Command line…" listing the CLI equivalents of what is on screen (copy button), so power users
  can script what they just did.

### F22. Status words and units vary across tabs — **2** (S1 × F2)
N4.
- Evidence: "Inspector" / "Options" / "Settings" / "Controls" / "Recipe" / "Advice" / "Summary" all
  name the same trailing-sidebar toggle; "Open", "Open Session", "Open measured folder", "Add folder",
  "Open folder…" for the same action; "Score" (Derotate) vs "quality" (Measure) for related numbers.
- Recommendation: one name for the inspector toggle ("Inspector", ⌥⌘I as in Apple apps), one
  "Open…", and a glossary entry for score vs quality.

### F23. No help beyond tool tips — **2** (S1 × F2)
N10.
- Evidence: no Help book; `docs/TESTERS.md` and the README live outside the app.
- Recommendation (Phase 5): Help menu → "Getting Started", "Workflow guide" (one page per step,
  bundled HTML from the docs), "Keyboard shortcuts" sheet.

What works well and must be kept: the tool tips on every control (0.25 s delay), per-target capture
presets, the reasoned recommendation, non-destructive outputs (`_proc_v2`…), empty states with an
action, cancel on every job, the shared zoom across tabs, night vision, and the collimation guidance
wording.

---

## 5. Recommendations: quick wins vs structural changes

### 5.1 Quick wins (each ≤ 1 day, no structural change)

| # | Change | Fixes | Files |
|---|--------|-------|-------|
| Q1 | Labels on the 5 pipeline tabs; Simulation, Ephemeris, Collimate in a "More" menu at < 1640 px | F2 | `Shell.swift` (TabPicker) |
| Q2 | Error colour ≠ accent ≠ review amber; tint all toolbar toggles and prominent buttons | F6 | `Theme.swift`, a `ViewModifier`, ~12 call sites |
| Q3 | Plain Night preset names + full description; hand the result to Process | F3 | `presets.py` (description/title only), `NightView.swift` |
| Q4 | Text labels on each tab's primary action | F12 | 9 views |
| Q5 | Measure: status filter, ⌘↓ next to review, review count in subtitle | F9 | `MeasureView.swift`, `MeasureStore.swift` |
| Q6 | Global job indicator + notification + Dock badge on finish | F7 | `JobProgress.swift`, `Service.swift`, AppDelegate |
| Q7 | Developer strings out of user builds (SDK hints, config paths, file-name jargon) | F5 | `ZWO.swift`, `ToupTek.swift`, `PlayerOne.swift`, recommendation text in `core/recommend` |
| Q8 | Getting Started: "What first?" choice, no false tick; open on that step | F11 | `Welcome.swift`, `Shell.swift` |
| Q9 | ⌘O opens in the current tab; wrong folder kind → offer the right tab | F13 | `App.swift`, stores' `open` |
| Q10 | Process subtitle; Derotate list overlap; single wording for the window | F10, F14 | `ProcessView.swift`, `DerotateFrameList.swift`, `DerotateSidebar.swift` |
| Q11 | Tabs into the system View menu; ⌘S in Process | F18 | `App.swift` |
| Q12 | Capture inspector order; disabled when no preview | F17 | `CaptureInspector.swift` |

### 5.2 Structural: three areas instead of nine tabs

```
 Observe                    Process                                   Explore
 ───────                    ───────                                   ───────
 Camera (Capture)           [ Capture ▸ Stack ▸ Measure ▸ Derotate ▸ Process ]   Maps & Globe
 Focus · ADC (in Camera)      step bar with status, one session         Simulation
 Collimate                  Night (guided run of the whole bar)       Ephemeris
```

- The toolbar centre becomes a 3-segment control (*Observe · Process · Explore*), always labelled
  (fits at 900 px). Inside an area, the views are a short segmented control or the step bar.
- **Keep the performance rules**: each view still has its own kept `NSHostingController` (TabRoot,
  `AppDelegate.host(for:)`); the area switch is just a second level of the same `AppTab` selection,
  so a revisit stays a controller swap (< 250 ms, `DEROT_TABBENCH_BUDGET`). The `.id(TabPicker.style)`
  workaround can go once the switcher no longer changes form with the width.
- **Maps & Globe** gets its own view: the map list of the session (or a combined set), a large map or
  globe on the stage, and an inspector with Make map · Globe · Rings · Combine nights · Sessions
  table. The Derotate inspector keeps only derotation.
- **Ephemeris** stays as a view in Explore, but also as a small "Geometry now" popover from the setup
  menu, which is where the owner usually wants CM and De.
- ⌘1–⌘3 switch areas; ⌘⌥1–5 the steps; the old ⌘1–⌘9 map onto these for a release with a note.

### 5.3 Structural: guided Night as the main path

The Night view becomes the **front door** of the Process area:

1. **Drop a folder** (or File → Open, or "Open last night"). The service already finds groups
   (`api/night/plan`). Detect what it holds: captures, stacks, measured stacks, derotations.
2. **What was found** card per group: planet, time span, number of captures/stacks, a thumbnail of
   the best frame, and the recommendation in one sentence ("Saturn · 16 stacks · 34 min → one picture
   at 20:50 from 13 stacks, ±30 min"). Choices as words: *One picture* · *A series* · *Animation* ·
   *Map* (map optional, checkbox). Advanced: the preset list as today.
3. **One button**: "Process night". Progress per step on the step bar, with time left.
4. **Review**: the result picture(s) large; a strip of warnings with direct links: "2 frames need a
   look → Measure (filtered)", "Seeing worse after 21:04 → 3 stacks left out (Change)", "No site →
   Settings". "Fine-tune" opens Process with the picture; "Save" writes `_proc`.

This reuses existing jobs (`night`, `stack`, `measure`, `derotate`, `process` with `auto`). It needs
one new service piece: the night job continuing into `process --recipe auto` and returning the
outputs per group. Python changes belong to `core/batch` and `service/`, not `core/stack/`.

### 5.4 Structural: simple and advanced inspectors

| Tab | Simple (default) | Advanced (disclosure, remembered) |
|-----|------------------|-----------------------------------|
| Stack | Keep: Auto / best % (one field) | AP size, drizzle, sharpened copy, Analyse only |
| Measure | Status, Auto-fit, Accept, mirror | the four sliders, ephemeris facts |
| Derotate | Recommendation banner, reference time, window (±min), Derotate | system, view, outputs, weights, series step, rolling |
| Process | Auto all; Sharpen, Noise, Brightness, Contrast, Colour (5 "macro" sliders mapped onto the recipe); palette | the 11 tools as today |
| Capture | Target, exposure, gain, ROI, limit, Record | bit depth, bin, flip, USB, white balance, display, ADC, follow, ingest |
| Simulation | Map, compare mode, outlines | light, rings, moons, look, offset fit |

The Process "macro" sliders are the delicate part: each must drive a documented subset of recipe
values (e.g. *Sharpen* → wavelet layer 1–3 gains + dering on at a fixed ratio; *Noise* → denoise
strength), starting from Auto's values, so Auto stays the reference. Write them in
`core/postprocess/controls.py` next to `GROUPS`, so the CLI recipe and the app agree.

---

## 6. Phased optimisation plan

Effort for one developer familiar with the codebase. Every phase ends with the release build, the
self-test (`scripts/native_selftest.sh`) and the tab bench within budget (≤ 250 ms per revisit).

| Phase | Content | Effort | Done when |
|-------|---------|--------|-----------|
| **0 Quick wins** | Q1–Q12 | 3–4 days | Snapshots show labelled tabs at 1320 px; no blue controls; no CLI or file-name strings in user builds; J3 needs no scan |
| **1 One session + step bar** | Session model in `AppModel` (one folder, stage outcomes derived from the folder tree, not from `outcomeGen`); step bar with status and Next; hand-off banners with Undo; Capture → Stack hand-off; global jobs popover | 1.5–2 weeks | J1 Path A has 0 folder dialogs after the first; every step shows where its input came from |
| **2 Areas** | Observe / Process / Explore; Maps & Globe view (move `DerotateMapSection`, `DerotateGlobeSection`, `MapCombine` there); View menu and per-step menus with shortcuts | 2 weeks | 3 labelled areas at 900 px; J4 reachable by name in ≤ 2 clicks; TabBench passes |
| **3 Guided Night** | Night as the front door (detect, found-card, one button, review with fix links); night job continues into processing; plain presets | 2–3 weeks | J1 ≤ 6 clicks, 1 dialog, 0 tab switches; self-test drives it on the synthetic session |
| **4 Simple / advanced** | Inspectors per §5.4; Process macro sliders in `controls.py` with tests | 1.5–2 weeks | Default inspectors show ≤ 8 controls each; Auto output unchanged (byte test) |
| **5 Accessibility, undo, help** | VoiceOver labels and values, chart descriptors, relative font sizes, contrast ≥ 4.5 : 1 text / 3 : 1 UI; UndoManager in Measure, Process, Derotate; Help book; WinJUPOS import and own reference map in the UI | 1–1.5 weeks | VoiceOver can run J1 and J3; ⌘Z works in the three tabs; Accessibility Inspector audit clean |

Total ≈ 8–11 weeks. Phases 0 and 1 give most of the gain; 2 and 3 change the app's shape and should
start only after the owner has seen a clickable prototype (a SwiftUI mock of the step bar and the
Night found-card, or a design canvas).

### Performance and project rules for every phase
- Never `Slider(value:in:step:)`; use `SteppedSlider` (`Shell.swift`). The Process macro sliders too.
- Keep one kept `NSHostingController` per view; switching areas or steps swaps controllers, never
  rebuilds a split view. Sub-views inside an area (e.g. a Maps view) get their own controller.
- `.task` loads stay guarded (load once per folder / revision); the step bar's status comes from a
  single service call per session change (e.g. `GET /api/session/status?folder=`), cached by the
  folder's mtimes like the previews (performance step 5), never polled.
- Live values stay in `CaptureLive`; the global job indicator observes only `JobState`s, not the
  stores.
- No new libraries. The guided Night uses existing jobs. Nothing in `src/derot/core/stack/`.

---

## 7. Measuring success

| Measure | How | Today | Target |
|---------|-----|-------|--------|
| Clicks / dialogs / tab switches per journey | Count on the journey table (§3) with a scripted run (self-test steps) | J1 11–14 / 1 / 4 | ≤ 6 / 1 / 0 |
| Time on task, J1 from a folder of stacks | 3 testers + the owner, think-aloud, screen recording, first and third attempt | not measured | −50 % on the first attempt |
| Time to fix one frame (J3) on a 60-stack night | stopwatch from "Auto-measure done" to the corrected frame saved | scan-bound | < 30 s |
| First launch to first result (J7 → J1) for a new tester | session with a tester who has never seen the app | not measured | < 10 min, no help asked |
| Wrong-path errors | count of "where is…?" questions and wrong tab visits in the sessions | – | ≤ 1 per session |
| SUS (System Usability Scale) | 10-question form after each tester session | – | ≥ 75 |
| Controls visible by default per inspector | count in snapshots | Capture ~30, Process ~45, Derotate ~35 | ≤ 8 (Simple) |
| Tab / area switch time | `DEROT_TABBENCH` in the release build | 150–230 ms | ≤ 250 ms (unchanged budget) |
| Contrast and VoiceOver | Accessibility Inspector audit; WCAG checks of `Theme` pairs | run vs bg 3.09 : 1 (light); 5 a11y modifiers | ≥ 4.5 : 1 text; every control labelled |

Optional, local only and opt-in: a step log in Application Support (step opened, job started/ended,
time) like `decisions.jsonl`, so the owner can see his own time per step before and after. Nothing
leaves the machine.

---

## Appendix A. Snapshots taken

`out/ux/` (git-ignored; regenerate with the env vars in `CLAUDE.md`, scratch session = a copy of
`out/saturn2026/11-08`):
01-welcome, 02-capture-empty, 03-capture-sim, 04-night, 05-stack, 06-measure, 07-measure-edit,
08-derotate, 09-process, 10-simulation, 11-ephemeris, 12-collimate, 13-settings, 14-measure-wide
(1800 px: labelled tabs), 15-measure-light, 16-derotate-narrow (990 px: menu switcher).
Committed (downscaled JPEG): `docs/design/img/ux-audit/` 02, 04, 05, 07, 08, 09.

Note for snapshot runs: `DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_CAMERA=none` did not quit by itself
(killed after 10 min); the Capture empty state was captured all the same. Worth a look in `TabDemo`.

## Appendix B. Heuristic scorecard (0 = poor, 4 = good)

| Heuristic | Score | Main findings |
|-----------|------:|---------------|
| 1 Visibility of system status | 2 | F1, F7, F14 |
| 2 Match with the real world | 1 | F3, F5, F15 |
| 3 User control and freedom | 2 | F8, F1 (silent replacement); cancel everywhere is good |
| 4 Consistency and standards | 2 | F6, F13, F18, F22 |
| 5 Error prevention | 3 | non-destructive outputs; F10 ambiguity |
| 6 Recognition rather than recall | 2 | F2, F12 |
| 7 Flexibility and efficiency | 2 | F9, F18, F21; strong keyboard in Measure |
| 8 Aesthetic and minimalist design | 2 | F4, F17 |
| 9 Help users recover from errors | 3 | error banners are plain; SDK message is not |
| 10 Help and documentation | 2 | tool tips are excellent; F23 |
| HIG: toolbar, sidebar, inspector | 2 | icon-only toolbars, inspectors overloaded, double View menu |
| Accessibility | 1 | F19, F6 |
