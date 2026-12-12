"""Simulated planet image at the moment, orientation and scale of a measured image
(docs/design/simulation.md).

Every output pixel (2 x 2 supersampled) is a ray through the image's measurement: the same
pixel -> sky -> body chain as derotation and maps (core/derotate/project.py), so the simulated
limb, terminator, rings and moons fall where the measurement says they are. The surface is the
planet's true spheroid; brightness from an optional map (core/maps/render3d.py samples it like the
globe), Minnaert phase or limb shading, Saturn's rings (the night's ring map or nominal rings
from published optical depths) with the ring shadow on the globe and the globe's shadow on the
rings, moons as discs and their shadows computed on the surface (the part of the Sun's disc the
moon covers, so umbra and penumbra both come out).
"""

from derot.core.simulate.look import (
    apply_look,
    blur_edges,
    disc_mu,
    fit_ld_k,
    grey_map,
    match_look,
    match_score,
    matched_blur,
    sky_level,
)
from derot.core.simulate.moons import PLANET_ALBEDO, moon_shadow_factor
from derot.core.simulate.options import (
    COLOURS,
    RING_MODES,
    SHADINGS,
    SimOptions,
    SimResult,
    TextureChoice,
    sim_options,
)
from derot.core.simulate.outline import outlines
from derot.core.simulate.renderer import CHUNK_RAYS, SUN_RADIUS_KM, render
from derot.core.simulate.rings import RING_REFLECTIVITY, RING_TAU, nominal_rings, ring_brightness
from derot.core.simulate.run import fit_lon_offset, resolve_colour, simulate, simulate_image
from derot.core.simulate.sources import (
    MapCandidate,
    find_texture,
    map_candidates,
    measurement_for_image,
    reference_candidates,
)

__all__ = [
    "CHUNK_RAYS",
    "COLOURS",
    "PLANET_ALBEDO",
    "RING_MODES",
    "RING_REFLECTIVITY",
    "RING_TAU",
    "SHADINGS",
    "SUN_RADIUS_KM",
    "MapCandidate",
    "SimOptions",
    "SimResult",
    "TextureChoice",
    "apply_look",
    "blur_edges",
    "disc_mu",
    "find_texture",
    "fit_ld_k",
    "fit_lon_offset",
    "grey_map",
    "map_candidates",
    "match_look",
    "match_score",
    "matched_blur",
    "measurement_for_image",
    "moon_shadow_factor",
    "nominal_rings",
    "outlines",
    "reference_candidates",
    "render",
    "resolve_colour",
    "ring_brightness",
    "sim_options",
    "simulate",
    "simulate_image",
    "sky_level",
]
