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
| Saturn 2026-11-27 1958_2 (worst) | 5000 | 4734 | 266 partly outside | 193 no planet, 113 partial, 186 below min. diameter | 448 | +4.67 s | 1225 |
| Saturn 2025-08-05 2239_8 (mono) | 10000 | 10000 | none | - | 240 | +2.55 s | 1733 |
| Uranus 2026-11-08 2023_3 | 5000 | 4964 | 28 missing, 8 partly outside | (PIPP joined 3 captures) | 112 | +3.59 s | 2427 |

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
