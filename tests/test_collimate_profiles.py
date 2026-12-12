"""Collimation profiles per telescope type (core/collimate/profiles.py)."""

import numpy as np
import pytest

from derot.core.capture.equipment import SCOPE_KINDS
from derot.core.collimate.measure import measure
from derot.core.collimate.profiles import PROFILES, profile_for
from derot.core.collimate.session import CollimationSession, SessionOptions
from derot.core.collimate.synth import random_rig

SUPPORTED = [(k, e.key) for k, p in PROFILES.items() if p.supported for e in p.elements]


def test_every_scope_kind_has_a_profile():
    assert set(PROFILES) == set(SCOPE_KINDS)
    for p in PROFILES.values():
        if p.supported:
            assert p.elements and p.before and p.obstruction
            for e in p.elements:
                assert e.view in {"behind", "front"} and e.hardware and e.each_turn and e.diagram
        else:
            assert not p.elements and p.reason
    assert (
        not profile_for("refractor").supported
        and "not supported" in profile_for("refractor").reason
    )
    assert profile_for(None).kind == "other" and profile_for("unknown").kind == "other"


def test_sct_secondary_is_seen_from_the_front_and_capped():
    p = profile_for("schmidt-cassegrain")
    e = p.element()
    assert e.key == "secondary" and e.view == "front" and e.max_sixteenths == 2
    sess = CollimationSession(SessionOptions(probe_sixteenths=e.probe_sixteenths), profile=p)
    st = sess.state()
    assert st["profile"]["kind"] == "schmidt-cassegrain" and st["element"] == "secondary"
    assert st["profile"]["elements"][0]["seen_from"] == "seen from the front"


def _feed(sess, rig, n):
    for _ in range(n):
        r = measure(rig.frame())
        r.time = 0.0
        sess.add(r)


@pytest.mark.parametrize(("kind", "element"), SUPPORTED)
def test_converges_for_every_type(kind: str, element: str) -> None:
    p = profile_for(kind)
    el = p.element(element)
    rig = random_rig(4)
    rig.spec.obstruction = p.obstruction or 0.33
    opts = SessionOptions(window=8, min_readings=4, tolerance=0.02)
    opts.probe_sixteenths = el.probe_sixteenths
    sess = CollimationSession(opts, profile=p, element=element)
    _feed(sess, rig, 6)
    assert "seen from" in sess.guide()["text"]
    for _ in range(6):
        if sess.response() is not None:
            break
        probe = sess.guide()["probe"]
        rig.apply(probe)
        sess.record(probe, "probe")
        _feed(sess, rig, 6)
    assert sess.response() is not None
    for _ in range(20):
        adv = sess.advice()
        assert adv is not None
        if adv.collimated:
            break
        cap = el.max_sixteenths
        assert cap is None or max(abs(t.turns) for t in adv.turns) <= cap / 16 + 1e-9
        t = [x.turns for x in adv.turns]
        rig.apply(t)
        sess.record(t, "advice")
        _feed(sess, rig, 6)
    assert float(np.hypot(*rig.true_offset())) < 0.03
