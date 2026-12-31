# Checks CALIS and ROCKET against their papers: [2] Eqs. 3 and 6; [3] Eq. 1, Algorithm 1 and the fallback.
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rotation.policies.calis import CALISPolicy, interval_minutes, sensitivity
from rotation.policies.rocket import ROCKETPolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample

pytestmark = pytest.mark.phase4
CAL = Calibration.load()
positive = st.floats(0, 1e6)


@given(positive, positive)
def test_sensitivity_is_between_zero_and_one(entropy: float, payload: float) -> None:
    assert 0 <= sensitivity(entropy, payload, 5.59, 765, 0.6, 0.4) <= 1 + 1e-12


@given(positive, positive)
def test_interval_respects_the_600_minute_limit_and_shrinks_with_frequency(k: float, more: float) -> None:
    assert interval_minutes(k + more, 0.1) <= interval_minutes(k, 0.1) <= 600


def test_calis_worked_examples() -> None:
    assert sensitivity(5.59 / 2, 765, 5.59, 765, 0.6, 0.4) == pytest.approx(0.7)
    assert interval_minutes(6, 0.1) == 10  # the paper's own example
    policy = CALISPolicy(CAL)
    policy.observe(Sample(entropy=0, payload=0), 5)
    assert policy.threshold == pytest.approx(6000)  # floor of 0.1 gives 100 min


def test_calis_interval_is_fixed_until_the_next_key() -> None:
    policy = CALISPolicy(CAL)
    policy.observe(Sample(entropy=5.59, payload=765), 5)
    policy.observe(Sample(entropy=0, payload=0), 10)
    assert not policy.should_rotate(599) and policy.should_rotate(600)
    policy.on_rotation(600)
    assert policy.threshold == pytest.approx(6000) and not policy.should_rotate(1200)


def test_rocket_counts_one_over_nt_per_record() -> None:
    policy = ROCKETPolicy(CAL)
    for _ in range(1652):
        policy.observe(Sample(afn=40, records=1), 0)
    assert policy.signal == pytest.approx(1652 / 1740) and not policy.should_rotate(0)
    policy.observe(Sample(afn=40, records=1), 0)
    assert policy.should_rotate(0)
    policy.on_rotation(1)
    assert policy.signal == 0


@given(st.lists(st.tuples(st.floats(0, 100), st.floats(0, 50)), max_size=30))
def test_rocket_accumulator_never_decreases(epochs: list[tuple[float, float]]) -> None:
    policy, previous = ROCKETPolicy(CAL), 0.0
    for afn, records in epochs:
        policy.observe(Sample(afn=afn, records=records), 0)
        assert policy.signal >= previous
        previous = policy.signal


@pytest.mark.parametrize("afn", [0.0, 17.4, 47.6, 1e9, float("nan")])
def test_rocket_uses_the_smallest_count_outside_its_range(afn: float) -> None:
    assert ROCKETPolicy(CAL).traces_needed(afn) == 1430


def test_rocket_table_falls_as_afn_rises() -> None:
    values = [ROCKETPolicy(CAL).traces_needed(a) for a in range(20, 46, 5)]
    assert values == sorted(values, reverse=True) and values[0] == 4480
