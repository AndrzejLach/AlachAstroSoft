#!/bin/zsh
# Build the dev app (build_app.sh) and run its self-test on a fresh synthetic session, with the fake
# camera SDKs from TestSupport/ (vendor SDKs are not needed). CI runs this; it also works locally:
# the app and service get an empty HOME, so your equipment and logs are not touched.
# Needs a logged-in macOS 26 desktop and the JPL kernels (uv run derot kernels download).
set -euo pipefail
cd "${0:A:h:h}"

KERNELS="${DEROT_KERNELS:-$HOME/Library/Application Support/derot/kernels}"
[[ -f "$KERNELS/de440s.bsp" ]] || { echo "no kernels in $KERNELS: run uv run derot kernels download"; exit 1; }

native/AlachAstroMac/build_app.sh
APP=native/AlachAstroMac/.build/AlachAstroMac.app

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/home" out
SESSION="$WORK/session"
for f in toupcam playerone qhy svbony; do
  clang -dynamiclib -O2 -o "$WORK/libfake$f.dylib" "native/AlachAstroMac/TestSupport/fake_$f.c"
done

# the app starts `uv run derot serve`: keep uv's cache and Pythons while HOME is empty
CLEAN=(env -i HOME="$WORK/home" PATH="${$(command -v uv):h}:/usr/bin:/bin" TMPDIR="${TMPDIR:-/tmp}"
  DEROT_KERNELS="$KERNELS" UV_CACHE_DIR="$(uv cache dir)" UV_PYTHON_INSTALL_DIR="$(uv python dir)")

$CLEAN uv run python scripts/make_selftest_session.py "$SESSION" >/dev/null
$CLEAN uv run derot measure "$SESSION" | tail -2  # the self-test edits measured frames

LOG=out/dev_selftest.log
$CLEAN DEROT_SELFTEST=1 DEROT_TOUPTEK_FAKE="$WORK/libfaketoupcam.dylib" \
  DEROT_PLAYERONE_FAKE="$WORK/libfakeplayerone.dylib" DEROT_QHY_FAKE="$WORK/libfakeqhy.dylib" \
  DEROT_SVBONY_FAKE="$WORK/libfakesvbony.dylib" \
  "$APP/Contents/MacOS/AlachAstroMac" "$SESSION" | tee "$LOG"
if grep -q "^FAIL" "$LOG" || ! grep -q "^SELFTEST OK" "$LOG"; then
  echo "SELFTEST FAILED (see $LOG)"; exit 1
fi
echo "SELFTEST OK ($(grep -c '^PASS' "$LOG") checks)"
