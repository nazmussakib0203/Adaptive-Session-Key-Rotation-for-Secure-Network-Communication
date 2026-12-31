"""Generate the disjoint TUNE and TEST seed files.

Tuning may read only the TUNE file; reported results use only the TEST file.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
# ASSUMPTION: the root entropy is an arbitrary fixed constant; its value has no meaning.
ROOT_ENTROPY = 20261225
# ASSUMPTION: the counts trade run time against interval width. Revisit after timing the full grid,
# before any TEST seed has been used.
TUNE_COUNT = 30
TEST_COUNT = 100


def generate(entropy: int, tune: int, test: int) -> tuple[list[int], list[int]]:
    """Return two disjoint lists of unique 32-bit seeds derived from one SeedSequence."""
    seeds: list[int] = []
    # Draw extra words because 32-bit draws can repeat; keep the first occurrence of each.
    for word in np.random.SeedSequence(entropy).generate_state(2 * (tune + test) + 16):
        if int(word) not in seeds:
            seeds.append(int(word))
    return seeds[:tune], seeds[tune : tune + test]


def main() -> None:
    """Write configs/seeds_tune.txt and configs/seeds_test.txt."""
    tune, test = generate(ROOT_ENTROPY, TUNE_COUNT, TEST_COUNT)
    for name, seeds in (("seeds_tune", tune), ("seeds_test", test)):
        path = ROOT / "configs" / f"{name}.txt"
        path.write_text("\n".join(map(str, seeds)) + "\n")


if __name__ == "__main__":
    main()
