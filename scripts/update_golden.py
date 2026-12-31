"""Write the reference results that tests/test_determinism.py compares against.

Run it only after a change that was meant to alter behaviour, and note the reason. A difference nobody
expected is a bug until shown otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rotation.runner import Job, run_job  # noqa: E402

GOLDEN = ROOT / "tests" / "golden" / "runs.csv"


def golden_runs() -> pd.DataFrame:
    """Run one short job per policy and regime, with a strong attacker."""
    knobs = {"hardened.max_age_s": 14400, "hardened.min_gap_s": 300, "hardened.jitter": 0.1,
             "hardened.recovery_limit": 0.3, "hardened.evidence_epochs": 2}
    rocket = {"hardened_rocket.max_age_s": 3600, "hardened_rocket.min_gap_s": 1200,
              "hardened_rocket.jitter": 0.1,
              "hardened_rocket.max_traces": 2360, "hardened_rocket.surge_ratio": 1.2}
    changes = {"hardened": knobs, "hardened_rocket": rocket}
    return pd.DataFrame([
        run_job(Job(policy, regime, 0.75, 300.0, 2531595852, period_s=5400.0,
                    overrides={"simulation.horizon_s": 172800.0} | changes.get(policy, {})))
        for policy in ("static", "bbkr", "tre", "calis", "rocket", "hardened", "matched_rate", "random",
                       "hardened_rocket")
        for regime in ("classical", "hybrid")])


if __name__ == "__main__":
    GOLDEN.parent.mkdir(exist_ok=True)
    golden_runs().to_csv(GOLDEN, index=False, float_format="%.12g")
    print(f"wrote {GOLDEN}")
