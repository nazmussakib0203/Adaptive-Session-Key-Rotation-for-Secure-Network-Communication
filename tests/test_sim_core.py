# Covers the core: a 1.5 round-trip rotation, retransmission, queueing and the basic invariants.
import numpy as np
import pytest
import simpy

from rotation.policies.static import StaticPolicy
from rotation.sim_core import Calibration, KeyManager, Link, RotationCost, spawn_streams

pytestmark = pytest.mark.phase1
CAL = Calibration.load()
COST = RotationCost(client_cpu_s=0.002, gateway_cpu_s=0.003, bytes_up=32, bytes_down=32)


def manager(loss: float = 0.0, jitter: float = 0.0, seed: int = 1) -> KeyManager:
    env = simpy.Environment()
    calibration = CAL.override({"link.loss": loss, "link.jitter_s": jitter})
    link = Link(calibration, np.random.default_rng(seed))
    return KeyManager(env, link, simpy.Resource(env, 1), COST)


def test_rotation_takes_one_and_a_half_round_trips_plus_cpu() -> None:
    keys = manager()
    keys.env.process(keys.rotate("test"))
    keys.env.run()
    assert keys.rotations[0].latency == pytest.approx(3 * 0.010 + 0.002 + 0.003)
    assert keys.created_at == keys.env.now and keys.age() == 0


def test_loss_adds_doubling_timeouts_and_total_loss_keeps_the_old_key() -> None:
    # Timeouts of 1, 2, 4... seconds sum to 2^n - 1 after n losses.
    lossy = manager(loss=0.5, seed=3).link
    lossy.max_retries = 1000
    waits = {round(lossy.message_delay() - 0.010) for _ in range(500)}
    assert len(waits) > 3 and all((wait + 1).bit_count() == 1 for wait in waits)
    dead = manager(loss=1.0)
    dead.env.process(dead.rotate("test"))
    dead.env.run()
    assert dead.rotations == [] and dead.failures == 1 and dead.created_at == 0 and not dead.busy


def test_large_messages_are_lost_more_often() -> None:
    link = manager(loss=0.2).link
    link.max_retries = 1000
    small = np.mean([link.message_delay(100) for _ in range(3000)])
    large = np.mean([link.message_delay(10 * 1460) for _ in range(3000)])
    assert large > small


def test_only_one_rotation_runs_at_a_time() -> None:
    keys = manager()
    keys.env.process(keys.rotate("first"))
    keys.env.process(keys.rotate("second"))
    keys.env.run()
    assert [r.reason for r in keys.rotations] == ["first"]


def test_a_busy_gateway_delays_the_rotation() -> None:
    keys = manager()

    def hog():
        with keys.gateway.request() as slot:
            yield slot
            yield keys.env.timeout(1.0)

    keys.env.process(hog())
    keys.env.process(keys.rotate("queued"))
    keys.env.run()
    assert keys.rotations[0].latency == pytest.approx(1.0 + 0.003 + 0.020)


def test_static_policy_rotates_exactly_at_its_period() -> None:
    policy = StaticPolicy(CAL)
    assert not policy.should_rotate(86399.9)
    assert policy.should_rotate(86400)
    policy.on_rotation(86400)
    assert not policy.should_rotate(86401)


def test_streams_are_reproducible_and_independent() -> None:
    first, second = (spawn_streams(7, ("a", "b")) for _ in range(2))
    first["a"].random(1000)
    assert first["b"].random() == second["b"].random()


def test_every_parameter_has_a_unit_and_a_source() -> None:
    for name in CAL.names():
        entry = CAL.entry(name)
        assert {"value", "unit", "source"} <= set(entry) and str(entry["source"]).strip(), name


def test_override_leaves_the_original_untouched_and_rejects_unknown_names() -> None:
    assert CAL.override({"link.loss": 0.9}).get("link.loss") == 0.9
    assert CAL.get("link.loss") == 0.001
    with pytest.raises(KeyError):
        CAL.override({"link.unknown": 1})
