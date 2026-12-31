# Covers facts that must hold for every policy, regime, attacker and seed.
import itertools
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rotation.runner import Job, prepare, run_job

pytestmark = pytest.mark.phase9
# Few sessions: with 10,000, a provoked rotation every 5 s overloads the gateway, and each overloaded queue
# takes millions of draws. Overload itself is tested in test_crypto_cost.py.
SHORT = {"simulation.horizon_s": 43200.0, "compromise.mean_interval_s": 7200.0, "link.loss": 0.05,
         "load.sessions": 100}
POLICIES = ("static", "bbkr", "tre", "calis", "rocket", "hardened", "matched_rate", "random",
            "hardened_rocket")


@settings(max_examples=40, deadline=None)
@given(st.sampled_from(POLICIES), st.sampled_from(("classical", "hybrid")), st.floats(0, 1),
       st.floats(0, 3600), st.integers(0, 2**31), st.sampled_from(("suppress", "induce")))
def test_every_run_respects_the_invariants(policy, regime, influence, lag, seed, goal):
    session = prepare(Job(policy, regime, influence, lag, seed, goal=goal, period_s=1800.0, overrides=SHORT))
    ages = []
    session.trace_hook = lambda now, sample, s: ages.append(s.keys.age())
    session.env.run()
    rotations = session.keys.rotations
    assert min(ages) >= 0.0
    assert all(a.end <= b.start and a.start < b.start for a, b in itertools.pairwise(rotations))
    assert all(r.latency >= 0.03 - 0.003 - 1e-9 for r in rotations), "never faster than 1.5 round trips"
    windows = session.exposures
    assert all(e.duration >= 0 and 0 <= e.visible_for <= e.duration + 1e-9 for e in windows)
    assert all(0.07 - 1e-9 <= e.throughput <= 1.0 + 1e-9 for e in windows)
    assert all(a.start + a.duration <= b.start + 5.0 for a, b in itertools.pairwise(windows))


@pytest.mark.parametrize("policy", POLICIES)
def test_cost_totals_equal_attempts_times_unit_cost(policy):
    job = Job(policy, "hybrid", 0.5, 0.0, 7, period_s=1800.0, overrides=SHORT)
    cost, row = prepare(job).keys.cost, run_job(job)
    attempts = row["rotations"] + row["failed_rotations"]
    assert row["bytes"] == attempts * (cost.bytes_up + cost.bytes_down)
    assert math.isclose(row["gateway_cpu_s"], attempts * cost.gateway_cpu_s)
    assert 0 <= row["false_rotations"] <= row["rotations"]
    assert 0.0 <= row["exposed_share"] <= 1.0
