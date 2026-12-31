# Checks BBKR and TRE against their papers: [1] Eqs. 16, 18, 19; [4] Eqs. 1, 2, Definition 1, Algorithm 1.
import math

import numpy as np
import pymannkendall
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rotation.policies.bbkr import BBKRPolicy, trust
from rotation.policies.tre import TREPolicy, increasing_trend_p, next_threshold, threat_score
from rotation.sim_core import Calibration, RotationCost, build_session, spawn_streams
from rotation.telemetry import Sample, TelemetryModel, make_trace

pytestmark = pytest.mark.phase3
CAL = Calibration.load()
WEIGHTS = (1.5, 1.0, 2.5)
finite = st.floats(-1e6, 1e6)


def test_trust_known_values() -> None:
    assert trust((0, 0, 0), WEIGHTS) == 0.5
    assert trust((1, 1, 1), WEIGHTS) == pytest.approx(1 / (1 + math.exp(5)))


@given(finite, finite, finite, st.floats(0, 1e6))
def test_trust_is_a_probability_and_falls_with_anomaly(b: float, c: float, s: float, more: float) -> None:
    assert 0 <= trust((b, c, s + more), WEIGHTS) <= trust((b, c, s), WEIGHTS) <= 1


def test_smoothing_follows_the_formula_and_one_bad_event_does_not_rotate() -> None:
    policy = BBKRPolicy(CAL)
    policy.observe(Sample(bbkr=(100, 100, 100)), 5)
    assert policy.signal == pytest.approx(0.7) and not policy.should_rotate(5)
    for step in range(2):
        policy.observe(Sample(bbkr=(100, 100, 100)), 10 + 5 * step)
    assert policy.signal == pytest.approx(0.343) and policy.should_rotate(15)


@given(st.floats(0, 1), st.floats(0, 1))
def test_threat_score_lies_between_its_inputs(p: float, s: float) -> None:
    assert min(p, s) - 1e-12 <= threat_score(p, s, 0.65) <= max(p, s) + 1e-12


@given(st.floats(0.4, 0.9), st.floats(0, 1))
def test_threshold_stays_clamped_and_moves_towards_the_target(theta: float, fpr: float) -> None:
    new = next_threshold(theta, fpr, 0.05, 0.02, 0.40, 0.90)
    assert 0.40 <= new <= 0.90
    assert new >= theta if fpr >= 0.02 else new <= theta


def test_trend_matches_the_reference_library() -> None:
    rng = np.random.default_rng(0)
    for slope in (0.0, 0.05, 0.2, -0.1):
        for _ in range(20):
            series = np.round(rng.normal(size=30) + slope * np.arange(30), 1)  # rounding creates ties
            reference = pymannkendall.original_test(series)
            if reference.s > 0:
                assert increasing_trend_p(list(series)) == pytest.approx(reference.p / 2, abs=1e-9)
            else:
                assert increasing_trend_p(list(series)) == 1.0
    assert increasing_trend_p([]) == increasing_trend_p([1.0] * 30) == 1.0


def test_tre_rotates_at_theta_and_on_a_hidden_rise() -> None:
    policy = TREPolicy(CAL)
    policy.observe(Sample(tre_mean=0.3, tre_peak=0.5999), 5)
    assert not policy.should_rotate(5)
    policy.observe(Sample(tre_mean=0.3, tre_peak=0.60), 10)
    assert policy.should_rotate(10)
    rising = TREPolicy(CAL)
    for i in range(360):
        rising.observe(Sample(tre_mean=0.3 + i / 2000, tre_peak=0.5), 5 * i)
    assert rising.should_rotate(1800)
    rising.on_rotation(1800)
    assert not rising.should_rotate(1805)


def test_false_alarms_raise_theta_once_a_day_and_the_drift_guard_rejects_big_shifts() -> None:
    policy = TREPolicy(CAL)
    for _ in range(48):
        policy.on_receipt(True)
    for i in range(17280):
        policy.observe(Sample(tre_mean=0.4, tre_peak=0.4), 5 * i)
        if i == 17278:
            assert policy.threshold == 0.60
    assert policy.threshold == pytest.approx(0.60 + 0.05 * 0.98)
    assert policy.baseline == policy.initial_baseline and policy.false_positives == 0


@pytest.mark.parametrize("policy_class", [BBKRPolicy, TREPolicy])
def test_session_invariants_and_determinism(policy_class: type) -> None:
    calibration = CAL.override({"simulation.horizon_s": 172800})

    def run():
        streams = spawn_streams(3, ("traffic", "compromise", "link"))
        trace = make_trace(calibration, streams["traffic"], streams["compromise"])
        model = TelemetryModel(calibration, trace)
        session = build_session(calibration, policy_class(calibration), model, RotationCost(0, 0, 32, 32),
                                streams["link"])
        session.env.run()
        return session

    first, second = run(), run()
    assert first.keys.rotations == second.keys.rotations and first.exposures == second.exposures
    ends = [r.end for r in first.keys.rotations]
    assert ends and all(b > a for a, b in zip(ends, ends[1:], strict=False))
    assert all(e.duration >= 0 and 0 <= e.visible_for <= e.duration for e in first.exposures)
    assert first.keys.age() >= 0
