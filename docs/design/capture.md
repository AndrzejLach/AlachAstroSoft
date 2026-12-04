# Capture: replace ASICap (Phase 8) - design (approved 2026-12-03)

Goal: AlachAstroSoft drives the ZWO camera itself (live preview, controls, recording), so ASICap
is no longer needed and capture flows straight into ingest -> stacking -> derotation. Also gives
Collimate real camera frames (7c).

## Facts this design rests on (checked 2026-12-03)

| Fact | Source |
|---|---|
| ZWO ASI Camera SDK v1.41 (2026-01-12) has a native `mac_arm64` build of `libASICamera2` | ZWO's binaries as shipped in INDI (github.com/indilib/indi-3rdparty, `libasi/mac_arm64`, commit "ZWO Camera SDK v1.41"); ZWO's own product-SDK page lists only the Windows V1.41 package, so the macOS tarball is fetched from ZWO's download site or, failing that, INDI's copy |
| Licence: "Copyright (c) 2015, ZWO Company", MIT-style permission to use, copy, modify, distribute, sublicense; keep the notice | `libasi/license.txt` in the same repository |
| ASICap here is x86_64 only (runs under Rosetta) with an older SDK that loads `libusb-1.0.0.dylib` beside it | `lipo -info` / `otool -L` on ASIStudio's ASICap |
| Camera: ASI462MC (USB 0x03c3:0x462b) on a 5 Gb/s port; Mac: M4 Pro, 24 GB, 95 GB free | `system_profiler` |
| Owner's typical capture: 480 x 480 ROI, RAW8, 5 ms, gain 275, 10 000 frames in ~74 s (~135 fps), RGGB, AVI | ASICap logs in ~/ASICAP |

## Architecture

```
 Swift app (all real-time work)                          Python service
 ┌───────────────────────────────────────────────┐       ┌──────────────────────────┐
 │ ZWOCamera (C module over libASICamera2)       │       │ /api/capture/done {path} │
 │   CameraController (one thread, video mode)   │       │   -> ingest / grade /    │
 │     ASIGetVideoData -> buffer pool (ring)     │       │      stack job (opt.)    │
 │       ├─ Recorder: SER v3 + UTC per frame ───────────>│ ingest reads the sidecar │
 │       ├─ Preview: Metal (debayer, stretch)    │       │ like an ASICap log       │
 │       └─ Analysis tap (~10 Hz): histogram,    │       └──────────────────────────┘
 │          planet centroid + size, sharpness,   │
 │          Collimate frames (/collimate/push)   │
 │ SimCamera (same protocol, synthetic planet)   │  <- self-test and CI without hardware
 └───────────────────────────────────────────────┘
```

- Frames never cross the local HTTP link: 480 x 480 x 135 fps is ~31 MB/s, a full 1936 x 1096 frame
  at 8 bit ~280 MB/s. Only finished recordings and ~10 Hz analysis samples reach Python.
- `CameraController` owns the camera on one dedicated thread; a fixed pool of frame buffers is
  shared by recorder, preview and analysis (no per-frame allocation). The recorder writes on its own
  queue straight from pooled buffers; when it falls behind, frames are counted as dropped, never
  queued without bound.
- `Camera` protocol with two implementations: `ZWOCamera` (SDK) and `SimCamera` (synthetic planet
  with seeing, from the existing synth code ported to Swift or served by Python) so the whole tab is
  testable without the camera.
- SDK files live in `native/vendor/zwo/` (header, arm64 dylib, licence), fetched by
  `scripts/fetch_zwo_sdk.sh` with a pinned SHA-256 (not committed); the build script copies the dylib
  into `Contents/Frameworks` and signs it with our identity. If the arm64 dylib needs libusb, an arm64
  libusb is bundled the same way.

## What it records

- **SER** (v3, little-endian, per-frame UTC timestamps), RAW8 or RAW16, Bayer pattern in the header,
  observer / instrument / telescope from the active equipment setup. AVI is not written (SER carries
  timestamps and >8-bit; ingest already reads both).
- **Names and folders** like today, so pairing, ingest and the night tools keep working:
  `<capture root>/<Planet>/<YYYY-MM-DD>Z/<YYYY-MM-DD-HHMM_T>-<Planet>.ser` (UT **start**, tenths of a minute, as
  ASICap names them; changed from mid-capture in 8b), default root `~/ASICAP` (configurable).
- **Sidecar** `<capture>.ser.capture.json`: camera, every control value, ROI, start/end UTC, frames,
  dropped frames, fps, sensor temperature, equipment setup, software version. Ingest reads it the way
  it reads ASICap's `.txt` log today.

## Capture tab (new, first in the workflow)

- Stage: live preview at screen rate (Metal; debayered or raw mono; display stretch only, never
  baked into the data), zoom, crosshair, planet disc overlay (expected size from the equipment setup +
  ephemeris, measured size from the frame).
- Readouts: fps, dropped frames, disk write rate and free space, sensor temperature, histogram with the
  peak level and the 50-70 % target band, live sharpness trace (seeing indicator).
- Controls (inspector): camera, exposure, gain, offset, USB bandwidth, high-speed mode, RAW8/RAW16,
  ROI size (presets 320/480/640/full, "fit planet" from the expected disc), bin, flip; record with a
  frame or time limit; target planet (auto from the time and which planet is up).
- **ROI follow**: during preview and recording the ROI is moved (ASISetStartPos) to keep the planet
  centred as it drifts, like ASICap's manual StartX/Y but automatic.
- **Presets per target** (Jupiter, Saturn, Mars, ...): exposure, gain, ROI, bit depth, limit; the
  Night tab can start ingest/stack when a recording ends (off by default).
- Night vision applies; the camera is opened only while the tab or Collimate needs it, and released
  on quit. If ASICap holds the camera, opening fails with "close ASICap first".

## Phases and acceptance

| # | Scope | Done when |
|---|---|---|
| 8a | SDK fetch + C module, camera list, open, controls, video-mode loop, preview, histogram; Collimate source "Camera" (7c); SimCamera | The ASI462MC previews at >= ASICap's fps for the same ROI/exposure; Collimate measures from camera frames; self-test passes on SimCamera |
| 8b | SER recorder with timestamps, sidecar, naming, limits, dropped-frame counter, ROI follow | 60 s at 480 x 480 RAW8 / 5 ms with 0 dropped frames; SER loads in `derot ingest/stack` and PIPP/AS!3; timestamps within 10 ms of the host clock; same scene, same settings -> same histogram as ASICap |
| 8c | Capture tab polish: presets, sharpness trace, expected disc, planet auto-pick, auto-ingest | One night captured, stacked and derotated without ASICap |

Not in scope: cooled-camera control (the 462 has no cooler; the API is kept open), filter wheels,
focusers (EAF), guiding, deep-sky long exposures.

## Risks

- USB / disk throughput at full frame: measured in 8a/8b against ASICap on this Mac; the recorder
  reports dropped frames rather than hiding them.
- SDK quirks (macOS USB timeouts, first-frame latency): the controller restarts video mode on
  timeouts and reports it.
- The SDK is closed source; if ZWO changes the licence or drops macOS arm64, the INDI copy pinned by
  hash keeps the build reproducible.

## Decisions (owner approved the design as written, 2026-12-03)

1. Capture root stays `~/ASICAP` with the same layout (configurable).
2. SER only, no AVI.
3. Default RAW8, RAW16 selectable.

## 8a as built (2026-12-03)

- SDK: `scripts/fetch_zwo_sdk.sh` takes `libASICamera2` v1.41 (arm64), `ASICamera2.h` and the licence
  from INDI at commit f5e7166 (SHA-256 pinned) and libusb 1.0 from Homebrew (LGPL-2.1, own licence
  file), into git-ignored `native/vendor/zwo/`; `libASICamera2` gets an `@loader_path` rpath so it
  finds libusb beside it. The release build copies both into `Contents/Frameworks` and signs them.
- Binding: a small C target (`Sources/CZWO`) declares the two structs and loads the library with
  `dlopen`, so the app builds and runs without the SDK (only the simulated cameras are offered).
  Lookup: `Contents/Frameworks`, `$DEROT_ZWO_SDK`, the repo's `native/vendor/zwo` (dev builds).
- `CameraController` (Camera.swift, CameraController.swift): one capture thread in video mode makes
  every SDK call (controls too: the UI only posts new settings); ROI size / bit depth / bin changes
  stop and restart video, ROI moves and controls apply live. Three read timeouts in a row restart
  video mode (counted in the UI). The preview queue gets a copy of a frame only when idle (<= 30 Hz)
  and makes the 2 x 2-cell debayered preview, the raw histogram per Bayer colour (256 bins, RAW16 by
  its top byte), peak (99.9th percentile), clipping and a threshold centroid of the planet.
  Preview is a CGImage per frame rather than Metal: ~1-3 ms at 480 x 480, enough for 8a; Metal only
  if full-frame preview needs it.
- `SimCamera`: banded, limb-darkened planet (r 150 px) or defocused star (shadow 6 % right, 3 % up)
  on a 1936 x 1096 RGGB sensor, seeing jitter + wandering blur, drift, noise, exposure / gain scaling
  (gain in 0.1 dB), USB-limited frame rate (~135 fps at 480 x 480 RAW8).
- Capture tab (first tab, ⌘1): camera list, preview with crosshair and target circle, fps / ROI /
  bit depth / temperature / dropped frames, histogram with the 50-70 % band, controls (exposure,
  gain, offset, ROI presets, RAW8/16, bin, flip, USB limit, high speed, white balance, display
  stretch), "Centre on the planet" (one ROI move). Settings persist between launches; defaults are the
  owner's ASICap capture (480 x 480, RAW8, 20 ms, gain 300, offset 1, USB 100, WB 52/95).
- Collimate source "Camera": the same controller with a frame tap (<= 5 Hz, one push in flight),
  Bayer cells averaged to 8-bit grey, pushed with `camera: true` so the service measures raw levels
  (no window crop, no display handling). The camera is released when both Capture and Collimate stop
  and on quit.

## 8b as built (2026-12-03)

- `SerRecorder` (SerRecorder.swift): placeholder header, frames appended on its own queue from a pool of ~256 MB
  (8-256 frames) filled by the capture thread; pool full = dropped frame (counted). Finish: wait for the queue,
  append the int64 tick trailer, rewrite the header (frame count, local + UTC start), write the sidecar.
  Limits by frames or seconds; frame size / bit depth changes end the recording (one size per SER).
- Capture tab: Record / Stop recording, target, limit, folder, follow; recording HUD (frames, seconds, MB/s,
  dropped, progress); "Recorded" list (click = show in Finder).
- ROI follow: when the planet is more than ~6 % of the frame off centre, the ROI start moves (at most every
  0.7 s), sign reversed for flipped axes.

## 8c as built (2026-12-03)

- Presets per target (UserDefaults): built-in starting points (Saturn = the owner's log: 20 ms, gain 300,
  480 x 480, 5000 frames); recording saves the settings used as that target's preset; choosing a target
  applies its preset; Reset returns to the built-in one.
- Expected disc: `/api/equipment/planets` (now also altitude when a site is set, and an optional `time`)
  gives the equatorial diameter in px for the active setup; the stage draws it on the detected planet.
- Seeing trace: Laplacian RMS / mean brightness over the detected disc on each preview frame (2 x 2 cell
  luminance for colour), 10 per second, last 2 minutes, with the last minute's 95th percentile as "best".
- "Highest": the planet with the greatest altitude above 10° (needs the observing site).
- "Ingest + grade each recording" (off by default) runs the Stack tab's Analyse job on the new file.
