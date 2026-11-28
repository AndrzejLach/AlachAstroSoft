# Phase 1 — Ephemerides: validation (2026-11-28)

## Acceptance criterion
> CM longitudes within 0.1° and P, De, Ds within 0.01° of JPL Horizons over 1990–2040 for all
> planets; moon offsets within 0.1″.

**Met.** Reference: `tests/data/horizons/*.csv` (41 epochs per planet, 1990–2040, plus the 2026-11-08
session; 21 epochs per moon), fetched with `scripts/fetch_horizons.py`, geocentric, plus 10 epochs
of Jupiter from Mauna Kea for the topocentric path.

| Planet | max ΔCM | max ΔDe | max ΔDs | max ΔP | Δ diameter | Δ illum. |
|---|---|---|---|---|---|---|
| Mercury | 0.0000° | 0.0000° | 0.0000° | 0.0000° | 0.0000″ | 0.0000 % |
| Venus | 0.0000° | 0.0000° | 0.0000° | 0.0001° | 0.0000″ | 0.0000 % |
| Mars | 0.0000° | 0.0000° | 0.0000° | 0.0001° | 0.0000″ | 0.0000 % |
| Jupiter (III) | 0.0024° | 0.0000° | 0.0000° | 0.0000° | 0.0000″ | 0.0000 % |
| Saturn (III) | 0.0019° | 0.0000° | 0.0000° | 0.0000° | 0.0000″ | 0.0000 % |
| Uranus | 0.0007° | 0.0000° | 0.0001° | 0.0002° | 0.0000″ | 0.0000 % |
| Neptune | 0.0005° | 0.0000° | 0.0000° | 0.0000° | 0.0000″ | 0.0000 % |

Moon offsets (max error vs Horizons): Galilean and Saturn moons < 0.0001″ (same JPL kernels);
Uranus moons ≤ 0.037″, Triton ≤ 0.011″ (Horizons uses newer satellite solutions than `ura111`/`nep097`).

## Conventions found by comparing with Horizons (documented in `geometry.py`)
- Sub-observer point (CM, De): light-time-corrected direction **without** aberration.
- Position angles (P, bright limb) and moon offsets: apparent direction, true equator & equinox of date.
- Sub-solar point: Sun→planet light-time **plus** aberration from the planet's orbital velocity
  (this took Mercury's sub-solar longitude from 0.011° to 0.0000°).
- Horizons' S-T-O phase angle includes the observer's annual aberration (constant ±0.0057°); we
  report the geometric phase angle, which reproduces Horizons' illuminated fraction exactly.
- Remaining CM differences for the giants (≤ 0.0024°) are a W-epoch detail, 40× inside tolerance.

## Cross-checks with WinJUPOS (reference, not truth)
- De: WinJUPOS' −6.39° is **planetocentric**. Horizons gives −7.837° planetodetic, the same latitude.
- Saturn CM I/III at 2026-11-08 20:45:50: WinJUPOS is 0.06° below ours. Ours matches Horizons'
  System III to 0.003°, so we keep ours. 0.06° is Saturn's rotation in ~6.4 s.

## Owner-session findings
- **Stacks are mirrored E-W**: Titan's predicted position fits only a mirrored view
  (`out/compare/phase1_orientation_check.png`). The WinJUPOS `.ims` mirror flag is set for all 15 stacks.
- **Image scale** 0.1565″/px → effective focal length ≈ 3820 mm, barlow ≈ 1.57×.
- **Open (Phase 2)**: rings are level in the stacks, so celestial north is ~3.5–4° from image-up;
  WinJUPOS stored −0.25°. Rotation convention to be settled when we fit rotation ourselves.

## Kernels
DE440s (1849–2150) plus 1990–2040 excerpts of jup365, sat441, ura111xl-7xx and nep097 (~110 MB) in
`~/Library/Application Support/derot/kernels` (`derot kernels download`). Outside 1990–2040, moon
positions raise a clear range error; planet geometry works 1850–2150.

## Deliverables
- `derot ephem <planet> --time|--from/--to/--step|--files <folder> [--moons] [--site] [-f csv|json]`
- `derot kernels download|path`
- `derot-ui`: Ephemeris tab (geometry + moons, copy, CSV export) — `out/compare/phase1_ui_*.png`
- 66 tests pass; ruff and mypy (strict on core) clean.
