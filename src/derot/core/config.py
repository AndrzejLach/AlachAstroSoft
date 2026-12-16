"""User settings: ``~/Library/Application Support/derot/config.toml`` (or ``$DEROT_CONFIG``).

Example::

    [site]
    lat = 54.56
    lon = 18.54
    elevation_m = 20

    [observing]                  # night planner and event finder
    sun_limit_deg = -12          # the Sun below this counts as night
    sun_limit_venus_deg = 0      # per planet (Venus and Mercury default to 0: imaged in twilight)
    min_altitude_deg = 20        # the planet above this counts as observable

    [gallery]
    link = "https://example.org/astro/#{date}-{planet}"   # photo links in sessions tables
"""

from __future__ import annotations

import json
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
    lines = (
        None
        if site is None
        else [
            f"lat = {site.lat_deg:.5f}",
            f"lon = {site.lon_deg:.5f}",
            f"elevation_m = {site.elevation_m:.0f}",
        ]
    )
    return _save_table("site", lines)


def _save_table(name: str, body: list[str] | None) -> Path:
    """Replace (or with None remove) the ``[name]`` table of the config file; other tables are
    kept as written."""
    path = config_path()
    kept: list[str] = []
    if path.exists():
        inside = False
        for line in path.read_text().splitlines():
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                inside = s == f"[{name}]"
            if not inside:
                kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    if body is not None:
        if kept:
            kept.append("")
        kept += [f"[{name}]", *body]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(kept) + "\n" if kept else "")
    load_config()  # fail loudly here if the result does not parse
    return path


def photo_link() -> str:
    """Link pattern for a night's photo in the sessions table (``[gallery] link``), e.g.
    ``https://example.org/astro/#{date}-{planet}``; "" = no photo column."""
    return str(load_config().get("gallery", {}).get("link", "") or "")


def save_photo_link(pattern: str) -> Path:
    """Store (or with "" remove) the ``[gallery] link`` pattern."""
    pattern = pattern.strip()
    if pattern and not pattern.startswith(("http://", "https://")):
        raise ValueError("the photo link must start with http:// or https://")
    return _save_table("gallery", [f"link = {json.dumps(pattern)}"] if pattern else None)


OBSERVING_DEFAULTS = {"sun_limit_deg": -12.0, "min_altitude_deg": 20.0}
TWILIGHT_PLANETS = ("venus", "mercury")  # imaged in twilight: Sun limit 0 by default (owner)


def observing_limits(planet: str | None = None) -> tuple[float, float]:
    """(Sun limit, minimum planet altitude) in degrees for a planet, from ``[observing]``."""
    t = load_config().get("observing", {})
    sun = float(t.get("sun_limit_deg", OBSERVING_DEFAULTS["sun_limit_deg"]))
    if planet:
        key = f"sun_limit_{planet.lower()}_deg"
        if key in t:
            sun = float(t[key])
        elif planet.lower() in TWILIGHT_PLANETS:
            sun = 0.0
    return sun, float(t.get("min_altitude_deg", OBSERVING_DEFAULTS["min_altitude_deg"]))


def observing_settings() -> dict[str, float]:
    """Every ``[observing]`` value with the defaults filled in (per-planet Sun limits included)."""
    t = load_config().get("observing", {})
    out = {k: float(t.get(k, v)) for k, v in OBSERVING_DEFAULTS.items()}
    for p in TWILIGHT_PLANETS:
        out[f"sun_limit_{p}_deg"] = 0.0
    out.update({k: float(v) for k, v in t.items() if k.startswith("sun_limit_")})
    return out


def save_observing(values: dict[str, float]) -> Path:
    """Store the ``[observing]`` table (keys as observing_settings gives them)."""
    lines = []
    for k, v in values.items():
        if not (k in OBSERVING_DEFAULTS or (k.startswith("sun_limit_") and k.endswith("_deg"))):
            raise ValueError(f"unknown observing setting {k!r}")
        v = float(v)
        if k.startswith("sun_limit") and not -18.0 <= v <= 0.0:
            raise ValueError(f"{k} must be -18..0 degrees (got {v:g})")
        if k == "min_altitude_deg" and not 0.0 <= v <= 80.0:
            raise ValueError(f"min_altitude_deg must be 0..80 degrees (got {v:g})")
        lines.append(f"{k} = {v:g}")
    return _save_table("observing", lines)


# Jupiter's Great Red Spot (docs/design/ephemeris-visual.md §9.1): a published System II longitude
# with its date and drift; never downloaded. Seed: Sky & Telescope's stated assumption (JUPOS).
GRS_DEFAULTS: dict[str, Any] = {
    "grs_lon_ii": 91.0,
    "grs_epoch": "2026-06-01",
    "grs_drift_deg_per_month": 1.75,
    "grs_source": "Sky & Telescope GRS transit tool (JUPOS trend), L2 91 deg on 2026-06-01",
    # when the value was last compared with its source (S&T keeps one baseline for months, so the
    # age of the epoch says little): saving a new value counts as a check
    "grs_checked": "2026-12-16",
}


def grs_settings() -> dict[str, Any]:
    """The GRS longitude setting from ``[jupiter]`` with the defaults filled in."""
    t = load_config().get("jupiter", {})
    out = dict(GRS_DEFAULTS)
    out.update({k: t[k] for k in GRS_DEFAULTS if k in t})
    out["grs_lon_ii"] = float(out["grs_lon_ii"]) % 360.0
    out["grs_drift_deg_per_month"] = float(out["grs_drift_deg_per_month"])
    out["grs_epoch"] = str(out["grs_epoch"])
    out["grs_source"] = str(out["grs_source"])
    out["grs_checked"] = str(out["grs_checked"])
    out["default"] = not any(k in t for k in GRS_DEFAULTS)
    return out


def save_grs(values: dict[str, Any]) -> Path:
    """Store the GRS setting in ``[jupiter]`` (missing keys keep their current value)."""
    from datetime import date

    cur = grs_settings()
    cur["grs_checked"] = date.today().isoformat()  # a saved value is a checked one
    for k, v in values.items():
        if k not in GRS_DEFAULTS:
            raise ValueError(f"unknown GRS setting {k!r}")
        cur[k] = v
    lon = float(cur["grs_lon_ii"])
    drift = float(cur["grs_drift_deg_per_month"])
    if not -10.0 <= drift <= 10.0:
        raise ValueError(f"grs_drift_deg_per_month must be -10..10 (got {drift:g})")
    try:
        date.fromisoformat(str(cur["grs_epoch"]))
    except ValueError as exc:
        raise ValueError(f"grs_epoch must be a date YYYY-MM-DD (got {cur['grs_epoch']!r})") from exc
    return _save_table(
        "jupiter",
        [
            f"grs_lon_ii = {lon % 360.0:g}",
            f"grs_epoch = {json.dumps(str(cur['grs_epoch']))}",
            f"grs_drift_deg_per_month = {drift:g}",
            f"grs_source = {json.dumps(str(cur['grs_source']))}",
            f"grs_checked = {json.dumps(str(cur['grs_checked']))}",
        ],
    )
