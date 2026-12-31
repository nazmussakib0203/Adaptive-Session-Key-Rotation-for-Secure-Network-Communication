"""Build the parts of docs/final that come from data, so no number is copied by hand.

A document holds blocks between `<!-- begin NAME -->` and `<!-- end NAME -->`. This script replaces each
block with fresh content; the text around the blocks is written by hand. With `--check` nothing is written
and any difference is an error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
FINAL = ROOT / "docs" / "final"
TABLES = ROOT / "results" / "tables"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import list_tags  # noqa: E402

from rotation.sim_core import Calibration  # noqa: E402

NAMES = {"static": "Static 24 h", "bbkr": "BBKR", "tre": "TRE", "calis": "CALIS", "rocket": "ROCKET",
         "hardened": "BBKR hardened", "hardened_rocket": "ROCKET hardened",
         "matched_rate": "Equal-rate timer", "random": "Random timer",
         "classical": "X25519", "hybrid": "X25519MLKEM768", True: "yes", False: "no"}
TESTS = {"original_attacker": "Original attacker", "unseen_attacker": "Unseen attack (`blend`)",
         "best_response": "Re-optimised attacker", "fully_hideable": "Structural channel fully hideable",
         "bursty_traffic": "Bursty benign traffic",
         "alternative": "Alternative: original attacker",
         "alternative_timer": "Alternative: against equal-rate timer",
         "alternative_bursty": "Alternative: bursty benign traffic",
         "induced_rotations": "Induced rotations",
         "no_attacker_influence": "No attacker influence", "equal_rate_timer": "Against equal-rate timer"}


def table(name: str) -> pd.DataFrame:
    """Read one result table."""
    return pd.read_csv(TABLES / f"{name}.csv")


def markdown(rows: list[list[Any]], header: list[str]) -> str:
    """Format rows as a Markdown table; pipes inside cells would break it, so they become slashes."""
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join("| " + " | ".join(str(c).replace("|", "/") for c in line) + " |" for line in lines)


def spread(mean: float, low: float, high: float, digits: int = 1) -> str:
    """Format a mean with its 95 % interval."""
    return f"{mean:.{digits}f} ({low:.{digits}f} to {high:.{digits}f})"


def rq1() -> str:
    """Return the RQ1 table: classical regime, averaged over closed-loop attackers."""
    data = table("rq1_rq2_policy_summary")
    data = data[data.regime == "classical"].sort_values("exposure_min")
    return markdown([[NAMES[r.policy], spread(r.exposure_min, r.exposure_low, r.exposure_high),
                      f"{r.rotations_per_day:.1f}", f"{r.false_rotations_per_day:.1f}", f"{r.held_share:.0%}",
                      f"{r.effective_exposure_min:.1f}", f"{r.exposure_min_per_rotation:.2f}"]
                     for r in data.itertuples()],
                    ["Policy", "Mean exposure, min (95 % interval)", "Rotations per day",
                     "False or scheduled rotations per day", "Attacks held for 1 h or more",
                     "Speed-weighted visible time, min", "Exposure per rotation, min (secondary)"])


def cells() -> str:
    """Return classical mean exposure for every attacker setting, with the lowest value in bold."""
    data = pd.read_csv(ROOT / "results" / "main.csv")
    data = data[data.regime == "classical"]
    order = ["bbkr", "tre", "calis", "rocket"]
    means = data.groupby(["influence", "lag_s", "policy"]).mean_exposure_s.mean().unstack()[order] / 60
    rows = [[f"{influence:g}", f"{lag / 60:g}" if influence else "any",
             *(f"**{x:.1f}**" if x == row.min() else f"{x:.1f}" for x in row)]
            for (influence, lag), row in means.iterrows()]
    return markdown(rows, ["Influence", "Lag, min", *(NAMES[p] for p in order)])


def controls() -> str:
    """Return the comparison with equally frequent timers."""
    data = table("rq1_controls").sort_values(["attacker", "control", "policy"])
    return markdown([[NAMES[r.policy], NAMES[r.control], r.attacker, f"{r.policy_exposure_min:.1f}",
                      f"{r.control_exposure_min:.1f}", f"{r.rotations_per_day:.1f}",
                      spread(r.gain_min, r.gain_low, r.gain_high)] for r in data.itertuples()],
                    ["Policy", "Timer", "Attacker", "Policy exposure, min", "Timer exposure, min",
                     "Rotations per day", "Advantage of the policy, min (95 % interval)"])


def rq2_cost() -> str:
    """Return exposure and cost in both regimes."""
    data = table("rq1_rq2_policy_summary")
    return markdown([[NAMES[r.policy], NAMES[r.regime], f"{r.exposure_min:.1f}", f"{r.cpu_s_per_day:.3f}",
                      f"{r.kib_per_day:.1f}", f"{r.mean_latency_ms:.1f}", NAMES[r.pareto]]
                     for r in data.sort_values(["policy", "regime"]).itertuples()],
                    ["Policy", "Key exchange", "Mean exposure, min", "CPU per session, s/day",
                     "Key shares, KiB/day", "Rotation latency, ms", "On the Pareto frontier"])


def rq2_ranks() -> str:
    """Return the rank agreement between regimes and the verdict."""
    labels = {"exposure": "Mean exposure", "cpu": "CPU time",
              "efficiency": "CPU per hour of exposure removed (decides)"}
    return markdown([[labels[r.ordering], spread(r.spearman, r.ci_low, r.ci_high, 3), f"{r.kendall:.3f}",
                      f"{r.flipped_pairs:.1%}", f"{r.split_half_reference:.3f}", r.verdict]
                     for r in table("rq2_rank_summary").itertuples()],
                    ["Ordering", "Spearman's rho (95 % interval)", "Kendall's tau", "Flipped pairs",
                     "Rho between halves of the classical seeds", "Verdict"])


def sensitivity() -> str:
    """Return exposure per policy and the rank agreement under changed assumptions."""
    data = table("sensitivity")
    rows = []
    for variant, part in data.groupby("variant", sort=False):
        classical = part[part.regime == "classical"].set_index("policy")
        hybrid = part[part.regime == "hybrid"]
        rows.append([f"`{variant}`", *(f"{classical.exposure_min[p]:.1f}"
                                       for p in ("static", "bbkr", "tre", "calis", "rocket")),
                     f"{hybrid.mean_latency_s.max():.3g}", f"{part.rho_exposure.iloc[0]:.2f}",
                     f"{part.rho_efficiency.iloc[0]:.2f}"])
    return markdown(rows, ["Variant", "Static", "BBKR", "TRE", "CALIS", "ROCKET",
                           "Slowest hybrid latency, s", "Rho, exposure", "Rho, efficiency"])


def induced() -> str:
    """Return rotations per day when the attacker provokes them."""
    data = table("induced_rotations")
    data = data[(data.regime == "hybrid") & (data.lag_s == 60)]
    wide = data.pivot(index="policy", columns="influence", values="rotations_per_day")
    return markdown([[NAMES[p], *(f"{x:.1f}" for x in wide.loc[p])] for p in wide.index],
                    ["Policy", *(f"Influence {x:g}" for x in wide.columns)])


def rq3(name: str = "rq3_summary") -> str:
    """Return the comparison of a hardened policy with its original."""
    data = table(name)
    data = data[data.test.isin(list(TESTS))]
    return markdown([[TESTS[r.test], NAMES[r.regime], f"{r.reference_exposure_min:.2f}",
                      f"{r.exposure_min:.2f}", spread(r.gain_min, r.gain_low, r.gain_high, 2),
                      spread(r.change_rotations_per_day, r.change_rotations_per_day_low,
                             r.change_rotations_per_day_high, 2),
                      spread(r.change_false_rotations_per_day, r.change_false_rotations_per_day_low,
                             r.change_false_rotations_per_day_high, 2)] for r in data.itertuples()],
                    ["Test", "Key exchange", "Reference exposure, min", "Hardened exposure, min",
                     "Exposure removed, min (95 % interval)", "Extra rotations per day",
                     "Extra false rotations per day"])


def rq3_ablation(name: str = "rq3_summary") -> str:
    """Return the effect of switching off one safeguard at a time."""
    data = table(name)
    data = data[data.test.str.startswith("without_")]
    return markdown([[f"`{r.test.removeprefix('without_')}` off", NAMES[r.regime],
                      spread(-r.gain_min, -r.gain_high, -r.gain_low, 2),
                      spread(r.change_rotations_per_day, r.change_rotations_per_day_low,
                             r.change_rotations_per_day_high, 2)] for r in data.itertuples()],
                    ["Safeguard", "Key exchange", "Exposure added by switching it off, min",
                     "Rotations per day added"])


def rq3_knobs(name: str = "rq3_chosen") -> str:
    """Return the chosen safeguards."""
    chosen = json.loads((ROOT / "configs" / f"{name}.json").read_text())
    rows = [[f"`{name}`", value] for name, value in chosen["knobs"].items()]
    return markdown(rows, ["Knob", "Chosen value"])


def rq3_rocket_leakage() -> str:
    """Return the highest leakage any key of hardened ROCKET reached, per test."""
    runs = pd.read_csv(ROOT / "results" / "rq3_rocket" / "test.csv")
    peaks = runs[runs.policy == "hardened_rocket"].groupby("label").peak_leakage.max()
    return markdown([[TESTS[label], f"{peaks[label]:.2f}"] for label in TESTS if label in peaks],
                    ["Test", "Highest leakage of any key (budget 0.95, whole key 1)"])


def verdicts() -> str:
    """Return the headline answers exactly as the analysis computed them."""
    answers = json.loads((TABLES / "answers.json").read_text())
    one, two = answers["rq1"], answers["rq2"]
    rows = [["RQ1", f"Lowest mean exposure: {NAMES[one['best']]}, "
             f"{spread(one['lead_min'], one['lead_low'], one['lead_high'])} min ahead of "
             f"{NAMES[one['runner_up']]}", "clear" if one["clear"] else "not clear"],
            ["RQ2", f"rho = {spread(two['spearman'], two['ci_low'], two['ci_high'], 3)}", two["verdict"]]]
    met = {True: "met", False: "not met"}
    for name, base in (("rq3", "BBKR"), ("rq3_rocket", "ROCKET")):
        if name not in answers:
            continue
        three = answers[name]
        rows.append([f"RQ3 (exploratory), {base}", f"X25519: criterion {met[three['classical']]}; "
                     f"X25519MLKEM768: criterion {met[three['hybrid']]}",
                     "success" if three["success"] else "criterion not met"])
    return markdown(rows, ["Question", "Figure", "Verdict by the pre-declared rule"])


def calibration() -> str:
    """Return every parameter with value, unit, source and the files that use it."""
    entries, sources = Calibration.load(), sorted((ROOT / "src").rglob("*.py"))
    sources += sorted((ROOT / "validation").glob("*.py")) + [ROOT / "scripts" / "run_all.py"]
    texts = {str(path.relative_to(ROOT)): path.read_text() for path in sources}
    rows = []
    for name in entries.names():
        item, short = entries.entry(name), name.split(".")[1]
        # Prefixed names (f"{regime}_{side}_...") are matched by their ending.
        tail = re.sub(r"^(classical|hybrid)_(client_|gateway_)?", "", short)
        section = name.split(".")[0]
        # Validation targets are looked up by their short name through a helper.
        near = {path: text for path, text in texts.items()
                if section == "validation" or f'"{section}.' in text}
        used = [path for path, text in near.items() if re.search(rf"\b{short}\b", text)]
        used = used or [path for path, text in near.items() if re.search(rf"_{tail}\b", text)]
        rows.append([f"`{name}`", f"`{item['value']}`", item["unit"], item["source"],
                     ", ".join(f"`{Path(u).name}`" for u in used) or "record only"])
    return markdown(rows, ["Parameter", "Value", "Unit", "Source or ASSUMPTION", "Used in"])


def tags(kind: str) -> Callable[[], str]:
    """Return a block function that lists all tags of one kind."""
    def block() -> str:
        found = [t for t in list_tags.collect() if t.kind == kind]
        return markdown([[f"`{t.file}:{t.line}`", t.text] for t in found], ["Where", "Text"])
    return block


def last_gate() -> str:
    """Return the text of the newest gate output in the testing log."""
    return (ROOT / "docs" / "TESTING_LOG.md").read_text().split("\n## Phase ")[-1]


def validation() -> str:
    """Return each comparison with a published number, taken from the last gate's real output."""
    rows = []
    for name, target, tolerance, achieved, result in re.findall(
            r"^(\w+): target (\S+) \+/- (\S+), achieved (\S+): (\w+)", last_gate(), re.M):
        rows.append([f"`{name}`", target, f"+/- {tolerance}", achieved, result])
    for name, published, middle, low, high, result in re.findall(
            r"^(\w+): published (\S+), simulated median (\S+) \(95 % range (\S+) to (\S+)\): (\w+)",
            last_gate(), re.M):
        rows.append([f"`{name}`", published, f"inside {low} to {high}", f"median {middle}", result])
    return markdown(sorted(rows), ["Check", "Published", "Tolerance", "Achieved", "Result"])


def tests() -> str:
    """Return test counts and coverage of the last gate."""
    state = json.loads((ROOT / "docs" / "STATE.json").read_text())
    counts = ", ".join(f"{number} {name}" for name, number in state["test_counts"].items())
    return (f"Last recorded gate: phase {state['phase']}, {state['date']}. Tests: {counts}. "
            f"Coverage of `src/`: {state['coverage']['src_percent']} %.")


def bugs() -> str:
    """Copy the bug table."""
    return (ROOT / "docs" / "BUGS.md").read_text().split("\n\n", 1)[1].strip()


def untested() -> str:
    """List the lines of the VM guide that are marked UNTESTED."""
    lines = (ROOT / "docs" / "DEPLOY_VM.md").read_text().splitlines()
    section, rows = "", []
    for line in lines:
        if line.startswith("#"):
            section = line.lstrip("# ")
        elif "UNTESTED" in line and section[:1].isdigit() and not section.startswith("10."):
            rows.append([section, line.strip().replace("**", "").replace("`", "")])
    return markdown(rows, ["Section", "Marked step"])


BLOCKS: dict[str, Callable[[], str]] = {
    "verdicts": verdicts, "rq1": rq1, "cells": cells, "controls": controls,
    "rq2_cost": rq2_cost, "rq2_ranks": rq2_ranks,
    "sensitivity": sensitivity, "induced": induced, "rq3": rq3, "rq3_ablation": rq3_ablation,
    "rq3_rocket": lambda: rq3("rq3_rocket_summary"),
    "rq3_rocket_ablation": lambda: rq3_ablation("rq3_rocket_summary"),
    "rq3_rocket_leakage": rq3_rocket_leakage, "rq3_rocket_knobs": lambda: rq3_knobs("rq3_rocket_chosen"),
    "rq3_knobs": rq3_knobs, "calibration": calibration, "assumptions": tags("ASSUMPTION"),
    "simplifications": tags("SIMPLIFICATION"), "report": tags("REPORT"), "validation": validation,
    "tests": tests, "bugs": bugs, "untested": untested}


def render(text: str) -> str:
    """Return `text` with every block replaced by fresh content; an unknown block name is an error."""
    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        return f"<!-- begin {name} -->\n{BLOCKS[name]()}\n<!-- end {name} -->"
    return re.sub(r"<!-- begin (\w+) -->.*?<!-- end \1 -->", fill, text, flags=re.S)


def main() -> int:
    """Rewrite the documents, or only compare them with fresh content."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    stale = []
    for path in sorted(FINAL.glob("*.md")):
        before = path.read_text()
        after = render(before)
        if after != before:
            stale.append(path.name)
            if not check:
                path.write_text(after)
    print(("out of date: " if check else "updated: ") + (", ".join(stale) or "none"))
    return int(check and bool(stale))


if __name__ == "__main__":
    raise SystemExit(main())
