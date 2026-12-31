"""Benign traffic, the compromise model and the surrogate feature channels.

One `Trace` is drawn per seed and shared by every policy (common random numbers), so a difference between
two policies is not luck of the draw.

SIMPLIFICATION: detectors are surrogates. Instead of training a GRU, XGBoost or an Isolation Forest,
each channel is benign noise that shifts when the attacker acts visibly. The shifts are set from the
AUC, FPR and scores that the papers publish.
REPORT: After a compromise the attacker first stays quiet, then acts visibly until a rotation removes the
stolen key. The length of the quiet period follows the exposure distribution published for BBKR.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.signal import lfilter

from rotation.sim_core import Calibration

Array = NDArray[np.float64]


@dataclass(frozen=True)
class Trace:
    """All randomness of the environment for one seed, drawn before any policy runs."""

    epoch_s: float
    bbkr_noise: Array  # shape (epochs, 3): behavioural, contextual, structural
    tre_mean_noise: Array  # noise of the epoch's average score
    tre_peak_noise: Array  # highest noise among the epoch's 500 ms scores
    tre_spike: Array  # benign false-alarm height above the benign score, usually 0
    entropy: Array
    payload: Array
    afn: Array
    records: Array
    compromise_times: Array
    quiet_periods: Array

    @property
    def epochs(self) -> int:
        """Return the number of epochs in the trace."""
        return len(self.records)


@dataclass
class Sample:
    """Telemetry of one epoch as the policies see it."""

    bbkr: tuple[float, float, float] = (0.0, 0.0, 0.0)
    tre_mean: float = 0.0
    tre_peak: float = 0.0
    entropy: float = 0.0
    payload: float = 0.0
    afn: float = 0.0
    records: float = 0.0


def correlated_noise(rng: np.random.Generator, shape: tuple[int, ...], phi: float) -> Array:
    """Return standard normal noise with lag-one correlation `phi` along the first axis.

    Formula: x_t = phi * x_(t-1) + sqrt(1 - phi^2) * e_t, started from its stationary distribution.
    """
    shocks = rng.standard_normal(shape)
    shocks[1:] *= np.sqrt(1.0 - phi**2)
    return np.asarray(lfilter([1.0], [1.0, -phi], shocks, axis=0))


def draw_quiet_periods(rng: np.random.Generator, quantiles: list[list[float]], size: int) -> Array:
    """Draw quiet periods in seconds by interpolating a published quantile table (in minutes)."""
    probability, minutes = np.array(quantiles).T
    return 60.0 * np.interp(rng.random(size), probability, minutes)


def make_trace(
    calibration: Calibration, traffic: np.random.Generator, compromise: np.random.Generator
) -> Trace:
    """Draw one complete trace. Traffic and compromise use separate random streams."""

    def value(name: str) -> float:
        return float(calibration.get(f"telemetry.{name}"))

    epoch = float(calibration.get("simulation.epoch_s"))
    horizon = float(calibration.get("simulation.horizon_s"))
    n = int(horizon // epoch)

    # One shared factor gives every pair of BBKR channels the same correlation.
    rho, phi = value("bbkr_correlation"), value("bbkr_autocorrelation")
    raw = correlated_noise(traffic, (n, 4), phi)
    bbkr = np.sqrt(1.0 - rho) * raw[:, :3] + np.sqrt(rho) * raw[:, 3:]

    ticks = traffic.standard_normal((n, int(value("tre_subticks")))) * value("tre_noise_sd")
    # Spikes arrive so that P(one above the initial threshold in 30 min) is the published rate:
    # rate(height > h) = rate_total * exp(-h / scale).
    scale = value("tre_spike_scale")
    clearance = float(calibration.get("tre.theta_initial")) - value("tre_benign")
    probability = value("tre_spike_window_probability")
    per_epoch = -np.log1p(-probability) * np.exp(clearance / scale) * epoch / 1800.0
    has_spike = traffic.random(n) < per_epoch
    spikes = np.where(has_spike, traffic.exponential(scale, n), 0.0)

    slow = correlated_noise(traffic, (n, 3), value("slow_correlation"))
    # Payload can never be negative, and entropy cannot exceed 8 bits per byte.
    entropy = np.clip(value("entropy_mean") + value("entropy_sd") * slow[:, 0], 0.0, 8.0)
    payload = np.clip(value("payload_mean") + value("payload_sd") * slow[:, 1], 0.0, None)
    afn = value("afn_mean") + value("afn_sd") * slow[:, 2]
    rate = np.full(n, value("record_rate") * epoch)
    burst = value("record_burst_sd")
    if burst > 0:
        # Log-normal modulation with mean one. Nothing is drawn when it is off, so other runs do not change.
        slow_rate = correlated_noise(traffic, (n,), value("slow_correlation"))
        rate *= np.exp(burst * slow_rate - burst**2 / 2.0)
    records = traffic.poisson(rate).astype(float)

    interval = float(calibration.get("compromise.mean_interval_s"))
    # Far more gaps than can fit are drawn, so the number of draws never depends on the outcome.
    gaps = compromise.exponential(interval, int(10 * horizon / interval) + 50)
    times = np.cumsum(gaps)
    quiet = draw_quiet_periods(compromise, calibration.get("compromise.quiet_quantiles"), len(times))
    keep = times < horizon
    return Trace(epoch, bbkr, ticks.mean(axis=1), ticks.max(axis=1), spikes, entropy, payload, afn,
                 records, times[keep], quiet[keep])


class TelemetryModel:
    """Turns a trace plus the attacker's behaviour into what the policies observe.

    `only` limits the work to the signal one policy reads ("bbkr", "tre", "calis", "rocket" or "none"), which
    halves the run time of a grid. The values of that signal are identical either way (tested).
    """

    def __init__(self, calibration: Calibration, trace: Trace, only: str = "all") -> None:
        """Copy the calibrated shifts so that sampling is fast."""
        self.only = only

        def value(name: str) -> float:
            return float(calibration.get(f"telemetry.{name}"))

        self.trace = trace
        weights = [float(calibration.get(f"bbkr.weight_{c}"))
                   for c in ("behavioural", "contextual", "structural")]
        # The offset is spread evenly so that the weighted benign sum equals -bbkr_offset.
        self.bbkr_base = -value("bbkr_offset") / sum(weights)
        self.bbkr_shift = [float(x) for x in calibration.get("telemetry.bbkr_shift")]
        self.bbkr_evadable = [float(x) for x in calibration.get("telemetry.bbkr_evadable")]
        self.tre_benign, overt = value("tre_benign"), value("tre_overt")
        self.tre_shift = overt - self.tre_benign
        self.tre_evadable = (overt - value("tre_evasive")) / self.tre_shift
        self.entropy_max = float(calibration.get("calis.entropy_max"))
        self.payload_max = float(calibration.get("calis.payload_max"))
        self.afn_low, self.afn_high = value("afn_low"), value("afn_high")
        self.extra_records = value("exfiltration_factor") - 1.0
        # Plain Python lists are several times faster to index one by one than arrays.
        self._bbkr = trace.bbkr_noise.tolist()
        self._rows = list(zip(*(column.tolist() for column in (
            trace.tre_mean_noise, trace.tre_peak_noise, trace.tre_spike, trace.entropy,
            trace.payload, trace.afn, trace.records)), strict=True))
        self._nothing = Sample()

    def sample(
        self, i: int, visible: float = 0.0, hide: float | tuple[float, float, float] = 0.0,
        inject: float = 0.0,
    ) -> Sample:
        """Return the telemetry of epoch `i`.

        visible: 1 while the attacker acts visibly, else 0.
        hide: share of the signature the attacker removes (influence times stealth), 0 to 1. A triple gives
        the three BBKR channels separately; the other signals then use its smallest member.
        inject: size of a fake anomaly used to provoke rotations, 0 to 1.
        Channel effect = visible * (1 - hide * evadable) + inject, capped at one full signature.
        """
        only = self.only
        if only == "none":
            return self._nothing
        hidden = hide if isinstance(hide, tuple) else (hide, hide, hide)
        hide = min(hidden)
        mean, peak, spike, entropy, payload, afn, records = self._rows[i]
        if only == "tre":
            level = self._threat_level(visible, hide, inject)
            return Sample(tre_mean=level + mean, tre_peak=min(1.0, level + max(peak, spike)))
        if only in ("calis", "rocket"):
            return self._schedule_inputs(entropy, payload, afn, records, visible, hide, inject)
        effects = [min(1.0, visible * (1.0 - h * e) + inject)
                   for h, e in zip(hidden, self.bbkr_evadable, strict=True)]
        b, c, s = (self.bbkr_base + noise + shift * effect for noise, shift, effect
                   in zip(self._bbkr[i], self.bbkr_shift, effects, strict=True))
        if only == "bbkr":
            return Sample((b, c, s))
        level = self._threat_level(visible, hide, inject)
        rest = self._schedule_inputs(entropy, payload, afn, records, visible, hide, inject)
        return Sample((b, c, s), level + mean, min(1.0, level + max(peak, spike)),
                      rest.entropy, rest.payload, rest.afn, rest.records)

    def _threat_level(self, visible: float, hide: float, inject: float) -> float:
        """Return TRE's score before noise: benign level plus the unhidden share of the shift."""
        return self.tre_benign + self.tre_shift * min(
            1.0, visible * (1.0 - hide * self.tre_evadable) + inject)

    def _schedule_inputs(self, entropy: float, payload: float, afn: float, records: float,
                         visible: float, hide: float, inject: float) -> Sample:
        """Return the content and operating conditions that CALIS and ROCKET read."""
        # Exfiltration sends large, encrypted payloads: both inputs move towards their maxima. The
        # attacker can also pad and pace traffic to push them below normal, which is the CALIS attack.
        full = min(1.0, visible * (1.0 - hide) + inject)
        entropy = (entropy + max(0.0, self.entropy_max - entropy) * full) * (1.0 - hide)
        payload = (payload + max(0.0, self.payload_max - payload) * full) * (1.0 - hide)
        # Operating-condition steering towards the slow, low-leakage end (or the fast end to provoke).
        afn += hide * (self.afn_low - afn) + inject * (self.afn_high - afn)
        records *= 1.0 + self.extra_records * visible * (1.0 - hide)
        return Sample(entropy=entropy, payload=payload, afn=afn, records=records)
