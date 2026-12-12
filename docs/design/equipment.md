# Equipment: scope, camera, barlow, ADC

Approved by the owner on 2026-12-03. One place to say what the nights are taken with, so the tools
can check the data against it.

## Model (`core/capture/equipment.py`)

- **Scope**: name, type, aperture mm, focal length mm, central obstruction (optional, ratio).
- **Camera**: name, pixel um, sensor px, colour (Bayer pattern) or mono, bit depth; brand + model when
  it came from the catalog (empty = custom camera).
- **Setup**: scope + camera + barlow (nominal factor, 0 = none) + ADC yes/no. Several setups, one
  active. A night folder can pin a setup, or change its barlow / ADC, in `derot.toml [equipment]`.
- Stored in `<Application Support>/AlachAstroSoft/equipment.toml`. Until it is saved, the owner's
  setup from the testdata notes is used (GSO 8" CC f/12, ASI462MC, barlow 1.5x, ADC).

## Derived (`Optics`)

Effective focal length (focal x barlow), f-ratio, image scale 206.265 x pixel / EFL "/px, sampling
(planetary rule f-ratio 3.5-7 x pixel um; Nyquist f-ratio 2 x pixel / 550 nm), Rayleigh and Dawes
limits, field of view, each planet's size in px now.

## Where it is used

| Use | What |
|---|---|
| Session analysis | measured image scale vs the setup's; warns past 12 % (wrong setup or barlow). A scale that fits teaches the setup its real barlow factor (`equipment-measured.jsonl`, median shown in Settings). |
| ADC / dispersion | measured R-B spread vs the atmosphere's (Edlen 1966 refractivity, site pressure from elevation, tan z): with an ADC a spread above half of the atmosphere's is a warning; without one, the expected spread is a note. |
| Collimate | the scope's obstruction vs the measured shadow (> 8 points apart: defocus more, or check the setting). |
| Ingest | cropped SER header: instrument = camera, telescope = scope + barlow + ADC. |
| Recommender | a rules profile named like the setup applies to its sessions. |

Not used: the camera's colour as a Bayer fallback for captures without a log. A mono capture would
be debayered into false colour; captures keep taking the pattern from the log, SER header or
`derot.toml [ingest] bayer`.

## Surfaces

Settings (Cmd-,) -> Setups / Scopes / Cameras; setup menu next to the tab picker in every tab;
`derot equipment list|show|use|set`; `/api/equipment` (GET, POST, /active, /planets).

## Camera catalog (2026-12-05)

`core/capture/camera_catalog.json` (+ `camera_catalog.py`): the planetary cameras of the supported brands
(ZWO, Player One, QHY, SVBONY, Altair; 56 models), with sensor, pixel size, sensor px, colour and bit
depth from the makers' spec pages (checked 2026-12-05). Nominal values: a connected camera's SDK
values win. Settings -> Cameras -> "+" offers three ways:

- **From the catalog**: brand chips, search, double-click or Add; fills every field (still editable).
- **Connected camera (exact values)**: from the camera the Capture tab sees now (simulator excluded).
- **Custom camera**: empty form, as before.

A saved camera whose connected twin (same model, spaces/case/brand prefix ignored) reports another
pixel size or sensor size shows a note and "Use the connected camera's values".
CLI: `derot equipment cameras [brand] [--find X]`; service: `GET /api/equipment/catalog?brand=&q=`.
