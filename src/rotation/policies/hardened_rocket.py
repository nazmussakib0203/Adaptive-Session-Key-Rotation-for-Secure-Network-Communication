"""ROCKET-Hardened: ROCKET plus five optional safeguards (RQ3, second exploratory study).

The original policy is reused unchanged through inheritance. With every knob at its "disabled" value this
class behaves exactly like ROCKET, which the tests check. Protocol: docs/RQ3_ROCKET_PLAN.md.
REPORT: Hardening ROCKET did not meet the pre-declared criterion in either regime. The tuned variant rotated
less but left keys exposed longer, and its cooldown let keys outlive ROCKET's leakage budget.
"""

from __future__ import annotations

import numpy as np

from rotation.policies.rocket import ROCKETPolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample

ROCKET_KNOBS = ("max_age_s", "min_gap_s", "jitter", "max_traces", "surge_ratio")


class HardenedROCKETPolicy(ROCKETPolicy):
    """ROCKET with an age cap, a cooldown, a random budget, distrust of calm conditions and a surge alarm.

    max_age_s: rotate at this key age whatever the budget says (0 = off).
    min_gap_s: never rotate a younger key (0 = off). It may let leakage pass the budget, so the peak is kept.
    jitter: each key gets a budget drawn from threshold * (1 - jitter ... 1). Never above the original.
    max_traces: never believe that conditions are safer than this many traces per key (0 = off). This is
        the poisoning guard: the attacker stretches key lifetimes by steering towards calm conditions.
    surge_ratio: rotate when the recent record rate exceeds this multiple of the session's usual rate
        (0 = off). The leakage budget itself reacts to extra records only slowly.
    """

    name = "hardened_rocket"

    def __init__(self, calibration: Calibration, rng: np.random.Generator) -> None:
        """Read the knobs; `rng` draws only the budgets."""
        super().__init__(calibration)
        self.max_age, self.min_gap, self.jitter, self.max_traces, self.surge_ratio = (
            float(calibration.get(f"hardened_rocket.{knob}")) for knob in ROCKET_KNOBS)
        epoch = float(calibration.get("simulation.epoch_s"))
        self.recent_weight = epoch / float(calibration.get("hardened_rocket.recent_window_s"))
        self.usual_weight = epoch / float(calibration.get("hardened_rocket.usual_window_s"))
        self.base_threshold, self.rng = self.threshold, rng
        self.recent = self.usual = 0.0
        self.epochs = 0
        self.peak_leakage = 0.0
        self._draw_threshold()

    def _draw_threshold(self) -> None:
        """Pick this key's leakage budget."""
        self.threshold = self.base_threshold * (1.0 - self.jitter * float(self.rng.uniform(0.0, 1.0)))

    def traces_needed(self, afn: float) -> float:
        """Return ROCKET's trace count, limited to what the guard is willing to believe."""
        traces = super().traces_needed(afn)
        return min(traces, self.max_traces) if self.max_traces > 0 else traces

    def observe(self, telemetry: Sample, t: float) -> None:
        """Accumulate leakage as ROCKET does, and follow the recent and the usual record rate."""
        super().observe(telemetry, t)
        self.peak_leakage = max(self.peak_leakage, self.signal)
        self.epochs += 1
        # A plain average until enough epochs exist, then an exponential one.
        self.usual += (telemetry.records - self.usual) * max(1.0 / self.epochs, self.usual_weight)
        self.recent += (telemetry.records - self.recent) * max(1.0 / self.epochs, self.recent_weight)

    def surging(self) -> bool:
        """Say whether far more records than usual are being sent."""
        settled = self.epochs * self.recent_weight >= 2.0
        return self.surge_ratio > 0 and settled and self.recent > self.surge_ratio * self.usual

    def should_rotate(self, t: float) -> bool:
        """Rotate on a spent budget, a surge or old age, but never within the cooldown."""
        age = self.key_age(t)
        if age < self.min_gap:
            return False
        return super().should_rotate(t) or self.surging() or 0.0 < self.max_age <= age

    def on_rotation(self, t: float) -> None:
        """Start the new key with a fresh budget; an old surge must not follow it."""
        super().on_rotation(t)
        self.recent = self.usual
        self._draw_threshold()
