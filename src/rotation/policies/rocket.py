"""ROCKET: rotation when accumulated side-channel leakage nears the whole key [3].

ROCKET is a budget, not an anomaly detector. It counts encryptions, weighted by how much each one leaks
under the current operating conditions.
"""

from __future__ import annotations

import math

from rotation.policies.base import BasePolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample


class ROCKETPolicy(BasePolicy):
    """Add 1/NT[AFN bin] per encryption and refresh at P_LK >= 0.95. SOURCE: [3] Eq. 1 and Algorithm 1.

    ASSUMPTION: one network record counts as one encryption. The original counts AES operations on an
    FPGA; the proposal transfers the accumulation logic to sessions. This sets ROCKET's rotation rate.
    ASSUMPTION: compromise reaches ROCKET only through a higher record rate during exfiltration, and
    the attacker can steer operating conditions towards low leakage.
    """

    name = "rocket"

    def __init__(self, calibration: Calibration) -> None:
        """Read the trace table and the refresh threshold."""
        super().__init__()
        self.threshold = float(calibration.get("rocket.threshold"))
        self.centres = [float(x) for x in calibration.get("rocket.bin_centres")]
        self.traces = [float(x) for x in calibration.get("rocket.traces")]
        self.half_width = float(calibration.get("rocket.bin_half_width"))

    def traces_needed(self, afn: float) -> float:
        """Return NT for the nearest bin, or the smallest NT outside the characterised range.

        The fallback is the paper's: unknown conditions are treated as the most dangerous ones.
        """
        if math.isnan(afn) or not (
            self.centres[0] - self.half_width <= afn <= self.centres[-1] + self.half_width
        ):
            return min(self.traces)
        nearest = min(range(len(self.centres)), key=lambda k: abs(self.centres[k] - afn))
        return self.traces[nearest]

    def observe(self, telemetry: Sample, t: float) -> None:
        """Accumulate leakage: P_LK += records / NT[bin]."""
        self.signal += telemetry.records / self.traces_needed(telemetry.afn)

    def should_rotate(self, t: float) -> bool:
        """Refresh when P_LK reaches the threshold.

        The tiny margin absorbs rounding: a sum of 1/NT that equals the threshold on paper can fall just
        below it in floating point, which would cost one extra encryption. The paper uses fixed point.
        """
        return self.signal >= self.threshold - 1e-9

    def on_rotation(self, t: float) -> None:
        """A fresh key has leaked nothing yet."""
        super().on_rotation(t)
        self.signal = 0.0
