"""TRE: rotation driven by a machine-learned threat score [4].

A blended score is compared with a threshold that adapts once a day to the observed false-positive rate.
A trend test catches attacks that stay below the threshold.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.stats import norm

from rotation.policies.base import BasePolicy
from rotation.sim_core import Calibration
from rotation.telemetry import Sample


def threat_score(p_xgb: float, s_iforest: float, alpha: float) -> float:
    """Return alpha*p_xgb + (1 - alpha)*s_iforest. SOURCE: [4] Eq. 1."""
    return alpha * p_xgb + (1.0 - alpha) * s_iforest


def next_threshold(theta: float, fpr: float, gamma: float, target: float, low: float, high: float) -> float:
    """Return clamp(theta + gamma*(FPR - target), low, high). SOURCE: [4] Eq. 2."""
    return min(high, max(low, theta + gamma * (fpr - target)))


def increasing_trend_p(series: list[float]) -> float:
    """Return the one-sided Mann-Kendall p-value for an increasing trend.

    S = sum of sign(x_j - x_i) over i < j, with variance n(n-1)(2n+5)/18 less the usual tie
    correction, and Z = (S - 1)/sd for S > 0. Checked against pymannkendall in the tests.
    """
    x = np.asarray(series, dtype=float)
    n = len(x)
    if n < 3:
        return 1.0
    s = float(np.sign(x[None, :] - x[:, None])[np.triu_indices(n, 1)].sum())
    _, ties = np.unique(x, return_counts=True)
    variance = (n * (n - 1) * (2 * n + 5) - float((ties * (ties - 1) * (2 * ties + 5)).sum())) / 18.0
    if s <= 0 or variance <= 0:
        return 1.0
    return float(norm.sf((s - 1.0) / math.sqrt(variance)))


class TREPolicy(BasePolicy):
    """Rotate when the score reaches theta, or when the last 30 minutes show a rising trend.

    SIMPLIFICATION: the paper does not publish separate benign scores for XGBoost and the Isolation
    Forest, so both receive the same surrogate value and the blend equals it.
    ASSUMPTION: a significant trend triggers a rotation; the paper only says that it detects the attack.
    ASSUMPTION: the false-positive rate is counted per 30-minute window; the paper leaves N_w undefined.
    """

    name = "tre"

    def __init__(self, calibration: Calibration) -> None:
        """Read the score, threshold, drift-guard and trend-test parameters."""
        super().__init__()

        def value(name: str) -> float:
            return float(calibration.get(f"tre.{name}"))

        self.alpha, self.gamma, self.target = value("alpha"), value("gamma"), value("target_fpr")
        self.low, self.high = value("theta_min"), value("theta_max")
        self.threshold = value("theta_initial")
        self.guard, self.trend_p = value("drift_guard_sd"), value("trend_p")
        epoch = float(calibration.get("simulation.epoch_s"))
        self.epochs_per_day = round(value("update_window_s") / epoch)
        self.epochs_per_point = round(value("trend_window_s") / value("trend_points") / epoch)
        self.points = int(value("trend_points"))
        self.windows = value("update_window_s") / value("trend_window_s")
        # The scorer is trained on benign data, so it starts with the correct benign level.
        self.initial_baseline = float(calibration.get("telemetry.tre_benign"))
        self.baseline = self.initial_baseline
        self.baseline_sd = float(calibration.get("telemetry.tre_noise_sd"))
        self.count = 0
        self.point_sum = self.day_sum = 0.0
        self.series: list[float] = []
        self.false_positives = 0
        self.trend = False

    def observe(self, telemetry: Sample, t: float) -> None:
        """Update the score, the one-minute series and, once a day, the baseline and threshold."""
        shift = self.baseline - self.initial_baseline
        self.signal = threat_score(telemetry.tre_peak, telemetry.tre_peak, self.alpha) - shift
        self.count += 1
        self.point_sum += telemetry.tre_mean
        self.day_sum += telemetry.tre_mean
        if self.count % self.epochs_per_point == 0:
            self.series.append(self.point_sum / self.epochs_per_point)
            self.point_sum = 0.0
            if len(self.series) == self.points:
                # Windows do not overlap; testing every minute would multiply the false alarms.
                self.trend = increasing_trend_p(self.series) < self.trend_p
                self.series = []
        if self.count % self.epochs_per_day == 0:
            self._close_day()

    def _close_day(self) -> None:
        """Apply the drift guard and then the daily threshold update."""
        mean = self.day_sum / self.epochs_per_day
        # Drift guard: a baseline shift above 0.5 historical deviations is rejected. SOURCE: [4] 4.1.
        if abs(mean - self.baseline) <= self.guard * self.baseline_sd:
            self.baseline = mean
        fpr = min(1.0, self.false_positives / self.windows)
        self.threshold = next_threshold(self.threshold, fpr, self.gamma, self.target, self.low, self.high)
        self.day_sum, self.false_positives = 0.0, 0

    def should_rotate(self, t: float) -> bool:
        """Rotate when T >= theta (SOURCE: [4] Definition 1) or a rising trend was found."""
        return self.signal >= self.threshold or self.trend

    def on_rotation(self, t: float) -> None:
        """Clear the trend alarm once it has been acted on."""
        super().on_rotation(t)
        self.trend = False

    def on_receipt(self, false_positive: bool) -> None:
        """Count rotations that verification did not confirm. SOURCE: [4] Algorithm 1, lines 8 to 10."""
        self.false_positives += int(false_positive)
