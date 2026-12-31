"""Cost of one rotation under classical X25519 and hybrid X25519MLKEM768, and gateway queueing.

Client and gateway costs are kept apart, because that asymmetry is how frequent rotation could become
expensive in the hybrid regime.
REPORT: Per-rotation CPU time is CPU share divided by transaction rate, taken from the published
measurements at 100 transactions per second, so it includes TLS work beyond the bare key exchange.
"""

from __future__ import annotations

from typing import Literal

import numpy as np

from rotation.sim_core import Calibration, RotationCost

Regime = Literal["classical", "hybrid"]
REGIMES: tuple[Regime, ...] = ("classical", "hybrid")


def rotation_cost(calibration: Calibration, regime: Regime) -> RotationCost:
    """Return the cost of one key exchange in `regime`.

    CPU seconds = (percent / 100) * cores / transactions per second. SOURCE: [5] Table 4.
    SIMPLIFICATION: one rotation is charged like one measured TLS transaction, which overstates both
    regimes by the same non-key-exchange work and so understates their ratio.
    """
    if regime not in REGIMES:
        raise ValueError(f"unknown regime {regime!r}")

    def value(name: str) -> float:
        return float(calibration.get(f"crypto.{name}"))

    scale = value("vm_cores") / 100.0 / value("test_rate_per_s")
    return RotationCost(
        client_cpu_s=value(f"{regime}_client_cpu_pct") * scale,
        gateway_cpu_s=value(f"{regime}_gateway_cpu_pct") * scale,
        bytes_up=int(value(f"{regime}_bytes_up")),
        bytes_down=int(value(f"{regime}_bytes_down")),
        client_delay_s=value(f"{regime}_client_delay_s"),
    )


class GatewayLoad:
    """Work already queued at the gateway because of the other sessions it serves.

    The other sessions run the same policy, so their combined rotation rate is (sessions - 1) times the
    rate observed in the simulated session. SIMPLIFICATION: their rotations arrive independently
    (Poisson); a fleet-wide alarm that makes every session rotate at once is not modelled.
    """

    def __init__(self, calibration: Calibration, cost: RotationCost, rng: np.random.Generator) -> None:
        """Read the number of sessions and keep the gateway's own random stream."""
        self.others = int(calibration.get("load.sessions")) - 1
        self.arrivals = int(calibration.get("load.history_arrivals"))
        self.overload_s = float(calibration.get("load.overload_s"))
        self.cores = int(calibration.get("gateway.cores"))
        self.service = cost.gateway_cpu_s
        self.rng = rng

    def utilisation(self, rate_per_session: float) -> float:
        """Return the share of gateway CPU used by the other sessions' rotations."""
        return self.others * rate_per_session * self.service / self.cores

    def waiting_time(self, rate_per_session: float) -> float:
        """Draw the time a new request waits in a first-come, first-served queue.

        Uses Lindley's recursion W(n+1) = max(0, W(n) + service - gap). SIMPLIFICATION: several cores act
        as one faster core. A load above 1 has no steady state; the queue then grows for `overload_s`.
        """
        arrival_rate = self.others * rate_per_session
        if arrival_rate <= 0.0:
            return 0.0
        count = self.arrivals
        if self.utilisation(rate_per_session) >= 1.0:
            count = max(count, int(arrival_rate * self.overload_s))
        steps = self.service / self.cores - self.rng.exponential(1.0 / arrival_rate, count)
        path = np.cumsum(steps)
        return float(path[-1] - min(0.0, path.min()))
