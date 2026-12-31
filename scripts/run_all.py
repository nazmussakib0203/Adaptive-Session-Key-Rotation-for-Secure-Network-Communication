"""Run every experiment and write tidy CSV files to results/.

This is the one command that reproduces the datasets. `--tiny` runs a miniature version of every stage in
under a minute, as a smoke test. A progress line for each stage goes to stderr.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rotation.runner import (  # noqa: E402
    ADAPTIVE,
    MAIN_POLICIES,
    Job,
    load_grid,
    matched_controls,
    read_seeds,
    run_jobs,
)
from rotation.sim_core import Calibration  # noqa: E402

STAGES = ("main", "controls", "sensitivity", "induce")


def sensitivity_variants() -> dict[str, dict[str, Any]]:
    """Return the named parameter changes of the analysis plan."""
    calibration = Calibration.load()
    # The cost model expects CPU percentages at a transaction rate, so measured seconds are converted.
    to_percent = 100.0 * calibration.get("crypto.test_rate_per_s") / calibration.get("crypto.vm_cores")
    measured = {f"crypto.{r}_{side}_cpu_pct": calibration.get(f"measured.{r}_{side}_cpu_s") * to_percent
                for r in ("classical", "hybrid") for side in ("client", "gateway")}
    variants: dict[str, dict[str, Any]] = {"baseline": {}, "measured_costs": measured}
    variants |= {f"sessions_{n}": {"load.sessions": n} for n in (400_000, 800_000, 1_200_000, 1_600_000)}
    variants |= {f"record_rate_{x}": {"telemetry.record_rate": x} for x in (0.1, 10.0)}
    variants |= {f"structural_evadable_{x}": {"telemetry.bbkr_evadable": [1.0, 1.0, x]}
                 for x in (0.0, 0.75, 1.0)}
    variants["tre_quiet_period"] = {
        "compromise.quiet_quantiles": calibration.get("validation.tre_quiet_quantiles")}
    return variants


def jobs_for(stage: str, results: Path, tiny: bool) -> list[Job]:
    """List the jobs of one stage; controls need the main results first."""
    if stage == "main":
        grids = [ROOT / "configs" / f"grid_{regime}.yaml" for regime in ("classical", "hybrid")]
        jobs = [job for grid in grids for job in load_grid(grid)]
        if tiny:
            few = read_seeds("test")[:2]
            jobs = [j for j in jobs if j.seed in few and j.influence in (0.0, 1.0) and j.lag_s == 0]
        return jobs
    if stage == "controls":
        table = pd.read_csv(results / "main.csv")
        table = table[(table.regime == "classical") & (table.lag_s.isin([0, 900]) | (table.influence == 0))]
        return matched_controls(table) + matched_controls(table[table.lag_s == 0], "random")
    seeds = read_seeds("tune")[: 1 if tiny else 8]
    if stage == "induce":
        return [Job(p, r, f, lag, s, goal="induce") for p in MAIN_POLICIES for r in ("classical", "hybrid")
                for f in (0.0, 0.5, 1.0) for lag in (60.0, 900.0) for s in seeds if f > 0 or lag == 60.0]
    variants = sensitivity_variants()
    if tiny:
        variants = {name: variants[name] for name in ("baseline", "measured_costs")}
    return [Job(p, r, f, 0.0, s, overrides=change, label=name) for name, change in variants.items()
            for p in ("static", *ADAPTIVE) for r in ("classical", "hybrid")
            for f in ((1.0,) if tiny else (0.0, 0.5, 1.0)) for s in seeds]


def main() -> int:
    """Run the requested stages in order."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tiny", action="store_true", help="miniature smoke test, written to results/tiny")
    parser.add_argument("--stage", choices=STAGES, action="append", help="run only these stages")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()
    results = ROOT / "results" / ("tiny" if args.tiny else "")
    results.mkdir(parents=True, exist_ok=True)
    stages = args.stage or STAGES
    for position, stage in enumerate(stages, 1):
        started = time.monotonic()
        jobs = jobs_for(stage, results, args.tiny)
        if args.tiny:
            jobs = [replace(j, overrides=j.overrides | {"simulation.horizon_s": 86400}) for j in jobs]
        # Rounding far below any meaningful digit keeps the files small and diffs readable.
        table = run_jobs(jobs, args.workers, f"{position}/{len(stages)} {stage}")
        table.to_csv(results / f"{stage}.csv", index=False, float_format="%.9g")
        print(f"{stage}: {len(jobs)} runs in {time.monotonic() - started:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
