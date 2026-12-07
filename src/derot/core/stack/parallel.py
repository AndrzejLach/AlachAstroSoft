"""Threads for the per-frame work of ingest, grading and stacking (2026-12-07).

The frame work is OpenCV and NumPy, which release the GIL, so threads in one process scale
across cores without copying frames between processes. Results always come back in input order
and the callers combine them in that order, so the output is the same, bit for bit, whatever
the number of threads. Reading stays in the calling thread (one pread per frame; the readers are
not shared between threads); at most ``prefetch`` frames are in flight, so memory stays bounded.

Threads per capture: ``DEROT_THREADS`` when set, else every core. ``run_many`` (captures in
parallel processes) sets ``DEROT_THREADS`` in each worker to its share of the cores.
"""

from __future__ import annotations

import os
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor


def default_threads() -> int:
    """Threads for one capture's frame work (``DEROT_THREADS``, else all cores)."""
    env = os.environ.get("DEROT_THREADS", "").strip()
    if env.isdigit() and int(env) > 0:
        return int(env)
    return max(1, os.cpu_count() or 1)


def share_threads(parallel_jobs: int) -> int:
    """Threads per job when ``parallel_jobs`` captures run at once (cores split evenly)."""
    return max(1, (os.cpu_count() or 1) // max(1, parallel_jobs))


def ordered_map[T, R](
    fn: Callable[[T], R],
    items: Iterable[T],
    threads: int | None = None,
    prefetch: int | None = None,
) -> Iterator[R]:
    """``map(fn, items)`` on ``threads`` threads, results in input order.

    ``items`` is consumed in the calling thread (put the frame reads there); at most
    ``prefetch`` (default 2 x threads) results are pending. One thread: a plain loop."""
    n = threads or default_threads()
    if n <= 1:
        for it in items:
            yield fn(it)
        return
    depth = max(1, prefetch or 2 * n)
    pending: deque[Future[R]] = deque()
    with ThreadPoolExecutor(max_workers=n, thread_name_prefix="derot-frames") as pool:
        try:
            for it in items:
                pending.append(pool.submit(fn, it))
                if len(pending) >= depth:
                    yield pending.popleft().result()
            while pending:
                yield pending.popleft().result()
        finally:  # an early stop (cancel, error, generator closed): drop what is queued
            for f in pending:
                f.cancel()
