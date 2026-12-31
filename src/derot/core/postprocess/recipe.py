"""Post-processing recipe: ordered steps, each manual or automatic, applied non-destructively.

Order: background & glow -> RGB balance (both off by default) -> RGB alignment -> denoise ->
deconvolution -> wavelets -> deringing -> levels -> local contrast ("HDR") -> colour (white
balance, saturation/hue, reference palette) -> moons (lift faint moons; off by default) ->
finish (tone and curve, texture and clarity, colours; core/postprocess/finish.py, never auto).
The finish's frame (crop, turn, resize) is applied when a picture is written (finish.apply_frame).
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
from derot.core.postprocess.finish import (
    FINISH_STEPS,
    FinishColour,
    FinishDetail,
    FinishTone,
    Frame,
    apply_finish,
)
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
    method: str = "nlm"  # nlm (non-local means) | wavelet (soft threshold per layer)
    noise: str = "photon"  # photon (variance stabilised first) | uniform
    strength: float = 1.0  # brightness: x the noise level
    chroma: float = 1.0  # colour noise reduction (0 = off), applied to the colour channels only


@dataclass
class Deconv:
    enabled: bool = True
    auto: bool = True
    method: str = "rl"  # rl (Richardson-Lucy) | rltv (RL + total variation) | wiener
    psf: str = "auto"  # auto (moon if usable, else Gaussian) | gaussian | moffat | moon | file
    psf_file: str = ""  # psf = file: an image of a star (or a PSF image)
    sigma: float = 1.2  # Gaussian/Moffat PSF width, px (Moffat: FWHM = 2.355 sigma)
    beta: float = 3.0  # Moffat wing exponent (smaller = wider wings)
    psf_radius: float = 0.0  # moon/file kernel radius, px; 0 = auto from the seeing
    iterations: int = 12
    damping: float = 0.2
    tv: float = 0.002  # rltv: total-variation weight
    nsr: float = 0.01  # wiener: noise-to-signal ratio


@dataclass
class Wavelets:
    enabled: bool = True
    auto: bool = True
    gains: list[float] = field(default_factory=lambda: [1.0, 1.6, 1.5, 1.25, 1.1, 1.0])
    thresholds: list[float] = field(default_factory=lambda: [1.5, 1.0, 0.5, 0.0, 0.0, 0.0])
    channels: str = "luminance"  # luminance (brightness only) | rgb (each colour channel)
    layers: str = "edge"  # edge (edge-aware: no halos at steep edges) | b3 (classic à trous)
    # edge-aware: steps above ~this x the planet's brightness are edges; on Saturn 2026-11-08 0.15
    # kept 96 % of the belt detail and took most of the ring-shadow halo (0.08: 81 % detail)
    edge_contrast: float = 0.15
    boost: float = 1.0  # Auto only: gains (above 1) x this; recipes such as "punchy" ask for more


@dataclass
class Dering:
    enabled: bool = True
    auto: bool = True
    strength: float = 1.0
    width_px: float = 3.0
    edge_threshold: float = 0.12  # steep edges on the disc too (ring shadow); 0 = outline only


@dataclass
class Levels:
    enabled: bool = True
    auto: bool = True
    black: float = 0.0
    white: float = 1.0
    gamma: float = 1.0
    brightness: float = 0.0
    contrast: float = 0.0
    pivot: float = 0.0  # contrast around this brightness (Auto: the planet's median); 0 = old way
    rolloff: float = 0.0  # highlight protection 0..1 (ops.rolloff), after local contrast


@dataclass
class LocalContrast:
    enabled: bool = True
    auto: bool = True
    strength: float = 0.4
    radius_px: float = 8.0
    boost: float = 1.0  # Auto only: its strength x this (already part of `strength`)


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
    finish_tone: FinishTone = field(default_factory=FinishTone)
    finish_detail: FinishDetail = field(default_factory=FinishDetail)
    finish_colour: FinishColour = field(default_factory=FinishColour)
    frame: Frame = field(default_factory=Frame)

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

    @classmethod
    def neutral(cls) -> Recipe:
        """Every step off, manual, at values that leave the image unchanged: the Process tab's
        starting point and reset target (Auto fills real values only when asked)."""
        r = cls(name="neutral")
        r.background.gradient = r.background.glow = 0.0
        r.denoise.strength = r.denoise.chroma = 0.0
        r.deconv.iterations = 0
        r.wavelets.gains = [1.0] * 6
        r.wavelets.thresholds = [0.0] * 6
        r.dering.strength = 0.0
        r.local_contrast.strength = 0.0
        r.levels.pivot = 0.5
        r.color.palette, r.color.palette_strength = "none", 0.0
        r.moons.strength = 0.0
        for f in fields(r):
            st = getattr(r, f.name)
            if hasattr(st, "enabled"):
                st.enabled, st.auto = False, False
        return r

    def without_finish(self) -> Recipe:
        """Copy with the Finish tab's steps off."""
        r = Recipe.from_dict(self.to_dict())
        for k in FINISH_STEPS:
            getattr(r, k).enabled = False
        return r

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
        r.wavelets.boost = 1.25
    elif name == "punchy":
        r.wavelets.boost = 1.7
        r.local_contrast.boost = 1.8
        r.local_contrast.strength *= 1.8
        r.levels.rolloff = 1.0
    elif name != "auto":
        raise ValueError(f"unknown recipe {name!r}; built in: {', '.join(BUILTINS)}")
    return r


BUILTINS = ("auto", "gentle", "saturn-belts", "jupiter-detail", "punchy")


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
    recipe: Recipe,
    img: ops.F32,
    m: Measurement | None = None,
    planet: Planet | None = None,
    source: Path | None = None,
) -> tuple[Recipe, dict[str, Any]]:
    """Fill auto steps from the image. Returns the numeric recipe and the measured facts."""
    r = Recipe.from_dict(recipe.to_dict())
    fm = ops.active_fixed_mask()
    if fm is not None:  # a planet map: no disc, no sky, no moons
        disc_only(r)
    pl = planet or (m.target if m else None)
    mask = ops.planet_mask(img, m)
    globe = ops.globe_mask(img, m)
    lum = ops.luminance(img)
    sky = mask < 0.02
    if fm is not None:
        sky[:] = False  # nothing in a map is sky: black points stay at 0
    noise = ops.layer_noise(lum, region=globe > 0.5)
    signal = float(np.median(lum[globe > 0.5])) if (globe > 0.5).any() else float(lum.max())
    snr = signal / max(noise[0], 1e-6)
    seeing: list[float] = []

    def sigma_px() -> float:
        """The limb blur, fitted only when an automatic step needs it (the fit is most of an
        image's time when a folder is processed with a fixed recipe)."""
        if not seeing:
            seeing.append(_seeing_sigma(img, m))
            facts["seeing_sigma_px"] = seeing[0]
        return seeing[0]

    radius = m.eq_radius_px if m else math.sqrt(float((globe > 0.5).sum()) / math.pi)
    if fm is not None:
        radius = fm.radius_px
    facts = {
        "noise_layer1": noise[0],
        "snr": snr,
        "radius_px": radius,
        "planet": pl.value if pl else None,
    }

    work = img
    if r.background.enabled and r.background.auto:
        r.background.protect_px = round(max(3.0, 2.0 * sigma_px(), 0.05 * radius), 1)
        r.background.gradient, r.background.glow = 1.0, 0.8
    if r.background.enabled:  # later steps are measured on the cleaned image
        bg = r.background
        work = ops.remove_background(work, m, bg.gradient, bg.glow, bg.protect_px)
    if r.rgb_balance.enabled and r.rgb_balance.auto and img.ndim == 3:
        r.rgb_balance.black, r.rgb_balance.white = ops.rgb_balance_levels(work, m)
        if fm is not None:
            r.rgb_balance.black = [0.0, 0.0, 0.0]
    if r.align.enabled and r.align.auto:
        sh = ops.rgb_shifts(img, mask)
        r.align.shifts = [list(sh["r"]), list(sh["b"])] if img.ndim == 3 else [[0, 0], [0, 0]]
    if r.denoise.enabled and r.denoise.auto:
        if r.denoise.method == "nlm":  # its strength already follows the measured noise
            r.denoise.strength = NLM_AUTO_STRENGTH
        else:
            r.denoise.strength = float(np.clip(1.5 - math.log10(max(snr, 1)) / 3, 0.3, 1.5))
        # colour noise: white noise in independent channels gives sigma(colour)/sigma(Y) ~ 1.6
        from derot.core.postprocess.denoise import chroma_noise_ratio

        ratio = chroma_noise_ratio(work, globe > 0.5)
        r.denoise.chroma = round(float(np.clip(0.6 * ratio, 0.0, 2.0)), 2) if ratio else 0.0
        facts["chroma_noise_ratio"] = round(ratio, 2)
    if r.deconv.enabled and r.deconv.auto:
        # the limb profile of a stack also contains the stacking blend: deconvolve cautiously
        r.deconv.sigma = round(float(np.clip(0.6 * sigma_px(), 0.6, 2.2)), 2)
        r.deconv.iterations = int(np.clip(4 + 3 * math.log2(max(snr, 1) / 30), 3, 15))
        r.deconv.damping = 0.3 if snr < 60 else 0.2
        r.deconv.tv = 0.002  # Dey et al.'s working value
        r.deconv.nsr = round(float(np.clip(2.0 / max(snr, 1.0), 0.005, 0.1)), 4)
    if r.deconv.enabled:
        _, pinfo = build_psf(r.deconv, work, m, source)
        facts["psf"] = pinfo.to_dict()
        if r.deconv.auto and pinfo.source in ("moon", "file"):
            # a measured PSF is the whole blur (the Gaussian above is a cautious part of it):
            # fewer iterations, damped, so noise does not take over
            r.deconv.iterations = int(np.clip(3 + 2 * math.log2(max(snr, 1) / 30), 3, 10))
            r.deconv.damping = max(r.deconv.damping, 0.3)
    if r.wavelets.enabled and r.wavelets.auto:
        # stronger on the layers that carry real detail, scaled down when noisy
        base = [1.0, 1.6, 1.5, 1.25, 1.1, 1.0]
        if pl is Planet.JUPITER:
            base = [1.0, 1.8, 1.6, 1.3, 1.1, 1.0]
        k = wavelet_strength(snr) * r.wavelets.boost
        r.wavelets.gains = [round(1 + (g - 1) * k, 3) for g in base]
        r.wavelets.thresholds = [1.5, 1.0, 0.5, 0.0, 0.0, 0.0]
    if r.dering.enabled and r.dering.auto:
        r.dering.width_px = round(max(2.0, 1.5 * sigma_px()), 2)
    if r.local_contrast.enabled and r.local_contrast.auto:
        # strength always includes the boost: taken out here, back in below (resolving twice = once)
        boost = max(r.local_contrast.boost, 0.1)
        r.local_contrast.strength /= boost
        if pl is Planet.SATURN:
            r.local_contrast.strength = max(r.local_contrast.strength, 0.6)
            r.local_contrast.radius_px = round(0.15 * radius, 1)
        elif pl is Planet.JUPITER:
            r.local_contrast.strength = min(r.local_contrast.strength, 0.35)
            r.local_contrast.radius_px = round(0.08 * radius, 1)
        else:
            r.local_contrast.radius_px = round(0.12 * radius, 1)
        r.local_contrast.strength = round(r.local_contrast.strength * boost, 3)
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
        facts.update(_keep_highlights(r, img, m, pl, mask, source))
        if (globe > 0.5).any():  # contrast then spreads tones around the planet's own middle
            mid = (signal - r.levels.black) / max(r.levels.white - r.levels.black, 1e-6)
            r.levels.pivot = round(float(np.clip(mid, 0.2, 0.8)), 3)
    return r, facts


# Non-local means on ten nights (split halves, docs/validation/postprocess.md): lowest error at
# 1.0-1.5 whatever the S/N; 1.0 keeps 99 % of the real detail.
NLM_AUTO_STRENGTH = 1.0


def wavelet_strength(snr: float) -> float:
    """How much of the base wavelet gains Auto uses. Noise limits it on ordinary stacks (0.2 to 1
    at S/N ~300); a clean, soft stack (a raw one of thousands of frames) can take far more."""
    k = float(np.clip((math.log10(max(snr, 1)) - 1.0) / 1.5, 0.2, 1.0))
    clean = float(np.clip((math.log10(max(snr, 1)) - 2.5) / 0.5, 0.0, 1.0))
    return k + clean * (CLEAN_STRENGTH - 1.0)


CLEAN_STRENGTH = 2.6  # S/N >= 1000


# Auto never proposes burnt-out highlights: after every step is chosen, the planet's brightest
# pixels (per channel: sharpening, local contrast and colour push them up after Levels) must
# stay below white. At most this fraction of planet pixels may touch white.
HIGHLIGHT_CLIP_MAX = 1e-4
HIGHLIGHT_TARGET = 0.97  # where the planet's top (99.95th percentile) should end up


def _keep_highlights(
    r: Recipe,
    img: ops.F32,
    m: Measurement | None,
    pl: Planet | None,
    mask: ops.F32,
    source: Path | None = None,
) -> dict[str, Any]:
    """Raise the auto white point until the rendered planet has no clipped highlights."""
    inside = mask > 0.5
    if not inside.any():
        return {}
    trial = r.manual().without_finish()  # the finish is taste: it never steers Auto
    clipped = top = 0.0
    for _ in range(8):
        out = _render(trial, img, m, pl, source)
        hi = out.max(axis=2) if out.ndim == 3 else out
        vals = hi[inside]
        clipped = float((vals >= 0.998).mean())
        top = float(np.percentile(vals, 99.95))
        if clipped <= HIGHLIGHT_CLIP_MAX and top <= 0.99:
            break
        # clipped values are lost, so step up; otherwise bring the top to the target
        f = 1.12 if top >= 0.998 else top / HIGHLIGHT_TARGET
        span = (trial.levels.white - trial.levels.black) * max(f, 1.01)
        trial.levels.white = round(trial.levels.black + span, 4)
    if clipped <= HIGHLIGHT_CLIP_MAX and 0.3 < top < 0.94 and trial.levels.white > r.levels.white:
        # the steps up went too far (a dull planet): come back once, if that clips nothing
        good = trial.levels.white
        span = (good - trial.levels.black) * top / HIGHLIGHT_TARGET
        trial.levels.white = round(max(trial.levels.black + span, r.levels.white), 4)
        out = _render(trial, img, m, pl, source)
        vals = (out.max(axis=2) if out.ndim == 3 else out)[inside]
        if float((vals >= 0.998).mean()) <= HIGHLIGHT_CLIP_MAX:
            clipped, top = float((vals >= 0.998).mean()), float(np.percentile(vals, 99.95))
        else:
            trial.levels.white = good
    r.levels.white = trial.levels.white
    return {"highlights_clipped_pct": round(100 * clipped, 4), "highlights_top": round(top, 4)}


def apply(
    recipe: Recipe,
    img: ops.F32,
    m: Measurement | None = None,
    planet: Planet | None = None,
    source: Path | None = None,
) -> ops.F32:
    """Run a (resolved) recipe. Auto steps are resolved first if needed. ``source`` is the
    image's file: for a derotated image the moon PSF comes from its source stacks."""
    if any(getattr(getattr(recipe, f.name), "auto", False) for f in fields(recipe)):
        recipe, _ = resolve(recipe, img, m, planet, source)
    return _render(recipe, img, m, planet, source)


# Sharpening fades out toward the limb over a width that follows its reach. A fixed 0.95-0.99 R
# fade cut the dark undershoot that deconvolution + wavelets leave inside a hard (sunlit) limb
# off from the limb, which showed as a second edge 1-7 px inside it (Jupiter 2026-03-09,
# R 135 px). Fitted there: the line is gone from about 6 sigma of the deconvolution PSF plus
# 0.6 x the wavelet boost (each layer's gain above 1 x its scale, 2**i px).
FADE_PER_PSF_SIGMA = 6.0
FADE_PER_WAVELET_PX = 0.6


def sharpen_fade_px(r: Recipe) -> float:
    """Width (px) over which deconvolution and wavelets fade out inside the limb."""
    px = 0.0
    if r.deconv.enabled and (r.deconv.method == "wiener" or r.deconv.iterations > 0):
        px += FADE_PER_PSF_SIGMA * max(r.deconv.sigma, 0.0)
    if r.wavelets.enabled:
        boost = sum(max(g - 1.0, 0.0) * 2.0**i for i, g in enumerate(r.wavelets.gains))
        px += FADE_PER_WAVELET_PX * boost
    return px


def _render(
    recipe: Recipe,
    img: ops.F32,
    m: Measurement | None = None,
    planet: Planet | None = None,
    source: Path | None = None,
) -> ops.F32:
    """Run the recipe's numbers as they are (no auto), without the finish's frame."""
    return apply_finish(recipe, render_base(recipe, img, m, planet, source), m)


def render_base(
    recipe: Recipe,
    img: ops.F32,
    m: Measurement | None = None,
    planet: Planet | None = None,
    source: Path | None = None,
) -> ops.F32:
    """The recipe's numbers as they are, up to the finish."""
    if ops.active_fixed_mask() is not None:
        recipe = Recipe.from_dict(recipe.to_dict())
        disc_only(recipe)
    pl = planet or (m.target if m else None)
    mask = ops.planet_mask(img, m)
    sharp_mask = ops.planet_mask(img, m, inner=True, fade_px=sharpen_fade_px(recipe))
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
        from derot.core.postprocess.denoise import denoise

        dn = recipe.denoise
        out = denoise(out, dn.method, dn.strength, dn.chroma, dn.noise, mask=sharp_mask)
    if recipe.deconv.enabled:
        out = _deconvolve(recipe.deconv, out, m, sharp_mask, source)
    if recipe.wavelets.enabled:
        wv = recipe.wavelets
        edge = 0.0
        if wv.layers == "edge":
            inside = sharp_mask > 0.5
            lum = ops.luminance_of(out) if out.ndim == 3 else out
            bright = float(np.median(lum[inside])) if inside.any() else float(lum.max())
            edge = max(wv.edge_contrast, 1e-3) * max(bright, 1e-6)
        out = ops.wavelet_sharpen(
            out, wv.gains, wv.thresholds, sharp_mask, wv.channels == "luminance", edge
        )
    if recipe.dering.enabled:
        dr = recipe.dering
        out = ops.dering(before_sharp, out, mask, dr.strength, dr.width_px, dr.edge_threshold)
    # with highlight protection, values above white live until it has eased them back
    protect = recipe.levels.rolloff if recipe.levels.enabled else 0.0
    top = 4.0 if protect > 0 else 1.0
    if recipe.levels.enabled:
        lv = recipe.levels
        out = ops.levels(
            out, lv.black, lv.white, lv.gamma, lv.brightness, lv.contrast, lv.pivot, top
        )
    if recipe.local_contrast.enabled:
        lc = recipe.local_contrast
        out = ops.local_contrast(out, lc.strength, max(lc.radius_px, 1.0), surface, top)
    if protect > 0:
        if recipe.color.enabled and out.ndim == 3:  # the white balance pushes channels up too
            out = np.asarray(out * np.array(recipe.color.gains, dtype=np.float32), np.float32)
        out = ops.rolloff(out, protect)
        if recipe.color.enabled and out.ndim == 3:
            back = np.maximum(np.array(recipe.color.gains, dtype=np.float32), 1e-3)
            out = np.asarray(out / back, dtype=np.float32)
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


# steps that need a planet disc with sky around it (off for planet maps)
DISC_ONLY_STEPS = ("background", "moons", "frame")


def disc_only(r: Recipe) -> None:
    """Switch off what a planet map cannot use: background & glow and moons (no sky), the frame
    (a map is the whole planet), and a moon PSF (no moons): the Gaussian is used instead."""
    for step in DISC_ONLY_STEPS:
        getattr(r, step).enabled = False
    if r.deconv.psf in ("auto", "moon"):
        r.deconv.psf = "gaussian"


# the fixed processing order (as in _render)
STEP_ORDER = (
    "background", "rgb_balance", "align", "denoise", "deconv", "wavelets", "dering", "levels",
    "local_contrast", "color", "moons", *FINISH_STEPS,
)  # fmt: skip


def build_psf(
    dc: Deconv, img: ops.F32, m: Measurement | None, source: Path | None = None
) -> tuple[Any, Any]:
    """The kernel for a Deconv step and a PsfInfo saying where it came from. A derotated image
    (``source`` with a derotation log) gets the moon PSF of its source stacks, weighted as they
    were stacked; otherwise the moon in the image itself. A moon/file PSF that cannot be made
    falls back to the Gaussian (the info's note says why)."""
    from derot.core.postprocess import psf as P

    note = ""
    if dc.psf in ("auto", "moon"):
        radius, seeing = int(dc.psf_radius), dc.sigma / 0.6
        stack_note = ""
        if source is not None and m is not None and P.derotation_log(source) is not None:
            # the measurement's scale may differ from the file's (scaled live previews)
            k, info = P.stacked_moon_psf(source, m, radius, seeing)
            if k is not None:
                return k, info
            stack_note = info.note
        k, info = P.moon_psf(img, m, radius, seeing_sigma=seeing)
        if k is not None:
            if stack_note:
                info.note = f"{stack_note}: moon in this image used"
            return k, info
        note = f"{stack_note or info.note}: Gaussian used"
        cands = info.candidates
    elif dc.psf == "file":
        k, info = P.file_psf(dc.psf_file, int(dc.psf_radius))
        if k is not None:
            return k, info
        note, cands = f"{info.note}: Gaussian used", []
    else:
        cands = []
    if dc.psf == "moffat":
        k = P.moffat(2.3548 * dc.sigma, dc.beta)
        info = P.PsfInfo("moffat")
    else:
        k = P.gaussian(dc.sigma)
        info = P.PsfInfo("gaussian")
    info.fwhm_px, info.ellipticity, info.angle_deg = (round(v, 3) for v in P.moments(k))
    info.radius_px = k.shape[0] // 2
    info.note, info.candidates = note, cands
    return k, info


def _deconvolve(
    dc: Deconv, img: ops.F32, m: Measurement | None, mask: ops.F32, source: Path | None = None
) -> ops.F32:
    from derot.core.postprocess.deconv import deconvolve

    if dc.method != "wiener" and dc.iterations <= 0:
        return img
    if dc.psf in ("gaussian", "moffat") and dc.sigma <= 0.2:
        return img
    k, _ = build_psf(dc, img, m, source)
    return deconvolve(img, k, dc.method, dc.iterations, dc.damping, dc.tv, dc.nsr, mask)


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
