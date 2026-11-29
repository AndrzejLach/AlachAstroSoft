"""Rule-based preset recommendation from a session analysis.

Every number comes from the rules (recommend_rules.yaml + overrides); every decision carries a
plain-language reason. ``Recommender`` is the interface a learned model (layer 3) will
implement later - to replace the rules or to adjust their output.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from astropy.time import Time, TimeDelta

from derot.core.analysis.session import SessionAnalysis, StackAnalysis
from derot.core.batch.presets import Preset
from derot.core.recommend.rules import resolve_rules

FILE_NAME = "session.recommendation.json"
SCHEMA = "derot.session-recommendation"
VERSION = 1


@dataclass
class StackDecision:
    tag: str
    file: str
    time_utc: str
    score: float
    included: bool
    weight: float
    reason: str  # why it is in (or out)


@dataclass
class Recommendation:
    preset: Preset
    reference_utc: str
    window_half_min: float
    stacks: list[StackDecision]
    fit_mode: str
    moons: bool
    rings: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rules: dict[str, Any] = field(default_factory=dict)
    source: str = "rules"  # later: "model", "rules+model"

    @property
    def included(self) -> list[StackDecision]:
        return [s for s in self.stacks if s.included]

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["preset"] = self.preset.to_dict()
        return {"schema": SCHEMA, "version": VERSION, **d}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Recommendation:
        from derot.core.batch.presets import _coerce

        if d.get("schema") != SCHEMA:
            raise ValueError("not a derot recommendation")
        raw = dict(d["preset"])
        preset = _coerce(raw, Preset())
        return cls(
            preset=preset,
            reference_utc=d["reference_utc"],
            window_half_min=d["window_half_min"],
            stacks=[StackDecision(**s) for s in d["stacks"]],
            fit_mode=d["fit_mode"],
            moons=d["moons"],
            rings=d["rings"],
            reasons=list(d.get("reasons", [])),
            warnings=list(d.get("warnings", [])),
            rules=dict(d.get("rules", {})),
            source=d.get("source", "rules"),
        )

    def save(self, folder: Path) -> Path:
        p = folder / FILE_NAME
        p.write_text(json.dumps(self.to_json(), indent=1))
        return p

    @classmethod
    def load(cls, folder: Path) -> Recommendation:
        return cls.from_json(json.loads((folder / FILE_NAME).read_text()))


class Recommender(Protocol):
    """Anything that turns a session analysis into a recommendation."""

    def recommend(self, analysis: SessionAnalysis) -> Recommendation: ...


# --- the rules, each a small pure function (tested one by one) -------------------------------


def hhmm(t: Time | str) -> str:
    tt = t if isinstance(t, Time) else Time(t, scale="utc")
    return str(tt.utc.isot)[11:16]


def selection_reason(s: StackAnalysis, sel: dict[str, Any], use_altitude: bool) -> str | None:
    """Why a stack is left out by the quality rules (None: it stays)."""
    if sel.get("drop_uncertain_time", True) and s.time_uncertain:
        return f"Excluded {hhmm(s.time_utc)} — time uncertain ({s.time_source})"
    if s.clipped_pct > float(sel["max_clipped_pct"]):
        return (
            f"Excluded {hhmm(s.time_utc)} — {s.clipped_pct:.1f}% of the disc saturated "
            f"(limit {sel['max_clipped_pct']}%)"
        )
    alt = s.sky.altitude_deg
    if use_altitude and alt is not None and alt < float(sel["min_altitude_deg"]):
        return (
            f"Excluded {hhmm(s.time_utc)} — planet at {alt:.0f}° altitude "
            f"(minimum {sel['min_altitude_deg']}°)"
        )
    if s.score < float(sel["min_score_pct"]):
        return (
            f"Excluded {hhmm(s.time_utc)} — sharpness {s.score:.0f}% of best "
            f"(limit {sel['min_score_pct']:g}%)"
        )
    return None


def stack_weight(score: float, power: float) -> float:
    """Better stacks count much more: (score / 100) ** power."""
    return float(round(max(score, 0.0) / 100.0, 6) ** float(power))


def window_half_minutes(disc_px: float, w: dict[str, Any]) -> float:
    """Half-width of the derotation window, in minutes.

        half = clamp(half_min * min(1, resolution_ref_px / D), min_half_min, half_min)

    D is the planet's diameter in pixels. Derotation removes the planet's rotation exactly, but
    not what the model cannot know: features drifting against the longitude system, small
    errors of the fitted centre and rotation, and changes near the limb. Each shows up as a
    displacement of about (radius in px) x (angular error rate) x (time from the reference).
    Keeping that displacement below a fixed fraction of a pixel therefore needs a window that
    shrinks in proportion as the planet gets bigger on the sensor; ``half_min`` (per planet)
    is the window known to work at ``resolution_ref_px``, and smaller images never get more
    than it (other limits - changing seeing, the planet's own weather - take over there).
    """
    half_max = float(w["half_min"])
    ref = float(w["resolution_ref_px"])
    scale = min(1.0, ref / disc_px) if disc_px > 0 else 1.0
    return float(np.clip(half_max * scale, float(w["min_half_min"]), half_max))


def reference_time(
    stacks: list[StackAnalysis], weights: dict[str, float], half_min: float, cluster_pct: float
) -> tuple[Time, list[StackAnalysis]]:
    """Weighted time centre of the best-quality cluster: the stacks scoring >= cluster_pct of
    the best that fit in one window, the window placed where their total weight is largest."""
    if not stacks:
        raise ValueError("no stacks")
    best = max(s.score for s in stacks)
    good = [s for s in stacks if s.score >= cluster_pct / 100.0 * best] or stacks
    t0 = good[0].time
    mins = np.array([float((s.time - t0).sec) / 60.0 for s in good])
    ws = np.array([weights.get(s.tag, 0.0) for s in good])
    best_sum, best_set, best_spread = -1.0, np.zeros(len(good), bool), math.inf
    for c in mins:  # windows centred on each candidate; ties: the tighter cluster
        inside = np.abs(mins - c) <= half_min
        tot = float(ws[inside].sum())
        spread = float(np.ptp(mins[inside])) if inside.any() else 0.0
        if tot > best_sum + 1e-9 or (abs(tot - best_sum) <= 1e-9 and spread < best_spread):
            best_sum, best_set, best_spread = tot, inside, spread
    sel_m, sel_w = mins[best_set], ws[best_set]
    centre = float(np.average(sel_m, weights=sel_w)) if sel_w.sum() > 0 else float(sel_m.mean())
    cluster = [s for s, k in zip(good, best_set, strict=True) if k]
    return t0 + TimeDelta(centre * 60.0, format="sec"), cluster


def fit_mode(phase_deg: float, median_snr: float, fit: dict[str, Any]) -> tuple[str, list[str]]:
    modes, why = [], []
    if phase_deg > float(fit["phase_mode_above_deg"]):
        modes.append("phase-aware")
        why.append(
            f"Phase-aware limb fit — phase angle {phase_deg:.0f}° "
            f"(above {fit['phase_mode_above_deg']}°): the terminator side is ignored"
        )
    if median_snr < float(fit["low_snr_below"]):
        modes.append("robust")
        why.append(f"Robust limb fit — median SNR {median_snr:.0f} (below {fit['low_snr_below']})")
    return ("+".join(modes) or "standard"), why


def moon_trigger(stacks: list[StackAnalysis]) -> tuple[bool, str | None]:
    names: dict[str, set[str]] = {}
    for s in stacks:
        for m in s.sky.moons:
            if m.on_disc:
                names.setdefault(m.name, set()).add("transit")
            if m.shadow_on_disc:
                names.setdefault(m.name, set()).add("shadow")
    if not names:
        return False, None
    parts = [f"{n} ({' + '.join(sorted(k))})" for n, k in sorted(names.items())]
    return True, "Moon correction on — on the disc in the window: " + ", ".join(parts)


def seeing_change(stacks: list[StackAnalysis], drop_pts: float) -> str | None:
    """'seeing worsened after HH:MM' when the median score after the session's change point is
    at least ``drop_pts`` lower than before it (>= 3 stacks each side)."""
    if len(stacks) < 6:
        return None
    sc = np.array([s.score for s in stacks], dtype=float)
    n = len(sc)
    # the change point: the split that leaves each side most uniform (least squares)
    costs = {k: float(np.var(sc[:k]) * k + np.var(sc[k:]) * (n - k)) for k in range(3, n - 2)}
    if not costs:
        return None
    best_k = min(costs, key=lambda k: costs[k])
    best_d = float(np.median(sc[:best_k]) - np.median(sc[best_k:]))
    if abs(best_d) < drop_pts:
        return None
    when = hhmm(stacks[best_k - 1].time_utc)
    if best_d > 0:
        return f"Seeing worsened after {when} (median score down {best_d:.0f} points)"
    return f"Seeing improved after {when} (median score up {-best_d:.0f} points)"


# --- the recommender -----------------------------------------------------------------------


class RuleRecommender:
    """Deterministic, offline recommendation from the rules file."""

    def __init__(self, profile: str | None = None, user_rules: Path | None = None) -> None:
        self.profile = profile
        self.user_rules = user_rules

    def rules_for(self, analysis: SessionAnalysis) -> dict[str, Any]:
        return resolve_rules(analysis.planet, self.profile, Path(analysis.folder), self.user_rules)

    def recommend(self, analysis: SessionAnalysis) -> Recommendation:
        r = self.rules_for(analysis)
        sel, wn = r["selection"], r["window"]
        stacks = analysis.stacks
        use_alt = analysis.site is not None
        reasons: list[str] = []
        warnings: list[str] = list(analysis.warnings)

        # a) quality selection
        out: dict[str, str] = {}
        for s in stacks:
            why = selection_reason(s, sel, use_alt)
            if why:
                out[s.tag] = why
        # b) weights
        power = float(r["weights"]["power"])
        weights = {s.tag: stack_weight(s.score, power) for s in stacks}
        # d) window from the resolution
        disc = float(analysis.summary.disc_px_median)
        half = window_half_minutes(disc, wn)
        reasons.append(
            f"Window ±{half:.0f} min — {analysis.planet.capitalize()} default "
            f"±{float(wn['half_min']):g} min"
            + (
                f", scaled for a {disc:.0f} px disc "
                f"(reference {float(wn['resolution_ref_px']):g} px)"
                if half < float(wn["half_min"])
                else f" (disc {disc:.0f} px)"
            )
        )
        # c) reference time from the best cluster of what is left
        kept = [s for s in stacks if s.tag not in out] or stacks
        ref, cluster = reference_time(
            kept, weights, half, float(r["reference"]["cluster_min_score_pct"])
        )
        reasons.append(
            f"Reference {hhmm(ref)} UT — weighted centre of the {len(cluster)} best stacks "
            f"({hhmm(cluster[0].time_utc)} to {hhmm(cluster[-1].time_utc)})"
        )
        for s in kept:
            dt = abs(float((s.time - ref).sec)) / 60.0
            if s.tag not in out and dt > half:
                out[s.tag] = (
                    f"Excluded {hhmm(s.time_utc)} — {dt:.0f} min from the reference "
                    f"(window ±{half:.0f} min)"
                )
        decisions = []
        for s in stacks:
            inc = s.tag not in out
            decisions.append(
                StackDecision(
                    s.tag,
                    s.file,
                    s.time_utc,
                    s.score,
                    inc,
                    round(weights[s.tag], 4) if inc else 0.0,
                    f"Included {hhmm(s.time_utc)} — score {s.score:.0f}, weight "
                    f"{weights[s.tag]:.2f}"
                    if inc
                    else out[s.tag],
                )
            )
        chosen = [s for s in stacks if s.tag not in out]
        reasons.append(
            f"Weights = (score/100)^{power:g}: the best stack counts "
            f"{(1 / max(min((weights[s.tag] for s in chosen), default=1), 1e-6)):.1f}x "
            "the weakest one kept"
            if chosen
            else "No stack passed the rules"
        )
        # e) limb fit
        med_snr = float(np.median([s.snr for s in stacks])) if stacks else 0.0
        phase = max((s.sky.phase_deg for s in stacks), default=0.0)
        mode, why_fit = fit_mode(phase, med_snr, r["fit"])
        reasons += why_fit
        # f) moons / rings
        moons = False
        if r["moons"].get("auto", True):
            moons, why_m = moon_trigger(chosen)
            if why_m:
                reasons.append(why_m)
        rings = analysis.planet == "saturn" and bool(r["rings"].get("auto", True))
        if rings:
            reasons.append("Ring handling on — globe derotated, rings from the reference frame")
        # g) warnings
        wr = r["warnings"]
        if len(chosen) < int(wr["min_stacks"]):
            warnings.append(
                f"Only {len(chosen)} stack{'s' if len(chosen) != 1 else ''} left after "
                "filtering — consider lowering the limits or using more of the session"
            )
        change = seeing_change(stacks, float(wr["seeing_drop_pct"]))
        if change:
            warnings.append(change)
        alts = [s.sky.altitude_deg for s in stacks if s.sky.altitude_deg is not None]
        if alts and max(alts) < float(wr["low_altitude_deg"]):
            warnings.append(
                f"Planet below {wr['low_altitude_deg']}° altitude for the whole session "
                f"(max {max(alts):.0f}°): expect colour dispersion — is an ADC / RGB "
                "alignment applied?"
            )
        spreads = [st.rgb_spread_px for st in stacks if st.rgb_spread_px is not None]
        if spreads and max(spreads) > float(wr["rgb_spread_px"]):
            warnings.append(
                f"Colour dispersion up to {max(spreads):.1f} px between red and blue "
                f"(limit {wr['rgb_spread_px']} px) — is the ADC set? Each stack's channels are "
                "aligned before derotation"
            )
        judged = [st.rgb_along_vertical for st in stacks if st.rgb_along_vertical is not None]
        off = sum(1 for v in judged if v is False)
        if judged and off / len(judged) > float(wr["rgb_off_vertical_share"]):
            warnings.append(
                f"Red/blue shift is not toward the zenith in {off} of {len(judged)} stacks — "
                "an ADC set too strong, or check the image orientation"
            )
        for g in analysis.summary.gaps:
            if float(g["minutes"]) >= float(wr["min_gap_min"]):
                warnings.append(
                    f"Gap of {g['minutes']:.0f} min between {g['after']} and {g['before']}"
                )

        preset = Preset(
            name="recommended",
            description="Recommended from the session analysis",
            mode="mid",
            window_min=round(2 * half, 2),
            reference=str(ref.utc.isot),
            exclude=tuple(sorted(out)),
            weights={d.tag: d.weight for d in decisions if d.included},
            fit_mode=mode,
            moons=moons,
            rings=rings if analysis.planet == "saturn" else None,
        )
        return Recommendation(
            preset=preset,
            reference_utc=str(ref.utc.isot),
            window_half_min=round(half, 2),
            stacks=decisions,
            fit_mode=mode,
            moons=moons,
            rings=rings,
            reasons=reasons,
            warnings=warnings,
            rules=r,
        )


def recommend_folder(
    folder: Path,
    profile: str | None = None,
    reuse: bool = True,
    out_dir: Path | None = None,
    family: str | None = None,
    night: str | None = None,
) -> tuple[SessionAnalysis, Recommendation]:
    """Analyse (or reuse a saved analysis newer than every stack) and recommend; saves both
    in the session folder, or in ``out_dir`` (for read-only folders such as testdata/)."""
    store = out_dir or folder
    store.mkdir(parents=True, exist_ok=True)
    from derot.core.analysis.session import FILE_NAME as ANALYSIS
    from derot.core.analysis.session import analyse_session
    from derot.core.io.images import IMAGE_SUFFIXES

    saved = store / ANALYSIS
    from derot.core.measure.model import MEASUREMENTS_DIR

    mdir = folder / MEASUREMENTS_DIR
    newest = max(
        (
            f.stat().st_mtime
            for f in [*folder.iterdir(), *(mdir.iterdir() if mdir.is_dir() else [])]
            if f.suffix.lower() in IMAGE_SUFFIXES or f.name.endswith(".derot.json")
        ),
        default=0.0,
    )
    if reuse and saved.exists() and saved.stat().st_mtime >= newest and not (family or night):
        analysis = SessionAnalysis.load(store)
    else:
        rules = resolve_rules("jupiter", profile, folder)  # analysis knobs are planet-agnostic
        analysis = analyse_session(
            folder,
            family=family,
            night=night,
            break_h=float(rules["analysis"]["session_break_h"]),
            gap_factor=float(rules["analysis"]["gap_factor"]),
            stable_per_hour=float(rules["analysis"]["trend_stable_per_hour"]),
        )
        analysis.save(store)
    rec = RuleRecommender(profile).recommend(analysis)
    rec.save(store)
    return analysis, rec


def finite(x: float) -> bool:
    return math.isfinite(x)


def apply_recommendation(images: list[Any], rec: Recommendation) -> list[str]:
    """Mark MeasuredImages selected/left out as recommended and give them the recommended
    weights (stored where the stacking engine reads them). Returns tags it did not know."""
    by_tag = {s.tag: s for s in rec.stacks}
    unknown = []
    for mi in images:
        d = by_tag.get(mi.tag)
        if d is None:
            mi.selected, mi.why = False, "not in the session analysis"
            unknown.append(mi.tag)
            continue
        mi.selected = d.included
        mi.why = "" if d.included else d.reason
        if d.included:
            mi.meas.fit["weight"] = d.weight
        mi.meas.fit["score"] = d.score
    return unknown
