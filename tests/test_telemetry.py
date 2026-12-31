# Covers the compromise model, the surrogate channels and the shared random numbers.
import numpy as np
import pytest
from scipy.stats import norm

from rotation.sim_core import Calibration, spawn_streams
from rotation.telemetry import TelemetryModel, Trace, correlated_noise, draw_quiet_periods, make_trace

pytestmark = pytest.mark.phase2
CAL = Calibration.load()


def trace(seed: int = 5, **changes: float) -> Trace:
    streams = spawn_streams(seed, ("traffic", "compromise"))
    calibration = CAL.override({f"simulation.{k}": v for k, v in changes.items()})
    return make_trace(calibration, streams["traffic"], streams["compromise"])


TRACE = trace()
MODEL = TelemetryModel(CAL, TRACE)


def test_same_seed_gives_the_same_trace_and_other_seeds_do_not() -> None:
    again, other = trace(), trace(6)
    assert np.array_equal(TRACE.bbkr_noise, again.bbkr_noise)
    assert np.array_equal(TRACE.compromise_times, again.compromise_times)
    assert not np.array_equal(TRACE.afn, other.afn)


def test_quiet_period_reproduces_the_published_quantiles() -> None:
    table = CAL.get("compromise.quiet_quantiles")
    minutes = draw_quiet_periods(np.random.default_rng(0), table, 200_000) / 60
    assert np.median(minutes) == pytest.approx(19.15, rel=0.02)
    assert np.quantile(minutes, 0.95) == pytest.approx(40.75, rel=0.02)
    assert np.mean(minutes < 29.75) == pytest.approx(0.73, abs=0.01)


def test_noise_has_the_requested_variance_and_correlations() -> None:
    noise = TRACE.bbkr_noise
    assert noise.std(axis=0) == pytest.approx([1, 1, 1], abs=0.02)
    assert np.corrcoef(noise.T)[0, 2] == pytest.approx(0.296, abs=0.02)
    assert np.corrcoef(noise[1:, 0], noise[:-1, 0])[0, 1] == pytest.approx(0.27, abs=0.02)
    assert correlated_noise(np.random.default_rng(0), (10,), 0.0).shape == (10,)


@pytest.mark.parametrize(("channel", "auc"), [(0, 0.941), (1, 0.902), (2, 0.982)])
def test_channel_shift_reproduces_the_published_auc(channel: int, auc: float) -> None:
    benign = np.array([MODEL.sample(i).bbkr[channel] for i in range(20000)])
    attack = np.array([MODEL.sample(i, visible=1).bbkr[channel] for i in range(20000, 40000)])
    # For two equal-variance normals, AUC = Phi(d / sqrt(2)).
    separation = (attack.mean() - benign.mean()) / np.sqrt((benign.var() + attack.var()) / 2)
    assert norm.cdf(separation / np.sqrt(2)) == pytest.approx(auc, abs=0.006)


def test_threat_scores_match_the_published_levels() -> None:
    overt = np.mean([MODEL.sample(i, visible=1).tre_mean for i in range(500)])
    evasive = np.mean([MODEL.sample(i, visible=1, hide=1).tre_mean for i in range(500)])
    assert overt == pytest.approx(0.82, abs=0.002) and evasive == pytest.approx(0.55, abs=0.002)


def test_hiding_never_strengthens_a_signature_and_injection_never_weakens_one() -> None:
    for i in range(0, 5000, 50):
        previous = MODEL.sample(i, visible=1)
        for hide in (0.25, 0.5, 0.75, 1.0):
            now = MODEL.sample(i, visible=1, hide=hide)
            assert now.tre_mean <= previous.tre_mean and now.entropy <= previous.entropy
            assert all(a <= b for a, b in zip(now.bbkr, previous.bbkr, strict=True))
            assert now.records <= previous.records and now.afn <= max(previous.afn, 20)
            previous = now
        assert MODEL.sample(i, inject=1).tre_mean > MODEL.sample(i).tre_mean


def test_physical_ranges_hold_and_nothing_is_nan() -> None:
    assert (TRACE.payload >= 0).all() and (TRACE.records >= 0).all() and (TRACE.entropy <= 8).all()
    for array in vars(TRACE).values():
        assert np.isfinite(array).all()
    assert (np.diff(TRACE.compromise_times) > 0).all()


def test_very_short_horizons_give_empty_but_valid_traces() -> None:
    empty = trace(horizon_s=0)
    assert empty.epochs == 0 and len(empty.compromise_times) == 0
