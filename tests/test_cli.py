from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from typer.testing import CliRunner

from derot.cli.main import app
from derot.core.io.frames import ColorLayout
from derot.core.io.ser import write_ser


def test_info_folder(tmp_path: Path) -> None:
    write_ser(
        tmp_path / "cap.ser",
        [np.zeros((4, 6), np.uint16)] * 2,
        layout=ColorLayout.BAYER_RGGB,
        bit_depth=12,
        timestamps=[datetime(2026, 11, 8, 20, 45, tzinfo=UTC)] * 2,
    )
    (tmp_path / "notes.txt").write_text("ignored")
    result = CliRunner().invoke(app, ["info", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "cap.ser" in result.output
    assert "bayer_rggb" in result.output
    assert "2026-11-08T20:45:00" in result.output
    assert "ser_frame_timestamps" in result.output
    assert "notes.txt" not in result.output


def test_info_reports_bad_file(tmp_path: Path) -> None:
    (tmp_path / "bad.ser").write_bytes(b"nope")
    result = CliRunner().invoke(app, ["info", str(tmp_path)])
    assert result.exit_code == 2
