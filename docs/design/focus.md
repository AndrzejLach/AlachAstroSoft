# Focus helper (Phase 10b)

A live sharpness meter in the Capture tab (toolbar "Focus helper"). It runs entirely in Swift on the
preview frames: nothing crosses the HTTP link.

## Metric (CameraController.swift)
- **Planet**: `bandDetail`: 3×3 box smoothing, then a Laplacian with spacing 2, RMS over the target
  box, divided by the mean brightness. A per-pixel Laplacian was dominated by noise (only 7 % change
  through focus on the simulator); the band-pass gives a clear peak.
- **Star** (target radius < 20 px): half-flux diameter (`halfFluxDiameter`, FocusHelper.swift) around
  the centroid, background subtracted. Lower is better.
- **Lucky value** (`FocusMeter`): seeing makes single frames jump, so the meter shows the 90th
  percentile of the last 2.5 s (planet) or the 10th percentile of HFD (star). It also keeps the best
  value so far, a trend arrow and a 90 s history (4 points per second).

## Panel (FocusPanel)
Big number, trend, quality bar (current vs best), Reset best, history chart with the best marked,
optional beep (pitch 300–1200 Hz from quality, AVAudioSourceNode).

## Focus run
Record the meter at each focuser step (position + step size, Return records). With ≥ 3 points a
parabola is fitted by least squares over the peak ± 2 points. The advice reads, for example,
"Best focus near step 3.7. From here (step 6): go back 2.3 steps." With no turning point yet it says
which way to keep going. Undo removes the last step.

## Simulator
SimCamera has a simulated focuser (`simulateFocuser(best:)`, `moveFocus`): blur =
sqrt(seeing² + (1.6 px per step × distance from best)²). The self-test hides best focus at 3.4,
records steps 0–6 (2.8 s each) and expects the meter to peak at 2–4, the fit within one step, and
advice to go back.

## Not done
- Real camera and the real beep are untested (simulator only).
- No edge-width (FWHM of the limb) second opinion and no detection of a stalled focuser.
