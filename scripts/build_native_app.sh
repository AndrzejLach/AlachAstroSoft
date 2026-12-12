#!/bin/zsh
# Build dist/AlachAstroSoft.app (the only app build): the SwiftUI (Liquid Glass) app with the derot service
# embedded, so it runs on its own (no repo, no uv). Signs ad hoc, runs the Swift self-test in a
# clean environment against the embedded service, and zips it. Needs macOS 26 + Command Line Tools.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
VERSION=$(uv run python -c 'import derot; print(derot.__version__)')
APP="dist/AlachAstroSoft.app"
rm -rf dist/AlachAstroSoft-Native.app  # the old name, before the Qt app was retired

echo "== 1/4 derot service (PyInstaller)"
rm -rf build/native-service build/native-work
UV_PROJECT_ENVIRONMENT=.venv-build uv run --no-group dev --group build pyinstaller \
  packaging/derot_service.spec --noconfirm --distpath build/native-service --workpath build/native-work

echo "== 2/4 SwiftUI app"
(cd native/AlachAstroMac && swift build -c release)
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp native/AlachAstroMac/.build/release/AlachAstroMac "$APP/Contents/MacOS/AlachAstroSoft"
cp packaging/AlachAstroSoft.icns "$APP/Contents/Resources/AlachAstroSoft.icns"
ditto native/AlachAstroMac/Resources/fonts "$APP/Contents/Resources/fonts"  # Geist (SIL OFL)
ditto build/native-service/derot-service "$APP/Contents/Resources/derot-service"
# camera SDKs (Capture tab, Phases 8-9): the ones with a driver and a cleared licence, loaded at run time
# from Contents/Frameworks (fetch with scripts/camera_sdks.py fetch)
uv run --no-sync python scripts/camera_sdks.py bundle "$APP"
[[ -f "$APP/Contents/Frameworks/libASICamera2.dylib" ]] || \
  echo "warning: no ZWO SDK (run: uv run python scripts/camera_sdks.py fetch zwo): only the simulated camera"
# our licence (MPL-2.0) + every bundled component's licence (Python runtime and packages, native libs)
mkdir -p "$APP/Contents/Resources/licenses"
cp LICENSE "$APP/Contents/Resources/licenses/LICENSE-AlachAstroSoft.txt"
UV_PROJECT_ENVIRONMENT=.venv-build uv run -q --no-group dev --group build \
  python scripts/third_party_notices.py "$APP/Contents/Resources/licenses/THIRD-PARTY-NOTICES.txt"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>AlachAstroSoft</string>
  <key>CFBundleDisplayName</key><string>AlachAstroSoft</string>
  <key>CFBundleIdentifier</key><string>pl.alach.alachastrosoft</string>
  <key>CFBundleExecutable</key><string>AlachAstroSoft</string>
  <key>CFBundleIconFile</key><string>AlachAstroSoft</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>© 2026 Andrzej Lach. Mozilla Public License 2.0; third-party notices in Contents/Resources/licenses.</string>
</dict></plist>
PLIST

# A stable identity keeps macOS permissions (Screen Recording for the Collimate live window) across
# rebuilds: ad-hoc signatures are tied to each build's hash, so every rebuild loses the grant.
# Uses $DEROT_SIGN_IDENTITY, else the local self-signed "AlachAstroSoft Local" certificate when the
# login keychain has it (docs/design/collimation.md), else ad hoc.
SIGN_ID="${DEROT_SIGN_IDENTITY:-AlachAstroSoft Local}"
if ! security find-identity -p codesigning 2>/dev/null | grep -q "\"$SIGN_ID\""; then
  SIGN_ID="-"
fi
echo "== 3/4 sign (${SIGN_ID/#-/ad hoc}, inside out)"
find "$APP/Contents/Resources/derot-service" -type f \( -name "*.so" -o -name "*.dylib" \) \
  -exec codesign --force --sign "$SIGN_ID" {} + 2>/dev/null
codesign --force --sign "$SIGN_ID" "$APP/Contents/Resources/derot-service/derot-service"
[[ -d "$APP/Contents/Frameworks" ]] && codesign --force --sign "$SIGN_ID" "$APP/Contents/Frameworks/"*.dylib
codesign --force --sign "$SIGN_ID" "$APP"
codesign --verify --strict "$APP" && echo "signature ok"
codesign -dr - "$APP" 2>&1 | grep designated
echo "Built $APP ($(du -sh "$APP" | cut -f1))"

echo "== 4/4 self-test in a clean environment (empty HOME, no uv: must use the embedded service)"
CLEAN=$(mktemp -d)
SESSION="$CLEAN/session"
uv run python scripts/make_selftest_session.py "$SESSION" >/dev/null
# measure it with the embedded service binary itself (the self-test edits measured frames)
env -i HOME="$CLEAN" PATH=/usr/bin:/bin \
  "$APP/Contents/Resources/derot-service/derot-service" measure "$SESSION" | tail -2
LOG="$ROOT/out/native_selftest.log"
mkdir -p "$ROOT/out"
# fake vendor SDKs for the camera contract checks (TestSupport/, never bundled)
clang -dynamiclib -O2 -o "$CLEAN/libfaketoupcam.dylib" native/AlachAstroMac/TestSupport/fake_toupcam.c
clang -dynamiclib -O2 -o "$CLEAN/libfakeplayerone.dylib" native/AlachAstroMac/TestSupport/fake_playerone.c
clang -dynamiclib -O2 -o "$CLEAN/libfakeqhy.dylib" native/AlachAstroMac/TestSupport/fake_qhy.c
clang -dynamiclib -O2 -o "$CLEAN/libfakesvbony.dylib" native/AlachAstroMac/TestSupport/fake_svbony.c
env -i HOME="$CLEAN" PATH=/usr/bin:/bin DEROT_SELFTEST=1 DEROT_TOUPTEK_FAKE="$CLEAN/libfaketoupcam.dylib" \
  DEROT_PLAYERONE_FAKE="$CLEAN/libfakeplayerone.dylib" DEROT_QHY_FAKE="$CLEAN/libfakeqhy.dylib" \
  DEROT_SVBONY_FAKE="$CLEAN/libfakesvbony.dylib" \
  "$APP/Contents/MacOS/AlachAstroSoft" "$SESSION" | tee "$LOG"
if grep -q "^FAIL" "$LOG" || ! grep -q "^PASS" "$LOG" || ! grep -q "^SELFTEST OK" "$LOG"; then
  echo "SELFTEST FAILED (see $LOG)"; exit 1
fi
echo "SELFTEST OK ($(grep -c '^PASS' "$LOG") checks)"

# Tab-switch regression guard (docs/design/performance.md, step 6): every tab's fastest revisit must stay
# under the budget (and its first visit under a loose one); one retry, since a busy machine can slow a run.
TAB_BUDGET="${DEROT_TABBENCH_BUDGET:-250}"
TAB_FIRST_BUDGET="${DEROT_TABBENCH_FIRST_BUDGET:-2000}"
BENCH_LOG="$ROOT/out/native_tabbench.log"
echo "== tab switches (budget: revisits < ${TAB_BUDGET} ms, first visits < ${TAB_FIRST_BUDGET} ms)"
for attempt in 1 2; do
  env -i HOME="$CLEAN" PATH=/usr/bin:/bin DEROT_TABBENCH=3 DEROT_TABBENCH_BUDGET="$TAB_BUDGET" \
    DEROT_TABBENCH_FIRST_BUDGET="$TAB_FIRST_BUDGET" \
    "$APP/Contents/MacOS/AlachAstroSoft" "$SESSION" > "$BENCH_LOG" 2>&1 || true
  grep -E "^TABBENCH [A-Z][a-z]+:|^TABBENCH (OK|SLOW)" "$BENCH_LOG"
  grep -q "^TABBENCH OK" "$BENCH_LOG" && break
  if [[ $attempt == 2 ]]; then echo "TAB SWITCHES TOO SLOW (see $BENCH_LOG)"; exit 1; fi
  echo "-- over budget, once more"
done

find dist -maxdepth 1 -name 'AlachAstroSoft-Native-*.zip' -delete  # the old name (zsh: no glob error)
ditto -c -k --keepParent "$APP" "dist/AlachAstroSoft-${VERSION}-arm64.zip"
ls -la "dist/AlachAstroSoft-${VERSION}-arm64.zip"
