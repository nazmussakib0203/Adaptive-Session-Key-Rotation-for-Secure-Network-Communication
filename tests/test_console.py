# Covers the console: stepping, tagging of manual actions, refused moves, and that it uses the same simulator.
import importlib.util
import sys
from pathlib import Path

import pytest

from rotation.runner import Job, prepare

pytestmark = pytest.mark.phase10
PATH = Path(__file__).resolve().parents[1] / "app" / "demo.py"
spec = importlib.util.spec_from_file_location("demo", PATH)
demo = importlib.util.module_from_spec(spec)
sys.modules["demo"] = demo
spec.loader.exec_module(demo)
SHORT = {"simulation.horizon_s": 86400}


def job(policy="bbkr", influence=1.0, seed=2531595852):
    return Job(policy, "classical", influence, 300.0, seed, overrides=SHORT)


def test_advance_moves_time_by_the_requested_amount():
    run = demo.DemoRun(job())
    run.advance(600.0)
    assert run.now == 600.0
    assert len(run.rows) in (119, 120)
    run.advance(5.0)
    assert run.now == 605.0


def test_stepping_gives_the_same_result_as_the_grid_runner():
    run = demo.DemoRun(job())
    while not run.finished:
        run.advance(7000.0)
    run.advance(60.0)
    reference = prepare(job())
    reference.env.run()
    ends = [r.end for r in run.session.keys.rotations]
    assert ends == [r.end for r in reference.keys.rotations] and ends


def test_next_event_stops_at_an_event():
    run = demo.DemoRun(job())
    run.advance_to_event()
    assert len(run.events) >= 1 and run.events[-1]["time_s"] <= run.now
    while not run.finished:
        run.advance_to_event()
    assert run.now <= 86400 + 5


def test_manual_and_automatic_actions_are_tagged():
    run = demo.DemoRun(job())
    run.advance(60.0)
    run.manual = demo.ManualControl(True, "mimic", 0.5)
    run.advance(60.0)
    sources = [row["source"] for row in run.rows]
    assert set(sources[:11]) == {"automatic"} and set(sources[-10:]) == {"manual"}
    assert run.rows[-1]["action"] == "mimic"


def test_manual_action_beyond_the_budget_is_refused_and_shown():
    run = demo.DemoRun(job(), min_throughput=0.6)
    run.manual = demo.ManualControl(True, "mimic", 1.0)
    run.advance(60.0)
    assert not run.rows[-1]["allowed"]
    refused = [e for e in run.events if e["event"] == "action refused"]
    assert len(refused) == 1 and refused[0]["source"] == "manual"


def test_exposure_windows_match_the_session():
    run = demo.DemoRun(job())
    while not run.finished:
        run.advance(20000.0)
    run.advance(60.0)
    windows = run.exposure_windows()
    assert len(windows) == len(run.session.exposures) >= 1
    assert (windows.end_s >= windows.start_s).all()


def test_page_renders_and_buttons_work():
    from streamlit.testing.v1 import AppTest

    page = AppTest.from_file(str(PATH), default_timeout=60).run()
    assert not page.exception
    next(b for b in page.button if b.label == "Advance to next event").click()
    page.run()
    assert not page.exception
    page.toggle[0].set_value(True).run()
    assert not page.exception
    assert any("full grid" in c.value for c in page.caption)


def test_console_binds_to_localhost_only():
    assert "--server.address 127.0.0.1" in (PATH.parents[1] / "Makefile").read_text()
