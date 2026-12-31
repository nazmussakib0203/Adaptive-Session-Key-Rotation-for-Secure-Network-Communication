"""CALIS: rotation interval set by the sensitivity of the flow [2].

CALIS is a schedule, not an anomaly detector. It never decides that a key was stolen. A compromise affects
it only because exfiltration raises payload entropy and size, which shortens the *next* interval.
"""

from __future__ import annotations

from rotation.policies.base import BasePolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample


def sensitivity(entropy: float, payload: float, entropy_max: float, payload_max: float,
                weight_entropy: float, weight_payload: float) -> float:
    """Return wH*min(H/Hmax, 1) + wP*min(P/Pmax, 1). SOURCE: [2] Eq. 3."""
    return weight_entropy * min(entropy / entropy_max, 1.0) + weight_payload * min(payload / payload_max, 1.0)


def interval_minutes(frequency_rph: float, minimum_rph: float) -> float:
    """Return tau = 60 / max(k_freq, k_min) in minutes, with k in rotations per hour. SOURCE: [2] Eq. 6."""
    return 60.0 / max(frequency_rph, minimum_rph)


class CALISPolicy(BasePolicy):
    """Fix the interval when a key is created, then rotate when the key reaches that age.

    SIMPLIFICATION: k_freq = 6 * max(sensitivity, 0.1) replaces the XGBoost regressor. The regressor was
    trained on exactly this rule, so nothing is lost.
    ASSUMPTION: the interval is set once per key, as in the authors' notebook, from the latest epoch.
    """

    name = "calis"

    def __init__(self, calibration: Calibration) -> None:
        """Read weights, normalisation constants and the frequency rule."""
        super().__init__()

        def value(name: str) -> float:
            return float(calibration.get(f"calis.{name}"))

        self.maxima = (value("entropy_max"), value("payload_max"))
        self.weights = (value("weight_entropy"), value("weight_payload"))
        self.floor, self.scale = value("sensitivity_floor"), value("frequency_scale_rph")
        self.minimum = value("k_min_rph")
        self.latest: Sample | None = None
        self.threshold = 0.0  # interval of the current key in seconds; 0 means not set yet

    def _set_interval(self) -> None:
        """Choose the interval of the current key from the latest telemetry."""
        if self.latest is not None:
            level = sensitivity(self.latest.entropy, self.latest.payload, *self.maxima, *self.weights)
            self.threshold = 60.0 * interval_minutes(self.scale * max(level, self.floor), self.minimum)

    def observe(self, telemetry: Sample, t: float) -> None:
        """Remember the telemetry; the first epoch also sets the first interval."""
        self.latest = telemetry
        if self.threshold == 0.0:
            self._set_interval()

    def should_rotate(self, t: float) -> bool:
        """Rotate when key age reaches tau."""
        self.signal = self.key_age(t)
        return self.signal >= self.threshold

    def on_rotation(self, t: float) -> None:
        """Start the new key with an interval for the current context."""
        super().on_rotation(t)
        self._set_interval()
