# Phase 8 — Capture (replace ASICap): validation

Design: docs/design/capture.md.

## 8a — camera, preview, controls, Collimate from the camera (2026-12-03)

### Real camera: ZWO ASI462MC on USB 3 (5 Gb/s), M4 Pro, SDK 1.41 arm64

Indoors (no sky), ASICap closed, the dev app's snapshot mode printing once a second
(`DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_CAMERA=zwo DEROT_SNAPSHOT_STATS=10`):

| Setting | Our fps | Dropped | Timeouts / restarts | ASICap |
|---|---|---|---|---|
| 480 x 480, RAW8, 5 ms, gain 275, USB 100 | **142.8** (10 s, 1428 frames) | 0 | 0 / 0 | ~135 fps (10 000 frames in ~74 s, from its logs) |
| 1936 x 1096 (full), RAW8, 5 ms, gain 275 | 63.8 (6 s) | 0 | 0 / 0 | not compared |

- 8a acceptance "previews at ≥ ASICap's fps for the same ROI and exposure": met (142.8 vs ~135).
- Sensor temperature read (32 °C indoors), histogram per Bayer colour, the preview's colours are right
  (RGGB). Screenshots stay in out/capture/ (they show the owner's room).
- Fixed after the first real run: the planet circle was drawn around a lit room (now only for a
  compact disc under 0.42 of the frame with a peak ≥ 24/255); a duplicated "ms" label.

### Self-test (SimCamera; part of the release build's clean-environment self-test)

- capture: cameras listed (real ASI462MC + two simulated), 480 x 480 preview, 48-49 fps (the 20 ms
  exposure limit), RGGB histogram peak ~62 %, planet found at the centre (r 144 px of 150), 20 -> 10 ms
  halves the peak, ROI 320 restarts video, RAW16, "Centre on the planet" 336 -> 240 px, camera released.
- collimate camera: simulated defocused star, offset 0.060 / -0.030 (truth 0.060 / -0.030), camera
  released when Collimate stops.
- Service: `test_service_push_camera_frames` (raw camera frames measured as data, no window crop).
- Release build: 100 / 100 checks with the SDK bundled in Contents/Frameworks.

## 8c — presets, seeing trace, expected disc, highest planet, auto-ingest (2026-12-03)

Self-test on SimCamera (in the release build's clean-environment run):

- Presets: choosing Jupiter applies its defaults (8 ms, seconds limit); a remembered Jupiter gain (333)
  comes back after switching to Saturn and back; Reset returns to the defaults; recording stores the
  settings used as that target's preset.
- Expected disc: Saturn 114 px across for "C8 CC + ASI462MC" now (18.6″ at 0.164″/px), drawn as the
  orange dashed circle; rings ≈ 2.25 x the globe shown in the inspector.
- Seeing trace: 60 points in ~6 s from the simulator's wandering blur, spread 8 % (Laplacian RMS /
  disc brightness inside 0.9 of the detected radius), current value as % of the last minute's 95th percentile.
- Highest planet: without an observing site it says to set one (the owner's machine has none configured
  yet); `/api/equipment/planets` altitude matches Skyfield's alt/az within 0.1° (`test_planets_disc_and_altitude`).
- Auto-ingest: the finished recording is ingested and graded ("Analysed 1 of 1 captures").

Not yet tried on the sky: the seeing trace and expected disc on a real planet.

## ADC setup helper (2026-12-04)

Design: docs/design/adc.md. Code: core/capture/adc.py, service/adc_api.py, AdcView.swift.

- Measurement (tests/test_adc.py): synthetic banded planets on an RGGB / BGGR mosaic with known R-B
  shifts up to 3.9 px, 1 % noise: within 0.1 px (in practice < 0.01 px); every other cell: within 0.3 px.
- Advice: 40 simulated ADCs (random atmosphere 2-6 px, body angle, mirror parity) followed only by the
  advice end below 1 px.
- App self-test on the simulated camera (hidden ADC, seed fixed): atmosphere measured 3.58 px (truth
  3.59); set up in 10-12 steps to a hidden residual of 0.45-0.55 px; rotation direction learned; camera
  released on close.
- Prediction: dispersion = core/equipment.dispersion_arcsec at the planet's altitude from the site
  (already checked against refraction tables).
- Not yet on the sky: a real ADC on a real planet; the residual floor set by seeing (the meter shows
  the readings' scatter as "±").

## 8b — SER recording, timestamps, sidecar, ROI follow (2026-12-03)

### Real camera: 60 s at 480 x 480, RAW8, 5 ms, gain 275, USB 100 (indoors)

| | Result | Acceptance |
|---|---|---|
| Frames | 8569 in 60.00 s = **142.8 fps**, 32.9 MB/s to the internal SSD | |
| Dropped | **0** (recorder pool) and 0 (camera) | 0 dropped: met |
| Timestamps | per frame, rising; step median 7.002 ms, 1-99 % 6.861-7.143 ms, max 8.85 ms, no gap > 2x | within 10 ms of the host clock: met (they are the host clock at arrival minus half the exposure) |
| File | `2026-12-03-2234_5-Saturn.ser` in `<root>/Saturn/2026-12-03Z/`, header RGGB 480 x 480 8-bit, instrument / telescope from the equipment setup | ASICap layout: met |
| Sidecar | `.ser.capture.json`: camera, SDK, every control, ROI on the sensor, start/end UTC, fps, dropped, temperature 31.5 -> 32.0 °C, setup, scale | |
| `derot info` | 8569 frames, bayer_rggb, source `ser_frame_timestamps` | loads: met |
| `derot ingest` | reads all 8569 frames (~2800 frames/s); all rejected "planet missing" (a room, as expected) | loads: met |

The file shows the owner's room: it stays in out/ (git-ignored).

### Self-test (SimCamera)

- 300 frames, 0 dropped; ASICap-style name; SER size = 178 + frames + 8 x frames; header fields; timestamps
  rising, last one 0.2 s before "now", header UTC = first frame; sidecar; the Stack tab lists the capture and
  ingest reads 300 frames with "SER per-frame timestamps".
- A camera that never sends a frame (held by another program) now stops with a clear message after 3 video
  restarts, instead of retrying silently (seen when the release app still held the camera).

### Choices

- File name = UT **start** like ASICap (`HHMM_T`, T = tenths of a minute), not mid-capture as first written in the
  design: everything downstream already reads ASICap's names; stacks are still named after the weighted mid-time.
- Frame time = arrival on the host minus half the exposure (the SDK gives no exposure-start time on the 462).

### Still open

- Collimate from the real camera on a real star; a real planet recording (clear night).
- PIPP / AS!3 opening our SER (Windows tools; the format is the standard v3 our reader and others use).
- ROI follow on a real drifting planet (tested on the simulator in 8a's "centre" check; follow is the same move).
