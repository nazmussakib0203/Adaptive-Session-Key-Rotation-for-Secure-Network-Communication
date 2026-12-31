"""Close a phase: run its cumulative gate and, only if it passes, record, commit, tag and package it.

Reads the hand-written notes in docs/phase_notes/phase_N.md; the first line is the one-line summary.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from make_handoff import build
from run_phase import PHASES

ROOT = Path(__file__).resolve().parents[1]


def git(*arguments: str) -> str:
    """Run a git command in the project and return its output; raise if it fails."""
    return subprocess.run(
        ["git", *arguments], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def parse_gate(output: str) -> tuple[dict[str, int], int | None]:
    """Extract test counts and the coverage percentage of src from the gate's output."""
    counts = {name: int(number) for number, name in re.findall(r"(\d+) (passed|failed)", output)}
    source = re.findall(r"^src/\S+\s+(\d+)\s+(\d+)\s+\d+%", output, flags=re.MULTILINE)
    statements = sum(int(total) for total, _ in source)
    missed = sum(int(miss) for _, miss in source)
    coverage = round(100 * (statements - missed) / statements) if statements else None
    return counts, coverage


def main() -> int:
    """Run the gate and write every record of the phase."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--trailer", default="", help="extra text for the end of the commit message")
    parser.add_argument("--mermaid", default="", help="mermaid.min.js, to draw diagrams in the final PDF")
    parser.add_argument("--tag", default="", help="tag for a later update of a phase that is already closed")
    args = parser.parse_args()
    phase, date = args.phase, datetime.now(UTC).strftime("%Y-%m-%d")
    tag = args.tag or f"phase-{phase}-done"
    notes = (ROOT / "docs" / "phase_notes" / f"phase_{phase}.md").read_text()
    summary, _, body = notes.partition("\n")
    final = phase == PHASES[-1]  # the last phase closes the project and packs handoff/final

    command = [sys.executable, "scripts/run_phase.py", phase, "--upto"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    output = result.stdout + result.stderr
    print(output)
    if result.returncode != 0:
        print("Gate failed: nothing was recorded.")
        return 1

    counts, coverage = parse_gate(output)
    issues = [line[2:] for line in body.split("## Open issues")[-1].splitlines()
              if line.startswith("- ")]
    state = {"phase": phase, "status": "complete" if final else "passed",
             "git_tag": tag, "date": date,
             "test_counts": counts, "coverage": {"src_percent": coverage}, "open_issues": issues}
    docs, block = ROOT / "docs", f"\n## Phase {phase}, {date}: passed\n\n"
    (docs / "STATE.json").write_text(json.dumps(state, indent=2) + "\n")
    with (docs / "PROGRESS.md").open("a") as handle:
        handle.write(f"{block}{summary}\n{body.replace('## ', '### ')}")
    with (docs / "TESTING_LOG.md").open("a") as handle:
        handle.write(f"{block}```\n{output}```\n")

    # The documents quote the gate that was just recorded, so they are rebuilt before packaging.
    documents = [["scripts/build_docs.py"]]
    if final:
        documents.append(["scripts/export_pdf.py", *(["--mermaid", args.mermaid] if args.mermaid else [])])
    for script in documents:
        subprocess.run([sys.executable, *script], cwd=ROOT, check=True)

    folder = ROOT / "handoff" / ("final" if final else f"phase_{phase}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"PHASE_{phase}_REPORT.md").write_text(
        f"# Phase {phase} report: passed\n\n{summary}\n{body}\n## Real check output\n\n```\n{output}```\n"
    )
    (folder / f"PHASE_{phase}_MANUAL.md").write_text(
        f"# Phase {phase} manual\n\nNeeds Linux or macOS, Python 3.11 and make. Unzip, open a terminal in "
        f"the folder, then:\n\n    make setup\n    make phase-{phase}\n    make check-upto N={phase}\n\n"
        "`GATE PASSED` means lint, types, tests and validation scripts all succeeded. `GATE FAILED` "
        "lists each failing command.\n\n| Problem | Fix |\n|---|---|\n"
        "| `python3.11: not found` | Install Python 3.11, then run `make setup` |\n"
        "| `No module named ...` | Run `make setup` again |\n"
        f"| A phase after {phase} fails with no tests | Expected: it is not built yet |\n"
    )
    archive = folder / f"phase_{phase}_{date.replace('-', '')}.zip"
    digest = build(ROOT, archive)
    (folder / "EMAIL_DRAFT.txt").write_text(
        f"To: <RECIPIENT_PLACEHOLDER>\nSubject: [NS-Research] Phase {phase} passed: {summary}\n\n"
        f"Phase {phase} passed its gate. See PHASE_{phase}_REPORT.md for results and for the items "
        f"to verify by hand.\n\nAttachment: {archive.name}\nsha256={digest}\n"
    )
    git("add", "-A")
    git("commit", "-m", f"Phase {phase}: {summary}\n\n{args.trailer}".strip())
    git("tag", tag)
    print(f"{archive.name} size_bytes={archive.stat().st_size} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
