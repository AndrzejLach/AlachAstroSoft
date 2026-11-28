"""Process a whole night: discover stack groups, measure, derotate, report.

Discovery: every folder under the night (minus excluded names) is scanned; timestamped images
that are not WinJUPOS derotated outputs or derot outputs are grouped by
(folder, planet, image size, processing name). A processing name is the file name with the
timestamp and digits removed, so ``..._lapl6_ap38_conv`` and ``..._lapl6_ap41_conv`` are one
family and ``..._conv_WS`` copies are another. Groups need ``min_frames`` frames spanning
``min_span_min`` minutes. Each group is a session: it is measured together (scale, orientation)
and derotated into ``<folder>/derotated/``.
"""

from __future__ import annotations

import fnmatch
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from derot.core.batch.presets import Preset
from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    FrameSelection,
    MeasuredImage,
    apply_selection,
    choose_frames,
    find_measured,
    parse_reference,
    run_derotation,
    series_epochs,
)
from derot.core.ephem.bodies import Planet
from derot.core.ephem.rotation import default_systems
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES
from derot.core.io.timestamps import TimeSource, capture_time
from derot.core.measure.batch import ImageJob, measure_session
from derot.core.measure.model import save_sidecar, sidecar_path
from derot.core.measure.session import SessionSettings, is_winjupos_derotated

Event = dict[str, Any]
_TS = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}[_.]?\d")


@dataclass
class Group:
    folder: Path
    planet: Planet
    family: str
    size: tuple[int, int]
    files: list[Path]
    span_min: float

    @property
    def key(self) -> str:
        return f"{self.folder.name}/{self.planet.value}/{self.family}"


@dataclass
class NightReport:
    night: Path
    preset: str
    groups: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started: str = ""
    finished: str = ""
    cancelled: bool = False


def family_of(name: str) -> str:
    stem = Path(name).stem
    stem = _TS.sub("", stem)
    return re.sub(r"\d+", "", stem).strip("-_ ").lower()


def _excluded(path: Path, root: Path, patterns: tuple[str, ...]) -> bool:
    for part in path.relative_to(root).parts[:-1]:
        if any(fnmatch.fnmatch(part.lower(), p.lower()) for p in patterns):
            return True
    return False


def discover(roots: list[Path], preset: Preset) -> tuple[list[Group], list[str]]:
    """Find stack groups under the given night folders (or stack folders). Returns groups and
    human-readable notes about what was skipped."""
    from derot.core.io.images import read_image

    notes: list[str] = []
    buckets: dict[tuple[Path, Planet, str], list[Path]] = {}
    for root in roots:
        files = (
            [root]
            if root.is_file()
            else sorted(
                f for f in root.rglob("*") if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES
            )
        )
        for f in files:
            if root.is_dir() and _excluded(f, root, preset.exclude_dirs):
                continue
            if f.name.endswith("_derot.tif") or f.name.endswith("_derot.png"):
                continue
            if is_winjupos_derotated(f):
                continue
            ts = capture_time(f)
            if ts.source is not TimeSource.FILENAME:
                continue  # stacks carry their capture time in the name
            planet = guess_planet(f)
            if planet is None:
                continue
            buckets.setdefault((f.parent, planet, family_of(f.name)), []).append(f)
    groups: list[Group] = []
    for (folder, planet, fam), files in sorted(buckets.items(), key=lambda kv: str(kv[0])):
        times = sorted(capture_time(f).time for f in files)
        span = (times[-1] - times[0]).sec / 60.0 if len(times) > 1 else 0.0
        if len(files) < preset.min_frames or span < preset.min_span_min:
            notes.append(
                f"skipped {folder.name}/{fam or planet.value}: {len(files)} frames, {span:.1f} min"
            )
            continue
        sizes: dict[tuple[int, int], list[Path]] = {}
        for f in files:
            try:
                shape = read_image(f).data.shape
            except (ValueError, OSError) as exc:
                notes.append(f"unreadable {f.name}: {exc}")
                continue
            sizes.setdefault((int(shape[1]), int(shape[0])), []).append(f)
        for size, fs in sizes.items():
            if len(fs) >= preset.min_frames:
                groups.append(Group(folder, planet, fam, size, sorted(fs), span))
    return groups, notes


def _derotation_epochs(
    images: list[MeasuredImage], preset: Preset
) -> list[tuple[Any, dict[str, Any]]]:
    if preset.mode == "series":
        eps = series_epochs(images, preset.window_min, preset.every_min)
        return [(e, {"window_min": preset.window_min}) for e in eps]
    mid = parse_reference("mid", images)
    if preset.mode == "count":
        return [(mid, {"count": preset.count})]
    return [(mid, {"window_min": preset.window_min})]


def process_night(
    roots: list[Path],
    preset: Preset,
    emit: Callable[[Event], None] | None = None,
    cancel: threading.Event | None = None,
    groups: list[Group] | None = None,
) -> NightReport:
    """Run the whole pipeline. ``emit`` receives progress events:
    {"kind": "plan"|"step"|"progress"|"group-done"|"error"|"done", ...}."""

    def say(**ev: Any) -> None:
        if emit:
            emit(ev)

    night = roots[0] if roots[0].is_dir() else roots[0].parent
    report = NightReport(
        night, preset.name, started=datetime.now(UTC).isoformat(timespec="seconds")
    )
    if groups is None:
        groups, notes = discover(roots, preset)
        for n in notes:
            say(kind="note", text=n)
    say(
        kind="plan",
        groups=[
            {
                "key": g.key,
                "frames": len(g.files),
                "span_min": round(g.span_min, 1),
                "size": f"{g.size[0]}x{g.size[1]}",
            }
            for g in groups
        ],
    )
    for gi, g in enumerate(groups):
        if cancel and cancel.is_set():
            report.cancelled = True
            break
        entry: dict[str, Any] = {
            "group": g.key,
            "folder": str(g.folder),
            "frames": len(g.files),
            "measured": 0,
            "flagged": 0,
            "outputs": [],
        }
        try:
            settings = SessionSettings.load(g.folder)
            todo = [f for f in g.files if preset.overwrite or not sidecar_path(f).exists()]
            if preset.measure and todo:
                say(
                    kind="step",
                    group=g.key,
                    step="measure",
                    n=len(todo),
                    index=gi,
                    total=len(groups),
                )
                jobs = [ImageJob(f, g.planet, capture_time(f).time, "filename") for f in todo]

                def report_progress(text: str, key: str = g.key) -> None:
                    say(kind="progress", group=key, text=text)

                res = measure_session(
                    jobs, settings, workers=preset.workers, progress=report_progress, cancel=cancel
                )
                for p, m in res.measurements.items():
                    save_sidecar(m, p)
                entry["measured"] = len(res.measurements)
                entry["flagged"] = sum(m.needs_review for m in res.measurements.values())
                entry["orientation"] = res.orientation.get("source")
                entry["px_per_arcsec"] = res.px_per_arcsec
                for p, why in res.failures.items():
                    report.errors.append(f"{p.name}: {why}")
                    say(kind="error", group=g.key, text=f"{p.name}: {why}")
            # report what is measured now (incl. earlier runs), not only this run's work
            from derot.core.measure.model import load_sidecar

            done = [load_sidecar(sidecar_path(f)) for f in g.files if sidecar_path(f).exists()]
            entry["measured"] = len(done)
            entry["flagged"] = sum(m.needs_review for m in done)
            if done and "orientation" not in entry:
                entry["orientation"] = done[0].fit.get("orientation_source")
                entry["px_per_arcsec"] = done[0].fit.get("session_px_per_arcsec")
            if preset.derotate and not (cancel and cancel.is_set()):
                images, _missing = find_measured(g.files)
                apply_selection(images, FrameSelection.load(g.folder))
                entry["left_out"] = [f"{mi.tag}: {mi.why}" for mi in images if not mi.selected]
                if len(images) >= 2:
                    out_dir = g.folder / "derotated"
                    opts = DerotateOptions(view=preset.view)
                    if preset.system:
                        opts.system = next(
                            (
                                s
                                for s in default_systems(g.planet)
                                if s.name.upper() == preset.system.upper()
                            ),
                            None,
                        )
                    epochs = _derotation_epochs(images, preset)
                    say(
                        kind="step",
                        group=g.key,
                        step="derotate",
                        n=len(epochs),
                        index=gi,
                        total=len(groups),
                    )
                    for ei, (ep, sel) in enumerate(epochs):
                        if cancel and cancel.is_set():
                            break
                        chosen = choose_frames(images, ep, sel.get("window_min"), sel.get("count"))
                        if len(chosen) < 2:
                            continue
                        from derot.core.derotate.session import output_name

                        target = out_dir / output_name(g.planet.value, ep)
                        if target.exists() and not preset.overwrite:
                            entry["outputs"].append(str(target))
                            continue
                        path, _res = run_derotation(chosen, ep, opts, out_dir)
                        if "png" in preset.formats:
                            _write_png(path)
                        if "tif" not in preset.formats:
                            path.unlink()
                            path = path.with_suffix(".png")
                        entry["outputs"].append(str(path))
                        if preset.postprocess:
                            from derot.core.postprocess.run import load_recipe, process_file

                            process_file(
                                path, load_recipe(preset.postprocess), png="png" in preset.formats
                            )
                        say(
                            kind="progress",
                            group=g.key,
                            text=f"[{ei + 1}/{len(epochs)}] {path.name} ({len(chosen)} frames)",
                        )
        except Exception as exc:  # one bad group never stops the night
            report.errors.append(f"{g.key}: {exc}")
            say(kind="error", group=g.key, text=str(exc))
        report.groups.append(entry)
        say(kind="group-done", group=g.key, entry=entry)
    report.finished = datetime.now(UTC).isoformat(timespec="seconds")
    _write_report(report)
    say(kind="done", report=report.__dict__ | {"night": str(report.night)})
    return report


def _write_png(tif: Path) -> None:
    import cv2
    import tifffile

    data = tifffile.imread(tif)
    if data.ndim == 3:
        data = data[..., ::-1]
    cv2.imwrite(str(tif.with_suffix(".png")), data)


def _write_report(report: NightReport) -> None:
    out = report.night / "derot-night"
    out.mkdir(parents=True, exist_ok=True)
    data = report.__dict__ | {"night": str(report.night)}
    (out / "report.json").write_text(json.dumps(data, indent=1, default=str))
    _contact_sheet(report, out / "summary.png")


def _contact_sheet(report: NightReport, path: Path, tile: int = 240, cols: int = 6) -> None:
    import cv2
    import numpy as np

    from derot.core.io.images import read_image
    from derot.core.measure.model import load_sidecar
    from derot.core.measure.review import to_display

    tiles = []
    for entry in report.groups:
        for out in entry["outputs"][:: max(1, len(entry["outputs"]) // 6) or 1][:6]:
            p = Path(out)
            if not p.exists():
                continue
            try:
                img = to_display(read_image(p).data)
                sc = p.with_name(p.name + ".derot.json")
                if sc.exists():
                    m = load_sidecar(sc)
                    r = int(m.eq_radius_px * (2.4 if m.target is Planet.SATURN else 1.25))
                    cx, cy = int(m.center_x), int(m.center_y)
                    img = img[max(0, cy - r) : cy + r, max(0, cx - r) : cx + r]
                t = cv2.resize(img, (tile, tile), interpolation=cv2.INTER_AREA)
                cv2.putText(
                    t,
                    p.name[11:17] + " " + entry["group"].split("/")[1],
                    (6, 16),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.42,
                    (230, 209, 201),
                    1,
                    cv2.LINE_AA,
                )
                tiles.append(t)
            except (ValueError, OSError):
                continue
    if not tiles:
        return
    rows = []
    for i in range(0, len(tiles), cols):
        row = tiles[i : i + cols]
        row += [np.zeros_like(tiles[0])] * (cols - len(row))
        rows.append(np.hstack(row))
    cv2.imwrite(str(path), np.vstack(rows))
