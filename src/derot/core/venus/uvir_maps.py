"""Venus colour map from UV and IR (V3, docs/design/venus-uvir.md): a map of each filter from
all its stacks, on the same grid, then mixed like ``core/venus/compose.py``: R = IR, G = g IR +
(1 - g) UV, B = UV, brightness = UV.

Where only UV was seen the colour map shows UV in grey; where UV was not seen it stays blank
(UV gives the brightness)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.maps.build import MapOptions, PlanetMap
from derot.core.maps.session import PROJECTIONS, MapRun, run_map, write_map
from derot.core.venus.compose import ComposeOptions, ensure_measured, filter_dirs, mix, mono

F32 = NDArray[np.float32]
UVIR_SUFFIX = "_UVIR"
WHITE_PCT = 99.5
IR_FADE = 0.2  # summed IR weight over which the colour fades in from UV grey
OUT_WHITE = 0.92  # the planet's white in the 16-bit map (headroom like the compose outputs)


@dataclass
class UvirMaps:
    uv: MapRun
    ir: MapRun
    colour: MapRun
    notes: list[str] = field(default_factory=list)


def map_white(m: PlanetMap) -> float:
    """The map's white: ``WHITE_PCT`` of the seen pixels (black is 0: maps carry no sky)."""
    a = mono(m.image)
    vals = a[m.seen]
    return float(np.percentile(vals, WHITE_PCT)) if vals.size else 1.0


def mix_maps(uv: PlanetMap, ir: PlanetMap, opts: ComposeOptions | None = None) -> PlanetMap:
    """The colour map (linear RGB, 1 = the planet's white) from a UV and an IR map of the same
    grid and system."""
    opts = opts or ComposeOptions()
    if uv.image.shape[:2] != ir.image.shape[:2] or not np.allclose(uv.lon, ir.lon):
        raise ValueError("the UV and IR maps differ in grid: make them with the same options")
    if uv.system != ir.system:
        raise ValueError(f"UV map in system {uv.system}, IR map in {ir.system}")
    u = (mono(uv.image) / map_white(uv)).astype(np.float32)
    i = (mono(ir.image) / map_white(ir)).astype(np.float32)
    rgb = mix(u, i, opts.g_ir, opts.lum)
    grey = np.repeat(u[..., None], 3, axis=2)
    t = np.clip(ir.coverage / IR_FADE, 0.0, 1.0)
    t = (t * t * (3 - 2 * t))[..., None]
    out = (t * rgb + (1.0 - t) * grey).astype(np.float32)
    out[~uv.seen] = 0.0
    seen_cols = uv.seen.any(axis=0)
    log: dict[str, Any] = dict(uv.log)
    log |= {
        "uvir": {
            "mix": {"R": "IR", "G": f"{opts.g_ir:g} IR + {1 - opts.g_ir:g} UV", "B": "UV"},
            "brightness": "UV" if opts.lum == "uv" else "mix",
            "uv_white": map_white(uv),
            "ir_white": map_white(ir),
            "both_seen_pct": round(100 * float((uv.seen & ir.seen).mean()), 1),
            "uv_only_pct": round(100 * float((uv.seen & ~ir.seen).mean()), 1),
        },
        "frames": sorted(
            [{**f, "filter": "UV"} for f in uv.log.get("frames", [])]
            + [{**f, "filter": "IR"} for f in ir.log.get("frames", [])],
            key=lambda f: str(f.get("time")),
        ),
        "longitude_covered_pct": round(100 * float(seen_cols.mean()), 1),
    }
    return PlanetMap(out, uv.coverage.copy(), uv.lon, uv.lat, uv.system, uv.planet, log)


def run_uvir_maps(
    folder: Path,
    opts: MapOptions | None = None,
    compose: ComposeOptions | None = None,
    projections: tuple[str, ...] = PROJECTIONS,
    source: str = "conv",
    grid: bool = True,
    all_frames: bool = False,
    annotate: bool = True,
    progress: Callable[[str], None] | None = None,
) -> UvirMaps:
    """UV map (in the UV folder's maps/), IR map (the IR folder's maps/) and the colour map
    (``<night>/maps/<mid>-Venus_map_<system>_UVIR``)."""
    uv_dir, ir_dir, root = filter_dirs(folder)
    notes: list[str] = []
    for d in (uv_dir, ir_dir):
        notes += ensure_measured(d, progress)
    kw: dict[str, Any] = {
        "projections": projections,
        "source": source,
        "grid": grid,
        "all_frames": all_frames,
        "annotate": annotate,
        "rings": False,
    }

    def say(prefix: str) -> Callable[[str], None]:
        return lambda s: progress(prefix + s) if progress else None

    uv = run_map([uv_dir], opts, progress=say("UV map: "), **kw)
    ir = run_map([ir_dir], opts, progress=say("IR map: "), **kw)
    colour = mix_maps(uv.map, ir.map, compose)
    times = _times(uv) + _times(ir)
    run = write_map(
        colour,
        times,
        root / "maps",
        OUT_WHITE * 65535.0,
        projections=projections,
        grid=grid,
        balance=False,  # the colour is the mix itself: a grey-world balance would undo it
        annotate=annotate,
        warnings=uv.warnings + ir.warnings,
        frame_names=uv.frames + ir.frames,
        extra_log={
            "source": source,
            "uv_map": str(uv.out_dir),
            "ir_map": str(ir.out_dir),
        },
        suffix=UVIR_SUFFIX,
    )
    return UvirMaps(uv, ir, run, notes)


def _times(run: MapRun) -> list[Any]:
    from astropy.time import Time

    return [Time(f["time"], scale="utc") for f in run.map.log.get("frames", []) if "time" in f]
