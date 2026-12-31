# Covers the cost model: split client and gateway costs, hybrid never cheaper, M/D/1 queue theory.
import numpy as np
import pytest
import simpy

from rotation.crypto_cost import GatewayLoad, rotation_cost
from rotation.sim_core import Calibration, KeyManager, Link

pytestmark = pytest.mark.phase5
CAL = Calibration.load()
CLASSICAL, HYBRID = rotation_cost(CAL, "classical"), rotation_cost(CAL, "hybrid")


def test_costs_reproduce_the_published_ratios() -> None:
    assert HYBRID.client_cpu_s / CLASSICAL.client_cpu_s == pytest.approx(8.71 / 3.72)
    assert HYBRID.gateway_cpu_s / CLASSICAL.gateway_cpu_s == pytest.approx(15.46 / 14.61)
    assert HYBRID.client_delay_s / CLASSICAL.client_delay_s == pytest.approx(6.47, abs=0.01)
    assert CLASSICAL.client_cpu_s == pytest.approx(0.000372)


def test_hybrid_costs_at_least_as_much_in_every_component() -> None:
    for name in ("client_cpu_s", "gateway_cpu_s", "client_delay_s", "bytes_up", "bytes_down"):
        assert getattr(HYBRID, name) > getattr(CLASSICAL, name)


def test_unknown_regime_is_rejected() -> None:
    with pytest.raises(ValueError):
        rotation_cost(CAL, "quantum")  # type: ignore[arg-type]


@pytest.mark.parametrize("load", [0.3, 0.8])
def test_waiting_time_matches_queueing_theory(load: float) -> None:
    # Pollaczek-Khinchine for constant service S: mean wait = rho * S / (2 * (1 - rho)).
    queue = GatewayLoad(CAL, CLASSICAL, np.random.default_rng(0))
    rate = load / CLASSICAL.gateway_cpu_s / queue.others
    assert queue.utilisation(rate) == pytest.approx(load)
    waits = [queue.waiting_time(rate) for _ in range(8000)]
    assert np.mean(waits) == pytest.approx(load * CLASSICAL.gateway_cpu_s / (2 * (1 - load)), rel=0.08)


def test_overload_makes_requests_wait_minutes_and_no_load_makes_them_wait_nothing() -> None:
    queue = GatewayLoad(CAL, CLASSICAL, np.random.default_rng(0))
    # At 110 % load the backlog after an hour is about 0.1 * 3600 s.
    assert queue.waiting_time(1.1 / CLASSICAL.gateway_cpu_s / queue.others) == pytest.approx(360, rel=0.1)
    assert queue.waiting_time(0.0) == 0.0


def test_hybrid_rotation_is_slower_by_the_published_client_and_gateway_difference() -> None:
    latency = {}
    for name, cost in (("classical", CLASSICAL), ("hybrid", HYBRID)):
        env = simpy.Environment()
        quiet = CAL.override({"link.loss": 0.0, "link.jitter_s": 0.0})
        link = Link(quiet, np.random.default_rng(0))
        keys = KeyManager(env, link, simpy.Resource(env, 1), cost)
        env.process(keys.rotate("test"))
        env.run()
        latency[name] = keys.rotations[0].latency
    expected = (1.903 - 0.294) / 1000 + (15.46 - 14.61) / 100 / 100
    assert latency["hybrid"] - latency["classical"] == pytest.approx(expected, rel=1e-6)
