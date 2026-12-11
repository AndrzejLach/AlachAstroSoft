"""Background jobs for the service: start, follow (event log with replay), cancel.

Each job runs in its own thread and appends events ``{"seq", "kind", ...}``; ``kind`` is
``progress`` while running and one terminal kind: ``done``, ``error`` or ``cancelled``.
Clients follow a job with ``events(after=seq)`` (the HTTP layer streams it as SSE).
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TERMINAL = ("done", "error", "cancelled")
_FRACTION = re.compile(r"(\d+)\s*/\s*(\d+)")


class Cancelled(Exception):
    pass


@dataclass
class Job:
    id: str
    kind: str
    params: dict[str, Any]
    cancel: threading.Event = field(default_factory=threading.Event)
    events: list[dict[str, Any]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    started: float = field(default_factory=time.time)

    @property
    def state(self) -> str:
        with self.cond:
            last = self.events[-1]["kind"] if self.events else "running"
        return last if last in TERMINAL else "running"

    def emit(self, kind: str, **data: Any) -> None:
        with self.cond:
            if self.events and self.events[-1]["kind"] in TERMINAL:
                return
            self.events.append({"seq": len(self.events) + 1, "kind": kind, **data})
            self.cond.notify_all()

    def progress(self, text: str, fraction: float | None = None) -> None:
        """Progress callback for core functions. Cancellation is cooperative: core functions
        get ``job.cancel`` (a ``threading.Event``); runners call :meth:`check`."""
        ev: dict[str, Any] = {"text": text}
        if fraction is None:
            mt = _FRACTION.search(text)
            if mt and int(mt.group(2)) > 0:
                fraction = int(mt.group(1)) / int(mt.group(2))
        if fraction is not None:
            ev["fraction"] = min(1.0, max(0.0, fraction))
        self.emit("progress", **ev)

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled

    def follow(self, after: int = 0, timeout: float = 15.0) -> Iterator[dict[str, Any] | None]:
        """Yield events after ``after``; ``None`` is a keep-alive tick (no event for
        ``timeout`` s). Ends after the terminal event."""
        seq = after
        while True:
            with self.cond:
                if len(self.events) <= seq:
                    self.cond.wait(timeout)
                new = self.events[seq:]
            if not new:
                yield None
                continue
            for ev in new:
                seq = ev["seq"]
                yield ev
                if ev["kind"] in TERMINAL:
                    return

    def info(self) -> dict[str, Any]:
        with self.cond:
            last = self.events[-1] if self.events else None
        return {"id": self.id, "kind": self.kind, "state": self.state, "last": last}


Runner = Callable[[Job], dict[str, Any]]


def _measure(job: Job) -> dict[str, Any]:
    """Auto-measure a whole folder (pairs measured on the sharpened twin), then write the
    sidecars exactly like the Qt tab's "Auto-measure all". Nothing is written on cancel."""
    from derot.core.measure.model import save_sidecar
    from derot.core.measure.pairing import measure_pairs
    from derot.service.api import ApiError, _folder, folder_pairs

    d = _folder(str(job.params.get("folder", "")))
    pairs = folder_pairs(d)
    if not pairs:
        raise ApiError(404, "no images in folder")
    job.progress(f"measuring {len(pairs)} stacks", 0.0)

    def two_pass(text: str) -> None:
        # measure_session fits every stack, then refits with the session's radius/orientation
        mt = _FRACTION.search(text)
        f = int(mt.group(1)) / int(mt.group(2)) if mt and int(mt.group(2)) > 0 else None
        if f is not None:
            f = 0.5 + 0.5 * f if "refit" in text else 0.5 * f
        job.progress(text, f)

    res = measure_pairs(pairs, two_pass, job.cancel)
    job.check()
    for p, m in res.measurements.items():
        save_sidecar(m, p)
    measured = {pr.measure_path for pr in pairs} & set(res.measurements)
    flagged = sum(res.measurements[p].needs_review for p in measured)
    return {
        "measured": len(measured),
        "flagged": flagged,
        "failed": {Path(p).name: str(msg) for p, msg in res.failures.items()},
        "px_per_arcsec": res.px_per_arcsec,
        "orientation": res.orientation.get("source"),
    }


def _night(job: Job) -> dict[str, Any]:
    from derot.service.night_api import run_job

    return run_job(job)


def _derotate(job: Job) -> dict[str, Any]:
    from derot.service.derotate_api import run_job

    return run_job(job)


def _analyse(job: Job) -> dict[str, Any]:
    from derot.service.derotate_api import analyse_job

    return analyse_job(job)


def _process_folder(job: Job) -> dict[str, Any]:
    from derot.service.process_api import folder_job

    return folder_job(job)


def _animate(job: Job) -> dict[str, Any]:
    from derot.service.process_api import animate_job

    return animate_job(job)


def _stack(job: Job) -> dict[str, Any]:
    from derot.service.stack_api import stack_job

    return stack_job(job)


def _map(job: Job) -> dict[str, Any]:
    from derot.service.map_api import map_job

    return map_job(job)


def _globe(job: Job) -> dict[str, Any]:
    from derot.service.map_api import globe_job

    return globe_job(job)


def _simulate(job: Job) -> dict[str, Any]:
    from derot.service.simulate_api import simulate_job

    return simulate_job(job)


def _refmaps_fetch(job: Job) -> dict[str, Any]:
    from derot.service.simulate_api import refmaps_fetch_job

    return refmaps_fetch_job(job)


def _combine_scan(job: Job) -> dict[str, Any]:
    from derot.service.combine_api import scan_job

    return scan_job(job)


def _combine(job: Job) -> dict[str, Any]:
    from derot.service.combine_api import combine_job

    return combine_job(job)


def _uvir(name: str) -> Runner:
    def run(job: Job) -> dict[str, Any]:
        from derot.service import uvir_api

        fn: Runner = getattr(uvir_api, name)
        return fn(job)

    return run


RUNNERS: dict[str, Runner] = {
    "map": _map,
    "filters-classify": _uvir("classify_job"),
    "deghost": _uvir("deghost_job"),
    "compose": _uvir("compose_job"),
    "combine-scan": _combine_scan,
    "combine": _combine,
    "globe": _globe,
    "simulate": _simulate,
    "refmaps-fetch": _refmaps_fetch,
    "stack": _stack,
    "process-folder": _process_folder,
    "animate": _animate,
    "measure": _measure,
    "night": _night,
    "derotate": _derotate,
    "analyse": _analyse,
}


class JobManager:
    def __init__(self, runners: dict[str, Runner] | None = None, keep: int = 50) -> None:
        self.runners = dict(RUNNERS if runners is None else runners)
        self.jobs: dict[str, Job] = {}
        self.keep = keep
        self._lock = threading.Lock()

    def start(self, kind: str, params: dict[str, Any]) -> Job:
        from derot.service.api import ApiError

        runner = self.runners.get(kind)
        if runner is None:
            raise ApiError(400, f"unknown job kind: {kind}")
        job = Job(secrets.token_hex(8), kind, params)
        with self._lock:
            self.jobs[job.id] = job
            for old in list(self.jobs)[: max(0, len(self.jobs) - self.keep)]:
                if self.jobs[old].state != "running":
                    del self.jobs[old]

        def run() -> None:
            try:
                result = runner(job)
            except Cancelled:
                job.emit("cancelled", text="Cancelled")
            except Exception as e:  # reported to the client, never kills the server
                job.emit("error", text=str(e) or type(e).__name__)
            else:
                job.emit("done", text="Done", result=result)

        threading.Thread(target=run, name=f"job-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Job:
        from derot.service.api import ApiError

        job = self.jobs.get(job_id)
        if job is None:
            raise ApiError(404, f"no job {job_id}")
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        job.cancel.set()
        return job
