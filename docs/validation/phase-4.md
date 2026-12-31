# Phase 4 - video derotation: tested, not needed (closed 2026-12-31)

Question: does derotating within a capture sharpen the stack? Answer: no measurable gain. The stacker's
alignment points (Phase 6c) already follow the surface as the planet turns. No video code was written.

## Test

Jupiter SER 2026-03-05 01:03:08 UT: 180 s, 11473 frames with timestamps, equatorial radius 193 px, so the
surface moves ~6 px at the disc centre (the owner's 70 s Jupiter AVIs: ~2 px, 100 s Saturn AVIs: ~1 px).

- The best 25 % of the frames (2868) were stacked whole, and the **same frames** in 3 x 60 s and 6 x 30 s pieces
  (default options). Pieces were combined by the derotation engine at the whole stack's mid-time.
- Control: the pieces combined with all times set equal, i.e. without derotation.
- Real detail = power common to stacks of the odd and even frames, per band (px per cycle), central disc (r < 0.75 R).
- Direction of rotation from the video itself: first vs last 30 s correlate at 0.998 one way, 0.977 the other
  (0.993 with no rotation). Mirrored or not cannot be told, and makes no difference here.

| Same frames, detail relative to the whole stack | 4-6 px | 6-9 px | 9-14 px | 14-24 px |
|---|---|---|---|---|
| Whole 180 s | 1 | 1 | 1 | 1 |
| 3 x 60 s, derotated | 0.973 | 0.992 | 0.996 | 0.999 |
| 6 x 30 s, derotated | 0.936 | 0.976 | 0.989 | 0.997 |
| 3 x 60 s, not derotated | 0.782 | 0.853 | 0.911 | 0.980 |

- The control loses up to 22 %, so the test does see rotation blur.
- Single 30 s pieces, almost free of rotation, average no sharper than the whole stack (0.82-1.14 in the finest
  band): there is little left for any derotation to recover.
- East and west limbs (0.6-0.95 R): 3 x 60 s derotated 1.11 / 1.02 / 1.01 / 1.01. Small, noisy area; not counted as a gain.
- Bands finer than 4 px hold no signal in this capture (S/N 0.2).

Picture (whole, 3 x 60 s derotated, not derotated): `out/compare/video-derot-test.png` (git-ignored).

## Not covered

One capture, one planet, decent seeing, our stacker only. Not tested: captures longer than 3 minutes, poor seeing
(alignment points may follow less well), AutoStakkert!3, a WinJUPOS-derotated video, and choosing the best frames across
several captures. Reopen if one of these matters. Derotating finished stacks of different captures (Phase 3) stays
the way to combine a night. Scripts and stacks of the test: `out/video-derot-test/` (git-ignored).
