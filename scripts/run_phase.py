"""Run the quality gate for one phase, or for every phase up to N.

A gate is lint, type checks, the tests marked for the phase(s), and the validation scripts registered for
them. Each check is reported as it finishes, and a note appears every 20 s while others are still running.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rotation.progress import clock  # noqa: E402

PHASES = ("0", "1", "2", "3", "4", "5", "6", "7", "8", "8b", "9", "10", "11", "12")
WORKERS = 3  # leaves one of the four cores of a small machine free
# Validation scripts are registered here, in the phase that creates them, so a gate can never
# silently skip one: a registered script that is missing makes the gate fail.
VALIDATION: dict[str, list[str]] = {
    "3": ["validation/validate_bbkr.py", "validation/validate_tre.py"],
    "4": ["validation/validate_calis.py", "validation/validate_rocket.py"],
}


def build_commands(phase: int | str, upto: bool) -> list[list[str]]:
    """Return the commands of the gate for `phase` (or all phases up to it when `upto`)."""
    name = str(phase)
    if name not in PHASES:
        raise ValueError(f"phase must be one of {', '.join(PHASES)}, got {name}")
    phases = PHASES[: PHASES.index(name) + 1] if upto else (name,)
    marker = " or ".join(f"phase{number}" for number in phases)
    python = sys.executable
    # pytest exits non-zero when no test matches, so a phase without tests fails its gate.
    commands = [
        [python, "-m", "ruff", "check", "src", "scripts", "tests", "validation", "app", "testbed"],
        [python, "-m", "mypy", "src", "scripts", "app"],
        [python, "-m", "pytest", "-q", "-n", "3", "-m", marker, "--cov=src", "--cov=scripts"],
    ]
    commands += [[python, script] for number in phases for script in VALIDATION.get(number, [])]
    return commands


def run(command: list[str]) -> tuple[int, str]:
    """Run one command in the project folder and return its exit code and combined output."""
    result = subprocess.run(command, cwd=ROOT, check=False, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    return result.returncode, result.stdout


def short(command: list[str]) -> str:
    """Name a command by what it runs, such as `pytest`, `ruff check` or a script path."""
    if command[1] == "-m":
        return " ".join(command[2:4]) if command[2] == "ruff" else command[2]
    return command[1]


def main() -> int:
    """Parse arguments, run every command, and return non-zero if any of them failed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--upto", action="store_true", help="include all earlier phases")
    args = parser.parse_args()
    commands = build_commands(args.phase, args.upto)
    names = [short(command) for command in commands]
    started = time.monotonic()
    print(f"Running {len(commands)} checks, {WORKERS} at a time: {', '.join(names)}",
          file=sys.stderr, flush=True)
    # The commands do not depend on each other, so they share the cores; output stays in order.
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(run, command): i for i, command in enumerate(commands)}
        pending = set(futures)
        while pending:
            finished, pending = wait(pending, timeout=20, return_when=FIRST_COMPLETED)
            for future in finished:
                state = "ok" if future.result()[0] == 0 else "FAILED"
                print(f"  {state:<6} {names[futures[future]]}  ({clock(time.monotonic() - started)} in)",
                      file=sys.stderr, flush=True)
            if not finished:
                order = sorted(pending, key=futures.__getitem__)
                waiting = ", ".join(names[futures[future]] for future in order)
                print(f"  still running after {clock(time.monotonic() - started)}: {waiting}",
                      file=sys.stderr, flush=True)
        results = [future.result() for future in sorted(futures, key=futures.__getitem__)]
    failed = []
    for command, (code, output) in zip(commands, results, strict=True):
        print("$ " + " ".join(["python", *command[1:]]) + "\n" + output, end="", flush=True)
        if code != 0:
            failed.append(" ".join(command[1:]))
    print("GATE " + ("FAILED: " + "; ".join(failed) if failed else "PASSED"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
