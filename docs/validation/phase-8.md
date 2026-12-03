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

### Still open

- Collimate from the real camera on a real star (needs a clear night).
- 8b: SER recording (60 s at 480 x 480 / 5 ms with 0 dropped frames, timestamps, sidecar), ROI follow.
