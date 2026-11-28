"""Reference colour palettes per planet: colour (Lab a*, b*) as a function of brightness.

Built from published true-colour spacecraft/Hubble images (scripts/build_palettes.py; the table
is in palettes.json). Matching keeps the image's own brightness (all detail) and moves its
colour toward the reference colour for that brightness, so belts stay belts and zones stay zones.
"""

from __future__ import annotations

import itertools
import json
from functools import cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot.core.postprocess.ops import F32

PALETTE_FILE = Path(__file__).with_name("palettes.json")
N_BINS = 16


def palette_from_image(rgb: F32, mask: F32) -> dict[str, Any]:
    """Median a*, b* in N_BINS brightness quantiles of the masked area."""
    lab = cv2.cvtColor(np.clip(rgb, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)
    sel = mask > 0.5
    lum, a, b = lab[..., 0][sel], lab[..., 1][sel], lab[..., 2][sel]
    qs = np.quantile(lum, np.linspace(0, 1, N_BINS + 1))
    rows = []
    for lo, hi in itertools.pairwise(qs):
        s = (lum >= lo) & (lum <= hi)
        if s.sum() < 10:
            continue
        rows.append([float((lo + hi) / 2 / 100.0), float(np.median(a[s])), float(np.median(b[s]))])
    return {"levels": rows}


@cache
def builtin_palettes() -> dict[str, Any]:
    if not PALETTE_FILE.exists():
        return {}
    data: dict[str, Any] = json.loads(PALETTE_FILE.read_text())
    return data


def match_palette(img: F32, mask: F32, palette: dict[str, Any], strength: float = 1.0) -> F32:
    """Move colours inside the mask toward the palette's colour for each brightness."""
    if img.ndim != 3 or strength <= 0 or not palette.get("levels"):
        return img
    lab = cv2.cvtColor(np.clip(img, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)
    lum = lab[..., 0]
    sel = mask > 0.05
    if sel.sum() < 50:
        return img
    rows = np.array(palette["levels"], dtype=np.float64)
    # map our brightness range onto the reference range by rank (quantiles inside the mask)
    our = lum[sel]
    ranks = np.searchsorted(np.sort(our), lum, side="left") / max(our.size - 1, 1)
    ref_q = np.linspace(0, 1, len(rows))
    ta = np.interp(ranks, ref_q, rows[:, 1])
    tb = np.interp(ranks, ref_q, rows[:, 2])
    # keep our own local colour variation (chroma detail) around the target colour
    a, b = lab[..., 1], lab[..., 2]
    a_s, b_s = cv2.GaussianBlur(a, (0, 0), 3), cv2.GaussianBlur(b, (0, 0), 3)
    w = np.clip(mask * strength, 0, 1)
    lab[..., 1] = a + w * (ta - a_s)
    lab[..., 2] = b + w * (tb - b_s)
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2RGB), 0, 1).astype(np.float32)
