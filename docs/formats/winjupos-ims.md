# WinJUPOS `.ims` measurement file — field map (interop, read-only)

Worked out **only from data files**: 7 `.ims` files that have a matching WinJUPOS `.ims.xml`
export were compared value by value against that XML (`testdata/saturn/2026-11-08/winjupos/`).
No WinJUPOS program code was disassembled or decompiled. We read `.ims` only to compare our
outputs against WinJUPOS. We never write `.ims` files.

Seen in: WinJUPOS 12.4.1, Saturn, 879-byte files. Little-endian. `d` = float64, `i` = int32.

| Offset | Type | Meaning | Confidence |
|---|---|---|---|
| 0 | bytes[8] | `\x07**IMS**` magic (Pascal-style length-prefixed string) | certain |
| 8 | i | 14 (version?) | unknown |
| 12 | i | 6 (Saturn body id?) | guess |
| 16 | d | Julian Date, UT | confirmed (7/7 XML, matches file names to 1 s) |
| 24 | d | observer geographic longitude, deg (east +) | confirmed |
| 32 | d | observer geographic latitude, deg | confirmed |
| 100 | d | centre X, px = XML `CenterXPixel` **+ 0.5** | confirmed |
| 108 | d | centre Y, px = XML `CenterYPixel` **+ 0.5** | confirmed |
| 116 | d | equatorial radius, px (XML rounds to 0.1) | confirmed |
| 124 | d | rotation angle, **radians** (XML `RotationAngleDeg` in degrees) | likely (0 = 0 in all 7 pairs) |
| 140 | i | 1 in all files | unknown |
| 145–147 | bytes | mirrored flag: `FF FF FF` = mirrored, `00 00 00` = not (byte 144 is `FF` in all files) | likely: matches XML (7/7) and the ephemeris check of the mirrored stacks (Titan, 2026-11-08) |
| 44…92 | d | other values (1.7769, 0.4998, …); probably display/outline settings | unknown |
| ~240 | UTF-16LE | image path after `*WS*` + int32 byte length, then observer name | certain |
| later | | `**IJD**` blocks (possibly intensity/limb-darkening settings) | unknown |

Centre convention: XML uses a 0-based pixel-centre origin (centre of a 480 px image = 239.5).
`.ims` stores +0.5, so its origin is the image corner (centre of a 480 px image = 240.0).

Open questions:
1. Mirror flag: a pair saved from the same image with the option on and off would pin down the exact byte.
2. Rotation sign: needs one measurement with a clearly non-zero rotation plus its XML export.
3. Rotation convention: the stacks store -0.25 deg, but the ring position in those images implies
   celestial north is ~3.5-4 deg from image-up (Saturn's P = 3.44 deg). Either WinJUPOS' angle is
   measured from the planet's axis, or the measurement is off. Resolve in Phase 2.
