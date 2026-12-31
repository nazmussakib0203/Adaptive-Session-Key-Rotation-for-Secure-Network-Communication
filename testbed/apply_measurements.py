"""Copy measured CPU times from measure.py into the `measured` section of calibration.yaml.

Only that section changes; it feeds the "measured_costs" sensitivity run, never the main results. The changed
lines are printed, and written only with --write.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def updated(text: str, summary: dict[str, dict[str, dict[str, dict[str, float]]]], note: str) -> str:
    """Return the YAML text with the four measured CPU times replaced; everything else is untouched."""
    for regime in ("classical", "hybrid"):
        for side in ("client", "gateway"):
            value = summary["regimes"][regime][f"{side}_cpu_s"]["median"]
            line = f'  {regime}_{side}_cpu_s: {{value: {value:.9f}, unit: s, source: "{note}"}}'
            text, count = re.subn(rf"(?m)^  {regime}_{side}_cpu_s: .*$", line, text)
            if count != 1:
                raise ValueError(f"expected exactly one entry for {regime}_{side}_cpu_s, found {count}")
    return text


def main() -> int:
    """Show or apply the change."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("--note", default="Measured on the VM testbed with testbed/measure.py, median")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    path = ROOT / "configs" / "calibration.yaml"
    before = path.read_text()
    after = updated(before, json.loads(args.summary.read_text()), args.note)
    for old, new in zip(before.splitlines(), after.splitlines(), strict=True):
        if old != new:
            print(f"- {old}\n+ {new}")
    if args.write:
        path.write_text(after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
