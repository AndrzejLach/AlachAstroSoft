#!/bin/zsh
# Build dist/AlachAstroSoft.app (Apple Silicon), sign it ad hoc and run its self-test in a clean environment.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf build dist
UV_PROJECT_ENVIRONMENT=.venv-build uv run --no-group dev --group build pyinstaller packaging/derot.spec --noconfirm --distpath dist --workpath build
codesign --force --deep --sign - dist/AlachAstroSoft.app
echo "Built dist/AlachAstroSoft.app ($(du -sh dist/AlachAstroSoft.app | cut -f1))"
# clean environment: empty HOME (no settings, no kernels, no uv), minimal PATH
CLEAN=$(mktemp -d)
env -i HOME="$CLEAN" PATH=/usr/bin:/bin QT_QPA_PLATFORM=offscreen \
  dist/AlachAstroSoft.app/Contents/MacOS/AlachAstroSoft --selftest "$PWD/out/compare/app_selftest.png"
# a zip for moving the app to another Mac (keeps the signature and bundle layout)
ditto -c -k --keepParent dist/AlachAstroSoft.app "dist/AlachAstroSoft-$(uv run python -c 'import derot; print(derot.__version__)')-arm64.zip"
ls -la dist/*.zip
