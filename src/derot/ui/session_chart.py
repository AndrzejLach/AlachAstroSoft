"""Score-over-time chart of a session: chosen stacks, the derotation window, the reference time
and the planet's altitude. Click a stack to put it in or out."""

from __future__ import annotations

from typing import Any

from astropy.time import Time, TimeDelta
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from derot.ui.theme import current_tokens


class SessionChart(QWidget):
    toggled = Signal(str)  # stack tag

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMouseTracking(True)
        self.points: list[dict[str, Any]] = []  # tag, minutes, score, altitude, included
        self.t0: Time | None = None
        self.ref_min: float | None = None
        self.half_min: float | None = None
        self.rec_ref_min: float | None = None
        self._hover: str | None = None
        self.empty_text = "Open a session to see its analysis"

    # -- data -------------------------------------------------------------------------------
    def set_session(self, analysis: Any, included: set[str]) -> None:
        self.t0 = analysis.stacks[0].time if analysis.stacks else None
        self.points = [
            {
                "tag": s.tag,
                "min": self.minutes(s.time),
                "score": s.score,
                "alt": s.sky.altitude_deg,
                "in": s.tag in included,
                "label": s.time_utc[11:19],
            }
            for s in analysis.stacks
        ]
        self.update()

    def minutes(self, t: Time) -> float:
        return 0.0 if self.t0 is None else float((t - self.t0).sec) / 60.0

    def set_included(self, included: set[str]) -> None:
        for p in self.points:
            p["in"] = p["tag"] in included
        self.update()

    def set_window(
        self, ref: Time | None, half_min: float | None, rec_ref: Time | None = None
    ) -> None:
        self.ref_min = None if ref is None else self.minutes(ref)
        self.half_min = half_min
        self.rec_ref_min = None if rec_ref is None else self.minutes(rec_ref)
        self.update()

    # -- geometry ---------------------------------------------------------------------------
    def _plot(self) -> QRectF:
        return QRectF(40, 12, max(10, self.width() - 84), max(10, self.height() - 38))

    def _span(self) -> tuple[float, float]:
        if not self.points:
            return 0.0, 1.0
        lo = min(p["min"] for p in self.points)
        hi = max(p["min"] for p in self.points)
        pad = max(1.0, 0.04 * (hi - lo))
        return lo - pad, hi + pad

    def _x(self, m: float) -> float:
        r, (lo, hi) = self._plot(), self._span()
        return r.left() + (m - lo) / max(hi - lo, 1e-9) * r.width()

    def _y(self, v: float, top: float = 100.0) -> float:
        r = self._plot()
        return r.bottom() - max(0.0, min(v, top)) / top * r.height()

    def _hit(self, pos: QPointF) -> str | None:
        best, dist = None, 12.0
        for p in self.points:
            d = ((self._x(p["min"]) - pos.x()) ** 2 + (self._y(p["score"]) - pos.y()) ** 2) ** 0.5
            if d < dist:
                best, dist = p["tag"], d
        return best

    # -- events -----------------------------------------------------------------------------
    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        tag = self._hit(e.position())
        if tag != self._hover:
            self._hover = tag
            p = next((q for q in self.points if q["tag"] == tag), None)
            self.setToolTip(
                ""
                if p is None
                else f"{p['label']} UT · score {p['score']:.0f}"
                + (f" · altitude {p['alt']:.0f}°" if p["alt"] is not None else "")
                + (" · in" if p["in"] else " · out")
                + "\nclick to put it "
                + ("out" if p["in"] else "in")
            )
            self.setCursor(Qt.CursorShape.PointingHandCursor if tag else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, e: QMouseEvent) -> None:
        tag = self._hit(e.position())
        if tag and e.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit(tag)

    # -- painting ---------------------------------------------------------------------------
    def paintEvent(self, _e: QPaintEvent) -> None:
        t = current_tokens()
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.fillRect(self.rect(), QColor(t.panel))
        r = self._plot()
        muted, ink, line = QColor(t.muted), QColor(t.ink), QColor(t.line)
        if not self.points:
            qp.setPen(muted)
            qp.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        # window and reference
        if self.ref_min is not None and self.half_min is not None:
            band = QColor(t.astro)
            band.setAlpha(28)
            x0, x1 = self._x(self.ref_min - self.half_min), self._x(self.ref_min + self.half_min)
            qp.fillRect(
                QRectF(
                    max(x0, r.left()), r.top(), min(x1, r.right()) - max(x0, r.left()), r.height()
                ),
                band,
            )
        # grid
        qp.setPen(QPen(line, 1))
        for v in (0, 50, 100):
            qp.drawLine(QPointF(r.left(), self._y(v)), QPointF(r.right(), self._y(v)))
        qp.setPen(muted)
        f = qp.font()
        f.setPointSizeF(max(8.0, f.pointSizeF() - 2))
        qp.setFont(f)
        for v in (0, 50, 100):
            qp.drawText(
                QRectF(0, self._y(v) - 8, 34, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{v}",
            )
        qp.drawText(QRectF(r.left() + 4, r.top() + 2, 120, 14), Qt.AlignmentFlag.AlignLeft, "score")
        # altitude, right axis 0-90
        alts = [(p["min"], p["alt"]) for p in self.points if p["alt"] is not None]
        if alts:
            orange = QColor(t.run)
            path = QPainterPath()
            for i, (m, a) in enumerate(alts):
                pt = QPointF(self._x(m), self._y(a, 90.0))
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            qp.setPen(QPen(orange, 1.2, Qt.PenStyle.DashLine))
            qp.drawPath(path)
            qp.setPen(orange)
            for v in (0, 45, 90):
                qp.drawText(
                    QRectF(r.right() + 4, self._y(v, 90.0) - 8, 40, 16),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    f"{v}°",
                )
            qp.drawText(QRectF(r.right() - 80, 0, 120, 12), Qt.AlignmentFlag.AlignRight, "altitude")
        # time axis labels
        qp.setPen(muted)
        if self.t0 is not None:
            lo, hi = self._span()
            for k in range(5):
                m = lo + (hi - lo) * (k + 0.5) / 5
                lab = (self.t0 + TimeDelta(m * 60.0, format="sec")).utc.isot[11:16]
                qp.drawText(
                    QRectF(self._x(m) - 30, r.bottom() + 4, 60, 16),
                    Qt.AlignmentFlag.AlignHCenter,
                    lab,
                )
        # reference lines
        if self.rec_ref_min is not None:
            qp.setPen(QPen(muted, 1, Qt.PenStyle.DotLine))
            x = self._x(self.rec_ref_min)
            qp.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        if self.ref_min is not None:
            qp.setPen(QPen(QColor(t.astro), 1.5))
            x = self._x(self.ref_min)
            qp.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        # stacks
        acc = QColor(t.astro)
        for p in self.points:
            c = QPointF(self._x(p["min"]), self._y(p["score"]))
            rad = 5.0 if p["tag"] == self._hover else 3.6
            if p["in"]:
                qp.setPen(QPen(acc, 1))
                qp.setBrush(acc)
            else:
                qp.setPen(QPen(muted, 1.2))
                qp.setBrush(Qt.BrushStyle.NoBrush)
            qp.drawEllipse(c, rad, rad)
        qp.setPen(ink)
        qp.end()
