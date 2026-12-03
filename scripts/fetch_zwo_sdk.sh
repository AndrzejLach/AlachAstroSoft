#!/bin/zsh
# Fetch ZWO's ASI camera SDK (macOS arm64) into native/vendor/zwo/ (git-ignored).
# ZWO publishes no macOS download on its SDK page; INDI ships ZWO's own binaries, so they are
# taken from indilib/indi-3rdparty at a pinned commit and checked against pinned SHA-256 values.
# libusb (LGPL-2.1, needed by the SDK) is copied from Homebrew (`brew install libusb`).
#   ./scripts/fetch_zwo_sdk.sh
set -euo pipefail
REPO="${0:A:h:h}"
DEST="$REPO/native/vendor/zwo"
COMMIT=f5e7166564d1afea311faf622d368afbe14bd841   # "ZWO Camera SDK v1.41" + refreshed signatures
BASE="https://raw.githubusercontent.com/indilib/indi-3rdparty/$COMMIT/libasi"
typeset -A SHA=(
  mac_arm64/libASICamera2.bin 7b0c3ef65f90460f6b7fcd98dcf071f4d540bf843b6529d214d05520d82da06e
  ASICamera2.h               733e747f18e1f272bc01598b572454da8b5a88cbe18df857023ffb28db0e5af9
  license.txt                98ad1c18048bfdabc8463740ac36a8d8cd710bdc3102ac6c22978ec50056e5a2
)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
for f in ${(k)SHA}; do
  out="$TMP/${f:t}"
  curl -fsSL -o "$out" "$BASE/$f"
  got=$(shasum -a 256 "$out" | cut -d' ' -f1)
  [[ "$got" == "${SHA[$f]}" ]] || { echo "checksum mismatch for $f: $got" >&2; exit 1; }
done
LIBUSB=$(brew --prefix libusb 2>/dev/null)/lib/libusb-1.0.0.dylib
[[ -f "$LIBUSB" ]] || { echo "libusb not found: brew install libusb" >&2; exit 1; }
mkdir -p "$DEST"
cp "$TMP/libASICamera2.bin" "$DEST/libASICamera2.dylib"
cp "$TMP/ASICamera2.h" "$DEST/"
cp "$TMP/license.txt" "$DEST/LICENSE-ZWO.txt"
cp -f "$LIBUSB" "$DEST/libusb-1.0.0.dylib"
cp -f "$(brew --prefix libusb)/COPYING" "$DEST/LICENSE-libusb.txt"
chmod u+w "$DEST"/*
install_name_tool -id @rpath/libusb-1.0.0.dylib "$DEST/libusb-1.0.0.dylib" 2>/dev/null
install_name_tool -add_rpath @loader_path "$DEST/libASICamera2.dylib" 2>/dev/null || true
codesign --force --sign - "$DEST"/*.dylib 2>/dev/null
echo "ZWO SDK v1.41 -> $DEST"
ls -l "$DEST"
