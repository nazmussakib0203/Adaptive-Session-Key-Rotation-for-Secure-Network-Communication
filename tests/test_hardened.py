# Covers hardened BBKR (docs/RQ3_PLAN.md): with the knobs off it equals BBKR, and each knob keeps its promise.
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rotation.adversary import Adversary, Situation
from rotation.analysis import rq3_verdict
from rotation.policies.bbkr import BBKRPolicy
from rotation.policies.hardened import KNOBS, HardenedBBKRPolicy
from rotation.runner import Job, run_job
from rotation.sim_core import Calibration, spawn_streams
from rotation.telemetry import Sample

pytestmark = pytest.mark.phase8b
CAL = Calibration.load()
BAD, GOOD = Sample((5.0, 5.0, 5.0)), Sample((-2.0, -2.0, -2.0))


def make(hybrid=False, **knobs):
    changes = {f"hardened.{name}": value for name, value in knobs.items()}
    return HardenedBBKRPolicy(CAL.override(changes), spawn_streams(1, ("policy",))["policy"], hybrid)


@settings(max_examples=50, deadline=None)
@given(st.lists(st.floats(-6, 6), min_size=1, max_size=60))
def test_all_knobs_off_is_bbkr(levels):
    hardened, original = make(hybrid=True), BBKRPolicy(CAL)
    for i, level in enumerate(levels):
        for policy in (hardened, original):
            policy.observe(Sample((level, level, level)), 5.0 * i)
        assert hardened.signal == original.signal
        assert hardened.should_rotate(5.0 * i) == original.should_rotate(5.0 * i)


def test_all_knobs_off_gives_identical_runs():
    short = {"simulation.horizon_s": 86400}
    rows = [run_job(Job(p, "hybrid", 1.0, 0.0, 101, overrides=short)) for p in ("bbkr", "hardened")]
    pd.testing.assert_series_equal(pd.Series(rows[0]).drop("policy"), pd.Series(rows[1]).drop("policy"))


def test_age_cap_rotates_a_trusted_key():
    policy = make(max_age_s=600)
    policy.observe(GOOD, 5.0)
    assert not policy.should_rotate(595.0)
    assert policy.should_rotate(600.0)


def test_cooldown_blocks_even_strong_evidence():
    policy = make(min_gap_s=300)
    for _ in range(10):
        policy.observe(BAD, 5.0)
    assert not policy.should_rotate(299.0)
    assert policy.should_rotate(300.0)


def test_jitter_stays_in_range_and_changes_per_key():
    policy = make(jitter=0.2)
    seen = []
    for i in range(200):
        policy.on_rotation(float(i))
        seen.append(policy.threshold)
    assert min(seen) >= 0.35 * 0.8 and max(seen) <= 0.35 * 1.2
    assert len(set(seen)) > 100


def test_recovery_is_limited_until_the_key_changes():
    policy = make(recovery_limit=0.05)
    for _ in range(10):
        policy.observe(BAD, 5.0)
    low = policy.signal
    policy.observe(GOOD, 5.0)
    assert policy.signal == pytest.approx(low + 0.05)
    policy.on_rotation(10.0)
    assert policy.signal == 1.0


def test_extra_evidence_applies_only_to_hybrid():
    needed = {}
    for hybrid in (False, True):
        policy, count = make(hybrid=hybrid, evidence_epochs=3), 0
        while not policy.should_rotate(0.0):
            policy.observe(BAD, 0.0)
            count += 1
        needed[hybrid] = count
    assert needed[True] == needed[False] + 2


def test_at_most_five_knobs():
    assert len(KNOBS) <= 5


def test_blend_respects_the_stealth_bound_and_is_held_back():
    adversary = Adversary(CAL, "bbkr", 1.0, 0.0)
    assert "blend" not in adversary.menu
    moves = [adversary.attempt("blend", Situation(5.0 * i, True, 0.0, 1.0, 1.0, i)) for i in range(4000)]
    mean = sum(m.throughput for m in moves) / len(moves)
    assert mean == pytest.approx((1 - 0.93 / 2) ** 2, abs=0.01)
    assert all(0.0 <= m.hide <= 1.0 for m in moves)


def test_menu_override_replaces_the_attack_list():
    assert Adversary(CAL.override({"adversary.menu": ["blend"]}), "bbkr", 1.0, 0.0).menu == ["blend"]


@pytest.mark.parametrize("gain_low,extra_cost,extra_false,expected", [
    (0.1, 0.0, 0.0, True), (-0.1, 0.0, 0.0, False), (0.1, 0.2, 0.0, False), (0.1, 0.0, 0.2, False)])
def test_success_needs_every_declared_condition(gain_low, extra_cost, extra_false, expected):
    assert rq3_verdict(gain_low, extra_cost, extra_false, control_low=0.1) is expected


def test_success_also_needs_to_beat_the_timer():
    assert rq3_verdict(0.1, 0.0, 0.0, control_low=-0.1) is False


def test_search_uses_tune_seeds_and_test_uses_unseen_seeds():
    import run_rq3
    import yaml

    from rotation.runner import ROOT, load_grid, read_seeds

    grid = yaml.safe_load((ROOT / "configs" / "grid_rq3.yaml").read_text())
    knobs = run_rq3.sample_knobs(grid)
    assert len(knobs) == grid["tune"]["budget"] and set(knobs[0]) == set(KNOBS) == set(grid["disabled"])
    used = {stage: {job.seed for job in run_rq3.cell_jobs(grid, stage, "bbkr", "", {})}
            for stage in ("tune", "test")}
    main = {job.seed for job in load_grid(ROOT / "configs" / "grid_classical.yaml")}
    assert used["tune"] <= set(read_seeds("tune")) and used["test"] <= set(read_seeds("test"))
    assert not used["test"] & main and not used["test"] & used["tune"]


def test_choice_prefers_low_exposure_but_respects_cost_limits():
    import run_rq3

    rows = [("original", 100, 2.0, 0.5), ("config_0", 50, 9.0, 0.5), ("config_1", 80, 2.0, 0.4),
            ("config_2", 90, 1.0, 0.1)]
    columns = ["label", "mean_exposure_s", "rotations_per_day", "false_rotations_per_day", "regime"]
    table = pd.DataFrame([(*row, r) for row in rows for r in ("classical", "hybrid")], columns=columns)
    assert run_rq3.choose(table, [{"a": 0}, {"a": 1}, {"a": 2}])[0] == 1
