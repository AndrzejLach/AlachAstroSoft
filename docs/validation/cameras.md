# Cameras beyond ZWO — validation (Phase 9)

Design: docs/design/cameras.md. Each driver is checked at three levels: contract checks on a fake SDK
(self-test), the real SDK loading with no camera (self-test), and a real camera (testers).

## 9a — vendor-neutral layer (2026-12-05)
- ZWO and the simulator on the new `CameraDriver` / `CameraRegistry`; capture, ADC and collimation self-tests
  unchanged. Release self-test 140 checks OK. Not re-tried on the real ASI462MC after the refactor
  (`DEROT_CONTRACT_REAL=1` runs the contract on it).

## 9b — SDK fetch and bundling (2026-12-05)
- ZWO SDK fetched by `scripts/camera_sdks.py` is byte-identical to the previous script's copy.
- All five SDKs fetch, arm64 only, 83 MB. QHY and SVBONY not bundled (no licence text; none published by either vendor, checked 2026-12-05): downloaded by the app instead (9e/9f).

## 9c — ToupTek family (2026-12-05)
| Check | Result |
|---|---|
| 7 brand libraries load in the release app (Altair, Omegon, OGMA, StarShootG, Mallincam, nncam, ToupTek), SDK 60.33015.20261024 | PASS |
| Fake camera: info, ROI rules, open / controls / 20 frames in RAW8 and RAW16 / close / reopen | PASS |
| Fake camera: Bayer pattern (GBRG) and bit depth (12) read at open | PASS |
| Fake camera: 16-bit frames MSB-aligned without the zero-padding option (peak 37536 from 12-bit data) | PASS |
| Capture tab preview on the fake camera: 480 × 480, GBRG, ~50 fps | PASS |
| Release self-test | 151 checks OK |
| Real ToupTek / Altair camera | **not yet** — waiting for testers |

Found on the way: calling the SDK's enumeration first from a worker thread and later from the main thread crashed
inside `Altaircam_EnumV2` (IOHIDManager scheduling on a dead run loop). Enumerate / open / close now run on the main
thread; two self-test runs and the release run were clean.

## 9d — Player One (2026-12-05)
| Check | Result |
|---|---|
| Player One SDK 3.11.0 loads from the release bundle (libusb shared with ZWO) | PASS |
| Fake camera (Mars-C II FAKE, GRBG, 12 bit): info, ROI rules (width % 4), RAW8 + RAW16 frames, close / reopen | PASS |
| Capture tab preview on the fake camera: 480 × 480, GRBG, ~50 fps | PASS |
| Release self-test | 160 checks OK |
| Real Player One camera | **not yet** — waiting for testers |

## 9e / 9f — QHY and SVBONY, SDK downloaded when the camera is connected (2026-12-05)
| Check | Result |
|---|---|
| Download from the pinned indi-3rdparty URLs, SHA-256 match, drivers load the downloaded copies (QHY SDK 26.7.21, 1.9 s; SVBONY v1.13.4, 1.3 s) | PASS (opt-in network check) |
| Installer: good hash installs, wrong hash refused with nothing left, changed install removed before loading | PASS |
| A QHY / SVBONY vendor id on USB asks for the SDK only while it is missing; a ZWO id asks for nothing | PASS |
| Fake QHY462C (RGGB, 12 bit, bins 1-2 read from the open camera): info, ROI, 8 + 16-bit live frames, close / reopen | PASS |
| Fake SV705C (BGGR, ROI width % 8, RAW8 + RAW16): info, ROI, frames, close / reopen | PASS |
| Capture tab preview on both fakes: 480 × 480, ~50 fps | PASS |
| Release self-test (clean environment, fakes; QHY / SVBONY not bundled) | 181 checks OK |
| Real QHY / SVBONY camera (and a QHY that needs a firmware upload) | **not yet** — waiting for testers |

### To record from testers
Camera model, fps at 480 × 480 / 5 ms (ours vs the maker's program), dropped frames over 60 s, colours (Bayer),
16-bit levels, ROI move while recording, any error text.
