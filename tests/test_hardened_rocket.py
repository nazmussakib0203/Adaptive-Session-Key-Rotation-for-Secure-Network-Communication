# Covers hardened ROCKET (docs/RQ3_ROCKET_PLAN.md): knobs off equals ROCKET, and each knob keeps its promise.
import pandas as pd
import pytest
import run_rq3
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from rotation.analysis import rq3_answer, rq3_summary
from rotation.policies.hardened_rocket import ROCKET_KNOBS, HardenedROCKETPolicy
from rotation.policies.rocket import ROCKETPolicy
from rotation.runner import Job, load_grid, run_job
from rotation.sim_core import Calibration, spawn_streams
from rotation.telemetry import Sample, make_trace

pytestmark = pytest.mark.phase8b
CAL = Calibration.load()
STUDY = run_rq3.STUDIES["rocket"]
GRID = yaml.safe_load(STUDY.grid.read_text())
CALM = 20.0  # the slow end of the characterised range: 4,480 traces per key


def make(**knobs):
    changes = {f"hardened_rocket.{name}": value for name, value in knobs.items()}
    return HardenedROCKETPolicy(CAL.override(changes), spawn_streams(1, ("policy",))["policy"])


def feed(policy, epochs, records=5.0, afn=33.0):
    for _ in range(epochs):
        policy.observe(Sample(afn=afn, records=records), 0.0)


@settings(max_examples=50, deadline=None)
@given(st.lists(st.tuples(st.floats(0, 60), st.floats(0, 2000)), min_size=1, max_size=60))
def test_all_knobs_off_is_rocket(epochs):
    hardened, original = make(), ROCKETPolicy(CAL)
    for i, (afn, records) in enumerate(epochs):
        for policy in (hardened, original):
            policy.observe(Sample(afn=afn, records=records), 5.0 * i)
        assert hardened.signal == original.signal
        assert hardened.should_rotate(5.0 * i) == original.should_rotate(5.0 * i)


def test_all_knobs_off_gives_identical_runs():
    short = {"simulation.horizon_s": 172800}
    rows = [run_job(Job(p, "hybrid", 1.0, 0.0, 101, overrides=short)) for p in ("rocket", "hardened_rocket")]
    assert 0.95 <= rows[1].pop("peak_leakage") < 1.0
    pd.testing.assert_series_equal(pd.Series(rows[0]).drop("policy"), pd.Series(rows[1]).drop("policy"))


def test_age_cap_and_cooldown():
    capped, cooling = make(max_age_s=600), make(min_gap_s=300)
    feed(capped, 1)
    assert not capped.should_rotate(595.0) and capped.should_rotate(600.0)
    feed(cooling, 1, records=10_000)
    assert not cooling.should_rotate(299.0) and cooling.should_rotate(300.0)
    assert cooling.peak_leakage > 1.0, "a cooldown that breaks the budget must be visible"


def test_random_budget_is_never_above_the_original():
    policy, seen = make(jitter=0.2), []
    for i in range(200):
        policy.on_rotation(float(i))
        seen.append(policy.threshold)
    assert min(seen) >= 0.95 * 0.8 and max(seen) <= 0.95 and len(set(seen)) > 100


def test_guard_limits_trust_in_calm_conditions_only():
    policy = make(max_traces=2360)
    assert policy.traces_needed(CALM) == 2360
    assert policy.traces_needed(45.0) == ROCKETPolicy(CAL).traces_needed(45.0) == 1430


@pytest.mark.parametrize("factor,expected", [(1.0, False), (1.2, False), (2.0, True)])
def test_surge_alarm_needs_a_clear_rise(factor, expected):
    policy = make(surge_ratio=1.35)
    feed(policy, 720)
    policy.on_rotation(0.0)
    feed(policy, 60, records=5.0 * factor)
    assert policy.surging() is expected
    policy.on_rotation(0.0)
    assert not policy.surging(), "a surge must not follow the new key"


def test_bursts_change_only_the_record_rate_and_keep_its_mean():
    def trace(sd):
        streams = spawn_streams(3, ("traffic", "compromise"))
        return make_trace(CAL.override({"telemetry.record_burst_sd": sd}), streams["traffic"],
                          streams["compromise"])

    steady, bursty = trace(0.0), trace(0.5)
    assert (steady.afn == bursty.afn).all() and (steady.compromise_times == bursty.compromise_times).all()
    assert bursty.records.mean() == pytest.approx(5.0, rel=0.05)
    assert bursty.records.std() > 1.3 * steady.records.std()


def test_study_uses_five_knobs_and_seeds_nobody_used():
    assert set(GRID["knobs"]) == set(GRID["disabled"]) == set(ROCKET_KNOBS) and len(ROCKET_KNOBS) == 5
    first = yaml.safe_load(run_rq3.STUDIES["bbkr"].grid.read_text())
    seeds = {job.seed for job in run_rq3.cell_jobs(GRID, "test", "rocket", "", {})}
    used = {job.seed for job in run_rq3.cell_jobs(first, "test", "bbkr", "", {})}
    used |= {job.seed for name in ("classical", "hybrid")
             for job in load_grid(run_rq3.ROOT / "configs" / f"grid_{name}.yaml")}
    assert len(seeds) == 30 and not seeds & used


def test_every_hardened_job_sets_the_knobs_of_the_right_policy():
    chosen = {"knobs": {name: values[-1] for name, values in GRID["knobs"].items()},
              "best_response": {"rocket": {}, "hardened_rocket": {}}}
    jobs = run_rq3.test_jobs(GRID, chosen, "hardened_rocket")
    assert {job.policy for job in jobs} == {"rocket", "hardened_rocket"}
    for job in jobs:
        knobs = {name for name in job.overrides if name.startswith("hardened")}
        assert knobs == ({f"hardened_rocket.{k}" for k in ROCKET_KNOBS} if job.policy != "rocket" else set())


def test_summary_compares_each_setting_with_its_own_reference():
    exposure = {("rocket", "original_attacker"): 20, ("hardened_rocket", "original_attacker"): 25,
                ("matched_rate", "original_attacker"): 30, ("hardened_rocket", "alternative"): 16,
                ("matched_rate", "alternative"): 18, ("rocket", "bursty_traffic"): 21,
                ("hardened_rocket", "bursty_traffic"): 26, ("hardened_rocket", "alternative_bursty"): 14}
    table = pd.DataFrame([
        {"policy": policy, "label": label, "regime": regime, "influence": influence, "seed": seed,
         "mean_exposure_s": 60.0 * minutes, "client_cpu_s": 1.0, "gateway_cpu_s": 1.0,
         "false_rotations_per_day": 1.0, "rotations_per_day": 2.0}
        for (policy, label), minutes in exposure.items() for regime in ("classical", "hybrid")
        for influence in (0.0, 1.0) for seed in (1, 2, 3)])
    summary = rq3_summary(table, 50, "rocket", "hardened_rocket")
    gains = summary[summary.regime == "hybrid"].set_index("test").gain_min.to_dict()
    assert gains == pytest.approx({
        "original_attacker": -5, "bursty_traffic": -5, "no_attacker_influence": -5, "equal_rate_timer": 5,
        "alternative": 4, "alternative_timer": 2, "alternative_bursty": 7})
    assert rq3_answer(summary) == {"classical": False, "hybrid": False, "success": False}
