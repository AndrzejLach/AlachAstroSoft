# ADC setup helper - design (built 2026-12-04)

Goal: set the atmospheric dispersion corrector (ADC) at the telescope quickly and right: rotate it so
its correction lies along the atmosphere's dispersion, then open the prisms until red and blue sit on top
of each other. Done live from the camera, with a prediction before you start and a log that learns
your lever setting per altitude.

## What the atmosphere does (already in core/capture/equipment.py)

- Dispersion between blue (0.47 µm) and red (0.62 µm): Edlén refractivity scaled by pressure (from the
  site's elevation) and temperature, x tan(zenith distance). E.g. ~0.8" at 45° altitude, ~2.2" at 20°.
- Direction: along the vertical circle. Blue is lifted more than red, so blue sits toward the zenith.
  In the image that direction depends on the camera's rotation, which we never need: the meter measures it.

## The meter (new)

- Source: the Capture tab's camera (or the simulated one). Colour frames at ~5 Hz go to the service
  (half-resolution RGB from the Bayer cells; a 480 x 480 ROI is ~170 KB a frame).
- Measurement: R and B shift relative to G on the planet disc, from the same code that aligns
  stacks today (`core/postprocess/ops.channel_shifts`: phase correlation + edge refinement), averaged
  over a few frames so the seeing doesn't make it jump. Reported as the R-B vector in px and arcsec.
- Display: a large "target" with the R-B vector as an arrow and its history as a fading trail, the size
  in arcsec and as a share of the predicted atmospheric dispersion. The planet is shown in false colour
  with R and B edges overlaid, so the fringe can be seen directly.

## Guided setup (two steps, like the collimation helper)

1. **Find the axis**: ADC set to no correction (prisms cancelling; the lever position for that depends on the model). The meter records the atmosphere's own dispersion
   vector: its direction is "vertical" in this image and its size is the target to cancel.
2. **Rotate**: open the prisms a little; the residual vector now shows how far the ADC's axis is off.
   The helper splits it into an *along* part (prism separation) and an *across* part (ADC rotation)
   and says "turn the ADC body clockwise / counter-clockwise" until the across part is near zero.
3. **Separate**: then "open / close the prisms" until the along part is near zero (target: below one
   pixel, or 15 % of the atmospheric dispersion). Green when done.
- Each finished setup logs altitude, temperature, setup and the lever value you type in (optional) to
  `adc-settings.jsonl`; next time the helper suggests the lever value for the planet's current altitude
  from your own history (straight-line fit of lever vs tan z).

## Before the night (prediction only, no camera)

- For the target planet now and over the night: altitude, dispersion in arcsec and px for the active
  setup, and whether an ADC is worth it (dispersion vs the sampling). Uses the observing site.

## Where it lives

- A section in the Capture tab's inspector ("ADC") with a full-size meter that replaces the histogram
  strip while it is open, so exposure, ROI and the planet stay in view.
- Python: `core/capture/adc.py` (measure, decompose, advice, log); service `/api/adc/push`, `/api/adc/state`,
  `/api/adc/start|record|close`. SimCamera gets a hidden ADC (rotation + separation) and the atmosphere
  for the current altitude, so the whole procedure runs in the self-test.

## Tests

- Synthetic planets with known R/B shifts: measured within 0.1 px.
- Decomposition: known ADC rotation and separation errors give the right "rotate"/"separate" advice.
- Simulator: from a random hidden ADC state, following the advice reaches < 1 px residual.
- Prediction: dispersion vs published refraction tables (already tested in test_equipment.py).

## Decisions (owner said "build it" without answering; chosen 2026-12-04)

1. Any ADC model: wording is generic ("open / close the prisms", "turn the ADC body"); the lever value
   is an optional number you type, logged only when given.
2. Camera only (the Capture tab's camera or the simulated one); no ASICap window.
3. Inside the Capture tab: an "ADC" inspector section, and the meter replaces the histogram strip.

## As built (differences from the plan above)

- Frames go to the service as 8-bit Bayer mosaics (every n-th 2 x 2 cell for big ROIs); Python
  splits the cells and removes their own R/B offset (B sits 1 px right and down of R in RGGB).
- R-B is measured by least squares on the whole planet box (B ~ a R(x - d) + c, Fourier shift), not
  phase correlation: 1 % noise moved the phase-correlation peak by up to 0.5 px, and cv2.remap's
  cubic kernel biased results toward half pixels. Accuracy on synthetic Bayer planets: < 0.01 px.
- Rotation is decided from the ADC's axis error (angle between what it corrects and the baseline),
  and "rotate" also when it pushes more than 45 deg the wrong way; "open / close" only once the axis is
  right. Which way clockwise moves the axis is learned from the first "Turned ..." press.
- Practice saves (simulated camera) are shown but never written to the lever log.
