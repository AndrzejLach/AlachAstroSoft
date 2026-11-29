"""Post-processing recipe: ordered steps, each manual or automatic, applied non-destructively.

Order: background & glow -> RGB balance (both off by default) -> RGB alignment -> denoise ->
deconvolution -> wavelets -> deringing -> levels -> local contrast ("HDR") -> colour (white
balance, saturation/hue, reference palette) -> moons (lift faint moons; off by default).
``resolve()`` fills every step marked auto from the image (noise per wavelet layer, seeing blur
from the limb profile, channel shifts, sky/planet levels, planet type) and returns a fully
numeric recipe, which is what gets saved next to the output so a result can be reproduced.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import numpy as np

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement
from derot.core.postprocess import ops
from derot.core.postprocess.palette import builtin_palettes, match_palette


@dataclass
class Background:
    enabled: bool = False
    auto: bool = True
    gradient: float = 1.0  # share of the fitted sky gradient removed
    glow: float = 0.8  # share of the glow around the planet removed ("ghost" halo)
    protect_px: float = 6.0  # untouched band around the planet's edge (its own soft limb)


@dataclass
class RgbBalance:
    enabled: bool = False
    auto: bool = True
    black: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])  # per channel R, G, B
    white: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])


@dataclass
class Align:
    enabled: bool = True
    auto: bool = True
    shifts: list[list[float]] = field(default_factory=lambda: [[0.0, 0.0], [0.0, 0.0]])  # R, B


@dataclass
class Denoise:
    enabled: bool = True
    auto: bool = True
    strength: float = 1.0  # soft threshold in units of each layer's noise


@dataclass
class Deconv:
    enabled: bool = True
    auto: bool = True
    sigma: float = 1.2  # Gaussian PSF, px
    iterations: int = 12
    damping: float = 0.2


@dataclass
class Wavelets:
    enabled: bool = True
    auto: bool = True
    gains: list[float] = field(default_factory=lambda: [1.0, 1.6, 1.5, 1.25, 1.1, 1.0])
    thresholds: list[float] = field(default_factory=lambda: [1.5, 1.0, 0.5, 0.0, 0.0, 0.0])


@dataclass
class Dering:
    enabled: bool = True
    auto: bool = True
    strength: float = 1.0
    width_px: float = 3.0


@dataclass
class Levels:
    enabled: bool = True
    auto: bool = True
    black: float = 0.0
    white: float = 1.0
    gamma: float = 1.0
    brightness: float = 0.0
    contrast: float = 0.0


@dataclass
class LocalContrast:
    enabled: bool = True
    auto: bool = True
    strength: float = 0.4
    radius_px: float = 8.0


@dataclass
class Color:
    enabled: bool = True
    auto: bool = True
    gains: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    saturation: float = 1.0
    hue_deg: float = 0.0
    palette: str = "planet"  # planet | none | a planet name | path to a reference image
    palette_strength: float = 0.6


@dataclass
class Moons:
    enabled: bool = False
    auto: bool = True
    strength: float = 0.5  # asinh lift of everything off the planet (0..1)
    protect_px: float = 6.0  # untouched band around the limb (and rings)


@dataclass
class Recipe:
    name: str = "auto"
    background: Background = field(default_factory=Background)
    rgb_balance: RgbBalance = field(default_factory=RgbBalance)
    align: Align = field(default_factory=Align)
    denoise: Denoise = field(default_factory=Denoise)
    deconv: Deconv = field(default_factory=Deconv)
    wavelets: Wavelets = field(default_factory=Wavelets)
    dering: Dering = field(default_factory=Dering)
    levels: Levels = field(default_factory=Levels)
    local_contrast: LocalContrast = field(default_factory=LocalContrast)
    color: Color = field(default_factory=Color)
    moons: Moons = field(default_factory=Moons)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Recipe:
        kw: dict[str, Any] = {}
        for f in fields(cls):
            if f.name == "name":
                kw["name"] = d.get("name", "custom")
            elif f.name in d:
                sub_cls = type(getattr(cls(), f.name))
                known = {sf.name for sf in fields(sub_cls)}
                kw[f.name] = sub_cls(**{k: v for k, v in d[f.name].items() if k in known})
        return cls(**kw)

    def save(self, path: Path) -> Path:
        path.write_text(json.dumps(self.to_dict(), indent=1))
        return path

    @classmethod
    def load(cls, path: Path) -> Recipe:
        return cls.from_dict(json.loads(path.read_text()))

    def manual(self) -> Recipe:
        """Copy with every step switched to manual (keeps the current numbers)."""
        d = self.to_dict()
        for v in d.values():
            if isinstance(v, dict) and "auto" in v:
                v["auto"] = False
        return Recipe.from_dict(d)


def builtin(name: str) -> Recipe:
    r = Recipe(name=name)
    if name == "gentle":
        r.deconv.enabled = False
        r.local_contrast.enabled = False
        r.color.palette_strength = 0.3
    elif name == "saturn-belts":
        r.local_contrast.auto = False
        r.local_contrast.strength, r.local_contrast.radius_px = 0.9, 0.0  # radius: auto from R
        r.local_contrast.auto = True
    elif name == "jupiter-detail":
        r.wavelets.gains = [1.0, 1.9, 1.7, 1.35, 1.15, 1.0]
        r.wavelets.auto = False
    elif name != "auto":
        raise ValueError(f"unknown recipe {name!r}; built in: {', '.join(BUILTINS)}")
    return r


BUILTINS = ("auto", "gentle", "saturn-belts", "jupiter-detail")


# --- automatic parameters ------------------------------------------------------------------------


def _seeing_sigma(img: ops.F32, m: Measurement | None) -> float:
    if m is None:
        return 1.5
    if "seeing_sigma_px" in m.fit:
        return float(m.fit["seeing_sigma_px"])
    try:  # fit the limb profile of this very image
        from derot.core.measure.fit import refine_radius_profile

        lum = ops.luminance(img).astype(np.float64)
        ang = np.linspace(0, 2 * math.pi, 120, endpoint=False)
        if m.target is Planet.SATURN:  # avoid the ring band
            ang = ang[np.abs(np.sin(ang)) > 0.5]
        prof = refine_radius_profile(
            lum / max(float(lum.max()), 1e-6),
            m.center_x,
            m.center_y,
            m.axis_angle_deg,
            1 - m.apparent_flattening,
            m.eq_radius_px,
            ang,
        )
        if prof:
            return float(np.clip(prof["sigma"], 0.5, 6.0))
    except Exception:
        pass
    return 1.5


def resolve(
    recipe: Recipe, img: ops.F32, m: Measurement | None = None, planet: Planet | None = None
) -> tuple[Recipe, dict[str, Any]]:
    """Fill auto steps from the image. Returns the numeric recipe and the measured facts."""
    r = Recipe.from_dict(recipe.to_dict())
    pl = planet or (m.target if m else None)
    mask = ops.planet_mask(img, m)
    globe = ops.globe_mask(img, m)
    lum = ops.luminance(img)
    sky = mask < 0.02
    noise = ops.layer_noise(lum, region=globe > 0.5)
    signal = float(np.median(lum[globe > 0.5])) if (globe > 0.5).any() else float(lum.max())
    snr = signal / max(noise[0], 1e-6)
    sigma = _seeing_sigma(img, m)
    radius = m.eq_radius_px if m else math.sqrt(float((globe > 0.5).sum()) / math.pi)
    facts = {
        "noise_layer1": noise[0],
        "snr": snr,
        "seeing_sigma_px": sigma,
        "radius_px": radius,
        "planet": pl.value if pl else None,
    }

    work = img
    if r.background.enabled and r.background.auto:
        r.background.protect_px = round(max(3.0, 2.0 * sigma, 0.05 * radius), 1)
        r.background.gradient, r.background.glow = 1.0, 0.8
    if r.background.enabled:  # later steps are measured on the cleaned image
        bg = r.background
        work = ops.remove_background(work, m, bg.gradient, bg.glow, bg.protect_px)
    if r.rgb_balance.enabled and r.rgb_balance.auto and img.ndim == 3:
        r.rgb_balance.black, r.rgb_balance.white = ops.rgb_balance_levels(work, m)
    if r.align.enabled and r.align.auto:
        r.align.shifts = [list(s) for s in ops.channel_shifts(img, mask)] or [[0, 0], [0, 0]]
    if r.denoise.enabled and r.denoise.auto:
        r.denoise.strength = float(np.clip(1.5 - math.log10(max(snr, 1)) / 3, 0.3, 1.5))
    if r.deconv.enabled and r.deconv.auto:
        # the limb profile of a stack also contains the stacking blend: deconvolve cautiously
        r.deconv.sigma = round(float(np.clip(0.6 * sigma, 0.6, 2.2)), 2)
        r.deconv.iterations = int(np.clip(4 + 3 * math.log2(max(snr, 1) / 30), 3, 15))
        r.deconv.damping = 0.3 if snr < 60 else 0.2
    if r.wavelets.enabled and r.wavelets.auto:
        # stronger on the layers that carry real detail, scaled down when noisy
        base = [1.0, 1.6, 1.5, 1.25, 1.1, 1.0]
        if pl is Planet.JUPITER:
            base = [1.0, 1.8, 1.6, 1.3, 1.1, 1.0]
        k = float(np.clip((math.log10(max(snr, 1)) - 1.0) / 1.5, 0.2, 1.0))
        r.wavelets.gains = [round(1 + (g - 1) * k, 3) for g in base]
        r.wavelets.thresholds = [1.5, 1.0, 0.5, 0.0, 0.0, 0.0]
    if r.dering.enabled and r.dering.auto:
        r.dering.width_px = round(max(2.0, 1.5 * sigma), 2)
    if r.local_contrast.enabled and r.local_contrast.auto:
        if pl is Planet.SATURN:
            r.local_contrast.strength = max(r.local_contrast.strength, 0.6)
            r.local_contrast.radius_px = round(0.15 * radius, 1)
        elif pl is Planet.JUPITER:
            r.local_contrast.strength = min(r.local_contrast.strength, 0.35)
            r.local_contrast.radius_px = round(0.08 * radius, 1)
        else:
            r.local_contrast.radius_px = round(0.12 * radius, 1)
    if r.color.enabled and r.color.auto and img.ndim == 3:
        # with the RGB balance on, the channels are already matched: no second white balance
        r.color.gains = (
            [1.0, 1.0, 1.0]
            if r.rgb_balance.enabled
            else [round(g, 4) for g in ops.gray_world_gains(img, globe)]
        )
        r.color.saturation = 1.15
        r.color.palette_strength = 0.85
    if r.moons.enabled and r.moons.auto:
        r.moons.protect_px = round(max(4.0, 0.10 * radius), 1)
        r.moons.strength = ops.auto_moon_strength(img, m, r.moons.protect_px)
    if r.levels.enabled and r.levels.auto:
        black = float(np.percentile(lum[sky], 50)) if sky.sum() > 100 else 0.0
        white = float(np.percentile(lum[mask > 0.5], 99.7)) if (mask > 0.5).any() else 1.0
        r.levels.black, r.levels.white = round(black, 4), round(max(white, black + 0.05), 4)
        r.levels.gamma = 1.0
    return r, facts


def apply(
    recipe: Recipe, img: ops.F32, m: Measurement | None = None, planet: Planet | None = None
) -> ops.F32:
    """Run a (resolved) recipe. Auto steps are resolved first if needed."""
    if any(getattr(getattr(recipe, f.name), "auto", False) for f in fields(recipe)):
        recipe, _ = resolve(recipe, img, m, planet)
    pl = planet or (m.target if m else None)
    mask = ops.planet_mask(img, m)
    sharp_mask = ops.planet_mask(img, m, inner=True)
    surface = ops.surface_mask(img, m)  # globe minus Saturn's rings in front of it
    out = img
    if recipe.background.enabled:  # linear corrections of the stacked data come first
        bg = recipe.background
        out = ops.remove_background(out, m, bg.gradient, bg.glow, bg.protect_px)
    if recipe.rgb_balance.enabled and out.ndim == 3:
        out = ops.apply_rgb_balance(out, recipe.rgb_balance.black, recipe.rgb_balance.white)
    if recipe.align.enabled:
        out = ops.align_channels(out, [tuple(s) for s in recipe.align.shifts])  # type: ignore[misc]
    before_sharp = out
    if recipe.denoise.enabled:
        out = ops.denoise(out, recipe.denoise.strength, mask=sharp_mask)
    if recipe.deconv.enabled:
        out = ops.richardson_lucy(
            out,
            recipe.deconv.sigma,
            recipe.deconv.iterations,
            recipe.deconv.damping,
            mask=sharp_mask,
        )
    if recipe.wavelets.enabled:
        out = ops.wavelet_sharpen(
            out, recipe.wavelets.gains, recipe.wavelets.thresholds, sharp_mask
        )
    if recipe.dering.enabled:
        out = ops.dering(before_sharp, out, mask, recipe.dering.strength, recipe.dering.width_px)
    if recipe.levels.enabled:
        lv = recipe.levels
        out = ops.levels(out, lv.black, lv.white, lv.gamma, lv.brightness, lv.contrast)
    if recipe.local_contrast.enabled:
        lc = recipe.local_contrast
        out = ops.local_contrast(out, lc.strength, max(lc.radius_px, 1.0), surface)
    if recipe.color.enabled and out.ndim == 3:
        c = recipe.color
        out = ops.white_balance(out, tuple(c.gains))  # type: ignore[arg-type]
        out = ops.saturation_hue(out, c.saturation, c.hue_deg)
        pal = _palette(c.palette, pl)
        if pal:
            out = match_palette(out, surface, pal, c.palette_strength)
    if recipe.moons.enabled:  # last: lifts moons without touching the planet
        out = ops.highlight_moons(out, m, recipe.moons.strength, recipe.moons.protect_px)
    return np.clip(out, 0, 1).astype(np.float32)


def _palette(choice: str, planet: Planet | None) -> dict[str, Any] | None:
    if choice == "none":
        return None
    pals = builtin_palettes()
    if choice == "planet":
        return pals.get(planet.value) if planet else None
    if choice in pals:
        return dict(pals[choice])
    p = Path(choice).expanduser()
    if p.exists():  # the user's own reference image
        from derot.core.io.images import read_image
        from derot.core.postprocess.palette import palette_from_image

        ref, _ = ops.to_float(read_image(p).data)
        if ref.ndim == 3:
            return palette_from_image(ref, ops.planet_mask(ref))
    return None
