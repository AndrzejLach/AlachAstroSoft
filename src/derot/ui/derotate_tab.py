"""Derotate tab: pick a measured night, a reference time and a window; preview and save."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from PySide6.QtCore import QRectF, Qt, QThread
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsPathItem,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    Derotated,
    FrameSelection,
    MeasuredImage,
    apply_selection,
    choose_frames,
    derotate_outputs,
    find_measured,
    run_derotation,
    series_epochs,
)
from derot.core.ephem.rotation import default_systems
from derot.core.io.images import read_image
from derot.core.measure.review import to_display, to_display_moons
from derot.ui.theme import current_tokens
from derot.ui.worker import start_job
from derot.ui.zoomview import ZoomView, zoom_bar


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
        self.outputs = QComboBox()
        self.outputs.addItem("Raw + preview", ("raw", "preview"))
        self.outputs.addItem("Raw only (main)", ("raw",))
        self.outputs.addItem("Preview only (_conv)", ("preview",))
        self.outputs.setToolTip(
            "Raw: derotated unsharpened stacks, for your final processing.\n"
            "Preview: the same derotation of the sharpened _conv stacks, to judge it right away."
        )
        self.show_raw = QCheckBox("Show raw result")
        self.show_raw.setToolTip("Compare the preview (sharpened inputs) with the raw result")
        self.show_raw.setEnabled(False)
        self.show_raw.toggled.connect(self._show_result)
        self._result: Derotated | None = None
        self.moons = QCheckBox("Moons")
        self.moons.setToolTip("Brighten faint moons in the view; the planet is left as is")
        self.moons.toggled.connect(lambda _on: self._reshow())
        self._shown: tuple[Any, Any, bool] | None = None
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
        form.addRow("Outputs", self.outputs)
        row = QHBoxLayout()
        for b in (preview, save, series):
            row.addWidget(b)
        form.addRow(row)
        form.addRow(self.status)
        self.frames = QTableWidget(0, 5)
        self.frames.setHorizontalHeaderLabels(["Use", "Frame (UT)", "Sharpness", "Fit", "Stacks"])
        self.frames.verticalHeader().setVisible(False)
        self.frames.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.frames.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.frames.itemChanged.connect(self._frame_toggled)
        self.frames.currentCellChanged.connect(lambda r, _c, _pr, _pc: self.preview_frame(r))
        self.frames.setToolTip("Click a frame to preview it")
        auto_sel = QPushButton("Auto select")
        auto_sel.setToolTip("Forget your ticks: leave out flagged and soft frames automatically")
        auto_sel.clicked.connect(self.auto_select)
        self.min_sharp = QDoubleSpinBox()
        self.min_sharp.setRange(0.0, 1.0)
        self.min_sharp.setSingleStep(0.05)
        self.min_sharp.setValue(0.5)
        self.min_sharp.setPrefix("min sharpness ")
        self.min_sharp.valueChanged.connect(self._min_sharp_changed)
        srow = QHBoxLayout()
        srow.addWidget(auto_sel)
        srow.addWidget(self.min_sharp, 1)
        side_lay = QVBoxLayout()
        side_lay.addLayout(form)
        side_lay.addWidget(QLabel("Frames"))
        side_lay.addWidget(self.frames, 1)
        side_lay.addLayout(srow)
        side = QFrame()
        side.setObjectName("panel")
        side.setLayout(side_lay)
        side.setFixedWidth(380)

        self.viewer = ZoomView()
        self._outline = QGraphicsPathItem()
        pen = QPen(QColor(current_tokens().astro), 1.0)
        pen.setCosmetic(True)
        self._outline.setPen(pen)
        self._outline.setZValue(1)
        self.viewer.scene_.addItem(self._outline)
        right = QVBoxLayout()
        bar = QHBoxLayout()
        bar.addWidget(zoom_bar(self.viewer), 1)
        bar.addWidget(self.moons)
        bar.addWidget(self.show_raw)
        right.addLayout(bar)
        right.addWidget(self.viewer, 1)
        lay = QHBoxLayout(self)
        lay.addWidget(side)
        lay.addLayout(right, 1)
        self.selection = FrameSelection()
        self._filling = False

    # -- helpers --------------------------------------------------------------------------
    def open_folder(self, folder: str | None = None) -> None:
        path = folder or QFileDialog.getExistingDirectory(self, "Open measured folder")
        if not path:
            return
        self.folder = Path(path)
        self.images, missing = find_measured([self.folder])
        self._cache.clear()
        self.selection = FrameSelection.load(self.folder)
        self.min_sharp.blockSignals(True)
        self.min_sharp.setValue(self.selection.min_sharpness)
        self.min_sharp.blockSignals(False)
        if self.images:
            apply_selection(self.images, self.selection)
        self._fill_frames()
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

    # -- frame selection ------------------------------------------------------------------
    def _fill_frames(self) -> None:
        self._filling = True
        self.frames.setRowCount(0)
        for mi in self.images:
            r = self.frames.rowCount()
            self.frames.insertRow(r)
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            use.setCheckState(Qt.CheckState.Checked if mi.selected else Qt.CheckState.Unchecked)
            use.setToolTip(mi.why or "used")
            self.frames.setItem(r, 0, use)
            when = QTableWidgetItem(mi.meas.time.utc.isot[11:19])
            when.setToolTip(mi.path.name + (f" — {mi.why}" if mi.why else ""))
            self.frames.setItem(r, 1, when)
            self.frames.setItem(r, 2, QTableWidgetItem(f"{mi.meas.fit.get('sharpness', 0):.0%}"))
            q = mi.meas.quality
            self.frames.setItem(r, 3, QTableWidgetItem("—" if q is None else f"{q:.2f}"))
            badge = QTableWidgetItem(mi.badge)
            badge.setToolTip(
                "\n".join(f"{k}: {p.name}" for k, p in (("raw", mi.raw), ("conv", mi.conv)) if p)
            )
            self.frames.setItem(r, 4, badge)
        self.frames.resizeColumnsToContents()
        self._filling = False
        n = sum(mi.selected for mi in self.images)
        if self.images:
            self.status.setText(f"{n} of {len(self.images)} frames in use.")

    def preview_frame(self, row: int) -> None:
        """Show one source frame (the sharpened twin if there is one) with its outline."""
        if self._filling or not 0 <= row < len(self.images):
            return
        mi = self.images[row]
        self._result = None
        self.show_raw.setEnabled(False)
        self.show_array(self._load(mi.measured_path), mi.meas, outline=True)
        self.status.setText(
            f"Frame {mi.meas.time.utc.isot[11:19]} UT · {mi.measured_path.name}"
            f" · sharpness {mi.meas.fit.get('sharpness', 0):.0%}"
            + (f" · {mi.why}" if mi.why else "")
        )

    def _frame_toggled(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != 0 or self.folder is None:
            return
        mi = self.images[item.row()]
        on = item.checkState() == Qt.CheckState.Checked
        tag = mi.tag
        self.selection.exclude = [t for t in self.selection.exclude if t != tag]
        self.selection.include = [t for t in self.selection.include if t != tag]
        (self.selection.include if on else self.selection.exclude).append(tag)
        self.selection.save(self.folder)
        apply_selection(self.images, self.selection)
        self._fill_frames()

    def _min_sharp_changed(self, v: float) -> None:
        if self.folder is None or not self.images:
            return
        self.selection.min_sharpness = float(v)
        self.selection.save(self.folder)
        apply_selection(self.images, self.selection)
        self._fill_frames()

    def auto_select(self) -> None:
        if self.folder is None:
            return
        self.selection.include, self.selection.exclude = [], []
        self.selection.save(self.folder)
        apply_selection(self.images, self.selection)
        self._fill_frames()

    def epoch(self) -> Time:
        t0, t1 = self.images[0].meas.time, self.images[-1].meas.time
        return t0 + (t1 - t0) * (self.slider.value() / 1000.0)

    def _update_time_label(self) -> None:
        if self.images:
            self.time_label.setText(f"{self.epoch().utc.isot[:19].replace('T', '  ')} UT")

    def options(self) -> DerotateOptions:
        return DerotateOptions(view=self.view.currentData(), system=self.system.currentData())

    def _load(self, path: Path) -> Any:
        if path not in self._cache:
            self._cache[path] = read_image(path).data
        return self._cache[path]

    def _run(self, fn: Any, done: Any) -> None:
        if self._thread is not None:
            return
        self._pending = done
        self._thread = start_job(
            self, lambda job: fn(job.progress.emit), self._finish, self.status.setText
        )

    def _finish(self, result: Any) -> None:
        done = self._pending
        self._thread = None
        if isinstance(result, Exception):
            self.status.setText(f"Failed: {result}")
            return
        done(result)

    # -- actions --------------------------------------------------------------------------
    def preview(self) -> None:
        if not self.images:
            return
        ep, opts, outs = self.epoch(), self.options(), self.outputs.currentData()
        chosen = choose_frames(self.images, ep, window_min=self.window_min.value())

        def work(progress: Any) -> Any:
            return derotate_outputs(chosen, ep, opts, outs, progress, self._load), len(chosen)

        def show(r: Any) -> None:
            d, n = r
            self._set_result(d)
            res = next(iter(d.results.values()))
            self.status.setText(
                f"{n} frames · {res.log['system']} · limb darkening "
                f"k={res.log['limb_darkening_k']} · reference frame "
                f"{res.log['reference_frame']}" + "".join(f"\n⚠ {w}" for w in d.warnings)
            )

        self._run(work, show)

    def save_one(self) -> None:
        if not self.images or self.folder is None:
            return
        ep, opts, outs = self.epoch(), self.options(), self.outputs.currentData()
        chosen = choose_frames(self.images, ep, window_min=self.window_min.value())
        out = self.folder / "derotated"

        def work(progress: Any) -> Any:
            return run_derotation(chosen, ep, opts, out, progress, outs, self._load)

        def shown(r: Any) -> None:
            d = Derotated(warnings=r.warnings)
            if r.main_result is not None:
                d.results["raw"] = r.main_result
            if r.preview_result is not None:
                d.results["preview"] = r.preview_result
            self._set_result(d)
            self.status.setText(
                "Saved "
                + ", ".join(p.name for p in r.paths)
                + "".join(f"\n⚠ {w}" for w in r.warnings)
            )

        self._run(work, shown)

    def save_series(self) -> None:
        if not self.images or self.folder is None:
            return
        opts, out = self.options(), self.folder / "derotated"
        outs = self.outputs.currentData()
        epochs = series_epochs(self.images, self.window_min.value(), self.every_min.value())
        win = self.window_min.value()

        def work(progress: Any) -> Any:
            paths, warnings = [], set()
            for i, ep in enumerate(epochs):
                progress(f"image {i + 1}/{len(epochs)}")
                chosen = choose_frames(self.images, ep, window_min=win)
                if chosen:
                    r = run_derotation(chosen, ep, opts, out, outputs=outs, load=self._load)
                    paths += r.paths
                    warnings |= set(r.warnings)
            return paths, sorted(warnings)

        def done(r: Any) -> None:
            paths, warnings = r
            self.status.setText(
                f"Saved {len(paths)} images to {out}" + "".join(f"\n⚠ {w}" for w in warnings)
            )

        self._run(work, done)

    def _set_result(self, d: Derotated) -> None:
        """Show the preview first (it is the one to judge); the toggle compares the raw one."""
        self._result = d
        both = "raw" in d.results and "preview" in d.results
        self.show_raw.blockSignals(True)
        self.show_raw.setEnabled(both)
        self.show_raw.setChecked("preview" not in d.results)
        self.show_raw.blockSignals(False)
        self._show_result()

    def _show_result(self) -> None:
        d = self._result
        if d is None or not d.results:
            return
        kind = "raw" if (self.show_raw.isChecked() or "preview" not in d.results) else "preview"
        res = d.results.get(kind) or next(iter(d.results.values()))
        self.show_array(res.image, res.measurement)

    def show_array(self, img: Any, meas: Any = None, outline: bool = False) -> None:
        self._shown = (img, meas, outline)
        arr = np.asarray(img)
        disp = to_display_moons(arr, meas) if self.moons.isChecked() else to_display(arr)
        disp = disp[..., ::-1].copy()
        rect = None
        if meas is not None:  # zoom to the planet (and Saturn's rings)
            r = meas.eq_radius_px * (2.5 if meas.target.value == "saturn" else 1.3)
            rect = QRectF(meas.center_x - r, meas.center_y - r, 2 * r, 2 * r)
            ra = meas.ephemeris.get("eq_diameter_arcsec")
            self.viewer.arcsec_per_px = (ra / 2 / meas.eq_radius_px) if ra else None
        self.viewer.set_array(disp, rect, keep_view=True)
        path = QPainterPath()
        if outline and meas is not None:
            pts = meas.limb_polygon(360) + 0.5
            path.moveTo(float(pts[0, 0]), float(pts[0, 1]))
            for x, y in pts[1:]:
                path.lineTo(float(x), float(y))
            path.closeSubpath()
        self._outline.setPath(path)

    def _reshow(self) -> None:
        if self._shown is not None:
            self.show_array(*self._shown)
