# Finish tab: the last touch without Lightroom (approved and built 2026-12-28, all three stages)

A tester does the final touch in Lightroom and asked to do it here, so the whole path from video to
finished picture is in one program (feedback, 2026-12-28).

## What is already there
Levels, gamma, brightness, contrast around the planet, highlight protection, local contrast,
saturation, hue, reference palette, denoise, Export… (TIFF, PNG, JPEG).

## What is missing

| Lightroom | Here | How |
|---|---|---|
| Highlights, Shadows, Whites, Blacks | **Tone** sliders, -100 to +100 | one smooth curve on the brightness, colours keep their ratios |
| Tone curve | **Curve**: 5 draggable points over the histogram | monotone cubic (PCHIP), brightness only |
| Texture, Clarity | **Texture** (2-4 px), **Clarity** (about 8 % of the radius) | band-pass of the brightness inside the surface mask, faded at the limb as local contrast is |
| Vibrance | **Vibrance** | saturation weighted toward pale colours, in Lab |
| Colour mixer (HSL) | **Colours**: orange-red, yellow, green, blue x hue, saturation, brightness | smooth hue weights in Lab; four ranges, since planets use few colours |
| Sharpening, output size | **Output sharpening** | small unsharp mask after resizing |
| Crop, straighten | **Frame**: crop ratio, planet centred, rotate, flip, north up, size | centre and angle from the measurement; one Lanczos resample for everything |

Left out: masks and brushes, spot removal, lens corrections, catalogues, presets from Lightroom.

## Where it goes
- A sixth tab in Process, **Finish**, after Colour (Auto / Clean / Sharpen / Tone / Colour / Finish).
  Not a new step in the step bar: it is the same picture, recipe, undo and Export….
- Sections in this order: Tone, Curve, Detail, Colours, Frame. All off by default. Auto never touches
  them, so the scientific part and the taste part stay apart.
- **Before / after** compares with the picture *before Finish*, not with the raw stack.

## How it works
- New recipe steps `finish_tone`, `finish_detail`, `finish_colour`, `frame`, run last, after `moons`.
  Recipes saved earlier have none of them and give the same picture as today.
- Order: tone and curve -> texture and clarity -> vibrance and colours -> frame -> output sharpening.
- `core/postprocess/finish.py` holds the operations. `frame` changes the image size, so it is not
  part of `_render`'s mask logic: it runs on the finished array. The stage shows the crop as an outline and
  applies it on Save / Export….
- Saved `_proc` files with a frame step get a measurement with the new centre, radius and
  rotation, so Simulation and Maps still work on them.
- Maps: tone, detail and colours work; frame is hidden (as `skip_steps` does for background and moons).
- **Finish presets**: "Save finish…" stores only these steps, to reuse one look on any planet;
  "Apply to folder" uses them for a series or an animation.

## Tests
- Every slider at 0 returns the same array, bit for bit; old recipes give the same picture.
- Tone and curve are monotone, black stays black, and grey stays grey.
- Texture and clarity leave the limb's outer profile unchanged (no rim).
- Colours: moving "blue" leaves a red patch unchanged; no visible steps along a hue ramp.
- Frame: the planet's centre lands in the middle within 0.1 px; the new measurement matches a new fit.
- Live preview while dragging under 100 ms at 480 px.

## Stages
1. **F1** Tone, curve, vibrance, output sharpening; the Finish tab; before / after.
2. **F2** Frame: crop, rotate, north up, resize; the corrected measurement.
3. **F3** Texture, clarity, colours, finish presets.

## As built
- A tab inside Process; no web size limit and no signature text in Export….
- **Show framed** shows the cropped picture on the stage; off, the crop is an outline on the whole picture.
- Frame also has "Planet's axis up", offsets, and works on unmeasured images (planet found on the source picture; only
  north / axis up need a measurement).
- The service keeps the picture before Finish, so a finish slider only repeats the finish (~45 ms at 480 px).
- Service: `POST /api/process/frame` (outline, size), `POST /api/process/finish/save|load|remove`, `render` with
  `finish: false` (before) and `framed: true`, histogram `which=before`. CLI: `derot process --finish NAME|file.json`.
- Presets: Application Support/AlachAstroSoft/FinishPresets/. Results on real stacks: docs/validation/postprocess.md.
