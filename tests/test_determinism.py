# Covers reproducibility: the same seed gives the same output, and stored results do not drift.
import subprocess
import sys
from pathlib import Path

import list_tags
import pandas as pd
import pytest
from update_golden import GOLDEN, golden_runs

pytestmark = pytest.mark.phase9
ROOT = Path(__file__).resolve().parents[1]


def test_results_match_the_golden_file():
    stored = pd.read_csv(GOLDEN, keep_default_na=True)
    fresh = golden_runs()
    text = ["policy", "regime", "goal", "matched_to", "label"]
    numbers = [c for c in stored.columns if c not in text]
    pd.testing.assert_frame_equal(fresh[numbers], stored[numbers], check_dtype=False, rtol=1e-9)
    assert (fresh[["policy", "regime"]] == stored[["policy", "regime"]]).all(axis=None)


def test_a_new_process_gives_the_same_numbers():
    code = ("import sys; sys.path[:0] = ['src']; from rotation.runner import Job, run_job; "
            "print(run_job(Job('tre', 'hybrid', 1.0, 0.0, 5, overrides={'simulation.horizon_s': 86400.0})))")
    outputs = [subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, capture_output=True,
                              text=True, env={"PYTHONHASHSEED": seed}).stdout for seed in ("1", "2")]
    assert outputs[0] == outputs[1] and "mean_exposure_s" in outputs[0]


def test_tags_are_found_in_code_and_calibration(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "configs").mkdir()
    (tmp_path / "src" / "a.py").write_text(
        '"""Doc.\n\nREPORT: One\nsentence.\n"""\nX = 1  # SOURCE: [1] Eq. 2.\n')
    (tmp_path / "configs" / "calibration.yaml").write_text(
        'a:\n  x: {value: 1, unit: s, source: "ASSUMPTION: guess"}\n'
        '  y: {value: 2, unit: s, source: "[1]"}\n')
    found = {(t.kind, t.text) for t in list_tags.collect(tmp_path)}
    assert found == {("REPORT", "One sentence."), ("SOURCE", "[1] Eq. 2."),
                     ("ASSUMPTION", "a.x = 1. ASSUMPTION: guess")}
