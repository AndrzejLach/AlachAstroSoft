# AlachAstroSoft

A native macOS (Apple Silicon) tool for planetary imagers: ephemerides, image measurement,
derotation, post-processing and whole-night batch runs. It replaces the parts of WinJUPOS a
planetary imager uses day to day, with a modern UI and bulk processing.

- App: `dist/AlachAstroSoft.app`, a SwiftUI app (Liquid Glass, macOS 26, Apple Silicon) with the
  Python core embedded as a local service. Build it with `./scripts/build_native_app.sh` (the only
  build script; it runs the app's self-test in a clean environment). Tabs: Night, Measure,
  Derotate, Process, Ephemeris.
- Testers: the build is not signed with an Apple Developer ID. Send the zip from `dist/` together
  with [docs/TESTERS.md](docs/TESTERS.md) (install, first launch, permissions, reporting problems).
- CLI: `uv run derot --help` (the package and command are called `derot`)
- Development: `uv sync`, then `uv run pytest`. Tests that need the owner's images (`testdata/`) or
  the JPL kernels (`uv run derot kernels download`) skip when those are missing; CI runs
  `ruff`, `mypy` (strict on `core/`) and `pytest` on macOS for every push.

## Recommended workflow

Derotate **unsharpened** stacks and sharpen only the final result: sharpening each stack first
amplifies noise and seeing artefacts that derotation then smears together. Measuring, though, is
more accurate on a sharpened stack, whose limb is crisper. So the stacks come in pairs:

1. **AutoStakkert!3**: save both the unsharpened and the sharpened stack, with the same crop.
   AS!3 writes `<name>.tif` (raw) and `<name>_conv.tif` (sharpened). Another suffix works too:
   `--conv-suffix _ws`, or `[pairing] suffix = "_ws"` in the night's `derot.toml`.
   The raw stacks may sit next to the `_conv` ones or in a sibling folder named the same apart
   from a raw/conv word (`saturnRaw/` next to `saturnConv/`). For any other place, set
   `[pairing] raw_dir = "../somewhere"` in the `_conv` folder's `derot.toml`. Open the `_conv`
   folder: outputs and settings stay there.
2. **Measure**: Measure tab → *Auto-measure all*, or `derot measure <folder>`. Each pair is
   fitted on the `_conv` image, and both files get a sidecar (in `measurements/` next to the images). The raw one records
   `"measured_on": "<name>_conv.tif"`. The capture time comes from the raw file.
3. **Derotate**: Derotate tab, or `derot derotate <folder>`. Each epoch gives two outputs from
   the same geometry, reference frame, weights and moon/ring handling:
   - `<time>-<Planet>_derot.tif`: from the raw stacks, unsharpened 16-bit. This is the main
     output.
   - `<time>-<Planet>_derot_preview.tif` + `.png`: from the `_conv` stacks, for a quick look.

   `--outputs raw` or `--outputs preview` gives just one of them.
4. **Check the preview** for quality: seams, ghost moons, frames to leave out (untick them in
   the Derotate tab and run again).
5. **Sharpen/denoise the raw derotated result once** for the final image: Process tab, or
   `derot process <folder>/derotated/*_derot.tif --recipe auto`.

A whole night in one go: `derot night <night folder>` (measure + derotate both outputs, with an
optional `postprocess` recipe in the preset, applied to the raw output).

Notes:
- A pair is made only when both images have identical dimensions. Otherwise both files are
  treated as unpaired, and a warning is logged.
- Unpaired files are listed in the batch summary. A raw stack without a twin gives only the main
  output. A `_conv` stack without its raw twin gives only the preview, with a warning that the
  main output is missing.
- Derotation never sharpens. The preview looks sharp only because its inputs were sharpened.

## RGB alignment and rolling animations

**RGB alignment of every stack (on by default).** Atmospheric dispersion changes with the
planet's altitude during a night, so each stack's red and blue channels are shifted a little
differently. Before stacking, derotation aligns red and blue to green in every stack:
- The coarse shift comes from the whole disc; the planet's edges refine it. The applied value
  is the running median over the 7 nearest frames, because one soft frame's own measurement can
  be off by pixels while real dispersion changes slowly.
- The shifts are shown in the Derotate frame table (column RGB) and listed in each output's log.
- The **RGB edges** view toggle (Measure and Derotate) draws each channel's edges in its own
  colour: white means aligned, fringes mean a shift.
- The session analysis warns about large dispersion (is the ADC set?) and about shifts that
  don't point toward the zenith.
- Turn it off with `--no-align-rgb` (or `align_rgb = false` in a night preset).
- `derot align-rgb <folder>` aligns stacks without derotating them, writing `_rgb.tif` copies.

**Rolling batches for animations.** `derot derotate <folder> --rolling 5` derotates frames 1–5,
2–6, 3–7, … of the selected frames (left-out frames are skipped), each image at its batch's
middle frame time:
- `--step 2` gives 1–5, 3–7, …
- Results are derotated images only, with **no processing**: the raw stacks go to
  `derotated/rolling-N5/raw/` and the sharpened `_conv` stacks to `derotated/rolling-N5/conv/`.
  Consecutive batches reuse the stacks already read.
- In the Derotate tab: Rolling (batch, step, *Save rolling*). Each output folder has a
  *Process & animate* button that opens it in the Process tab.

**Animations (after processing).** Process one rolling folder (Process tab: *Apply to folder*,
or `derot process <folder>`), then make the animation from its processed images (`*_proc*`; the
newest version of each image is used):
- Process tab: **Animation** (toolbar). Set the frame rate, *Add reversed sequence at the end*
  (plays 1 2 3 4 3 2 …, so the loop has no jump) and the format (GIF, APNG, WebP or all three).
- CLI: `derot animate <folder> [--fps 8] [--reverse] [--formats gif,apng,webp]`.
- Written to `<folder>/animation/<name>-<fps>fps[-reverse].<format>` (e.g.
  `rolling-N5-raw-8fps-reverse.gif`) with OpenCV, with no extra libraries.
- The night preset `rolling-5-anim` does all three: rolling, auto processing of `raw/`, animations
  (preset keys `fps`, `reverse`).

## Session analysis and recommended presets

When you open a session (Derotate tab), or run `derot analyze <folder>` / `derot recommend
<folder>`, every stack is measured objectively and a derotation preset is recommended, with a
plain-language reason for each choice. It is deterministic, offline and fast (a 50-stack night
takes a few seconds).

**What is measured** (`session.analysis.json` in the session folder):
- **Score 0–100** (best stack = 100): in-disc Laplacian detail, with sky noise removed, combined
  with limb contrast; both are relative to the disc brightness. It is measured on the `_conv`
  twin where pairs exist. The absolute value is kept too, so sessions can be compared.
- **Signal-to-noise**, mean brightness and **% saturated** disc pixels, measured on the raw stack.
- Planet diameter in px, arcsec/px, and the UTC time with its source and certainty.
- **Sky context**: altitude/azimuth and airmass, apparent diameter, phase, central meridians,
  moons and shadows on the disc, and Saturn's ring tilt. The observer location comes from
  `derot.toml [site]`, a "NN.NN° N, EE.EE° E" line in the session's `notes.md`, or
  `[site]` in `~/Library/Application Support/AlachAstroSoft/settings.toml`. Without one,
  the altitude rules are skipped and a warning says so.
- **Session**: span, gaps, best/median/worst score, seeing trend.
- What counts as a session: one stack family, one image size and one continuous night. A folder
  with plain and drizzled stacks, or several nights, is split; pick one with
  `--family drizzle` / `--night 2026-04-24`.

**How the recommendation is made** (`session.recommendation.json`):
1. **Selection.** Leave out stacks below 70% of the best score, with saturation above 0.5%, with
   an uncertain time, or below 20° altitude.
2. **Weights** = (score/100)^2, so better stacks count much more.
3. **Window.** The planet's default (Jupiter ±20 min, Saturn ±30, Mars ±40, …) shrinks in
   proportion when the disc is larger than 300 px: errors the model cannot remove grow with
   radius × time, so a bigger image needs a shorter window.
4. **Reference time.** The weighted centre of the best-quality cluster (stacks ≥ 85% of the
   best that fit in one window), not simply mid-session. Stacks outside the window are left out,
   with the reason.
5. **Limb fit**, moons and rings:
   - phase-aware fit above 15° phase; robust fit at a median SNR below 25 (both recorded in the
     preset);
   - moon correction when a moon or its shadow is on the disc;
   - ring handling for Saturn.
6. **Warnings**: seeing changes ("Seeing worsened after 21:04"), too few stacks left, the
   planet low for the whole session (check the ADC / RGB alignment), long gaps.

Use it with **Apply / Edit / Derotate now** in the Derotate tab, where you can click stacks in
the chart to put them in or out. On the command line:
`derot derotate <folder> --preset recommended`, or `derot night <folder> --preset recommended`.

**Editing the rules.** All numbers live in `recommend_rules.yaml`. To override them:
- copy the keys you want to change into
  `~/Library/Application Support/AlachAstroSoft/recommend_rules.yaml`;
- set per-planet values under `planets:`;
- describe telescope/camera setups under `profiles:` and choose one with `--profile` or
  `[recommend] profile = "…"` in a night's `derot.toml`;
- override single values for one night in `derot.toml`, e.g. `"selection.min_score_pct" = 75`.

**Your choices are logged for later.** Changes you make to a recommendation, your final settings
and an optional 1–5 rating (`derot rate <result> 4`, or *Rate result…* in the tab) go to
`~/Library/Application Support/AlachAstroSoft/decisions.jsonl`, together with the session's
metrics. Nothing learns from it yet. The recommender sits behind an interface
(`Recommender.recommend(analysis)`), so a learned model can replace or adjust the rules later.

## Development

See `CLAUDE.md` for the architecture, conventions, commands and decisions log.

```bash
uv sync
uv run pytest
```

## Licence
AlachAstroSoft is © 2026 Andrzej Lach and licensed under the [Mozilla Public License 2.0](LICENSE)
(MPL-2.0): you may use, change and share it, also inside larger works; changes to its files must
stay under the MPL when you distribute them.

This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
the MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

The app bundles third-party components under their own licences (Python and its packages, OpenCV
with FFmpeg, the ZWO camera SDK, libusb, the Geist fonts): see
`AlachAstroSoft.app/Contents/Resources/licenses/`, generated by `scripts/third_party_notices.py`
at every build.
