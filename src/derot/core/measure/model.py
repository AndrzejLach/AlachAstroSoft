"""The measurement model: where the planet is in an image and how the image is oriented.

Conventions (one source of truth for every module that maps sky <-> image):
* Pixel coordinates are 0-based with the origin at the CENTRE of the top-left pixel;
  x right, y down.
* ``rotation_deg`` (theta) is the angle of celestial north (true equator of date) in the image,
  measured from image-up, COUNTER-CLOCKWISE as seen on screen.
* ``mirrored`` = the image is a mirror image of the sky. Unmirrored with theta = 0 means the
  normal sky view: north up, east LEFT. Mirrored with theta = 0: north up, east RIGHT.

Sky offsets (east, north) map to the image as
    u = (+east if mirrored else -east),  v = north               (screen-right, screen-up)
    x' = u cos(theta) - v sin(theta),    y' = u sin(theta) + v cos(theta)
    x = cx + s x',  y = cy - s y'        (s = pixels per arcsec)
The planet's rotation axis (north pole at position angle P, east of north) appears on screen
at angle  theta + P  (unmirrored) or  theta - P  (mirrored), counter-clockwise from image-up.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import ArrayLike, NDArray

from derot import __version__
from derot.core.ephem.bodies import Planet

SIDECAR_SUFFIX = ".derot.json"
SIDECAR_VERSION = 2  # 2: measured_on, pair


@dataclass
class Measurement:
    target: Planet
    time: Time  # UTC
    time_source: str
    center_x: float
    center_y: float
    eq_radius_px: float
    rotation_deg: float
    mirrored: bool
    apparent_flattening: float  # from the ephemeris at ``time``
    pole_pa_deg: float  # P at ``time`` (stored so overlays need no ephemeris)
    method: str = "auto"  # auto | manual | winjupos
    quality: float | None = None  # 0..1, None for manual/imported
    needs_review: bool = False
    image: str = ""  # file name of the measured image
    image_size: tuple[int, int] = (0, 0)  # width, height
    software: str = f"derot {__version__}"
    fit: dict[str, Any] = field(default_factory=dict)  # diagnostics
    ephemeris: dict[str, Any] = field(default_factory=dict)  # CM, De, ... snapshot
    measured_on: str | None = None  # file actually measured, when it is a sharpened twin
    pair: str | None = None  # the twin's file name (raw <-> sharpened stack)

    # -- geometry ------------------------------------------------------------------------
    @property
    def polar_radius_px(self) -> float:
        return self.eq_radius_px * (1.0 - self.apparent_flattening)

    @property
    def axis_angle_deg(self) -> float:
        """Screen angle of the planet's north pole, CCW from image-up."""
        p = self.pole_pa_deg
        return self.rotation_deg - p if self.mirrored else self.rotation_deg + p

    def sky_to_image(
        self,
        east_arcsec: ArrayLike,
        north_arcsec: ArrayLike,
        px_per_arcsec: float,
    ) -> tuple[Any, Any]:
        e = np.asarray(east_arcsec, dtype=float)
        n = np.asarray(north_arcsec, dtype=float)
        u = e if self.mirrored else -e
        th = math.radians(self.rotation_deg)
        xp = u * math.cos(th) - n * math.sin(th)
        yp = u * math.sin(th) + n * math.cos(th)
        return self.center_x + px_per_arcsec * xp, self.center_y - px_per_arcsec * yp

    def image_to_sky(self, xs: ArrayLike, ys: ArrayLike, px_per_arcsec: float) -> tuple[Any, Any]:
        """Inverse of sky_to_image: pixels -> (east, north) sky offsets in arcsec."""
        xp = (np.asarray(xs, dtype=float) - self.center_x) / px_per_arcsec
        yp = -(np.asarray(ys, dtype=float) - self.center_y) / px_per_arcsec
        th = math.radians(self.rotation_deg)
        u = xp * math.cos(th) + yp * math.sin(th)
        n = -xp * math.sin(th) + yp * math.cos(th)
        return (u if self.mirrored else -u), n

    def planet_to_image(self, x_radii: ArrayLike, y_radii: ArrayLike) -> tuple[Any, Any]:
        """Planet frame (x along the equator toward PA P+90, y toward the north pole), in
        equatorial radii, to image pixels."""
        x = np.asarray(x_radii, dtype=float)
        y = np.asarray(y_radii, dtype=float)
        p = math.radians(self.pole_pa_deg)
        east = x * math.cos(p) + y * math.sin(p)
        north = -x * math.sin(p) + y * math.cos(p)
        return self.sky_to_image(east, north, self.eq_radius_px)

    def image_to_planet(self, xs: Any, ys: Any) -> tuple[Any, Any]:
        """Inverse of planet_to_image (pixels -> planet frame in equatorial radii)."""
        u0 = (np.asarray(xs, dtype=float) - self.center_x) / self.eq_radius_px
        v0 = -(np.asarray(ys, dtype=float) - self.center_y) / self.eq_radius_px
        th = math.radians(self.rotation_deg)
        u = u0 * math.cos(th) + v0 * math.sin(th)
        n = -u0 * math.sin(th) + v0 * math.cos(th)
        e = u if self.mirrored else -u
        p = math.radians(self.pole_pa_deg)
        return e * math.cos(p) - n * math.sin(p), e * math.sin(p) + n * math.cos(p)

    def limb_polygon(self, n: int = 360) -> NDArray[np.float64]:
        t = np.linspace(0, 2 * math.pi, n, endpoint=False)
        x, y = self.planet_to_image(np.cos(t), np.sin(t) * (1.0 - self.apparent_flattening))
        out: NDArray[np.float64] = np.stack([x, y], axis=1)
        return out

    # -- persistence ----------------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["target"] = self.target.value
        d["time"] = str(self.time.utc.isot)
        d["image_size"] = list(self.image_size)
        return {"version": SIDECAR_VERSION, **d}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Measurement:
        d = dict(d)
        d.pop("version", None)
        d["target"] = Planet.parse(d["target"])
        d["time"] = Time(d["time"], scale="utc")
        d["image_size"] = tuple(d.get("image_size", (0, 0)))
        return cls(**d)


MEASUREMENTS_DIR = "measurements"  # sidecars live here, next to the images they describe


def sidecar_write_path(image: str | Path) -> Path:
    """Where a sidecar is written: ``<folder>/measurements/<image>.derot.json``."""
    p = Path(image)
    return p.parent / MEASUREMENTS_DIR / (p.name + SIDECAR_SUFFIX)


def legacy_sidecar_path(image: str | Path) -> Path:
    """Before 2026-11-29 sidecars sat next to the image: ``<image>.derot.json``."""
    p = Path(image)
    return p.with_name(p.name + SIDECAR_SUFFIX)


def sidecar_path(image: str | Path) -> Path:
    """The image's sidecar: in ``measurements/``, else an older one next to the image; when
    neither exists, the ``measurements/`` path (where it will be written)."""
    new = sidecar_write_path(image)
    if new.exists():
        return new
    old = legacy_sidecar_path(image)
    return old if old.exists() else new


def save_sidecar(m: Measurement, image: str | Path, out_dir: Path | None = None) -> Path:
    """Write ``<folder>/measurements/<image>.derot.json`` (or ``<out_dir>/<image>.derot.json``
    for read-only folders). An older sidecar next to the image is removed: this one replaces it."""
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / legacy_sidecar_path(image).name
    else:
        path = sidecar_write_path(image)
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(m.to_json(), indent=1))
    if out_dir is None:
        legacy_sidecar_path(image).unlink(missing_ok=True)
    return path


def load_sidecar(path: str | Path) -> Measurement:
    return Measurement.from_json(json.loads(Path(path).read_text()))
