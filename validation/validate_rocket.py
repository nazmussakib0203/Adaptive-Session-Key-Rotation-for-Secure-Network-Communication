"""Validate ROCKET against [3]: the trace table and the simulated key lifetime."""

from __future__ import annotations

import numpy as np
from common import Report, run_sessions

from rotation.policies.rocket import ROCKETPolicy
from rotation.sim_core import Calibration


def main() -> int:
    """Print every comparison and return 1 if any fails."""
    calibration = Calibration.load().override({"validation.seeds": 3, "telemetry.exfiltration_factor": 1.0})
    report, policy = Report(calibration), ROCKETPolicy(calibration)
    report.check("rocket_traces_at_40", policy.traces_needed(40.0))
    simulated = expected = 0.0
    for session in run_sessions(calibration, ROCKETPolicy):
        trace = session.model.trace
        leaked = sum(n / policy.traces_needed(a) for n, a in zip(trace.records, trace.afn, strict=True))
        simulated += len(session.keys.rotations)
        expected += leaked / policy.threshold
    error = abs(simulated / expected - 1)
    passed = error <= calibration.get("validation.schedule_tolerance")
    print(f"refreshes {simulated:.0f}, total leakage / 0.95 = {expected:.1f}, relative error {error:.4f}: "
          f"{'pass' if passed else 'FAIL'}; mean key lifetime {3 * 10080 / np.maximum(simulated, 1):.1f} min")
    return int(report.failed or not passed)


if __name__ == "__main__":
    raise SystemExit(main())
