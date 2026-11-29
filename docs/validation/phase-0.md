# Phase 0 — Groundwork: validation (2026-11-28)

## Acceptance criterion
> All files in `testdata/` load; parsed UTC times match the owner's notes.

**Met** for the current test data (`testdata/saturn/2026-11-08`). Caveat below.

## Results
`uv run pytest`: 43 passed, 0 skipped. `ruff check`: clean. `mypy` (strict on `core/`): clean.

| Check | Result |
|---|---|
| 16 AS!3 stacks (TIF, 640×480, 16-bit RGB) load | ✅ 16/16 |
| 9 WinJUPOS derotated PNGs (480×480, 16-bit RGB) load | ✅ 9/9 |
| 22 WinJUPOS `.ims` + 7 `.ims.xml` parse | ✅ |
| UT from stack file names vs WinJUPOS stored JD | ✅ 15/15 within 1 s (2038_3 never measured) |
| `.ims` vs `.ims.xml` (time, centre, radius, rotation, site) | ✅ 7/7 |
| SER read/write round-trip: mono 8/12-bit, Bayer RGGB/GBRG, RGB 8/16-bit, BGR | ✅ synthetic |
| SER per-frame timestamp trailer and header UTC | ✅ synthetic |
| SER truncated file, lazy memmap | ✅ synthetic |
| FITS bottom-up / `ROWORDER=TOP-DOWN`, colour planes, `DATE-OBS` | ✅ synthetic |
| Time priority: SER frames → SER header → FITS → file name → mtime (uncertain) | ✅ |
| `derot info` on the test folders | ✅ every file listed with the right size, depth and UT |

## Caveat (closed 2026-11-30, Phase 6a)
The owner's ASICap captures are **AVI**, not SER; the only real SER files are PIPP output. Checked on
`testdata/uranus/2026-11-08/references/pipp/*.ser` (14832 frames): header, colour id 101 (BGR -> RGB),
byte order, frame count and size are read correctly; PIPP writes no per-frame timestamps for AVI input.
ASICap AVI + log are covered by the new AVI reader (docs/validation/phase-6.md).

Original caveat: **No real SER capture yet.** The SER reader is tested only against files we wrote ourselves to the
published spec. Before Phase 4 an ASICap SER from this setup must be added to `testdata/` and checked:
the header fields, the byte-order flag, the Bayer pattern, and per-frame timestamps against ASICap's log.
The ASICap file-name pattern also gets added then.

## Pixel convention (decided)
Centre coordinates are 0-based with the origin at the **centre** of the top-left pixel, the same as the
WinJUPOS XML. The binary `.ims` stores values +0.5 (corner origin); the reader converts.
