"""The simulated planet at a moment, with no image (Ephemeris disc, Simulation "Moment" source).

A measurement is made up from the ephemeris: the planet centred in a square picture, its
equatorial radius a fixed share of it (Saturn: room for the rings), turned one of three ways:

- ``axis``  the planet's north pole up (as maps show it; the owner's default)
- ``sky``   celestial north up, east left (as seen with no optics)
- ``camera`` like a measured image (its rotation and mirror), as the capture screen shows it

Everything else is the image simulation's own renderer (``simulate``), so a moment and a
measured image at the same time and orientation render the same pixels.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from astropy.time import Time

from derot.core.ephem.bodies import PLANETS, SATURN_RING_OUTER_KM, Planet
from derot.core.measure.model import Measurement
from derot.core.simulate.options import SimOptions, SimResult, TextureChoice

ORIENTATIONS = ("axis", "sky", "camera")
DISC_FILL = 0.42  # equatorial radius / picture size (rings: their outer edge)


@dataclass(frozen=True)
class MomentSpec:
    planet: Planet
    time: Time
    size: int = 600
    orientation: str = "axis"
    like: Measurement | None = None  # orientation "camera": the measured image to look like
    zoom: float = 1.0  # the planet's size in the picture: 1 = DISC_FILL, < 1 shows more around it


def moment_measurement(spec: MomentSpec) -> Measurement:
    from derot.core.ephem.geometry import planet_geometry

    if spec.orientation not in ORIENTATIONS:
        raise ValueError(f"orientation is {', '.join(ORIENTATIONS)}, not {spec.orientation!r}")
    if not 64 <= spec.size <= 4096:
        raise ValueError("size must be 64-4096 px")
    if not 0.05 <= spec.zoom <= 20.0:
        raise ValueError("zoom must be 0.05-20")
    g = planet_geometry(spec.planet, spec.time)
    span = DISC_FILL * spec.size * spec.zoom
    if spec.planet is Planet.SATURN:
        span /= SATURN_RING_OUTER_KM / PLANETS[Planet.SATURN].equatorial_radius_km
    mirrored = False
    if spec.orientation == "axis":
        rotation = -g.pole_pa_deg  # the pole's screen angle (rotation + P) is 0: up
    elif spec.orientation == "sky":
        rotation = 0.0
    else:
        if spec.like is None:
            raise ValueError('orientation "camera" needs a measured image of the planet')
        rotation, mirrored = spec.like.rotation_deg, spec.like.mirrored
    c = (spec.size - 1) / 2.0
    m = Measurement(
        spec.planet,
        spec.time,
        "moment",
        c,
        c,
        span,
        rotation,
        mirrored,
        g.apparent_flattening,
        g.pole_pa_deg,
        method="moment",
    )
    m.image_size = (spec.size, spec.size)
    return m


def moment_candidates(meas: Measurement, near: Path | None = None) -> list[Any]:
    """Maps for a moment: a session folder's own maps (``near``) nearest in time, then the
    downloaded reference maps of the planet."""
    from derot.core.simulate.sources import map_candidates, reference_candidates

    return map_candidates(near / "_", meas) if near is not None else reference_candidates(meas)


def moment_texture(meas: Measurement, opts: SimOptions, near: Path | None = None) -> TextureChoice:
    """The map "auto" takes for a moment (a map chosen by hand is taken as it is)."""
    from derot.core.simulate.sources import _maybe_processed, find_texture

    if opts.texture != "auto":
        return find_texture(Path("_"), meas, opts)
    cands = moment_candidates(meas, near)
    if not cands:
        return TextureChoice(None, "none", "no map of this planet (download a reference map)")
    c = cands[0]
    why = f"{c.kind} map" + (
        f", {abs(c.gap_days):.0f} days from the moment" if c.gap_days is not None else ""
    )
    return TextureChoice(_maybe_processed(c.path, opts.processed_map), c.kind, why)


def camera_measurement(planet: Planet, folder: Path) -> Measurement:
    """The newest measurement of ``planet`` in a session folder (its orientation: the camera's)."""
    from derot.core.measure.model import load_sidecar

    found: list[Measurement] = []
    pattern = "measurements/*.derot.json"
    for sc in [*folder.glob(pattern), *folder.glob("*/" + pattern)]:
        try:
            m = load_sidecar(sc)
        except (OSError, ValueError, KeyError):
            continue
        if m.target is planet:
            found.append(m)
    if not found:
        raise ValueError(f"no measured image of {planet.value.title()} in {folder.name}")
    return max(found, key=lambda m: m.time.jd)


def simulate_moment(
    spec: MomentSpec, opts: SimOptions | None = None, near: Path | None = None
) -> tuple[Measurement, TextureChoice, SimResult]:
    """Render the planet at a moment (no image: no level, blur or limb-darkening matching)."""
    from dataclasses import replace

    from derot.core.maps.globe import rings_for
    from derot.core.simulate.mapcolour import natural_map
    from derot.core.simulate.run import simulate

    opts = opts or SimOptions()
    # nothing to match without an image; a map's own colour (Hubble's is fine on its own)
    opts = replace(
        opts,
        match_levels=False,
        blur=0.0 if opts.blur == "match" else opts.blur,
        ld_k=0.75 if opts.ld_k == "fit" else opts.ld_k,
        colour="map" if opts.colour in ("auto", "image") else opts.colour,
    )
    meas = moment_measurement(spec)
    choice = moment_texture(meas, opts, near)
    tex = natural_map(choice.path) if choice.path is not None else None
    rt = None
    if tex is not None and choice.path is not None and opts.rings in ("auto", "map"):
        try:
            mode = opts.rings.replace("map", "on")
            rt = rings_for(choice.path, tex, mode, False, opts.processed_map)
        except ValueError:
            rt = None
    return meas, choice, simulate(meas, opts, None, tex, rt, choice)


__all__ = [
    "ORIENTATIONS",
    "MomentSpec",
    "camera_measurement",
    "moment_candidates",
    "moment_measurement",
    "moment_texture",
    "simulate_moment",
]
