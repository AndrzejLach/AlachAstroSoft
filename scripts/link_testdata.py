"""Link owner sessions into testdata/ using WinJUPOS measurements as the index.

Each .ims file records the path of the image it measured. For every source-image
measurement (not a derotated output) under the given night folders we:
  * copy the .ims (and .ims.xml if present) into testdata/<target>/<date>/winjupos/
  * symlink the measured image into testdata/<target>/<date>/raw/
Originals are never modified. Usage:

  uv run python scripts/link_testdata.py ~/Documents/Astrophotgraphy/2025/12-17 [...]
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from derot.core.io.winjupos import read_ims

ROOT = Path.home() / "Documents" / "Astrophotgraphy"
TESTDATA = Path(__file__).resolve().parent.parent / "testdata"
BODIES = ["saturn", "jupiter", "mars", "venus", "mercury", "uranus", "neptune"]


def resolve_image(windows_path: str) -> Path | None:
    p = windows_path.replace("\\", "/")
    i = p.find("Astrophotgraphy/")
    if i < 0:
        return None
    img = ROOT / p[i + len("Astrophotgraphy/") :]
    return img if img.exists() else None


def is_derotated_output(ims: Path) -> bool:
    xml = ims.with_name(ims.name + ".xml")
    if not xml.exists():
        return False
    m = re.search(r"<DerotationNumberOfUsedImages>(\d+)", xml.read_text(errors="ignore"))
    return bool(m and int(m.group(1)) > 1)


def link_night(night: Path) -> None:
    year = night.parent.name
    date = f"{year}-{night.name}"
    n = 0
    for ims in sorted(night.rglob("*.ims")):
        if is_derotated_output(ims):
            continue
        body = next((b for b in BODIES if b in ims.name.lower()), None)
        if body is None:
            continue
        m = read_ims(ims)
        img = resolve_image(m.image_path or "")
        if img is None:
            continue
        dest = TESTDATA / body / date
        (dest / "raw").mkdir(parents=True, exist_ok=True)
        (dest / "winjupos").mkdir(parents=True, exist_ok=True)
        link = dest / "raw" / img.name
        if not link.exists():
            link.symlink_to(img)
        shutil.copy2(ims, dest / "winjupos" / ims.name)
        xml = ims.with_name(ims.name + ".xml")
        if xml.exists():
            shutil.copy2(xml, dest / "winjupos" / xml.name)
        n += 1
    print(f"{night}: {n} measured images linked")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        link_night(Path(arg).expanduser())
