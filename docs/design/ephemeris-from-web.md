# AlachPlanets features in the app's Ephemeris

Status: **approved and built 2026-12-29** (owner: all five steps, Saturn first). Left out by the owner's choice: Mars'
moons, moon events of Mars/Uranus/Neptune, and calendar (.ics) files. Checks: docs/validation/ephemeris-visual.md.

Owner's request: move what alach.pl/planets does into the app's Ephemeris, including the improved Saturn.
Page source: branch `claude/fervent-bohr-b3e5d9` (`web/`, `src/derot/web/`), not merged into the app's line.

Pictures (git-ignored): `out/compare/planets-saturn-before-after.png`,
`out/compare/planets-icegiants-before-after.png`, `out/compare/planets-app-saturn.png` (the app today).

## 1. Recommendation

Native SwiftUI on the Python core, not the web page in a web view. The page took its astronomy from this core, so
most of the work is showing it; a web view would bring a second look, second settings (site, GRS, limits) and
data that ends in 2032. The page's browser maths is not ported: the core is the reference for it already.

## 2. Saturn (and Uranus, Neptune)

The app shows Hubble's OPAL maps in their own colours. Those are not true colour: Saturn comes out green
with pastel bands and a burnt-out equatorial zone, Neptune green.

| | App today | Proposed |
|---|---|---|
| Globe | green, a hue per band | butterscotch; 25 % of the band hues kept, all the brightness detail |
| Equatorial zone | clipped at white | soft shoulder above 62 % |
| Beside the rings | black hairline where the map has no data | filled from the neighbouring rows |
| Unimaged polar caps | a visible cut (Neptune, Uranus) | faded into the band beside them |
| Ring colour | the globe's green, dimmed | pale cream, less saturated than the globe |
| Ring gaps | Cassini | Cassini and Encke |
| Ring brightness | fitted on 9 of the owner's Saturn nights | **kept**: better founded than the page's fixed values |
| Edges | supersampled | kept |

A prototype of the globe part (rows 1-4) on the app's own renderer: Saturn's clipped pixels fall from 0.6 % to 0,
at the same render time (0.7 s at 900 px). Ring colour and the Encke gap are not in the prototype.
Uranus needs a gentler stretch than the page's: on the app's renderer it exaggerates the map's grain.

- New `core/simulate/mapcolour.py`: `natural_look(map) -> PlanetMap`, from the page's
  `texture_levels` and `_fill_unseen`. `src/derot/web/site.py` would call the same function.
- Only for downloaded reference maps. **The owner's own maps and photos never change colour**, and a simulation
  compared with a photo still takes the photo's colour.
- Applied in `simulate_moment` and `live_globe`, so the sharp picture and the live globe agree while zooming.
  A version number goes into the picture and texture cache keys, or old green pictures would stay.

## 3. What the page has and the app does not

| Feature | In the app | Where the numbers come from |
|---|---|---|
| Constellation, magnitude, size under the verdict | verdict header | Skyfield `load_constellation_map`, `magnitudelib` |
| R-B dispersion at the best time and the moment | verdict, inspector "Imaging" | `core/capture/equipment.dispersion_arcsec` |
| Refraction, parallactic angle | inspector | Saemundsson; parallactic is in `/api/ephem/moment` already |
| Moon: lit %, altitude, distance from the planet | inspector, amber when bright and near | Skyfield + DE440s |
| Mars Ls and dust season; Venus/Mercury elongation, next half phase | inspector | Allison & McEwen 2000; `geometry` |
| All planets on one night | new view "All planets" | `night_plan` x 7 |
| 45 coming nights: night bar, window, best, size, events, 3 starred | new view "Coming nights" | `night_plan`, `events_report` |
| Play the night | timeline button | live globe + `moon_track`, both exist |
| Axis, grid with degrees, moon orbits on the disc | disc switches beside Names | `core/simulate/outline.py`, `moons.py` |
| Real stars behind the planet | disc background | star catalogue from the page (BSD-3, notice added) |
| GRS bar while it faces us; full moon names; "now" line; window times | timeline | `grs` events, `night` reply |
| Moons across the night on the timeline's axis | Altitude / Moons switch under the disc | `/api/ephem/strip` |
| Start / middle / end of an event | event row opens | `EventDTO` |
| Save picture | disc menu | the moment's picture with planet, UT and site |
| When the GRS value was last checked | GRS setting | `grs_checked`, from the page's branch |
| Whole-sky map | inspector | `altaz` of the seven planets, Sun and Moon |

Already in the app, so nothing to do: season strip, GRS setting, limits, notifications, orientation, zoom, names,
night vision (Collimate; gets a switch here).

**Left out**: consent, cookies, geolocation, offline mode, phone layout, the planet chips' colours. The UT / Local
switch too: the owner's rule of 2026-12-12 is both side by side.

## 4. Layout

The three-column planner stays as audited on 2026-12-13. The view switch grows from Planner | Table to
**Planner | Coming nights | All planets | Table**; a click on a night or planet opens it in the Planner.
Colours follow the app's rules (accent only for the selection and the primary action), not the page's Arctic and green.

## 5. Service and types

- `GET /api/ephem/moment`: adds `magnitude`, `constellation`, `moon {lit, alt_deg, away_deg}`, `refraction_deg`,
  `dispersion_arcsec`, `mars {ls_deg, season}`, `elongation {deg, side}`, `dichotomy`.
- `GET /api/ephem/ahead?planet=&from=&nights=45`: a night per row (twilights, observable, best, size, event count, star).
- `GET /api/ephem/tonight?date=`: a row per planet.
- `POST /api/simulate/moment`: adds `overlays {axis, grid, orbits}` as polylines in picture pixels, like `outlines`.
- Core: `core/ephem/sky.py` (Moon, magnitude, constellation, refraction), `core/ephem/seasons.py` (Ls, dichotomy),
  `core/ephem/ahead.py` (rows, stars).

## 6. Tests

- Magnitude, Moon, elongation, Mars Ls against JPL Horizons fixtures (ground rule), constellation against IAU positions.
- Saturn: mean disc colour warm (R > G > B), no clipped pixels, no dark row beside the rings; own maps byte-identical.
- Live globe texture and picture from the same coloured map.
- `ahead` rows equal `night_plan` and `events_report` night by night; 45 nights in under 2 s.
- App self-test: each new view opens, a click lands on the right night, Play moves the moment and stops on a drag.

## 7. Steps (each one a commit, app rebuilt and self-tested)

1. **P1 Saturn**, Uranus and Neptune look, rings.
2. **P2 Facts**: constellation, magnitude, dispersion, Moon, Mars season, elongation.
3. **P3 Coming nights and All planets**.
4. **P4 Disc**: axis, grid, orbits, stars, Save picture, Play the night.
5. **P5 Timeline**: GRS bar, names, now line, Moons switch, event start / middle / end, sky map.

## 8. For the owner to decide

1. **Moons of Mars** (Phobos, Deimos) and events of Mars', Uranus' and Neptune's moons: Mars needs one more 60 MB
   kernel in the app, for moons hardly anyone images. Recommended: leave them on the page.
2. **Calendar files (.ics)**: on 2026-12-12 notifications were chosen instead. Recommended: keep it that way.
