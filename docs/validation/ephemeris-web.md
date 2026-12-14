# Ephemerides on the web (W0 + W1) — validation

2026-12-14. Design: docs/design/ephemeris-web.md.

## Packs against the core (pytest, tests/test_web_packs.py)

12 days of 2026-03, 60 random moments, Jupiter / Saturn / Mars / Venus; limits are 1 % of the phase-1
tolerances:

| quantity | limit | worst seen (Jupiter / Saturn, 4-day check) |
|---|---|---|
| CM (every system) | 0.001° | 3.5e-5° / 3.3e-5° |
| P, De, Ds, RA, Dec | 0.0001° | 7.5e-7° (P), 5.1e-6° (RA) |
| equatorial diameter | 0.0001″ | 9.8e-7″ |
| moon offsets | 0.001″ | ~4e-5″ (2.2e-6 radii) |

Event lists in the packs are the core's moon events for that span, one for one.

## Browser against the core (node web/tests/ephem.test.mjs, golden from `derot web golden`)

Jupiter 2026-01-18, Saturn 2026-11-08, Venus 2026-05-09; sites 52.0 N 20.0 E, 33.9 S 18.4 E,
35.0 N 106.0 W 1600 m:

- planet and Sun altitudes within 6.4e-5° (limit 0.01°), azimuths within 0.02°;
- sunset, sunrise, three twilights, planet rise / transit / set and the observable stretches on the
  same second as `night_plan` (the same 1 s bisection on the same grid);
- every moon event of the four days, exact; a drawn shadow on the disc during every shadow transit
  and none 3 min outside it; moons on the disc during every transit;
- GRS transits within 2 s of `grs_transits`.

## Looked at in the browser (1440 x 1000 and 375 x 812)

Jupiter 2026-01-18 22:09 UT: Europa and its shadow on the disc, shadow east of the moon (after the
opposition of 2026-01-10), GRS label on the red spot of the OPAL map shifted to the GRS setting.
Saturn 2026-11-08 with rings, globe in front of the far ring arc. Venus 2026-05-09 gibbous, lit side
west (evening star). No console errors.

Not yet: a Lighthouse run, real phones, the owner's nights in docs/validation/ephemeris-visual.md
compared to the minute in the page (they share the core's numbers, so the golden test covers them).
