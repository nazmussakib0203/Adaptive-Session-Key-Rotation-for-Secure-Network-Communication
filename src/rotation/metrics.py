"""Run-level metrics: exposure, rotation count, cost, false positives and evasion.

REPORT: Exposure is always shown against the rotation rate. Exposure divided by rotations is not used as
a headline figure, because it falls whenever a policy rotates more, even if nothing else improves.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from rotation.sim_core import Session


def summarise(session: Session, held_s: float) -> dict[str, Any]:
    """Return one row of metrics for a finished session.

    mean_exposure_s: mean time from compromise to the end of the next rotation; a window still open at the
        end of the run counts with its length so far, so the mean is then a lower bound.
    exposed_share: share of the run during which the attacker held a valid key.
    effective_exposure_s: mean visible time weighted by the attacker's remaining throughput.
    false_rotations: rotations started while no key was stolen.
    held_share: cryptoperiods with visible attack in which the attacker stayed at least `held_s`,
        divided by all cryptoperiods with visible attack.
    """
    keys = session.keys
    horizon = session.model.trace.epochs * session.model.trace.epoch_s
    durations = np.array([e.duration for e in session.exposures])
    visible = [e for e in session.exposures if e.visible_for > 0]
    latencies = np.array([r.latency for r in keys.rotations])
    rotations = len(keys.rotations)
    attempts = rotations + keys.failures
    false = sum(not r.compromised for r in keys.rotations)
    days = horizon / 86400.0
    empty = float("nan")
    return {
        "compromises": len(durations),
        "censored": sum(e.censored for e in session.exposures),
        "mean_exposure_s": float(durations.mean()) if len(durations) else empty,
        "median_exposure_s": float(np.median(durations)) if len(durations) else empty,
        "exposed_share": float(durations.sum() / horizon) if horizon else empty,
        "effective_exposure_s": float(np.mean([e.visible_for * e.throughput for e in session.exposures]))
        if len(durations) else empty,
        "rotations": rotations,
        "rotations_per_day": rotations / days if days else empty,
        "false_rotations": false,
        "false_rotations_per_day": false / days if days else empty,
        "failed_rotations": keys.failures,
        "held_share": sum(e.visible_for >= held_s for e in visible) / len(visible) if visible else empty,
        # A failed rotation still consumed CPU and bandwidth, so attempts are charged, not successes.
        "client_cpu_s": attempts * keys.cost.client_cpu_s,
        "gateway_cpu_s": attempts * keys.cost.gateway_cpu_s,
        "bytes": attempts * (keys.cost.bytes_up + keys.cost.bytes_down),
        "mean_latency_s": float(latencies.mean()) if rotations else empty,
        "p95_latency_s": float(np.quantile(latencies, 0.95)) if rotations else empty,
    }
