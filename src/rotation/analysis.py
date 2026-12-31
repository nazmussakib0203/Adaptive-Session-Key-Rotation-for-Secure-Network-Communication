"""Statistics and figures that answer RQ1 and RQ2 from the runner's CSV files.

The rules used here were written down in docs/ANALYSIS_PLAN.md before any TEST seed was run.
Run it with `python -m rotation.analysis`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
from numpy.typing import NDArray
from scipy.stats import kendalltau, rankdata

ROOT = Path(__file__).resolve().parents[2]
POLICIES = ["static", "bbkr", "tre", "calis", "rocket"]
LABELS = {"static": "Static 24 h", "bbkr": "BBKR", "tre": "TRE", "calis": "CALIS", "rocket": "ROCKET"}
ACCENT, NEUTRAL = "#257de0", "#666666"  # adaptive policies, controls; markers and labels tell them apart
MARKERS = {"static": "s", "bbkr": "o", "tre": "^", "calis": "D", "rocket": "P"}
RHO_LIMIT = 0.5  # SOURCE: decision rule of proposal Section 5.4
Array = NDArray[np.float64]


def pareto_front(cost: Array, exposure: Array) -> NDArray[np.bool_]:
    """Mark the points that no other point beats: none is at least as good on both and better on one."""
    keep = np.ones(len(cost), dtype=bool)
    for i in range(len(cost)):
        no_worse = (cost <= cost[i]) & (exposure <= exposure[i])
        better = (cost < cost[i]) | (exposure < exposure[i])
        keep[i] = not bool((no_worse & better).any())
    return keep


def spearman(a: Array, b: Array) -> float:
    """Return Spearman's rho: the Pearson correlation of the ranks. NaN if an ordering is constant."""
    x, y = rankdata(a), rankdata(b)
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def flipped_pairs(a: Array, b: Array) -> float:
    """Return the share of policy pairs whose order differs between two orderings."""
    upper = np.triu_indices(len(a), 1)
    return float((np.sign(np.subtract.outer(a, a)) != np.sign(np.subtract.outer(b, b)))[upper].mean())


def cube(table: pd.DataFrame, value: str, policies: list[str]) -> Array:
    """Arrange a metric as an array indexed [policy, cell, seed]; every combination must be present."""
    wide = table.set_index(["policy", "influence", "lag_s", "seed"])[value].unstack("seed")
    layers = [wide.loc[policy].sort_index().to_numpy(dtype=float) for policy in policies]
    result = np.stack(layers)
    if np.isnan(result).any():
        raise ValueError(f"{value} is missing for some runs")
    return result


def efficiency(cpu: Array, exposure: Array) -> Array:
    """Return CPU seconds per hour of exposure removed, relative to static (index 0 of the first axis).

    A policy that removes no exposure gets infinity, so it ranks last.
    """
    removed = (exposure[:1] - exposure[1:]) / 3600.0
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(removed > 0, cpu[1:] / removed, np.inf)


def orderings(cpu: Array, exposure: Array) -> dict[str, Array]:
    """Return the three quantities ranked in the analysis plan, each indexed [policy, cell]."""
    return {"exposure": exposure, "cpu": cpu, "efficiency": efficiency(cpu, exposure)}


def compare_regimes(main: pd.DataFrame, draws: int, seed: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compare the classical and hybrid orderings; return per-cell values and a summary with intervals.

    Bootstrap: seeds and cells are resampled together, and both regimes use the same resample, because
    they share traffic (common random numbers).
    """
    data = {}
    for regime in ("classical", "hybrid"):
        part = main[(main.regime == regime) & (main.influence > 0)].copy()
        part["cpu"] = part.client_cpu_s + part.gateway_cpu_s
        data[regime] = (cube(part, "cpu", POLICIES), cube(part, "mean_exposure_s", POLICIES))
    cells = sorted(set(zip(main[main.influence > 0].influence, main[main.influence > 0].lag_s, strict=True)))
    _, n_cells, n_seeds = data["classical"][0].shape

    def rhos(first: Any, second: Any) -> dict[str, Array]:
        a, b = ({name: values for name, values in orderings(
            data[r][0][:, :, s].mean(axis=2), data[r][1][:, :, s].mean(axis=2)).items()}
            for r, s in (("classical", first), ("hybrid", second)))
        return {name: np.array([spearman(a[name][:, c], b[name][:, c]) for c in range(n_cells)])
                for name in a}

    everything = np.arange(n_seeds)
    observed = rhos(everything, everything)
    full = {r: orderings(data[r][0].mean(axis=2), data[r][1].mean(axis=2)) for r in data}
    per_cell = pd.DataFrame([
        {"ordering": name, "influence": f, "lag_s": lag, "spearman": observed[name][c],
         "kendall": float(kendalltau(full["classical"][name][:, c], full["hybrid"][name][:, c]).statistic),
         "flipped_pairs": flipped_pairs(full["classical"][name][:, c], full["hybrid"][name][:, c])}
        for name in observed for c, (f, lag) in enumerate(cells)])

    rng = np.random.default_rng(seed)
    samples: dict[str, list[float]] = {name: [] for name in observed}
    for _ in range(draws):
        picked = rng.integers(n_seeds, size=n_seeds)
        chosen = rng.integers(n_cells, size=n_cells)
        for name, values in rhos(picked, picked).items():
            samples[name].append(float(np.nanmean(values[chosen])))

    # Reference: how well does the classical ordering agree with itself on other seeds?
    split: dict[str, list[float]] = {name: [] for name in observed}
    for _ in range(200):
        mixed = rng.permutation(n_seeds)
        parts = [orderings(*(x[:, :, half].mean(axis=2) for x in data["classical"]))
                 for half in (mixed[: n_seeds // 2], mixed[n_seeds // 2:])]
        for name in split:
            split[name].append(float(np.nanmean([spearman(parts[0][name][:, c], parts[1][name][:, c])
                                                 for c in range(n_cells)])))
    rows = []
    for name in observed:
        low, high = np.percentile(samples[name], [2.5, 97.5])
        mean = float(np.nanmean(observed[name]))
        part = per_cell[per_cell.ordering == name]
        rows.append({"ordering": name, "spearman": mean, "ci_low": low, "ci_high": high,
                     "kendall": part.kendall.mean(), "flipped_pairs": part.flipped_pairs.mean(),
                     "split_half_reference": np.mean(split[name]), "verdict": verdict(mean, high)})
    return per_cell, pd.DataFrame(rows)


def verdict(rho: float, ci_high: float) -> str:
    """Apply the pre-declared decision rule of the proposal and the analysis plan."""
    if rho >= RHO_LIMIT:
        return "negative result: classical ordering carries over"
    return "rank reversal" if ci_high < RHO_LIMIT else "inconclusive"


def interval(values: Array, rng: np.random.Generator, draws: int) -> tuple[float, float]:
    """Return the 95 % percentile bootstrap interval of the mean of `values`."""
    picks = rng.integers(len(values), size=(draws, len(values)))
    low, high = np.percentile(values[picks].mean(axis=1), [2.5, 97.5])
    return float(low), float(high)


def policy_summary(main: pd.DataFrame, draws: int) -> pd.DataFrame:
    """Average every metric over the closed-loop cells; intervals come from resampling seeds."""
    rng = np.random.default_rng(1)
    rows = []
    attacked = main[main.influence > 0].copy()
    attacked["cpu_s_per_day"] = (attacked.client_cpu_s + attacked.gateway_cpu_s) / 7.0
    attacked["kib_per_day"] = attacked.bytes / 1024.0 / 7.0
    for regime in ("classical", "hybrid"):
        part = attacked[attacked.regime == regime]
        block = []
        for policy in POLICIES:
            mine = part[part.policy == policy]
            seeds = mine.groupby("seed").mean_exposure_s.mean().to_numpy() / 60.0
            low, high = interval(seeds, rng, draws)
            block.append({
                "regime": regime, "policy": policy, "exposure_min": seeds.mean(), "exposure_low": low,
                "exposure_high": high, "exposed_share": mine.exposed_share.mean(),
                "effective_exposure_min": mine.effective_exposure_s.mean() / 60.0,
                "rotations_per_day": mine.rotations_per_day.mean(),
                "false_rotations_per_day": mine.false_rotations_per_day.mean(),
                "held_share": mine.held_share.mean(), "censored": int(mine.censored.sum()),
                "cpu_s_per_day": mine.cpu_s_per_day.mean(), "kib_per_day": mine.kib_per_day.mean(),
                "exposure_min_per_rotation": seeds.mean() / mine.rotations.mean(),
                "mean_latency_ms": 1000.0 * mine.mean_latency_s.mean()})
        front = pareto_front(np.array([b["cpu_s_per_day"] for b in block]),
                             np.array([b["exposure_min"] for b in block]))
        rows += [row | {"pareto": bool(on)} for row, on in zip(block, front, strict=True)]
    return pd.DataFrame(rows)


def best_policy(main: pd.DataFrame, draws: int) -> dict[str, Any]:
    """Answer RQ1: lowest mean exposure, and whether its lead over the runner-up is real."""
    part = main[(main.regime == "classical") & (main.influence > 0)]
    means = part.groupby(["policy", "seed"]).mean_exposure_s.mean().unstack() / 60.0
    order = means.mean(axis=1).sort_values().index.tolist()
    gap = (means.loc[order[1]] - means.loc[order[0]]).to_numpy(dtype=float)
    low, high = interval(gap, np.random.default_rng(2), draws)
    return {"order": order, "best": order[0], "runner_up": order[1], "lead_min": float(gap.mean()),
            "lead_low": low, "lead_high": high, "clear": low > 0}


def control_comparison(main: pd.DataFrame, controls: pd.DataFrame, draws: int) -> pd.DataFrame:
    """Compare each adaptive policy with timers that rotate equally often in the same cells."""
    rng = np.random.default_rng(3)
    rows = []
    for (kind, policy), group in controls.groupby(["policy", "matched_to"]):
        keys = ["regime", "influence", "lag_s", "seed"]
        joined = group.merge(main[main.policy == policy], on=keys, suffixes=("_control", ""))
        for attacked, part in joined.groupby(joined.influence > 0):
            difference = (part.mean_exposure_s_control - part.mean_exposure_s) / 60
            gap = difference.groupby(part.seed).mean().to_numpy()
            low, high = interval(gap, rng, draws)
            rows.append({"policy": policy, "control": kind, "attacker": "closed-loop" if attacked else "none",
                         "policy_exposure_min": part.mean_exposure_s.mean() / 60,
                         "control_exposure_min": part.mean_exposure_s_control.mean() / 60,
                         "rotations_per_day": part.rotations_per_day.mean(),
                         "control_rotations_per_day": part.rotations_per_day_control.mean(),
                         "gain_min": gap.mean(), "gain_low": low, "gain_high": high})
    return pd.DataFrame(rows)


def sensitivity_summary(table: pd.DataFrame) -> pd.DataFrame:
    """Give exposure, cost, latency and the efficiency-ordering rho for each parameter variant."""
    rows = []
    table = table.copy()
    table["cpu"] = table.client_cpu_s + table.gateway_cpu_s
    for label, group in table.groupby("label", sort=False):
        attacked = group[group.influence > 0]
        cubes = {r: [cube(attacked[attacked.regime == r], v, POLICIES).mean(axis=2)
                     for v in ("cpu", "mean_exposure_s")] for r in ("classical", "hybrid")}
        ranked = {r: orderings(*cubes[r]) for r in cubes}
        rho = {name: float(np.nanmean([spearman(ranked["classical"][name][:, c], ranked["hybrid"][name][:, c])
                                       for c in range(cubes["classical"][0].shape[1])]))
               for name in ("exposure", "efficiency")}
        for (regime, policy), part in attacked.groupby(["regime", "policy"]):
            rows.append({"variant": label, "regime": regime, "policy": policy,
                         "exposure_min": part.mean_exposure_s.mean() / 60,
                         "rotations_per_day": part.rotations_per_day.mean(),
                         "cpu_s_per_day": part.cpu.mean() / 7, "mean_latency_s": part.mean_latency_s.mean(),
                         "rho_exposure": rho["exposure"], "rho_efficiency": rho["efficiency"]})
    return pd.DataFrame(rows)


def _style(axis: Any, x: str, y: str) -> None:
    """Apply the shared look: light grid, no box, plain labels."""
    axis.set_xlabel(x, color="#191919")
    axis.set_ylabel(y, color="#191919")
    axis.grid(True, color="#e6e6e6", linewidth=0.8)
    axis.set_axisbelow(True)
    axis.spines[["top", "right"]].set_visible(False)
    axis.tick_params(colors="#666666")


def _plain_ticks(axis: Any, ticks: list[float]) -> None:
    """Label a logarithmic axis with ordinary numbers at the given positions inside its range."""
    low, high = axis.get_view_interval()
    axis.set_major_locator(FixedLocator([t for t in ticks if low <= t <= high]))
    axis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
    axis.set_minor_locator(NullLocator())


MINUTES: list[float] = [1, 2, 5, 10, 15, 20, 30, 50, 100, 200, 300, 500, 1000]


def plot_pareto(summary: pd.DataFrame, path: Path) -> None:
    """Draw exposure against CPU cost for both regimes, with the Pareto frontier."""
    figure, axes = plt.subplots(1, 2, figsize=(10, 4.4), sharex=True, sharey=True)
    for axis, regime in zip(axes, ("classical", "hybrid"), strict=True):
        part = summary[summary.regime == regime]
        front = part[part.pareto].sort_values("cpu_s_per_day")
        axis.plot(front.cpu_s_per_day, front.exposure_min, color="#9c9c9c", linewidth=2, zorder=1)
        for row in part.itertuples():
            error = [[row.exposure_min - row.exposure_low], [row.exposure_high - row.exposure_min]]
            axis.errorbar(row.cpu_s_per_day, row.exposure_min, yerr=error, fmt=MARKERS[row.policy],
                          color=NEUTRAL if row.policy == "static" else ACCENT, markersize=9,
                          markeredgecolor="white", elinewidth=2, zorder=2)
            # ROCKET sits just below CALIS, so its label goes underneath.
            place = (-8, -17) if row.policy == "rocket" else (9, 6)
            axis.annotate(LABELS[row.policy], (row.cpu_s_per_day, row.exposure_min), xytext=place,
                          textcoords="offset points", fontsize=9, color="#191919")
        axis.set_xscale("log")
        axis.set_yscale("log")
        axis.margins(x=0.18, y=0.12)
        _plain_ticks(axis.xaxis, [0.002, 0.005, 0.01, 0.02, 0.05, 0.1])
        _plain_ticks(axis.yaxis, MINUTES)
        axis.set_title("X25519" if regime == "classical" else "X25519MLKEM768", loc="left", fontsize=11)
        _style(axis, "CPU per session (s per day)", "Mean exposure (min)" if regime == "classical" else "")
    figure.suptitle("Exposure against cost, averaged over closed-loop attackers (grey line: Pareto frontier)",
                    x=0.01, ha="left", fontsize=11)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def plot_influence(main: pd.DataFrame, path: Path) -> None:
    """Draw exposure against the attacker's influence, one panel per adaptive policy, one line per lag."""
    names = POLICIES[1:]
    figure, axes = plt.subplots(1, 4, figsize=(12, 3.6), sharey=True)
    shades = {0: "#0b3d7a", 300: "#257de0", 900: "#76aeea", 1800: "#b5d2f3"}
    part = main[main.regime == "classical"]
    for axis, policy in zip(axes, names, strict=True):
        mine = part[part.policy == policy]
        start = mine[mine.influence == 0].mean_exposure_s.mean() / 60
        for lag, shade in shades.items():
            chosen = mine[(mine.lag_s == lag) & (mine.influence > 0)]
            line = chosen.groupby("influence").mean_exposure_s.mean() / 60
            axis.plot([0.0, *line.index], [start, *line], color=shade, linewidth=2, marker="o", markersize=5,
                      label=f"{lag // 60} min")
        axis.set_title(LABELS[policy], loc="left", fontsize=11)
        axis.set_yscale("log")
        _style(axis, "Share of telemetry influenced", "Mean exposure (min)" if policy == names[0] else "")
    _plain_ticks(axes[0].yaxis, MINUTES)
    axes[0].legend(title="Response lag", frameon=False, fontsize=8, title_fontsize=8)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def plot_controls(comparison: pd.DataFrame, path: Path) -> None:
    """Draw each policy against the equally frequent timer, for the closed-loop attacker."""
    part = comparison[(comparison.control == "matched_rate") & (comparison.attacker == "closed-loop")]
    part = part.set_index("policy").loc[POLICIES[1:][::-1]]
    figure, axis = plt.subplots(figsize=(7.5, 3.2))
    for y, (_, row) in enumerate(part.iterrows()):
        axis.plot([row.policy_exposure_min, row.control_exposure_min], [y, y], color="#cfcfcf",
                  linewidth=2, zorder=1)
        axis.scatter(row.policy_exposure_min, y, s=70, color=ACCENT, zorder=2,
                     label="Policy" if y == 0 else None)
        axis.scatter(row.control_exposure_min, y, s=70, color=NEUTRAL, marker="s", zorder=2,
                     label="Timer with the same rotation rate" if y == 0 else None)
    axis.set_yticks(range(len(part)), [LABELS[str(p)] for p in part.index])
    axis.set_xscale("log")
    axis.margins(y=0.2)
    _plain_ticks(axis.xaxis, MINUTES)
    axis.legend(frameon=False, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, 1.2), ncols=2)
    _style(axis, "Mean exposure (min, log scale)", "")
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def rq3_verdict(gain_low: float, extra_cost: float, extra_false: float, control_low: float) -> bool:
    """Apply the success rule of docs/RQ3_PLAN.md for one regime.

    Success needs all four: exposure falls with an interval above zero, CPU cost is not higher, false
    rotations are not more frequent, and exposure is also below that of an equally frequent timer.
    """
    return bool(gain_low > 0 and extra_cost <= 0 and extra_false <= 0 and control_low > 0)


def rq3_summary(table: pd.DataFrame, draws: int, original: str = "bbkr",
                hardened: str = "hardened") -> pd.DataFrame:
    """Compare the hardened policy with its original in every test of docs/RQ3_PLAN.md, seed by seed.

    The same comparison serves the ROCKET study (docs/RQ3_ROCKET_PLAN.md) with the other policy names.
    `gain_min` is minutes of exposure removed. Rows named without_* are the ablation: the hardened policy
    with one safeguard switched off, compared with the full one, so a positive gain there means the
    safeguard was harmful.
    """
    rng = np.random.default_rng(4)
    table = table.copy()
    table["exposure_min"] = table.mean_exposure_s / 60.0
    table["cpu_s_per_day"] = (table.client_cpu_s + table.gateway_cpu_s) / 7.0
    measures = ["exposure_min", "cpu_s_per_day", "false_rotations_per_day", "rotations_per_day"]

    def seeds(policy: str, label: str, regime: str, benign: bool = False) -> pd.DataFrame:
        rows = table[(table.policy == policy) & (table.label == label) & (table.regime == regime)
                     & ((table.influence == 0) if benign else (table.influence > 0))]
        return rows.groupby("seed")[measures].mean()

    rows = []
    for regime in ("classical", "hybrid"):
        full = seeds(hardened, "original_attacker", regime)
        pairs = [(label, seeds(original, label, regime), seeds(hardened, label, regime))
                 for label in ("original_attacker", "unseen_attacker", "best_response", "fully_hideable",
                               "bursty_traffic", "induced_rotations") if label in set(table.label)]
        pairs.append(("no_attacker_influence", seeds(original, "original_attacker", regime, benign=True),
                      seeds(hardened, "original_attacker", regime, benign=True)))
        pairs.append(("equal_rate_timer", seeds("matched_rate", "original_attacker", regime), full))
        if "alternative" in set(table.label):
            other = seeds(hardened, "alternative", regime)
            pairs += [("alternative", seeds(original, "original_attacker", regime), other),
                      ("alternative_timer", seeds("matched_rate", "alternative", regime), other),
                      ("alternative_bursty", seeds(original, "bursty_traffic", regime),
                       seeds(hardened, "alternative_bursty", regime))]
        pairs += [(str(label), full, seeds(hardened, str(label), regime))
                  for label in table.label.unique() if str(label).startswith("without_")]
        for name, reference, mine in pairs:
            row: dict[str, Any] = {"regime": regime, "test": name, "seeds": len(mine)}
            for measure in measures:
                change = (mine - reference)[measure].to_numpy(dtype=float)
                low, high = interval(change, rng, draws)
                row |= {f"reference_{measure}": reference[measure].mean(), measure: mine[measure].mean(),
                        f"change_{measure}": change.mean(), f"change_{measure}_low": low,
                        f"change_{measure}_high": high}
            row |= {"gain_min": -row["change_exposure_min"], "gain_low": -row["change_exposure_min_high"],
                    "gain_high": -row["change_exposure_min_low"]}
            rows.append(row)
    return pd.DataFrame(rows)


def rq3_answer(summary: pd.DataFrame) -> dict[str, Any]:
    """Return the verdict per regime and overall; success requires both regimes."""
    passed = {}
    for regime in ("classical", "hybrid"):
        part = summary[summary.regime == regime].set_index("test")
        main, timer = part.loc["original_attacker"], part.loc["equal_rate_timer"]
        passed[regime] = rq3_verdict(main.gain_low, main.change_cpu_s_per_day,
                                     main.change_false_rotations_per_day, timer.gain_low)
    return passed | {"success": all(passed.values())}


def plot_rq3(summary: pd.DataFrame, path: Path) -> None:
    """Draw the exposure removed in each comparison with the original policy, one panel per regime.

    The timer comparison is hundreds of minutes away and would flatten the rest, so only the table has it.
    """
    names = {"original_attacker": "Original attacker", "unseen_attacker": "Unseen attack",
             "best_response": "Re-optimised attacker", "no_attacker_influence": "No attacker influence"}
    figure, axes = plt.subplots(1, 2, figsize=(10, 3.2), sharex=True, sharey=True)
    for axis, regime in zip(axes, ("classical", "hybrid"), strict=True):
        part = summary[summary.regime == regime].set_index("test").loc[list(names)[::-1]]
        axis.axvline(0, color="#9c9c9c", linewidth=1)
        axis.errorbar(part.gain_min, range(len(part)),
                      xerr=[part.gain_min - part.gain_low, part.gain_high - part.gain_min],
                      fmt="o", color=ACCENT, markersize=8, elinewidth=2)
        axis.set_yticks(range(len(part)), [names[str(name)] for name in part.index])
        axis.margins(y=0.12)
        axis.set_title("X25519" if regime == "classical" else "X25519MLKEM768", loc="left", fontsize=11)
        _style(axis, "Exposure removed by hardening (min)", "")
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def say(message: str) -> None:
    """Print a status line to stderr; the bootstrap steps take minutes and would otherwise look stuck."""
    print(f"analysis: {message}", file=sys.stderr, flush=True)


def main(results: Path = ROOT / "results", draws: int = 10_000) -> dict[str, Any]:
    """Read the CSV files, write every table and figure, and return the headline answers."""
    tables, figures = results / "tables", results / "figures"
    tables.mkdir(parents=True, exist_ok=True)
    figures.mkdir(parents=True, exist_ok=True)
    runs = pd.read_csv(results / "main.csv")
    say(f"1/6 policy summary with {draws:,} bootstrap draws")
    summary = policy_summary(runs, draws)
    # Ranks change little between resamples, so 2,000 draws suffice for the slower rank bootstrap.
    say("2/6 rank agreement between the two regimes")
    per_cell, regimes = compare_regimes(runs, min(draws, 2000))
    say("3/6 matched-rate controls")
    comparison = control_comparison(runs, pd.read_csv(results / "controls.csv"), draws)
    outputs = {"rq1_rq2_policy_summary": summary, "rq2_rank_per_cell": per_cell, "rq2_rank_summary": regimes,
               "rq1_controls": comparison,
               "sensitivity": sensitivity_summary(pd.read_csv(results / "sensitivity.csv"))}
    induced = pd.read_csv(results / "induce.csv")
    outputs["induced_rotations"] = induced.groupby(
        ["regime", "policy", "influence", "lag_s"], as_index=False)[
        ["rotations_per_day", "client_cpu_s", "gateway_cpu_s", "bytes"]].mean()
    say("4/6 sensitivity and induced-rotation tables")
    exploratory = results / "rq3" / "test.csv"
    if exploratory.exists():
        say("RQ3 (BBKR) summary")
        outputs["rq3_summary"] = rq3_summary(pd.read_csv(exploratory), draws)
        plot_rq3(outputs["rq3_summary"], figures / "rq3.png")
    second = results / "rq3_rocket" / "test.csv"
    if second.exists():
        say("RQ3 (ROCKET) summary")
        outputs["rq3_rocket_summary"] = rq3_summary(pd.read_csv(second), draws, "rocket", "hardened_rocket")
        plot_rq3(outputs["rq3_rocket_summary"], figures / "rq3_rocket.png")
    say("5/6 writing tables")
    for name, table in outputs.items():
        table.to_csv(tables / f"{name}.csv", index=False, float_format="%.6g")
    say("6/6 drawing figures")
    plot_pareto(summary, figures / "pareto.png")
    plot_influence(runs, figures / "exposure_vs_influence.png")
    plot_controls(comparison, figures / "matched_rate.png")
    decisive = regimes.set_index("ordering").loc["efficiency"]
    answers: dict[str, Any] = {"rq1": best_policy(runs, draws),
               "rq2": {k: decisive[k] for k in ("spearman", "ci_low", "ci_high", "verdict")}}
    if "rq3_summary" in outputs:
        answers["rq3"] = rq3_answer(outputs["rq3_summary"])
    if "rq3_rocket_summary" in outputs:
        answers["rq3_rocket"] = rq3_answer(outputs["rq3_rocket_summary"])
    (tables / "answers.json").write_text(json.dumps(answers, indent=2, default=float) + "\n")
    return answers


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, default=float))
