# Covers the documentation: complete, linked, traceable and without placeholders.
# The four checks that read docs/final skip themselves when that folder is not in the checkout.
import re
from pathlib import Path

import build_docs
import check_docs
import pytest

pytestmark = pytest.mark.phase12
needs_docs = pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "docs" / "final").exists(),
                                reason="docs/final is not in this checkout")


@needs_docs
def test_all_documents_pass_the_quality_check(capsys):
    assert check_docs.main() == 0, capsys.readouterr().out


@pytest.mark.parametrize("text,problem", [
    ("[x](missing.md)", "broken link"), ("see `src/nothing.py`", "missing file"),
    ("`make nonsense`", "make target"), ("TODO later", "placeholder"),
    ("<!-- begin rq1 -->\n1\n<!-- end rq1 -->", "differs")])
def test_each_kind_of_problem_is_found(tmp_path, text, problem):
    path = tmp_path / "page.md"
    path.write_text(text)
    assert any(problem in found for found in check_docs.problems_in(path, {"setup"}))


@needs_docs
def test_a_changed_number_in_the_results_is_noticed():
    text = (build_docs.FINAL / "06_RESULTS.md").read_text()
    block = re.search(r"<!-- begin rq1 -->.*?<!-- end rq1 -->", text, flags=re.S).group(0)
    changed = text.replace(block, block.replace("18.8", "17.8"))
    assert changed != text and build_docs.render(changed) == text


@needs_docs
def test_every_calibrated_parameter_is_documented():
    table = (build_docs.FINAL / "04_CALIBRATION_TABLE.md").read_text()
    names = build_docs.Calibration.load().names()
    assert names and all(f"`{name}`" in table for name in names)


@needs_docs
def test_exploratory_work_is_labelled_and_untested_steps_are_listed():
    for name in ("00_OVERVIEW", "02_POLICIES", "06_RESULTS", "12_REPORT_DRAFT"):
        assert "xploratory" in (build_docs.FINAL / f"{name}.md").read_text(), name
    assert (build_docs.FINAL / "11_VM_DEPLOYMENT.md").read_text().count("UNTESTED") >= 8
