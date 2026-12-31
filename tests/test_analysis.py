# Covers the statistics: Pareto front, Spearman correlation and the RQ2 decision rule (docs/ANALYSIS_PLAN.md).
import numpy as np
import pandas as pd
import pytest
from scipy.stats import spearmanr

from rotation import analysis

pytestmark = pytest.mark.phase8


def fake_runs(hybrid_scale: dict[str, float], seeds: int = 6) -> pd.DataFrame:
    """Build runs whose cost and exposure are known exactly; the hybrid cost factor is chosen per policy."""
    cost = {"static": 1, "bbkr": 10, "tre": 20, "calis": 40, "rocket": 80}
    exposure = {"static": 36000, "bbkr": 1000, "tre": 1200, "calis": 900, "rocket": 800}
    rows = []
    for regime in ("classical", "hybrid"):
        for policy in analysis.POLICIES:
            for influence, lag in ((0.0, 0), (0.5, 0), (1.0, 0), (1.0, 900)):
                for seed in range(seeds):
                    factor = hybrid_scale[policy] if regime == "hybrid" else 1.0
                    rows.append({"regime": regime, "policy": policy, "influence": influence, "lag_s": lag,
                                 "seed": seed, "mean_exposure_s": exposure[policy] + seed,
                                 "client_cpu_s": cost[policy] * factor, "gateway_cpu_s": 0.0})
    return pd.DataFrame(rows)


def test_pareto_front_keeps_ties_and_drops_dominated_points() -> None:
    front = analysis.pareto_front(np.array([1.0, 2, 3, 3, 1]), np.array([5.0, 3, 1, 4, 5]))
    assert front.tolist() == [True, True, True, False, True]


def test_spearman_matches_scipy_and_handles_constant_input() -> None:
    rng = np.random.default_rng(0)
    for _ in range(50):
        a, b = rng.integers(0, 4, 6).astype(float), rng.normal(size=6)
        if np.ptp(a) > 0:
            assert analysis.spearman(a, b) == pytest.approx(spearmanr(a, b).statistic)
    assert np.isnan(analysis.spearman(np.ones(4), np.arange(4.0)))


def test_flipped_pairs() -> None:
    order = np.array([1.0, 2, 3, 4])
    assert analysis.flipped_pairs(order, order) == 0 and analysis.flipped_pairs(order, -order) == 1


def test_a_uniform_cost_increase_is_a_negative_result() -> None:
    _, summary = analysis.compare_regimes(fake_runs(dict.fromkeys(analysis.POLICIES, 2.3)), 50)
    row = summary.set_index("ordering").loc["efficiency"]
    assert row.spearman == 1 and row.verdict.startswith("negative")


def test_a_planted_reversal_is_found() -> None:
    planted = {"static": 1.0, "bbkr": 100.0, "tre": 20.0, "calis": 1.0, "rocket": 0.1}
    _, summary = analysis.compare_regimes(fake_runs(planted), 50)
    row = summary.set_index("ordering").loc["efficiency"]
    assert row.spearman == -1 and row.verdict == "rank reversal"


@pytest.mark.parametrize(("rho", "high", "word"), [(0.5, 0.9, "negative"), (0.4, 0.6, "inconclusive"),
                                                   (0.4, 0.49, "reversal")])
def test_decision_rule(rho: float, high: float, word: str) -> None:
    assert word in analysis.verdict(rho, high)


def test_a_policy_that_removes_no_exposure_ranks_last() -> None:
    value = analysis.efficiency(np.array([[1.0], [5.0], [5.0]]), np.array([[3600.0], [3600.0], [0.0]]))
    assert np.isinf(value[0, 0]) and value[1, 0] == 5


def test_missing_runs_are_reported_not_ignored() -> None:
    runs = fake_runs(dict.fromkeys(analysis.POLICIES, 1.0))
    with pytest.raises(ValueError, match="missing"):
        analysis.compare_regimes(runs.drop(index=runs[runs.policy == "tre"].index[-1]), 5)


def test_best_policy_and_its_lead() -> None:
    answer = analysis.best_policy(fake_runs(dict.fromkeys(analysis.POLICIES, 1.0)), 100)
    assert answer["best"] == "rocket" and answer["runner_up"] == "calis" and answer["clear"]
    assert answer["lead_min"] == pytest.approx(100 / 60)
