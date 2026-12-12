# Venus in UV + IR: filters, IR ghost, colour mix, maps

Owner's request (2026-12-07): derotate, stack and process Venus material shot in UV and IR, remove
the IR ghost in the UV images, make the colour image from both, and carry it into the maps.

## What the data shows

- Captures: ASI462MC, RAW8 without debayer, one filter per capture (UV or IR), alternated through
  the evening. ASICap logs no filter. The owner sorts stacks by hand into `uv/` and `ir/` folders
  (`raw/uv`, `Venus/UV`, `venusIR`, ...), which gives a ground truth on ten 2026 nights.
- Only AS!3 stacks remain on disk (240 x 240 px, mono); the AVIs are gone.
- **The ghost** is an IR image let through by the UV filter, displaced by atmospheric dispersion
  between UV and IR: a dimmer copy of the disc (often 20-50 % of the disc), beside it toward the
  horizon side. Its offset grows as Venus sets (2026-05-09: predicted UV-IR spread 13 px at
  17:49, altitude 28 deg, to 32 px at 19:22, altitude 15 deg). Early in the evening it overlaps
  the disc. (The 2026-12-06 note in phase-10.md called it a reflection; corrected.)

## Decisions (owner, 2026-12-07)

- UV or IR per stack: suggested automatically, confirmed by the owner in a table.
- Colour: R = IR, G = 1/2 IR + 1/2 UV (the owner's Photoshop recipe: UV layer at 50 % opacity
  over IR), B = UV, L = UV. Improvement over the layer recipe: both channels are brought to the
  same planet white point before mixing, so the colour does not depend on how each layer was
  stretched. The G weight is adjustable.
- IR images need nothing beyond normal processing.

## Plan

- **V1 Filters + ghost** (built 2026-12-07, docs/validation/venus-uvir.md)
  - `core/venus/filters.py`: a filter tag per stack from, in order: derot.toml `[filters]` (lists of
    frame tags `HHMM_T`, UT ranges `HH:MM-HH:MM` or `*` per filter), the file name (`_UV`,
    `-IR685`, `CH4`), the folder name or its parent's (`uv`, `venusUV2`, `UVenus`, `IrPass`;
    `UvIrCut` = L; `UVIR` / `IRRGB` composites are no filter). Untagged stacks get a suggestion
    per night:
    1. two groups by the shape of the disc and its surroundings (centred on the bright core,
       in units of its radius): IR stacks look alike, UV stacks carry the ghost;
    2. which group is UV: central stacks of each group fitted as two copies (planet + ghost) of
       the other group's, the ghost copy allowed to be negative. UV fitted with IR copies needs
       a positive ghost, IR fitted with UV copies a negative one. When the signs come out that
       way they decide; else the group with the clearly higher median ghost score (off-disc
       light in its strongest direction) is UV; else the night is "unsure";
    3. every stack of the IR group is fitted with its central stack: early in the evening the
       UV ghost overlaps the disc and the shapes are close, but the fit still sees its light.
  - `derot filters <folder> [--set 1749_0=IR ...] [--write]`: the table (stack, UT, ghost score,
    filter, source); `--write` stores `[filters]` in derot.toml and links the stacks into
    `<folder>/filters/UV/` and `.../IR/` (raw + `_conv`, copies of their measurement sidecars,
    the folder's derot.toml without `[filters]`), the same layout the owner makes by hand.
  - `core/venus/ghost.py`, with an IR stack of the night (the usual case): the UV stack is fitted as
    two copies of the IR stack nearest in time, the planet and the ghost, plus a wider halo of
    the planet's own and the sky:
    `seen = b + a0 G_s0(T(x - p)) + h G_sh(T(x - p)) + a1 G_s1(T(x - p - d))`. The ghost's shape,
    phase and halo come from real IR light; nothing is assumed about the light beside the disc
    (an earlier "the halo is round" criterion failed on the gibbous disc, whose terminator side
    falls off faster). Only the a1 term is subtracted. Without an IR stack the ghost is a copy
    of the UV image itself (seen = U + G(U), solved as a series) and the light beside the disc
    must come out round: rougher, the fall-back. A fit that does not at least halve the ghost's
    light is refused and the stack linked unchanged.
  - `derot deghost <uv folder> [--ir DIR] [--template auto|ir|self] [--out DIR]`: cleaned stacks
    (raw and `_conv`, each fitted with the IR twin of the same kind) in `<uv folder>/deghost/`
    + `deghost.json` (offset, strength, blur, ghost light before/after, template file). A folder
    with `[filters]` is split first; its UV part is cleaned. Originals never change.
  - Night discovery: a folder split by `[filters]` is replaced by its `filters/<TAG>` folders, a
    folder with `deghost/deghost.json` by that folder; nothing is counted twice.
- **V2 Filter set derotation + colour mix** (built 2026-12-07, docs/validation/venus-uvir.md)
  - `core/venus/compose.py`, `derot compose <night | filters/UV | uv folder> [--ref] [--window --every]
    [--g-ir 0.5] [--lum uv|none] [--source proc|derot] [--colour-glow] [--rederotate]`.
  - Folders: `filters/UV` (its `deghost/` when cleaned) + `filters/IR`, or a UV folder with an
    IR sibling. Stacks without a measurement are measured first (as `derot night` does).
  - One frame for both filters: derotation's corrected view is unmirrored, pole up and centred,
    with the radius = scale x the ephemeris radius; both sets are derotated with the same output
    size and one shared scale (`DerotateOptions.scale_px_per_arcsec`, the median of all stacks),
    into `<night>/compose/UV/` and `.../IR/` (kept and reused; `--rederotate`). A limb phase
    correlation on the lit limb (rim lit in both filters, terminator left out) then nudges IR onto UV;
    more than 1 px is not applied and noted, the measurements are trusted (changed 2026-12-08).
  - Moment ("mid", series): within the span both filters cover, since UV and IR are taken in
    turns; a moment outside the UV run would push all of it one way.
  - Mix: each filter to sky median 0 (beyond 1.3 R) and disc p99.5 = 1 (within 0.95 R); then
    R = IR, G = g IR + (1 - g) UV, B = UV. Brightness = UV (owner, "yes to both"): the pixel's
    colour scaled so its linear luminance Y (Rec. 709) equals UV; fades to grey where Y < 0.05
    (sky noise). Chosen over Lab L replacement: Lab works on display-gamma values and shifts the
    hue of the dim limb; the Y ratio keeps it exactly.
  - Glow beyond the limb fades to grey from 1.0 to 1.15 R (`--colour-glow` keeps it): IR's halo
    is wider than UV's (2026-05-09: 0.16 vs 0.10 of the disc white at 1.1 R) and turned orange.
    Matching the two by blurring UV was tried and dropped: the difference is in the wings, not
    the limb's sharpness, and a Gaussian does not reach it.
  - Sources: the newest processed version (`_proc`, `_proc_v2`...) of each derotation when there
    is one (owner, "yes to both"), else the derotation itself; raw -> `<time>-Venus_UVIR.tif`,
    `_conv` -> `_UVIR_preview.tif`, + PNGs and `compose.json` (stacks, levels, nudge, UV/IR
    correlation).
  - Per-channel recipes in the Process tab: later, with V3's app work.
- **V3 Maps, night preset, app** (built 2026-12-08, docs/validation/venus-uvir.md)
  - Colour map (`core/venus/uvir_maps.py`, `derot map <night> --uvir`): a map of each filter from all its
    stacks (`<UV folder>/maps`, `filters/IR/maps`, same grid and system), then mixed like V2:
    each map to white = its p99.5 (maps carry no sky: black 0), R = IR, G = g IR + (1 - g) UV,
    B = UV, brightness = UV. Where only UV was seen: UV in grey (the colour fades in over
    an IR weight of 0.2); where UV was not seen: blank. Written by the same writer as every map
    (`maps_session.write_map`): `<night>/maps/<mid>-Venus_map_<system>_UVIR` TIFF, PNG, polar views,
    annotated pictures, `.map.json` (+ `uvir`: both / UV-only share), sessions table; no
    grey-world display balance (the colour is the mix). Globe and map processing take it as is.
    Mixing the maps (not mapping the colour images) uses every stack of each filter.
  - Night preset `venus-uvir` (`core/batch/uvir.py`): per Venus stack folder of the night:
    confirmed filters (else the suggestion table is reported, `needs-filters` event, and nothing
    is written) -> split refreshed -> ghost removal (skipped when deghost.json is current) ->
    colour at mid (or a series, preset mode) -> UV, IR and colour maps.
  - Service (`service/uvir_api.py`): `POST /api/uvir/status` (layout, folders, filter per file,
    colour pictures and maps), `/api/uvir/filters/table` (tags as set, quick),
    `/api/uvir/filters/save` (derot.toml + split), `/api/uvir/ghost/table`, `GET /api/uvir/ghost`
    (before/after picture, 1x and 4x, linear); jobs `filters-classify`, `deghost`, `compose`;
    `map` with `uvir: true`.
  - App (`VenusUVIR.swift`): Filters sheet (table with a UV / IR / – picker per stack, Find
    filters, Save & remove ghost; ghost before/after with the fit), UV / IR chips in the Measure
    list, a Filters toolbar button for Venus folders; Derotate tab "Colour (UV + IR)" section
    (IR in green, brightness from UV, grey glow, processed sources, mid or the reference time;
    Process UV… / Process IR… open the derotations in the Process tab), "Map of" Colour / UV / IR
    picker; the globe shows whichever is picked.
  - Per-filter recipes: none of their own. UV and IR derotations are processed in the Process tab
    like any image; the colour step takes the newest `_proc` versions.
- **V4 Stacking**: ghost-proof centring and AP alignment (brightest disc only), filter tag at
  capture time in the Capture tab. Needs new captures.

## Tests

Synthetic: ghost recovered (a within 5 %, d within 0.5 px, light beside the disc down to the
noise), overlapping ghost, no ghost left untouched; filter sources and precedence; suggestion on
a mixed synthetic night; split folder links; discovery replacement. Real: suggestion vs the
owner's folders on the 2026 nights; ghost removal before/after on 2026-05-09
(out/compare/venus-uvir/), docs/validation/venus-uvir.md.
