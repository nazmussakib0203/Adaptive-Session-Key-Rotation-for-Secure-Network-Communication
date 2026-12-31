# Covers the progress meter, the progress labels of run_jobs and the step names of the check gate.
import io
from os import terminal_size

import pandas as pd
import pytest
import run_phase

from rotation import progress
from rotation.progress import Progress, clock, number
from rotation.runner import Job, run_jobs

pytestmark = pytest.mark.phase7


class Terminal(io.StringIO):
    """A stream that claims to be a terminal."""

    def isatty(self) -> bool:
        return True


def test_durations_and_numbers_read_naturally() -> None:
    assert clock(59) == "0:59"
    assert clock(61) == "1:01"
    assert clock(3725) == "1:02:05"
    assert number(40) == "40" and number(2.5) == "2.5"


def test_a_log_gets_a_start_line_and_one_final_line() -> None:
    stream = io.StringIO()
    with Progress(3, "demo", stream=stream) as meter:
        for _ in range(3):
            meter.update()
    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("[demo] 0/3 runs (0%)")
    assert lines[1].startswith("[demo] 3/3 runs (100%)") and lines[1].endswith("done")
    assert "\r" not in stream.getvalue()


def test_a_log_is_not_flooded_between_the_start_and_the_end() -> None:
    stream = io.StringIO()
    with Progress(1000, "demo", log_every_s=3600, stream=stream) as meter:
        for _ in range(999):
            meter.update()
    assert len(stream.getvalue().splitlines()) == 2


def test_a_terminal_line_is_redrawn_in_place_and_ended_with_a_newline() -> None:
    stream = Terminal()
    with Progress(2, "demo", stream=stream) as meter:
        meter.update(2)
    text = stream.getvalue()
    assert text.startswith("\r[demo] 0/2") and "\r[demo] 2/2" in text
    assert text.endswith("\n") and text.count("\n") == 1


def test_a_narrow_terminal_keeps_the_time_left(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress.shutil, "get_terminal_size", lambda: terminal_size((60, 20)))
    stream = Terminal()
    meter = Progress(1000, "a rather long label", stream=stream)
    meter.set(10)
    meter.started -= 10
    meter.draw(force=True)
    last = stream.getvalue().split("\r")[-1].rstrip()
    assert "/min" not in last and "left" in last and len(last) <= 59


def test_a_job_without_work_does_not_divide_by_zero() -> None:
    stream = io.StringIO()
    with Progress(0, "empty", stream=stream):
        pass
    assert "100%" in stream.getvalue()


def test_labelled_runs_report_progress_and_give_the_same_table(capsys: pytest.CaptureFixture[str]) -> None:
    jobs = [Job("static", "classical", 0.0, 0.0, seed, overrides={"simulation.horizon_s": 3600.0})
            for seed in (1, 2, 3)]
    quiet = run_jobs(jobs, 1)
    assert capsys.readouterr().err == ""
    for workers in (1, 2):
        loud = run_jobs(jobs, workers, "demo")
        assert f"[demo, {workers} workers] 3/3 runs (100%)" in capsys.readouterr().err
        pd.testing.assert_frame_equal(quiet, loud)


@pytest.mark.parametrize("command,name", [
    (["py", "-m", "ruff", "check", "src"], "ruff check"),
    (["py", "-m", "mypy", "src"], "mypy"),
    (["py", "-m", "pytest", "-q"], "pytest"),
    (["py", "validation/validate_bbkr.py"], "validation/validate_bbkr.py"),
])
def test_gate_steps_are_named_by_what_they_run(command: list[str], name: str) -> None:
    assert run_phase.short(command) == name
