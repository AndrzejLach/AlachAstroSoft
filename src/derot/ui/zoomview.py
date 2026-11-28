"""Shared image viewer: fit, 100 %, zoom in/out, wheel zoom, pan. Used by every tab."""

from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QKeySequence, QMouseEvent, QPixmap, QShortcut, QWheelEvent
from PySide6.QtWidgets import (
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

ZOOM_STEPS = [
    0.1,
    0.125,
    0.167,
    0.25,
    0.33,
    0.5,
    0.67,
    1.0,
    1.5,
    2.0,
    3.0,
    4.0,
    6.0,
    8.0,
    12.0,
    16.0,
]


def array_to_qimage(rgb8: Any) -> QImage:
    a = np.ascontiguousarray(rgb8)
    h, w = a.shape[:2]
    if a.ndim == 2:
        return QImage(a.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
    return QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class ZoomView(QGraphicsView):
    """Wheel zooms around the cursor; middle-drag (or Space+drag) pans; ⌘9 fit, ⌘0 100 %,
    ⌘+ / ⌘- zoom. A small label shows the zoom factor (and scale if known)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.pix = QGraphicsPixmapItem()
        self.pix.setTransformationMode(Qt.TransformationMode.FastTransformation)
        self.scene_.addItem(self.pix)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.arcsec_per_px: float | None = None
        self._fit_rect: QRectF | None = None
        self._user_zoom = False
        self._pan_from: Any = None
        self.badge = QLabel(self)
        self.badge.setObjectName("muted")
        self.badge.move(8, 6)
        for keys, fn in (
            ("Ctrl+9", self.fit),
            ("Ctrl+0", self.actual),
            (QKeySequence.StandardKey.ZoomIn, self.zoom_in),
            (QKeySequence.StandardKey.ZoomOut, self.zoom_out),
            ("Ctrl+=", self.zoom_in),
        ):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # -- content --------------------------------------------------------------------------
    def set_pixmap(
        self, pm: QPixmap, fit_rect: QRectF | None = None, keep_view: bool = False
    ) -> None:
        self.pix.setPixmap(pm)
        self.scene_.setSceneRect(QRectF(pm.rect()))
        self._fit_rect = fit_rect
        if not (keep_view and self._user_zoom):
            self._user_zoom = False
            self.fit()

    def set_array(self, rgb8: Any, fit_rect: QRectF | None = None, keep_view: bool = False) -> None:
        self.set_pixmap(QPixmap.fromImage(array_to_qimage(rgb8)), fit_rect, keep_view)

    # -- zoom -----------------------------------------------------------------------------
    def zoom_factor(self) -> float:
        return float(self.transform().m11())

    def set_zoom(self, z: float) -> None:
        z = max(ZOOM_STEPS[0], min(ZOOM_STEPS[-1], z))
        self.resetTransform()
        self.scale(z, z)
        self._user_zoom = True
        self._update_badge()

    def zoom_in(self) -> None:
        z = self.zoom_factor()
        self.set_zoom(next((s for s in ZOOM_STEPS if s > z * 1.001), ZOOM_STEPS[-1]))

    def zoom_out(self) -> None:
        z = self.zoom_factor()
        self.set_zoom(next((s for s in reversed(ZOOM_STEPS) if s < z / 1.001), ZOOM_STEPS[0]))

    def actual(self) -> None:
        self.set_zoom(1.0)

    def fit(self) -> None:
        rect = self._fit_rect or self.scene_.sceneRect()
        if rect.isEmpty():
            return
        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        self._user_zoom = False
        self._update_badge()

    def _update_badge(self) -> None:
        z = self.zoom_factor()
        txt = f"{z * 100:.0f} %"
        if self.arcsec_per_px:
            txt += f" · {self.arcsec_per_px / z:.3f}″/screen px"
        self.badge.setText(txt)
        self.badge.adjustSize()

    # -- events ---------------------------------------------------------------------------
    def wheelEvent(self, e: QWheelEvent) -> None:
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.scale(f, f)
        self._user_zoom = True
        self._update_badge()

    def resizeEvent(self, e: Any) -> None:
        super().resizeEvent(e)
        if not self._user_zoom:
            self.fit()

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._pan_from is not None:
            d = e.position() - self._pan_from
            self._pan_from = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if self._pan_from is not None and e.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = None
            self.unsetCursor()
            return
        super().mouseReleaseEvent(e)


def zoom_bar(view: ZoomView) -> QWidget:
    """A row of Fit / 100 % / - / + buttons for a ZoomView."""
    bar = QWidget()
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(0, 0, 0, 0)
    for label, fn, tip in (
        ("Fit", view.fit, "⌘9"),
        ("100 %", view.actual, "⌘0"),
        ("-", view.zoom_out, "⌘-"),
        ("+", view.zoom_in, "⌘+"),
    ):
        b = QPushButton(label)
        b.setToolTip(tip)
        b.clicked.connect(fn)
        lay.addWidget(b)
    lay.addStretch()
    return bar
