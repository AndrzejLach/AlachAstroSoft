# Phase 5 — Bulk processing, presets, progress UI, packaging: validation (2026-11-28)

## Acceptance criterion
> One command or click processes a full night's folder; `.app` launches on a clean Mac.

**Met** (clean-Mac check done as a clean environment on this Mac; a check on another Mac or
user account is left to the owner).

## One command / one click
- `derot night <night folder> [--preset] [--dry-run] [--overwrite] [--workers]`
- **Night** tab: drop folders → groups listed → preset → Process (progress bar, live log,
  Cancel, summary of derotated images, Reveal in Finder).
- Discovery on the owner's nights (dry run): 2026-11-08 → both Saturn stack sets (PIPP and
  non-PIPP, 16 frames each), stray `_WS/_PS` copies skipped; 2026-03-08 → three Jupiter sets;
  2025-12-17 → three Jupiter sets (raw, WSB-sharpened, 640×640 animation stacks).
- End-to-end on a copy of 2026-11-08: 2 groups, 32 frames measured (0 flagged, orientation from
  moons), 16 derotated images, report + summary in **41 s** (parallel fits, ~2.5 cores busy).
  A second run resumes in 0.6 s with nothing redone.

## Presets
Built in: `series-20m` (default), `single-mid`, `winjupos-like`, `measure-only`. Own presets as TOML
in `~/Library/Application Support/derot/presets/`; a night's `derot.toml` may pick a preset and
override keys under `[night]`. `derot presets` lists them.

## Packaging
- `scripts/build_app.sh` → `dist/AlachAstroSoft.app` (arm64, 355 MB) and `dist/AlachAstroSoft-0.5.0-arm64.zip` (205 MB).
- Bundled: JPL kernels (works offline), Geist (SIL OFL, `src/derot/ui/fonts/OFL.txt`), icon.
- Ad-hoc signed (`pl.alach.alachastrosoft`). Without a Developer ID, first launch on another Mac needs
  right-click → Open (Gatekeeper).
- **Clean-environment self-test**: empty HOME, minimal PATH, no uv, no settings, no kernel folder →
  the app uses its bundled kernels, loads Geist, processes a synthetic night with worker processes
  and renders its window: `SELFTEST OK` (`AlachAstroSoft --selftest <png>`).

## Tests
103 pass (presets, discovery, night pipeline with resume/cancel/report, CLI dry run, Night tab,
bundled-kernel fallback, plus all earlier phases); ruff and mypy clean.

## Kept open for Phase 4
The job pipeline takes typed steps per group; video measurement/derotation (on hold) will be
another step type and a preset option.
