"""Process tab: post-process any image (derotated or not) with manual or automatic steps."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QRectF, QThread, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from derot.core.ephem.bodies import Planet
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.measure.model import Measurement
from derot.core.postprocess import ops
from derot.core.postprocess.palette import builtin_palettes
from derot.core.postprocess.recipe import BUILTINS, Recipe, apply, builtin, resolve
from derot.core.postprocess.run import (
    PROC_SUFFIX,
    measurement_for,
    process_file,
    process_files,
)
from derot.ui.widgets import SliderSpin
from derot.ui.worker import start_job
from derot.ui.zoomview import ZoomView, zoom_bar

# (step, field, index or None, label, min, max, single step, decimals)
CONTROLS: dict[str, list[tuple[str, int | None, str, float, float, float, int]]] = {
    "align": [
        ("shifts", 0, "R shift x/y", -5, 5, 0.05, 2),
        ("shifts", 1, "B shift x/y", -5, 5, 0.05, 2),
    ],
    "denoise": [("strength", None, "Strength", 0, 4, 0.1, 2)],
    "deconv": [
        ("sigma", None, "PSF width (px)", 0.3, 6, 0.1, 2),
        ("iterations", None, "Iterations", 0, 60, 1, 0),
        ("damping", None, "Damping", 0, 0.9, 0.05, 2),
    ],
    "wavelets": [("gains", i, f"Layer {i + 1} gain", 0, 4, 0.05, 2) for i in range(6)],
    "dering": [
        ("strength", None, "Strength", 0, 1, 0.05, 2),
        ("width_px", None, "Edge width (px)", 1, 12, 0.5, 1),
    ],
    "levels": [
        ("black", None, "Black point", 0, 0.5, 0.001, 3),
        ("white", None, "White point", 0.05, 1, 0.005, 3),
        ("gamma", None, "Gamma", 0.3, 3, 0.05, 2),
        ("brightness", None, "Brightness", -0.5, 0.5, 0.01, 2),
        ("contrast", None, "Contrast", -0.8, 1.5, 0.02, 2),
    ],
    "local_contrast": [
        ("strength", None, "Strength", 0, 2, 0.05, 2),
        ("radius_px", None, "Radius (px)", 1, 60, 0.5, 1),
    ],
    "color": [
        ("gains", 0, "Red", 0.3, 2.5, 0.01, 3),
        ("gains", 1, "Green", 0.3, 2.5, 0.01, 3),
        ("gains", 2, "Blue", 0.3, 2.5, 0.01, 3),
        ("saturation", None, "Saturation", 0, 2.5, 0.05, 2),
        ("hue_deg", None, "Hue (°)", -30, 30, 0.5, 1),
        ("palette_strength", None, "Palette strength", 0, 1, 0.05, 2),
    ],
    "moons": [
        ("strength", None, "Lift", 0, 1, 0.01, 2),
        ("protect_px", None, "Limb guard (px)", 1, 60, 0.5, 1),
    ],
}
TITLES = {
    "align": "RGB alignment",
    "denoise": "Denoise",
    "deconv": "Deconvolution",
    "wavelets": "Wavelets",
    "dering": "Deringing",
    "levels": "Levels",
    "local_contrast": "Local contrast (HDR)",
    "color": "Colour",
    "moons": "Highlight moons",
}


class ProcessWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.path: Path | None = None
        self.img: ops.F32 | None = None
        self.meas: Measurement | None = None
        self.planet: Planet | None = None
        self.recipe = Recipe()
        self.result: ops.F32 | None = None
        self._thread: QThread | None = None
        self._again = False
        self._updating = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.rerender)

        open_img = QPushButton("Open image…")
        open_img.clicked.connect(self.open_image)
        open_dir = QPushButton("Open folder…")
        open_dir.clicked.connect(self.open_folder)
        self.files = QListWidget()
        self.files.setMaximumHeight(120)
        self.files.currentTextChanged.connect(self._file_chosen)
        self.recipe_box = QComboBox()
        self.recipe_box.addItems(list(BUILTINS))
        self.recipe_box.activated.connect(
            lambda _i: self.use_builtin(self.recipe_box.currentText())
        )
        auto_all = QPushButton("Auto all")
        auto_all.setDefault(True)
        auto_all.clicked.connect(self.auto_all)

        steps = QVBoxLayout()
        self.groups: dict[str, QGroupBox] = {}
        self.autos: dict[str, QCheckBox] = {}
        self.spins: dict[tuple[str, str, int | None, int], SliderSpin] = {}
        for step, ctrls in CONTROLS.items():
            box = QGroupBox(TITLES[step])
            box.setCheckable(True)
            box.toggled.connect(lambda on, st=step: self._enable(st, on))
            form = QFormLayout(box)
            auto = QCheckBox("Auto")
            auto.toggled.connect(lambda on, st=step: self._auto(st, on))
            form.addRow(auto)
            self.autos[step] = auto
            for fld, idx, label, lo, hi, stp, dec in ctrls:
                parts = 2 if step == "align" else 1
                col = QVBoxLayout()
                col.setSpacing(2)
                for k in range(parts):
                    sp = SliderSpin(lo, hi, stp, dec)
                    sp.valueChanged.connect(lambda v, key=(step, fld, idx, k): self._edited(key, v))
                    self.spins[(step, fld, idx, k)] = sp
                    col.addWidget(sp)
                form.addRow(label, col)
            if step == "color":
                self.palette_box = QComboBox()
                self.palette_box.addItem("Planet's own", "planet")
                self.palette_box.addItem("None", "none")
                for name in builtin_palettes():
                    self.palette_box.addItem(f"{name.capitalize()} (NASA)", name)
                self.palette_box.addItem("Reference image…", "file")
                self.palette_box.activated.connect(self._palette_chosen)
                form.addRow("Palette", self.palette_box)
            self.groups[step] = box
            steps.addWidget(box)
        steps.addStretch()
        inner = QWidget()
        inner.setLayout(steps)
        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)

        save = QPushButton("Save image")
        save.clicked.connect(self.save_image)
        batch = QPushButton("Apply to folder")
        batch.clicked.connect(self.apply_folder)
        save_r = QPushButton("Save recipe…")
        save_r.clicked.connect(self.save_recipe)
        load_r = QPushButton("Load recipe…")
        load_r.clicked.connect(self.load_recipe)
        self.status = QLabel("Open an image or a folder of derotated images.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        left = QVBoxLayout()
        r1 = QHBoxLayout()
        r1.addWidget(open_img)
        r1.addWidget(open_dir)
        left.addLayout(r1)
        left.addWidget(self.files)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel("Recipe"))
        r2.addWidget(self.recipe_box, 1)
        r2.addWidget(auto_all)
        left.addLayout(r2)
        left.addWidget(scroll, 1)
        r3 = QHBoxLayout()
        for b in (save, batch):
            r3.addWidget(b)
        left.addLayout(r3)
        r4 = QHBoxLayout()
        for b in (load_r, save_r):
            r4.addWidget(b)
        left.addLayout(r4)
        left.addWidget(self.status)
        side = QFrame()
        side.setObjectName("panel")
        side.setLayout(left)
        side.setFixedWidth(460)

        self.viewer = ZoomView()
        self.original = QPushButton("Show original")
        self.original.setCheckable(True)
        self.original.toggled.connect(lambda _on: self._show())
        top = QHBoxLayout()
        top.addWidget(zoom_bar(self.viewer), 1)
        top.addWidget(self.original)
        right = QVBoxLayout()
        right.addLayout(top)
        right.addWidget(self.viewer, 1)
        lay = QHBoxLayout(self)
        lay.addWidget(side)
        lay.addLayout(right, 1)
        self._load_controls()
        self._capture_defaults()

    # -- files --------------------------------------------------------------------------
    def open_image(self, path: str | None = None) -> None:
        p = (
            path
            or QFileDialog.getOpenFileName(
                self, "Open image", "", "Images (*.tif *.tiff *.png *.fits *.fit)"
            )[0]
        )
        if p:
            self.load(Path(p))

    def open_folder(self, folder: str | None = None) -> None:
        d = folder or QFileDialog.getExistingDirectory(self, "Open folder")
        if not d:
            return
        self.folder = Path(d)
        self.files.clear()
        for f in sorted(Path(d).iterdir()):
            if f.suffix.lower() in IMAGE_SUFFIXES and PROC_SUFFIX not in f.stem:
                self.files.addItem(f.name)
        if self.files.count():
            self.files.setCurrentRow(0)

    def _file_chosen(self, name: str) -> None:
        if name and getattr(self, "folder", None):
            self.load(self.folder / name)

    def load(self, path: Path) -> None:
        self.path = path
        self.img, _ = ops.to_float(read_image(path).data)
        self.meas = measurement_for(path)
        self.planet = self.meas.target if self.meas else guess_planet(path)
        if self.meas is not None:
            ra = self.meas.ephemeris.get("eq_diameter_arcsec")
            self.viewer.arcsec_per_px = ra / 2 / self.meas.eq_radius_px if ra else None
        self.result = None
        self.auto_all() if self._is_auto() else self.rerender()

    def _is_auto(self) -> bool:
        return any(getattr(getattr(self.recipe, s), "auto", False) for s in CONTROLS)

    # -- recipe <-> controls ------------------------------------------------------------
    def _load_controls(self) -> None:
        self._updating = True
        for step in CONTROLS:
            st = getattr(self.recipe, step)
            self.groups[step].setChecked(st.enabled)
            self.autos[step].setChecked(st.auto)
        for (step, fld, idx, k), sp in self.spins.items():
            v = getattr(getattr(self.recipe, step), fld)
            if idx is not None:
                v = v[idx]
            if isinstance(v, list):
                v = v[k]
            sp.setValue(float(v))
        self._updating = False

    def _capture_defaults(self) -> None:
        for sp in self.spins.values():
            sp.setDefault(sp.value())

    def _edited(self, key: tuple[str, str, int | None, int], v: float) -> None:
        if self._updating:
            return
        step, fld, idx, k = key
        st = getattr(self.recipe, step)
        cur = getattr(st, fld)
        if idx is None:
            setattr(st, fld, int(v) if fld == "iterations" else float(v))
        elif isinstance(cur[idx], list):
            cur[idx][k] = float(v)
        else:
            cur[idx] = float(v)
        st.auto = False
        self._updating = True
        self.autos[step].setChecked(False)
        self._updating = False
        self._timer.start()

    def _enable(self, step: str, on: bool) -> None:
        if not self._updating:
            getattr(self.recipe, step).enabled = on
            self._timer.start()

    def _auto(self, step: str, on: bool) -> None:
        if self._updating:
            return
        getattr(self.recipe, step).auto = on
        if on:
            self.auto_all(keep_manual=True)

    def _palette_chosen(self, _i: int) -> None:
        choice = self.palette_box.currentData()
        if choice == "file":
            p = QFileDialog.getOpenFileName(
                self, "Reference image", "", "Images (*.tif *.tiff *.png *.jpg *.jpeg)"
            )[0]
            if not p:
                return
            choice = p
        self.recipe.color.palette = choice
        self._timer.start()

    def use_builtin(self, name: str) -> None:
        self.recipe = builtin(name)
        self.auto_all()
        if self.img is None:
            self._capture_defaults()

    def auto_all(self, keep_manual: bool = False) -> None:
        """Fill every auto step from the image (manual steps keep their numbers)."""
        if self.img is None:
            self._load_controls()
            return
        if not keep_manual:
            for s in CONTROLS:
                getattr(self.recipe, s).auto = True
        resolved, facts = resolve(self.recipe, self.img, self.meas, self.planet)
        autos = {s: getattr(self.recipe, s).auto for s in CONTROLS}
        self.recipe = resolved
        for s, a in autos.items():
            getattr(self.recipe, s).auto = a
        self._load_controls()
        if not keep_manual:  # these are the defaults the reset buttons return to
            self._capture_defaults()
        self.status.setText(
            f"Auto: S/N {facts['snr']:.0f}, seeing {facts['seeing_sigma_px']:.1f} px"
            f"{', ' + str(facts['planet']) if facts['planet'] else ''}"
        )
        self.rerender()

    # -- rendering ----------------------------------------------------------------------
    def rerender(self) -> None:
        if self.img is None:
            return
        if self._thread is not None:
            self._again = True
            return
        manual = self.recipe.manual()  # numbers are already resolved; render exactly them
        img, m, pl = self.img, self.meas, self.planet
        self._thread = start_job(self, lambda job: apply(manual, img, m, pl), self._rendered)
        self.status.setText("Rendering…")

    def _rendered(self, result: Any) -> None:
        self._thread = None
        if isinstance(result, Exception):
            self.status.setText(f"Failed: {result}")
        else:
            self.result = result
            self.status.setText(f"{self.path.name if self.path else ''}: ready")
            self._show()
        if self._again:
            self._again = False
            self.rerender()

    def _show(self) -> None:
        src = self.img if (self.original.isChecked() or self.result is None) else self.result
        if src is None:
            return
        a = np.clip(src, 0, 1)
        if a is self.img:  # stretch the untouched original for viewing
            a = np.clip(a / max(float(np.percentile(a, 99.8)), 1e-6), 0, 1)
        rgb8 = (a * 255).astype(np.uint8)
        rect = None
        if self.meas is not None:
            m = self.meas
            r = m.eq_radius_px * (2.5 if m.target is Planet.SATURN else 1.25)
            rect = QRectF(m.center_x - r, m.center_y - r, 2 * r, 2 * r)
        self.viewer.set_array(rgb8, rect, keep_view=True)

    # -- output -------------------------------------------------------------------------
    def save_image(self) -> None:
        if self.path is None:
            return
        target, _, _ = process_file(self.path, self.recipe.manual(), png=True)
        self.status.setText(f"Saved {target.name} (+ PNG and settings)")

    def apply_folder(self) -> None:
        folder = getattr(self, "folder", None) or (self.path.parent if self.path else None)
        if folder is None:
            return
        # auto steps re-measure every image; manual ones use exactly these numbers
        done = process_files([folder], self.recipe, png=True, overwrite=True)
        self.status.setText(f"Processed {len(done)} images in {folder.name}")

    def save_recipe(self) -> None:
        p = QFileDialog.getSaveFileName(self, "Save recipe", "recipe.json", "Recipe (*.json)")[0]
        if p:
            self.recipe.name = Path(p).stem
            self.recipe.save(Path(p))

    def load_recipe(self) -> None:
        p = QFileDialog.getOpenFileName(self, "Load recipe", "", "Recipe (*.json)")[0]
        if p:
            self.recipe = Recipe.load(Path(p))
            self.auto_all(keep_manual=True)
