import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QDateTime, QTime, QTimeZone
from PySide6.QtWidgets import QApplication

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_ephemeris_table(app: QApplication) -> None:
    from derot.ui.app import MainWindow

    win = MainWindow()
    w = win.ephemeris
    w.planet.setCurrentIndex(list(Planet).index(Planet.JUPITER))
    utc = QTimeZone.utc()
    w.start.setDateTime(QDateTime(QDate(2026, 11, 8), QTime(20, 0), utc))
    w.end.setDateTime(QDateTime(QDate(2026, 11, 8), QTime(21, 0), utc))
    assert w.start.text() == "2026-11-08 20:00:00 UT"  # the edit displays UTC
    w.step.setText("30m")
    w.site.setText("geo")
    w.compute()
    assert w.geometry_table.rowCount() == 3
    headers = [
        w.geometry_table.horizontalHeaderItem(i).text()
        for i in range(w.geometry_table.columnCount())
    ]
    assert {"CM I", "CM II", "CM III", "P", "De"} <= set(headers)
    assert w.geometry_table.item(0, headers.index("utc")).text() == "2026-11-08T20:00:00"
    assert w.moon_table.rowCount() == 3 * 4
