"""Image sharpness of a planet frame (how much real detail, not how well the outline fitted).

The same score the session analysis uses (core/analysis/metrics.py): the geometric mean of
in-disc Laplacian detail (noise removed) and limb contrast, both relative to the disc
brightness. Frames of one night are compared relative to the best one (1.0 = sharpest).
"""

from __future__ import annotations

from typing import Any

from numpy.typing import NDArray

from derot.core.measure.model import Measurement

METRIC_VERSION = 2  # 2: analysis score (Laplacian detail x limb contrast); 1: DoG band-pass


def sharpness(data: NDArray[Any], m: Measurement) -> float:
    from derot.core.analysis.metrics import disc_from_measurement, sharpness_parts

    detail, limb = sharpness_parts(data, disc_from_measurement(m))
    return float((detail * limb) ** 0.5)


def relative(scores: dict[Any, float]) -> dict[Any, float]:
    best = max(scores.values(), default=0.0)
    return {k: (v / best if best > 0 else 0.0) for k, v in scores.items()}
