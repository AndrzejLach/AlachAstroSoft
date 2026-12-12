"""Loading the recommender's rules (recommend_rules.yaml) with per-user, per-planet,
per-profile and per-session overrides."""

from __future__ import annotations

import copy
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from derot.core.appdirs import support_dir

DEFAULT_RULES = Path(__file__).with_name("recommend_rules.yaml")
USER_RULES_NAME = "recommend_rules.yaml"


@cache
def _shipped() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(DEFAULT_RULES.read_text())
    return data


def merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Deep merge: dicts merge key by key, anything else replaces."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _dotted(d: dict[str, Any]) -> dict[str, Any]:
    """{'selection.min_score_pct': 75} -> {'selection': {'min_score_pct': 75}}."""
    out: dict[str, Any] = {}
    for k, v in d.items():
        parts = k.split(".")
        cur = out
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = _dotted(v) if isinstance(v, dict) else v
    return out


def session_overrides(folder: Path | None) -> dict[str, Any]:
    """[recommend] from the nearest derot.toml."""
    if folder is None:
        return {}
    for d in [folder, *folder.parents]:
        f = d / "derot.toml"
        if f.exists():
            try:
                raw = tomllib.loads(f.read_text()).get("recommend", {})
            except tomllib.TOMLDecodeError:
                return {}
            return _dotted(raw)
    return {}


def resolve_rules(
    planet: str,
    profile: str | None = None,
    folder: Path | None = None,
    user_file: Path | None = None,
) -> dict[str, Any]:
    """The flat rule set for one session: defaults -> user file -> planet -> profile (and the
    profile's planet section) -> the session's derot.toml [recommend]. Without a profile, the
    session's equipment setup is used when a profile has its name."""
    shipped = _shipped()
    uf = user_file or (support_dir() / USER_RULES_NAME)
    user = yaml.safe_load(uf.read_text()) if uf.exists() else {}
    full = merge(shipped, user or {})
    sess = session_overrides(folder)
    profile = sess.pop("profile", None) or profile
    if not profile:
        from derot.core.capture.equipment import session_optics

        o = session_optics(folder)
        if o is not None and o.setup in (full.get("profiles") or {}):
            profile = o.setup
    rules = merge(full.get("defaults", {}), full.get("planets", {}).get(planet, {}))
    if profile:
        prof = full.get("profiles", {}).get(profile)
        if prof is None:
            raise ValueError(f"unknown rules profile {profile!r}")
        prof = dict(prof)
        prof_planets = prof.pop("planets", {})
        rules = merge(rules, prof)
        rules = merge(rules, prof_planets.get(planet, {}))
    rules = merge(rules, sess)
    rules["_meta"] = {"version": full.get("version", 1), "planet": planet, "profile": profile}
    return rules
