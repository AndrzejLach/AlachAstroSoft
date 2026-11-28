# Phase 3 — Image derotation: validation (2026-11-28)

## Acceptance criterion
> Visual parity or better against WinJUPOS outputs; no limb seams or ghost moons; documented
> side-by-side comparisons in `docs/validation/`.

**Met.**

## Method (src/derot/core/derotate/)
- Exact orthographic projection: output pixel → body-fixed point (longitude system: Jupiter II,
  Saturn III, IAU otherwise) at the reference epoch → the same point in every source at its own
  epoch → bicubic sample. Geometry from the Horizons-validated ephemeris and each frame's measurement.
- Weights: quality × limb feather (emission cosine in that source) × visibility × (not a moon or
  moon shadow on the disc). Each source brightness-matched to the reference frame.
- **Limb darkening corrected**: each sample × (μ_out/μ_source)^k, k fitted on the reference frame
  (Saturn 2026-11-08: k ≈ 0.65; Jupiter 2026-03-08 sharpened stacks: k ≈ 1.1).
- Off the disc (sky, rings) stacked aligned on the sky; around moons only the reference frame
  counts. Saturn: near half of the rings kept on top of the globe.
- Output: corrected view (unmirrored, axis up, like WinJUPOS) or as captured; 16-bit TIFF,
  `.derot.json` and a `.derot-log.json` listing every frame, its weight and gain.

## Synthetic truth (textured rotating Jupiter, 9 frames over 16 min)
| Region (emission cosine μ) | RMS error vs. a direct render at the reference epoch |
|---|---|
| μ > 0.4 (interior) | 0.02–0.1 % |
| 0.2–0.4 | ≤ 0.5 % |
| < 0.2 (limb zone, seeing blur) | ≤ 2 % |
Without the limb-darkening correction the interior error was 2–6 %; with no limb darkening at
all the geometry alone is exact to 0.03 %. Noise drops as expected with the number of frames.
Tests: `tests/test_derotate.py` (truth, noise, no ghost moons, real moons kept, rings preserved).

![synthetic](img/phase3_synthetic.jpg)
*Single frame · derotated stack · truth · |error| ×8*

## Saturn 2026-11-08 vs WinJUPOS (same image counts and reference times)
The 7 WinJUPOS outputs (6–15 frames, 11–33 min) were recreated with the same number of frames
nearest each reference time. Equal sharpening applied to both:

![saturn](img/phase3_saturn_vs_winjupos.jpg)

- Same orientation and geometry; detail on the globe equal or better (high-frequency energy
  0.0153–0.0171 vs 0.0107–0.0140 for WinJUPOS).
- **Limb:** WinJUPOS' 2056_3 has a bright seam along the left limb; ours has none.
- **Moons:** Tethys was in transit with its shadow on the disc at 20:45:50 (ephemeris: 0.18/0.46 R,
  shadow 0.42/0.60 R). It appears once, at its true position, in our output; no ghosts.
- Rings stacked (smooth) and correctly occluding the globe.

## Jupiter 2026-03-08 vs WinJUPOS (25 frames, 31 min, 19:10:00)
![jupiter](img/phase3_jupiter_vs_winjupos.jpg)

Same orientation, Ganymede at the limb in the same place, same belt detail; WinJUPOS shows a dark
band along its left limb, ours does not.

**Finding while validating:** this night's stacks are *not* mirrored but rotated 180° (Ganymede at
the limb fits only that, 3.4 px), although WinJUPOS' mirror flag is set. Measurement now detects
moons down to the limb, lets a single tightly-matching moon decide, and votes across all frames.

## Deliverables
- `derot derotate <folder> [--ref mid|HH:MM:SS|ISO] [--count N | --window 20m] [--every 2m]
  [--system II] [--view corrected|captured] [--out DIR]`
- Derotate tab in `derot-ui`: reference-time slider, window, system, view; preview, save image,
  save series (`out/compare/phase3_ui_derotate.png`)
- Speed: ~0.1 s per derotated Saturn image (16 frames), ~0.5 s for 25 Jupiter frames.
- 95 tests pass; ruff and mypy clean.

## Known limits
- Moons on the disc are taken from the reference frame; if the reference time lies between frames,
  they are drawn where they were at the nearest frame (a few seconds of motion).
- Within ~0.2 R of the limb, seeing blur cannot be undone; the limb blend hides the resulting
  small mismatch (no seam), as WinJUPOS does.
