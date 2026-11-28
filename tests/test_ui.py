import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QDateTime, Qt, QTime, QTimeZone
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


@pytest.fixture(autouse=True)
def _collect_widgets_in_gui_thread():
    """Widgets left by a test must be destroyed here, in the GUI thread - not by a garbage
    collection that happens to run inside a worker thread of the next test."""
    yield
    import gc

    gc.collect()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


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


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_measure_tab_auto_measure_and_manual_edit(app: QApplication, tmp_path) -> None:
    import tifffile
    from astropy.time import Time
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from derot.core.ephem.geometry import planet_geometry
    from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
    from derot.core.measure.synth import SynthOptions, render
    from derot.ui.measure_tab import MeasureWidget, measure_pairs

    pl = Planet.JUPITER
    for minute in (40, 45, 50):
        t = Time(f"2026-11-08T20:{minute}:00", scale="utc")
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 240.0, 236.0, 120.0, 4.0, True, g.apparent_flattening, g.pole_pa_deg
        )
        tifffile.imwrite(
            tmp_path / f"2026-11-08-20{minute}_0-Jupiter.tif",
            render(truth, SynthOptions(width=480, height=480, bands=6)),
            photometric="rgb",
        )
    (tmp_path / "derot.toml").write_text("mirrored = true\n")
    w = MeasureWidget()
    w.open_folder(str(tmp_path))
    assert len(w.files) == 3 and not w.meas
    w._done(measure_pairs([w.pairs[f] for f in w.files]))  # synchronously in the test
    assert len(w.meas) == 3 and all(sidecar_path(f).exists() for f in w.files)
    w.list.setCurrentRow(1)
    m = w.view.m
    assert m is not None and abs(m.center_x - 240.0) < 0.5
    x0 = m.center_x
    w.view.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    )
    assert m.center_x == pytest.approx(x0 + 1.0) and m.method == "manual"
    w.accept_next()
    saved = load_sidecar(sidecar_path(w.files[1]))
    assert saved.method == "manual" and saved.center_x == pytest.approx(x0 + 1.0)
    assert w.list.currentRow() == 2


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_derotate_tab_preview_and_save(app: QApplication, tmp_path) -> None:
    import time as _time

    import tifffile

    from derot.core.ephem.rotation import JUPITER_II
    from derot.core.measure.model import save_sidecar
    from derot.ui.derotate_tab import DerotateWidget
    from tests.test_derotate import synth_frames

    for k, fr in enumerate(synth_frames(Planet.JUPITER, JUPITER_II, n=4, step_s=180.0)):
        p = tmp_path / f"f{k}-Jupiter.tif"
        tifffile.imwrite(p, fr.data, photometric="rgb")
        save_sidecar(fr.meas, p)
    w = DerotateWidget()
    w.open_folder(str(tmp_path))
    assert len(w.images) == 4 and "System II" in w.system.currentText()

    def wait() -> None:
        for _ in range(400):
            app.processEvents()
            if w._thread is None:
                return
            _time.sleep(0.02)

    w.preview()
    wait()
    assert "4 frames" in w.status.text() and not w.viewer.pix.pixmap().isNull()
    assert w.frames.rowCount() == 4
    # untick a frame: saved to derot.toml and used by the next preview
    w.frames.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert (tmp_path / "derot.toml").exists() and not w.images[1].selected
    w.viewer.actual()
    assert abs(w.viewer.zoom_factor() - 1.0) < 1e-6
    w.save_one()
    wait()
    assert len(list((tmp_path / "derotated").glob("*_derot.tif"))) == 1


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_night_tab_scan_and_process(app: QApplication, tmp_path) -> None:
    import time as _time

    from derot.ui.night_tab import NightWidget
    from tests.test_night import make_night

    night = make_night(tmp_path)
    w = NightWidget()
    w.preset.setCurrentText("single-mid")
    w.add_folder(str(night))
    assert w.groups.rowCount() == 2 and w.start.isEnabled()
    w.run()
    for _ in range(1500):
        app.processEvents()
        if w._thread is None:
            break
        _time.sleep(0.02)
    assert w.bar.value() == 2 and w.reveal.isEnabled()
    assert (night / "derot-night" / "report.json").exists()


def test_process_tab_auto_and_manual_edit(app: QApplication, tmp_path) -> None:
    import time as _time

    import tifffile

    from derot.core.postprocess import ops
    from derot.ui.process_tab import ProcessWidget
    from tests.test_postprocess import planet_image

    p = tmp_path / "x-Jupiter.tif"
    tifffile.imwrite(p, ops.from_float(planet_image()), photometric="rgb")
    w = ProcessWidget()

    def wait() -> None:
        for _ in range(400):
            app.processEvents()
            if w._thread is None and w._timer.isActive() is False:
                return
            _time.sleep(0.02)

    w.load(p)
    wait()
    assert w.result is not None and w.result.shape == (200, 200, 3)
    first = w.result.copy()
    # a manual change switches that step off Auto and re-renders
    sp = w.spins[("levels", "gamma", None, 0)]
    default = sp.default
    sp.setValue(1.6)
    assert w.recipe.levels.auto is False and w.recipe.levels.gamma == pytest.approx(1.6)
    assert sp.slider.value() == round((1.6 - 0.3) / 0.05)  # slider follows the value
    assert sp.reset_btn.isEnabled() and default != pytest.approx(1.6)
    _time.sleep(0.3)
    wait()
    assert w.result.mean() > first.mean()
    w.save_image()
    assert (tmp_path / "x-Jupiter_proc.tif").exists()


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_pairs_in_measure_and_derotate_tabs(app: QApplication, tmp_path) -> None:
    import time as _time

    from derot.ui.derotate_tab import DerotateWidget
    from derot.ui.measure_tab import MeasureWidget
    from tests.test_pairs import _measured_pairs

    _measured_pairs(tmp_path)
    m = MeasureWidget()
    m.open_folder(str(tmp_path))
    assert len(m.files) == 4 and all(f.name.endswith("_conv.tif") for f in m.files)
    assert "[raw + conv]" in m.list.item(0).text()
    m.list.setCurrentRow(0)
    assert m.raw_toggle.isEnabled()
    m.raw_toggle.setChecked(True)  # the same frame over the raw twin
    assert m.view.m is not None
    # outline controls edit the frame; reset brings back the fitted one
    x0 = m.view.m.center_x
    m.outline["center_x"].setValue(x0 + 3.0)
    assert m.view.m.center_x == pytest.approx(x0 + 3.0) and m.view.m.method == "manual"
    assert m.outline["center_x"].reset_btn.isEnabled()
    m.reset_outline()
    assert m.view.m.center_x == pytest.approx(x0)
    m.moons_toggle.setChecked(True)
    assert m.view.moons and m.view.m is not None

    w = DerotateWidget()
    w.open_folder(str(tmp_path))
    assert len(w.images) == 4 and w.frames.item(0, 5).text() == "raw + conv"
    w.frames.setCurrentCell(2, 1)  # clicking a frame previews it with its outline
    assert "Frame" in w.status.text() and not w._outline.path().isEmpty()
    w.preview()
    for _ in range(600):
        app.processEvents()
        if w._thread is None:
            break
        _time.sleep(0.02)
    assert w._result is not None and set(w._result.results) == {"raw", "preview"}
    assert w.show_raw.isEnabled() and not w.show_raw.isChecked()  # preview shown first
    w.show_raw.setChecked(True)
    assert not w.viewer.pix.pixmap().isNull()


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_derotate_tab_recommendation_panel(app: QApplication, tmp_path, monkeypatch) -> None:
    import time as _time

    from derot.core.recommend.decisions import read_log
    from derot.ui.derotate_tab import DerotateWidget
    from tests.test_pairs import _measured_pairs

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    night = tmp_path / "night"
    night.mkdir()
    _measured_pairs(night)
    w = DerotateWidget()
    w.open_folder(str(night))
    for _ in range(600):
        app.processEvents()
        if w._analysis_job is None and w.rec is not None:
            break
        _time.sleep(0.02)
    assert w.rec is not None and len(w.chart.points) == 4
    assert "window" in w.card.text() and w.apply_btn.isEnabled()
    w.apply_recommended(save=True)
    assert w.window_min.value() == pytest.approx(2 * w.rec.window_half_min)
    assert abs((w.epoch() - __import__("astropy.time").time.Time(w.rec.reference_utc)).sec) < 60
    tag = w.chart.points[0]["tag"]
    was_in = w.chart.points[0]["in"]
    w._chart_toggled(tag)  # a click on the chart puts the stack out (or in)
    assert w.chart.points[0]["in"] is (not was_in)
    w._saved([night / "x_derot.tif"])
    w._rated(4)
    kinds = [r["kind"] for r in read_log()]
    assert kinds == ["toggle", "final", "rating"]


@pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
def test_derotate_tab_save_rolling(app: QApplication, tmp_path, monkeypatch) -> None:
    import time as _time

    from derot.ui.derotate_tab import DerotateWidget
    from tests.test_rolling_rgb import _write_night

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    night = tmp_path / "night"
    night.mkdir()
    _write_night(night, 5)
    w = DerotateWidget()
    w.open_folder(str(night))
    for _ in range(600):  # let the session analysis finish first
        app.processEvents()
        if w._analysis_job is None:
            break
        _time.sleep(0.02)
    for mi in w.images:
        mi.selected = True
    w.batch.setValue(3)
    w.anim.setCurrentIndex(2)  # GIF (made from auto-processed images)
    w.save_rolling()
    for _ in range(1500):
        app.processEvents()
        if w._thread is None:
            break
        _time.sleep(0.02)
    folder = night / "derotated" / "rolling-N3"
    assert len(list(folder.glob("*_derot.tif"))) == 3, w.status.text()
    assert (folder / "rolling-N3.gif").exists() and "3 rolling images" in w.status.text()
