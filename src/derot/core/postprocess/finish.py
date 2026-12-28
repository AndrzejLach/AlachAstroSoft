"""The last touch (Process -> Finish, docs/design/finish.md): what people did in Lightroom.

Order: tone sliders and curve -> texture and clarity -> vibrance and colours -> frame (crop,
rotate, flip, resize) -> output sharpening. Everything works on the finished picture (0..1,
display values). Tone, curve, texture and clarity change the brightness only: colours keep their
ratios, black stays black. At 0 every operation returns the very same array.
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.interpolate import PchipInterpolator

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement
from derot.core.postprocess import ops

F32 = NDArray[np.float32]

# The recipe steps of the Finish tab. Auto never touches them.
FINISH_STEPS = ("finish_tone", "finish_detail", "finish_colour", "frame")
CURVE_X = (0.0, 0.25, 0.5, 0.75, 1.0)
COLOURS = ("Orange-red", "Yellow", "Green", "Blue")


@dataclass
class FinishTone:
    enabled: bool = False
    auto: bool = False  # never used: taste is not measured
    highlights: float = 0.0  # -1..1 each
    shadows: float = 0.0
    whites: float = 0.0
    blacks: float = 0.0
    curve_x: list[float] = field(default_factory=lambda: list(CURVE_X))
    curve_y: list[float] = field(default_factory=lambda: list(CURVE_X))


@dataclass
class FinishDetail:
    enabled: bool = False
    auto: bool = False
    texture: float = 0.0  # -1..1: small features
    clarity: float = 0.0  # -1..1: features of about 8 % of the planet's radius
    texture_px: float = 2.0  # size of "small", px


@dataclass
class FinishColour:
    enabled: bool = False
    auto: bool = False
    vibrance: float = 0.0  # -1..1
    hue: list[float] = field(default_factory=lambda: [0.0] * 4)  # degrees, one per COLOURS
    saturation: list[float] = field(default_factory=lambda: [0.0] * 4)  # -1..1
    brightness: list[float] = field(default_factory=lambda: [0.0] * 4)  # -1..1


@dataclass
class Frame:
    enabled: bool = False
    auto: bool = False
    crop: str = "original"  # original | 1:1 | 5:4 | 4:3 | 3:2 | 16:9 | 4:5 | 9:16
    space: float = 0.25  # empty space on each side, x the planet's width
    offset_x: float = 0.0  # the planet right of the middle, x the picture's width
    offset_y: float = 0.0  # the planet above the middle, x the picture's height
    orient: str = "as_is"  # as_is | north | axis
    rotate_deg: float = 0.0  # clockwise, after ``orient``
    flip: str = "none"  # none | horizontal | vertical
    scale: float = 1.0  # output size
    sharpen: float = 0.0  # output sharpening, 0..2


# --- tone -----------------------------------------------------------------------------------------


def tone_function(t: FinishTone, n: int = 4097) -> NDArray[np.float64]:
    """The tone sliders followed by the curve, as a table over 0..1. It never falls and starts
    at 0, so tones keep their order and black stays black."""
    x = np.linspace(0.0, 1.0, n)
    y = x
    if t.highlights or t.shadows or t.whites or t.blacks:
        kx = np.array([0.0, 0.08, 0.28, 0.5, 0.72, 0.92, 1.0])
        ky = kx + np.array(
            [
                0.0,
                # small enough that tones between two knots never merge into one flat grey
                0.05 * t.blacks + 0.035 * t.shadows,
                0.03 * t.blacks + 0.085 * t.shadows,
                0.02 * t.shadows + 0.02 * t.highlights,
                0.08 * t.highlights + 0.03 * t.whites,
                (0.03 if t.highlights > 0 else 0.07) * t.highlights + 0.05 * t.whites,
                0.10 * min(t.whites, 0.0) + 0.05 * min(t.highlights, 0.0),
            ]
        )
        ky = np.maximum.accumulate(np.clip(ky, 0.0, 1.0))
        y = np.clip(PchipInterpolator(kx, ky)(y), 0.0, 1.0)
    if not curve_is_straight(t):
        order = np.argsort(np.asarray(t.curve_x, dtype=float), kind="stable")
        cx = np.clip(np.asarray(t.curve_x, dtype=float)[order], 0.0, 1.0)
        cy = np.clip(np.asarray(t.curve_y, dtype=float)[order], 0.0, 1.0)
        cx = np.maximum.accumulate(cx + 1e-4 * np.arange(len(cx)))  # strictly rising
        cy[0] = 0.0
        cy = np.maximum.accumulate(cy)
        y = np.clip(PchipInterpolator(cx, cy)(np.clip(y, cx[0], cx[-1])), 0.0, 1.0)
    out: NDArray[np.float64] = np.maximum.accumulate(y)
    return out


def curve_is_straight(t: FinishTone) -> bool:
    return list(t.curve_x) == list(CURVE_X) and list(t.curve_y) == list(CURVE_X)


def _with_brightness(img: F32, lum: F32, new: F32) -> F32:
    """``img`` with brightness ``new``: colours keep their ratios; where a channel would pass
    white the colour is eased toward grey instead, so the brightness still arrives."""
    if img.ndim == 2:
        return np.clip(new, 0, 1).astype(np.float32)
    new = np.clip(new, 0, 1)
    out = img * (new / np.maximum(lum, 1e-5))[..., None]
    top = out.max(axis=2)
    over = top > 1.0
    if over.any():
        k = np.where(over, (1.0 - new) / np.maximum(top - new, 1e-6), 1.0)
        out = new[..., None] + (out - new[..., None]) * np.clip(k, 0, 1)[..., None]
    return np.clip(out, 0, 1).astype(np.float32)


def tone(img: F32, t: FinishTone) -> F32:
    if not (t.highlights or t.shadows or t.whites or t.blacks) and curve_is_straight(t):
        return img
    table = tone_function(t)
    lum = ops.luminance(img)
    new = np.interp(lum, np.linspace(0, 1, len(table)), table).astype(np.float32)
    return _with_brightness(img, lum, new)


# --- detail ---------------------------------------------------------------------------------------


def detail(
    img: F32, amount: float, fine_px: float, wide_px: float, mask: F32, fade: float = 2.0
) -> F32:
    """Features between ``fine_px`` and ``wide_px`` (blur widths) made stronger or softer
    (``amount`` < 0). Averages stay inside ``mask`` and the effect fades out over ``fade`` times
    the wide blur toward its edges, so the limb and the sky keep their profile (no rim)."""
    if amount == 0:
        return img
    lum = ops.luminance(img)
    wgt = np.clip(mask, 0.0, 1.0).astype(np.float32)

    def mean(sigma: float) -> F32:
        num = cv2.GaussianBlur(lum * wgt, (0, 0), sigma)
        den = cv2.GaussianBlur(wgt, (0, 0), sigma)
        return np.where(den > 1e-4, num / np.maximum(den, 1e-4), lum).astype(np.float32)

    band = (mean(fine_px) if fine_px > 0.3 else lum) - mean(wide_px)
    dist = cv2.distanceTransform((mask > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
    t = np.clip(dist / max(fade * wide_px, 1.0), 0.0, 1.0)
    change = amount * band * wgt * (t * t * (3 - 2 * t))
    # what gets brighter does so into the room left below white: bright zones keep their detail
    new = lum + np.where(change > 0, change * np.clip((1.0 - lum) / 0.35, 0.0, 1.0), change)
    return _with_brightness(img, lum, np.asarray(new, np.float32))


TEXTURE_GAIN = 1.5  # what 100 % means: the band's features x (1 + gain)
CLARITY_GAIN = 0.8


def planet_radius(img: F32, m: Measurement | None) -> float:
    fm = ops.active_fixed_mask()
    if fm is not None:
        return fm.radius_px
    if m is not None:
        return m.eq_radius_px
    return max(math.sqrt(float((ops.planet_mask(img) > 0.5).sum()) / math.pi), 4.0)


def details(img: F32, d: FinishDetail, m: Measurement | None) -> F32:
    out = img
    if d.clarity:
        r = 0.08 * planet_radius(img, m)
        gain = CLARITY_GAIN * d.clarity
        out = detail(out, gain, 0.0, max(r, 1.5), ops.surface_mask(img, m))
    if d.texture:
        s = max(d.texture_px, 0.5)
        gain = d.texture * (TEXTURE_GAIN if d.texture > 0 else 1.0)
        out = detail(out, gain, 0.4 * s, 1.5 * s, ops.planet_mask(img, m), 5.0)
    return out


# --- colour ---------------------------------------------------------------------------------------

# Lab hue (degrees) where each colour is fully itself; between two colours the weight passes
# smoothly from one to the other, so every hue belongs to its neighbours only.
_PLATEAUS = ((10.0, 72.0), (88.0, 108.0), (130.0, 200.0), (230.0, 320.0))


def _smooth(t: Any) -> Any:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def colour_weights(hue_deg: NDArray[Any]) -> list[NDArray[Any]]:
    """The share of each of COLOURS in a hue; they add up to 1."""
    n = len(_PLATEAUS)
    out = []
    for i, (lo, hi) in enumerate(_PLATEAUS):
        before, after = _PLATEAUS[i - 1][1], _PLATEAUS[(i + 1) % n][0]
        up, down = (lo - before) % 360.0, (after - hi) % 360.0
        h = (hue_deg - lo) % 360.0  # 0 at the start of the plateau
        width = hi - lo
        rise = _smooth((h - (360.0 - up)) / up)
        fall = 1.0 - _smooth((h - width) / down)
        out.append(np.where(h <= width, 1.0, np.where(h < width + down, fall, rise)))
    return out


def colour(img: F32, c: FinishColour) -> F32:
    """Vibrance (pale colours more than strong ones), then hue / saturation / brightness of each
    colour range. Greys and the dark sky are left alone."""
    if img.ndim != 3 or not (c.vibrance or any(c.hue) or any(c.saturation) or any(c.brightness)):
        return img
    lab = cv2.cvtColor(np.clip(img, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)
    li, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    lit = _smooth((li - 1.0) / 12.0)  # the sky's colour noise stays as it is
    if c.vibrance:
        chroma = np.hypot(a, b)
        pale = 1.0 - _smooth(chroma / 60.0)
        k = 1.0 + c.vibrance * 0.8 * (pale if c.vibrance > 0 else 0.4 + 0.6 * pale)
        a, b = a * k, b * k
    if any(c.hue) or any(c.saturation) or any(c.brightness):
        chroma = np.hypot(a, b)
        hue = np.degrees(np.arctan2(b, a)) % 360.0
        w = colour_weights(hue)
        real = chroma / (chroma + 2.0)  # a grey has no hue of its own
        turn = sum(wi * v for wi, v in zip(w, c.hue, strict=False))
        sat = sum(wi * v for wi, v in zip(w, c.saturation, strict=False))
        bri = sum(wi * v for wi, v in zip(w, c.brightness, strict=False))
        th = np.radians(hue + turn)
        chroma = chroma * np.maximum(1.0 + sat, 0.0)
        a = np.where(chroma > 0, chroma * np.cos(th), 0.0)
        b = np.where(chroma > 0, chroma * np.sin(th), 0.0)
        li = np.clip(li * (1.0 + 0.35 * bri * real), 0, 100)
    lab = np.stack([li, a, b], axis=-1).astype(np.float32)
    new = np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2RGB), 0, 1)
    return np.asarray(img + lit[..., None] * (new - img), dtype=np.float32)


def apply_finish(recipe: Any, img: F32, m: Measurement | None = None) -> F32:
    """Tone, detail and colour of a finished picture (the frame is separate: it changes the
    picture's size)."""
    out = img
    if recipe.finish_tone.enabled:
        out = tone(out, recipe.finish_tone)
    if recipe.finish_detail.enabled:
        out = details(out, recipe.finish_detail, m)
    if recipe.finish_colour.enabled:
        out = colour(out, recipe.finish_colour)
    return out


# --- frame ----------------------------------------------------------------------------------------

MAX_SIDE = 8192  # px


@dataclass
class FrameGeometry:
    """``matrix`` (2 x 3) takes source pixels to output pixels."""

    matrix: NDArray[np.float64]
    width: int
    height: int
    scale: float
    turn_deg: float  # counter-clockwise turn applied after the flip
    flip: str

    def outline(self) -> list[list[float]]:
        """The picture's corners in source pixels (top left first, clockwise)."""
        inv = cv2.invertAffineTransform(self.matrix)
        w, h = self.width - 0.5, self.height - 0.5
        c = np.array([[-0.5, -0.5, 1], [w, -0.5, 1], [w, h, 1], [-0.5, h, 1]])
        return [[float(v) for v in inv @ p] for p in c]


def _ratio(crop: str) -> float | None:
    if crop == "original":
        return None
    try:
        a, b = crop.split(":")
        return float(a) / float(b)
    except (ValueError, ZeroDivisionError) as e:
        raise ValueError(f"crop {crop!r}: use original or a ratio such as 4:3") from e


def flipped_angle(deg: float, flip: str) -> float:
    """A direction's angle (counter-clockwise from up) after a flip."""
    return -deg if flip == "horizontal" else 180.0 - deg if flip == "vertical" else deg


def _extent(
    img: F32, m: Measurement | None
) -> tuple[NDArray[np.float64], tuple[float, float] | None]:
    """Points around the planet (Saturn: and its rings) and its centre, in source pixels."""
    h, w = img.shape[:2]
    if m is not None:
        pts = m.limb_polygon(180)
        if m.target is Planet.SATURN:
            from derot.core.ephem.geometry import planet_geometry
            from derot.core.ephem.rings import saturn_rings

            rg = saturn_rings(planet_geometry(Planet.SATURN, m.time))
            a = rg.edges[-1].semi_major_radii
            b = a * abs(math.sin(math.radians(rg.b_earth_deg)))
            t = np.linspace(0, 2 * math.pi, 180, endpoint=False)
            x, y = m.planet_to_image(a * np.cos(t), b * np.sin(t))
            pts = np.vstack([pts, np.stack([x, y], axis=1)])
        return pts, (m.center_x, m.center_y)
    ys, xs = np.nonzero(ops.planet_mask(img) > 0.5)
    if len(xs) < 16:
        full = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=float)
        return full, None
    pts = np.stack([xs, ys], axis=1).astype(float)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    box = np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]], dtype=float)
    return box, (float(lo[0] + hi[0]) / 2, float(lo[1] + hi[1]) / 2)


def frame_geometry(f: Frame, img: F32, m: Measurement | None = None) -> FrameGeometry:
    h, w = img.shape[:2]
    ratio = _ratio(f.crop)
    turn = 0.0
    if m is not None and f.orient == "north":
        turn = -flipped_angle(m.rotation_deg, f.flip)
    elif m is not None and f.orient == "axis":
        turn = -flipped_angle(m.axis_angle_deg, f.flip)
    turn = (turn - f.rotate_deg + 180.0) % 360.0 - 180.0
    fl = np.diag([-1.0 if f.flip == "horizontal" else 1.0, -1.0 if f.flip == "vertical" else 1.0])
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    lin = np.array([[c, s], [-s, c]]) @ fl  # counter-clockwise on screen (y down)
    centre = np.array([(w - 1) / 2, (h - 1) / 2])
    if ratio is None:
        size = np.array([h, w] if abs(s) > abs(c) else [w, h], dtype=float)
    else:
        pts, mid = _extent(img, m)
        if mid is not None:
            centre = np.array(mid)
        half = np.abs((pts - centre) @ lin.T).max(axis=0) + 0.5
        need = 2 * half + 2 * f.space * 2 * half.max()
        bh = max(need[1], need[0] / ratio)
        size = np.array([bh * ratio, bh])
    scale = min(max(f.scale, 0.05), MAX_SIDE / max(float(size.max()), 1.0))
    out_w, out_h = (max(2, round(v * scale)) for v in size)
    if ratio is not None:  # even sizes: animations and the web like them
        out_w, out_h = out_w + out_w % 2, out_h + out_h % 2
    target = np.array([(out_w - 1) / 2, (out_h - 1) / 2])
    if ratio is not None:
        target = target + np.array([f.offset_x * out_w, -f.offset_y * out_h])
    mat = np.zeros((2, 3))
    mat[:, :2] = scale * lin
    mat[:, 2] = target - scale * lin @ centre
    return FrameGeometry(mat, out_w, out_h, scale, turn, f.flip)


def framed_measurement(m: Measurement, g: FrameGeometry) -> Measurement:
    """Where the planet is, and which way north points, in the framed picture."""
    out = copy.deepcopy(m)
    x, y = g.matrix @ np.array([m.center_x, m.center_y, 1.0])
    out.center_x, out.center_y = float(x), float(y)
    out.eq_radius_px = m.eq_radius_px * g.scale
    out.rotation_deg = (flipped_angle(m.rotation_deg, g.flip) + g.turn_deg) % 360.0
    out.mirrored = m.mirrored != (g.flip != "none")
    out.image_size = (g.width, g.height)
    out.fit.pop("rgb_shift", None)  # measured on the source's channels
    for k in ("seeing_sigma_px", "free_radius_px"):
        if isinstance(out.fit.get(k), (int, float)):
            out.fit[k] = float(out.fit[k]) * g.scale
    out.measured_on = out.pair = None
    return out


def apply_frame(
    f: Frame, img: F32, m: Measurement | None = None, source: F32 | None = None
) -> tuple[F32, Measurement | None, FrameGeometry]:
    """Crop, turn, flip and resize in one resampling, then sharpen for the output size.
    ``source``: the picture before processing. Without a measurement the planet is looked for
    there, so the crop does not depend on the processing (and matches the drawn outline)."""
    g = frame_geometry(f, img if source is None else source, m)
    h, w = img.shape[:2]
    same = (g.width, g.height) == (w, h) and np.allclose(g.matrix, np.eye(2, 3), atol=1e-9)
    out, om = img, m
    if not same:
        src: NDArray[Any] = img
        if g.scale < 1:  # nothing finer than the new pixels may survive
            src = cv2.GaussianBlur(img, (0, 0), 0.5 * math.sqrt(1 / g.scale**2 - 1) + 1e-3)
        edge = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]])
        sky = np.atleast_1d(np.median(edge, axis=0)).astype(float)
        warped = cv2.warpAffine(
            src, g.matrix, (g.width, g.height), flags=cv2.INTER_LANCZOS4,
            borderMode=cv2.BORDER_CONSTANT, borderValue=[float(v) for v in sky],
        )  # fmt: skip
        out = np.clip(warped, 0, 1).astype(np.float32)
        om = framed_measurement(m, g) if m is not None else None
    return output_sharpen(out, f.sharpen, om), om, g


def output_sharpen(img: F32, amount: float, m: Measurement | None = None) -> F32:
    """A light unsharp mask at the final size, on the planet only (nothing at the limb or in
    the sky)."""
    if amount <= 0:
        return img
    lum = ops.luminance(img)
    mask = ops.planet_mask(img, m, inner=True, fade_px=4.0)
    new = lum + amount * (lum - cv2.GaussianBlur(lum, (0, 0), 0.9)) * mask
    return _with_brightness(img, lum, np.asarray(new, np.float32))


# --- finish presets -------------------------------------------------------------------------------


def presets_dir() -> Path:
    from derot.core.appdirs import support_dir

    return support_dir() / "FinishPresets"


def _preset_path(name: str) -> Path:
    clean = name.strip()
    if not clean or clean.startswith(".") or any(c in clean for c in "/\\:\0"):
        raise ValueError(f"not a preset name: {name!r}")
    return presets_dir() / f"{clean}.json"


def list_presets() -> list[str]:
    d = presets_dir()
    return sorted((f.stem for f in d.glob("*.json")), key=str.lower) if d.is_dir() else []


def save_preset(name: str, recipe: dict[str, Any]) -> Path:
    p = _preset_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    steps = {k: recipe[k] for k in FINISH_STEPS if k in recipe}
    p.write_text(json.dumps({"name": p.stem, "finish": True, **steps}, indent=1))
    return p


def load_preset(name: str) -> dict[str, Any]:
    """The finish steps of a saved preset, or of a preset or recipe file given by its path."""
    p = Path(name).expanduser()
    if p.suffix.lower() != ".json":
        p = _preset_path(name)
    if not p.is_file():
        raise ValueError(f"no finish preset {name!r} (saved: {', '.join(list_presets()) or '-'})")
    d = json.loads(p.read_text())
    return {k: d[k] for k in FINISH_STEPS if isinstance(d.get(k), dict)}


def remove_preset(name: str) -> None:
    _preset_path(name).unlink(missing_ok=True)
