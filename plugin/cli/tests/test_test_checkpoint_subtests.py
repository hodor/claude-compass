"""Subtest outcomes in pytest evidence, as `test-checkpoint` reads them."""

from commands import test_checkpoint


def read_statuses(text):
    return test_checkpoint._tests_by_class_and_name(
        test_checkpoint._parse_run_evidence(text))


def test_a_failed_subtest_makes_its_test_fail_although_the_parent_line_reads_passed():
    text = (
        "tests/test_rows.py::RowTests::test_rows SUBFAILED [ 50%]\n"
        "tests/test_rows.py::RowTests::test_rows PASSED [100%]\n"
    )
    assert read_statuses(text) == {("RowTests", "test_rows"): "fail"}


def test_a_failed_subtest_in_the_short_summary_makes_its_test_fail():
    text = (
        "tests/test_rows.py::RowTests::test_rows PASSED [100%]\n"
        "SUBFAILED [row 2] tests/test_rows.py::RowTests::test_rows - AssertionError\n"
    )
    assert read_statuses(text) == {("RowTests", "test_rows"): "fail"}


def test_passed_subtests_leave_their_test_passed():
    text = (
        "tests/test_rows.py::RowTests::test_rows SUBPASSED [ 50%]\n"
        "tests/test_rows.py::RowTests::test_rows PASSED [100%]\n"
    )
    assert read_statuses(text) == {("RowTests", "test_rows"): "ok"}
