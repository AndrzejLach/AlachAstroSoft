# ruff: noqa: E501  (pinned SHA-256 values do not wrap)
"""Camera SDKs (Phase 9, docs/design/cameras.md): fetch them pinned, and bundle them into the app.

Vendors publish no stable macOS downloads, so every SDK comes from indilib/indi-3rdparty (which
ships the vendors' own binaries) at a pinned commit, checked against pinned SHA-256 values. Binaries
are thinned to arm64, given an @rpath install name and ad-hoc signed (the app build re-signs them).

    uv run python scripts/camera_sdks.py list
    uv run python scripts/camera_sdks.py fetch [zwo touptek playerone qhy svbony | all]
    uv run python scripts/camera_sdks.py bundle <App.app>        # used by build_native_app.sh

Licence gate: an SDK is bundled only when `bundle_ok` is True, i.e. its licence text was read and
allows redistribution (reason in `licence_note`), and the app has a driver for it (`driver`).
libusb (LGPL-2.1, needed by ZWO, Player One, QHY and SVBONY) is copied from Homebrew.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VENDOR = REPO / "native" / "vendor"
RAW = "https://raw.githubusercontent.com/indilib/indi-3rdparty/{commit}/{path}"
INDI_2026_12_05 = "c5a9de2dae7e1dda9b40b02bce3cdf6aacfd6321"


@dataclass(frozen=True)
class Lib:
    src: str  # path in indi-3rdparty
    sha256: str
    name: str  # installed as <name>.dylib


@dataclass(frozen=True)
class SDK:
    vendor: str
    title: str
    commit: str
    libs: list[Lib]
    headers: dict[str, str]  # path -> sha256
    licence: tuple[str, str] | None  # (path, sha256) of the licence text in the SDK copy
    licence_name: str  # shown in the notices
    licence_note: str
    bundle_ok: bool
    driver: bool  # the app has a CameraDriver for it
    libusb: bool


LGPL = "dc626520dcd53a22f727af3ee42c770e56c97a64fe3adb063799d8ab032fe551"

SDKS: dict[str, SDK] = {
    s.vendor: s
    for s in [
        SDK(
            "zwo",
            "ZWO ASI camera SDK v1.41",
            "f5e7166564d1afea311faf622d368afbe14bd841",
            [
                Lib(
                    "libasi/mac_arm64/libASICamera2.bin",
                    "7b0c3ef65f90460f6b7fcd98dcf071f4d540bf843b6529d214d05520d82da06e",
                    "libASICamera2",
                )
            ],
            {
                "libasi/ASICamera2.h": "733e747f18e1f272bc01598b572454da8b5a88cbe18df857023ffb28db0e5af9"
            },
            (
                "libasi/license.txt",
                "98ad1c18048bfdabc8463740ac36a8d8cd710bdc3102ac6c22978ec50056e5a2",
            ),
            "ZWO SDK licence (MIT-style)",
            "MIT-style permission notice: use, copy, distribute with the notice kept.",
            bundle_ok=True,
            driver=True,
            libusb=True,
        ),
        SDK(
            "touptek",
            "ToupTek family SDKs (ToupTek, Altair, Omegon, OGMA, StarShootG, Mallincam, nncam)",
            INDI_2026_12_05,
            [
                Lib(f"lib{n}/mac/lib{n}.bin", sha, f"lib{n}")
                for n, sha in [
                    ("toupcam", "2fd722ba3dfb293bb3eb070095cd9e17753da123ebcca00929a4808cef0514d5"),
                    (
                        "altaircam",
                        "a0e0ecacc7d82a160e71a03129d738317e7c91dbb4fc7f6ec69b11795693d6ab",
                    ),
                    (
                        "omegonprocam",
                        "5d1fe2e1378bfd74fd367f3d2d20b60d6226866dedf3284de40949fd50bdcee4",
                    ),
                    ("ogmacam", "3c8cf9fc267220553ecae4c548ca787da9f1e16ebdfdfe93415e1ba399718be8"),
                    (
                        "starshootg",
                        "387fa5a03d3906d3ae164bb9ef866484b78322d9f6e84fa1f4973f773d1034cd",
                    ),
                    (
                        "mallincam",
                        "96af24f99ae1265435f3a49f5588751596970a8777085d606d49f8d0a20ca4b8",
                    ),
                    ("nncam", "bfd290e63df96549af2b3e9adecf6322c8daa9ff0a145cf2a64875074a22d0e8"),
                ]
            ],
            {
                "libtoupcam/toupcam.h": "05ad780f5be89f32dbcccfbc9592fad325f9d86b97c6b5cb673dc09f23386b72",
                "libaltaircam/altaircam.h": "eac9f3e8d0031d18ca55381f10df7d8669cfc02d31ec520f8ec5ab8a4fb2b0cf",
            },
            ("libtoupcam/COPYING.LGPL", LGPL),
            "LGPL-2.1",
            "Shipped under the LGPL (COPYING.LGPL in each brand's SDK copy); loaded as separate replaceable libraries.",
            bundle_ok=True,
            driver=False,  # 9c
            libusb=False,
        ),
        SDK(
            "playerone",
            "Player One camera SDK",
            INDI_2026_12_05,
            [
                Lib(
                    "libplayerone/mac/libPlayerOneCamera.bin",
                    "941ae95830ad8fc55d401a714ed76649a208675da8439062145ad362477b0776",
                    "libPlayerOneCamera",
                )
            ],
            {
                "libplayerone/PlayerOneCamera.h": "0be7bf71f168dada6838a6a0a536bab161042f6c3a38344ebc5df6038f940cfd"
            },
            (
                "libplayerone/license.txt",
                "f842967168887a4bc4d8b797a63b9787c2f0aab0201b0dfd55dda4bf94dcee4f",
            ),
            "Player One SDK licence",
            "Any products may be developed with the SDK without restrictions; keep the notice.",
            bundle_ok=True,
            driver=False,  # 9d
            libusb=True,
        ),
        SDK(
            "qhy",
            "QHYCCD SDK",
            INDI_2026_12_05,
            [
                Lib(
                    "libqhy/mac_arm64/libqhyccd.bin",
                    "32170268751bede16fc8a3af157f267fd15f03d0dd7624b7bcd1461c3c4908cb",
                    "libqhyccd",
                )
            ],
            {"libqhy/qhyccd.h": "029394b64bcd5225e97f5d18825c6006a25d796a4fb125f2a6a82a14fc71e872"},
            None,
            "QHYCCD SDK licence (to confirm)",
            "No licence text in INDI's copy: get QHY's terms before bundling (9e); needs firmware.",
            bundle_ok=False,
            driver=False,
            libusb=True,
        ),
        SDK(
            "svbony",
            "SVBONY camera SDK",
            INDI_2026_12_05,
            [
                Lib(
                    "libsvbony/libSVBCameraSDK_mac64.bin",
                    "924e394ef96b358f7235066bd191f56a81f927bcd0be4653e767ad61a4ef8ced",
                    "libSVBCameraSDK",
                )
            ],
            {
                "libsvbony/SVBCameraSDK.h": "c0dde3333efe5e0e5c42ca5d524e913ef037ae4d80225613b209ce040b7d65b1"
            },
            None,
            "SVBONY SDK licence (to confirm)",
            "No licence text in INDI's copy: get SVBONY's terms before bundling (9f).",
            bundle_ok=False,
            driver=False,
            libusb=True,
        ),
    ]
}


def run(*cmd: str | Path, check: bool = True) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"{' '.join(map(str, cmd))}: {r.stderr.strip()}")
    return r.stdout


def download(commit: str, path: str, sha: str, dest: Path) -> None:
    with urllib.request.urlopen(RAW.format(commit=commit, path=path), timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        raise SystemExit(f"checksum mismatch for {path}: {got}")
    dest.write_bytes(data)


def libusb_source() -> tuple[Path, Path]:
    prefix = Path(run("brew", "--prefix", "libusb").strip())
    lib, lic = prefix / "lib" / "libusb-1.0.0.dylib", prefix / "COPYING"
    if not lib.exists():
        raise SystemExit("libusb not found: brew install libusb")
    return lib, lic


def fetch(sdk: SDK) -> Path:
    dest = VENDOR / sdk.vendor
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for lib in sdk.libs:
            raw = t / Path(lib.src).name
            download(sdk.commit, lib.src, lib.sha256, raw)
            out = dest / f"{lib.name}.dylib"
            if len(run("lipo", "-archs", raw).split()) > 1:
                run("lipo", raw, "-thin", "arm64", "-output", out)
            else:
                shutil.copyfile(raw, out)
            out.chmod(0o755)
            run("install_name_tool", "-id", f"@rpath/{lib.name}.dylib", out, check=False)
            if sdk.libusb:
                run("install_name_tool", "-add_rpath", "@loader_path", out, check=False)
        for h, sha in sdk.headers.items():
            download(sdk.commit, h, sha, dest / Path(h).name)
        if sdk.licence:
            download(sdk.commit, *sdk.licence, dest / f"LICENSE-{sdk.vendor}.txt")
    if sdk.libusb:
        lib, lic = libusb_source()
        shutil.copyfile(lib, dest / "libusb-1.0.0.dylib")
        (dest / "libusb-1.0.0.dylib").chmod(0o755)
        shutil.copyfile(lic, dest / "LICENSE-libusb.txt")
        usb = dest / "libusb-1.0.0.dylib"
        run("install_name_tool", "-id", "@rpath/libusb-1.0.0.dylib", usb, check=False)
    for d in dest.glob("*.dylib"):
        run("codesign", "--force", "--sign", "-", d, check=False)
    return dest


def fetched(sdk: SDK) -> bool:
    return all((VENDOR / sdk.vendor / f"{lib.name}.dylib").exists() for lib in sdk.libs)


def bundled() -> list[SDK]:
    """SDKs that go into the app: licence cleared, a driver exists, and fetched on this machine."""
    return [s for s in SDKS.values() if s.bundle_ok and s.driver and fetched(s)]


def notice_lines() -> list[str]:
    out = [f"- {s.title} ({s.licence_name}) - LICENSE-{s.vendor}.txt" for s in bundled()]
    if any(s.libusb for s in bundled()):
        out.append(
            "- libusb 1.0 (libusb-1.0.0.dylib), LGPL-2.1, a separate replaceable library"
            " - LICENSE-libusb.txt"
        )
    return out


def bundle(app: Path) -> None:
    fw, lic = app / "Contents" / "Frameworks", app / "Contents" / "Resources" / "licenses"
    sdks = bundled()
    for s in SDKS.values():
        if s not in sdks:
            why = "licence not cleared" if not s.bundle_ok else ""
            why = why or ("no driver yet" if not s.driver else "not fetched")
            print(f"camera SDK {s.vendor}: not bundled ({why})")
    if not sdks:
        return
    fw.mkdir(parents=True, exist_ok=True)
    lic.mkdir(parents=True, exist_ok=True)
    for s in sdks:
        src = VENDOR / s.vendor
        for lib in s.libs:
            shutil.copyfile(src / f"{lib.name}.dylib", fw / f"{lib.name}.dylib")
        if (src / f"LICENSE-{s.vendor}.txt").exists():
            shutil.copyfile(src / f"LICENSE-{s.vendor}.txt", lic / f"LICENSE-{s.vendor}.txt")
        if s.libusb:
            shutil.copyfile(src / "libusb-1.0.0.dylib", fw / "libusb-1.0.0.dylib")
            shutil.copyfile(src / "LICENSE-libusb.txt", lic / "LICENSE-libusb.txt")
        print(f"camera SDK {s.vendor}: bundled ({', '.join(lib.name for lib in s.libs)})")


def main(argv: list[str]) -> None:
    cmd, args = (argv[0], argv[1:]) if argv else ("list", [])
    if cmd == "list":
        for s in SDKS.values():
            state = "fetched" if fetched(s) else "-"
            gate = "licence?" if not s.bundle_ok else "bundle" if s.driver else "no driver"
            print(f"{s.vendor:10} {state:8} {gate:9} {s.title}")
    elif cmd == "fetch":
        names = list(SDKS) if not args or args == ["all"] else args
        for n in names:
            if n not in SDKS:
                raise SystemExit(f"unknown vendor {n}; one of {', '.join(SDKS)}")
            print(f"{n}: {fetch(SDKS[n])}")
    elif cmd == "bundle" and len(args) == 1:
        bundle(Path(args[0]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
