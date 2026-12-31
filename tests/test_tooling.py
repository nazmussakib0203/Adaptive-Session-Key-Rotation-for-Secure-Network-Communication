# Covers the tooling: seed files, pinned versions, phase gates and handoff packages.
import json
import re
import zipfile
from pathlib import Path

import close_phase
import make_handoff
import make_seeds
import pytest
import run_phase

pytestmark = pytest.mark.phase0
ROOT = Path(__file__).resolve().parents[1]


def read_seeds(name: str) -> list[int]:
    return [int(line) for line in (ROOT / "configs" / name).read_text().split()]


def test_seed_files_are_unique_disjoint_and_reproducible() -> None:
    tune, test = read_seeds("seeds_tune.txt"), read_seeds("seeds_test.txt")
    assert len(set(tune)) == len(tune) and len(set(test)) == len(test)
    assert not set(tune) & set(test)
    assert (tune, test) == make_seeds.generate(
        make_seeds.ROOT_ENTROPY, make_seeds.TUNE_COUNT, make_seeds.TEST_COUNT
    )


def test_every_dependency_is_pinned_exactly() -> None:
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    packages = [line for line in lines if line.strip() and not line.strip().startswith("#")]
    assert packages
    assert all(re.fullmatch(r"[A-Za-z0-9_.\-]+==\S+", line.strip()) for line in packages)


def test_cumulative_gate_covers_all_earlier_phases() -> None:
    assert "phase0 or phase1 or phase2" in run_phase.build_commands(2, upto=True)[2]
    assert "phase2" in run_phase.build_commands(2, upto=False)[2]


@pytest.mark.parametrize("phase", [-1, 13])
def test_unknown_phase_is_rejected(phase: int) -> None:
    with pytest.raises(ValueError):
        run_phase.build_commands(phase, upto=True)


def test_handoff_leaves_out_secrets_caches_and_large_files(tmp_path: Path) -> None:
    keep = ["README.md", "src/a.py"]
    drop = [".env", "server.pem", "my_KEY.txt", "secrets/x.txt", "api_token.json",
            ".git/config", ".venv/a.py", "src/__pycache__/a.pyc", "handoff/phase_0/old.zip"]
    for name in keep + drop:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    (tmp_path / "big.csv").write_bytes(b"0" * (make_handoff.MAX_FILE_BYTES + 1))
    (tmp_path / "link.md").symlink_to(tmp_path / ".env")
    target = tmp_path / "handoff" / "out.zip"
    make_handoff.build(tmp_path, target)
    assert sorted(zipfile.ZipFile(target).namelist()) == sorted(keep)


def test_state_file_has_the_required_fields() -> None:
    state = json.loads((ROOT / "docs" / "STATE.json").read_text())
    required = {"phase", "status", "git_tag", "date", "test_counts", "coverage", "open_issues"}
    assert required <= set(state)
    assert state["status"] in {"passed", "failed", "blocked", "complete"}


def test_gate_output_is_parsed_from_real_columns() -> None:
    output = "src/a.py   10   2   80%\nscripts/b.py   10   10   0%\n1 failed, 7 passed in 1s\n"
    assert close_phase.parse_gate(output) == ({"failed": 1, "passed": 7}, 80)
    assert close_phase.parse_gate("no code\n") == ({}, None)
