"""Write THIRD-PARTY-NOTICES.txt for the app bundle: every Python distribution installed in the
environment this runs in (the build env that PyInstaller bundles), with its licence and the full
text of its licence/notice files, plus the native components shipped beside it.

    UV_PROJECT_ENVIRONMENT=.venv-build uv run --no-group dev --group build \
        python scripts/third_party_notices.py <out.txt>
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys
from pathlib import Path

SKIP = {"derot"}  # our own package (MPL-2.0, LICENSE)
LICENCE_FILE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE|AUTHORS)[^/]*$", re.I)


def native() -> str:
    """Native components; camera SDKs = what scripts/camera_sdks.py bundles on this machine."""
    from camera_sdks import notice_lines  # scripts/ is on sys.path when run as a script

    lines = [
        "Native components (their licence texts are in this folder):",
        *notice_lines(),
        "- Geist and Geist Mono fonts (Vercel), SIL Open Font License 1.1 - fonts/OFL.txt",
        "- Star catalogue: d3-celestial by Olaf Frohn (Yale Bright Star Catalogue), BSD-3-Clause",
        "- JPL ephemerides (DE440s, jup365, sat441, ura111, nep097): public domain (NASA/JPL)",
    ]
    return "\n".join(lines) + "\n"


def licence_of(d: md.Distribution) -> str:
    m = d.metadata
    expr = m.get("License-Expression")
    if expr:
        return expr
    classifiers = [
        c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License ::")
    ]
    if classifiers:
        return ", ".join(classifiers)
    lic = (m.get("License") or "").strip()
    return lic.splitlines()[0][:80] if lic else "see the licence text below"


def licence_texts(d: md.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in d.files or []:
        s = str(f)
        if ".dist-info/" in s and LICENCE_FILE.search(s):
            p = Path(str(d.locate_file(f)))
            try:
                out.append((s.split(".dist-info/", 1)[1], p.read_text(errors="replace").strip()))
            except OSError:
                continue
    return out


def main(out: Path) -> None:
    dists = {}
    for d in md.distributions():
        name = d.metadata["Name"]
        if name and name.lower() not in SKIP:
            dists[name.lower()] = d
    parts = [
        "AlachAstroSoft - third-party notices",
        "=" * 36,
        "",
        "AlachAstroSoft itself is licensed under the Mozilla Public License 2.0 (see LICENSE).",
        "It bundles the components below, each under its own licence.",
        "",
        native(),
        f"Python runtime and components ({len(dists)} packages), bundled by PyInstaller:",
        "",
    ]
    for key in sorted(dists):
        d = dists[key]
        parts.append(f"- {d.metadata['Name']} {d.version}: {licence_of(d)}")
    py = f"{sys.version_info.major}.{sys.version_info.minor}"
    py_lic = Path(sys.base_prefix) / "lib" / f"python{py}" / "LICENSE.txt"
    parts += ["", "-" * 78, f"Python {sys.version.split()[0]} runtime (PSF License)", "-" * 78]
    parts.append(
        py_lic.read_text(errors="replace").strip()
        if py_lic.exists()
        else "https://docs.python.org/3/license.html"
    )
    stars = Path(__file__).parent.parent / "packaging/licenses/d3-celestial-BSD-3-Clause.txt"
    parts += ["", "-" * 78, "d3-celestial star data (BSD-3-Clause)", "-" * 78, stars.read_text()]
    for key in sorted(dists):
        d = dists[key]
        parts += ["", "-" * 78, f"{d.metadata['Name']} {d.version} ({licence_of(d)})", "-" * 78]
        texts = licence_texts(d)
        if not texts:
            home = d.metadata.get("Home-page") or d.metadata.get("Project-URL") or ""
            parts.append(
                f"(no licence file shipped in the package; licence: {licence_of(d)}) {home}".strip()
            )
        for fname, text in texts:
            parts += [f"[{fname}]", text, ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts) + "\n")
    print(f"{out}: {len(dists)} packages, {out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
