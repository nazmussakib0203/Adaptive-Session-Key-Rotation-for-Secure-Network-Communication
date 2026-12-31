# Covers run_all.py on a tiny grid, which has to finish in under a minute.
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rotation import analysis

pytestmark = pytest.mark.phase8
ROOT = Path(__file__).resolve().parents[1]


def test_tiny_grid_runs_and_can_be_analysed() -> None:
    started = time.monotonic()
    subprocess.run([sys.executable, "scripts/run_all.py", "--tiny", "--workers", "2"], cwd=ROOT, check=True)
    assert time.monotonic() - started < 60
    answers = analysis.main(ROOT / "results" / "tiny", draws=50)
    assert set(answers) == {"rq1", "rq2"}
    assert (ROOT / "results" / "tiny" / "figures" / "pareto.png").stat().st_size > 10_000
