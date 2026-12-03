"""Tests never read or write the owner's Application Support (settings, equipment, logs)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _private_support_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    d = tmp_path_factory.getbasetemp() / "support"
    d.mkdir(exist_ok=True)
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(d))
    yield d
