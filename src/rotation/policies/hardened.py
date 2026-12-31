"""BBKR-Hardened: BBKR plus five optional safeguards (RQ3, exploratory).

The original policy is reused unchanged through inheritance. With every knob at its "off" value this class
behaves exactly like BBKR, which the tests check. Knob ranges are in configs/grid_rq3.yaml.
REPORT: Hardening did not meet the pre-declared criterion in either regime. The chosen cooldown and random
threshold saved a few false rotations but made exposure slightly longer; the random threshold caused the loss.
"""

from __future__ import annotations

import numpy as np

from rotation.policies.bbkr import BBKRPolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample

KNOBS = ("max_age_s", "min_gap_s", "jitter", "recovery_limit", "evidence_epochs")


class HardenedBBKRPolicy(BBKRPolicy):
    """BBKR with an age cap, a cooldown, a random threshold, a slow recovery and an evidence rule.

    max_age_s: rotate at this key age whatever the trust says (0 = off). Bounds the longest exposure.
    min_gap_s: never rotate a younger key (0 = off). Bounds the cost of induced rotations.
    jitter: each key gets a threshold drawn from tau * (1 +/- jitter), so its exact level cannot be learned.
    recovery_limit: largest rise of trust per epoch (1 = off). This is the poisoning guard: BBKR has no
        learned threshold to freeze, but bursts and drift work by restoring trust quickly, so the update
        in the benign direction is rate-limited instead.
    evidence_epochs: consecutive epochs below the threshold needed in the hybrid regime, where a wasted
        rotation costs more (1 = off). The classical regime always needs one.
    """

    name = "hardened"

    def __init__(self, calibration: Calibration, rng: np.random.Generator, hybrid: bool) -> None:
        """Read the knobs; `rng` draws only the thresholds."""
        super().__init__(calibration)
        self.max_age, self.min_gap, self.jitter, self.recovery, evidence = (
            float(calibration.get(f"hardened.{knob}")) for knob in KNOBS)
        self.evidence = int(evidence) if hybrid else 1
        self.base_threshold, self.rng = self.threshold, rng
        self.low_epochs = 0
        self._draw_threshold()

    def _draw_threshold(self) -> None:
        """Pick this key's threshold."""
        self.threshold = self.base_threshold * (1.0 + self.jitter * float(self.rng.uniform(-1.0, 1.0)))

    def observe(self, telemetry: Sample, t: float) -> None:
        """Update trust as BBKR does, then limit how fast it may rise."""
        before = self.signal
        super().observe(telemetry, t)
        self.signal = min(self.signal, before + self.recovery)
        self.low_epochs = self.low_epochs + 1 if self.signal < self.threshold else 0

    def should_rotate(self, t: float) -> bool:
        """Rotate on enough evidence or at the age cap, but never within the cooldown."""
        age = self.key_age(t)
        if age < self.min_gap:
            return False
        return self.low_epochs >= self.evidence or 0.0 < self.max_age <= age

    def on_rotation(self, t: float) -> None:
        """Start the new key with a fresh threshold."""
        super().on_rotation(t)
        self.low_epochs = 0
        if self.recovery < 1.0:
            # Distrust earned with the old key must not follow the new one, or it would rotate again at once.
            self.signal = 1.0
        self._draw_threshold()
