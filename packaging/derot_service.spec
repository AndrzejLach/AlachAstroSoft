# PyInstaller spec for the derot service embedded in the native app
# (AlachAstroSoft-Native.app/Contents/Resources/derot-service/). No Qt. Built by
# scripts/build_native_app.sh.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
KERNELS = Path(os.environ.get("DEROT_KERNELS", Path.home() / "Library/Application Support/derot/kernels"))
kernel_files = [(str(p), "kernels") for p in sorted(KERNELS.glob("*.bsp"))]
if not any(p[0].endswith("de440s.bsp") for p in kernel_files):
    raise SystemExit(f"no kernels in {KERNELS}: run `uv run derot kernels download` first")

datas = (
    kernel_files
    + collect_data_files("derot", includes=["**/*.json", "**/*.yaml"])
    + collect_data_files("skyfield")
    + collect_data_files("astropy")
    + collect_data_files("erfa")
)
hidden = (
    collect_submodules("derot", filter=lambda name: not name.startswith("derot.ui"))
    + collect_submodules("astropy.io.fits")
    + ["jplephem.spk"]
)

a = Analysis(
    [str(ROOT / "packaging/derot_service.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6", "PySide6",
              "shiboken6", "derot.ui"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="derot-service", console=True,
          target_arch="arm64", codesign_identity=None)
coll = COLLECT(exe, a.binaries, a.datas, name="derot-service")
