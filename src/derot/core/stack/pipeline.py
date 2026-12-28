"""Phase 6d - captures to stacks in one call: ingest -> grade -> stack per capture (saved ingest
results are reused while they match the capture and INGEST_VERSION), captures in parallel.

Used by ``derot stack``, the night pipeline (preset ``stack-and-derotate``) and the service's
``stack`` job. Results: ``<capture folder>/stacks/ingest/<capture>.{ingest,grade}.json`` and the
stacks in ``<capture folder>/stacks/AS_P<pct>/`` (or under ``out``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from derot.core.io.video import VIDEO_SUFFIXES
from derot.core.stack.ingest import INGEST_VERSION, IngestOptions, IngestResult, ingest
from derot.core.stack.parallel import share_threads
from derot.core.stack.quality import GradeOptions, GradeResult, grade
from derot.core.stack.stack import StackLog, StackOptions, stack_capture

# folders that hold our own outputs (never captures)
_OUTPUT_DIRS = {"stacks", "derotated", "processed", "animation", "derot-night", "measurements"}


@dataclass
class StackJob:
    capture: Path
    out: Path | None = None  # stacks root; None = <capture folder>/stacks
    ingest: IngestOptions = field(default_factory=IngestOptions)
    grade: GradeOptions = field(default_factory=GradeOptions)
    stack: StackOptions = field(default_factory=StackOptions)

    @property
    def root(self) -> Path:
        return self.out if self.out is not None else self.capture.parent / "stacks"


@dataclass
class CaptureOutcome:
    capture: str
    ok: bool
    stack: dict[str, Any] | None = None  # StackLog as a dict
    frames: int = 0
    used: int = 0
    rejected: dict[str, int] = field(default_factory=dict)
    kept: int = 0
    keep_reason: str = ""
    error: str = ""


def find_captures(paths: list[Path], recursive: bool = False) -> list[Path]:
    """SER/AVI captures given directly or found in folders (outputs and hidden files skipped)."""
    out: list[Path] = []
    for p in paths:
        if not p.is_dir():
            out.append(p)
            continue
        it = p.rglob("*") if recursive else p.iterdir()
        for f in sorted(it):
            if f.suffix.lower() not in VIDEO_SUFFIXES or f.name.startswith(".") or not f.is_file():
                continue
            if any(part in _OUTPUT_DIRS for part in f.relative_to(p).parts[:-1]):
                continue
            out.append(f)
    return out


def latest_stack(capture: Path) -> dict[str, Any] | None:
    """The newest stack log of a capture (any AS_P<pct> / AS_F<n> folder)."""
    logs = []
    for f in (capture.parent / "stacks").glob("AS_[PF]*/*.stack.json"):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if Path(d.get("capture", "")).name == capture.name:
            logs.append((f.stat().st_mtime, d))
    return max(logs, key=lambda t: t[0])[1] if logs else None


def current_stack(capture: Path) -> Path | None:
    """The capture's newest raw stack when it exists and is newer than the capture."""
    log = Path((latest_stack(capture) or {}).get("raw") or "")
    raw = capture.parent / "stacks" / log.parent.name / log.name  # the night may have moved
    if raw.is_file() and raw.stat().st_mtime >= capture.stat().st_mtime:
        return raw
    return None


def ingested(job: StackJob) -> IngestResult:
    saved = job.root / "ingest" / f"{job.capture.name}.ingest.json"
    if saved.exists() and saved.stat().st_mtime >= job.capture.stat().st_mtime:
        old = IngestResult.load(saved)
        if old.version == INGEST_VERSION and (job.ingest.crop in (None, old.crop)):
            return old
    r = ingest(job.capture, job.ingest)
    r.save(saved)
    return r


def run_one(job: StackJob, progress: Callable[[str], None] | None = None) -> CaptureOutcome:
    """Ingest (or reuse), grade and stack one capture."""
    from derot.core.ephem.table import guess_planet

    try:
        ing = ingested(job)
        g: GradeResult = grade(ing, job.grade, progress=progress)
        g.save(job.root / "ingest" / f"{job.capture.name}.grade.json")
        planet = guess_planet(job.capture)
        log: StackLog = stack_capture(
            ing, g, job.root, job.stack, planet=planet.value if planet else None, progress=progress
        )
        return CaptureOutcome(
            str(job.capture), True, asdict(log), len(ing.frames), len(ing.used),
            ing.rejected_counts, len(g.keep), g.reason,
        )  # fmt: skip
    except Exception as exc:  # one bad capture must not stop a night
        return CaptureOutcome(str(job.capture), False, error=f"{type(exc).__name__}: {exc}")


def analyse_one(job: StackJob, progress: Callable[[str], None] | None = None) -> CaptureOutcome:
    """Ingest (or reuse) and grade one capture, no stack (the Stack view's "Analyse")."""
    try:
        ing = ingested(job)
        g: GradeResult = grade(ing, job.grade, progress=progress)
        g.save(job.root / "ingest" / f"{job.capture.name}.grade.json")
        return CaptureOutcome(
            str(job.capture), True, None, len(ing.frames), len(ing.used),
            ing.rejected_counts, len(g.keep), g.reason,
        )  # fmt: skip
    except Exception as exc:  # one bad capture must not stop the others
        return CaptureOutcome(str(job.capture), False, error=f"{type(exc).__name__}: {exc}")


def _set_threads(n: int) -> None:
    os.environ["DEROT_THREADS"] = str(n)


def run_many(
    jobs: list[StackJob],
    workers: int = 4,
    progress: Callable[[str], None] | None = None,
    on_done: Callable[[CaptureOutcome], None] | None = None,
    cancel: Any = None,
    analyse_only: bool = False,
) -> list[CaptureOutcome]:
    """Run jobs, captures in parallel (``workers`` processes, the cores shared between them for
    the frame threads, core/stack/parallel.py); results in job order. One worker: one capture at
    a time with every core. ``analyse_only``: ingest + grade, no stack."""
    one = analyse_one if analyse_only else run_one
    results: dict[int, CaptureOutcome] = {}
    if workers <= 1 or len(jobs) <= 1:
        for i, j in enumerate(jobs):
            if cancel is not None and cancel.is_set():
                break
            results[i] = one(j, progress)
            if on_done:
                on_done(results[i])
    else:
        nproc = min(workers, len(jobs))
        with ProcessPoolExecutor(  # each process gets its share of the cores for its frame threads
            max_workers=nproc, initializer=_set_threads, initargs=(share_threads(nproc),)
        ) as pool:
            futs = {pool.submit(one, j): i for i, j in enumerate(jobs)}
            for fut in as_completed(futs):
                i = futs[fut]
                results[i] = fut.result()
                if progress:
                    progress(f"{Path(jobs[i].capture).name}: done ({len(results)}/{len(jobs)})")
                if on_done:
                    on_done(results[i])
                if cancel is not None and cancel.is_set():
                    for f in futs:
                        f.cancel()
                    break
    return [results[i] for i in sorted(results)]
