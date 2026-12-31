"""Validate BBKR against [1]: AUC, FPR, detection time, false rotations and exposure."""

from __future__ import annotations

import numpy as np
from common import Report, run_sessions
from scipy.stats import rankdata

from rotation.policies.bbkr import BBKRPolicy, trust
from rotation.sim_core import Calibration
from rotation.telemetry import TelemetryModel


def main() -> int:
    """Print every comparison and return 1 if any fails."""
    calibration = Calibration.load()
    report = Report(calibration)
    policy = BBKRPolicy(calibration)
    sessions = run_sessions(calibration, BBKRPolicy)

    model: TelemetryModel = sessions[0].model
    n = 50_000
    benign = np.array([trust(model.sample(i).bbkr, policy.weights) for i in range(n)])
    attack = np.array([trust(model.sample(i, visible=1).bbkr, policy.weights) for i in range(n, 2 * n)])
    ranks = rankdata(np.concatenate([-benign, -attack]))
    report.check("bbkr_auc", (ranks[n:].sum() - n * (n + 1) / 2) / n**2)
    report.check("bbkr_fpr", float((benign < policy.threshold).mean()))
    report.check("bbkr_benign_trust", float(np.median(benign)))

    ended = [e for s in sessions for e in s.exposures if not e.censored]
    minutes = np.array([e.duration for e in ended]) / 60
    report.check("bbkr_median_min", float(np.median(minutes)))
    report.check("bbkr_p95_min", float(np.quantile(minutes, 0.95)))
    # Windows closed by a lucky false alarm before the attacker was visible say nothing about detection.
    report.check("bbkr_detection_s", float(np.median([e.visible_for for e in ended if e.visible_for > 0])))
    days = sum(s.env.now for s in sessions) / 86400
    false = sum(not r.compromised for s in sessions for r in s.keys.rotations)
    report.check("bbkr_false_rotations_per_day", false / days)
    print(f"information only: {np.mean(minutes < 30):.0%} of keys refreshed within 30 min (paper 73 %), "
          f"{len(minutes)} compromises")
    return int(report.failed)


if __name__ == "__main__":
    raise SystemExit(main())
