# Saturn — 2026-11-08

Source folder (originals, read-only): `~/Documents/Astrophotgraphy/2026/11-08/raw/saturnPiPPConv/`
Files under `raw/` and `winjupos/` here are **symlinks** to that folder.

## Equipment / setup
- Telescope: GSO Classical Cassegrain 8" f/12 (203 mm, native focal length ≈ 2436 mm)
- Camera: ZWO ASI462MC (colour/OSC), 2.9 µm pixels, UV/IR-cut filter
- Capture software: ASICap
- Observer location: 54.56° N, 18.54° E (rounded to 0.01°, which is plenty for planetary work).
  WinJUPOS used a placeholder (15.0° E, 50.0° N). For Saturn the topocentric difference is under 1″.
- Optical train: telescope → ZWO ADC → barlow ≈ 1.5× → camera. **No diagonal.**
- Image scale (Phase 1): Saturn's equatorial diameter at 20:45 UT is 19.281″; with WinJUPOS'
  R = 61.587 px this gives **0.1565″/px**, i.e. an effective focal length ≈ 3820 mm, barlow ≈ **1.57×**.
- Orientation (resolved, Phase 1): the stacks are **mirrored E-W** (north up, east right). Proof:
  Titan is predicted 32.6″ E / 20.7″ N of Saturn and sits upper-right in the stacks; the ring
  shadow side agrees. The optics alone cannot mirror, so the flip happens in software (ASICap flip
  setting? PIPP/AS!3 row order?). WinJUPOS measured the stacks with "mirrored" on, so its outputs
  are the correct sky view. See `out/compare/phase1_orientation_check.png`.
- Rotation (open, Phase 2): rings are level in the stacks, so Saturn's axis is ~vertical and celestial
  north is ~3.5–4° from image-up (P = 3.44°). WinJUPOS stored −0.25°.
- Original SER captures: OPEN. Location unknown. ASICap SER files should carry per-frame timestamps.

## Pipeline (inferred from file names)
SER → PIPP (crop/centre) → AutoStakkert!3 (Laplace 6, 42 AP) → `_conv` TIF → WinJUPOS measure → WinJUPOS derotate.

## raw/ — 16 stacked images
`YYYY-MM-DD-HHMM_T-Saturn_pipp_lapl6_ap42_conv.tif`, 640×480, 16-bit RGB.
Time in name = UT start, `HHMM_T` = hour, minute, tenths of minute (2044_8 = 20:44:48 UT).
Span 20:38.3 – 21:13.0 UT. 2038_3 has no WinJUPOS measurement.

## winjupos/
- `HHMM.T-…ims` (15, dot in time): WinJUPOS **binary** measurement of each TIF. Format undocumented.
- `HHMM_T-…ims` + `.ims.xml` (7): measurement of each **derotated output** PNG. XML is readable
  (WinJUPOS 12.4.1 `ImageMeasurementSettings`).
- `HHMM_T-…png` (7): derotated outputs, 480×480 16-bit RGB, Saturn centred at (239.5, 239.5),
  Req = 61.6 px, rotation 0°, not mirrored. `_WS*` = wavelet-sharpened versions.

| Output | JD (UT) | CM I | CM III | De | N images | span min |
|---|---|---|---|---|---|---|
| 2045_8 | 2461353.36516 | 250.48 | 103.78 | −6.39 | 6 | 10.8 |
| 2048_5 | 2461353.36703 | 252.06 | 105.30 | −6.39 | 8 | 17.3 |
| 2050_6 | 2461353.36846 | 253.27 | 106.46 | −6.39 | 10 | 19.6 |
| 2052_7 | 2461353.36993 | 254.51 | 107.65 | −6.39 | 12 | 24.0 |
| 2053_9 | 2461353.37078 | 255.23 | 108.34 | −6.39 | 13 | 28.3 |
| 2056_3 | 2461353.37245 | 256.64 | 109.69 | −6.39 | 15 | 32.6 |
| 2057_6 | 2461353.37336 | 257.41 | 110.43 | −6.39 | 14 | 32.6 |

(JD 2461353.36516 = 2026-11-08 20:45:50 UT — matches the file name.)

## WinJUPOS measurements of the stacks (decoded from binary .ims)
Field map: `docs/formats/winjupos-ims.md`. Centre in .ims convention (image corner origin;
subtract 0.5 for the XML / pixel-centre convention). Every UT matches the file name to within 1 s.
All 15 share R = 61.587 px and rotation −0.250°. The mirror flag is set the same way in all 15 (probably mirrored).

| File | UT | cx | cy |
|---|---|---|---|
| 2040.4 | 20:40:24 | 319.82 | 240.30 |
| 2042.7 | 20:42:41 | 319.93 | 240.31 |
| 2044.8 | 20:44:47 | 320.02 | 240.36 |
| 2046.9 | 20:46:53 | 320.15 | 240.41 |
| 2049.0 | 20:48:59 | 320.04 | 240.37 |
| 2051.2 | 20:51:12 | 320.01 | 240.32 |
| 2055.5 | 20:55:30 | 319.97 | 240.33 |
| 2057.7 | 20:57:42 | 319.76 | 240.37 |
| 2100.0 | 21:00:00 | 319.99 | 240.41 |
| 2102.1 | 21:02:06 | 320.13 | 240.39 |
| 2104.4 | 21:04:24 | 319.99 | 240.27 |
| 2106.6 | 21:06:35 | 320.14 | 240.07 |
| 2108.7 | 21:08:41 | 320.10 | 240.21 |
| 2110.9 | 21:10:53 | 320.07 | 240.14 |
| 2113.0 | 21:12:59 | 320.06 | 240.15 |

Note: the radius is identical in all 15 to 3 decimals, so it was probably fixed or copied
rather than fitted per image. That matters for the Phase 2 "radius within 0.5%" test.

## Visible features
Rings nearly edge-on (B ≈ −6.4°). One moon ~200 px **right** of the planet in TIF 2044_8, but ~200 px
**left** of it in derotated output 2045_8 → the source TIFs are probably mirrored (e.g. Newtonian /
diagonal) and WinJUPOS un-mirrored them when measuring. To confirm with owner.
