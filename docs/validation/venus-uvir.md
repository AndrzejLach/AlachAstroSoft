# Venus UV + IR: filter tags, IR ghost removal (V1), colour mix (V2), maps and app (V3)

Design: docs/design/venus-uvir.md. Data: the owner's 2026 Venus nights (ASI462MC, AS!3 stacks,
240 x 240 px, UV and IR captures alternated through the evening). Every check below ran on
linked copies in `out/compare/venus-uvir/`; the owner's folders were never changed.

## The ghost is dispersed IR light

On 2026-05-09 the fitted ghost offset of the ten UV stacks (18:45-19:22 UT, altitude 19.7 ->
14.6 deg) follows the UV (0.37 um) - IR (0.80 um) dispersion predicted from the site and the
ephemeris (`equipment.dispersion_arcsec`) with a correlation of 0.999 and one constant scale,
5.13 px per arcsec (28.6 px at 18:45 -> 39.1 px at 19:22). The direction stays fixed. So it is
IR light leaking through the UV filter, shifted by the atmosphere, not a reflection (the
2026-12-06 note in phase-10.md is corrected).

## Ghost removal

Model: the UV stack = two copies of the IR stack nearest in time (the planet and the ghost)
plus a wider halo of the planet's own and the sky; only the ghost copy is subtracted.

| case | result |
|---|---|
| synthetic, ghost beside the disc (-30, -25 px, 35 %) | offset within 0.1 px, strength 0.351, 1.2 % of the ghost left |
| synthetic, ghost overlapping the disc (-14, -10 px, 30 %) | offset within 0.1 px, strength 0.298, 1.5 % left (was 7 % before the fit left the planet out) |
| synthetic, UV cloud bands the IR template lacks (-20, 14 px, 15 %) | offset within 1 px, no dark crescent |
| synthetic, no ghost | refused, image unchanged |
| no IR stack (the UV image as its own template) | offset within 1.2 px, ~13 % left: the rough fall-back |
| 2026-05-09, 10 UV stacks, raw and `_conv` | 20/20 cleaned; ghost light beside the disc 0.18-0.35 -> 0.02-0.045 of the disc; raw and `_conv` agree on the offset within 0.6 px; 27 s for all 20 |

The first approach ("once the ghost is gone the light beside the disc is round") was
dropped: the disc is gibbous and its terminator side falls off faster than the bright limb, so
the round-halo criterion pushed the ghost too far and left a black crescent. With the IR
template the cleaned UV profile across the ghost matches the IR stack's own profile (within
0.02 of the peak from 1.4 to 2.4 radii).

Residue: at a 4x stretch a faint arc remains on the far edge of the ghost (`_conv` most): the
ghost is a little softer on one side than the IR template. It is below 3 % of the planet's
peak and invisible at normal stretch.

![2026-05-09 UV stacks before (left of each pair) and after, at 1x and 4x stretch, raw and _conv](img/venus-uvir-deghost.png)

### The ghost left on 2026-06-19 (fit beside the planet only)

The owner's processed colour image of 2026-06-19 still showed the ghost: a dark patch beside the
limb and a bright remnant along it. The ghost there is small (~11-14 % of the planet, ~20 px off,
mostly over the disc) and the fit let the planet steer it: the planet copy is the IR stack, but
inside the disc UV and IR differ for real (UV cloud bands, a softer UV terminator, `_conv`
sharpening). To explain those differences the fit made the ghost a large soft blob (strength
0.24-0.38, blur 4-7 px), which over-subtracted a dark crescent beside the limb. On the owner's
`_conv`-only folder this is worse: AS!3's sharpening clips the sky noise at 0 (~21 % of the
pixels are exactly 0), so the light beside the disc is not linear any more.

Now the ghost is fitted only where the planet is not: the IR planet's outline, blurred by 3 px,
is left out down to 2 % of its brightness. The ghost's strength is read against the planet's
brightness inside the disc (with the fitted ghost taken off it).

| 2026-06-19 (8 UV stacks) | before | now |
|---|---|---|
| `_conv` (owner's folder): strength / blur | 0.24-0.28 / 4.2-6.2 px | 0.11-0.21 / 1.1-2.2 px |
| `_conv`: light beside the disc left | ~0.06 of the disc, dark crescent | 0.03, no crescent |
| raw: light beside the disc left | dark crescent + bright rim | 0.003-0.005 |

2026-05-09 (20 stacks): light left beside the disc 0.021-0.045 -> 0.002-0.006 (raw) and
0.014-0.031 (`_conv`); offsets unchanged within 1 px. Synthetic: a UV disc with cloud bands the
IR template lacks no longer gets a dark crescent (test). Pictures:
`out/compare/venus-uvir/0619/edge-test.png` (1846_5 raw and `_conv`: before, the old fit, the
new fit), `colour-after-fix.png` (colour images of both nights). Raw + `_conv` pairs in the
night folder give the cleaner result: the `_conv`-only folder keeps a faint (0.03) residue.

The filter suggestion keeps the earlier fit (disc weighted 0.3): fitted beside the planet only,
the five early UV stacks of 2026-04-19 (17:51-18:07, ghost lying on the disc) were suggested IR.
With the split, the ten nights are again 209/209 right.

Speed: fitted beside the planet only from the start, ghosts lying on a small disc ran to the
300-evaluation limit (~30 s a stack; the CI test of a deghosted folder took 162 s instead of 15 s).
The fit now runs twice: once over the whole image (disc weighted 0.3) to place everything, then
beside the planet only from there, with the halo's width held (a halo of strength 0 has any width,
so the fit wandered along it). Holding the planet copy as well was tried and dropped: on soft raw
stacks its blur must still fit the limb's tail, else the ghost grew to fill it. 2-3 s a stack again;
the nights' results are unchanged (light left 0.002-0.006 raw, 0.014-0.031 `_conv`).

Tried and dropped (2026-12-09): remaking the cleaned `_conv` twin from the cleaned raw stack.
The owner's `_conv` stacks are AS!3's 5x5 kernel on the raw stack (within 13/65535 on 2026-06-19
and 2026-05-09), so the kernel on the cleaned raw stack seemed the way round the sky clipped at 0.
It made the colour image worse on 2026-06-19 (a grey glow and a dark arc beside the limb on the
ghost side) and changed nothing visible on 2026-05-09: the raw fit leaves a tiny error along the
ghost's edge, and the kernel amplifies it ~12x, while a fit on the `_conv` stack itself takes
that sharpened edge in. The 0.03 left on `_conv`-only stacks is mostly clipped sky noise in the
measure, not a visible ghost (clean at a 6x stretch). Pictures:
`out/compare/venus-uvir/conv-remade.png`, `conv-remade-colour.png`.

## Filter suggestion

Ground truth: the stacks the owner sorted by hand into UV and IR folders on ten nights (209
stacks), linked together into one folder per night with no filter in the names.

| night | stacks (UV / IR) | right | ghost score: lowest UV / highest IR |
|---|---|---|---|
| 2026-03-21 | 13 / 10 | 23 | 0.032 / 0.025 |
| 2026-04-11 | 10 / 9 | 19 | 0.091 / 0.027 |
| 2026-04-19 | 14 / 7 | 21 | 0.018 / 0.036 |
| 2026-04-24 | 10 / 6 | 16 | 0.205 / 0.036 |
| 2026-05-01 | 15 / 15 | 30 | 0.026 / 0.049 |
| 2026-05-09 | 7 / 4 | 11 | 0.120 / 0.059 |
| 2026-05-19 | 15 / 10 | 25 | 0.040 / 0.074 |
| 2026-05-27 | 8 / 13 | 21 | 0.074 / 0.063 |
| 2026-06-19 | 8 / 10 | 18 | 0.280 / 0.103 |
| 2026-07-25 | 15 / 10 | 25 | 0.328 / 0.200 |
| **all** | **115 / 94** | **209 (100 %)**, none unsure | |

On 2026-05-09 the 19 stacks before 18:45 that the owner did not sort are all suggested IR:
their disc has the IR shape, and a UV ghost of the predicted 13-28 px would show plainly.

Found on the way: PIPP names some stacks `0001-01-01-0000_0-<real name>`; the time parser now
skips such placeholder dates (they had made 2026-03-21 look like two nights).

Each step alone failed somewhere: the ghost score alone could not split five of the ten nights
(the UV ghost overlaps the disc early in the evening, and some IR stacks carry off-disc light
of their own); the cross-fit sign alone flipped 2026-04-11 (a faint ghost, IR stacks with a
broad blob of their own). Their sum (fit evidence + score doublings) settled every night tried.
Per-stack refits of the IR group catch the early UV stacks whose ghost overlaps the disc
(2026-03-21 17:02-17:13, 2026-04-19 17:51-18:07).

Time: about 1-2 s per stack (shape groups, 6 cross-fits, one fit per IR-group stack).

## Tests

tests/test_compose.py: levels, the limb nudge, the mix formula, luminance = UV, grey glow, a
nudge > 1 px skipped with a note, the terminator ignored, folder layouts, the newest processed version, the shared moment, the
split folders' settings. tests/test_venus_uvir.py: ghost recovery (beside and overlapping), no ghost left alone, the
self-template fall-back, hot pixels on the frame edge, integer types kept, filter names, tag
sources and precedence, the suggestion on a synthetic mixed night, the split folder and night
discovery, deghost with an IR sibling (refused fits linked unchanged), an untagged folder refused.

## V2: colour from UV + IR

`derot compose out/compare/venus-uvir/0509-night` (10 deghosted UV stacks 18:45-19:22, 19 IR
stacks 17:49-19:10, 11 IR selected): measures what has no measurement, derotates both to
18:57:42 UT (the middle of the span both cover) in one frame, mixes. 12 s in all.

| check | result |
|---|---|
| IR onto UV after derotation (limb phase correlation) | 0.15 px raw, 0.19 px `_conv`: the shared frame alone lines them up |
| UV / IR disc correlation | 0.987 raw, 0.98 `_conv` |
| processed versions | `_derot_preview_proc.tif` of both taken when present |
| synthetic: nudge | 0.6 px found within 0.1 px; 3 px not applied, noted; terminators of different softness: < 0.15 px |
| synthetic: mix | R, G, B exactly IR, g IR + (1 - g) UV, UV; luminance = UV within 1e-5 |

The glow beyond the limb: IR's halo is wider (0.16 vs 0.10 of the disc white at 1.1 R), so the
plain mix (and the Photoshop layers) give an orange rim on the dark side and a blue one on the
bright limb. The blue sits on the disc (UV's limb is sharper and brighter than IR's in these
stacks) and is left as it is; the orange glow is off the planet and fades to grey from the limb
to 1.15 R. Matching the two filters' sharpness by blurring
UV was tried and dropped: the fitted blur ran to its limit (the difference is in the wings),
and the edge widths moved by < 0.4 px for 3 px of blur.

![2026-05-09 18:57 UT: UV, IR, the plain mix (UV 50 % over IR), brightness = UV, and the default
with the glow in grey; raw (top) and _conv (bottom)](img/venus-uvir-compose.png)

## V3: maps, night preset, app (2026-12-08)

`derot map out/compare/venus-uvir/0509-night --uvir`: UV map from the 10 cleaned UV stacks,
IR map from 11 IR stacks, colour map mixed from them. Both filters seen on 24 % of the map
(33 % of longitudes), UV only on 0.3 %. Dark UV markings come out tan toward the equator, the
polar collars blue-white. The globe (`derot globe <colour map>`) takes it unchanged.

![2026-05-09 colour map (UV + IR), cloud-top system](img/venus-uvir-map.jpg)

`derot night <night> --preset venus-uvir`:

| case | result |
|---|---|
| untagged copy of 2026-05-09 (30 stacks) | stops: suggestion table reported (10 UV, 20 IR, same as the owner's folders), nothing written, 63 s (ghost scoring) |
| after `derot filters --write` | ghost removal, colour at 18:57, UV / IR / colour maps: 47 s |
| tagged night, ghost removal current | colour + maps only: 15 s |

On the cleaned 18:45 UV stack the ghost side looked over-subtracted at 4x stretch (a dark notch
above the disc). It is not: at 1.3 R the cleaned UV holds 10.9 % of the disc white toward the
ghost and 31 % opposite; the IR stack itself 11.1 % and 38 %. The gibbous disc's dim side
points that way. The before/after picture is now a linear stretch.

App: the self-test runs the whole flow on a synthetic Venus night (UV stacks with a ghost of the
IR light): suggestion right for 8/8, save + ghost removal, 16 chips, colour raw + preview on the
stage, colour map and the UV / IR maps through the "Map of" picker.

Tests: tests/test_uvir_v3.py (mix where both / UV only / IR only, brightness = UV, grid and
system checks, preset waits for confirmed filters, night roots, service status / table / save /
ghost picture).

## 2026-06-19: "UV and IR discs are 1.2 px apart" (2026-12-08)

The owner's colour image of 2026-06-19 (gibbous Venus, R 37 px) failed: the limb phase correlation
said IR sat 1.1-1.2 px off UV, beyond the 1 px limit. On the lit limb the two half-brightness edges
agree to 0.3 px left-right (0.9 px up-down, which the edge shapes can explain); the correlation also
used the terminator, which is softer in UV. Taking the terminator out still gave ~1 px: IR's lit limb
is darker and its glow wider than UV's, so the two edge shapes do not line up exactly whatever the shift.
Side by side (no nudge, the 1 px nudge, the half-brightness offset) all show a thin blue rim on the
lit limb (UV's brighter, sharper limb); the nudge thickens it on one side. So the nudge now uses the
lit limb only, and one over 1 px is not applied: the image is made from the measurements as they are,
with a note. 2026-05-09 is unchanged (nudge 0.07 px). Picture: `out/compare/venus-uvir/0619/nudge-compare.png`.

