# Planet maps (Phase 10a) and globe (Phase 10c)

A night's measured stacks unrolled into one map of the planet: a cylindrical map (planetographic
latitude against system longitude) plus north and south polar views. Works for every planet.

## Pipeline (core/maps/build.py)
1. **Grid**: one map pixel = one planetographic latitude + system longitude (default 0.25°).
   Longitude increases to the left (as on the disc, north up, east left); `--lon-right` flips it.
2. **Where each stack saw it**: `lonlat_to_body` → `body_to_pixels` (the exact orthographic geometry
   used by derotation) gives each map pixel's position in a stack and mu (cosine of the viewing angle).
   mu0 (cosine of the solar incidence) comes from the Sun direction at emission time in body coordinates.
3. **Hidden points never count**: far side (mu ≤ 0), night side (mu0 ≤ 0, matters for Venus, Mercury,
   Mars), moons and their shadows (derotation's moon mask), and for Saturn the rings in front of the
   globe (line of sight crosses the ring plane inside the rings) and the rings' shadow (same test
   along the Sun ray).
4. **Limb darkening**: Minnaert, I = I0·mu0^k·mu^(k−1). k is fitted per stack from its own disc
   (`fit_limb_darkening` gives p in I ∝ mu^p; at a stack's small phase mu0 ≈ mu, so k = (p+1)/2).
   Samples are divided by the Minnaert factor (mu and mu0 clamped at 0.12).
5. **Weights**: quality (sidecar `fit.weight`, else quality) × smoothstep(mu) × smoothstep(mu0) × mu²,
   so face-on, well-lit samples win and stacks fade in over mu 0.12–0.45 (no seams).
6. **Brightness matching**: stacks go in best first; each later stack gets a per-channel gain = median
   mosaic / median stack over the overlap.
7. **Polar views**: azimuthal equidistant, resampled from the cylindrical map, seen from above the pole;
   east longitude runs counter-clockwise in the north view and clockwise in the south view; longitude 0
   at the bottom of both.

## Night runner (core/maps/session.py)
`run_map(paths, opts, projections, source, ...)`: `find_measured` + the night's frame selection
(derot.toml `[derotate]`, or `--all`), loads the `_conv` twin (or raw), aligns RGB with the sidecar's
`fit.rgb_shift`, builds the map and writes to `<night>/maps/`:

| File | Content |
|------|---------|
| `<mid UT>-<Planet>_map_<system>.tif` / `.png` | cylindrical map, 16-bit TIFF; PNG with a 30° grid |
| `..._north.tif/.png`, `..._south.tif/.png` | polar views |
| `..._coverage.png` | one bar per stack: the longitudes it contributed |
| `....map.json` | per stack k, gain, seen %, longitude range; longitude coverage; files |

Unseen areas are 0 in the TIFF and dark grey in the PNG.

## Interfaces
- CLI: `derot map <folder> [--system II] [--proj cyl,north,south] [--res 0.25] [--source conv|raw]
  [--lat-limit 90] [--lon-right] [--no-grid] [--all] [--out DIR]`
- Service: job `map` (folder, system, proj, res, source, grid, all) → previews, coverage, files.
- App: Derotate tab → Map section (projections, resolution, source, grid, Make map); the result is shown
  on the stage with a Cylindrical / North pole / South pole switch and the coverage strip.

## Display colour balance
Stacks straight from the camera are often far from neutral (Jupiter 2026-03-08: R/G 0.82, B/G 1.08).
The map TIFFs keep the stacks' colour (data for the Process tab); the images meant for viewing (map
PNGs, polar PNGs, globe still and animations, the app's texture) get per-channel gains that make the
planet's mean colour neutral (green kept, from the seen pixels within 60 degrees of the equator, gains
clamped to 0.5–2). The gains are stored as `display_balance` in .map.json and reused by the globe; maps
made before it get them computed on load. Levels for every picture: black = no light, white =
the 99.8th percentile of the seen interior (a black point at the darkest belt exaggerated colour). Off with `--no-balance` (map, globe), job/route param
`balance`, or the app's "Neutral colour" toggle.

## Globe (Phase 10c, core/maps/globe.py)
- The cylindrical map laid on the planet's true spheroid (x^2 + y^2 + (z/k)^2 = 1, k = 1 - f), seen
  orthographically: a ray-spheroid intersection per pixel (2x supersampled), body lon/lat from the hit,
  then the map sampled at planetographic latitude. View = central meridian, sub-observer latitude
  (default the night's De at the map's mid-time) and axis direction on the screen (default north up).
- Shading: `limb` (mu^k, k from the map's own limb fit; default), `flat`, or `phase` (the Sun's
  direction at mid-time: the night side dark). Surface the night did not see is grey (48), shaded
  like the rest. Saturn: globe only, no rings.
- Levels: black = no light, white = the 99.8th percentile of seen pixels at least 5 degrees inside
  the seen area; the same for every frame of an animation and for the app's texture.
- Turn animation: `full` (360 degrees in the planet's own sense, looping without a repeated frame)
  or `seen` (out and back over the seen longitudes minus 70 degrees each side, turning frames not
  repeated). Default 72 frames at 24 fps. Formats webp, apng, gif (postprocess/animate.py writers)
  and mp4 (OpenCV avc1, else mp4v).
- Outputs beside the map: `<map>_globe.png`, `<map>_globe_<turn>-<fps>fps.<fmt>`, and the app's
  texture `<map>_texture.png`.
- CLI: `derot globe <map.tif|night folder|maps folder> [--lat de|deg] [--cm] [--size 600]
  [--shading limb|flat|phase] [--axis 0] [--turn seen|full|none] [--frames 72] [--fps 24]
  [--formats webp,mp4,gif,apng] [--out DIR]`.
- Service: `POST /api/globe/info` (writes the texture; planet, system, longitude sense, flattening,
  De, CM, CM rate) and job `globe` (map, size, shading, lat, cm, axis, turn, frames, fps, formats).
- App: Derotate tab → Map → Show "Globe": an interactive SceneKit globe (GlobeView.swift). The mesh
  is built in Swift on the spheroid with texture coordinates from the map's own convention (no
  reliance on SceneKit's sphere mapping); drag turns it, Spin turns it at the planet's rate, Lit
  toggles a headlight, "Night's view" returns to the mid-time CM and De. "Export turn animation"
  runs the Python renderer from the view on the stage (CM and latitude), so exports match the
  tested renderer, not the preview.

## Processing a map (core/postprocess/mapmode.py)
The Process tab and `derot process` take a map TIFF (recognised by its `.map.json`). The seen part of
the map is the planet: every planet mask inside the recipe is the seen area (`ops.fixed_mask`), with a
sharpening mask that fades over ~5 px inside its edges; the radius is the map's equatorial radius in
pixels (width / 2 pi). The recipe runs on a padded copy: wrapped left/right (longitude 0/360 has no
seam on the globe), mirrored top/bottom, unseen parts filled with a smooth continuation of the seen
ones (normalised blur, ever wider) so nothing rings against the grey "not seen" areas. Steps that need
sky or moons are off (`recipe.disc_only`: Background & glow, Highlight moons; a moon PSF becomes the
Gaussian); black points stay 0 (no sky). The result is cropped back, unseen = 0, seen >= 1 count.

Saving writes `<map>_proc[_vN].tif` + `.process.json` and, beside it, the processed map's own
`.map.json` (`processed: true`, `processed_from`, `display_balance: null`), a PNG (unseen grey, grid as
the map had) and the polar views the map had (TIFF + PNG), resampled from the processed map. These
pictures keep the processed colour and levels (no display balance or stretch); the globe shows a
processed map at its own levels too (white = 65535). Folders: only cylindrical maps are listed (polar
views, PNGs, textures and globes are products).

The globe (`derot globe --map processed|original`, service `processed`, default processed) and the
Derotate tab use the newest processed version when there is one; Derotate tab → Map has "Process map…"
(opens it in the Process tab) and a "Processed map" switch (stage previews, globe, animations).
`POST /api/map/versions` says which map is shown and its PNGs.

## Saturn's rings (Phase 10d, core/maps/ringmap.py)
- Ring map: radius r (Saturn equatorial radii, 1.2-2.31) down, ring longitude theta across (-180..180,
  measured in the ring plane from the observer direction, prograde; +-90 = ansae). Rings look nearly the
  same all round, so theta from the observer lines up nights weeks apart.
- Each stack: cells placed in the body frame (z = 0) and projected with derotation's exact projection.
  A cell is dropped where the globe hides it, where the globe's shadow falls on it (both with a margin of
  2.5 px), where the C ring lies against the globe, and on moons. Weight = quality x (radial px per
  Saturn radius / 100)^2, capped at 1.5. Each stack's radial scale is matched (+-4 %) to the best stack's
  ansa profile, then its gains (best stack first, the globe map's scale).
- Fill: radial profile from the ansae x a smooth trend (1 + Fourier terms to 2 theta, fitted on trusted
  cells inside the ring edges); filled = trust x image + (1 - trust) x profile x trend. Opacity from
  the profile relative to the B ring (90th percentile), power 0.8, floor 0.03 inside the rings.
- Products beside the map: `<map>_rings.tif` (seen), `_rings_filled.tif`, `_rings.png` (flat strip,
  filled parts dimmed), `_rings_plan.png` (from above the visible pole, near side at the bottom, with the
  globe's pole view), `_rings_profile.png`, `<map>.rings.json` (log), `_rings_texture.png` (app).
  Same counts as the map TIFF; pictures with the map's display balance and levels.
- Globe: `rings` = auto (Saturn with a ring map) | on | off. Ray-traced in the Python renderer:
  premultiplied ring colour over the globe, the globe hides the far side; phase shading adds the ring
  shadow on the globe (1 - 0.9 alpha), the globe shadow on the rings (x 0.03) and the unlit face (x 0.25).
  Picture zoomed out to the rings. Processed maps: ring colour scaled by the processed / original ratio.
- App: SceneKit annulus in the scene's ring plane at (r sin theta, 0, r cos theta), not a child of the
  globe (theta is measured from the viewer, so the rings do not turn with the globe), unlit, alpha from
  the texture, drawn after the globe without depth writes. "Rings" switch only when the map has rings.
- `derot map --no-rings` skips the ring map; `derot globe --rings auto|on|off`.
- Rings turn with the globe: theta = 0 is fixed to the night's mid CM (body longitude), not to the view.
- Processing (core/postprocess/ringmode.py): the filled ring map is processed in map mode (theta wraps,
  radius mirrored, every cell seen, radius = 1 / res_r rows); `<...>_rings_filled_proc[_vN].tif` +
  `_proc.png` (flat) + `_proc_plan.png`. The globe takes the newest processed ring map when processed
  maps are on (`processed` / `--map processed`), scaled to the original rings' alpha-weighted brightness
  as drawn with the shown map; opacity from the original. Derotate tab → Map → "Process rings…".

## Open
- Longitude direction has not yet been compared against a WinJUPOS map (no WinJUPOS map in testdata).
- Mercator: not made (optional in the design).
