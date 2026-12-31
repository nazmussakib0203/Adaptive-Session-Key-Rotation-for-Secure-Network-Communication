# Covers known relations between runs. Others sit beside the code: influence and exposure,
# zero stealth budget (test_adversary) and matched rate (test_runner).
import numpy as np
import pytest

from rotation.runner import Job, read_seeds, run_job

pytestmark = pytest.mark.phase9
SEEDS = read_seeds("tune")[:3]
SHORT = {"simulation.horizon_s": 2 * 86400.0}


@pytest.mark.parametrize("policy", ["static", "bbkr", "tre", "calis", "rocket"])
def test_hybrid_never_costs_less_and_leaves_exposure_almost_unchanged(policy):
    for seed in SEEDS:
        classical, hybrid = (run_job(Job(policy, regime, 0.5, 300.0, seed, overrides=SHORT))
                             for regime in ("classical", "hybrid"))
        for column in ("client_cpu_s", "gateway_cpu_s", "bytes"):
            assert hybrid[column] >= classical[column]
        # Rotations take milliseconds, so decisions made every 5 s should not notice the regime.
        assert hybrid["rotations"] == classical["rotations"]
        assert hybrid["mean_exposure_s"] == pytest.approx(classical["mean_exposure_s"], abs=5.0)


def test_a_faster_timer_gives_shorter_exposure():
    means = [np.mean([run_job(Job("matched_rate", "classical", 0.0, 0.0, seed, period_s=period))
                      ["mean_exposure_s"] for seed in SEEDS]) for period in (1800.0, 7200.0, 28800.0)]
    assert means[0] < means[1] < means[2]
    # A compromise lands at a random point of the period, so half a period is expected.
    assert means[0] == pytest.approx(900.0, rel=0.25)


def test_lag_beyond_the_run_equals_no_attacker():
    runs = [run_job(Job("bbkr", "classical", influence, lag, SEEDS[0], overrides=SHORT))
            for influence, lag in ((0.0, 0.0), (1.0, 1e9))]
    assert runs[0]["mean_exposure_s"] == runs[1]["mean_exposure_s"]
