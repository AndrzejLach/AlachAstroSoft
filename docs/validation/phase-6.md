# Phase 6 - capture pre-processing and stacking (replacing PIPP and AutoStakkert!3)

## Test captures (linked with scripts/link_captures.py, symlinks, git-ignored)

| testdata/... | Capture | Notes |
|---|---|---|
| saturn/2026-11-27/captures | 2008_6 (best of the night, app score 100), 2003_3 (82), 1958_2 (worst, 56) | ASI462MC, 480 x 480, 20 ms, gain 290, 5000 frames at 50 fps, 24-bit AVI (debayered by ASICap). References: PIPP SER + log + quality (PIPP kept 25 %, 1250 frames, 480 x 480), AS!3 `AS_P25` from the AVIs (lapl6, 32-35 APs) and `pipp-AS_P100` from the PIPP SER (29 APs), with `.as3` session files |
| saturn/2025-08-05/captures | 2239_8 | 10000 frames, 8-bit "RAW8 / Debayer NONE" but monochrome (all four Bayer cells equal; PIPP/AS!3 output that night is mono). The file lost its name (`.AVI`); linked under the UT start from its log. No references (the night's PIPP/AS!3 results belong to captures whose AVIs are gone) |
| uranus/2026-11-08/captures | 2023_3 | 240 x 240, 5000 frames at ~29 fps, 24-bit. References: PIPP SER (PIPP joined 3 captures: 14832 frames), AS!3 at 25 / 33 / 50 % (5 APs) |

The capture notes live here rather than in `testdata/` (read-only by project rule).

## 6a Ingest (2026-11-30)

`derot ingest <captures|folders> [--crop N] [--bayer P] [--ser] [--out DIR] [--workers N]`
(`core/io/avi.py`, `core/io/capture_log.py`, `core/io/video.py`, `core/stack/ingest.py`).

### What the owner's captures really are
- **AVI, not SER**: ASICap writes uncompressed DIB AVI plus `<capture>.AVI.txt`. No raw-Bayer capture exists:
  debayering (OpenCV edge-aware, crop window aligned to even pixels) is tested on synthetic data only.
- **ASICap AVI files over 2 GB are malformed**: RIFF 'AVI ' (~1 GB) + RIFF 'AVIX' + a third part that starts
  with `AVIX LIST ...` without its `RIFF`+size header; in 2025 the first movi size is wrong too. Trusting the
  RIFF sizes found 3104 of 5000 frames. The reader walks chunk by chunk from the first `movi` to the end of the
  file: 5000/5000 and 10000/10000, matching each log's FrameCount.
- **Log times are local**: `StartCapture = 2026-11-27T21:08:37.430Z` with `TimeZone = +1` belongs to the file
  `2026-11-27-2008_6` (20:08.6 UT); 2025-08-05 (+2) the same. The reading that agrees with the file name's UT
  stamp is used; without a stamp, local time is assumed and said. Frame i = start + (i + 0.5) x duration / n.
- **SER**: the only real SER files (PIPP) carry no timestamps; header, BGR order and byte order read correctly
  (closes the Phase 0 caveat).

### Results (single core, whole captures)

| Capture | Frames | Used | Rejected (ours) | PIPP, same capture | Crop | 1st frame - name stamp | Frames/s |
|---|---|---|---|---|---|---|---|
| Saturn 2026-11-27 2008_6 (best) | 5000 | 4986 | 14 partly outside | 13 partial | 448 | +1.44 s | 1244 |
| Saturn 2026-11-27 2003_3 | 5000 | 4999 | 1 partly outside | 1 partial | 448 | +4.01 s | 1220 |
| Saturn 2026-11-27 1958_2 (worst) | 5000 | 2191 | 266 partly outside, 2543 brightness drop | 193 no planet, 113 partial, 186 below min. diameter | 448 | +4.67 s | 1225 |
| Saturn 2025-08-05 2239_8 (mono) | 10000 | 10000 | none | - | 240 | +2.55 s | 1733 |
| Uranus 2026-11-08 2023_3 | 5000 | 4964 | 28 missing, 8 partly outside | (PIPP joined 3 captures) | 112 | +3.59 s | 2427 |

- **1958_2 was clouded, not badly seen**: for its first ~3000 frames the planet's flux is 20-40 % of the
  clear level, then the sky clears (2008_6 stays at 0.8-1.0 throughout). A running median follows a dip that
  long, so frames are also rejected below 0.5 x the capture's clear level (90th percentile of the flux).
- **Centring vs AS!3**: AS!3's `.as3` session file lists its planet position for every frame ("Planet
  Stabilization"). Ours minus AS!3's: offset (0.03, 0.12) px and scatter (0.10, 0.05) px on 2008_6, max 0.4 px;
  2003_3 the same; 1958_2 (clouds) scatter (0.45, 0.28) px. Same convention, same centre of brightness.
- The name stamp is truncated to tenths of a minute (6 s), so the first frame falls 0-6 s after it.
- PIPP then kept 25 % by quality (1250 frames); quality selection is 6b.
- Rejections checked by eye (`out/compare/ingest-rejections.png`): rings cut by the frame edge on 1958_2; Uranus
  leaving the frame, and frames with only noise. A region much fainter per pixel than the planet (< 30 % of the
  typical) is "planet missing", not "partly outside" (noise patches touching the edge).
- **Throughput**: frames are read with one `pread` each. Through the memory map they faulted page by page at
  ~0.45 GB/s on the internal SSD that reads the same file at 4.3 GB/s (dd); now ~0.85 GB/s per process. Four
  captures in parallel: 20000 frames / 11.2 GB in 6.7 s (~3000 frames/s). The SER reader got the same change.
  No Numba: detection runs in OpenCV at ~0.4 ms per 480 x 480 frame.
- **Crop**: 1.5 x the planet's extent (95th percentile, rings included) + 32 px, a multiple of 16, at most the
  frame (PIPP/AS!3 kept the full 480 / 240 px on these nights; `--crop 480` reproduces that).

## 6b Quality grading (2026-11-30)

`derot grade <captures|folders> [--keep 25%|12.5%|N] [--noise-robust 6] [--out DIR]` (`core/stack/quality.py`;
rules in `recommend_rules.yaml`, `stack:`). Writes `<capture>.grade.json` (scores, quality curve, kept frames,
reason, quality-weighted mid-time).

- **Metric** (the app's sharpness family, on each frame's own planet region): detail = std of the Laplacian of
  the brightness smoothed with sigma = k/4 px (`lapl<k>`, k = 6; AS!3's "Laplace, noise robust 6" on these
  nights), inside the planet shrunk by 3 px, sky noise removed; edge = 90th percentile of the gradient along the
  planet's edge; score = sqrt(detail x edge).
- **Within a capture both are divided by the capture's typical brightness, not each frame's own.** The first
  version normalised per frame and on 1958_2 ranked the faintest (clouded) frames best: their noise looked like
  detail. Fixed; a test keeps dim frames below clear ones.
- **Selection** (rules, each with a reason): 25 % by default; 15 % when the median frame is below 55 % of the
  best; 35 % when it is at least 80 %; 200 to 3000 frames.

| Capture | Graded | Kept | Rule | Rank corr. with PIPP | Our top-N in PIPP's kept N | Frames/s |
|---|---|---|---|---|---|---|
| Saturn 2008_6 | 4986 | 1246 (25 %) | default, median 73 % | 0.47 (its 1250 frames) | 65 % | 504 |
| Saturn 2003_3 | 4999 | 1250 (25 %) | default, median 75 % | 0.47 | 63 % | 466 |
| Saturn 1958_2 | 2191 (clouds out) | 548 (25 %) | default, median 72 % | 0.74 | 92 % | 573 |
| Saturn 2025-08-05 (mono) | 10000 | 3000 (30 %) | flat (85 %), capped | - | - | 1301 |
| Uranus 2023_3 | 4964 | 1241 (25 %) | default, median 65 % | (PIPP joined 3 captures) | - | 2174 |

PIPP's ranking is a reference, not the truth: whose selection stacks better is decided by the stack sharpness
in 6c. AS!3 does not write per-frame qualities (its `.as3` gives the median and quartiles only).

## 6c Alignment and stacking (2026-11-30)

`core/stack/stack.py` (`stack_capture`); comparison tool `scripts/compare_stacks.py` (registers AS!3's stack
onto ours, reports the offset and the app's sharpness score of both, writes side-by-side crops to out/compare/).

- Reference = best ~10 % of the kept frames registered by phase correlation and averaged; global shift per frame
  by phase correlation; AP grid auto (~18 % of the planet's extent, 24-96 px, spacing half the size, kept where the
  reference is bright and structured; since 2026-12-12 ~12 % plus 1.5x and 3x grids, see below); local shift per AP by normalised cross-correlation (+-size/6), sub-pixel;
  warp field by Gaussian interpolation (sigma = spacing); weights = local sharpness per AP (power 1); optional
  drizzle; RGB aligned on the stack; scaled to 70 % (AS!3's normalisation on these nights); `_conv` twin.
- Output: `<capture folder>/stacks/AS_P<pct>/` (`AS_F<n>/` for a frame count, since 2026-12-07) `<mid UT>-<Planet>_lapl<k>_ap<n>[_Drizzle15][_conv].tif` + `.stack.json`
  (frames, AP grid, global shifts, dropped AP share, RGB shift, timing). The time is the quality-weighted
  **mid-time** of the stacked frames (AS!3 names the stack after the capture's start, ~50 s earlier on these
  100 s captures), which is what derotation needs.

### Our raw stacks vs AS!3's (AS_P25, stacked from the same AVIs), app sharpness score

| Capture | Frames | APs | Ours | AS!3 | Difference | Offset (px) | Time |
|---|---|---|---|---|---|---|---|
| Saturn 2008_6 (best seeing) | 1246 | 34 x 48 px | 0.0237 | 0.0233 | +1.8 % | -0.18, +0.31 | 7.5 s |
| Saturn 2003_3 | 1250 | 35 x 48 px | 0.0226 | 0.0197 | +15.2 % | -0.38, +0.43 | 7.7 s |
| Saturn 1958_2 (clouds) | 548 | 46 x 48 px | 0.0134 | 0.0123 | +8.6 % | +1.29, -1.67 | 4.5 s |
| Uranus 2023_3 | 1241 | 12 x 24 px | 0.0571 | 0.0616 | -7.3 % | (tiny disc) | 0.9 s |

- **Saturn: equal or better than AS!3 on every capture.** Uranus is not a like-for-like comparison: AS!3 stacked
  PIPP's SER of three joined captures (about 3x the frames to choose from).
- Disc texture (fine-scale std on the disc) equals AS!3's (0.00646 vs 0.00650 on 2008_6); the sky is somewhat noisier
  (0.00109 vs 0.00085: AS!3 probably smooths the background).
- `_conv`: ours 0.065 / 0.051 / 0.022 vs AS!3's 0.083 / 0.072 / 0.040 - deliberately gentler (no halos, less sky
  noise); it is used for measuring and the quick preview, final sharpening is the Process tab's job.
- **Tuning, measured on these captures** (sharpness vs AS!3, 2008_6 / 2003_3 / 1958_2):
  - frame weight power: 0 (equal) slightly softer, 2 gave 35 % more sky noise; **1** chosen;
  - warp-field smoothing 1 / 2 / 3 AP spacings: **+1.8 / +15.2 / +8.6 %** vs -0.2 / -2.7 / +8.2 % and -1.4 / -3.7 /
    +7.6 %: real seeing distorts at fine scales;
  - band-pass (DoG) AP matching: +3.7 / +1.9 / +18.4 % - inconsistent, kept as an option (`bandpass`);
  - global alignment only: -0.6 / +0.9 % on the clear captures (APs add +2.4 / +14.3 points). On a synthetic test the
    APs only break even (the unit test checks they never hurt); their gain shows on real data.
- 24 px APs on soft, featureless data (the mono 2025 capture, Uranus) mostly fail the correlation test and fall back
  to the global shift (91 % / 56 % of AP measurements) - the intended behaviour there.
- Drizzle 1.5x / 2x works (Uranus: 168 x 168 from 112 x 112 crops); no reference to judge it against.
- Speed: ~160 frames/s per capture (448 x 448 Saturn crops, 34 APs), ~1300 frames/s on Uranus.

### Saturn 2026-12-03 vs AS!3 (2026-12-04): AP size and an RGB alignment fix

Three captures AS!3 also stacked (1901_7, 1912_9, 1914_6; AS!3 3.1.4, P25, 48 px APs, RGB align on).
Registered on one canvas, each scaled to its planet's 99.9th percentile. Script and images: out/compare/as3-2026-12-03/.

| Our stack | Raw sharpness vs AS!3 | Sky noise vs AS!3 | Blue - red left in the stack |
|---|---|---|---|
| AP 24 px set by hand in the Stack tab (130-142 APs) | 0.84 / 0.88 / 0.86 | 2.3-2.4x | 0.2-2.8 px |
| AP Auto (48 px, 36 APs) | 0.96 / 1.00 / 0.94 | 1.9-2.3x | 0.9 / 2.8 / 0.9 px |
| AP Auto + least-squares RGB shift (now) | 0.96 / 0.99 / 0.90 | 1.9-2.3x | **0.04 / 0.08 / 0.08 px** (AS!3: 0.16-0.18) |

- 24 px APs are too small for a soft ~113 px globe: the warp field follows noise. Auto chose 48 px, as AS!3.
- **RGB alignment was wrong** on these frames: `ops.rgb_shifts` (phase correlation of the disc, refined by edges)
  reported < 0.2 px where ~2 px of dispersion was there, so stacks kept a red limb on one side and a blue one on the
  other. It now uses `ops.ls_shift`: Gauss-Newton on the planet box (channel ~ a x green shifted + c, Fourier shift),
  ~0.01 px on synthetic planets (new ringed-planet test with +-1.4 px). The shifts found are now the same on all three
  captures (B - R ~ -1.8, +0.8 px), as dispersion over a few minutes should be. Phase correlation stays as a fallback.
  The same function serves derotation's per-stack alignment, `derot align-rgb` and Process "Align" (Auto).
- Our raw stacks' sky noise was ~2x AS!3's (1.3x on 2026-11-27): fixed 2026-12-04, see the next sections.

### `_conv` matched to AS!3 (2026-12-04)
Owner: our `_conv` was "way more blurry" than AS!3's and brighter. Measured per frequency band (radially averaged
spectra of `_conv` / raw, 3 pairs of this night):

| cycles/px | 0.025 | 0.052 | 0.09 | 0.145 | 0.225 | 0.285 | 0.45 | levels (p99.9) |
|---|---|---|---|---|---|---|---|---|
| AS!3 3.1.4 | 1.09 | 1.97 | 4.16 | 8.53 | 13.4 | 14.5 | 11.1 | x0.84 |
| ours before (wavelets) | 2.88 | 4.33 | 3.34 | 2.54 | 1.44 | 0.82 | -0.49 | x1.26 |
| ours now | 1.06 | 1.81 | 4.09 | 8.50 | 13.1 | 14.2 | 11.5 | x0.86 |

The old wavelet sharpening lifted large scales (brighter, glowing) and barely touched fine ones. `conv_sharpen`
is now an FFT filter on the brightness with AS!3's measured response (`CONV_RESPONSE`; only the output response
is matched, the algorithm is ours). On the 3 pairs: sharpness 1.10 / 1.16 / 1.20 x AS!3's `_conv`, detail
1.28-1.43x, limb 0.95-1.01x, sky noise 1.59-1.69x (it comes from our noisier raw stacks at mid frequencies: tapering
the gains above the C8 cutoff only brought it to 1.56-1.65x). Measurement of our stacks stays on the raw twin.
Side by side: `out/compare/as3-2026-12-03/conv-new-vs-as3.png`.

### `_conv` = AS!3's own kernel (2026-12-08)

AS!3's "Sharpened" output is described (CloudyNights) as one fixed 5x5 convolution with an optional
"Blend RAW in for %". A least-squares fit of a 5x5 kernel + offset to AS!3 3.1.4's raw -> `_conv` pairs,
per channel, gave the same kernel on every pair to 0.005: Saturn 2026-11-27 (3 stacks), Uranus 2026-11-08,
Jupiter 2026-01-17 (2), all channels, offset 0, residual 0.05 % of the signal:

```
            -2 -3 -3 -3 -2
            -3 -1 -2 -1 -3
  1/5  x    -3 -2 60 -2 -3        sum 0.8 (the _conv levels)
            -3 -1 -2 -1 -3
            -2 -3 -3 -3 -2
```

Edges are replicated (other border modes leave up to 100 levels of error on the outer 2 px). Run on AS!3's
own raw stack, `conv_sharpen` gives AS!3's `_conv` to <= 12 of 65535 levels (73 % of pixels exact): the
rounding of AS!3's saved raw stack x the kernel's weights. `StackOptions.conv_blend` / `derot stack
--conv-blend %` mixes the raw back in like AS!3's option (default 0, as in all the owner's AS!3 outputs).

On our own stacks of Saturn 2026-12-03 (sharpness / detail / limb vs AS!3's `_conv`):

| stack | raw vs AS!3 raw | old FFT filter | AS!3 kernel |
|---|---|---|---|
| 1902_6 | 1.01 / 1.00 / 1.01 | 1.03 / 1.09 / 0.98 | 1.07 / 1.14 / 1.01 |
| 1913_8 | 1.01 / 1.02 / 1.01 | 1.06 / 1.11 / 1.00 | 1.11 / 1.15 / 1.06 |
| 1915_4 | 0.94 / 0.89 / 1.00 | 1.05 / 1.11 / 0.99 | 1.09 / 1.16 / 1.02 |

Same operation as AS!3 now; what is left is the stacks: ours hold 1.3-1.4x AS!3's power at 0.15-0.35
cycles/px with 1.04x its sky noise, and the kernel lifts those scales ~14x. Pictures:
`out/compare/conv-as3/1203/`.

## 6d Whole night (2026-11-30)

`derot stack <captures|folders> [--keep 25%|N] [--ap-size N] [--drizzle 1.5] [--no-conv] [--workers 4]`
(`core/stack/pipeline.py`: ingest -> grade -> stack per capture, saved ingest results reused, captures in
parallel) and night presets `stack-and-derotate` (captures -> stacks -> measure -> derotate + preview) and
`stack-only`.

### Saturn 2026-11-27, the whole night with one command
`derot night <folder with the 21 AVIs> --preset stack-and-derotate`: 21 captures (67 GB) -> 21 stacks (raw +
_conv) -> 21 measured (2 to review) -> one derotated image + preview, **in 131-158 s** on the owner's Mac.

- **Measuring our stacks**: on our gentle `_conv` the limb model read the radius 6 % small (56.8 px; the
  ephemeris diameter 18.78" at 0.155"/px gives ~60.6 px), which left a thin rim along the limb after derotation.
  The stacks themselves are right (limb-to-limb span 95 px, the same as AS!3's), and measured on the **raw** twin
  they give 60.58 px (AS!3's raw 60.71, AS!3's _conv 60.3). Stronger _conv sharpening did not help (58.5 / 55.9 px).
  So `derot stack` writes `[pairing] measure = "raw"` into each stacks folder's derot.toml and the pairing measures
  the raw twin there (the _conv gets the copy). Rerun: radius 60.58 px, no rim.
- Derotated result vs the derotation of the owner's AS!3 stacks of the same night: sharpness 0.0249 vs 0.0261
  (-4.6 %); offset 0.35 px. Not the same selection: the owner's derot.toml for that night leaves out 15 of the 21
  stacks, our preset uses its 20-minute window.

### Stack tab (native app)
Between Night and Measure: capture list (frames used, keep, quality sparkline, status), the stage shows the best
graded frame or the stack with the AP grid overlay, the quality curve with the kept share below it, an inspector
(keep: rules / 15-50 %, AP size, drizzle, _conv) and Analyse / Stack selected / Stack all as jobs with progress and
cancel. When stacking finishes the Measure tab opens the new stacks folder. Service: `/api/stack/captures`,
`/api/stack/frame`, `/api/stack/result`, job `stack` (`service/stack_api.py`). The app's self-test stacks two
synthetic AVI captures (70 checks pass); a screenshot of the tab on real data is still to be taken.

## Phase 6 status
Done against the acceptance criteria: our Saturn stacks are equal or better than AS!3's on good seeing (+1.8 %,
+15.2 %) and better on the clouded capture (+8.6 %); a full night (21 AVIs, 67 GB) runs end to end with one command
in ~2.5 min. Open points: no raw-Bayer capture exists to test debayering on real data; no Jupiter captures remain;
Uranus (-7.3 %) was compared with an AS!3 stack of three joined captures; the derotated night is 4.6 % softer than the
owner's AS!3-based one with a different stack selection.

### Global alignment: centroid instead of phase correlation (2026-12-04)
The "sky noise" was not grain (fine-scale noise power 0.3-0.7x AS!3's) but glow: our raw stacks were 1.5-1.9x
brighter 10-40 px outside the limb. A plain mean of the same kept frames (ingest-centred only) had AS!3's glow,
so the stacker added it: phase correlation (peak ~0.16 on these soft frames) gave global shifts with a median of
8-10 px, p90 ~36 px and outliers up to 4283 px in a 464 px crop. Every wrong shift smeared a displaced planet
into the halo and sent the AP searches to the wrong place (54 % of AP matches dropped).

| 1912_9 (25 %) | glow at 20 px | grain | sharpness | APs dropped | time |
|---|---|---|---|---|---|
| AS!3 3.1.4 | 0.929 % | 0.0049 | 0.0164 | - | - |
| phase correlation (old) | 1.691 % | 0.0052 | 0.0166 | 54 % | 7.9 s |
| least squares | 0.929 % | 0.0043 | 0.0164 | 1 % | 38 s |
| centroid (new default) | 0.928 % | 0.0042 | 0.0171 | 1 % | 7.3 s |

Whole night restacked (old stacks in `stacks/AS_P25-phase-old`): raw sky noise 1.07-1.10x AS!3's (was ~2x),
_conv 1.12-1.17x (was 1.6-1.7x), glow at 20 px 0.93-1.04 % (AS!3 0.93-0.94 %), raw sharpness 0.94-1.01x on the
comparison canvas (0.99-1.04x on our own masks), _conv 1.05-1.08x. Measurement fit quality rose on 5 of 6 stacks
(4 flagged for review -> 1), so the derotation now uses all 6 stacks (18 min). The 2026-11-27 captures that the
earlier "+2 to +15 % sharper than AS!3" came from are no longer on disk, so that night could not be re-run.
`StackOptions.global_align` = "centroid" | "ls" | "phase"; test: `test_global_shift_on_soft_noisy_frames`.

## Faster stacking, same bytes (2026-12-07)

Owner: stacking was slow, and only 15/25/35/50 % could be chosen. Profile (Saturn 2026-12-03 1901_7, 3.5 GB AVI,
4823 usable frames, 1206 stacked, M-series Mac with 14 cores): everything ran on one core, the app's Stack tab
stacked captures one after another, and the stack pass cropped and debayered every usable frame to use a quarter.

Now (`core/stack/parallel.py`): the per-frame work of ingest (planet detection), grading (frame score) and
stacking (global shift, AP matching, warp field, remap, weights) runs on threads. Frames are read in one thread
and results come back in frame order, and the sums are made in that order, so **the output is the same bytes for
any number of threads** (tests: 1 vs 4 threads, with and without drizzle; parallel processes vs one at a time).
Only the frames needed are read. The app's Stack job now stacks captures in parallel processes like `derot stack`,
with the cores shared between them (`DEROT_THREADS`).

| One capture (1901_7) | before | after |
|---|---|---|
| ingest | 6.1 s | 1.9 s |
| grade | 9.1 s | 3.2 s |
| stack (reference, APs, warp, RGB, `_conv`, TIFFs) | 7.3 s | 3.6 s |
| total | 22.5 s | 8.7 s (2.6x) |

| Whole night (6 captures, 20.8 GB) | before | after |
|---|---|---|
| app Stack tab (one capture at a time) | 123 s | 28 s (4.4x) |
| `derot stack --workers 4` | 52 s | 28 s (1.9x) |
| `derot stack --workers 1` | 123 s | 54 s |

Quality: all 12 TIFFs (raw + `_conv`) of every after-run are byte-identical to the before-run (`cmp`); scores,
kept frames and ingest records identical. Against AS!3 (`scripts/compare_stacks.py`, unchanged by construction):
sharpness 1.01 / 1.01 / 0.94 x AS!3 on 1901_7 / 1912_9 / 1914_6; images in `out/compare/stack-speed/`.

Keep: any percentage or frame count (`--keep 12.5%|800`, service `keep`, night preset `stack_keep`, rules
`keep_pct` / `keep_frames`, Stack tab Rules / Percent / Frames). Frame counts stack into `AS_F<n>/` like AS!3;
percentages into `AS_P<pct>/` (whole numbers unchanged, else up to two decimals, never `AS_P0`).

## AP layout: smaller boxes plus AS!3's three sizes (2026-12-12)

Owner's question: AS!3 shows APs of several sizes that overlap; ours looked like one size without overlap.
- **What AS!3 does** (AP lists in the owner's 3,200 `.as3` session files, read as data): three grids on top of each
  other, the set size, ~1.5x and 3x (Saturn 48 / 72 / 144 px, Jupiter 88 / 128 / 264 px; "double AP grid" on in every
  file); within a size the centres sit ~0.55 box apart, so boxes overlap.
- **Ours before**: one size (~18 % of the planet's extent), centres half a box apart - the same overlap, but equal
  squares on a regular half-box grid look like tiles in the overlay.
- **Now**: auto size ~12 % (`StackOptions.ap_share`), plus 1.5x and 3x grids (`ap_scales`), matched largest first
  ("pyramid"): each smaller size is searched around the field so far and adds its residual, and where it fails the
  larger boxes' field stands instead of the global shift. One kernel over all sizes ("blend") was tried and lost
  0.5-3 % of fine detail. The Stack tab draws each size in its own shade (rust, pale blue, dashed white) and lists
  APs per size.

Test without a reference stack (`out/jupiter-cloudy-test`, `out/saturn-cloudy-test`, high-quality SER; kept frames
split into odd and even halves, each stacked; per band, real detail = power common to both halves, noise = power of
their difference; relative to the old default, 64 px on Jupiter / 72 px on Saturn):

| Layout | Detail 1-2 px | 2-4 px | 4-8 px | 8-16 px | Noise 1-2 px | Dropped | Time |
|---|---|---|---|---|---|---|---|
| Jupiter: global alignment only | 0.89 | 0.95 | 0.98 | 0.99 | 0.83 | - | 0.1x |
| Jupiter: 48 px, one size | 1.025 | 1.010 | 1.001 | 0.998 | 1.17 | 1.8 % | 1.6x |
| **Jupiter: 48 px + 72 + 144 (new)** | **1.025** | **1.009** | **1.000** | **0.996** | 1.17 | 1.6 % | 2.6x |
| Saturn: global alignment only | 0.96 | 0.97 | 0.97 | 0.99 | 1.17 | - | 0.3x |
| Saturn: 48 px, one size | 1.027 | 1.018 | 1.011 | 1.004 | 1.08 | 4.1 % | 1.4x |
| **Saturn: 48 px + 72 + 144 (new)** | **1.034** | **1.023** | **1.012** | **1.003** | 1.08 | 2.5 % | 2.4x |
| Three sizes at the old size | 1.004-1.008 | 1.001-1.003 | 1.000 | 1.000 | 1.00 | 0 | 1.6x |
| 32 px + three sizes, blended | 1.016-1.018 | 1.004-1.013 | 1.0 | 1.0 | 1.08-1.17 | 16 % | 5x |

- Smaller APs gain 1-3 % of fine detail; the extra sizes add ~0.5 % by themselves but catch the small boxes' misses.
  The higher noise is in the finest band only (S/N there is still ~20); the coarser bands' noise is equal or lower.
- Saturn 2026-12-03 vs AS!3 (soft seeing, auto now 32 px, 11 % of AP matches dropped): sharpness 0.95 / 1.09 / 1.07 x
  AS!3 on 1901_7 / 1912_9 / 1914_6 (was 1.01 / 1.01 / 0.94); sky noise 0.73-0.81 x AS!3.
- Cost: stacking takes ~2.5x as long (more and larger boxes per frame).
- The layout was never the big difference to AS!3: APs as such give 5-9 % over global alignment, the layout 1-3 %.
