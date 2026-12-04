# AlachAstroSoft for testers

Thank you for trying AlachAstroSoft. This is a test build. It is not signed with an Apple
Developer ID, so macOS will refuse to open it until you allow it once (below).

## What you need
- A Mac with Apple Silicon (M1 or later). Intel Macs are not supported.
- macOS 26 or later.
- About 300 MB of disk space for the app, plus room for your captures.

## Install
1. Unzip `AlachAstroSoft-<version>-arm64.zip` and move `AlachAstroSoft.app` to Applications.
2. Open it once with **right-click → Open**, then **Open** in the dialog.
   - If macOS only offers "Move to Bin" or says the app "is damaged" or "can't be opened", open
     **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to
     AlachAstroSoft.
   - Or, in Terminal (this removes the download quarantine from this one app):

     ```bash
     xattr -dr com.apple.quarantine /Applications/AlachAstroSoft.app
     ```
3. After that it opens normally. Repeat step 2 for each new version you download.

## First launch
The **Getting Started** window asks for three things (reopen it from the app menu → Getting
Started…):
- **Telescope and camera**: add a scope (aperture, focal length), a camera (pixel size, sensor,
  colour pattern) and a setup that combines them (barlow, ADC). It gives the image scale, the
  expected planet size and the ADC and collimation checks. Nothing is assumed until you add it.
- **Capture folder**: where the Capture tab records (default `~/ASICAP`, one folder per planet
  and night).
- **Observing site** (optional): latitude, longitude and elevation, for planet altitudes and the
  ADC prediction.

## What works with which camera
- **ZWO cameras** are controlled directly in the Capture tab (preview, recording SER, ADC helper,
  collimation from the live image).
- **Any other camera**: record with its own software (SER or AVI), then use the Night or Stack
  tab. Stacking, measuring, derotation and processing work on any capture or stacked image.

## Permissions macOS may ask for
- **Screen Recording**: only for the Collimate tab's "live window" source (reading another
  program's preview window). Everything else works without it.
- Permissions stay granted when you install a newer test build.

## Licence
AlachAstroSoft is free software under the Mozilla Public License 2.0. The licences of the
components it bundles are inside the app: right-click it → Show Package Contents →
Contents/Resources/licenses.

## Reporting problems
Please send:
- what you did and what happened (a screenshot helps),
- the app version (app menu → About AlachAstroSoft),
- for a wrong result, the capture or image if you can share it.

Your settings live in `~/Library/Application Support/AlachAstroSoft/` (equipment, logs) and
`~/Library/Application Support/derot/config.toml` (observing site). Deleting both starts the app
as new.
