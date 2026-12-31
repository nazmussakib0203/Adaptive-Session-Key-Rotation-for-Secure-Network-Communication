"""Validate CALIS against [2]: the worked example, the limits and the simulated key lifetime."""

from __future__ import annotations

import numpy as np
from common import Report, run_sessions

from rotation.policies.calis import CALISPolicy, interval_minutes, sensitivity
from rotation.sim_core import Calibration


def main() -> int:
    """Print every comparison and return 1 if any fails."""
    calibration = Calibration.load().override({"validation.seeds": 3})
    report, policy = Report(calibration), CALISPolicy(calibration)
    top = sensitivity(5.59, 765, *policy.maxima, *policy.weights)
    report.check("calis_interval_min", interval_minutes(policy.scale * top, policy.minimum))

    lifetimes, expected = [], []
    for session in run_sessions(calibration, CALISPolicy):
        ends = np.array([0.0] + [r.end for r in session.keys.rotations])
        lifetimes += list(np.diff(ends))
        trace = session.model.trace
        for end in ends[:-1]:
            # Recompute each interval from the raw trace; visible attacks only ever shorten it.
            i = min(trace.epochs - 1, max(0, int(end // trace.epoch_s) - 1))
            level = sensitivity(trace.entropy[i], trace.payload[i], *policy.maxima, *policy.weights)
            expected.append(3600 / (6 * max(level, 0.1)))
    error = abs(np.median(lifetimes) / np.median(expected) - 1)
    passed = error <= calibration.get("validation.schedule_tolerance")
    print(f"simulated median key lifetime {np.median(lifetimes) / 60:.2f} min, formula "
          f"{np.median(expected) / 60:.2f} min, relative error {error:.4f}: {'pass' if passed else 'FAIL'}")
    print("not validated: the 86 % memory and 58 % energy gains, which concern ciphers, not rotation")
    return int(report.failed or not passed)


if __name__ == "__main__":
    raise SystemExit(main())
