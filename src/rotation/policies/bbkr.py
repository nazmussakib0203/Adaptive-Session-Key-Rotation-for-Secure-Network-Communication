"""BBKR: rotation driven by behavioural trust [1].

Three anomaly scores are combined into one trust value, smoothed, and compared with a threshold.
"""

from __future__ import annotations

import math

from rotation.policies.base import BasePolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample


def trust(scores: tuple[float, float, float], weights: tuple[float, float, float]) -> float:
    """Return sigmoid(-wb*Sb - wc*Sc - wg*Sg), between 0 and 1. SOURCE: [1] Eq. 16."""
    total = sum(w * s for w, s in zip(weights, scores, strict=True))
    # Beyond 700 the exponential overflows; trust is already 0 or 1 to machine precision.
    return 1.0 / (1.0 + math.exp(min(700.0, max(-700.0, total))))


class BBKRPolicy(BasePolicy):
    """Rotate when smoothed trust drops below tau.

    SIMPLIFICATION: the scores come from surrogate channels, not from a trained GRU, a Mahalanobis
    distance and a live privilege graph. The formula, weights, smoothing and threshold are the paper's.
    """

    name = "bbkr"

    def __init__(self, calibration: Calibration) -> None:
        """Read weights, smoothing factor and threshold."""
        super().__init__()
        self.weights = (float(calibration.get("bbkr.weight_behavioural")),
                        float(calibration.get("bbkr.weight_contextual")),
                        float(calibration.get("bbkr.weight_structural")))
        self.smoothing = float(calibration.get("bbkr.smoothing"))
        self.threshold = float(calibration.get("bbkr.threshold"))
        self.signal = 1.0  # ASSUMPTION: a new session starts fully trusted.

    def observe(self, telemetry: Sample, t: float) -> None:
        """Smooth the trust: T(t+1) = lambda*T(t) + (1 - lambda)*new. SOURCE: [1] Eq. 18."""
        fresh = trust(telemetry.bbkr, self.weights)
        self.signal = self.smoothing * self.signal + (1.0 - self.smoothing) * fresh

    def should_rotate(self, t: float) -> bool:
        """Rotate when trust < tau. SOURCE: [1] Eq. 19."""
        return self.signal < self.threshold
