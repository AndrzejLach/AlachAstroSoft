# Equipment - validation (2026-12-03)

Unit tests (`tests/test_equipment.py`) check every derived number by hand: the owner's setup gives
EFL 3654 mm, f/18.0, 0.1637"/px, Rayleigh 0.68", Dawes 0.57", Nyquist f/10.5, field 5.3' x 3.0';
Edlen refractivity at 589 nm matches the standard-air value (2.7717e-4) to 0.1 %; dispersion
between the B and R band centres is ~0.8" at 45 degrees altitude.

Real nights (owner's setup, analysed into out/eqcheck):

| Night | measured "/px | barlow implied | ADC residual (share of the atmosphere's R-B spread) |
|---|---|---|---|
| Saturn 2026-11-08 | 0.1598 | 1.54x | 0.02" of 0.92" (2 %) |
| Jupiter 2026-03-08 | 0.1698 | 1.45x | 0.05" of 0.43" (11 %) |

Both are within the 12 % scale tolerance of the nominal 1.5x barlow (the factor varies with the
barlow-to-sensor distance between nights), and the ADC removed nearly all of the dispersion.

App: self-test checks the active setup's optics, planet sizes, that a bad camera is refused and
that nothing is written (87 checks pass on the release build). Screenshot of Settings ->
Equipment: out/compare/equipment-settings.png.

## Camera catalog and collimation per telescope type (2026-12-05)

- `tests/test_camera_catalog.py`: all 56 entries valid and unique, brand order, search, a catalog
  camera saved and read back with brand/model, `derot equipment cameras`.
- `tests/test_collimate_profiles.py`: every scope type has a profile; for every supported type and
  element a simulated rig converges within 20 rounds and no advised turn exceeds the element's cap
  (SCT secondary 1/8 turn).
- `tests/test_collimate.py`: the service refuses to open without a setup ("Set up your telescope") and
  for a refractor (409, "not supported"); an SCT opens on its secondary with a 1/16-turn probe.
- App self-test: catalog loaded (56 cameras), a catalog camera added, a camera taken from the
  connected (simulated) camera's SDK values, a differing saved camera flagged; Collimate follows the
  setup (Classical Cassegrain primary seen from behind; SCT secondary seen from the front, 1/16
  probe; refractor refused), the scope type restored afterwards.
- Not yet tried: the catalog against real cameras of each brand; collimating a real SCT/Newtonian.
