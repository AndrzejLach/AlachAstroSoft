"""What a simulation is asked for and what it gives back."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

Arr = NDArray[np.float64]
F32 = NDArray[np.float32]
SHADINGS = ("phase", "limb", "flat")
RING_MODES = ("auto", "map", "nominal", "off")
COLOURS = ("auto", "map", "image")


@dataclass
class SimOptions:
    texture: str = "auto"  # auto | none | path of a map .tif
    processed_map: bool = False  # the original map keeps the stacks' colour (closer to the image)
    lon_offset_deg: float = 0.0  # added to the map's longitudes (a map from another date)
    drift_deg_per_day: float | None = None  # or a drift since the map's mid time
    system: str | None = None  # None: the map's system, else the planet's derotation default
    shading: str = "phase"
    ld_k: float | str = "fit"  # fit (from the image) | map | a number
    rings: str = "auto"
    moons: bool = True
    moon_shadows: bool = True
    match_levels: bool = True
    blur: float | str = "match"  # match (the image's limb blur) | a sigma in px (0 = none)
    grid_deg: float = 15.0  # graticule spacing of the outlines
    supersample: int = 2
    scale: int = 1  # simulation px per image px (sharper when zoomed in; matched at 1x)
    colour: str = "auto"  # map | image (the map's brightness in the image's colour) | auto


@dataclass
class TextureChoice:
    path: Path | None
    kind: str  # night | combined | file | none
    reason: str


@dataclass
class SimResult:
    image: F32  # H x W x C, in the image's counts when matched (else the map's / 1.0)
    alpha: dict[str, F32]  # disc, seen, rings, moons, shadows (fractions per pixel)
    outlines: dict[str, Any]
    facts: dict[str, Any]


def sim_options(d: dict[str, Any]) -> SimOptions:
    """SimOptions from JSON (the service): known fields only, each checked; ValueError."""
    from dataclasses import fields

    out = SimOptions()
    names = {f.name for f in fields(SimOptions)}
    for key, v in d.items():
        if key not in names or (v is None and key not in ("drift_deg_per_day", "system")):
            continue
        cur = getattr(out, key)
        if key in ("ld_k", "blur"):
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = str(v)
        elif key in ("drift_deg_per_day",):
            v = None if v in (None, "") else float(v)
        elif key == "system":
            v = None if v in (None, "") else str(v)
        elif isinstance(cur, bool):
            if not isinstance(v, bool):
                raise ValueError(f"{key}: true or false")
        elif isinstance(cur, int):
            v = int(v)
        elif isinstance(cur, float):
            v = float(v)
            if not math.isfinite(v):
                raise ValueError(f"{key}: a finite number")
        else:
            v = str(v)
        setattr(out, key, v)
    if out.shading not in SHADINGS:
        raise ValueError(f"shading is one of {', '.join(SHADINGS)}")
    if out.rings not in RING_MODES:
        raise ValueError(f"rings is one of {', '.join(RING_MODES)}")
    if isinstance(out.ld_k, str) and out.ld_k not in ("fit", "map"):
        raise ValueError("ld_k: fit, map or a number")
    if isinstance(out.blur, str) and out.blur != "match":
        raise ValueError("blur: match or a sigma in px")
    if not 1 <= out.supersample <= 4:
        raise ValueError("supersample: 1 to 4")
    if not 1 <= out.scale <= 4:
        raise ValueError("scale: 1 to 4")
    if out.colour not in COLOURS:
        raise ValueError(f"colour is one of {', '.join(COLOURS)}")
    return out
