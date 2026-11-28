"""The decisions log: what was recommended, what you chose, how you rated the result.

One JSON object per line in ``~/Library/Application Support/AlachAstroSoft/decisions.jsonl``.
Nothing learns from it yet (layer 3); it is written so a later model has honest examples:
the session's metrics, the rules' recommendation, your final settings and your rating.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from derot import __version__
from derot.core.appdirs import support_dir

LOG_NAME = "decisions.jsonl"
KINDS = ("toggle", "reference", "window", "final", "rating")


def log_path() -> Path:
    return support_dir() / LOG_NAME


def session_features(analysis: Any) -> dict[str, Any]:
    """The metrics a learner would see: per stack and per session (no image data)."""
    if analysis is None:
        return {}
    return {
        "planet": analysis.planet,
        "summary": dict(analysis.summary.__dict__),
        "stacks": [
            {
                "tag": s.tag,
                "score": s.score,
                "sharpness_abs": s.sharpness_abs,
                "snr": s.snr,
                "clipped_pct": s.clipped_pct,
                "disc_px": s.disc_px,
                "altitude_deg": s.sky.altitude_deg,
                "time_utc": s.time_utc,
            }
            for s in analysis.stacks
        ],
    }


def chosen_settings(
    reference_utc: str | None,
    window_min: float | None,
    included: list[str],
    excluded: list[str],
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    return {
        "reference_utc": reference_utc,
        "window_min": window_min,
        "included": sorted(included),
        "excluded": sorted(excluded),
        "weights": weights or {},
    }


def log_decision(
    kind: str,
    folder: Path,
    recommendation: Any = None,
    final: dict[str, Any] | None = None,
    analysis: Any = None,
    rating: int | None = None,
    detail: dict[str, Any] | None = None,
    path: Path | None = None,
) -> Path:
    """Append one record. ``kind``: toggle | reference | window | final | rating."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if rating is not None and not 1 <= int(rating) <= 5:
        raise ValueError("rating is 1 to 5")
    rec: dict[str, Any] = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "kind": kind,
        "folder": str(folder),
        "software": f"derot {__version__}",
    }
    if recommendation is not None:
        rec["recommendation"] = {
            "source": recommendation.source,
            "reference_utc": recommendation.reference_utc,
            "window_half_min": recommendation.window_half_min,
            "included": [s.tag for s in recommendation.stacks if s.included],
            "excluded": [s.tag for s in recommendation.stacks if not s.included],
            "weights": dict(recommendation.preset.weights),
            "rules_meta": recommendation.rules.get("_meta", {}),
        }
    if final is not None:
        rec["final"] = final
    if analysis is not None:
        rec["session"] = session_features(analysis)
    if rating is not None:
        rec["rating"] = int(rating)
    if detail:
        rec["detail"] = detail
    p = path or log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return p


def read_log(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or log_path()
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
