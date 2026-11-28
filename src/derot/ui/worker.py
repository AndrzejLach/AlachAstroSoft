"""Background jobs for the UI.

A QThread subclass runs the job in its own ``run()``; the QThread object itself lives in the GUI
thread, so nothing is ever moved to (and later destroyed from) another thread - the cause of
rare crashes with the moveToThread pattern. Signals are delivered queued to GUI-thread slots.
"""

from __future__ import annotations

import gc
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal


class Job(QThread):
    progress = Signal(str)
    report = Signal(object)  # free-form progress events (dicts)
    done = Signal(object)  # the result, or the Exception raised

    def __init__(self, fn: Callable[[Job], Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn(self)
        except Exception as exc:  # handed to the UI, never lost
            result = exc
        self.done.emit(result)


_RUNNING: set[Job] = set()  # strong references until each job has finished


def start_job(
    owner: QObject,
    fn: Callable[[Job], Any],
    on_done: Callable[[Any], None],
    on_progress: Callable[[str], None] | None = None,
    on_event: Callable[[Any], None] | None = None,
) -> Job:
    """Run ``fn(job)`` in the background; ``on_done(result)`` runs in the GUI thread after the
    thread has finished. The job has no Qt parent (so destroying ``owner`` never destroys a
    running thread); a module-level set keeps it alive until it is done."""
    del owner  # kept in the signature for call sites; ownership is deliberately not shared
    # Collect garbage here, in the GUI thread: a collection inside the worker could otherwise
    # destroy unreachable Qt objects from the wrong thread.
    gc.collect()
    job = Job(fn)
    if on_progress:
        job.progress.connect(on_progress)
    if on_event:
        job.report.connect(on_event)
    holder: dict[str, Any] = {}

    def store(result: Any) -> None:
        holder["result"] = result

    def finished() -> None:
        job.wait()
        try:
            on_done(holder.get("result"))
        finally:
            _RUNNING.discard(job)
            job.deleteLater()

    job.done.connect(store)
    job.finished.connect(finished)
    _RUNNING.add(job)
    job.start()
    return job
