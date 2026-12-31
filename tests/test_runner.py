# Covers the runner: shared random numbers, parallel runs matching serial ones, controls and metrics.
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rotation import runner
from rotation.policies.matched_rate import MatchedRatePolicy
from rotation.policies.random_rotation import RandomRotationPolicy
from rotation.runner import MAIN_POLICIES, Job, load_grid, matched_controls, prepare, run_jobs

pytestmark = pytest.mark.phase7
SHORT = {"simulation.horizon_s": 172800}


def job(policy: str, **options) -> Job:
    return Job(policy, options.pop("regime", "classical"), 0.5, 300, 11, overrides=SHORT, **options)


def test_all_policies_see_identical_traffic_and_compromises() -> None:
    traces = [prepare(job(policy)).model.trace for policy in MAIN_POLICIES]
    for other in traces[1:]:
        for name, values in vars(traces[0]).items():
            assert np.array_equal(values, getattr(other, name)), name


def test_results_do_not_depend_on_the_number_of_workers() -> None:
    jobs = [job(policy) for policy in MAIN_POLICIES]
    pd.testing.assert_frame_equal(run_jobs(jobs, 1), run_jobs(jobs, 2))


def test_metrics_are_consistent() -> None:
    table = run_jobs([job(p, regime=r) for p in MAIN_POLICIES for r in ("classical", "hybrid")], 2)
    assert (table.false_rotations <= table.rotations).all()
    assert table.exposed_share.between(0, 1).all() and table.held_share.dropna().between(0, 1).all()
    assert (table.effective_exposure_s <= table.mean_exposure_s + 1e-9).all()
    wide = table.pivot(index="policy", columns="regime")
    assert (wide["client_cpu_s"]["hybrid"] > wide["client_cpu_s"]["classical"]).all()
    assert (wide["bytes"]["hybrid"] > wide["bytes"]["classical"]).all()


def test_matched_control_hits_its_target_count() -> None:
    period = 1700.0
    session = prepare(job("matched_rate", period_s=period))
    session.env.run()
    assert len(session.keys.rotations) == pytest.approx(172800 / period, abs=1)


def test_random_control_has_the_requested_mean() -> None:
    policy = RandomRotationPolicy(100.0, np.random.default_rng(0))
    draws = []
    for _ in range(20000):
        draws.append(policy.threshold)
        policy.on_rotation(0)
    assert np.mean(draws) == pytest.approx(100, rel=0.03)


def test_controls_reject_non_positive_periods_and_unknown_policies_fail() -> None:
    with pytest.raises(ValueError):
        MatchedRatePolicy(0)
    with pytest.raises(ValueError):
        RandomRotationPolicy(-1, np.random.default_rng(0))
    with pytest.raises(ValueError):
        prepare(job("unknown"))


def test_grid_expansion_and_control_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    grid = tmp_path / "g.yaml"
    grid.write_text("{regime: hybrid, policies: [bbkr, static], influence: [0.0, 1.0], lag_s: [0, 60], "
                    "seed_set: test, seeds: 2}")
    jobs = load_grid(grid)
    assert len(jobs) == 2 * 3 * 2 and {j.regime for j in jobs} == {"hybrid"}
    assert {j.seed for j in jobs} == set(runner.read_seeds("test")[:2])
    rows = pd.DataFrame([vars(j) | {"rotations": 7, "rotations_per_day": 1.0} for j in jobs])
    controls = matched_controls(rows)
    assert len(controls) == 6 and {c.matched_to for c in controls} == {"bbkr"}
    assert controls[0].period_s == pytest.approx(86400)


def test_a_run_without_compromises_or_rotations_gives_nan_not_an_error() -> None:
    empty = Job("static", "classical", 0.0, 0, 1, overrides={"simulation.horizon_s": 3600,
                                                             "compromise.mean_interval_s": 1e12})
    row = run_jobs([empty], 1).iloc[0]
    assert row.rotations == 0 and np.isnan(row.mean_exposure_s) and np.isnan(row.mean_latency_s)


@pytest.mark.parametrize("policy", MAIN_POLICIES)
def test_the_fast_path_gives_exactly_the_same_rotations(policy: str) -> None:
    fast, full = (prepare(job(policy), all_signals=flag) for flag in (False, True))
    fast.env.run()
    full.env.run()
    assert fast.keys.rotations == full.keys.rotations and fast.exposures == full.exposures
