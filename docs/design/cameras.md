# Cameras beyond ZWO — design (proposal, 2026-12-05)

Status: **approved 2026-12-05** (owner: this order, no DSLRs, colleagues test the cameras, SDKs bundled in the app).
Nothing here is implemented yet.

Goal: the Capture tab (preview, SER recording, ADC helper, collimation "Camera" source, presets,
seeing trace, auto-ingest) works with the popular planetary cameras on the market, not only ZWO.
DSLR / mirrorless cameras are out of scope (owner, 2026-12-05); their owners keep recording movies in
the camera or with other software.

## 1. Where we are
- `CameraDevice` (native/AlachAstroMac/Sources/AlachAstroMac/Camera.swift) is already the seam:
  open / setControl / setFormat / setStart / startVideo / read / stopVideo / temperature.
- Implementations: `ZWOCamera` (SDK v1.41 via dlopen through the `CZWO` C shim) and `SimCamera`.
- ZWO-shaped parts that must become vendor-neutral:
  - `CamControl` raw values are ASI control numbers (gain = 0, exposure = 1, …, highSpeed = 14).
  - `CameraError` uses ASI error names.
  - `CameraInfo` assumes ASI fields (bayer pattern, e/ADU, bit depth, USB3).
  - ROI rules (width multiple of 8, height of 2) are ZWO's.
- Everything above the device (CameraController's one capture thread, SER writer, buffer pool,
  ROI follow, presets, ADC, collimation) is already vendor-free and stays as it is.

## 2. Vendors and what they ship for macOS arm64

| Vendor / family | macOS arm64 SDK | Source we would pin | Licence for bundling | Notes |
|---|---|---|---|---|
| **ZWO** (done) | yes | INDI indi-3rdparty `libasi/mac_arm64` | MIT-style | — |
| **ToupTek family**: ToupTek, **Altair Astro**, Omegon, OGMA, StarShootG (Orion), Mallincam, Meade (nncam) | yes, one universal mac dylib per brand | INDI `libtoupcam/mac`, `libaltaircam/mac`, `libomegonprocam`, `libogmacam`, `libstarshootg`, `libmallincam`, `libnncam` | LGPL notice in INDI (`COPYING.LGPL`); dynamic linking is fine | **One API**, only the symbol prefix differs (`Toupcam_`, `Altaircam_`, …) and each brand's SDK only opens its own cameras. One driver covers them all |
| **Player One** | yes (`libPlayerOneCamera`) | INDI `libplayerone/mac` | permissive ("develop any products without any restrictions", keep the notice) | API close to ZWO's (control types, ROI, trigger) |
| **QHY** | yes (`libqhyccd`, mac_arm64) | INDI `libqhy/mac_arm64` (+ `firmware/`) | QHY SDK licence: redistribution with the SDK allowed by INDI/others; to confirm the exact text before shipping | Older models (QHY5-II, 5L-II, some CCDs) need firmware upload via fxload; the SDK does it from a firmware folder we would bundle. Separate "single frame" vs "live" modes |
| **SVBONY** | yes (`libSVBCameraSDK`) | INDI `libsvbony` | SVBONY SDK licence (to confirm) | Popular cheap planetary cams (SV305, SV705C); API is a near-copy of ZWO's |
| **The Imaging Source** | no macOS SDK | — | — | Use as a UVC camera (below), if at all |
| **UVC / webcams**, some guide cams | AVFoundation (system) | none | system | Low bit depth, compressed; fine for a webcam-style planetary cam and testing |

## 3. Design

### 3.1 Vendor-neutral device model (Swift)
```swift
enum CamControl: String, CaseIterable, Codable {   // our names, no vendor numbers
    case gain, exposureUs, offset, gamma, wbRed, wbBlue, bandwidth, highSpeed,
         flip, coolerOn, targetTempC, fan, antiDew, usbTraffic, conversionGain
}
struct ControlRange { min, max, def: Int; auto: Bool; writable: Bool }
struct CameraInfo {
    vendor: CameraVendor; model: String; serial: String?
    sensorW, sensorH: Int; pixelUm: Double; bayer: BayerPattern?   // nil = mono
    bitDepth: Int; eADU: Double?; hasCooler, hasST4, isUSB3: Bool
    roiRule: RoiRule                    // x/y/width/height alignment per vendor
    bins: [Int]
}
enum CameraError: Error { case notFound, busy, timeout, invalidValue(String),
                          disconnected, sdk(vendor: String, code: Int, message: String) }
protocol CameraDriver {                 // one per SDK family
    static var vendor: CameraVendor { get }
    static func available() -> Bool     // SDK found and loaded
    static func list() -> [CameraInfo]
    static func make(_ info: CameraInfo) -> CameraDevice
}
```
- `CameraDevice` keeps its shape; drivers map our `CamControl` to vendor controls and only list
  controls the camera really has (the UI already hides missing ones).
- `CameraRegistry` asks every available driver for cameras and merges the list (ZWO, Player One,
  QHY, ToupTek family, SVBONY, UVC, simulator). A vendor whose SDK is missing simply has no
  cameras; the app never fails to start.
- Saved settings and presets key on `vendor + model` (today: model only), so an ASI462MC preset
  never lands on a QHY.
- SER header: `InstrumentID` = "Vendor Model", colour ID from `bayer`; capture sidecar gains
  `vendor` and `sdk_version`.

### 3.2 One C shim per SDK (like `CZWO`)
- Targets `CPlayerOne`, `CQHY`, `CToupcam`, `CSVB`: dlopen at runtime + function pointers, so builds,
  CI and testers without a given SDK still work.
- `CToupcam` takes a **prefix** at load time ("Toupcam", "Altaircam", "Omegonprocam", …) and
  resolves `<prefix>_EnumV2`, `<prefix>_Open`, `<prefix>_put_ExpoTime`, … The family is one driver
  with a table of (brand, dylib name, prefix).
- ToupTek is callback/pull based (`StartPullModeWithCallback` + `PullImageV3`); the shim turns it
  into our blocking `read(into:waitMs:)` with a small semaphore, so CameraController stays one thread.
- QHY: live mode (`SetQHYCCDStreamMode(1)`, `BeginQHYCCDLive`, `GetQHYCCDLiveFrame`), firmware folder
  passed via `OSXInitQHYCCDFirmwareArray` / env from Contents/Resources/qhy-firmware.

### 3.3 SDK sourcing (scripts)
- Generalise `scripts/fetch_zwo_sdk.sh` → `scripts/camera_sdks.py fetch [zwo|touptek|playerone|qhy|svbony|all]` (done in 9b):
  every SDK from **indi-3rdparty at one pinned commit + SHA-256 per file**, into
  `native/vendor/<vendor>/` (git-ignored). Same reasoning as ZWO: vendor sites do not offer stable
  macOS downloads.
- `build_native_app.sh` bundles whatever is present into Contents/Frameworks (ad-hoc/our identity
  re-sign, `install_name_tool -id @rpath/...`), copies each licence to Contents/Resources/licenses/,
  and `third_party_notices.py` lists them (NATIVE section built from what was bundled).
- Universal "mac" dylibs (ToupTek, Altair, Player One) are thinned to arm64 with `lipo` to save
  space.
- **Licence gate**: an SDK is bundled only after its licence text has been read and recorded in
  this file (table above → "OK to bundle: yes/no + why"). Until then the build skips it and the user
  can point the app at their own copy (`DEROT_<VENDOR>_SDK`), as ZWO already allows.

### 3.4 UI
- Camera menu in the Capture tab lists cameras grouped by vendor; vendors whose SDK is missing show
  "SDK not installed" with a help link (testers' guide).
- Controls panel built from the device's control list (already mostly the case); cooler row only
  when `hasCooler`.
- Equipment: camera presets gain vendor + model; the camera picker in Settings → Equipment can
  pre-fill pixel size / sensor / Bayer from a connected camera's `CameraInfo`.

## 4. Tests without the hardware
The owner has one ZWO camera, so each driver is verified at three levels:
1. **Contract tests (Swift, no hardware)**: one `CameraDeviceContract` test suite run against every
   device: open → list controls → set ROI (rules) → 50 frames → stop → close; ROI rejections;
   timeout and disconnect paths; SER written and read back by `derot info`. Runs on SimCamera and,
   through a **fake SDK** (a tiny C dylib per vendor exporting the same symbols, built in tests), on
   each driver's real shim code — so symbol tables, prefixes, error mapping and the pull-to-blocking
   adapter are exercised in CI.
2. **SDK smoke test with the real dylib, no camera**: load, version, enumerate → empty list, no crash
   (in the release self-test for every bundled SDK).
3. **Bench check with a real camera** (testers): `DEROT_SNAPSHOT_TAB=capture DEROT_SNAPSHOT_CAMERA=<vendor>
   DEROT_SNAPSHOT_STATS=10 DEROT_SNAPSHOT_RECORD=30` already prints fps / dropped and records SER; we add
   a "Camera report" button that zips the log, the capture sidecar and the first 50 frames for a bug
   report. Validation per vendor goes into docs/validation/cameras.md (fps vs vendor app, dropped
   frames, timestamps vs host clock).
- Testers: the owner's colleagues with ToupTek/Altair, Player One, QHY and SVBONY cameras run the bench
  check and send the camera report; docs/TESTERS.md gets a "Testing a camera" section.

## 5. Phases (proposed order)
| # | Phase | Done when |
|---|---|---|
| 9a | Vendor-neutral `CamControl` / `CameraInfo` / `CameraError`, `CameraDriver` + registry, ZWO and SimCamera moved onto it, contract suite | All capture/ADC/collimation self-tests pass unchanged on ZWO + simulator |
| 9b | Generic SDK fetch script + bundling + licence gate | ZWO fetched through the new script; notices list every bundled SDK |
| 9c | **ToupTek family** (Altair, ToupTek, Omegon, OGMA, StarShootG, Mallincam, nncam) | Contract suite green on the fake SDK; smoke test with each real dylib; one tester camera (Altair or ToupTek) records SER |
| 9d | **Player One** | Same, one tester camera |
| 9e | **QHY** (live mode + firmware) | Same, incl. a firmware-needing model if a tester has one |
| 9f | **SVBONY** | Same |
| 9g | UVC / webcams (AVFoundation) | Only if testers ask |

Effort guess: 9a 1–2 days, 9b 0.5, each SDK 1–2 days (QHY 2–3).

## 6. Decisions (owner, 2026-12-05)
1. Order: ToupTek family → Player One → QHY → SVBONY.
2. No DSLR / mirrorless support.
3. Real cameras are tested by the owner's colleagues (test builds, docs/TESTERS.md).
4. **SDKs are bundled in the app** (recommended, confirmed by the owner):
   - At the telescope there is often no network; a camera must work the first time it is plugged in.
   - Downloaded dylibs would be quarantined unsigned code loaded into an unsigned app: more Gatekeeper
     trouble for testers, and code that the build self-test never saw.
   - The build checks every SDK (pinned SHA-256, smoke test) and ships its licence in the bundle.
   - Size: every SDK has an arm64 slice (checked 2026-12-05: QHY arm64-only, the rest universal).
     Thinned to arm64 the set is about 80 MB (ToupTek and nncam ~23 MB each, QHY ~16 MB + firmware,
     the other ToupTek brands 2.5–5 MB each, Player One < 1 MB, SVBONY a few MB) on top of ~300 MB.
   - If size matters later: ToupTek's own SDK may open the OEM brands' cameras too; if a test confirms it,
     drop the duplicate brand dylibs.

## 7. 9b result (2026-12-05)
- `scripts/camera_sdks.py` holds the manifest (indi-3rdparty commit c5a9de2 for the new SDKs, ZWO's pin unchanged)
  and fetches, bundles and lists. ZWO comes out byte-identical to the old script's copy.
- Fetched sizes (arm64): ToupTek family 59 MB (7 brands), QHY 15 MB, SVBONY 5 MB, ZWO 3 MB, Player One 0.7 MB.
- ToupTek-family libraries need no libusb; ZWO, Player One, QHY and SVBONY share one libusb.
- Licence gate: ZWO (MIT-style), ToupTek family (LGPL-2.1) and Player One (permissive) are cleared. **QHY and SVBONY
  have no licence text in INDI's copy**: their terms must be obtained (vendor SDK download or by asking) before 9e/9f
  can bundle them. Until a driver exists an SDK is fetched but not bundled.
