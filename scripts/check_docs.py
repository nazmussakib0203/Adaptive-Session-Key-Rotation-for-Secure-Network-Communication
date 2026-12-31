"""Check docs/final: links, named files, make targets, generated numbers, tables and leftover placeholders.

Exits with 1 and lists every problem found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_docs  # noqa: E402

REQUIRED = ["00_OVERVIEW", "01_ARCHITECTURE", "02_POLICIES", "03_ADVERSARY_AND_COST_MODELS",
            "04_CALIBRATION_TABLE", "05_EXPERIMENT_GUIDE", "06_RESULTS", "07_VALIDATION_AND_TESTING",
            "08_LIMITATIONS_AND_THREATS_TO_VALIDITY", "09_USER_MANUAL", "10_DEVELOPER_GUIDE",
            "11_VM_DEPLOYMENT", "12_REPORT_DRAFT", "13_REFERENCES", "INDEX"]
# Paths that exist only after a command has run, or only on the reader's machine.
CREATED_LATER = ("results/testbed", "results/tiny")
TOP_FOLDERS = "src|configs|scripts|validation|tests|app|testbed|results|docs|inputs|handoff"
# Names such as RESULT_PROSE stood for passages to be written once the results were known.
PLACEHOLDER = re.compile(r"\b(TODO|TBD|FIXME|XXX|PLACEHOLDER)\b|lorem ipsum"
                         r"|(?-i:\b[A-Z\d]+_(?:PROSE|MAIN|RQ3|STATUS|LOAD)\b)", re.I)


def problems_in(path: Path, targets: set[str]) -> list[str]:
    """Return the problems of one document."""
    text = path.read_text()
    found = [f"placeholder: {m.group(0)}" for m in PLACEHOLDER.finditer(text)]
    for link in re.findall(r"\]\(([^)\s]+)\)", text):
        local = not link.startswith(("http://", "https://", "#"))
        if local and not (path.parent / link.split("#")[0]).exists():
            found.append(f"broken link: {link}")
    for name in re.findall(rf"(?<![\w/.])((?:{TOP_FOLDERS})/[\w./*-]*)", text):
        name = name.rstrip(".")
        if not name.startswith(CREATED_LATER) and not list(ROOT.glob(name.rstrip("/"))):
            found.append(f"missing file: {name}")
    for target in re.findall(r"(?:^|`)make ([\w-]+)", text, flags=re.M):
        if target not in targets and not target.startswith("phase-"):
            found.append(f"unknown make target: {target}")
    for name in re.findall(r"<!-- begin (\w+) -->", text):
        if name not in build_docs.BLOCKS:
            found.append(f"unknown block: {name}")
    if build_docs.render(text) != text:
        found.append("generated content differs from its source; run `make docs`")
    return found


def main() -> int:
    """Check every document and print the outcome."""
    targets = set(re.findall(r"^([\w-]+):", (ROOT / "Makefile").read_text(), flags=re.M))
    documents = [*sorted(build_docs.FINAL.glob("*.md")), ROOT / "README.md", ROOT / "docs" / "DEPLOY_VM.md"]
    present = {path.stem for path in documents}
    problems = [f"{name}.md is missing" for name in REQUIRED if name not in present]
    for path in documents:
        problems += [f"{path.name}: {problem}" for problem in problems_in(path, targets)]
    print("\n".join(problems) or f"{len(documents)} documents checked, no problems")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
