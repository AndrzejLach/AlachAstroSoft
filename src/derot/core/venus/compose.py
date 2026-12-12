"""A colour image of Venus from UV and IR (docs/design/venus-uvir.md, V2).

1. Both filter sets are derotated to the same moment, frame size and image scale
   (``DerotateOptions.scale_px_per_arcsec``): the derotated discs then lie on top of each other
   by construction (unmirrored, pole up, centred, same radius). A sub-pixel nudge measured on
   the lit limb absorbs what the measurements leave (at most ``MAX_NUDGE_PX``; a larger one is
   not applied, with a note: the measurements are then trusted).
2. Each filter is set to the same levels: black = the sky, white = the 99.5th percentile of the
   disc, so the colour does not depend on how bright each stack came out.
3. The owner's mix (a Photoshop recipe: IR layer, UV layer at 50 % above it):
   R = IR, G = g_ir IR + (1 - g_ir) UV, B = UV, and the luminance from UV (``lum="uv"``): the
   colour's channel ratios are kept and its brightness Y = 0.2126 R + 0.7152 G + 0.0722 B is
   made equal to UV, so every detail comes from UV.

Sources: the newest processed version of each derotated image (``_proc``, ``_proc_v2`` ...)
when ``source="proc"``, else the derotation itself. Outputs in ``<folder>/compose/``:
``UV/`` and ``IR/`` (the derotations), ``<time>-Venus_UVIR.tif`` + PNG from the raw stacks and
``<time>-Venus_UVIR_preview.tif`` + PNG from the sharpened twins, ``compose.json``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import tifffile
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    FrameSelection,
    MeasuredImage,
    apply_selection,
    choose_frames,
    find_measured,
    output_name,
    parse_reference,
    preview_name,
    run_derotation,
    series_epochs,
)
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path

COMPOSE_DIR = "compose"
COMPOSE_LOG = "compose.json"
COMPOSE_VERSION = 1
MAX_NUDGE_PX = 1.0
LIT_LIMB = (
    0.35  # an angle's limb counts as lit when its rim (0.85-0.95 R) is this bright in both filters
)
WHITE_PCT = 99.5
OUT_WHITE = 0.92  # the planet's white point in the 16-bit output (headroom for highlights)
HALO_GREY_R = 1.15  # colour fades to grey between the limb and this radius
F32 = NDArray[np.float32]


@dataclass
class ComposeOptions:
    g_ir: float = 0.5  # IR share of green
    lum: str = "uv"  # "uv": brightness from UV | "none": the mix as it is
    source: str = "proc"  # "proc": newest processed version if any | "derot"
    ref: str = "mid"  # moment: mid, HH:MM[:SS], ISO time or an image name
    window_min: float | None = None  # only stacks within this span around the moment
    every_min: float | None = None  # a series: one image every N minutes (needs window_min)
    rederotate: bool = False  # derotate again even when the outputs exist
    halo_grey: bool = True  # glow beyond the limb in grey (IR's wider halo turned it orange)

    def check(self) -> None:
        if not 0.0 <= self.g_ir <= 1.0:
            raise ValueError(f"g_ir must be 0..1, not {self.g_ir}")
        if self.lum not in ("uv", "none"):
            raise ValueError(f"lum must be uv or none, not {self.lum!r}")
        if self.source not in ("proc", "derot"):
            raise ValueError(f"source must be proc or derot, not {self.source!r}")
        if self.every_min is not None and self.window_min is None:
            raise ValueError("a series (every) needs a window")


@dataclass
class ComposeResult:
    folder: Path
    outputs: list[Path] = field(default_factory=list)
    log: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


# --- where the filters are --------------------------------------------------------------------


def filter_dirs(folder: Path) -> tuple[Path, Path, Path]:
    """(UV folder, IR folder, output root) for a folder split by ``derot filters --write``
    (``filters/UV`` - its ``deghost/`` when cleaned - and ``filters/IR``), a ``filters/UV``
    folder, or a UV folder with an IR sibling (the owner's ``raw/uv`` + ``raw/ir``); an IR
    folder stands for its UV sibling."""
    from derot.core.venus import filters as fl
    from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG

    def cleaned(uv: Path) -> Path:
        return uv / DEGHOST_DIR if (uv / DEGHOST_DIR / DEGHOST_LOG).exists() else uv

    if (folder / fl.FILTERS_DIR / "UV").is_dir() and (folder / fl.FILTERS_DIR / "IR").is_dir():
        return cleaned(folder / fl.FILTERS_DIR / "UV"), folder / fl.FILTERS_DIR / "IR", folder
    uv = folder.parent if folder.name == DEGHOST_DIR else folder
    if fl.filter_from_folder(uv.name) == "IR":  # an IR folder: its UV sibling
        uv = fl.sibling_filter_dir(uv, "UV") or uv
    if fl.filter_from_folder(uv.name) == "UV":
        ir = fl.sibling_filter_dir(uv, "IR")
        if ir is not None:
            root = uv.parent.parent if uv.parent.name == fl.FILTERS_DIR else uv.parent
            return cleaned(uv), ir, root
    raise ValueError(
        f"{folder}: no UV and IR stacks found (tag them first: derot filters {folder} --write)"
    )


def ensure_measured(folder: Path, progress: Callable[[str], None] | None = None) -> list[str]:
    """Measure the stacks of ``folder`` that have no measurement yet (as ``derot night`` does)."""
    from derot.core.ephem.table import guess_planet
    from derot.core.measure.batch import measure_session
    from derot.core.measure.model import save_sidecar
    from derot.core.measure.pairing import pair_jobs, transfer_to_raw
    from derot.core.measure.session import SessionSettings
    from derot.core.venus.filters import stacks_in

    todo = [
        pr
        for pr in stacks_in(folder)
        if any(f is not None and not sidecar_path(f).exists() for f in (pr.raw, pr.conv))
    ]
    if not todo:
        return []
    jobs, bad = pair_jobs(todo, None, guess_planet)
    res = measure_session(jobs, SessionSettings.load(folder), progress=progress)
    notes = transfer_to_raw(res, todo)
    for p, m in res.measurements.items():
        save_sidecar(m, p)
    notes += [f"{p.name}: {why}" for p, why in {**bad, **res.failures}.items()]
    return notes


# --- one frame for both -----------------------------------------------------------------------


def px_per_arcsec(m: Measurement) -> float:
    d = float(m.ephemeris.get("eq_diameter_arcsec", 0.0))
    return 2.0 * m.eq_radius_px / d if d > 0 else 0.0


def shared_scale(images: list[MeasuredImage]) -> float:
    """The image scale both filter sets are derotated to: the median over all their stacks."""
    vals = [s for mi in images if (s := px_per_arcsec(mi.meas)) > 0]
    if not vals:
        raise ValueError("no measured image scale")
    return float(np.median(vals))


def epochs_for(
    uv: list[MeasuredImage], ir: list[MeasuredImage], opts: ComposeOptions
) -> list[Time]:
    """The moments to make. "mid" and series lie in the span both filters cover (when they
    overlap): UV and IR are often taken in turns, and a moment outside the UV run (the
    brightness) would derotate all of it one way."""
    both = sorted([*uv, *ir], key=lambda mi: mi.meas.time.jd)
    t0 = max(min(mi.meas.time.jd for mi in uv), min(mi.meas.time.jd for mi in ir))
    t1 = min(max(mi.meas.time.jd for mi in uv), max(mi.meas.time.jd for mi in ir))
    shared = [mi for mi in both if t0 <= mi.meas.time.jd <= t1] if t0 < t1 else []
    span = shared if len(shared) >= 2 else both
    if opts.every_min is not None and opts.window_min is not None:
        return series_epochs(span, opts.window_min, opts.every_min)
    if opts.ref in ("", "mid"):
        return [parse_reference("mid", span)]
    return [parse_reference(opts.ref, both)]


# --- levels, nudge, mix -----------------------------------------------------------------------


def disc_radius_map(m: Measurement, shape: tuple[int, ...]) -> F32:
    """Distance from the disc centre in equatorial radii, on a pole-up output (the polar axis
    vertical, stretched by the apparent flattening)."""
    h, w = shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    k = 1.0 - float(m.apparent_flattening or 0.0)
    out: F32 = (np.hypot(xx - m.center_x, (yy - m.center_y) / k) / m.eq_radius_px).astype(
        np.float32
    )
    return out


def mono(img: NDArray[Any]) -> F32:
    a = np.asarray(img, np.float32)
    return a.mean(axis=2).astype(np.float32) if a.ndim == 3 else a


def levels(img: NDArray[Any], r: F32, white_pct: float = WHITE_PCT) -> tuple[float, float]:
    """(black, white): the sky's median beyond 1.3 radii and the disc's ``white_pct`` within
    0.95 radii."""
    a = mono(img)
    sky = a[r > 1.3]
    disc = a[r < 0.95]
    black = float(np.median(sky)) if sky.size > 20 else float(np.percentile(a, 2))
    white = float(np.percentile(disc, white_pct)) if disc.size > 20 else float(a.max())
    return black, max(white, black + 1e-6)


def normalise(img: NDArray[Any], r: F32) -> tuple[F32, tuple[float, float]]:
    black, white = levels(img, r)
    out: F32 = ((mono(img) - black) / (white - black)).astype(np.float32)
    return out, (black, white)


def lit_limb(uv: F32, ir: F32, r: F32, bins: int = 90) -> NDArray[np.bool_]:
    """Pixels of the limb band (0.8-1.25 R) whose direction from the centre has a lit rim in
    both filters. The terminator is left out: it lies inside the disc at other phases, is
    softer in UV than in IR, and pulled the phase correlation by up to 1.2 px (2026-06-19)."""
    yy, xx = np.mgrid[0 : r.shape[0], 0 : r.shape[1]].astype(np.float32)
    m0 = r < 0.5
    cy, cx = (float(yy[m0].mean()), float(xx[m0].mean())) if m0.any() else (0.0, 0.0)
    ang = np.arctan2(yy - cy, xx - cx)
    k = ((ang + np.pi) / (2 * np.pi) * bins).astype(int) % bins
    rim = (r > 0.85) & (r < 0.95)
    lit = np.ones(bins, bool)
    for a in (uv, ir):
        tot = np.bincount(k[rim], a[rim], bins)
        n = np.maximum(np.bincount(k[rim], None, bins), 1)
        lit &= tot / n > LIT_LIMB
    out: NDArray[np.bool_] = lit[k] & (r > 0.8) & (r < 1.25)
    return out


def limb_shift(uv: F32, ir: F32, r: F32) -> tuple[float, float]:
    """Shift (dx, dy) that moves the IR image onto the UV image, from the lit limb: phase
    correlation of their gradient magnitudes near the disc edge, where the rim is lit in both
    (the disc interiors and the terminator differ between the filters, the lit edge does not)."""
    band = lit_limb(uv, ir, r)

    def edge(a: F32) -> F32:
        b = cv2.GaussianBlur(a, (0, 0), 1.0)
        g = np.hypot(cv2.Sobel(b, cv2.CV_32F, 1, 0), cv2.Sobel(b, cv2.CV_32F, 0, 1))
        return (g * band).astype(np.float32)

    win = cv2.createHanningWindow(uv.shape[::-1], cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(edge(ir), edge(uv), win)
    return float(dx), float(dy)


def shift(img: F32, dx: float, dy: float) -> F32:
    m = np.array([[1, 0, dx], [0, 1, dy]], np.float32)
    out: F32 = cv2.warpAffine(
        img, m, img.shape[::-1], flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    ).astype(np.float32)
    return out


def mix(
    uv: F32,
    ir: F32,
    g_ir: float = 0.5,
    lum: str = "uv",
    r: F32 | None = None,
) -> F32:
    """RGB (H x W x 3, linear, 1 = the planet's white) from normalised UV and IR.

    With ``lum="uv"`` the brightness is UV (colour = mix / its luminance Y, times UV). With
    ``r`` (radius map) the colour fades to grey from 1.0 to ``HALO_GREY_R`` radii: beyond the
    limb is only glow, and IR's wider halo turned it orange."""
    g = g_ir * ir + (1.0 - g_ir) * uv
    rgb = np.stack([ir, g, uv], axis=2).astype(np.float32)
    y = 0.2126 * ir + 0.7152 * g + 0.0722 * uv
    if lum == "uv":
        # far from the planet the colour is noise: fade it to grey (smoothly, 0.01-0.05)
        floor = 0.01
        ratio = uv / np.maximum(y, floor)
        t = _smooth((y - floor) / (4 * floor))[..., None]
        y = uv
        rgb = (t * rgb * ratio[..., None] + (1.0 - t) * y[..., None]).astype(np.float32)
    if r is not None:
        sat = (1.0 - _smooth((r - 1.0) / (HALO_GREY_R - 1.0)))[..., None]
        rgb = (y[..., None] + sat * (rgb - y[..., None])).astype(np.float32)
    return rgb


def _smooth(t: NDArray[Any]) -> F32:
    c = np.clip(t, 0.0, 1.0)
    out: F32 = (c * c * (3 - 2 * c)).astype(np.float32)
    return out


def to_rgb16(rgb: F32) -> NDArray[np.uint16]:
    out: NDArray[np.uint16] = np.clip(np.rint(rgb * OUT_WHITE * 65535.0), 0, 65535).astype(
        np.uint16
    )
    return out


# --- files ------------------------------------------------------------------------------------


def newest_processed(tif: Path) -> Path | None:
    """``<name>_proc.tif``, ``<name>_proc_v2.tif`` ...: the newest, or None."""
    stem = tif.stem
    cands = [
        p
        for p in tif.parent.glob(f"{stem}_proc*.tif")
        if re.fullmatch(re.escape(stem) + r"_proc(_v\d+)?", p.stem)
    ]
    return max(cands, key=lambda p: (p.stat().st_mtime, p.name)) if cands else None


def pick_source(tif: Path, source: str) -> Path:
    if source == "proc" and (p := newest_processed(tif)) is not None:
        return p
    return tif


def compose_pair(
    uv_path: Path, ir_path: Path, meas: Measurement, opts: ComposeOptions
) -> tuple[NDArray[np.uint16], dict[str, Any]]:
    """The colour image of one moment from a UV and an IR derotation in the same frame."""
    uv_raw = mono(tifffile.imread(uv_path))
    ir_raw = mono(tifffile.imread(ir_path))
    if uv_raw.shape != ir_raw.shape:
        raise ValueError(f"{uv_path.name} and {ir_path.name} differ in size")
    r = disc_radius_map(meas, uv_raw.shape)
    uv, uv_lv = normalise(uv_raw, r)
    ir, ir_lv = normalise(ir_raw, r)
    dx, dy = limb_shift(uv, ir, r)
    note = None
    if np.hypot(dx, dy) > MAX_NUDGE_PX:
        note = (
            f"{uv_path.stem}: the lit limbs of UV and IR look {np.hypot(dx, dy):.1f} px apart; "
            f"not nudged (more than {MAX_NUDGE_PX:g} px), the measurements are used as they are "
            "(a thin blue rim on the lit limb is normal: UV's limb is brighter and sharper)"
        )
        found = [round(dx, 3), round(dy, 3)]
        dx = dy = 0.0
    ir = shift(ir, dx, dy)
    disc = r < 0.9
    corr = float(np.corrcoef(uv[disc], ir[disc])[0, 1]) if disc.sum() > 20 else float("nan")
    rgb = mix(uv, ir, opts.g_ir, opts.lum, r if opts.halo_grey else None)
    log = {
        "uv": uv_path.name,
        "ir": ir_path.name,
        "nudge_px": [round(dx, 3), round(dy, 3)],
        "levels_uv": [round(v, 1) for v in uv_lv],
        "levels_ir": [round(v, 1) for v in ir_lv],
        "uv_ir_correlation": None if np.isnan(corr) else round(corr, 3),
    }
    if note:
        log["note"] = note
        log["limb_offset_px"] = found
    return to_rgb16(rgb), log


def _write_rgb(path: Path, rgb16: NDArray[np.uint16]) -> None:
    tifffile.imwrite(path, rgb16, photometric="rgb")
    cv2.imwrite(str(path.with_suffix(".png")), rgb16[..., ::-1])


def uvir_name(derot_name: str) -> str:
    """``2026-05-09-1850_2-Venus_derot.tif`` -> ``...-Venus_UVIR.tif`` (preview kept)."""
    return derot_name.replace("_derot", "_UVIR")


def _prefixed(say: Callable[[str], None], prefix: str) -> Callable[[str], None]:
    return lambda s: say(prefix + s)


def run_compose(
    folder: Path,
    opts: ComposeOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> ComposeResult:
    """Derotate UV and IR to shared moments and frame (when not done yet), then mix them."""
    opts = opts or ComposeOptions()
    opts.check()

    def say(msg: str) -> None:
        if progress:
            progress(msg)

    uv_dir, ir_dir, root = filter_dirs(folder)
    out = root / COMPOSE_DIR
    res = ComposeResult(out)
    for d in (uv_dir, ir_dir):
        res.notes += ensure_measured(d, _prefixed(say, f"measure {d.name}: "))
    sets: dict[str, list[MeasuredImage]] = {}
    for flt, d in (("UV", uv_dir), ("IR", ir_dir)):
        imgs, missing = find_measured([d])
        apply_selection(imgs, FrameSelection.load(d))
        sets[flt] = [mi for mi in imgs if mi.selected]
        if missing:
            res.notes.append(f"{flt}: {len(missing)} stacks without a measurement left out")
        if not sets[flt]:
            raise ValueError(f"{d}: no measured {flt} stacks")
    both = sets["UV"] + sets["IR"]
    if len({mi.meas.target for mi in both}) > 1:
        raise ValueError("the UV and IR stacks show different planets")
    scale = shared_scale(both)
    ref = min(sets["UV"], key=lambda mi: mi.meas.time.jd)
    size = ref.meas.image_size or tifffile.imread(ref.path).shape[1::-1]
    dopts = DerotateOptions(size=(int(size[0]), int(size[1])), scale_px_per_arcsec=scale)
    entries: list[dict[str, Any]] = []
    for epoch in epochs_for(sets["UV"], sets["IR"], opts):
        name = output_name(both[0].meas.target.value, epoch)
        derot: dict[str, dict[str, Path]] = {}
        for flt, imgs in sets.items():
            chosen = choose_frames(imgs, epoch, opts.window_min)
            if not chosen:
                raise ValueError(f"{epoch.utc.isot[:16]}: no {flt} stacks in the window")
            fdir = out / flt
            main, prev = fdir / name, fdir / preview_name(name)
            if opts.rederotate or not (main.exists() or prev.exists()):
                say(f"derotate {flt}: {len(chosen)} stacks to {epoch.utc.isot[11:19]} UT")
                r = run_derotation(chosen, epoch, dopts, fdir)
                res.notes += [f"{flt}: {w}" for w in r.warnings]
            derot[flt] = {k: p for k, p in (("raw", main), ("preview", prev)) if p.exists()}
        entry: dict[str, Any] = {"epoch": epoch.utc.isot, "outputs": {}}
        for kind in ("raw", "preview"):
            if kind not in derot["UV"] or kind not in derot["IR"]:
                continue
            uv_t, ir_t = derot["UV"][kind], derot["IR"][kind]
            meas = load_sidecar(sidecar_path(uv_t))
            uv_s, ir_s = pick_source(uv_t, opts.source), pick_source(ir_t, opts.source)
            say(f"mix {kind}: {uv_s.name} + {ir_s.name}")
            rgb16, log = compose_pair(uv_s, ir_s, meas, opts)
            target = out / uvir_name(uv_t.name)
            _write_rgb(target, rgb16)
            res.outputs.append(target)
            if "note" in log:
                res.notes.append(log["note"])
            entry["outputs"][target.name] = log
        entries.append(entry)
    res.log = {
        "version": COMPOSE_VERSION,
        "uv": str(uv_dir),
        "ir": str(ir_dir),
        "mix": {
            "R": "IR",
            "G": f"{opts.g_ir:g} IR + {1 - opts.g_ir:g} UV",
            "B": "UV",
            "L": "UV" if opts.lum == "uv" else "mix",
        },
        "source": opts.source,
        "px_per_arcsec": round(scale, 4),
        "size": [int(size[0]), int(size[1])],
        "stacks": {k: [mi.path.name for mi in v] for k, v in sets.items()},
        "moments": entries,
        "notes": res.notes,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / COMPOSE_LOG).write_text(json.dumps(res.log, indent=1))
    return res


__all__ = [
    "COMPOSE_DIR",
    "ComposeOptions",
    "ComposeResult",
    "compose_pair",
    "filter_dirs",
    "levels",
    "limb_shift",
    "mix",
    "run_compose",
]
