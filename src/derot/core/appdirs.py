"""Where the app keeps per-user files (rules overrides, settings, the decisions log)."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

APP_NAME = "AlachAstroSoft"


def support_dir() -> Path:
    """~/Library/Application Support/AlachAstroSoft (or $DEROT_SUPPORT_DIR)."""
    env = os.environ.get("DEROT_SUPPORT_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Library" / "Application Support" / APP_NAME


def user_settings() -> dict[str, Any]:
    """settings.toml in the support folder, e.g. a default observing site:
    [site]
    lat = 54.56
    lon = 18.54"""
    f = support_dir() / "settings.toml"
    if not f.exists():
        return {}
    try:
        return tomllib.loads(f.read_text())
    except (tomllib.TOMLDecodeError, OSError):
        return {}
