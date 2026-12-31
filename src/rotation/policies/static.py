"""Static 24-hour policy: the control condition."""

from __future__ import annotations

from rotation.policies.base import BasePolicy
from rotation.sim_core import Calibration


class StaticPolicy(BasePolicy):
    """Rotate when the key reaches a fixed age, whatever the telemetry says."""

    name = "static"

    def __init__(self, calibration: Calibration) -> None:
        """Read the period from the calibration."""
        super().__init__()
        self.threshold = float(calibration.get("static.period_s"))

    def should_rotate(self, t: float) -> bool:
        """Rotate when key age >= period."""
        self.signal = self.key_age(t)
        return self.signal >= self.threshold
