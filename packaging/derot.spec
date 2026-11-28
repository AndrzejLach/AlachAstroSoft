# PyInstaller spec for AlachAstroSoft.app (Apple Silicon). Build with scripts/build_app.sh.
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
    + [(str(p), "derot/ui/fonts") for p in (ROOT / "src/derot/ui/fonts").iterdir()]
    + collect_data_files("derot", includes=["**/*.json", "**/*.yaml"])
    + collect_data_files("skyfield")
    + collect_data_files("astropy")
    + collect_data_files("erfa")
)
hidden = collect_submodules("derot") + collect_submodules("astropy.io.fits") + ["jplephem.spk"]

a = Analysis(
    [str(ROOT / "packaging/derot_app.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AlachAstroSoft", console=False,
          target_arch="arm64", codesign_identity=None)
coll = COLLECT(exe, a.binaries, a.datas, name="AlachAstroSoft")
app = BUNDLE(
    coll,
    name="AlachAstroSoft.app",
    icon=str(ROOT / "packaging/AlachAstroSoft.icns"),
    bundle_identifier="pl.alach.alachastrosoft",
    info_plist={
        "CFBundleName": "AlachAstroSoft",
        "CFBundleDisplayName": "AlachAstroSoft",
        "CFBundleShortVersionString": "0.5.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "13.0",
        "NSRequiresAquaSystemAppearance": False,
    },
)
