"""Experiment runner: expands a YAML grid, runs it in parallel and writes one tidy CSV row per run.

It produces the classical and the hybrid datasets behind RQ1 and RQ2.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from rotation.adversary import Adversary, Goal
from rotation.crypto_cost import GatewayLoad, Regime, rotation_cost
from rotation.metrics import summarise
from rotation.policies.base import BasePolicy
from rotation.policies.bbkr import BBKRPolicy
from rotation.policies.calis import CALISPolicy
from rotation.policies.hardened import HardenedBBKRPolicy
from rotation.policies.hardened_rocket import HardenedROCKETPolicy
from rotation.policies.matched_rate import MatchedRatePolicy
from rotation.policies.random_rotation import RandomRotationPolicy
from rotation.policies.rocket import ROCKETPolicy
from rotation.policies.static import StaticPolicy
from rotation.policies.tre import TREPolicy
from rotation.progress import Progress
from rotation.sim_core import Calibration, Session, build_session, spawn_streams
from rotation.telemetry import TelemetryModel, make_trace

ROOT = Path(__file__).resolve().parents[2]
ADAPTIVE = ("bbkr", "tre", "calis", "rocket")
# Each hardened variant reads the signal of its original and therefore meets that policy's attacker.
ORIGINAL = {"hardened": "bbkr", "hardened_rocket": "rocket"}
MAIN_POLICIES = ("static", *ADAPTIVE)
# The order is fixed: a stream's numbers depend on its position in this list.
STREAMS = ("traffic", "compromise", "link", "gateway", "policy", "adversary")


@dataclass(frozen=True)
class Job:
    """One run: which policy meets which attacker, in which regime, with which seed."""

    policy: str
    regime: Regime
    influence: float
    lag_s: float
    seed: int
    goal: Goal = "suppress"
    period_s: float = 0.0  # only for the matched-rate and random controls
    matched_to: str = ""  # the policy whose rotation rate a control copies
    overrides: dict[str, Any] = field(default_factory=dict)
    label: str = ""


def make_policy(job: Job, calibration: Calibration, rng: np.random.Generator) -> BasePolicy:
    """Create the policy named in the job."""
    simple = {"static": StaticPolicy, "bbkr": BBKRPolicy, "tre": TREPolicy, "calis": CALISPolicy,
              "rocket": ROCKETPolicy}
    if job.policy in simple:
        policy: BasePolicy = simple[job.policy](calibration)
        return policy
    if job.policy == "hardened":
        return HardenedBBKRPolicy(calibration, rng, job.regime == "hybrid")
    if job.policy == "hardened_rocket":
        return HardenedROCKETPolicy(calibration, rng)
    if job.policy == "matched_rate":
        return MatchedRatePolicy(job.period_s)
    if job.policy == "random":
        return RandomRotationPolicy(job.period_s, rng)
    raise ValueError(f"unknown policy {job.policy!r}")


def prepare(job: Job, base: Calibration | None = None, all_signals: bool = True) -> Session:
    """Build the session of a job without running it; the console uses this too.

    With all_signals=False only the telemetry this policy reads is produced, which is faster.
    """
    calibration = (base or Calibration.load()).override(job.overrides)
    streams = spawn_streams(job.seed, STREAMS)
    trace = make_trace(calibration, streams["traffic"], streams["compromise"])
    cost = rotation_cost(calibration, job.regime)
    target = ORIGINAL.get(job.policy, job.policy)
    signal = target if target in ADAPTIVE else "none"
    model = TelemetryModel(calibration, trace, "all" if all_signals else signal)
    return build_session(
        calibration, make_policy(job, calibration, streams["policy"]), model, cost,
        streams["link"], Adversary(calibration, target, job.influence, job.lag_s, job.goal),
        GatewayLoad(calibration, cost, streams["gateway"]))


def run_job(job: Job) -> dict[str, Any]:
    """Run one job and return its parameters and metrics as one row."""
    session = prepare(job, all_signals=False)
    session.env.run()
    parameters = {k: v for k, v in asdict(job).items() if k != "overrides"}
    held = float(Calibration.load().get("metrics.held_s"))
    row = parameters | summarise(session, held)
    if isinstance(session.policy, HardenedROCKETPolicy):
        # Its cooldown can let a key outlive ROCKET's leakage budget, which must be visible in the results.
        row["peak_leakage"] = session.policy.peak_leakage
    return row


def run_jobs(jobs: list[Job], workers: int | None = None, label: str = "") -> pd.DataFrame:
    """Run jobs in parallel; the result does not depend on the number of workers.

    Give a label to get a progress line on stderr. Without one the run stays silent.
    """
    workers = workers or os.cpu_count() or 1
    meter = Progress(len(jobs), f"{label}, {workers} workers") if label else None
    rows: list[dict[str, Any]] = []
    try:
        if workers == 1:
            for job in jobs:
                rows.append(run_job(job))
                if meter:
                    meter.update()
        else:
            with ProcessPoolExecutor(workers) as pool:
                for row in pool.map(run_job, jobs, chunksize=4):
                    rows.append(row)
                    if meter:
                        meter.update()
    finally:
        if meter:
            meter.close()
    return pd.DataFrame(rows)


def read_seeds(name: str) -> list[int]:
    """Read configs/seeds_<name>.txt, where name is `tune` or `test`."""
    return [int(x) for x in (ROOT / "configs" / f"seeds_{name}.txt").read_text().split()]


def load_grid(path: Path) -> list[Job]:
    """Expand a grid file into jobs.

    With no influence the lag has no effect, so that row of the grid is run once, at lag 0.
    """
    grid = yaml.safe_load(path.read_text())
    seeds = read_seeds(grid["seed_set"])[: grid["seeds"]]
    cells = [(f, lag) for f in grid["influence"] for lag in grid["lag_s"] if f > 0 or lag == grid["lag_s"][0]]
    return [Job(policy, grid["regime"], f, lag, seed) for policy in grid["policies"]
            for f, lag in cells for seed in seeds]


def matched_controls(results: pd.DataFrame, kind: str = "matched_rate") -> list[Job]:
    """Create one control job per adaptive run, rotating as often as that policy did on average.

    The period is one day divided by the mean daily rotation count over seeds in the same cell.
    """
    jobs = []
    adaptive = results[results.policy.isin(ADAPTIVE) & (results.rotations > 0)]
    for _, cell in adaptive.groupby(["policy", "regime", "influence", "lag_s"]):
        first = cell.iloc[0]
        period = 86400.0 / float(cell.rotations_per_day.mean())
        jobs += [Job(kind, first.regime, float(first.influence), float(first.lag_s), int(seed),
                     period_s=period, matched_to=str(first.policy)) for seed in cell.seed]
    return jobs
