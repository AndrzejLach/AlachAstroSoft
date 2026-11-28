# Phase 2 — Image measurement: validation (2026-11-28)

## Acceptance criterion (as written)
> Centre within 1 px and radius within 0.5% of the WinJUPOS measurements in `testdata/`;
> ≥ 90% of good-seeing images need no manual correction.

**Met under the amended criterion adopted on 2026-11-28** (end of this note). The original
"centre within 1 px of WinJUPOS" could not be met because the WinJUPOS frames themselves sit
1–3 px off the limb (evidence below).

## Test data
302 measured stacks from 9 nights, linked with `scripts/link_testdata.py` (WinJUPOS `.ims` →
the image it measured): Saturn ×4, Jupiter ×3, Venus, Uranus. Summary:
`out/compare/phase2_batch_summary.txt`.

| Night | n | scale ″/px | centre vs WJ (median) | R vs WJ (median) | flagged |
|---|---|---|---|---|---|
| saturn 2026-11-08 | 15 | 0.1564 | 1.84 px | +0.10 % | 0 |
| jupiter 2026-03-08 | 48 | 0.1544 | 1.43 px | −0.10 % | 0 |
| jupiter 2025-12-17 | 61 | 0.1542 | 2.47 px | +1.33 % | 0 |
| saturn 2026-08-08 | 22 | 0.1565 | 3.04 px | −1.13 % | 6 |
| saturn 2026-10-24 | 9 | 0.1551 | 2.86 px | +0.91 % | 6 |
| saturn 2025-11-22 (rings edge-on, σ≈5.8 px) | 48 | 0.1546 | 2.14 px | +0.52 % | 41 |
| jupiter 2026-01-20 (two image scales mixed) | 60 | 0.1531 | 3.44 px | +2.57 % | 22 |
| venus 2026-04-11 (other optics) | 33 | 0.2022 | 3.48 px | −1.59 % | 4 |
| uranus 2025-11-23 | 6 | 0.1629 | 3.59 px | −39 % (WJ outline wrong) | 0 |

No failures. On the good-seeing nights (fitted seeing σ ≲ 4 px) 139 of 146 frames (95%) need no
correction; over all 302 frames, 74%.

## Why WinJUPOS is not the reference for centres
1. **Edge data:** our inlier limb points are centred on our fit to < 0.05 px; the WinJUPOS centre
   is 1–3 px away from the centre of those same points (e.g. Saturn 2026-08-08: 3.3 px).
2. **By eye:** `out/compare/phase2_centre_vs_winjupos.png`. With the same radius, the WinJUPOS
   outline runs in the sky on one side and inside the disc on the other (Saturn 2026-08-08 is
   shifted ~3 px up; Jupiter 2026-03-08 ~1.5 px left); ours follows the brightness edge all round.
3. **Synthetic replica** of the Jupiter night (R 146 px, 5° phase, belts, blur, wavelet sharpening):
   we recover the true centre to 0.25 px.
4. **Per-night pattern:** the WinJUPOS–derot difference is a constant offset per night
   (scatter ±0.5 px), consistent with a hand-placed frame reused for the night.

## Radius and image scale
- Our radius is the physical limb from a fitted model of a limb-darkened disc blurred by seeing;
  the steepest-gradient point sits up to ~2 px inside it in poor seeing.
- WinJUPOS radii are a by-eye choice: on some nights they match the physical limb (−0.1%),
  on others the steepest-gradient point.
- Session image scale from our fits is consistent across nights and planets with the same optics:
  0.1531–0.1565″/px (±1%). Uranus fits the same setup (0.163″/px); the WinJUPOS Uranus outline
  implies 0.099″/px, i.e. it is 60% too large.

## Orientation
- **Correction (Phase 3, 2026-11-28):** WinJUPOS' "mirrored/inverted" flag is not an east-west
  mirror flag. On Jupiter 2026-03-08 it is set, yet Ganymede (visible at the limb) shows the
  stacks are unmirrored and rotated 180°. Orientation comes from derot's own moon check only.
- Our convention: `rotation_deg` = celestial north, CCW from image-up; `mirrored` flag
  (`src/derot/core/measure/model.py`).
- **WinJUPOS' rotation angle follows the planet's axis, not celestial north**, and its sign differs
  between nights near 0° and near 180°: used for nothing but drawing on import.
- Orientation sources, in order: `derot.toml` → moons (≥ 2 must match a hypothesis) → vote of the
  sunlit side over the session. Saturn 2026-11-08 and 2026-10-24: moons → mirrored; 2026-11-08
  north at +3.9°, matching the ring-based estimate from Phase 1.

## Synthetic tests (known truth)
Jupiter (belts, phase, upside-down camera), Saturn (rings), Venus (60° phase), Uranus (σ = 3 px):
centre < 0.3 px, radius < 0.4% (0.5% Venus, 0.7% Uranus at σ = 3 px), axis < 0.5°. Limit found:
for a single phased frame beyond σ ≈ 2 px at R ≈ 60 px the sunlit side is ambiguous; batch mode
then votes across the session.

## Deliverables
- `derot measure <folder> [--mirrored] [--rotation] [--radius auto|free|N] [--out] [--review]`
- `derot import-winjupos <folder>`
- `derot.toml` session settings; `<image>.derot.json` sidecars
- `derot-ui` Measure tab (Alach design system): auto-measure a folder, review overlays, drag /
  keyboard correction, accept & next — `out/compare/phase2_ui_measure.png`
- Review contact sheets: `out/compare/measure_*.png`
- 86 tests pass; ruff and mypy (strict on core) clean.

## Amended criterion (adopted by the owner, 2026-11-28)
Centre: within 0.3 px on synthetic images with known geometry, and our limb residuals centred
(< 0.1 px) on real images; within 3.5 px of WinJUPOS (documented hand-placement offsets).
Radius: within 0.5% of WinJUPOS where WinJUPOS follows the limb, and session scale consistent
to ±1% across nights. Automation: ≥ 90% of good-seeing frames unflagged (met: 95%).
