# Covers the attacker's rules: bounded actions, a stealth cost, and decisions from history alone.
import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rotation.adversary import Adversary, Situation
from rotation.policies.bbkr import BBKRPolicy
from rotation.policies.calis import CALISPolicy
from rotation.policies.rocket import ROCKETPolicy
from rotation.policies.tre import TREPolicy
from rotation.sim_core import Calibration, RotationCost, Session, build_session, spawn_streams
from rotation.telemetry import TelemetryModel, make_trace

pytestmark = pytest.mark.phase6
CAL = Calibration.load()
SHORT = CAL.override({"simulation.horizon_s": 259200})
POLICIES = {"bbkr": BBKRPolicy, "tre": TREPolicy, "calis": CALISPolicy, "rocket": ROCKETPolicy}


def situation(adversary: Adversary, stealth: float, index: int = 1, held: float = 0.0) -> Situation:
    return Situation(held, True, 0.0, stealth, adversary.influence, index)


def play(policy: str, seed: int, **options) -> Session:
    streams = spawn_streams(seed, ("traffic", "compromise", "link"))
    model = TelemetryModel(SHORT, make_trace(SHORT, streams["traffic"], streams["compromise"]))
    adversary = Adversary(SHORT, policy, **options)
    session = build_session(SHORT, POLICIES[policy](SHORT), model, RotationCost(0, 0, 0, 0),
                            streams["link"], adversary)
    session.env.run()
    return session


@given(st.floats(0, 1), st.floats(0, 1))
def test_throughput_stays_between_the_published_bound_and_one(influence: float, stealth: float) -> None:
    adversary = Adversary(CAL, "tre", influence, 0)
    assert 0.07 - 1e-9 <= adversary.cost(stealth) <= 1


def test_full_evasion_costs_the_published_amount() -> None:
    assert Adversary(CAL, "tre", 1.0, 0).cost(1.0) == pytest.approx(0.07)


@pytest.mark.parametrize("stealth", [0.25, 0.5, 1.0])
def test_pulses_deliver_the_throughput_they_are_charged_for(stealth: float) -> None:
    adversary = Adversary(CAL, "bbkr", 0.8, 0)
    shares = [adversary.pulse(situation(adversary, stealth, i)).throughput for i in range(20000)]
    assert np.mean(shares) == pytest.approx(adversary.cost(stealth), abs=0.001)


def test_a_zero_stealth_budget_means_no_shaping_and_says_why() -> None:
    adversary = Adversary(CAL, "tre", 1.0, 0, min_throughput=1.0)
    move = adversary.act(100, True, 0.0)
    assert not move.allowed and move.hide == 0 and "100%" in move.reason and move.throughput == 1


def test_lag_and_zero_influence_disable_shaping() -> None:
    late = Adversary(CAL, "tre", 1.0, 600)
    late.on_rotation(1000, False, False)
    assert late.act(1599, True, 900.0).hide == 0 and late.act(1600, True, 900.0).hide > 0
    assert Adversary(CAL, "tre", 0.0, 0).act(5000, True, 0.0).hide == 0


def test_evictions_raise_stealth_then_switch_action_and_long_holds_relax_it() -> None:
    adversary = Adversary(CAL, "bbkr", 1.0, 0)
    levels = []
    for step in range(3):
        adversary.act(100 * step, True, 100.0 * step)
        adversary.on_rotation(100 * step + 50, True, True)
        levels.append((adversary.stealth, adversary.choice))
    assert levels == [(0.75, 0), (1.0, 0), (1.0, 1)]
    adversary.act(1000, True, 1000.0)
    adversary.on_rotation(1000 + 21600, True, True)
    assert adversary.stealth == 0.75


@pytest.mark.parametrize("bad", [{"influence": 1.5, "lag_s": 0}, {"influence": 0.5, "lag_s": -1}])
def test_invalid_parameters_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        Adversary(CAL, "tre", **bad)


@pytest.mark.parametrize("policy", POLICIES)
def test_more_influence_does_not_shorten_mean_exposure(policy: str) -> None:
    means = []
    for influence in (0.0, 0.5, 1.0):
        sessions = [play(policy, seed, influence=influence, lag_s=0) for seed in range(4)]
        means.append(np.mean([e.duration for s in sessions for e in s.exposures]))
    assert means[2] > means[0]
    assert means[1] >= 0.9 * means[0]  # 10 % allows for sampling noise in 4 short runs


@pytest.mark.parametrize("policy", POLICIES)
def test_induced_rotations_raise_the_rotation_count(policy: str) -> None:
    calm = play(policy, 1, influence=0.0, lag_s=0)
    attacked = play(policy, 1, influence=1.0, lag_s=300, goal="induce")
    assert len(attacked.keys.rotations) > len(calm.keys.rotations)


def test_poisoning_raises_the_tre_threshold() -> None:
    adversary = Adversary(SHORT, "tre", 1.0, 0)
    adversary.menu = ["poison_threshold"]
    streams = spawn_streams(1, ("traffic", "compromise", "link"))
    model = TelemetryModel(SHORT, make_trace(SHORT, streams["traffic"], streams["compromise"]))
    policy = TREPolicy(SHORT)
    build_session(SHORT, policy, model, RotationCost(0, 0, 0, 0), streams["link"], adversary).env.run()
    assert policy.threshold > 0.65
