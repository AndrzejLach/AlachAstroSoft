"""AlachAstroSoft desktop app (PySide6): night processing, measurement, derotation, ephemeris."""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Any

from astropy.time import Time
from PySide6.QtCore import QDateTime, Qt, QTimeZone
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from derot.core.config import default_site
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site
from derot.core.ephem.table import ephemeris_rows, parse_step, time_range

UTC = QTimeZone.utc()


def _to_time(dt: QDateTime) -> Time:
    return Time(dt.toUTC().toString(Qt.DateFormat.ISODate).rstrip("Z"), scale="utc")


class EphemerisWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.planet = QComboBox()
        for p in Planet:
            self.planet.addItem(p.value.capitalize(), p)
        self.planet.setCurrentIndex(list(Planet).index(Planet.SATURN))

        now = QDateTime.currentDateTimeUtc()
        self.start = QDateTimeEdit(now)
        self.end = QDateTimeEdit(now.addSecs(3600))
        for w in (self.start, self.end):
            w.setTimeZone(UTC)
            w.setDisplayFormat("yyyy-MM-dd HH:mm:ss 'UT'")
            w.setCalendarPopup(True)
        self.step = QLineEdit("10m")
        self.step.setToolTip("30s, 10m, 1h, 1d")
        site = default_site()
        self.site = QLineEdit(
            "geo" if site is None else f"{site.lat_deg},{site.lon_deg},{site.elevation_m}"
        )
        self.site.setToolTip("lat,lon[,elevation_m] (east longitude +), or 'geo' for geocentre")
        self.moons = QCheckBox("Moons")
        self.moons.setChecked(True)

        compute = QPushButton("Compute")
        compute.setDefault(True)
        compute.clicked.connect(self.compute)
        export = QPushButton("Export CSV…")
        export.clicked.connect(self.export_csv)

        form = QFormLayout()
        form.addRow("Planet", self.planet)
        form.addRow("From", self.start)
        form.addRow("To", self.end)
        form.addRow("Step", self.step)
        form.addRow("Site", self.site)
        form.addRow("", self.moons)
        buttons = QHBoxLayout()
        buttons.addWidget(compute)
        buttons.addWidget(export)
        buttons.addStretch()
        form.addRow(buttons)

        self.geometry_table = QTableWidget()
        self.moon_table = QTableWidget()
        for t in (self.geometry_table, self.moon_table):
            t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            t.setAlternatingRowColors(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.geometry_table, "Geometry")
        self.tabs.addTab(self.moon_table, "Moons")
        self.note = QLabel("De/Ds planetocentric · P from true-of-date north · times UT")
        self.note.setStyleSheet("color: gray")

        side = QWidget()
        side.setLayout(form)
        side.setMaximumWidth(340)
        right = QVBoxLayout()
        right.addWidget(self.tabs)
        right.addWidget(self.note)
        layout = QHBoxLayout(self)
        layout.addWidget(side)
        layout.addLayout(right, 1)

        QShortcut(QKeySequence.StandardKey.Copy, self, self.copy_selection)
        self.rows: list[dict[str, Any]] = []
        self.moon_rows: list[dict[str, Any]] = []

    def _site(self) -> Site | None:
        text = self.site.text().strip()
        return None if text.lower() in ("", "geo") else Site.parse(text)

    def compute(self) -> None:
        try:
            start, end = _to_time(self.start.dateTime()), _to_time(self.end.dateTime())
            times = list(time_range(start, end, parse_step(self.step.text()), limit=5000))
            self.rows, self.moon_rows = ephemeris_rows(
                self.planet.currentData(), times, self._site(), with_moons=self.moons.isChecked()
            )
        except Exception as exc:  # show any input/ephemeris error to the user
            QMessageBox.warning(self, "Ephemeris", str(exc))
            return
        _fill(self.geometry_table, self.rows)
        _fill(self.moon_table, self.moon_rows)

    def export_csv(self) -> None:
        rows = self.rows if self.tabs.currentIndex() == 0 else self.moon_rows
        if not rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "ephemeris.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)

    def copy_selection(self) -> None:
        table = self.tabs.currentWidget()
        assert isinstance(table, QTableWidget)
        ranges = table.selectedRanges()
        if not ranges:
            return
        r = ranges[0]
        header = []
        for c in range(r.leftColumn(), r.rightColumn() + 1):
            h = table.horizontalHeaderItem(c)
            header.append(h.text() if h else "")
        lines = ["\t".join(header)]
        for row in range(r.topRow(), r.bottomRow() + 1):
            cells = []
            for c in range(r.leftColumn(), r.rightColumn() + 1):
                item = table.item(row, c)
                cells.append(item.text() if item else "")
            lines.append("\t".join(cells))
        QGuiApplication.clipboard().setText("\n".join(lines))


def _fill(table: QTableWidget, rows: list[dict[str, Any]]) -> None:
    table.clear()
    keys = list(rows[0]) if rows else []
    table.setColumnCount(len(keys))
    table.setRowCount(len(rows))
    table.setHorizontalHeaderLabels(keys)
    for i, row in enumerate(rows):
        for j, k in enumerate(keys):
            item = QTableWidgetItem(str(row.get(k, "")))
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(i, j, item)
    table.resizeColumnsToContents()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("AlachAstroSoft")
        from derot.ui.derotate_tab import DerotateWidget
        from derot.ui.measure_tab import MeasureWidget
        from derot.ui.night_tab import NightWidget
        from derot.ui.process_tab import ProcessWidget

        self.ephemeris = EphemerisWidget()
        self.measure = MeasureWidget()
        self.derotate = DerotateWidget()
        self.night = NightWidget()
        tabs = QTabWidget()
        tabs.addTab(self.night, "Night")
        tabs.addTab(self.measure, "Measure")
        tabs.addTab(self.derotate, "Derotate")
        self.process = ProcessWidget()
        tabs.addTab(self.process, "Process")
        tabs.addTab(self.ephemeris, "Ephemeris")
        self.setCentralWidget(tabs)
        self.resize(1400, 700)


def main() -> None:
    import multiprocessing

    multiprocessing.freeze_support()  # the packaged app re-launches itself for worker processes
    if "--selftest" in sys.argv:
        from derot.ui.selftest import run

        i = sys.argv.index("--selftest")
        shot = Path(sys.argv[i + 1]) if len(sys.argv) > i + 1 else None
        sys.exit(run(shot))
    from derot.ui import theme

    inst = QApplication.instance()
    app = inst if isinstance(inst, QApplication) else QApplication(sys.argv)
    app.setApplicationName("AlachAstroSoft")
    theme.apply(app)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
