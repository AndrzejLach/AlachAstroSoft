"""Build src/derot/core/postprocess/palettes.json from true-colour reference images.

Sources (NASA Photojournal, public domain; downloaded to out/references/, not committed):
  jupiter  PIA04866  Cassini Jupiter Portrait (true colour)
  saturn   PIA06193  The Greatest Saturn Portrait ...Yet (Cassini, natural colour)
  mars     PIA04591  Mars 2003 (Hubble)
  venus    PIA23791  Venus from Mariner 10 (reprocessed colour)
  uranus   PIA18182  Uranus as seen by Voyager 2
  neptune  derived from Uranus: Voyager's Neptune portraits (e.g. PIA01492) are colour-enhanced;
           Irwin et al. 2024 (MNRAS 527, 11521) show Neptune's true colour is only slightly bluer
           than Uranus, so the Uranus palette is used with b* -6, a* -2.
Usage: uv run python scripts/build_palettes.py
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from derot.core.postprocess.ops import planet_mask
from derot.core.postprocess.palette import PALETTE_FILE, palette_from_image

REF = Path(__file__).resolve().parent.parent / "out" / "references"
SOURCES = {
    "jupiter": "PIA04866",
    "saturn": "PIA06193",
    "mars": "PIA04591",
    "venus": "PIA23791",
    "uranus": "PIA18182",
}


def main() -> None:
    out = {}
    for planet, pia in SOURCES.items():
        f = REF / f"{planet}_{pia}.jpg"
        bgr = cv2.imread(str(f))
        if bgr is None:
            raise SystemExit(f"missing {f}")
        rgb = bgr[..., ::-1].astype(np.float32) / 255.0
        scale = 1200 / max(rgb.shape[:2])
        if scale < 1:
            rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        mask = planet_mask(rgb)
        pal = palette_from_image(rgb, mask)
        pal["source"] = f"NASA Photojournal {pia}"
        out[planet] = pal
        mid = pal["levels"][len(pal["levels"]) // 2]
        print(
            f"{planet:8} {pia}: {len(pal['levels'])} levels, mid a*={mid[1]:+.1f} b*={mid[2]:+.1f}"
        )
    out["neptune"] = {
        "levels": [[lv, a - 2.0, b - 6.0] for lv, a, b in out["uranus"]["levels"]],
        "source": "Uranus palette shifted bluer (Irwin et al. 2024)",
    }
    PALETTE_FILE.write_text(json.dumps(out, indent=1))
    print(f"wrote {PALETTE_FILE}")


if __name__ == "__main__":
    main()
