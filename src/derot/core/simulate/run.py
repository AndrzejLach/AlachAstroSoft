"""The whole simulation of a measured image, and the map's longitude offset."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.project import frame_geometry
from derot.core.ephem.bodies import Planet
from derot.core.maps.build import PlanetMap
from derot.core.maps.render3d import downsample
from derot.core.maps.ringmap import RingTexture
from derot.core.measure.model import Measurement
from derot.core.simulate.look import (
    _sky_far,
    apply_look,
    blur_edges,
    fit_ld_k,
    grey_map,
    match_look,
    match_score,
    matched_blur,
)
from derot.core.simulate.mapcolour import natural_look
from derot.core.simulate.options import SimOptions, SimResult, TextureChoice
from derot.core.simulate.outline import outlines
from derot.core.simulate.renderer import _system, render
from derot.core.simulate.sources import find_texture, measurement_for_image


def simulate(
    meas: Measurement,
    opts: SimOptions | None = None,
    image: NDArray[Any] | None = None,
    texture: PlanetMap | None = None,
    rings: RingTexture | None = None,
    texture_choice: TextureChoice | None = None,
) -> SimResult:
    """The simulated image of ``meas`` (and, given ``image``, matched to it)."""
    opts = opts or SimOptions()
    w, h = meas.image_size
    if image is not None:
        h, w = image.shape[:2]
    warnings: list[str] = []
    ld_src = "given"
    if isinstance(opts.ld_k, (int, float)):
        ld_k = float(opts.ld_k)
    elif opts.ld_k == "map" and texture is not None:
        from derot.core.maps.globe import context_for

        ld_k, ld_src = context_for(texture).ld_k, "map"
    else:
        ld_k, ld_src = 0.75, "default"
    if opts.ld_k == "fit" and image is not None:
        system = _system(meas, opts, texture)
        fg = frame_geometry(meas, system)
        img64 = np.asarray(image, np.float64)
        k_fit = fit_ld_k(img64, meas, fg, _sky_far(img64, meas))
        if k_fit is not None:
            ld_k, ld_src = float(k_fit), "image"
        else:
            warnings.append("limb darkening could not be fitted on the image (disc too small)")
    colour = resolve_colour(opts, texture, texture_choice)
    if colour == "image" and texture is not None:
        texture = grey_map(texture)
    elif texture is not None:  # a reference map in the planet's natural colour
        texture = natural_look(texture)
    sc = max(1, int(opts.scale))
    sim, layers, geo = render(meas, opts, texture, rings, ld_k, w, h, sc)
    sim_hi, layers_hi = sim, layers
    if sc > 1:  # matched (levels, blur, score) at the image's size, then applied to the big one
        sim = downsample(sim_hi, (w, h)).reshape(h, w, sim_hi.shape[2])
        layers = {n: downsample(v, (w, h)) for n, v in layers_hi.items()}
    facts: dict[str, Any] = {k: v for k, v in geo.items() if not k.startswith("_")}
    facts["colour"] = colour
    facts["scale"] = sc
    facts.update(
        {
            "planet": meas.target.value,
            "time": str(meas.time.utc.isot),
            "ld_k_source": ld_src,
            "texture": str(texture_choice.path) if texture_choice and texture_choice.path else None,
            "texture_kind": (
                texture_choice.kind if texture_choice else ("map" if texture else "none")
            ),
            "texture_reason": texture_choice.reason if texture_choice else "",
        }
    )
    if texture is not None and texture.log.get("credit"):
        facts["map_credit"] = str(texture.log["credit"])
        facts["map_title"] = str(texture.log.get("title", ""))
    if texture is not None and texture.log.get("mid_time"):
        gap = (meas.time - Time(texture.log["mid_time"], scale="utc")).to_value("day")
        facts["map_time"] = str(texture.log["mid_time"])
        facts["map_gap_days"] = float(gap)
        if abs(gap) > 60 and meas.target in (Planet.JUPITER, Planet.SATURN):
            warnings.append(
                f"the map is {abs(gap):.0f} days from the image: features may have changed"
            )
    if image is not None:
        if opts.match_levels or opts.blur not in (0, 0.0, "0"):
            blur = 0.0
            if opts.blur == "match":
                blur = matched_blur(sim, np.asarray(image, np.float64), meas)
            else:
                blur = float(opts.blur)
            inside = texture is None  # a map from stacks is already blurred by their seeing
            info: dict[str, Any] | None = None
            if opts.match_levels:
                sim, info = match_look(sim, layers, image, meas, blur, inside)
                facts["levels"] = info
            elif blur > 0:
                sim = blur_edges(sim, layers, blur, inside)
            if sc > 1:
                sim_hi = apply_look(sim_hi, layers_hi, info, blur * sc, inside, image)
            facts["blur_inside"] = inside
            facts["blur_px"] = blur
        facts["match"] = match_score(sim, layers, image)
    facts["warnings"] = warnings
    if sc > 1:
        sim, layers = sim_hi, layers_hi
    from derot.core.simulate.features import on_disc

    # named features in picture pixels (the Ephemeris disc labels them on request)
    facts["features"] = on_disc(meas, geo, float(meas.time.utc.jd))
    return SimResult(sim, layers, outlines(meas, geo, opts), facts)


def resolve_colour(
    opts: SimOptions, texture: PlanetMap | None, choice: TextureChoice | None
) -> str:
    """auto: the map's own colour for the night's maps (same camera), the image's colour for
    reference and added maps (other filters: Hubble's narrow bands make belts yellow or blue)."""
    if opts.colour != "auto":
        return opts.colour
    if texture is None:
        return "map"
    kind = choice.kind if choice is not None else ""
    if kind in ("reference", "user") or texture.log.get("kind") == "reference":
        return "image"
    return "map"


def fit_lon_offset(
    path: Path, opts: SimOptions | None = None, radius_px: float = 90.0
) -> dict[str, Any]:
    """The map's longitude offset that matches the image best (match score), searched at a
    small size: 15 deg steps round the planet, then 3 deg and 0.5 deg around the best.
    ``flat`` when the score hardly changes (no longitude features, e.g. Saturn's belts)."""
    from dataclasses import replace

    import cv2

    from derot.core.io.images import read_image
    from derot.core.maps.globe import load_map, rings_for

    opts = opts or SimOptions()
    path = Path(path)
    meas = measurement_for_image(path)
    choice = find_texture(path, meas, opts)
    if choice.path is None:
        raise ValueError("no map to turn: the simulation is a plain disc")
    tex = load_map(choice.path)
    rt = None
    if opts.rings in ("auto", "map"):
        try:
            rt = rings_for(
                choice.path, tex, opts.rings.replace("map", "on"), False, opts.processed_map
            )
        except ValueError:
            rt = None
    data = np.asarray(read_image(path).data, np.float32)
    f = min(1.0, radius_px / max(meas.eq_radius_px, 1.0))
    h, w = data.shape[:2]
    sw, sh = max(8, round(w * f)), max(8, round(h * f))
    fx, fy = sw / w, sh / h
    small = cv2.resize(data, (sw, sh), interpolation=cv2.INTER_AREA)
    m2 = replace(
        meas,
        center_x=(meas.center_x + 0.5) * fx - 0.5,
        center_y=(meas.center_y + 0.5) * fy - 0.5,
        eq_radius_px=meas.eq_radius_px * fx,
        image_size=(sw, sh),
    )
    if resolve_colour(opts, tex, choice) == "image":
        tex = grey_map(tex)
    # the offset found is absolute (no automatic drift under it): sent back, it replaces the drift
    base = replace(opts, scale=1, supersample=1, moons=False, drift_deg_per_day=0.0, colour="map")
    first = simulate(m2, replace(base, lon_offset_deg=0.0), small, tex, rt, choice)
    blur = float(first.facts.get("blur_px", 0.0))
    base = replace(base, blur=blur, ld_k=float(first.facts["ld_k"]))
    scores: dict[float, float] = {}

    def score(o: float) -> float:
        o = round(((o + 180.0) % 360.0) - 180.0, 3)
        if o not in scores:
            r = simulate(m2, replace(base, lon_offset_deg=o), small, tex, rt, choice)
            v = r.facts.get("match")
            scores[o] = float(v) if v is not None else -1.0
        return scores[o]

    best = max(np.arange(-180.0, 180.0, 15.0), key=score)
    for step, span in ((3.0, 15.0), (0.5, 3.0)):
        best = max(best + np.arange(-span, span + 1e-6, step), key=score)
    best = round(((float(best) + 180.0) % 360.0) - 180.0, 3)
    vals = np.array(list(scores.values()))
    flat = bool(vals.max() - np.median(vals) < 0.002)
    return {
        "offset": best,
        "score": scores[best],
        "score_at_zero": score(0.0),
        "flat": flat,
        "tries": len(scores),
        "texture": str(choice.path),
    }


def simulate_image(
    path: Path, opts: SimOptions | None = None, data: NDArray[Any] | None = None
) -> SimResult:
    """Find an image's measurement and map, and simulate it (``data``: the image, if read)."""
    from derot.core.io.images import read_image
    from derot.core.maps.globe import load_map, rings_for

    opts = opts or SimOptions()
    path = Path(path)
    meas = measurement_for_image(path)
    data = np.asarray(read_image(path).data if data is None else data)
    choice = find_texture(path, meas, opts)
    tex = load_map(choice.path) if choice.path is not None else None
    rt = None
    if tex is not None and choice.path is not None and opts.rings in ("auto", "map"):
        try:
            rt = rings_for(
                choice.path, tex, opts.rings.replace("map", "on"), False, opts.processed_map
            )
        except ValueError:
            rt = None  # "map" without a ring map: render() says so
    return simulate(meas, opts, data, tex, rt, choice)
