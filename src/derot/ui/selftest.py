"""Headless self-test of an installed AlachAstroSoft (checks the packaged .app on a clean system).

Builds a small synthetic Jupiter night in a temporary folder, runs the whole night pipeline,
opens the main window offscreen and saves a screenshot. Exit code 0 = everything worked.
"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path


def run(screenshot: Path | None = None) -> int:
    try:
        import tifffile
        from astropy.time import Time

        from derot.core.batch.night import process_night
        from derot.core.batch.presets import BUILTIN
        from derot.core.ephem import kernels
        from derot.core.ephem.bodies import Planet
        from derot.core.ephem.geometry import planet_geometry
        from derot.core.ephem.rotation import JUPITER_II
        from derot.core.measure.model import Measurement
        from derot.core.measure.synth import SynthOptions, render_textured, spotty_texture

        print(f"kernels: {kernels.kernel_dir()}")
        tex = spotty_texture()
        with tempfile.TemporaryDirectory() as tmp:
            night = Path(tmp) / "2026-11-08"
            stacks = night / "raw" / "jupiter"
            stacks.mkdir(parents=True)
            t0 = Time("2026-11-08T20:30:00", scale="utc")
            for k in range(6):
                t = t0 + k * 120 / 86400
                g = planet_geometry(Planet.JUPITER, t)
                m = Measurement(
                    Planet.JUPITER,
                    t,
                    "x",
                    240,
                    240,
                    120,
                    4.0,
                    False,
                    g.apparent_flattening,
                    g.pole_pa_deg,
                )
                img = render_textured(
                    m, tex, JUPITER_II, SynthOptions(width=480, height=480, noise=0.01, seed=k)
                )
                name = f"2026-11-08-2030_{0}-Jupiter_conv.tif".replace(
                    "2030_0", f"20{30 + 2 * k}_0"
                )
                tifffile.imwrite(stacks / name, img, photometric="rgb")
            preset = BUILTIN["single-mid"]
            report = process_night(
                [night],
                preset,
                emit=lambda ev: print(ev.get("kind"), ev.get("text", ev.get("group", ""))),
            )
            outs = [o for g in report.groups for o in g["outputs"]]
            ok = not report.errors and len(outs) == 1 and Path(outs[0]).exists()
            print(
                f"night: {len(report.groups)} group(s), outputs {len(outs)}, errors {report.errors}"
            )
            if ok:  # post-processing with the bundled palettes
                from derot.core.postprocess.palette import builtin_palettes
                from derot.core.postprocess.run import load_recipe, process_file

                proc = process_file(Path(outs[0]), load_recipe("auto"))[0]
                pals = sorted(builtin_palettes())
                ok = proc.exists() and "jupiter" in pals
                print(f"postprocess: {proc.name}, palettes {pals}")
            if ok:  # session analysis + the rules file shipped in the bundle
                from derot.core.recommend.recommender import recommend_folder

                an, rec = recommend_folder(stacks)
                ok = len(an.stacks) == 6 and len(rec.included) >= 2 and bool(rec.reasons)
                print(
                    f"recommend: {len(rec.included)}/{len(an.stacks)} stacks, "
                    f"reference {rec.reference_utc[11:19]}, window ±{rec.window_half_min:g} min"
                )
        if screenshot is not None:
            from PySide6.QtWidgets import QApplication

            from derot.ui import theme
            from derot.ui.app import MainWindow

            app = QApplication.instance() or QApplication([])
            theme.apply(app)  # type: ignore[arg-type]
            w = MainWindow()
            w.resize(1400, 820)
            w.show()
            app.processEvents()
            w.grab().save(str(screenshot))
            print(f"font: {theme.font_family() or 'system'}; screenshot {screenshot}")
        print("SELFTEST OK" if ok else "SELFTEST FAILED")
        return 0 if ok else 1
    except Exception:
        traceback.print_exc()
        print("SELFTEST FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]) if len(sys.argv) > 1 else None))
