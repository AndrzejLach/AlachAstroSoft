# Frame selection, zoom and post-processing (2026-11-28)

## What was added
- **Frame selection.** Every measured frame gets a sharpness score: band-pass (DoG σ 1–3 px) RMS
  inside 0.75 R, Saturn's ring band left out, minus sky noise, divided by disc brightness, and given
  relative to the night's best. The stacking weight is fit quality × relative sharpness. Frames
  below `min_sharpness` (0.5) and frames flagged for review are left out automatically. Ticks in the
  Derotate tab, or `--exclude/--include/--min-sharpness/--all` on the CLI, override that choice.
  The choice is stored in `derot.toml [derotate]`.
- **Zoom.** Every preview has Fit (⌘9), 100 % (⌘0), zoom in/out (⌘+/⌘−), wheel zoom, middle-drag
  pan and a scale badge.
- **Post-processing** (`derot process`, the Process tab, and the `postprocess` field in night
  presets). Steps, in this order:
  RGB align → wavelet denoise → Richardson–Lucy deconvolution (Gaussian PSF) → à-trous wavelets
  (6 layers) → deringing → levels → local contrast ("HDR", luminance only, inside the globe) →
  colour (white balance, saturation/hue, NASA reference palette).
  - Every step can be set manually or left on Auto. Auto measures noise (finest wavelet layer
    inside the globe), seeing (limb-profile fit) and SNR, and chooses the strengths from them.
  - Built-in recipes: `auto`, `gentle`, `saturn-belts`, `jupiter-detail`. The recipe can be saved
    and loaded as JSON, and each output gets a `.process.json` with the exact numbers used.
  - It works on any image: derotated or not, with or without a measurement.
- **Reference palettes**: colour (Lab a*, b*) as a function of brightness rank, taken from NASA
  Photojournal true-colour images: Jupiter PIA04866, Saturn PIA06193, Mars PIA04591,
  Venus PIA23791, Uranus PIA18182. Neptune is the Uranus palette shifted toward blue, after
  Irwin et al. 2024, because the Voyager images are colour-enhanced. Only the derived table
  (`palettes.json`) is committed; `scripts/build_palettes.py` rebuilds it.

## Validation
- Synthetic tests (`tests/test_postprocess.py`):
  - à-trous reconstruction is exact;
  - Richardson–Lucy cuts the error of a σ 1.8 blur by more than 40 %;
  - deringing removes over 80 % of the dark halo outside the limb;
  - channel alignment recovers a known (1.3, −0.7) px shift within 0.1 px;
  - local contrast keeps the colour ratios;
  - palette matching lands within 4 Lab units of the reference;
  - a blurred frame scores lower sharpness;
  - the selection rules and their storage in derot.toml work.
- The Process tab renders bit-identical to the scripted `apply` on the same recipe.
- Real nights, all on the Auto recipe (left: derotated input, right: output). Top: Saturn
  2026-11-27. Middle: Jupiter 2026-03-08. Bottom: Saturn 2026-11-08.

  ![auto post-processing](img/postprocess_auto.jpg)

  Colour moves from the camera's blue-green cast to natural tones, belts and the Cassini division
  get crisper, and there is no dark ring at the limb.

## Known limits
- The PSF is Gaussian. A measured PSF (from a moon, or from the limb profile) would deconvolve
  more precisely.
- Auto aims for a natural look. Strong "HDR" looks need the saturn-belts or jupiter-detail recipe,
  or manual settings.

## Denoising methods (2026-11-29)

Denoise step: **Method** Wavelet (the original per-layer soft threshold; Auto's choice until 2026-12-31) or Non-local means (Buades et al. 2005,
OpenCV), **Noise** Photon (square-root variance stabilisation first) or Uniform, and **Colour noise**: the image is
split into brightness Y and colour (B-Y, R-Y); the colour is smoothed much more strongly (wavelet, 4 layers, 2.5x),
the brightness with the chosen method. Wavelet + Uniform + colour 0 is exactly the old step. Auto sets the colour
strength from sigma(colour)/sigma(Y) (0.6 x the ratio). Code: `core/postprocess/denoise.py`.

Saturn 2026-11-08 (`2043_8` conv derotation, denoise followed by the same wavelet sharpening):

| Method | Y noise | Colour noise | 2-8 px structure kept |
|---|---|---|---|
| none | 0.00158 | 0.00189 | 1.000 |
| Wavelet, uniform (old, 0.8) | 0.00063 | 0.00087 | - |
| Wavelet, photon + colour (0.8 / 1.0) | 0.00055 | 0.00023 | 0.969 |
| Non-local means, photon + colour (h = 2 sigma) | 0.00054 | - | 1.000 |

Colour noise drops about 4x with no visible loss of brightness detail. Non-local means removes as much brightness
noise as the wavelet method while keeping all of the structure; strength 1 = h of 2.5 sigma.

## Denoise methods on ten nights (2026-12-31)

`scripts/compare_denoise.py`: each night's stacks nearest the middle are split into two independent halves
(4 stacks each; Uranus 3, Venus 2) and derotated to the same moment and scale; the second half is moved onto the
first (< 0.01 px left). The other half then judges what a method did to this one, so no known truth is needed.
Complete Auto recipe, only the denoise method and strength change. Each cell: fine noise left / real 2-8 px detail kept /
squared error against the noise-free picture (all relative to no denoising; error below 1 = better than none).

| Night | Wavelet, Auto (default then) | Non-local means, same strength | Non-local means 1.0 | Non-local means 1.5 |
|---|---|---|---|---|
| jupiter 2025-12-17 | 0.83 / 0.93 / 1.04 | 0.94 / 1.00 / 0.96 | 0.86 / 0.99 / 0.91 | 0.74 / 0.98 / 0.89 |
| jupiter 2026-01-20 | 0.77 / 0.91 / 0.74 | 0.64 / 0.98 / 0.68 | 0.52 / 0.97 / 0.58 | 0.44 / 0.95 / 0.53 |
| jupiter 2026-03-08 | 0.76 / 0.90 / 0.90 | 0.66 / 0.99 / 0.71 | 0.53 / 0.97 / 0.66 | 0.43 / 0.96 / 0.71 |
| saturn 2025-11-22 | 0.59 / 0.88 / 0.63 | 0.58 / 0.97 / 0.66 | 0.52 / 0.95 / 0.62 | 0.44 / 0.91 / 0.61 |
| saturn 2026-08-08 | 0.67 / 0.97 / 0.80 | 0.70 / 1.00 / 0.72 | 0.67 / 1.00 / 0.70 | 0.61 / 1.00 / 0.71 |
| saturn 2026-10-24 | 0.77 / 0.96 / 0.89 | 0.81 / 1.00 / 0.98 | 0.75 / 1.00 / 0.96 | 0.68 / 0.98 / 0.95 |
| saturn 2026-11-08 | 0.80 / 0.97 / 1.48 | 0.83 / 1.00 / 0.82 | 0.81 / 1.00 / 0.80 | 0.75 / 1.00 / 0.83 |
| uranus 2025-11-23 | 0.89 / 1.03 / 0.97 | 0.89 / 1.00 / 0.94 | 0.86 / 1.01 / 0.90 | 0.76 / 1.01 / 0.82 |
| saturn 2026-11-27 | 0.88 / 0.97 / 1.00 | 0.94 / 1.00 / 0.96 | 0.93 / 1.00 / 0.96 | 0.90 / 0.99 / 0.96 |
| saturn 2026-11-27 raw | 0.96 / 0.98 / 0.99 | 1.00 / 1.00 / 1.00 | 0.99 / 1.00 / 1.00 | 0.99 / 1.00 / 1.00 |
| venus 2026-04-24 uv | 0.57 / 0.97 / 0.43 | 0.37 / 0.97 / 0.35 | 0.37 / 0.97 / 0.37 | 0.36 / 0.96 / 0.47 |
| **mean** | **0.77 / 0.95 / 0.90** | **0.76 / 0.99 / 0.80** | **0.71 / 0.99 / 0.77** | **0.64 / 0.98 / 0.77** |

- At Auto's strength non-local means has the lower error on 8 of 11 sets. Wavelet is lower on two soft Saturn
  nights (2025-11-22, 2026-10-24); the raw Saturn stacks are a tie, neither method does much there.
- Wavelet loses 3-12 % of the real detail on most nights and gets worse quickly above its Auto strength. On Saturn 2026-11-08
  (sharp ring edges) it is worse than no denoising at any strength tried.
- Non-local means is best at about 1.0-1.5, stronger than Auto's 0.6-0.9 (which was tuned for wavelet).
- With 8 stacks per half the picture is the same (mean error: wavelet 0.95, non-local means 0.85, at 1.0 0.81).
- Limits: noise that both halves share cannot be seen; seeing differences between the halves count as noise for both
  methods; almost all stacks are AS!3 `_conv`; no Mars stacks were available.

Pictures: out/compare/denoise-nights/.

**Auto since then (owner's choice): non-local means at a fixed strength of 1.0.** The best strength did not follow
the S/N (0.7 to 1.5 on S/N 46 to 242), because its smoothing already scales with the measured noise. Colour noise is
set as before. Rerun with the new Auto on the same 11 sets: error 0.77 (wavelet 0.90), detail 0.99 (0.95); lower error
than wavelet on 9, a tie on the raw stacks, wavelet lower on Saturn 2026-10-24 (0.89 against 0.96). Two real maps (Jupiter
2026-03-08, Saturn 2026-11-08) process cleanly, with no seam at the wrap and no change in time. Choosing Wavelet by
hand keeps its old S/N-based Auto strength, and saved recipes keep the method they were saved with.

## Wavelet options (2026-11-29)

Wavelets step: **Channels** brightness only (default: the brightness is sharpened and the same change added to R, G,
B) or each colour channel (classic); **Layers** edge-aware (default; edge-avoiding à trous, Dammertz et al. 2010: B3
taps weighted by exp(-d²/2σ²), σ = edge contrast × the planet's median brightness, layers + residual sum back exactly)
or classic B3; **Layer N denoise** sliders (the per-layer soft thresholds, before only internal).

Saturn 2026-11-08 `2043_8` with the owner's strong gains (4, 3, 1.3, ...) and deringing off (before sharpening: edge
0.58, shadow 0.28):

| Wavelets | Rims at the rings' shadow | Shadow core | Belt detail | Colour fine noise |
|---|---|---|---|---|
| classic, each colour (old) | 0.75 | 0.02 | 1.00 | 1.00 |
| classic, brightness only | 0.76 | 0.00 | 1.01 | 0.48 |
| edge-aware 0.08, brightness | 0.61 | 0.28 | 0.81 | 0.57 |
| edge-aware 0.15, brightness (default) | 0.65 | 0.23 | 0.96 | 0.57 |

Brightness only removes the colour fringes along the shadow and halves the colour noise at no cost in detail.
Edge-aware layers take most of the halo and keep the shadow from being crushed to black; 0.15 keeps 96 % of the belt
detail. Deringing still cleans up what remains. Comparison: out/compare/wavelets-edge-aware-saturn-2026-11-08.png.


## Sharpening fade at the limb (2026-12-13)

Owner's report: a double edge on Jupiter's right limb after Process (2026-03-09 19:22:54, 15 AS!3
`_conv` stacks, deconvolution RL Gaussian FWHM 3.1 px + wavelets). Findings:

- Not from derotation: the reference stack alone gives the same limb. The right limb is the sunlit
  one at phase 9.8°, a hard edge; the terminator side is a soft ramp and shows nothing.
- AS!3's `_conv` already leaves a slight flattening ~6-7 px inside that limb in every stack.
- The visible line came from Process: sharpening faded out over a fixed 0.95-0.99 R (1.3-6.7 px on
  a 135 px disc), which cut the dark undershoot of deconvolution + wavelets off from the limb.
  Deringing does not reach it (it works on the outline). Telescope diffraction (203 mm, 34 %
  obstruction) and a reflection ghost were ruled out by simulation and by the edge all round the limb.
- Fix: the fade starts at 0.99 R and is `6 x deconvolution sigma + 0.6 x wavelet boost` px wide
  (boost = sum of (gain - 1) x 2**layer px), at least 0.04 R (`recipe.sharpen_fade_px`). Dark line
  inside the limb (dip below the line between +-3 px, relative to the disc): owner-like settings
  0.026 -> 0, default wavelets + deconvolution 0.015 -> 0, Auto 0.0008. Cost: the outer ~10 % of
  the radius is sharpened less with strong settings.
- Best practice stays: derotate the unsharpened stacks (main output) and sharpen once.

## Stronger sharpening, protected highlights (2026-12-28, tester feedback)

A tester could not give Jupiter "punch", unlike in RegiStax. On a raw-like Jupiter stack (2026-01-20, AS!3's `_conv`
with its kernel undone, as no raw stack of that night is kept) Sharpen 200 % added only 24 % mid-size detail over Auto,
and Contrast +0.5 burned out 21 % of the disc.

- **Auto** used at most the base wavelet gains (S/N ~300). It now goes on to 2.6x at S/N >= 1000 (`wavelet_strength`):
  clean raw stacks get more, noisy or already sharpened ones the same as before.
- **Sharpen slider** 0-300 % (was 200 %); above 100 % the finest layer joins in, the deconvolution grows with
  the square root and the deringing band widens. Wavelet gains go up to 10 (was 4).
- **Highlight protection** (Levels, `ops.rolloff`): tones above 0.8 are eased toward white, all channels together. The
  simple sliders switch it on as they push the picture up.
- **Contrast** spreads tones around the planet's median on the brightness only (`pivot`): the old line through 0.5 on each
  channel cut the soft limb and tinted Saturn's rings. Recipes without `pivot` keep the old way.
- **Auto white point** comes back once when its steps overshoot (clean pictures were left up to 12 % too dark).
- Recipe **punchy**: Auto with wavelets x1.7, local contrast x1.8 and highlight protection.
  `jupiter-detail` is now Auto x1.25 (its fixed gains were overwritten by Auto in the app).

Detail = band-pass 1.5-4 px RMS / brightness, % (inner 88 % of the disc):

| Stack | S/N | Auto before | Auto now | Punchy | Sharpen 300 % |
|---|---|---|---|---|---|
| Jupiter 2026-01-20, raw-like | 1167 | 0.71 | 0.99 | 1.23 | 1.77 |
| Jupiter 2026-01-20, `_conv` | 84 | 1.15 | 1.15 | 1.23 | 1.54 |
| Jupiter 2026-03-08, derotated | 326 | 2.63 | 2.66 | 3.22 | 4.10 |
| Saturn 2026-12-03, raw | 566 | 1.51 | 1.68 | 1.95 | 2.17 |
| Saturn 2026-10-24, raw | 558 | 1.57 | 1.66 | 2.25 | 2.11 |
| Saturn 2026-11-27, derotated | 116 | 4.14 | 4.14 | 4.12 | 4.22 |

With the fade at the limb above, the faint ring inside Jupiter's limb at 300 % is gone (out/compare/merge-2.png). The
fade widens with the gains, so on small Saturn discs (R ~60 px) the outer part gains less at 300 %.
Limits: noise on Venus at 300 %. On Saturn 2026-10-24 the
red channel still touches white (3 % of the disc at Sharpen 300 %, 10 % at Contrast +0.5): the palette adds it after the
protection. Pictures: out/compare/sharpen-1.png, sharpen-2.png.

## Finish tab (2026-12-28)

`core/postprocess/finish.py`, `tests/test_finish.py`; design in docs/design/finish.md. Synthetic checks: zero settings return
the same array, tone and curve are monotone with black kept, one colour range leaves the others alone, texture and clarity
change the brightness near the limb (0.97-1.15 R) by < 3 % of its level at 0.97 R, the framed planet is centred within
0.1 px and its new measurement maps points exactly (all flips, north / axis up).

Real stacks (Saturn 2026-10-24 and 2026-11-27, Jupiter 2026-01-20 and 2026-03-08), each slider at its end on top of Auto;
share of the globe touching white:

| Slider | First version | Now |
|---|---|---|
| Highlights +1 | 0.5-5.3 % | 0-0.8 % |
| Whites +1 | 1.8-4.7 % | 0.4-2.4 % (its purpose) |
| Texture +1 | 0-1.7 % | <= 0.03 % |
| Clarity +1 | 0-1.4 % | 0 |

The first version also merged mid tones into a flat grey at Shadows +1 / Highlights -1; the curve's slope now stays above
0.45 there. Brightening detail goes into the room left below white. Pictures: out/compare/finish-0, -2, -4, -6.png.
Not compared with Lightroom itself.
