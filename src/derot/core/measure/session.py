"""Per-folder session settings (``derot.toml``) and WinJUPOS measurement import.

Example ``derot.toml`` in a night's folder::

    planet = "saturn"
    mirrored = true          # stacks are E-W mirror images of the sky
    rotation_deg = 3.5       # celestial north, CCW from image-up (optional start value)
    px_per_arcsec = 6.39     # optional; else derived from the fits
    [site]
    lat = 54.56
    lon = 18.54
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.io.winjupos import read_ims
from derot.core.measure.model import Measurement

SESSION_FILE = "derot.toml"


@dataclass
class SessionSettings:
    planet: Planet | None = None
    mirrored: bool | None = None
    rotation_deg: float | None = None
    px_per_arcsec: float | None = None
    site: Site | None = None

    @classmethod
    def load(cls, folder: Path) -> SessionSettings:
        """Read ``derot.toml`` from ``folder`` or its parents (nearest wins)."""
        for d in [folder, *folder.parents]:
            f = d / SESSION_FILE
            if f.exists():
                with f.open("rb") as fh:
                    raw = tomllib.load(fh)
                site = raw.get("site")
                return cls(
                    planet=Planet.parse(raw["planet"]) if "planet" in raw else None,
                    mirrored=raw.get("mirrored"),
                    rotation_deg=raw.get("rotation_deg"),
                    px_per_arcsec=raw.get("px_per_arcsec"),
                    site=Site(site["lat"], site["lon"], site.get("elevation_m", 0.0))
                    if site
                    else None,
                )
        return cls()


def is_winjupos_derotated(image: Path) -> bool:
    """True for a WinJUPOS derotation result.

    An ``.ims.xml`` beside it (for this image, or the image it was sharpened from, e.g.
    ``foo.png`` for ``foo_WS.png``) says several images were used.
    """
    import re

    stem = image.stem
    for xml in image.parent.glob("*.ims.xml"):
        base = xml.name[: -len(".ims.xml")]
        if stem == base or stem.startswith(base + "_"):
            m = re.search(r"<DerotationNumberOfUsedImages>(\d+)", xml.read_text(errors="ignore"))
            if m and int(m.group(1)) > 1:
                return True
    return False


def import_winjupos(ims_path: Path, image_path: Path, planet: Planet) -> Measurement:
    """WinJUPOS binary measurement -> Measurement (method 'winjupos').

    Centre, radius and time are reliable. WinJUPOS' "mirrored/inverted" flag is NOT a reliable
    east-west mirror indicator: it is set on frames that the moons show to be unmirrored and
    rotated 180 deg (Jupiter 2026-03-08), so use derot's own orientation (moons) instead.
    WinJUPOS' rotation angle follows the planet's axis rather than celestial north and its
    sign is not consistent between sessions, so it is stored raw in
    ``fit['winjupos_rotation_deg']``; ``rotation_deg`` is set so that the planet's axis has
    that tilt (good for drawing, not for orientation work).
    """
    w = read_ims(ims_path)
    g = planet_geometry(planet, w.time)
    mirrored = bool(w.mirrored)
    axis = -w.rotation_deg
    rotation = axis + g.pole_pa_deg if mirrored else axis - g.pole_pa_deg
    return Measurement(
        target=planet,
        time=w.time,
        time_source="winjupos",
        center_x=w.center_x,
        center_y=w.center_y,
        eq_radius_px=w.equatorial_radius,
        rotation_deg=math.remainder(rotation, 360.0),
        mirrored=mirrored,
        apparent_flattening=g.apparent_flattening,
        pole_pa_deg=g.pole_pa_deg,
        method="winjupos",
        image=image_path.name,
        fit={"winjupos_rotation_deg": w.rotation_deg, "ims": ims_path.name},
    )
