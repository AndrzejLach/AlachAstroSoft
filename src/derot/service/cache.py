"""Small in-memory caches for the service (docs/design/performance.md, step 5).

Every entry is keyed by the state of the files it was made from (modification time in ns and
size), so a changed, replaced or deleted file never serves an old result: the key no longer
matches and the entry ages out of the LRU.
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable
from pathlib import Path
from typing import Any

FileSig = tuple[int, int] | None


def file_sig(p: Path | str | None) -> FileSig:
    """(mtime_ns, size) of a file, None when it is missing."""
    if p is None:
        return None
    try:
        st = os.stat(p)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def dir_sig(d: Path) -> tuple[tuple[str, int, int], ...]:
    """Every entry of a folder with its mtime and size: changes when a file is added, removed,
    renamed or rewritten (unlike the folder's own mtime, which misses rewrites in place)."""
    out = []
    try:
        with os.scandir(d) as it:
            for e in it:
                try:
                    st = e.stat()
                except OSError:
                    continue
                out.append((e.name, st.st_mtime_ns, st.st_size))
    except OSError:
        return ()
    out.sort()
    return tuple(out)


class LRU[V]:
    """Thread-safe LRU with an entry limit and an optional byte budget (``sizeof``)."""

    def __init__(
        self, max_items: int, max_bytes: int = 0, sizeof: Callable[[V], int] | None = None
    ) -> None:
        self.max_items = max_items
        self.max_bytes = max_bytes
        self.sizeof = sizeof
        self._d: OrderedDict[Hashable, V] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: Hashable) -> V | None:
        with self._lock:
            v = self._d.get(key)
            if v is None:
                self.misses += 1
                return None
            self._d.move_to_end(key)
            self.hits += 1
            return v

    def put(self, key: Hashable, value: V) -> None:
        size = self.sizeof(value) if self.sizeof else 0
        if self.max_bytes and size > self.max_bytes:
            return
        with self._lock:
            old = self._d.pop(key, None)
            if old is not None and self.sizeof:
                self._bytes -= self.sizeof(old)
            self._d[key] = value
            self._bytes += size
            while len(self._d) > self.max_items or self._over_budget():
                _, gone = self._d.popitem(last=False)
                if self.sizeof:
                    self._bytes -= self.sizeof(gone)

    def _over_budget(self) -> bool:
        return bool(self.max_bytes) and self._bytes > self.max_bytes

    def drop_where(self, pred: Callable[[Hashable], bool]) -> None:
        with self._lock:
            for k in [k for k in self._d if pred(k)]:
                v = self._d.pop(k)
                if self.sizeof:
                    self._bytes -= self.sizeof(v)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()
            self._bytes = 0

    def __len__(self) -> int:
        return len(self._d)

    def keys(self) -> Iterable[Hashable]:
        with self._lock:
            return list(self._d)


def caches() -> list[LRU[Any]]:
    """Every service cache (for tests)."""
    from derot.service import api

    return [api.PAIRS_CACHE, api.PREVIEW_CACHE]
