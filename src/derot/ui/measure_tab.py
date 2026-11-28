"""Measurement tab: auto-measure a folder, review every frame, correct by hand."""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QMouseEvent,
    QPainterPath,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsPathItem,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.pairs import StackPair, conv_suffix, pair_stacks
from derot.core.measure.batch import measure_session
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.measure.pairing import pair_jobs, raw_measurement, transfer_to_raw
from derot.core.measure.review import to_display, to_display_moons
from derot.core.measure.session import SessionSettings
from derot.ui.theme import Tokens, current_tokens
from derot.ui.widgets import SliderSpin
from derot.ui.worker import start_job
from derot.ui.zoomview import ZoomView, zoom_bar

HELP = (
    "Drag: move outline · Shift+wheel: radius · wheel: zoom · middle-drag: pan · "
    "⌘9 fit · ⌘0 100 % · arrows: nudge (Shift: 1 px) · [ ]: rotate · M: mirror · "
    "Enter: accept & next"
)


def measure_pairs(pairs: list[StackPair], progress: Any = None) -> Any:
    """Measure on the sharpened twin of each pair; the raw twin gets the same measurement."""
    settings = SessionSettings.load(pairs[0].primary.parent)
    jobs, _bad = pair_jobs(pairs, settings.planet, guess_planet)
    res = measure_session(jobs, settings, progress=progress)
    res.groups.append({"time_notes": transfer_to_raw(res, pairs)})
    return res


def save_pair(m: Measurement, pr: StackPair) -> None:
    """Sidecars for both files of a pair (the raw one records where it was measured)."""
    save_sidecar(m, pr.measure_path)
    if pr.paired:
        assert pr.raw is not None and pr.conv is not None
        m.pair = pr.raw.name
        save_sidecar(m, pr.conv)
        save_sidecar(raw_measurement(m, pr.raw, pr.conv), pr.raw)


class OverlayView(ZoomView):
    changed = Signal()
    accept_next = Signal()

    def __init__(self, tokens: Tokens) -> None:
        super().__init__()
        self.t = tokens
        self.limb = QGraphicsPathItem()
        self.guides = QGraphicsPathItem()
        self.pred = QGraphicsPathItem()
        for item, col, w in (
            (self.limb, tokens.astro, 1.2),
            (self.guides, tokens.astro, 0.6),
            (self.pred, tokens.run, 0.8),
        ):
            pen = QPen(QColor(col), w)
            pen.setCosmetic(True)
            item.setPen(pen)
            self.scene_.addItem(item)
        self.m: Measurement | None = None
        self.px_per_arcsec: float | None = None
        self._drag: QPointF | None = None
        self.moons = False  # lift faint moons in the display (planet untouched)

    def show_image(self, data: Any, m: Measurement | None, scale: float | None) -> None:
        disp = (to_display_moons(data, m) if self.moons else to_display(data))[..., ::-1].copy()
        self.m, self.px_per_arcsec = m, scale
        self.arcsec_per_px = (1.0 / scale) if scale else None
        self.set_array(disp, self._planet_rect(), keep_view=True)
        self.redraw()

    def _planet_rect(self) -> QRectF | None:
        m = self.m
        if m is None:
            return None
        r = m.eq_radius_px * (2.6 if m.target is Planet.SATURN else 1.35)
        return QRectF(m.center_x - r, m.center_y - r, 2 * r, 2 * r)

    def frame_planet(self) -> None:
        """Zoom to the planet (and rings), or the whole image if not measured yet."""
        self._fit_rect = self._planet_rect()
        self.fit()

    def redraw(self) -> None:
        m = self.m
        for item in (self.limb, self.guides, self.pred):
            item.setPath(QPainterPath())
        if m is None:
            return
        self.limb.setPath(_path(m.limb_polygon(720) + 0.5, closed=True))
        guides = QPainterPath()
        t = [i / 30 - 1 for i in range(61)]
        xs, ys = m.planet_to_image(t, [0.0] * len(t))
        guides.addPath(_path_xy(xs + 0.5, ys + 0.5))
        lat = [
            math.sin(-math.pi / 2 + i * math.pi / 60) * (1 - m.apparent_flattening)
            for i in range(61)
        ]
        xs, ys = m.planet_to_image([0.0] * len(lat), lat)
        guides.addPath(_path_xy(xs + 0.5, ys + 0.5))
        self.guides.setPath(guides)
        pred = QPainterPath()
        if m.target is Planet.SATURN:
            rg = saturn_rings(planet_geometry(Planet.SATURN, m.time))
            sb = abs(math.sin(math.radians(rg.b_earth_deg)))
            for e in rg.edges:
                if e.name in ("A outer", "B inner", "B outer"):
                    tt = [2 * math.pi * i / 240 for i in range(241)]
                    xs, ys = m.planet_to_image(
                        [e.semi_major_radii * math.cos(a) for a in tt],
                        [e.semi_major_radii * sb * math.sin(a) for a in tt],
                    )
                    pred.addPath(_path_xy(xs + 0.5, ys + 0.5))
        if self.px_per_arcsec:
            _, moons = moon_positions(m.target, m.time)
            for mo in moons:
                x, y = m.sky_to_image(
                    mo.offset.east_arcsec, mo.offset.north_arcsec, self.px_per_arcsec
                )
                pred.addEllipse(QPointF(float(x) + 0.5, float(y) + 0.5), 5, 5)
        self.pred.setPath(pred)

    # -- interaction ---------------------------------------------------------------------
    def wheelEvent(self, e: QWheelEvent) -> None:
        if self.m is not None and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.m.eq_radius_px *= 1.0 + 0.002 * (1 if e.angleDelta().y() > 0 else -1)
            self._edited()
            return
        super().wheelEvent(e)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.m is not None:
            self._drag = self.mapToScene(e.position().toPoint())
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._drag is not None and self.m is not None:
            p = self.mapToScene(e.position().toPoint())
            self.m.center_x += p.x() - self._drag.x()
            self.m.center_y += p.y() - self._drag.y()
            self._drag = p
            self._edited()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        self._drag = None
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        m = self.m
        if m is None:
            return super().keyPressEvent(e)
        step = 1.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.25
        k = e.key()
        if k == Qt.Key.Key_Left:
            m.center_x -= step
        elif k == Qt.Key.Key_Right:
            m.center_x += step
        elif k == Qt.Key.Key_Up:
            m.center_y -= step
        elif k == Qt.Key.Key_Down:
            m.center_y += step
        elif k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            m.eq_radius_px += 0.1
        elif k == Qt.Key.Key_Minus:
            m.eq_radius_px -= 0.1
        elif k == Qt.Key.Key_BracketLeft:
            m.rotation_deg += 0.5
        elif k == Qt.Key.Key_BracketRight:
            m.rotation_deg -= 0.5
        elif k == Qt.Key.Key_M:
            m.mirrored = not m.mirrored
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept_next.emit()
            return
        else:
            return super().keyPressEvent(e)
        self._edited()

    def _edited(self) -> None:
        if self.m is not None:
            self.m.method = "manual"
            self.m.needs_review = False
        self.redraw()
        self.changed.emit()


def _path(pts: Any, closed: bool = False) -> QPainterPath:
    return _path_xy(pts[:, 0], pts[:, 1], closed)


def _path_xy(xs: Any, ys: Any, closed: bool = False) -> QPainterPath:
    p = QPainterPath()
    p.moveTo(float(xs[0]), float(ys[0]))
    for x, y in zip(xs[1:], ys[1:], strict=True):
        p.lineTo(float(x), float(y))
    if closed:
        p.closeSubpath()
    return p


class MeasureWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.t = current_tokens()
        self.files: list[Path] = []  # measured file of each stack (the _conv twin if any)
        self.pairs: dict[Path, StackPair] = {}
        self.meas: dict[Path, Measurement] = {}
        self.scale: float | None = None
        self._thread: QThread | None = None

        open_btn = QPushButton("Open folder…")
        open_btn.clicked.connect(self.open_folder)
        self.auto_btn = QPushButton("Auto-measure all")
        self.auto_btn.setDefault(True)
        self.auto_btn.clicked.connect(self.auto_measure)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.show_row)
        self.status = QLabel("Open a night's folder of stacked images.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        left = QVBoxLayout()
        row = QHBoxLayout()
        row.addWidget(open_btn)
        row.addWidget(self.auto_btn)
        left.addLayout(row)
        left.addWidget(self.list, 1)
        left.addWidget(self.status)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(360)

        self.view = OverlayView(self.t)
        self.raw_toggle = QCheckBox("Raw")
        self.raw_toggle.setToolTip(
            "Show the frame over the raw (unsharpened) twin. Measuring uses the sharpened one."
        )
        self.raw_toggle.setEnabled(False)
        self.raw_toggle.toggled.connect(lambda _on: self.show_row(self.list.currentRow()))
        view_box = QVBoxLayout()
        vbar = QHBoxLayout()
        vbar.addWidget(zoom_bar(self.view), 1)
        vbar.addWidget(self.raw_toggle)
        self.moons_toggle = QCheckBox("Moons")
        self.moons_toggle.setToolTip("Brighten faint moons in the view; the planet is left as is")
        self.moons_toggle.toggled.connect(self._moons_toggled)
        vbar.addWidget(self.moons_toggle)
        view_box.addLayout(vbar)
        view_box.addWidget(self.view, 1)
        self.view.changed.connect(self.update_info)
        self.view.accept_next.connect(self.accept_next)

        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop)
        # outline controls: exact values, sliders, reset back to the fitted frame
        self.outline: dict[str, SliderSpin] = {
            "center_x": SliderSpin(0, 100, 0.05, 2),
            "center_y": SliderSpin(0, 100, 0.05, 2),
            "eq_radius_px": SliderSpin(1, 100, 0.05, 2),
            "rotation_deg": SliderSpin(-180, 180, 0.1, 1),
        }
        labels = {
            "center_x": "Centre x",
            "center_y": "Centre y",
            "eq_radius_px": "Radius",
            "rotation_deg": "North (°)",
        }
        outline_form = QFormLayout()
        outline_form.setContentsMargins(0, 0, 0, 0)
        for key, ss in self.outline.items():
            ss.valueChanged.connect(lambda v, k=key: self._outline_edited(k, v))
            outline_form.addRow(labels[key], ss)
        self.mirror_box = QCheckBox("Mirrored (E-W)")
        self.mirror_box.toggled.connect(self._mirror_edited)
        reset_all = QPushButton("Reset outline")
        reset_all.setToolTip("Back to the measurement this frame had when you opened it")
        reset_all.clicked.connect(self.reset_outline)
        outline_form.addRow(self.mirror_box)
        outline_form.addRow(reset_all)
        outline_box = QWidget()
        outline_box.setLayout(outline_form)
        self._outline_filling = False
        self._fitted: Measurement | None = None
        auto_one = QPushButton("Auto-fit this frame")
        auto_one.clicked.connect(self.autofit_current)
        accept = QPushButton("Accept && next")
        accept.clicked.connect(self.accept_next)
        help_l = QLabel(HELP)
        help_l.setObjectName("muted")
        help_l.setWordWrap(True)
        right = QVBoxLayout()
        right.addWidget(self.info)
        right.addWidget(QLabel("Outline"))
        right.addWidget(outline_box)
        right.addWidget(auto_one)
        right.addWidget(accept)
        right.addStretch()
        right.addWidget(help_l)
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setLayout(right)
        panel.setFixedWidth(340)

        lay = QHBoxLayout(self)
        lay.addWidget(lw)
        lay.addLayout(view_box, 1)
        lay.addWidget(panel)

    # -- data ----------------------------------------------------------------------------
    def open_folder(self, folder: str | None = None) -> None:
        path = folder or QFileDialog.getExistingDirectory(self, "Open folder")
        if not path:
            return
        d = Path(path)
        from derot.core.measure.session import is_winjupos_derotated

        found = sorted(
            f
            for f in d.iterdir()
            if f.suffix.lower() in IMAGE_SUFFIXES and not is_winjupos_derotated(f)
        )
        pairing = pair_stacks(found, conv_suffix(d))
        self.pairs = {pr.measure_path: pr for pr in pairing.pairs}
        self.files = list(self.pairs)
        self.meas = {}
        for f, pr in self.pairs.items():
            for cand in (f, pr.raw):
                if cand is not None and sidecar_path(cand).exists():
                    try:
                        self.meas[f] = load_sidecar(sidecar_path(cand))
                        break
                    except (ValueError, KeyError):
                        pass
        self.refresh_list()
        n_pairs = sum(pr.paired for pr in pairing.pairs)
        self.status.setText(
            f"{len(self.files)} images, {len(self.meas)} already measured."
            + (f" {n_pairs} raw + conv pairs (measured on _conv)." if n_pairs else "")
            + (f" {len(pairing.notes)} pairing notes." if pairing.notes else "")
        )
        if pairing.notes:
            self.status.setToolTip("\n".join(pairing.notes))
        if self.files:
            self.list.setCurrentRow(0)

    def refresh_list(self) -> None:
        cur = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for f in self.files:
            m = self.meas.get(f)
            if m is None:
                badge, col = "·", self.t.muted
            elif m.needs_review:
                badge, col = "review", self.t.run
            elif m.method == "manual":
                badge, col = "manual", self.t.ink
            else:
                badge, col = f"{m.quality:.2f}" if m.quality is not None else m.method, self.t.ink
            pr = self.pairs.get(f)
            tail = "   [raw + conv]" if pr is not None and pr.paired else ""
            item = QListWidgetItem(f"{badge:>6}   {f.name}{tail}")
            if pr is not None and pr.paired:
                item.setToolTip(f"raw: {pr.raw.name if pr.raw else ''}\nconv: {f.name}")
            item.setForeground(QColor(col))
            self.list.addItem(item)
        self.list.blockSignals(False)
        if 0 <= cur < len(self.files):
            self.list.setCurrentRow(cur)

    def show_row(self, row: int) -> None:
        if not 0 <= row < len(self.files):
            return
        f = self.files[row]
        pr = self.pairs.get(f)
        paired = pr is not None and pr.paired
        self.raw_toggle.setEnabled(paired)
        shown = pr.raw if (paired and pr is not None and self.raw_toggle.isChecked()) else f
        assert shown is not None
        data = read_image(shown).data
        m = self.meas.get(f)
        self._fitted = copy.deepcopy(m) if m is not None else None
        self.view.show_image(data, m, self.scale)
        self._outline_ranges(data.shape[1], data.shape[0])
        self.update_info()

    def _moons_toggled(self, on: bool) -> None:
        self.view.moons = on
        cur = self.view.m
        self.show_row(self.list.currentRow())
        if cur is not None:  # keep unsaved edits of the outline
            self.view.m = cur
            self.view.redraw()
            self.update_info()

    # -- outline controls ----------------------------------------------------------------
    def _outline_ranges(self, w: int, h: int) -> None:
        m = self.view.m
        r = m.eq_radius_px if m is not None else min(w, h) / 4
        self.outline["center_x"].setRange(-0.5 * w, 1.5 * w)
        self.outline["center_y"].setRange(-0.5 * h, 1.5 * h)
        self.outline["eq_radius_px"].setRange(max(1.0, 0.5 * r), 1.6 * r + 10)
        for key, ss in self.outline.items():
            ss.setDefault(getattr(self._fitted, key) if self._fitted is not None else ss.value())
        self._sync_outline()

    def _sync_outline(self) -> None:
        m = self.view.m
        self._outline_filling = True
        for key, ss in self.outline.items():
            ss.setEnabled(m is not None)
            if m is not None:
                ss.setValue(float(getattr(m, key)))
        self.mirror_box.setEnabled(m is not None)
        self.mirror_box.setChecked(bool(m and m.mirrored))
        self._outline_filling = False

    def _outline_edited(self, key: str, v: float) -> None:
        m = self.view.m
        if self._outline_filling or m is None:
            return
        setattr(m, key, float(v))
        self.view._edited()

    def _mirror_edited(self, on: bool) -> None:
        m = self.view.m
        if self._outline_filling or m is None or m.mirrored == on:
            return
        m.mirrored = on
        self.view._edited()

    def reset_outline(self) -> None:
        if self._fitted is None:
            return
        m = copy.deepcopy(self._fitted)
        self.view.m = m
        row = self.list.currentRow()
        if 0 <= row < len(self.files):
            self.meas[self.files[row]] = m
        self.view.redraw()
        self.update_info()

    def update_info(self) -> None:
        self._sync_outline()
        m = self.view.m
        if m is None:
            self.info.setText("<b>Not measured</b>")
            return
        q = "—" if m.quality is None else f"{m.quality:.2f}"
        self.info.setText(
            f"<div style='font-size:15px;font-weight:600'>{m.target.value.capitalize()}</div>"
            f"<div style='color:{self.t.muted}'>{m.time.utc.isot[:19]} UT · {m.method}</div><br>"
            f"centre {m.center_x:.2f}, {m.center_y:.2f} px<br>"
            f"radius {m.eq_radius_px:.2f} px<br>"
            f"north {m.rotation_deg:+.1f}° · {'mirrored' if m.mirrored else 'not mirrored'}<br>"
            f"quality {q}"
            + ("  <b style='color:" + self.t.run + "'>review</b>" if m.needs_review else "")
        )

    # -- actions -------------------------------------------------------------------------
    def auto_measure(self) -> None:
        if not self.files or self._thread is not None:
            return
        self.auto_btn.setEnabled(False)
        pairs = [self.pairs[f] for f in self.files]
        self._thread = start_job(
            self,
            lambda job: measure_pairs(pairs, job.progress.emit),
            self._done,
            self.status.setText,
        )

    def _done(self, res: Any) -> None:
        self._thread = None
        self.auto_btn.setEnabled(True)
        if isinstance(res, Exception):
            self.status.setText(f"Failed: {res}")
            return
        self.scale = res.px_per_arcsec
        for p, m in res.measurements.items():
            save_sidecar(m, p)
            if p in self.pairs or not self.pairs:
                self.meas[p] = m
        flagged = sum(m.needs_review for p, m in res.measurements.items() if p in self.meas)
        o = res.orientation
        self.status.setText(
            f"{len(self.meas)} measured, {flagged} to review, {len(res.failures)} failed."
            + (f' Scale {1 / self.scale:.4f}"/px.' if self.scale else "")
            + f" Orientation: {o.get('source')}."
        )
        self.refresh_list()
        self.show_row(self.list.currentRow())

    def autofit_current(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.files):
            return
        from derot.core.io.timestamps import capture_time
        from derot.core.measure.fit import FitError, FitOptions, fit_limb

        f = self.files[row]
        pr = self.pairs.get(f)
        when = pr.primary if pr is not None else f  # time from the raw file
        pl = guess_planet(when) or guess_planet(f) or SessionSettings.load(f.parent).planet
        if pl is None:
            QMessageBox.warning(self, "Measure", "Cannot tell the planet from the file name.")
            return
        prev = self.meas.get(f)
        opts = FitOptions(
            mirrored=prev.mirrored if prev else None,
            rotation_deg=prev.rotation_deg if prev else None,
        )
        try:
            ts = capture_time(when)
            m = fit_limb(read_image(f).data, pl, ts.time, ts.source.value, opts=opts).measurement
        except FitError as exc:
            QMessageBox.warning(self, "Measure", str(exc))
            return
        m.image = f.name
        self.meas[f] = m
        self.view.m = m
        self._fitted = copy.deepcopy(m)
        for key, ss in self.outline.items():
            ss.setDefault(float(getattr(m, key)))
        self.view.redraw()
        self.update_info()

    def accept_next(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.files):
            return
        f = self.files[row]
        m = self.view.m
        if m is not None:
            self.meas[f] = m
            pr = self.pairs.get(f)
            if pr is not None:
                save_pair(m, pr)
            else:
                save_sidecar(m, f)
        self.refresh_list()
        if row + 1 < len(self.files):
            self.list.setCurrentRow(row + 1)
