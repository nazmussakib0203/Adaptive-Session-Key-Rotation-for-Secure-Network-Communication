"""Shared helpers of the validation scripts: run sessions and compare a result with its target."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rotation.sim_core import Calibration, RotationCost, Session, build_session, spawn_streams  # noqa: E402
from rotation.telemetry import TelemetryModel, make_trace  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# Costs do not matter for these checks: exposure is minutes, a key exchange milliseconds.
FREE = RotationCost(0.0, 0.0, 0, 0)


def tune_seeds(count: int) -> list[int]:
    """Return the first `count` TUNE seeds; TEST seeds must never be used for validation."""
    return [int(x) for x in (ROOT / "configs" / "seeds_tune.txt").read_text().split()[:count]]


def run_sessions(calibration: Calibration, policy_class: Any, adversary: Any = None) -> list[Session]:
    """Run the policy on every validation seed and return the finished sessions."""
    sessions = []
    for seed in tune_seeds(int(calibration.get("validation.seeds"))):
        streams = spawn_streams(seed, ("traffic", "compromise", "link"))
        trace = make_trace(calibration, streams["traffic"], streams["compromise"])
        model = TelemetryModel(calibration, trace)
        opponent = adversary() if adversary else None
        policy = policy_class(calibration)
        session = build_session(calibration, policy, model, FREE, streams["link"], opponent)
        session.env.run()
        sessions.append(session)
    return sessions


class Report:
    """Collects comparisons and turns them into an exit code."""

    def __init__(self, calibration: Calibration) -> None:
        """Start with no failures."""
        self.calibration, self.failed = calibration, False

    def check(self, name: str, achieved: float) -> None:
        """Compare with the [target, tolerance] pair stored in calibration.yaml and print the verdict."""
        target, tolerance = self.calibration.get(f"validation.{name}")
        passed = abs(achieved - target) <= tolerance
        self.failed |= not passed
        verdict = "pass" if passed else "FAIL"
        print(f"{name}: target {target} +/- {tolerance}, achieved {achieved:.4g}: {verdict}")

    def contains(self, name: str, values: np.ndarray) -> None:
        """Check that one published observation lies in the central 95 % of simulated values.

        This is the right test when the paper reports a single event and no spread.
        """
        observed = self.calibration.get(f"validation.{name}")
        low, middle, high = np.percentile(values, [2.5, 50, 97.5])
        passed = low <= observed <= high
        self.failed |= not passed
        print(f"{name}: published {observed}, simulated median {middle:.4g} "
              f"(95 % range {low:.4g} to {high:.4g}): {'pass' if passed else 'FAIL'}")
