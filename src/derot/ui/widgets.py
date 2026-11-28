"""Small shared widgets."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QSlider, QToolButton, QWidget


class _Slider(QSlider):
    reset = Signal()

    def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:  # double-click = reset
        self.reset.emit()
        e.accept()


class SliderSpin(QWidget):
    """A slider and a spin box showing one value, plus a reset-to-default button.
    Double-clicking the slider also resets. ``valueChanged`` comes from the spin box."""

    valueChanged = Signal(float)

    def __init__(self, lo: float, hi: float, step: float, decimals: int) -> None:
        super().__init__()
        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(decimals)
        self.spin.setFixedWidth(78)
        self._lo, self._step = lo, step
        self.slider = _Slider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, max(1, round((hi - lo) / step)))
        self.slider.setMinimumWidth(80)
        self.reset_btn = QToolButton()
        self.reset_btn.setText("↺")
        self.reset_btn.setToolTip("Reset to default")
        self.reset_btn.setAutoRaise(True)
        self.default = lo
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        lay.addWidget(self.reset_btn)
        self.spin.valueChanged.connect(self._from_spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.reset_btn.clicked.connect(self.reset)
        self.slider.reset.connect(self.reset)

    def _from_spin(self, v: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(round((v - self._lo) / self._step))
        self.slider.blockSignals(False)
        self._mark()
        self.valueChanged.emit(v)

    def _from_slider(self, i: int) -> None:
        self.spin.setValue(self._lo + i * self._step)  # emits through _from_spin

    def _mark(self) -> None:
        changed = abs(self.spin.value() - self.default) > self._step / 2
        self.reset_btn.setEnabled(changed)

    def value(self) -> float:
        return float(self.spin.value())

    def setValue(self, v: float) -> None:
        self.spin.setValue(v)

    def setDefault(self, v: float) -> None:
        self.default = float(v)
        self._mark()

    def setRange(self, lo: float, hi: float) -> None:
        v = self.spin.value()
        self._lo = lo
        self.blockSignals(True)
        self.spin.blockSignals(True)
        self.spin.setRange(lo, hi)
        self.spin.setValue(v)
        self.spin.blockSignals(False)
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(1, round((hi - lo) / self._step)))
        self.slider.setValue(round((self.spin.value() - lo) / self._step))
        self.slider.blockSignals(False)
        self.blockSignals(False)

    def reset(self) -> None:
        self.spin.setValue(self.default)
