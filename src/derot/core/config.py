"""User settings: ``~/Library/Application Support/derot/config.toml`` (or ``$DEROT_CONFIG``).

Example::

    [site]
    lat = 54.56
    lon = 18.54
    elevation_m = 20
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from derot.core.ephem.geometry import Site


def config_path() -> Path:
    env = os.environ.get("DEROT_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Library" / "Application Support" / "derot" / "config.toml"


def load_config() -> dict[str, Any]:
    path = config_path()
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def default_site() -> Site | None:
    """Observer site from $DEROT_SITE ('lat,lon[,elev]') or the config file; None = geocentre."""
    env = os.environ.get("DEROT_SITE")
    if env:
        return Site.parse(env)
    site = load_config().get("site")
    if not site:
        return None
    return Site(float(site["lat"]), float(site["lon"]), float(site.get("elevation_m", 0.0)))
