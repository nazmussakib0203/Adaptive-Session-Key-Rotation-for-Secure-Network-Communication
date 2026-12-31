"""Tune and test a hardened policy (RQ3, exploratory).

It follows docs/RQ3_PLAN.md or docs/RQ3_ROCKET_PLAN.md. `--stage tune` uses TUNE seeds only and writes the
chosen knobs. `--stage test` uses TEST seeds only, and refuses to start until the plan and the chosen knobs
are committed. `--base` selects the study: bbkr (first) or rocket (second).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rotation.runner import Job, read_seeds, run_jobs  # noqa: E402

Knobs = dict[str, float]


@dataclass(frozen=True)
class Study:
    """The files and names of one hardening study."""

    hardened: str
    plan: Path
    grid: Path
    chosen: Path
    results: Path


STUDIES = {
    "bbkr": Study("hardened", ROOT / "docs" / "RQ3_PLAN.md", ROOT / "configs" / "grid_rq3.yaml",
                  ROOT / "configs" / "rq3_chosen.json", ROOT / "results" / "rq3"),
    "rocket": Study("hardened_rocket", ROOT / "docs" / "RQ3_ROCKET_PLAN.md",
                    ROOT / "configs" / "grid_rq3_rocket.yaml", ROOT / "configs" / "rq3_rocket_chosen.json",
                    ROOT / "results" / "rq3_rocket"),
}


def as_overrides(knobs: Knobs, policy: str = "hardened") -> dict[str, Any]:
    """Turn knob names into calibration overrides."""
    return {f"{policy}.{name}": value for name, value in knobs.items()}


def sample_knobs(grid: dict[str, Any]) -> list[Knobs]:
    """Draw the fixed budget of distinct knob combinations at random."""
    rng = np.random.default_rng(grid["tune"]["search_seed"])
    chosen: list[Knobs] = []
    while len(chosen) < grid["tune"]["budget"]:
        knobs = {name: values[int(rng.integers(len(values)))] for name, values in grid["knobs"].items()}
        if knobs not in chosen and knobs != grid["disabled"]:
            chosen.append(knobs)
    return chosen


def cell_jobs(grid: dict[str, Any], stage: str, policy: str, label: str, overrides: dict[str, Any],
              benign: bool = False) -> list[Job]:
    """List the jobs of one variant over regimes, attacker cells and the seeds of one stage."""
    part = grid[stage]
    first = part.get("first_seed", 0)
    seeds = read_seeds(part["seed_set"])[first: first + part["seeds"]]
    cells = [(f, float(lag)) for f in part["influence"] for lag in part["lag_s"]]
    cells += [(0.0, 0.0)] if benign else []
    return [Job(policy, regime, f, lag, seed, overrides=overrides, label=label)
            for regime in grid["regimes"] for f, lag in cells for seed in seeds]


def choose(table: pd.DataFrame, configurations: list[Knobs]) -> tuple[int | None, pd.DataFrame]:
    """Pick the lowest exposure among configurations that cost no more than the original in either regime.

    Returns the index (None if no configuration qualifies) and the table of means.
    """
    means = table.groupby(["label", "regime"])[
        ["mean_exposure_s", "rotations_per_day", "false_rotations_per_day"]].mean()
    original = means.loc["original"]
    rows = []
    for i, knobs in enumerate(configurations):
        mine = means.loc[f"config_{i}"]
        excess = (mine - original)[["rotations_per_day", "false_rotations_per_day"]]
        rows.append({"config": i, **knobs, "exposure_min": mine.mean_exposure_s.mean() / 60,
                     "original_exposure_min": original.mean_exposure_s.mean() / 60,
                     "extra_rotations_per_day": excess.rotations_per_day.max(),
                     "extra_false_per_day": excess.false_rotations_per_day.max(),
                     "feasible": bool((excess <= 1e-9).all(axis=None))})
    result = pd.DataFrame(rows).sort_values("exposure_min", kind="stable")
    feasible = result[result.feasible]
    return (int(feasible.iloc[0].config) if len(feasible) else None), result


def tune(grid: dict[str, Any], study: Study) -> None:
    """Search the knobs on TUNE seeds, then find the strongest attack on both policies."""
    hardened = study.hardened
    configurations = sample_knobs(grid)
    jobs = cell_jobs(grid, "tune", grid["base_policy"], "original", {})
    for i, knobs in enumerate(configurations):
        jobs += cell_jobs(grid, "tune", hardened, f"config_{i}", as_overrides(knobs, hardened))
    name = study.results.name
    runs = run_jobs(jobs, label=f"{name} tune 1/2, knob search")
    best, table = choose(runs, configurations)
    if "peak_leakage" in runs:
        table["peak_leakage"] = [runs[runs.label == f"config_{i}"].peak_leakage.max() for i in table.config]
    table.to_csv(study.results / "tuning.csv", index=False, float_format="%.6g")
    if best is None:
        # Nothing was as cheap as the original: carry the lowest-exposure one forward and say so.
        best = int(table.iloc[0].config)
    knobs = configurations[best]
    print(f"chosen {knobs}", flush=True)

    # The attacker re-optimises: it tries every single tactic at two starting stealth levels.
    options = {f"{menu[0]}_{stealth}": {"adversary.menu": menu, "adversary.initial_stealth": stealth}
               for menu in grid["responses"] for stealth in grid["response_stealth"]}
    attack = [job for policy in (grid["base_policy"], hardened) for name, change in options.items()
              for job in cell_jobs(grid, "tune", policy, name,
                                   change | (as_overrides(knobs, hardened) if policy == hardened else {}))]
    responses = run_jobs(attack, label=f"{name} tune 2/2, attacker responses")
    responses = responses.groupby(["policy", "label"], as_index=False).mean_exposure_s.mean()
    responses.to_csv(study.results / "responses.csv", index=False, float_format="%.6g")
    worst = responses.loc[responses.groupby("policy").mean_exposure_s.idxmax()].set_index("policy").label
    study.chosen.write_text(json.dumps({
        "knobs": knobs, "feasible_on_tune": bool(table.set_index("config").feasible[best]),
        "best_response": {policy: options[name] for policy, name in worst.items()}}, indent=2) + "\n")


def committed(path: Path) -> bool:
    """Say whether `path` is tracked by git and unchanged since the last commit."""
    name = str(path.relative_to(ROOT))
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", name], cwd=ROOT, capture_output=True,
                             check=False).returncode == 0
    clean = not subprocess.run(["git", "status", "--porcelain", name], cwd=ROOT, capture_output=True,
                               text=True, check=False).stdout.strip()
    return tracked and clean


def test_jobs(grid: dict[str, Any], chosen: dict[str, Any], variant: str = "hardened") -> list[Job]:
    """List every TEST run: three attackers, the ablation and induced rotations."""
    base, knobs = grid["base_policy"], chosen["knobs"]
    hardened = as_overrides(knobs, variant)
    unseen = {"adversary.menu": grid["unseen_menu"]}
    jobs: list[Job] = []
    for policy, change in ((base, {}), (variant, hardened)):
        jobs += cell_jobs(grid, "test", policy, "original_attacker", change, benign=True)
        jobs += cell_jobs(grid, "test", policy, "unseen_attacker", change | unseen)
        jobs += cell_jobs(grid, "test", policy, "best_response", change | chosen["best_response"][policy])
        for label, world in grid["supplement"].items():
            jobs += cell_jobs(grid, "test", policy, label, change | world)
        induced = cell_jobs(grid, "test", policy, "induced_rotations", change)
        jobs += [replace(job, goal="induce") for job in induced if job.lag_s > 0]
    if "alternative" in grid:
        change = as_overrides(grid["alternative"], variant)
        jobs += cell_jobs(grid, "test", variant, "alternative", change)
        for world in grid["supplement"].values():
            jobs += cell_jobs(grid, "test", variant, "alternative_bursty", change | world)
    for name, off in grid["disabled"].items():
        if knobs[name] != off:
            jobs += cell_jobs(grid, "test", variant, f"without_{name}",
                              as_overrides(knobs | {name: off}, variant))
    return jobs


def test(grid: dict[str, Any], study: Study) -> None:
    """Run the pre-declared evaluation on TEST seeds, then the equally frequent timer."""
    for path in (study.plan, study.chosen, study.grid):
        if not committed(path):
            raise SystemExit(f"commit {path.name} before touching TEST seeds")
    name = study.results.name
    table = run_jobs(test_jobs(grid, json.loads(study.chosen.read_text()), study.hardened),
                     label=f"{name} test 1/2, TEST seeds")
    ours = table[(table.policy == study.hardened) & (table.influence > 0)
                 & table.label.isin(["original_attacker", "alternative"])]
    timers = []
    for _, cell in ours.groupby(["label", "regime", "influence", "lag_s"]):
        first = cell.iloc[0]
        timers += [Job("matched_rate", first.regime, float(first.influence), float(first.lag_s), int(seed),
                       period_s=86400.0 / float(cell.rotations_per_day.mean()), matched_to=study.hardened,
                       label=str(first.label)) for seed in cell.seed]
    controls = run_jobs(timers, label=f"{name} test 2/2, matched timers")
    pd.concat([table, controls]).to_csv(study.results / "test.csv", index=False, float_format="%.9g")


def main() -> int:
    """Run the requested stage."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("tune", "test"), action="append")
    parser.add_argument("--base", choices=tuple(STUDIES), default="bbkr")
    args = parser.parse_args()
    study = STUDIES[args.base]
    grid = yaml.safe_load(study.grid.read_text())
    study.results.mkdir(parents=True, exist_ok=True)
    for stage in args.stage or ("tune", "test"):
        started = time.monotonic()
        {"tune": tune, "test": test}[stage](grid, study)
        print(f"{stage}: {time.monotonic() - started:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
