"""List every SOURCE, ASSUMPTION, SIMPLIFICATION and REPORT tag with its file and line.

The output feeds the limitations chapter and the report draft. Assumptions in calibration.yaml are included,
because that is where most of them live.
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("SOURCE", "ASSUMPTION", "SIMPLIFICATION", "REPORT")
PATTERN = re.compile(rf"\b({'|'.join(KINDS)})(?::\s*|\"|$)(.*)")


@dataclass(frozen=True)
class Tag:
    """One tag: its kind, where it stands and its text."""

    kind: str
    file: str
    line: int
    text: str


def scan_python(path: Path, root: Path) -> list[Tag]:
    """Find tags in comments and docstrings; text runs on until a blank line, a new tag or a quote."""
    lines = path.read_text().splitlines()
    tags = []
    for number, line in enumerate(lines):
        match = PATTERN.search(line)
        if not match:
            continue
        text = match.group(2)
        trailing = "#" in line and not line.strip().startswith("#")
        for following in lines[number + 1:]:
            stripped = following.strip().lstrip("# ")
            if trailing or '"""' in text or text.rstrip().endswith('"'):
                break
            if not stripped or PATTERN.search(following):
                break
            if not following.strip().startswith("#") and lines[number].strip().startswith("#"):
                break
            if stripped.startswith('"""'):
                break
            text += " " + stripped
        tags.append(Tag(match.group(1), str(path.relative_to(root)), number + 1,
                        text.split('"""')[0].strip()))
    return tags


def scan_calibration(path: Path, root: Path) -> list[Tag]:
    """Turn every calibration entry whose source says ASSUMPTION into a tag that names the parameter."""
    tags, section = [], ""
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if re.match(r"^\w+:", line):
            section = line.split(":")[0]
        match = re.match(r'^  (\w+): \{value: (.*?), unit: .*source: "(.*)"\}$', line)
        if match and "ASSUMPTION" in match.group(3):
            text = f"{section}.{match.group(1)} = {match.group(2)}. {match.group(3)}"
            tags.append(Tag("ASSUMPTION", str(path.relative_to(root)), number, text))
    return tags


def collect(root: Path = ROOT) -> list[Tag]:
    """Collect the tags of the whole project, in file order."""
    tags = [tag for path in sorted((root / "src").rglob("*.py")) for tag in scan_python(path, root)]
    return tags + scan_calibration(root / "configs" / "calibration.yaml", root)


def main() -> None:
    """Print the tags as Markdown tables, optionally only one kind."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=KINDS)
    chosen = parser.parse_args().kind
    tags = collect()
    for kind in KINDS if chosen is None else (chosen,):
        rows = [tag for tag in tags if tag.kind == kind]
        print(f"\n## {kind} ({len(rows)})\n\n| Where | Text |\n|---|---|")
        for tag in rows:
            print(f"| `{tag.file}:{tag.line}` | {tag.text.replace('|', '/')} |")


if __name__ == "__main__":
    main()
