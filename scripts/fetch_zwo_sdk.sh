#!/bin/zsh
# Kept for old notes: the ZWO SDK is now one of the camera SDKs in scripts/camera_sdks.py.
#   ./scripts/fetch_zwo_sdk.sh   ==   uv run python scripts/camera_sdks.py fetch zwo
set -euo pipefail
cd "${0:A:h:h}"
exec uv run python scripts/camera_sdks.py fetch zwo
