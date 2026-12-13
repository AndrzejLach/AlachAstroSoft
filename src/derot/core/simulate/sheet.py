"""Pictures of a simulation next to its image (docs/design/simulation.md, step S2): the
simulation itself (16-bit TIFF + PNG), side by side, the image with the simulated outlines, a
half / half swipe, a two-frame blink animation, and ``.sim.json`` with what was used."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from derot import __version__
from derot.core.maps.sheet import ACCENT, BG, FAINT, INK, MUTED, font
from derot.core.simulate import SimOptions, SimResult

U8 = NDArray[np.uint8]
COMPARES = ("side", "overlay", "swipe", "blink")
OUT_DIR = "simulated"
SUFFIXES = ("_sim", "_compare_side", "_compare_overlay", "_compare_swipe", "_compare_blink")
# outline inks (RGB): limb ink, terminator accent, grid faint, CM accent, longitude 0 red,
# rings Arctic blue
INKS: dict[str, tuple[int, int, int]] = {
    "graticule": (120, 130, 138),
    "limb": INK,
    "terminator": ACCENT,
    "cm": ACCENT,
    "lon0": (235, 64, 52),
    "ring_edges": (142, 214, 255),
    "ring_shadow": (142, 214, 255),
}
WIDTHS = {
    "graticule": 1, "limb": 2, "terminator": 2, "cm": 1, "lon0": 2, "ring_edges": 1,
    "ring_shadow": 2,
}  # fmt: skip
# outline layers as the app names them -> the outline keys they draw
LAYERS: dict[str, tuple[str, ...]] = {
    "limb": ("limb",),
    "terminator": ("terminator",),
    "grid": ("graticule",),
    "cm": ("cm",),
    "lon0": ("lon0",),
    "rings": ("ring_edges", "ring_shadow"),
    "moons": ("moons", "shadows"),
}
DEFAULT_LAYERS = ("limb", "terminator", "grid", "lon0", "rings", "moons")
OUTLINES_ON = ("none", "image", "simulation", "both")


def display_levels(image: NDArray[Any]) -> tuple[float, float]:
    """Black / white of the image's display (as the app's previews: 1st / 99.95th percentile);
    the simulation is shown with the same levels, so brightness compares directly."""
    a = np.asarray(image, np.float64)
    return float(np.percentile(a, 1)), float(np.percentile(a, 99.95))


def to8(a: NDArray[Any], lo: float, hi: float) -> U8:
    """RGB (or grey) at the given levels, gamma 0.8 like the previews, as 8-bit RGB."""
    x = np.asarray(a, np.float64)
    if x.ndim == 3 and x.shape[2] == 1:
        x = x[..., 0]
    s = np.clip((x - lo) / max(hi - lo, 1e-9), 0, 1) ** 0.8 * 255
    out = np.round(s).astype(np.uint8)
    if out.ndim == 2:
        out = np.repeat(out[..., None], 3, axis=2)
    return np.ascontiguousarray(out)


def crop_box(
    res: SimResult, shape: tuple[int, ...], margin: float = 0.15
) -> tuple[int, int, int, int]:
    """Square (x0, y0, x1, y1) around the planet and its rings, clipped to the image."""
    h, w = shape[:2]
    a = np.maximum(res.alpha["disc"], res.alpha["rings"])
    ys, xs = np.nonzero(a > 0.01)
    if not len(xs):
        return 0, 0, w, h
    cx, cy = (xs.min() + xs.max()) / 2.0, (ys.min() + ys.max()) / 2.0
    half = max(xs.max() - xs.min(), ys.max() - ys.min()) / 2.0 * (1 + 2 * margin) + 4
    x0, y0 = max(0, int(cx - half)), max(0, int(cy - half))
    return x0, y0, min(w, math.ceil(cx + half) + 1), min(h, math.ceil(cy + half) + 1)


def draw_outlines(
    rgb: U8,
    outlines: dict[str, Any],
    scale: float = 1.0,
    labels: bool = True,
    layers: tuple[str, ...] | None = None,
) -> U8:
    """The simulated outlines on an 8-bit RGB picture (``scale``: picture px per image px;
    ``layers``: which of LAYERS, default DEFAULT_LAYERS)."""
    keys = {k for name in (layers or DEFAULT_LAYERS) for k in LAYERS.get(name, ())}
    img = Image.fromarray(rgb).convert("RGBA")
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for key in ("graticule", "ring_edges", "ring_shadow", "cm", "lon0", "terminator", "limb"):
        if key not in keys:
            continue
        alpha = 110 if key == "graticule" else 230
        for line in outlines.get(key, []):
            pts = [((x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5) for x, y in line]
            if len(pts) > 1:
                d.line(pts, fill=(*INKS[key], alpha), width=WIDTHS[key], joint="curve")
    f = font(13, "Medium")
    width = rgb.shape[1]
    for kind, ink in (("moons", INK), ("shadows", ACCENT)):
        if kind not in keys:
            continue
        for mo in outlines.get(kind, []):
            if kind == "moons" and not mo.get("front", True):
                continue
            x, y = (mo["x"] + 0.5) * scale - 0.5, (mo["y"] + 0.5) * scale - 0.5
            r = max(3.0, mo["r"] * scale + 2)
            if not (-r < x < width + r and -r < y < rgb.shape[0] + r):
                continue  # outside the picture
            d.ellipse((x - r, y - r, x + r, y + r), outline=(*ink, 230), width=1)
            if labels:
                name = mo["name"] + (" shadow" if kind == "shadows" else "")
                tw = d.textlength(name, font=f)
                below = kind == "shadows"  # moon above, its shadow below: labels never collide
                ty = y + r + 2 if below else y - r - 16
                tx = min(max(2.0, x - tw / 2), width - tw - 2)
                d.text((tx, ty), name, font=f, fill=(*ink, 230))
    # a copy: np.asarray of a Pillow image is read-only (the swipe line is drawn into it after)
    return np.array(Image.alpha_composite(img, layer).convert("RGB"), np.uint8)


def _sheet(panels: list[tuple[str, U8]], title: str, facts: str, footer: list[str]) -> U8:
    """Dark sheet: title, facts line, panels in a row with captions, footer and brand."""
    pad, gap = 24, 16
    ph = max(p.shape[0] for _, p in panels)
    pw = sum(p.shape[1] for _, p in panels) + gap * (len(panels) - 1)
    width = max(pw + 2 * pad, 560)
    top, cap, bottom = 70, 26, 22 + 18 * len(footer)
    sheet = Image.new("RGB", (width, top + cap + ph + bottom), BG)
    d = ImageDraw.Draw(sheet)
    planet, _, rest = title.partition("  ")
    d.text((pad, 34), planet, font=font(22, "SemiBold"), fill=ACCENT, anchor="ls")
    wp = d.textlength(planet, font=font(22, "SemiBold"))
    d.text((pad + wp, 34), "  " + rest, font=font(22, "Medium"), fill=INK, anchor="ls")
    d.text((pad, 58), facts, font=font(14), fill=MUTED, anchor="ls")
    x = pad + (width - 2 * pad - pw) // 2
    for caption, p in panels:
        d.text((x, top + 16), caption, font=font(14, "Medium"), fill=INK, anchor="ls")
        sheet.paste(Image.fromarray(p), (x, top + cap))
        x += p.shape[1] + gap
    y = top + cap + ph + 22
    for i, line in enumerate(footer):
        d.text((pad, y + 18 * i), line, font=font(12), fill=FAINT, anchor="ls")
    fb = font(13, "Medium")
    yb = y + 18 * (len(footer) - 1)
    d.text((width - pad, yb), "AstroSoft", font=fb, fill=ACCENT, anchor="rs")
    d.text((width - pad - d.textlength("AstroSoft", font=fb), yb), "Alach", font=fb,
           fill=(255, 255, 255), anchor="rs")  # fmt: skip
    return np.asarray(sheet, np.uint8)


def _fit(rgb: U8, size: int) -> tuple[U8, float]:
    s = size / max(rgb.shape[:2])
    interp = cv2.INTER_AREA if s < 1 else cv2.INTER_LANCZOS4
    out = cv2.resize(rgb, (round(rgb.shape[1] * s), round(rgb.shape[0] * s)), interpolation=interp)
    return np.asarray(out, np.uint8), s


def facts_line(f: dict[str, Any]) -> str:
    parts = [f"{f['time'][:19].replace('T', ' ')} UT", f"CM {f['system']} {f['cm']:.1f}°"]
    parts.append(f"P {f['pole_pa']:.2f}°  De {f['de']:+.2f}°  Ds {f['ds']:+.2f}°")
    if f.get("phase_angle", 0) > 0.5:
        parts.append(f"phase {f['phase_angle']:.1f}° ({100 * f['illuminated_fraction']:.1f} % lit)")
    if f.get("match") is not None:
        parts.append(f"match {f['match']:.3f}")
    return "  ·  ".join(parts)


def footer_lines(f: dict[str, Any]) -> list[str]:
    tex = Path(f["texture"]).name if f.get("texture") else "none (plain disc)"
    line = f"Surface: {tex}"
    if f.get("map_gap_days") is not None:
        line += f", {f['map_gap_days']:+.1f} days from the image"
    if f.get("lon_shift"):
        line += f", longitudes shifted {f['lon_shift']:+.1f}°"
    rings = f"  ·  Rings: {f['rings']}" if f.get("rings") not in (None, "off") else ""
    second = f"Limb darkening k {f['ld_k']:.2f} ({f['ld_k_source']})" + rings
    if f.get("blur_px"):
        second += f"  ·  blur {f['blur_px']:.2f} px"
    credit = [f"Map: {f['map_credit']}"] if f.get("map_credit") else []
    return [line, second, *credit, *[f"Note: {w}" for w in f.get("warnings", [])]]


def _json_safe(x: Any) -> Any:
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json_safe(v) for v in x]
    if isinstance(x, (np.floating, np.integer)):
        return _json_safe(x.item())
    return x


def write_simulation(
    res: SimResult,
    image_path: Path,
    image: NDArray[Any],
    out_dir: Path | None = None,
    compare: tuple[str, ...] = COMPARES,
    opts: SimOptions | None = None,
    panel: int = 520,
    outlines_on: str = "none",
    layers: tuple[str, ...] | None = None,
) -> list[Path]:
    """Write the simulation and the comparison pictures; returns the files written.
    ``outlines_on``: which pictures of side / swipe / blink get the outlines (the overlay
    always has them); ``layers``: which outlines (LAYERS names, default DEFAULT_LAYERS)."""
    from derot.core.postprocess.animate import write_animation

    bad = [c for c in compare if c not in COMPARES]
    if bad:
        raise ValueError(f"compare is any of {', '.join(COMPARES)}, not {', '.join(bad)}")
    if outlines_on not in OUTLINES_ON:
        raise ValueError(f"outlines_on is one of {', '.join(OUTLINES_ON)}")
    unknown = [x for x in (layers or ()) if x not in LAYERS]
    if unknown:
        raise ValueError(f"layers are any of {', '.join(LAYERS)}, not {', '.join(unknown)}")
    image_path = Path(image_path)
    out = out_dir or image_path.parent / OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    stem = image_path.stem
    files: list[Path] = []
    # the simulation itself, in the image's counts and bit depth
    data = np.asarray(image)
    top = 255 if data.dtype == np.uint8 else 65535
    sim = res.image if res.image.shape[2] > 1 or data.ndim == 2 else np.repeat(res.image, 3, 2)
    if sim.shape[:2] != data.shape[:2]:  # rendered bigger for zooming: files at the image's size
        small = cv2.resize(sim, data.shape[1::-1], interpolation=cv2.INTER_AREA)
        sim = np.asarray(small, np.float32).reshape(*data.shape[:2], -1)
    if data.ndim == 2:
        sim = sim.mean(axis=2)
    import tifffile

    tif = out / f"{stem}_sim.tif"
    dtype = np.uint8 if top == 255 else np.uint16
    tifffile.imwrite(tif, np.clip(np.round(sim), 0, top).astype(dtype))
    files.append(tif)
    lo, hi = display_levels(data)
    img8, sim8 = to8(data, lo, hi), to8(sim, lo, hi)
    png = out / f"{stem}_sim.png"
    cv2.imwrite(str(png), sim8[..., ::-1])
    files.append(png)
    x0, y0, x1, y1 = crop_box(res, data.shape)
    ci, cs = img8[y0:y1, x0:x1], sim8[y0:y1, x0:x1]
    f = res.facts
    title = f"{f['planet'].capitalize()}  {image_path.name}"
    head, foot = facts_line(f), footer_lines(f)
    shifted = _shift_outlines(res.outlines, x0, y0)
    on_img = outlines_on in ("image", "both")
    on_sim = outlines_on in ("simulation", "both")

    def lined(pic: U8, s: float, yes: bool) -> U8:
        return draw_outlines(pic, shifted, s, False, layers) if yes else pic

    if "side" in compare:
        a, sa = _fit(ci, panel)
        b, sb = _fit(cs, panel)
        a, b = lined(a, sa, on_img), lined(b, sb, on_sim)
        p = out / f"{stem}_compare_side.png"
        cv2.imwrite(str(p), _sheet([("Image", a), ("Simulation", b)], title, head, foot)[..., ::-1])
        files.append(p)
    if "overlay" in compare:
        big, s = _fit(ci, round(panel * 1.4))
        o = draw_outlines(big, shifted, s, True, layers)
        p = out / f"{stem}_compare_overlay.png"
        sheet = _sheet([("Image with the simulated outlines", o)], title, head, foot)
        cv2.imwrite(str(p), sheet[..., ::-1])
        files.append(p)
    if "swipe" in compare:
        sw = ci.copy()
        cut = round(res_centre_x(res) - x0)
        cut = min(max(cut, 0), sw.shape[1])
        sw[:, cut:] = cs[:, cut:]
        big, s = _fit(sw, round(panel * 1.4))
        big = lined(big, s, outlines_on != "none")
        xc = round(cut * s)
        big[:, max(0, xc - 1) : xc + 1] = ACCENT
        p = out / f"{stem}_compare_swipe.png"
        cv2.imwrite(str(p), _sheet([("Image  |  Simulation", big)], title, head, foot)[..., ::-1])
        files.append(p)
    if "blink" in compare:
        a, sa = _fit(ci, panel)
        b, sb = _fit(cs, panel)
        a, b = lined(a, sa, on_img), lined(b, sb, on_sim)
        files += write_animation(
            [a[..., ::-1].copy(), b[..., ::-1].copy()], out, f"{stem}_compare_blink", ("webp",), 1.5
        )
    meta = {
        "version": 1,
        "software": f"derot {__version__}",
        "image": image_path.name,
        "options": asdict(opts) if opts is not None else None,
        "facts": res.facts,
        "files": [p.name for p in files],
    }
    js = out / f"{stem}.sim.json"
    js.write_text(json.dumps(_json_safe(meta), indent=1))
    files.append(js)
    return files


def res_centre_x(res: SimResult) -> float:
    limb = np.asarray(res.outlines["limb"][0], np.float64)
    return float(limb[:, 0].mean())


def _shift_outlines(o: dict[str, Any], x0: int, y0: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in o.items():
        if k in ("moons", "shadows"):
            out[k] = [{**m, "x": m["x"] - x0, "y": m["y"] - y0} for m in v]
        else:
            out[k] = [[[x - x0, y - y0] for x, y in line] for line in v]
    return out


def is_simulation_output(path: Path) -> bool:
    """Files written here (never taken for images to simulate)."""
    return path.parent.name == OUT_DIR or any(path.stem.endswith(s) for s in SUFFIXES)


__all__ = [
    "COMPARES",
    "OUT_DIR",
    "crop_box",
    "display_levels",
    "draw_outlines",
    "images_to_simulate",
    "is_simulation_output",
    "to8",
    "write_simulation",
]


def images_to_simulate(paths: list[Path], source: str) -> list[Path]:
    """Image files given, and the images of folders given; of a raw + sharpened pair only the
    ``source`` twin (conv, raw or both). Our own outputs are never taken."""
    from derot.core.io.images import IMAGE_SUFFIXES
    from derot.core.io.pairs import conv_suffix, is_derived, pair_stacks

    out: list[Path] = []
    for p in paths:
        if p.is_file():
            out.append(p)
            continue
        found = sorted(
            f
            for f in p.iterdir()
            if f.suffix.lower() in IMAGE_SUFFIXES and not is_simulation_output(f)
        )
        stacks = [f for f in found if not is_derived(f)]
        for pr in pair_stacks(stacks, conv_suffix(p)).pairs:
            pick = {"conv": [pr.conv or pr.raw], "raw": [pr.raw or pr.conv]}.get(
                source, [pr.raw, pr.conv]
            )
            out += [x for x in pick if x is not None]
        out += [f for f in found if is_derived(f) and "_derot" in f.stem]  # derotated outputs
    return list(dict.fromkeys(out))
