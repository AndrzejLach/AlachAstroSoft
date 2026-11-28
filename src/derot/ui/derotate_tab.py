"""Derotate tab: pick a measured night, a reference time and a window; preview and save."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from PySide6.QtCore import QObject, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from derot.core.derotate.engine import DerotateOptions, Frame, derotate
from derot.core.derotate.session import (
    MeasuredImage,
    choose_frames,
    find_measured,
    run_derotation,
    series_epochs,
)
from derot.core.ephem.rotation import default_systems
from derot.core.io.images import read_image
from derot.core.measure.review import to_display


class _Job(QObject):
    done = Signal(object)
    progress = Signal(str)

    def __init__(self, fn: Any) -> None:
        super().__init__()
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn(self.progress.emit))
        except Exception as exc:  # report any failure in the UI
            self.done.emit(exc)


class DerotateWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.images: list[MeasuredImage] = []
        self.folder: Path | None = None
        self._thread: QThread | None = None
        self._cache: dict[Path, Any] = {}

        open_btn = QPushButton("Open measured folder…")
        open_btn.clicked.connect(self.open_folder)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(500)
        self.slider.valueChanged.connect(self._update_time_label)
        self.time_label = QLabel("—")
        self.window_min = QDoubleSpinBox()
        self.window_min.setRange(0.5, 240)
        self.window_min.setValue(20)
        self.window_min.setSuffix(" min")
        self.every_min = QDoubleSpinBox()
        self.every_min.setRange(0.5, 60)
        self.every_min.setValue(2)
        self.every_min.setSuffix(" min")
        self.system = QComboBox()
        self.view = QComboBox()
        self.view.addItem("Corrected (unmirrored, axis up)", "corrected")
        self.view.addItem("As captured", "captured")
        preview = QPushButton("Preview")
        preview.setDefault(True)
        preview.clicked.connect(self.preview)
        save = QPushButton("Save image")
        save.clicked.connect(self.save_one)
        series = QPushButton("Save series")
        series.clicked.connect(self.save_series)
        self.status = QLabel("Open a folder measured with the Measure tab or `derot measure`.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow(open_btn)
        form.addRow("Reference", self.slider)
        form.addRow("", self.time_label)
        form.addRow("Window", self.window_min)
        form.addRow("Series step", self.every_min)
        form.addRow("System", self.system)
        form.addRow("View", self.view)
        row = QHBoxLayout()
        for b in (preview, save, series):
            row.addWidget(b)
        form.addRow(row)
        form.addRow(self.status)
        side = QFrame()
        side.setObjectName("panel")
        side.setLayout(form)
        side.setFixedWidth(340)

        self.scene = QGraphicsScene(self)
        self.pix = QGraphicsPixmapItem()
        self.scene.addItem(self.pix)
        self.viewer = QGraphicsView(self.scene)
        lay = QHBoxLayout(self)
        lay.addWidget(side)
        lay.addWidget(self.viewer, 1)

    # -- helpers --------------------------------------------------------------------------
    def open_folder(self, folder: str | None = None) -> None:
        path = folder or QFileDialog.getExistingDirectory(self, "Open measured folder")
        if not path:
            return
        self.folder = Path(path)
        self.images, missing = find_measured([self.folder])
        self._cache.clear()
        self.system.clear()
        if not self.images:
            self.status.setText("No measured images here. Measure them first.")
            return
        for s in default_systems(self.images[0].meas.target):
            self.system.addItem(f"System {s.name}" if s.name != "IAU" else "IAU", s)
        idx = self.system.count() - 1
        if self.images[0].meas.target.value == "jupiter":
            idx = 1  # System II by default
        self.system.setCurrentIndex(idx)
        span = (self.images[-1].meas.time - self.images[0].meas.time).sec / 60
        self.status.setText(
            f"{len(self.images)} measured frames over {span:.1f} min"
            + (f"; {len(missing)} not measured" if missing else "")
            + "."
        )
        self._update_time_label()

    def epoch(self) -> Time:
        t0, t1 = self.images[0].meas.time, self.images[-1].meas.time
        return t0 + (t1 - t0) * (self.slider.value() / 1000.0)

    def _update_time_label(self) -> None:
        if self.images:
            self.time_label.setText(f"{self.epoch().utc.isot[:19].replace('T', '  ')} UT")

    def options(self) -> DerotateOptions:
        return DerotateOptions(view=self.view.currentData(), system=self.system.currentData())

    def _frames(self, chosen: list[MeasuredImage]) -> list[Frame]:
        out = []
        for mi in chosen:
            if mi.path not in self._cache:
                self._cache[mi.path] = read_image(mi.path).data
            out.append(Frame(self._cache[mi.path], mi.meas, mi.path.name))
        return out

    def _run(self, fn: Any, done: Any) -> None:
        if self._thread is not None:
            return
        self._thread = QThread(self)
        self._job = _Job(fn)
        self._job.moveToThread(self._thread)
        self._thread.started.connect(self._job.run)
        self._job.progress.connect(self.status.setText)
        self._pending = done
        # bound method of this (GUI-thread) widget -> queued call on the GUI thread
        self._job.done.connect(self._finish)
        self._thread.start()

    def _finish(self, result: Any) -> None:
        done = self._pending
        assert self._thread is not None
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        if isinstance(result, Exception):
            self.status.setText(f"Failed: {result}")
            return
        done(result)

    # -- actions --------------------------------------------------------------------------
    def preview(self) -> None:
        if not self.images:
            return
        ep, opts = self.epoch(), self.options()
        chosen = choose_frames(self.images, ep, window_min=self.window_min.value())

        def work(progress: Any) -> Any:
            return derotate(self._frames(chosen), ep, opts, progress), len(chosen)

        def show(r: Any) -> None:
            res, n = r
            self.show_array(res.image, res.measurement)
            self.status.setText(
                f"{n} frames · {res.log['system']} · limb darkening "
                f"k={res.log['limb_darkening_k']} · reference frame "
                f"{res.log['reference_frame']}"
            )

        self._run(work, show)

    def save_one(self) -> None:
        if not self.images or self.folder is None:
            return
        ep, opts = self.epoch(), self.options()
        chosen = choose_frames(self.images, ep, window_min=self.window_min.value())
        out = self.folder / "derotated"

        def shown(r: Any) -> None:
            self.show_array(r[1].image, r[1].measurement)
            self.status.setText(f"Saved {r[0]}")

        self._run(lambda progress: run_derotation(chosen, ep, opts, out, progress), shown)

    def save_series(self) -> None:
        if not self.images or self.folder is None:
            return
        opts, out = self.options(), self.folder / "derotated"
        epochs = series_epochs(self.images, self.window_min.value(), self.every_min.value())
        win = self.window_min.value()

        def work(progress: Any) -> Any:
            paths = []
            for i, ep in enumerate(epochs):
                progress(f"image {i + 1}/{len(epochs)}")
                chosen = choose_frames(self.images, ep, window_min=win)
                if chosen:
                    paths.append(run_derotation(chosen, ep, opts, out)[0])
            return paths

        self._run(work, lambda paths: self.status.setText(f"Saved {len(paths)} images to {out}"))

    def show_array(self, img: Any, meas: Any = None) -> None:
        disp = to_display(np.asarray(img))[..., ::-1].copy()
        h, w = disp.shape[:2]
        qimg = QImage(disp.data, w, h, 3 * w, QImage.Format.Format_RGB888)
        self.pix.setPixmap(QPixmap.fromImage(qimg.copy()))
        self.scene.setSceneRect(QRectF(0, 0, w, h))
        rect = self.scene.sceneRect()
        if meas is not None:  # zoom to the planet (and Saturn's rings)
            r = meas.eq_radius_px * (2.5 if meas.target.value == "saturn" else 1.3)
            rect = QRectF(meas.center_x - r, meas.center_y - r, 2 * r, 2 * r)
        self.viewer.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
