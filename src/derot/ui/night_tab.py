"""Night tab: drop night folders, pick a preset, process everything with progress and cancel."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from derot.core.batch import presets as presets_mod
from derot.core.batch.night import Group, discover, process_night


class _NightWorker(QObject):
    progress_event = Signal(object)
    finished = Signal()

    def __init__(self, plan: list[tuple[Path, Any, list[Group]]], cancel: threading.Event) -> None:
        super().__init__()
        self.plan = plan
        self.cancel = cancel

    def run(self) -> None:
        for folder, preset, groups in self.plan:
            if self.cancel.is_set():
                break
            self.progress_event.emit({"kind": "night", "folder": str(folder)})
            try:
                process_night(
                    [folder],
                    preset,
                    emit=self.progress_event.emit,
                    cancel=self.cancel,
                    groups=groups,
                )
            except Exception as exc:  # report and carry on with the next night
                self.progress_event.emit({"kind": "error", "group": folder.name, "text": str(exc)})
        self.finished.emit()


class NightWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.folders: list[Path] = []
        self.plan: list[tuple[Path, Any, list[Group]]] = []
        self._thread: QThread | None = None
        self._cancel = threading.Event()
        self._last_night: Path | None = None

        add = QPushButton("Add night folder…")
        add.clicked.connect(self.add_folder)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        self.preset = QComboBox()
        for name, p in presets_mod.available().items():
            self.preset.addItem(name, p)
            self.preset.setItemData(
                self.preset.count() - 1, p.description, Qt.ItemDataRole.ToolTipRole
            )
        self.preset.currentIndexChanged.connect(self.rescan)
        self.queue = QListWidget()
        self.queue.setMaximumHeight(90)
        hint = QLabel(
            "Drop night folders here. Stacks are found in sub-folders; processed/, "
            "animation/, derotated/ and WinJUPOS outputs are skipped."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.groups = QTableWidget(0, 5)
        self.groups.setHorizontalHeaderLabels(["Planet", "Frames", "Span (min)", "Size", "Folder"])
        self.groups.horizontalHeader().setStretchLastSection(True)
        self.groups.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.start = QPushButton("Process")
        self.start.setDefault(True)
        self.start.clicked.connect(self.run)
        self.stop = QPushButton("Cancel")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self._cancel.set)
        self.reveal = QPushButton("Reveal in Finder")
        self.reveal.setEnabled(False)
        self.reveal.clicked.connect(self.reveal_results)
        self.bar = QProgressBar()
        self.bar.setTextVisible(True)
        self.log = QListWidget()

        left = QVBoxLayout()
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(clear)
        left.addLayout(row)
        left.addWidget(self.queue)
        left.addWidget(hint)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Preset"))
        prow.addWidget(self.preset, 1)
        left.addLayout(prow)
        left.addWidget(self.groups, 1)
        brow = QHBoxLayout()
        for b in (self.start, self.stop, self.reveal):
            brow.addWidget(b)
        left.addLayout(brow)
        left.addWidget(self.bar)
        left.addWidget(self.log, 1)
        lw = QFrame()
        lw.setObjectName("panel")
        lw.setLayout(left)
        lw.setFixedWidth(560)

        self.summary = QLabel("The night's derotated images appear here.")
        self.summary.setObjectName("muted")
        self.summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.summary)
        scroll.setWidgetResizable(True)
        lay = QHBoxLayout(self)
        lay.addWidget(lw)
        lay.addWidget(scroll, 1)

    # -- folders --------------------------------------------------------------------------
    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e: QDropEvent) -> None:
        for url in e.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.is_dir():
                self.add_folder(str(p))

    def add_folder(self, folder: str | None = None) -> None:
        path = folder or QFileDialog.getExistingDirectory(self, "Add night folder")
        if not path:
            return
        p = Path(path)
        if p not in self.folders:
            self.folders.append(p)
            self.queue.addItem(str(p))
        self.rescan()

    def clear(self) -> None:
        self.folders.clear()
        self.queue.clear()
        self.rescan()

    def rescan(self) -> None:
        self.plan = []
        self.groups.setRowCount(0)
        base = self.preset.currentText() or None
        for folder in self.folders:
            try:
                p = presets_mod.resolve(base, folder)
            except ValueError as exc:
                self.log.addItem(f"{folder.name}: {exc}")
                continue
            groups, _notes = discover([folder], p)
            self.plan.append((folder, p, groups))
            for g in groups:
                r = self.groups.rowCount()
                self.groups.insertRow(r)
                rel = g.folder.relative_to(folder) if g.folder != folder else Path(g.folder.name)
                for c, v in enumerate(
                    (
                        g.planet.value.capitalize(),
                        str(len(g.files)),
                        f"{g.span_min:.1f}",
                        f"{g.size[0]} x {g.size[1]}",
                        f"{folder.name}/{rel}",
                    )
                ):
                    self.groups.setItem(r, c, QTableWidgetItem(v))
        self.groups.resizeColumnsToContents()
        n = sum(len(gs) for _, _, gs in self.plan)
        self.start.setEnabled(n > 0 and self._thread is None)

    # -- run ------------------------------------------------------------------------------
    def run(self) -> None:
        if self._thread is not None or not self.plan:
            return
        self._cancel.clear()
        total = sum(len(gs) for _, _, gs in self.plan)
        self.bar.setRange(0, total)
        self.bar.setValue(0)
        self.log.clear()
        self.start.setEnabled(False)
        self.stop.setEnabled(True)
        self._thread = QThread(self)
        self._worker = _NightWorker(self.plan, self._cancel)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress_event.connect(self.on_event)
        self._worker.finished.connect(self.on_finished)
        self._thread.start()

    def on_event(self, ev: dict[str, Any]) -> None:
        k = ev.get("kind")
        if k == "night":
            self._last_night = Path(ev["folder"])
            self.log.addItem(f"— {ev['folder']}")
        elif k == "step":
            self.bar.setFormat(f"{ev['group']}: {ev['step']}  (%v/%m groups)")
        elif k == "progress":
            self.log.addItem(f"  {ev['text']}")
        elif k == "error":
            self.log.addItem(f"  ERROR {ev['group']}: {ev['text']}")
        elif k == "group-done":
            e = ev["entry"]
            self.bar.setValue(self.bar.value() + 1)
            self.log.addItem(
                f"  ✓ {e['group']}: {e['measured']} measured "
                f"({e['flagged']} to review), {len(e['outputs'])} derotated"
            )
        elif k == "done":
            night = Path(ev["report"]["night"])
            png = night / "derot-night" / "summary.png"
            if png.exists():
                self.summary.setPixmap(QPixmap(str(png)))
        self.log.scrollToBottom()

    def on_finished(self) -> None:
        assert self._thread is not None
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        self.stop.setEnabled(False)
        self.start.setEnabled(True)
        self.reveal.setEnabled(self._last_night is not None)
        self.bar.setFormat("Cancelled" if self._cancel.is_set() else "Done  (%v/%m groups)")

    def reveal_results(self) -> None:
        if self._last_night is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_night / "derot-night")))
