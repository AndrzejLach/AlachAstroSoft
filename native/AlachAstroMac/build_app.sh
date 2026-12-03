#!/bin/zsh
# Build the SwiftUI prototype into a runnable .app (Command Line Tools are enough; no Xcode).
#   ./build_app.sh            -> .build/AlachAstroMac.app (dev: spawns `uv run derot serve` in this repo)
#   open .build/AlachAstroMac.app --args /path/to/session
set -euo pipefail
cd "${0:A:h}"
REPO="${0:A:h:h:h}"
swift build -c release
APP=.build/AlachAstroMac.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/AlachAstroMac "$APP/Contents/MacOS/"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>AlachAstroSoft</string>
  <key>CFBundleDisplayName</key><string>AlachAstroSoft</string>
  <key>CFBundleIdentifier</key><string>pl.alach.alachastrosoft.dev</string>
  <key>CFBundleExecutable</key><string>AlachAstroMac</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>DerotRepo</key><string>${REPO}</string>
</dict></plist>
PLIST
SIGN_ID="${DEROT_SIGN_IDENTITY:-AlachAstroSoft Local}"   # stable identity keeps permissions across rebuilds
security find-identity -p codesigning 2>/dev/null | grep -q "\"$SIGN_ID\"" || SIGN_ID="-"
codesign --force --sign "$SIGN_ID" "$APP" >/dev/null 2>&1 || true
echo "$APP"
