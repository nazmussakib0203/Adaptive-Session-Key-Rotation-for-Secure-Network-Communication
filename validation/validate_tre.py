"""Validate TRE against [4]: time to rotation, false-positive rate and detection of evasion."""

from __future__ import annotations

import numpy as np
from common import Report, run_sessions

from rotation.adversary import Move
from rotation.policies.tre import TREPolicy
from rotation.sim_core import Calibration


class FullEvasion:
    """Hides everything that can be hidden from the first visible moment, as in [4] Section 6.1."""

    def act(self, t: float, visible: bool, compromised_at: float | None) -> Move:
        """Return the same fully hidden move every time."""
        return Move(shown=float(visible), hide=1.0, throughput=0.07)

    def on_rotation(self, t: float, evicted: bool, was_visible: bool) -> None:
        """Ignore rotations; this attacker is not closed-loop."""


def main() -> int:
    """Print every comparison and return 1 if any fails."""
    base = Calibration.load()
    report = Report(base)
    # [4] measures from attack onset with its own campaigns, so its own delay distribution applies here.
    calibration = base.override({"compromise.quiet_quantiles": base.get("validation.tre_quiet_quantiles")})
    sessions = run_sessions(calibration, TREPolicy)
    minutes = [e.duration / 60 for s in sessions for e in s.exposures if not e.censored]
    report.check("tre_mttr_min", float(np.median(minutes)))
    windows = sum(s.env.now for s in sessions) / 1800
    report.check("tre_fpr", sum(not r.compromised for s in sessions for r in s.keys.rotations) / windows)

    evaded = run_sessions(calibration, TREPolicy, FullEvasion)
    onset = np.array([e.duration / 60 for s in evaded for e in s.exposures if e.visible_for > 0])
    report.contains("tre_evasion_detected_min", onset)
    threshold = np.median([s.policy.threshold for s in sessions])
    print(f"information only: median threshold after 7 days {threshold:.4f}, "
          f"{len(minutes)} compromises")
    return int(report.failed)


if __name__ == "__main__":
    raise SystemExit(main())
