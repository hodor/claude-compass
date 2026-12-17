"""Pytest subtest outcomes are folded into their parent test's ablation status."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ablatelib  # noqa: E402
from tests.test_ablatelib import (  # noqa: E402
    BASE_CALC, FIXED_CALC, PYTEST_CMD, build_repo, count_worktrees, git,
)


@pytest.mark.parametrize("failure_first", [True, False])
def test_count_a_failed_verbose_subtest_as_a_failure_of_its_parent(failure_first):
    failed = "tests/test_calc.py::TestCalc::test_add SUBFAILED(a=2, b=3) [100%]"
    passed = "tests/test_calc.py::TestCalc::test_add SUBPASSED(a=2, b=0) [100%]"
    subtests = [failed, passed] if failure_first else [passed, failed]
    output = "\n".join([
        "============================= test session starts =============================",
        "collected 1 item",
        *subtests,
        "tests/test_calc.py::TestCalc::test_add PASSED [100%]",
        "===================== 1 failed, 1 passed in 0.02s ======================",
    ])

    assert ablatelib._test_ids(output) == {"TestCalc.test_add": "fail"}


def test_count_only_passed_subtests_and_a_passed_parent_as_passed():
    output = """tests/test_calc.py::TestCalc::test_add SUBPASSED(a=2, b=3) [100%]
tests/test_calc.py::TestCalc::test_add SUBPASSED[zero] (a=2, b=0) [100%]
tests/test_calc.py::TestCalc::test_add PASSED [100%]
===================== 1 passed, 2 subtests passed in 0.02s =====================
"""

    assert ablatelib._test_ids(output) == {"TestCalc.test_add": "ok"}


@pytest.mark.parametrize("description", ["", " [sub]", "(a=2, b=3)", " [sub] (a=2, b=3)"])
@pytest.mark.parametrize("progress", ["u,.", "uu."])
def test_count_a_failed_subtest_in_a_quiet_summary_as_a_failure_of_its_parent(
        description, progress):
    output = f"""{progress} [100%]
=========================== short test summary info ===========================
PASSED tests/test_calc.py::TestCalc::test_add
SUBFAILED{description} tests/test_calc.py::TestCalc::test_add - AssertionError: -1 != 5
===================== 1 failed, 1 passed in 0.02s ======================
"""

    assert ablatelib._test_ids(output) == {"TestCalc.test_add": "fail"}


def test_count_a_summary_subtest_failure_without_a_parent_result():
    output = """u. [100%]
=========================== short test summary info ===========================
SUBFAILED [sub] tests/test_calc.py::TestCalc::test_add - AssertionError: -1 != 5
===================== 1 failed, 1 passed in 0.02s ======================
"""

    assert ablatelib._test_ids(output) == {"TestCalc.test_add": "fail"}


def test_keep_subtest_failures_separate_from_other_tests_in_a_mixed_file():
    output = """tests/test_calc.py::TestCalc::test_add SUBFAILED [ 12%]
tests/test_calc.py::TestCalc::test_add SUBPASSED(a=2, b=0) [ 12%]
tests/test_calc.py::TestCalc::test_add PASSED (subtests failed) [ 12%]
tests/test_calc.py::TestOther::test_add SUBPASSED(a=2, b=0) [ 25%]
tests/test_calc.py::TestOther::test_add PASSED [ 25%]
tests/test_calc.py::test_passed PASSED [ 37%]
tests/test_calc.py::test_failed FAILED [ 50%]
tests/test_calc.py::test_error ERROR [ 62%]
tests/test_calc.py::test_skipped SKIPPED (unavailable) [ 75%]
tests/test_calc.py::test_xfail XFAIL (known issue) [ 87%]
tests/test_calc.py::test_xpass XPASS (known issue) [100%]
=========================== short test summary info ===========================
SUBFAILED [sub] tests/test_calc.py::TestCalc::test_add - AssertionError: -1 != 5
FAILED tests/test_calc.py::test_failed - AssertionError
ERROR tests/test_calc.py::test_error - RuntimeError
"""

    assert ablatelib._test_ids(output) == {
        "TestCalc.test_add": "fail",
        "TestOther.test_add": "ok",
        "test_passed": "ok",
        "test_failed": "fail",
        "test_error": "error",
        "test_skipped": "skipped",
        "test_xfail": "xfail",
        "test_xpass": "xpass",
    }


@pytest.mark.parametrize("output", [
    """tests/test_calc.py::test_add[negative :: value] SUBFAILED [ 50%]
tests/test_calc.py::test_add[negative :: value] PASSED [ 50%]
tests/test_calc.py::test_add[zero] SUBPASSED [100%]
tests/test_calc.py::test_add[zero] PASSED [100%]
""",
    """PASSED tests/test_calc.py::test_add[zero]
SUBFAILED [sub] tests/test_calc.py::test_add[negative :: value] - AssertionError
""",
])
def test_fold_parametrized_subtest_failures_into_the_bare_test_name(output):
    assert ablatelib._test_ids(output) == {"test_add": "fail"}


@pytest.mark.parametrize("status, expected", [
    ("PASSED", "ok"), ("FAILED", "fail"), ("ERROR", "error"),
    ("SKIPPED", "skipped"), ("XFAIL", "xfail"), ("XPASS", "xpass"),
])
@pytest.mark.parametrize("form", ["verbose", "summary"])
def test_preserve_plain_pytest_outcomes(status, expected, form):
    nodeid = "tests/test_calc.py::TestCalc::test_add"
    output = f"{nodeid} {status} [100%]" if form == "verbose" else f"{status} {nodeid}"

    assert ablatelib._test_ids(output) == {"TestCalc.test_add": expected}


def test_ignore_subtest_status_words_inside_failure_messages_and_parameter_ids():
    output = """tests/test_calc.py::test_message[SUBFAILED] PASSED [ 50%]
tests/test_calc.py::test_other FAILED [100%]
=========================== short test summary info ===========================
FAILED tests/test_calc.py::test_other - AssertionError: SUBFAILED tests/test_calc.py::test_message
"""

    assert ablatelib._test_ids(output) == {"test_message": "ok", "test_other": "fail"}


@pytest.mark.parametrize("verbosity", ["-v", "-q -rA"])
def test_report_a_test_as_flipped_when_reverting_code_breaks_its_unittest_subtests(
        tmp_path, verbosity):
    tests = """import unittest
from calc import add


class TestCalc(unittest.TestCase):
    def test_add(self):
        for a, b in ((2, 3), (2, 0)):
            with self.subTest(a=a, b=b):
                self.assertEqual(add(a, b), a + b)
"""
    repo, merge = build_repo(
        tmp_path, {"calc.py": BASE_CALC},
        {"calc.py": FIXED_CALC, "tests/test_calc.py": tests})

    result = ablatelib.ablate(repo, "TASK-402", PYTEST_CMD.replace("-v", verbosity))

    assert result == {
        "verdict": "PASS", "merge": merge, "flipped": ["TestCalc.test_add"],
        "unflipped": [], "baseline_red": [], "collection_errors": [],
        "unproven": [], "reason": None,
    }
    assert git(repo, "status", "--porcelain") == ""
    assert count_worktrees(repo) == 1
