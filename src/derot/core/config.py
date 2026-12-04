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


def site_source() -> str:
    """Where the site comes from: "env" ($DEROT_SITE), "config" (the file) or "none"."""
    if os.environ.get("DEROT_SITE"):
        return "env"
    return "config" if load_config().get("site") else "none"


def save_site(site: Site | None) -> Path:
    """Write (or with None remove) the ``[site]`` table of the config file; other tables are kept
    as written."""
    if site is not None:
        if not -90.0 <= site.lat_deg <= 90.0:
            raise ValueError(f"latitude must be -90..90 degrees (got {site.lat_deg:g})")
        if not -180.0 <= site.lon_deg <= 360.0:
            raise ValueError(f"longitude must be -180..360 degrees (got {site.lon_deg:g})")
        if not -500.0 <= site.elevation_m <= 9000.0:
            raise ValueError(f"elevation must be -500..9000 m (got {site.elevation_m:g})")
    path = config_path()
    kept: list[str] = []
    if path.exists():
        in_site = False
        for line in path.read_text().splitlines():
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                in_site = s == "[site]"
            if not in_site:
                kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    if site is not None:
        if kept:
            kept.append("")
        kept += [
            "[site]",
            f"lat = {site.lat_deg:.5f}",
            f"lon = {site.lon_deg:.5f}",
            f"elevation_m = {site.elevation_m:.0f}",
        ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(kept) + "\n" if kept else "")
    load_config()  # fail loudly here if the result does not parse
    return path
