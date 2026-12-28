"""Load measured frames of a session and choose which frames go into each derotated image."""

from __future__ import annotations

import itertools
import json
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time, TimeDelta

from derot.core.derotate.engine import (
    Calibration,
    DerotateOptions,
    DerotateResult,
    DerotationPlan,
    plan_derotation,
    render,
    to_uint16,
)
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.pairs import conv_suffix, pair_stacks
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.measure.session import is_winjupos_derotated


@dataclass
class MeasuredImage:
    """One measured stack - or a raw + sharpened pair sharing one measurement. ``path`` is the
    primary file (raw if present); ``raw``/``conv`` are set when known."""

    path: Path
    meas: Measurement
    selected: bool = True
    why: str = ""  # reason a frame is left out (or "included by you")
    raw: Path | None = None
    conv: Path | None = None

    def __post_init__(self) -> None:
        if self.raw is None and self.conv is None:
            self.raw = self.path  # a plain stack counts as raw (the main output)

    @property
    def measured_path(self) -> Path:
        return self.conv or self.path

    @property
    def badge(self) -> str:
        if self.raw and self.conv:
            return "raw + conv"
        return "conv only" if self.conv else "raw only"

    @property
    def tag(self) -> str:
        """Short frame name: the HHMM_T time code if present, else the file stem."""
        m = re.search(r"\d{4}-\d{2}-\d{2}-(\d{4}[_.]?\d)", self.path.name)
        return m.group(1).replace(".", "_") if m else self.path.stem


@dataclass
class FrameSelection:
    """Which frames go into derotation. Stored in the folder's derot.toml under [derotate]."""

    exclude: list[str] = field(default_factory=list)  # frame tags or name parts you left out
    include: list[str] = field(default_factory=list)  # frames you forced in (beat the auto rule)
    min_sharpness: float = 0.5  # auto: leave out frames below this share of the best frame
    drop_flagged: bool = True  # auto: leave out frames Measure flagged for review

    @classmethod
    def load(cls, folder: Path) -> FrameSelection:
        f = folder / "derot.toml"
        if not f.exists():
            return cls()
        with f.open("rb") as fh:
            raw = tomllib.load(fh).get("derotate", {})
        return cls(
            exclude=list(raw.get("exclude", [])),
            include=list(raw.get("include", [])),
            min_sharpness=float(raw.get("min_sharpness", 0.5)),
            drop_flagged=bool(raw.get("drop_flagged", True)),
        )

    def save(self, folder: Path) -> Path:
        """Write [derotate] into derot.toml, keeping everything else in the file."""
        f = folder / "derot.toml"
        data: dict[str, Any] = {}
        if f.exists():
            with f.open("rb") as fh:
                data = tomllib.load(fh)
        data["derotate"] = {
            "exclude": sorted(set(self.exclude)),
            "include": sorted(set(self.include)),
            "min_sharpness": self.min_sharpness,
            "drop_flagged": self.drop_flagged,
        }
        f.write_text(_dump_toml(data))
        return f


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def _dump_toml(data: dict[str, Any]) -> str:
    lines = [f"{k} = {_toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for k, v in data.items():
        if isinstance(v, dict):
            lines += ["", f"[{k}]"] + [f"{kk} = {_toml_value(vv)}" for kk, vv in v.items()]
    return "\n".join(lines).lstrip() + "\n"


def _matches(mi: MeasuredImage, keys: list[str]) -> bool:
    return any(k and (k == mi.tag or k in mi.path.name) for k in keys)


def apply_selection(images: list[MeasuredImage], sel: FrameSelection) -> None:
    """Mark each frame selected or not (your include/exclude lists win over the auto rule).
    Frames without a sharpness score get one computed here."""
    from derot.core.measure.sharpness import METRIC_VERSION, sharpness

    missing = [
        mi
        for mi in images
        if "sharpness_raw" not in mi.meas.fit
        or (mi.meas.fit.get("sharpness_v") != METRIC_VERSION and mi.measured_path.exists())
    ]
    for mi in missing:
        data = read_image(mi.measured_path).data
        mi.meas.fit["sharpness_raw"] = sharpness(data, mi.meas)
        mi.meas.fit["sharpness_v"] = METRIC_VERSION
        if "rgb_shift" not in mi.meas.fit:
            from derot.core.measure.batch import store_rgb_shift

            store_rgb_shift(mi.meas, data)
    best = max((float(mi.meas.fit["sharpness_raw"]) for mi in images), default=0.0)
    for mi in images:
        rel = float(mi.meas.fit["sharpness_raw"]) / best if best > 0 else 0.0
        mi.meas.fit["sharpness"] = round(rel, 3)
        q = mi.meas.quality if mi.meas.quality is not None else 0.7
        mi.meas.fit["weight"] = round(q * rel, 4)
        if _matches(mi, sel.include):
            mi.selected, mi.why = True, "included by you"
        elif _matches(mi, sel.exclude):
            mi.selected, mi.why = False, "left out by you"
        elif sel.drop_flagged and mi.meas.needs_review:
            mi.selected, mi.why = False, "flagged in Measure"
        elif rel < sel.min_sharpness:
            mi.selected, mi.why = False, f"sharpness {rel:.0%} of best"
        else:
            mi.selected, mi.why = True, ""


def find_measured(
    paths: list[Path],
    sidecar_dir: Path | None = None,
    suffix: str | None = None,
    notes: list[str] | None = None,
) -> tuple[list[MeasuredImage], list[Path]]:
    """Measured stacks (sidecar next to them or in sidecar_dir); returns (found, missing).
    Raw stacks and their sharpened twins become one MeasuredImage (the twin's measurement wins).
    WinJUPOS derotated outputs and our own outputs are ignored; pairing notes go to ``notes``."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES)
        else:
            files.append(p)
    files = [f for f in files if not is_winjupos_derotated(f)]
    if not files:
        return [], []
    pairing = pair_stacks(files, conv_suffix(files[0].parent, suffix))
    if notes is not None:
        notes.extend(pairing.notes)

    def sidecar_of(f: Path | None) -> Path | None:
        if f is None:
            return None
        sc = (sidecar_dir / sidecar_path(f).name) if sidecar_dir else sidecar_path(f)
        return sc if sc.exists() else None

    found, missing = [], []
    for pr in pairing.pairs:
        sc = sidecar_of(pr.conv) or sidecar_of(pr.raw)
        if sc is None:
            missing.append(pr.primary)
            continue
        m = load_sidecar(sc)
        if m.method == "derotated":
            continue
        if pr.raw is not None:
            m.image = pr.raw.name  # the measurement applies to both files of the pair
        found.append(MeasuredImage(pr.primary, m, raw=pr.raw, conv=pr.conv))
    found.sort(key=lambda mi: mi.meas.time.jd)
    return found, missing


_HHMM = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?$")


def parse_reference(text: str, images: list[MeasuredImage]) -> Time:
    """'mid' (default), an ISO time, 'HH:MM[:SS]' on the session's date, or an image name."""
    times = [mi.meas.time for mi in images]
    if text in ("", "mid"):
        return times[0] + (times[-1] - times[0]) / 2
    m = _HHMM.match(text)
    if m:
        day = times[len(times) // 2].to_datetime(timezone=UTC).date()
        sec = float(m.group(3) or 0)
        dt = datetime(
            day.year, day.month, day.day, int(m.group(1)), int(m.group(2)), tzinfo=UTC
        ) + timedelta(seconds=sec)
        return Time(dt, scale="utc")
    for mi in images:
        if text in mi.path.name:
            return mi.meas.time
    return Time(text, scale="utc")


def choose_frames(
    images: list[MeasuredImage],
    epoch: Time,
    window_min: float | None = None,
    count: int | None = None,
) -> list[MeasuredImage]:
    images = [mi for mi in images if mi.selected]
    if not images:
        return []
    dts = np.array([abs((mi.meas.time - epoch).sec) / 60.0 for mi in images])
    order = np.argsort(dts)
    chosen = [images[i] for i in order]
    if window_min is not None:
        chosen = [mi for mi, d in zip(chosen, dts[order], strict=True) if d <= window_min / 2]
    if count is not None:
        chosen = chosen[:count]
    return sorted(chosen, key=lambda mi: mi.meas.time.jd)


def session_size(images: list[MeasuredImage]) -> tuple[int, int] | None:
    """The (width, height) most of a session's stacks have. Every output of a session gets it
    (corrected view: the planet is centred), so a series, rolling batches and their animation
    share one size even when a few stacks were cropped differently (each output used to take
    its reference stack's size: 480x2552 and 1096x1936 outputs among 480x480 ones)."""
    from collections import Counter

    sizes = Counter(
        tuple(mi.meas.image_size) for mi in images if min(mi.meas.image_size or (0, 0)) > 0
    )
    if not sizes:
        return None
    (w, h), _ = sizes.most_common(1)[0]
    return int(w), int(h)


def one_size(opts: DerotateOptions, images: list[MeasuredImage]) -> DerotateOptions:
    """``opts`` with the session's common output size (unless a size is set or the view keeps
    the reference frame's own framing)."""
    if opts.size is None and opts.view != "captured":
        opts.size = session_size(images)
    return opts


def series_epochs(images: list[MeasuredImage], window_min: float, every_min: float) -> list[Time]:
    t0, t1 = images[0].meas.time, images[-1].meas.time
    span = (t1 - t0).sec / 60.0
    if span <= window_min:
        return [t0 + (t1 - t0) / 2]
    n = int((span - window_min) // every_min) + 1
    return [t0 + TimeDelta((window_min / 2 + i * every_min) * 60.0, format="sec") for i in range(n)]


def output_name(planet: str, epoch: Time) -> str:
    """WinJUPOS-style name, so the time parses back: 2026-11-08-2045_8-Saturn_derot.tif"""
    dt = epoch.to_datetime(timezone=UTC)
    tenth = round((dt.second + dt.microsecond / 1e6) / 6.0)
    if tenth == 10:  # round up into the next minute
        dt = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        tenth = 0
    return f"{dt:%Y-%m-%d-%H%M}_{tenth}-{planet.capitalize()}_derot.tif"


OUTPUTS = ("raw", "preview")
PREVIEW_SUFFIX = "_derot_preview.tif"


@dataclass
class DerotationOutputs:
    main: Path | None = None  # from raw stacks: for final processing
    preview: Path | None = None  # from sharpened stacks: a quick look
    main_result: DerotateResult | None = None
    preview_result: DerotateResult | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def path(self) -> Path:
        p = self.main or self.preview
        assert p is not None
        return p

    @property
    def result(self) -> DerotateResult:
        r = self.main_result or self.preview_result
        assert r is not None
        return r

    @property
    def paths(self) -> list[Path]:
        return [p for p in (self.main, self.preview) if p is not None]


def parse_outputs(text: str | None) -> tuple[str, ...]:
    if not text:
        return OUTPUTS
    out = tuple(x.strip().lower() for x in text.split(",") if x.strip())
    bad = [x for x in out if x not in OUTPUTS]
    if bad or not out:
        raise ValueError(f"--outputs takes raw, preview or both, not {text!r}")
    return out


def orientation_warning(ms: list[Measurement]) -> str | None:
    """Stacks measured without a known orientation: north may be 180 degrees off, and then the
    rotation correction runs backwards (twice the smear instead of none)."""
    unknown = [m for m in ms if m.fit.get("orientation_known") is False]
    if not unknown:
        return None
    return (
        f"orientation unknown for {len(unknown)} of {len(ms)} stacks: the rotation may be "
        "corrected the wrong way. Measure the night again, or set mirrored and rotation_deg "
        "in derot.toml"
    )


def preview_name(main_name: str) -> str:
    return main_name.removesuffix("_derot.tif") + PREVIEW_SUFFIX


def write_png(tif: Path) -> Path:
    import cv2
    import tifffile

    data = tifffile.imread(tif)
    if data.ndim == 3:
        data = data[..., ::-1]
    png = tif.with_suffix(".png")
    cv2.imwrite(str(png), data)
    return png


def _write(res: DerotateResult, like: Any, path: Path) -> None:
    import tifffile

    data = to_uint16(res.image, like)
    tifffile.imwrite(path, data, photometric="rgb" if data.ndim == 3 else "minisblack")
    res.measurement.image = path.name
    save_sidecar(res.measurement, path)
    path.with_name(path.name + ".derot-log.json").write_text(json.dumps(res.log, indent=1))


@dataclass
class Derotated:
    """In-memory results of one derotation epoch: 'raw' (main) and/or 'preview'."""

    results: dict[str, DerotateResult] = field(default_factory=dict)
    like: dict[str, Any] = field(default_factory=dict)  # a source image per kind (dtype)
    warnings: list[str] = field(default_factory=list)


def derotate_outputs(
    chosen: list[MeasuredImage],
    epoch: Time,
    opts: DerotateOptions,
    outputs: tuple[str, ...] = OUTPUTS,
    progress: Callable[[str], None] | None = None,
    load: Callable[[Path], Any] | None = None,
) -> Derotated:
    """Derotate the raw stacks (main) and their sharpened twins (preview) with ONE plan: same
    measurements, reference frame, weights, moons and rings, limb darkening and brightness
    gains (fitted on the raw stacks). No sharpening happens here; the preview is sharp only
    because its inputs are."""
    base_load = load or (lambda p: read_image(p).data)
    out = Derotated()
    shifts_used: dict[str, list[list[float]]] = {}

    def shifts_for(mi: MeasuredImage) -> list[list[float]] | None:
        sh = mi.meas.fit.get("rgb_shift")
        if sh is None:  # older sidecars: measure on the measured (sharpened) image now
            from derot.core.measure.batch import store_rgb_shift

            store_rgb_shift(mi.meas, base_load(mi.measured_path))
            sh = mi.meas.fit.get("rgb_shift")
        return [list(map(float, s)) for s in sh] if sh else None

    smooth: dict[str, list[list[float]] | None] = {}

    def smoothed_for(mi: MeasuredImage) -> list[list[float]] | None:
        """Running median over the chosen frames: dispersion changes slowly, one soft
        frame's own measurement can be off by pixels."""
        if not smooth:
            from derot.core.analysis.rgb import running_median_shifts

            t0 = chosen[0].meas.time
            vals = running_median_shifts(
                [float((c.meas.time - t0).sec) for c in chosen], [shifts_for(c) for c in chosen]
            )
            smooth.update({c.tag: v for c, v in zip(chosen, vals, strict=True)})
        return smooth.get(mi.tag)

    def load_for(mi: MeasuredImage, path: Path) -> Any:
        data = base_load(path)
        if not opts.align_rgb or data.ndim != 3:
            return data
        sh = smoothed_for(mi)
        if not sh:
            return data
        from derot.core.postprocess.ops import align_stack

        shifts_used[mi.tag] = sh
        return align_stack(data, sh)

    want_raw, want_prev = "raw" in outputs, "preview" in outputs
    if w := orientation_warning([mi.meas for mi in chosen]):
        out.warnings.append(w)
    raws = [mi for mi in chosen if mi.raw is not None]
    convs = [mi for mi in chosen if mi.conv is not None]
    if want_raw and not raws:
        out.warnings.append("main output missing: no raw (unsharpened) stacks, preview only")
        want_raw, want_prev = False, bool(convs)
    if want_prev and not convs:
        if not want_raw:
            out.warnings.append("no sharpened stacks to preview: main output instead")
            want_raw = bool(raws)
        want_prev = False
    if want_raw and len(raws) < len(chosen):
        out.warnings.append(f"main output from {len(raws)} of {len(chosen)} frames (raw missing)")
    if want_prev and len(convs) < len(chosen):
        out.warnings.append(f"preview from {len(convs)} of {len(chosen)} frames (conv missing)")
    if not (want_raw or want_prev):
        raise ValueError("nothing to derotate")

    def plan_for(items: list[MeasuredImage], datas: list[Any]) -> DerotationPlan:
        return plan_derotation(
            [mi.meas for mi in items],
            [(int(d.shape[0]), int(d.shape[1])) for d in datas],
            epoch,
            opts,
            [mi.path.name for mi in items],
        )

    raw_data = [load_for(mi, mi.raw) for mi in raws if mi.raw is not None] if want_raw else []
    conv_data = [load_for(mi, mi.conv) for mi in convs if mi.conv is not None] if want_prev else []
    calib: Calibration | None = None
    plan: DerotationPlan | None = None
    if want_raw:
        plan = plan_for(raws, raw_data)
        out.results["raw"], calib = render(plan, raw_data, progress=progress)
        out.like["raw"] = raw_data[0]
    if want_prev:
        if plan is None or len(raws) != len(convs):  # another frame set: its own geometry
            plan, calib = plan_for(convs, conv_data), None
        out.results["preview"], _ = render(plan, conv_data, calib)
        out.like["preview"] = conv_data[0]
    for res in out.results.values():
        res.log["rgb_aligned"] = bool(opts.align_rgb)
        res.log["rgb_shifts"] = shifts_used
    return out


def run_derotation(
    chosen: list[MeasuredImage],
    epoch: Time,
    opts: DerotateOptions,
    out_dir: Path,
    progress: Callable[[str], None] | None = None,
    outputs: tuple[str, ...] = OUTPUTS,
    load: Callable[[Path], Any] | None = None,
    preview_dir: Path | None = None,
    png: bool = True,
) -> DerotationOutputs:
    """derotate_outputs + write: <time>-<Planet>_derot.tif (raw) and
    <time>-<Planet>_derot_preview.tif with a PNG next to it (sharpened twins). The preview
    goes to ``preview_dir`` when given (rolling: raw/ and conv/ folders), without the PNG
    when ``png`` is False."""
    d = derotate_outputs(chosen, epoch, opts, outputs, progress, load)
    out = DerotationOutputs(warnings=d.warnings)
    main_name = output_name(chosen[0].meas.target.value, epoch)
    if "raw" in d.results:
        out_dir.mkdir(parents=True, exist_ok=True)
        out.main = out_dir / main_name
        _write(d.results["raw"], d.like["raw"], out.main)
        out.main_result = d.results["raw"]
    if "preview" in d.results:
        pdir = preview_dir or out_dir
        pdir.mkdir(parents=True, exist_ok=True)
        out.preview = pdir / preview_name(main_name)
        _write(d.results["preview"], d.like["preview"], out.preview)
        if png:
            write_png(out.preview)
        out.preview_result = d.results["preview"]
    return out


# --- rolling batches (for animations) ------------------------------------------------------------

ROLLING_RAW_DIR = "raw"  # derotated raw stacks of every batch
ROLLING_CONV_DIR = "conv"  # derotated sharpened (_conv) stacks of every batch


ROLLING_GAP_MIN = 60.0  # stacks further apart than this are on different nights (or sessions)


def rolling_batches(
    images: list[MeasuredImage], size: int, step: int = 1
) -> list[list[MeasuredImage]]:
    """Consecutive batches of the selected frames in time order: with size 5 and step 1,
    frames 1-5, 2-6, 3-7, ... Frames left out (unticked or by the rules) are skipped, so the
    sequence stays continuous. Fewer selected frames than ``size``: one batch of all of them.
    Batches stay within a run of stacks with no gap over ROLLING_GAP_MIN (a night); a run of
    one stack among several runs gives no batch."""
    if size < 2:
        raise ValueError("a batch needs at least 2 frames")
    if step < 1:
        raise ValueError("step must be at least 1")
    sel = sorted((mi for mi in images if mi.selected), key=lambda mi: mi.meas.time.jd)
    if not sel:
        return []
    # a batch never spans a break between nights (a folder of several nights paired the last
    # stack of one night with the first of the next, weeks apart: a smeared frame)
    runs: list[list[MeasuredImage]] = [[sel[0]]]
    for a, b in itertools.pairwise(sel):
        if (b.meas.time.jd - a.meas.time.jd) * 24 * 60 > ROLLING_GAP_MIN:
            runs.append([])
        runs[-1].append(b)
    out: list[list[MeasuredImage]] = []
    for run in runs:
        if len(run) <= size:
            if len(run) >= 2 or len(runs) == 1:
                out.append(run)
            continue
        out += [run[i : i + size] for i in range(0, len(run) - size + 1, step)]
    return out


def batch_epoch(batch: list[MeasuredImage]) -> Time:
    """Reference time of a batch: its middle frame's time (an even batch: halfway between the
    two middle frames)."""
    n = len(batch)
    if n % 2:
        return batch[n // 2].meas.time
    a, b = batch[n // 2 - 1].meas.time, batch[n // 2].meas.time
    return a + (b - a) * 0.5


@dataclass
class RollingResult:
    folder: Path
    derotated: list[DerotationOutputs] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def raw_dir(self) -> Path:
        return self.folder / ROLLING_RAW_DIR

    @property
    def conv_dir(self) -> Path:
        return self.folder / ROLLING_CONV_DIR

    @property
    def dirs(self) -> list[Path]:
        """The output folders that received images (raw first)."""
        return [d for d in (self.raw_dir, self.conv_dir) if d.is_dir()]


def rolling_folder(out_root: Path, size: int, step: int) -> Path:
    return out_root / (f"rolling-N{size}" + (f"-s{step}" if step > 1 else ""))


def run_rolling(
    images: list[MeasuredImage],
    size: int,
    step: int,
    opts: DerotateOptions,
    out_root: Path,
    outputs: tuple[str, ...] = OUTPUTS,
    progress: Callable[[str], None] | None = None,
    cancel: Any = None,
    load: Callable[[Path], Any] | None = None,
) -> RollingResult:
    """Derotate every rolling batch, without any processing: the raw stacks into
    ``rolling-N<n>/raw/``, the sharpened (_conv) ones into ``rolling-N<n>/conv/``. Animations
    are made later from processed images (core.postprocess.animate)."""
    batches = rolling_batches(images, size, step)
    opts = one_size(opts, images)
    folder = rolling_folder(out_root, size, step)
    res = RollingResult(folder)
    if not batches:
        res.warnings.append("no selected frames")
        return res
    if len(batches) == 1 and len(batches[0]) < size:
        res.warnings.append(
            f"only {len(batches[0])} selected frames (batch size {size}): one image of all"
        )
    cache: dict[Path, Any] = {}
    reader = load or (lambda p: read_image(p).data)

    def cached(p: Path) -> Any:  # consecutive batches share size-1 frames: read each once
        if p not in cache:
            cache[p] = reader(p)
        return cache[p]

    for k, batch in enumerate(batches):
        if cancel is not None and cancel.is_set():
            res.warnings.append("cancelled")
            break
        keep = {p for mi in batch for p in (mi.raw, mi.conv) if p is not None}
        for p in [p for p in cache if p not in keep]:
            del cache[p]  # frames behind the window are not needed again
        r = run_derotation(
            batch, batch_epoch(batch), opts, res.raw_dir, outputs=outputs, load=cached,
            preview_dir=res.conv_dir, png=False,
        )  # fmt: skip
        res.derotated.append(r)
        for w in r.warnings:
            if w not in res.warnings:
                res.warnings.append(w)
        if progress:
            progress(f"[{k + 1}/{len(batches)}] {batch[0].tag}..{batch[-1].tag} -> {r.path.name}")
    return res
