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
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astropy.time import Time

from derot.core.batch.presets import Preset
from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    FrameSelection,
    MeasuredImage,
    apply_selection,
    choose_frames,
    find_measured,
    one_size,
    parse_reference,
    preview_name,
    run_derotation,
    series_epochs,
    write_png,
)
from derot.core.ephem.bodies import Planet
from derot.core.ephem.rotation import default_systems
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES
from derot.core.io.pairs import StackPair, conv_suffix, is_derived, pair_stacks
from derot.core.io.timestamps import TimeSource, capture_time
from derot.core.measure.batch import measure_session
from derot.core.measure.model import save_sidecar, sidecar_path
from derot.core.measure.pairing import pair_jobs, transfer_to_raw
from derot.core.measure.session import SessionSettings, is_winjupos_derotated

Event = dict[str, Any]
_TS = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}[_.]?\d")


@dataclass
class Group:
    folder: Path
    planet: Planet
    family: str
    size: tuple[int, int]
    files: list[Path]  # primary file of each stack (raw if present)
    span_min: float
    pairs: list[StackPair] = field(default_factory=list)

    def stack_pairs(self) -> list[StackPair]:
        if self.pairs:
            return self.pairs
        return pair_stacks(self.files, conv_suffix(self.folder)).pairs

    def all_files(self) -> list[Path]:
        return [f for pr in self.stack_pairs() for f in (pr.raw, pr.conv) if f is not None]

    @property
    def key(self) -> str:
        return f"{self.folder.name}/{self.planet.value}/{self.family}"


@dataclass
class NightReport:
    night: Path
    preset: str
    groups: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # skipped groups, unpaired stacks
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


def _replaced(folder: Path, seen: dict[Path, bool]) -> bool:
    """A folder whose stacks another folder stands in for: split by filter (derot.toml
    [filters] + filters/<TAG>/) or cleaned of the IR ghost (deghost/ with its log)."""
    if folder not in seen:
        from derot.core.venus.filters import is_split
        from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG

        seen[folder] = is_split(folder) or (folder / DEGHOST_DIR / DEGHOST_LOG).exists()
    return seen[folder]


def discover(roots: list[Path], preset: Preset) -> tuple[list[Group], list[str]]:
    """Find stack groups under the given night folders (or stack folders). Raw stacks and their
    sharpened twins (``<name>_conv.tif``) form one stack. Returns groups and human-readable
    notes about what was skipped or could not be paired."""
    notes: list[str] = []
    by_folder: dict[Path, list[Path]] = {}
    for root in roots:
        files = (
            [root]
            if root.is_file()
            else sorted(
                f for f in root.rglob("*") if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES
            )
        )
        replaced: dict[Path, bool] = {}
        for f in files:
            if root.is_dir() and _excluded(f, root, preset.exclude_dirs):
                continue
            if root.is_dir() and _replaced(f.parent, replaced):
                continue  # its filters/<TAG>/ or deghost/ folder stands in for it
            if is_derived(f) or is_winjupos_derotated(f):
                continue
            ts = capture_time(f)
            if ts.source is not TimeSource.FILENAME:
                continue  # stacks carry their capture time in the name
            if guess_planet(f) is None:
                continue
            by_folder.setdefault(f.parent, []).append(f)
    buckets: dict[tuple[Path, Planet, str], list[StackPair]] = {}
    pairings = {
        folder: pair_stacks(files, conv_suffix(folder)) for folder, files in by_folder.items()
    }
    # raw stacks paired from another folder (saturnRaw/ next to saturnConv/) belong to that
    # folder's session: they are not a session of their own
    borrowed = {
        pr.raw
        for folder, pairing in pairings.items()
        for pr in pairing.pairs
        if pr.paired and pr.raw is not None and pr.raw.parent != folder
    }
    for folder, pairing in pairings.items():
        suffix = conv_suffix(folder)
        if borrowed and any(pr.raw in borrowed and not pr.paired for pr in pairing.pairs):
            pairing = pair_stacks([f for f in by_folder[folder] if f not in borrowed], suffix)
            if not pairing.pairs:
                notes.append(f"{folder.name}: raw twins of another folder's stacks")
                continue
        notes += [f"{folder.name}: {n}" for n in pairing.notes]
        for pr in pairing.pairs:
            planet = guess_planet(pr.primary)
            assert planet is not None
            stem = pr.raw.stem if pr.raw else pr.measure_path.stem[: -len(suffix)]
            buckets.setdefault((folder, planet, family_of(stem + ".tif")), []).append(pr)
    groups: list[Group] = []
    for (folder, planet, fam), prs in sorted(buckets.items(), key=lambda kv: str(kv[0])):
        times = sorted(capture_time(pr.primary).time for pr in prs)
        span = (times[-1] - times[0]).sec / 60.0 if len(times) > 1 else 0.0
        if len(prs) < preset.min_frames or span < preset.min_span_min:
            notes.append(
                f"skipped {folder.name}/{fam or planet.value}: {len(prs)} frames, {span:.1f} min"
            )
            continue
        sizes: dict[tuple[int, int], list[StackPair]] = {}
        for pr in prs:
            if pr.size is None:
                notes.append(f"unreadable {pr.primary.name}")
                continue
            sizes.setdefault(pr.size, []).append(pr)
        for size, ps in sizes.items():
            if len(ps) >= preset.min_frames:
                ps = sorted(ps, key=lambda pr: str(pr.primary))
                groups.append(Group(folder, planet, fam, size, [pr.primary for pr in ps], span, ps))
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
    captures: list[Path] | None = None,
) -> NightReport:
    """Run the whole pipeline. ``emit`` receives progress events:
    {"kind": "plan"|"step"|"progress"|"group-done"|"error"|"done", ...}. ``captures`` (presets
    that stack): only these SER/AVI files and their stacks; None = every capture found."""

    def say(**ev: Any) -> None:
        if emit:
            emit(ev)

    night = roots[0] if roots[0].is_dir() else roots[0].parent
    report = NightReport(
        night, preset.name, started=datetime.now(UTC).isoformat(timespec="seconds")
    )
    made: list[Path] = []  # raw stacks of the captures (made now or still current)
    if preset.stack and groups is None and not (cancel and cancel.is_set()):
        made, notes, errors = _stack_captures(roots, preset, say, cancel, captures)
        report.notes += notes
        report.errors += errors
    if groups is None:
        if preset.stack:  # a short night is still a night: even one capture gives a picture
            preset = replace(preset, min_frames=1, min_span_min=0.0)
        groups, notes = discover(roots, preset)
        if preset.stack and captures is not None:
            groups = _only_stacks(groups, set(made))
        if preset.stack and not groups and made:
            notes.append(
                "stacked, but no planet or time could be read from the file names: "
                "open the stacks in Measure or Process"
            )
        report.notes += notes
        for n in notes:
            say(kind="note", text=n)
    if preset.uvir:
        from derot.core.batch.uvir import run_uvir_night

        entries, notes, errors = run_uvir_night(groups, preset, say, cancel)
        report.groups += entries
        report.notes += notes
        report.errors += errors
        report.cancelled = bool(cancel and cancel.is_set())
        report.finished = datetime.now(UTC).isoformat(timespec="seconds")
        _write_report(report)
        say(kind="done", report=report.__dict__ | {"night": str(report.night)})
        return report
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
            pairs = g.stack_pairs()
            entry["stacks"] = {
                b: sum(pr.badge == b for pr in pairs)
                for b in ("raw + conv", "raw only", "conv only")
            }
            entry["unpaired"] = [
                f"{pr.primary.name} ({pr.badge})"
                for pr in pairs
                if not pr.paired and any(q.paired for q in pairs)
            ]
            todo = [
                pr
                for pr in pairs
                if preset.overwrite
                or any(f is not None and not sidecar_path(f).exists() for f in (pr.raw, pr.conv))
            ]
            if preset.measure and todo:
                say(
                    kind="step",
                    group=g.key,
                    step="measure",
                    n=len(todo),
                    index=gi,
                    total=len(groups),
                )
                jobs, _bad = pair_jobs(todo, g.planet, guess_planet)

                def report_progress(text: str, key: str = g.key) -> None:
                    say(kind="progress", group=key, text=text)

                res = measure_session(
                    jobs, settings, workers=preset.workers, progress=report_progress, cancel=cancel
                )
                for note in transfer_to_raw(res, todo):
                    entry.setdefault("warnings", []).append(note)
                    say(kind="note", text=f"{g.key}: {note}")
                for p, m in res.measurements.items():
                    save_sidecar(m, p)
                fresh = [m for m in res.measurements.values() if not m.measured_on]
                entry["measured"] = len(fresh)
                entry["flagged"] = sum(m.needs_review for m in fresh)
                entry["orientation"] = res.orientation.get("source")
                entry["px_per_arcsec"] = res.px_per_arcsec
                for p, why in res.failures.items():
                    report.errors.append(f"{p.name}: {why}")
                    say(kind="error", group=g.key, text=f"{p.name}: {why}")
            # report what is measured now (incl. earlier runs), not only this run's work
            from derot.core.measure.model import load_sidecar

            done = [
                load_sidecar(sidecar_path(pr.measure_path))
                for pr in pairs
                if sidecar_path(pr.measure_path).exists()
            ]
            entry["measured"] = len(done)
            entry["flagged"] = sum(m.needs_review for m in done)
            if done and "orientation" not in entry:
                entry["orientation"] = done[0].fit.get("orientation_source")
                entry["px_per_arcsec"] = done[0].fit.get("session_px_per_arcsec")
            if preset.derotate and not (cancel and cancel.is_set()):
                images, _missing = find_measured(g.all_files())
                rec = None
                if preset.name == "recommended" and images:
                    from derot.core.recommend.recommender import (
                        apply_recommendation,
                        recommend_folder,
                    )

                    _an, rec = recommend_folder(g.folder)
                    apply_recommendation(images, rec)
                    entry["recommendation"] = {
                        "reference_utc": rec.reference_utc,
                        "window_half_min": rec.window_half_min,
                        "warnings": rec.warnings,
                    }
                else:
                    apply_selection(images, FrameSelection.load(g.folder))
                entry["left_out"] = [f"{mi.tag}: {mi.why}" for mi in images if not mi.selected]
                if len(images) >= 2:
                    out_dir = g.folder / "derotated"
                    opts = one_size(
                        DerotateOptions(view=preset.view, align_rgb=preset.align_rgb), images
                    )
                    if preset.system:
                        opts.system = next(
                            (
                                s
                                for s in default_systems(g.planet)
                                if s.name.upper() == preset.system.upper()
                            ),
                            None,
                        )
                    if preset.mode == "rolling":
                        _night_rolling(g, images, preset, opts, out_dir, entry, say, cancel)
                        raise _GroupDone
                    epochs = (
                        [
                            (
                                Time(rec.reference_utc, scale="utc"),
                                {"window_min": 2 * rec.window_half_min},
                            )
                        ]
                        if rec is not None
                        else _derotation_epochs(images, preset)
                    )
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

                        name = output_name(g.planet.value, ep)
                        existing = [
                            out_dir / n
                            for n in (name, preview_name(name))
                            if (out_dir / n).exists()
                        ]
                        if existing and not preset.overwrite:
                            entry["outputs"] += [str(t) for t in existing]
                            continue
                        r = run_derotation(chosen, ep, opts, out_dir, outputs=preset.outputs)
                        for w in r.warnings:
                            if w not in entry.setdefault("warnings", []):
                                entry["warnings"].append(w)
                                say(kind="note", text=f"{g.key}: {w}")
                        produced = []
                        if r.main is not None:
                            path = r.main
                            if "png" in preset.formats:
                                write_png(path)
                            if "tif" not in preset.formats:
                                path.unlink()
                                path = path.with_suffix(".png")
                            produced.append(path)
                            if preset.postprocess:  # sharpen the raw result once, at the end
                                from derot.core.postprocess.run import load_recipe, process_file

                                proc, _, _ = process_file(
                                    r.main if r.main.exists() else path,
                                    load_recipe(preset.postprocess),
                                    png="png" in preset.formats,
                                )
                                entry.setdefault("processed", []).append(str(proc))
                        if r.preview is not None:
                            produced.append(r.preview)
                        entry["outputs"] += [str(p_) for p_ in produced]
                        say(
                            kind="progress",
                            group=g.key,
                            text=f"[{ei + 1}/{len(epochs)}] "
                            f"{' + '.join(p_.name for p_ in produced)} ({len(chosen)} frames)",
                        )
                if preset.stack and not entry["outputs"] and not (cancel and cancel.is_set()):
                    _night_single(g, pairs, preset, entry, say)
        except _GroupDone:
            pass
        except Exception as exc:  # one bad group never stops the night
            report.errors.append(f"{g.key}: {exc}")
            say(kind="error", group=g.key, text=str(exc))
        report.groups.append(entry)
        say(kind="group-done", group=g.key, entry=entry)
    report.finished = datetime.now(UTC).isoformat(timespec="seconds")
    _write_report(report)
    say(kind="done", report=report.__dict__ | {"night": str(report.night)})
    return report


class _GroupDone(Exception):
    pass


def _only_stacks(groups: list[Group], keep: set[Path]) -> list[Group]:
    """The groups with only the stacks whose raw file is in ``keep`` (the chosen captures)."""
    out = []
    for g in groups:
        prs = [pr for pr in g.stack_pairs() if pr.raw is not None and pr.raw in keep]
        if prs:
            out.append(replace(g, files=[pr.primary for pr in prs], pairs=prs))
    return out


def _night_single(
    g: Group,
    pairs: list[StackPair],
    preset: Preset,
    entry: dict[str, Any],
    say: Callable[..., None],
) -> None:
    """Nothing to derotate (one stack, or stacks too far apart): process each stack itself, so
    the night still ends in finished pictures. An existing processed version is kept."""
    note = "one stack: nothing to derotate" if len(pairs) == 1 else "no two stacks close enough"
    entry.setdefault("warnings", []).append(note)
    say(kind="note", text=f"{g.key}: {note}")
    if not preset.postprocess:
        return
    from derot.core.postprocess.run import load_recipe, output_path, process_file

    for pr in pairs:
        src = pr.primary
        target = output_path(src)
        if preset.overwrite or not target.exists():
            target = process_file(src, load_recipe(preset.postprocess), png=True)[0]
        entry.setdefault("processed", []).append(str(target))
        say(kind="progress", group=g.key, text=target.name)


def _night_rolling(
    g: Group,
    images: list[MeasuredImage],
    preset: Preset,
    opts: DerotateOptions,
    out_dir: Path,
    entry: dict[str, Any],
    say: Callable[..., None],
    cancel: threading.Event | None,
) -> None:
    from derot.core.derotate.session import run_rolling

    say(kind="step", group=g.key, step="rolling", n=len(images), index=0, total=1)
    r = run_rolling(
        images,
        preset.batch_size,
        preset.batch_step,
        opts,
        out_dir,
        preset.outputs,
        progress=lambda t: say(kind="progress", group=g.key, text=t),
        cancel=cancel,
    )
    entry["outputs"] += [str(p) for d in r.derotated for p in d.paths]
    for w in r.warnings:
        entry.setdefault("warnings", []).append(w)
    recipe = preset.postprocess or ("auto" if preset.animate else None)
    if recipe is None or not r.dirs or (cancel is not None and cancel.is_set()):
        return
    # optional: process the raw series (else conv), then animate the processed images
    from derot.core.postprocess.animate import animate_folder
    from derot.core.postprocess.run import load_recipe, process_files

    src = r.dirs[0]
    say(kind="step", group=g.key, step="process", n=len(r.derotated), index=0, total=1)
    entry["processed"] = [
        str(p)
        for p in process_files(
            [src],
            load_recipe(recipe),
            progress=lambda t: say(kind="progress", group=g.key, text=t),
            overwrite=True,
        )
    ]
    if preset.animate:
        try:
            _, anims = animate_folder(src, preset.animate, preset.fps, preset.reverse)
            entry["animations"] = [str(p) for p in anims]
        except ValueError as exc:
            entry.setdefault("warnings", []).append(str(exc))


def _stack_captures(
    roots: list[Path],
    preset: Preset,
    say: Callable[..., None],
    cancel: threading.Event | None,
    only: list[Path] | None = None,
) -> tuple[list[Path], list[str], list[str]]:
    """Phase 6: stack the SER/AVI captures under the night folder (all, or ``only`` these;
    core/stack/pipeline); the stacks land in <capture folder>/stacks/AS_P<pct>/ (AS_F<n>/) and
    are then found as ordinary groups. With ``only``, a capture whose stack is newer than itself is
    not stacked again, unless the preset sets its own keep, only stacks, or overwrites.
    Returns raw stacks, notes, errors."""
    from derot.core.stack.pipeline import StackJob, current_stack, find_captures, run_many
    from derot.core.stack.quality import GradeOptions

    caps = find_captures(roots, recursive=True)
    if only is not None:
        caps = [c for c in caps if c in set(only)]
    if not caps:
        return [], ["no SER/AVI captures to stack"], []
    g = GradeOptions.from_keep(preset.stack_keep)  # any "12.5%" / "800"; ValueError when invalid
    made: list[Path] = []
    notes: list[str] = []
    errors: list[str] = []
    # the app names its captures: there a second run is quick; the CLI always stacks what it is told
    if only is not None and preset.derotate and not preset.overwrite and preset.stack_keep is None:
        current = {c: raw for c in caps if (raw := current_stack(c)) is not None}
        made += current.values()
        caps = [c for c in caps if c not in current]
        for c, raw in current.items():
            notes.append(f"{c.name}: already stacked ({raw.parent.name})")
            say(kind="note", text=notes[-1])
    if not caps:
        return made, notes, errors
    say(kind="step", group="captures", step="stack", n=len(caps), index=0, total=1)
    done = 0

    def finished(r: Any) -> None:
        nonlocal done
        done += 1
        name = Path(r.capture).name
        text = (
            f"{name}: {r.kept}/{r.used} frames stacked -> {Path(r.stack['raw']).name}"
            if r.ok and r.stack
            else f"{name}: stacking failed ({r.error})"
        )
        if r.ok and r.stack:
            made.append(Path(r.stack["raw"]))
            notes.append(text)
            say(kind="progress", group="captures", text=text, fraction=done / len(caps))
        else:
            errors.append(text)
            say(kind="error", group="captures", text=text, fraction=done / len(caps))

    run_many(
        [StackJob(c, grade=g) for c in caps], workers=preset.workers or 4,
        on_done=finished, cancel=cancel,
    )  # fmt: skip
    return made, notes, errors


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
                sc = sidecar_path(p)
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


def run_plan(
    plan: list[tuple[Path, Preset, list[Group]]],
    cancel: threading.Event,
    emit: Callable[[Event], None],
    captures: list[Path] | None = None,
) -> None:
    """Process several nights in turn (each with its resolved preset and discovered groups; a
    preset that stacks finds its groups after stacking, ``captures`` = only these captures);
    an error in one night is reported and the next one still runs."""
    for folder, preset, groups in plan:
        if cancel.is_set():
            break
        emit({"kind": "night", "folder": str(folder)})
        try:
            process_night(
                [folder],
                preset,
                emit=emit,
                cancel=cancel,
                groups=None if preset.stack else groups,
                captures=captures,
            )
        except Exception as exc:  # report and carry on with the next night
            emit({"kind": "error", "group": folder.name, "text": str(exc)})
