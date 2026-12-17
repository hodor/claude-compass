"""Adversarial tests for replay.py's rerun of one-state test failures.

The pre-build tester runs the existing suite once on the buggy copy and once
on the fixed copy. A test whose result changes from run to run then reads as
a catch or an alarm by chance. `_unstable_tests` reruns every test failing in
exactly one state, CONFIRM_RERUNS times in both states, and names each test
whose outcome a rerun does not reproduce. These tests replace `_run` with a
scripted pytest, so no real suite runs.

Contract pinned here:

- Only one-state failures rerun; tests failing in both states, `<run ...>`
  markers and crashed pytest-xdist worker ids (`gw0`) never do.
- A test that keeps its outcome in every rerun of both states is stable.
- A test whose outcome changes in any rerun of either state is unstable.
- A rerun batch that errors leaves its tests unstable, never stable.
- Node ids run in batches of at most TEST_ID_BATCH.
"""

import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parent.parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import replay  # noqa: E402

BUGGY = Path("buggy-copy")
FIXED = Path("fixed-copy")


@pytest.fixture
def scratch():
    path = Path(tempfile.gettempdir()) / ("replay-unstable-" + uuid.uuid4().hex)
    path.mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def scripted_pytest(monkeypatch, outcomes, calls=None, error_states=()):
    """Replace `_run` with a pytest whose failing ids come from `outcomes`.

    `outcomes[state]` is a list with one set of failing ids per rerun, used
    in call order for that state's copy; a state in `error_states` answers
    every call with exit code 2 and no output.
    """
    used = {BUGGY: 0, FIXED: 0}

    def run(argv, cwd, *, env=None, timeout=None):
        tree = Path(cwd)
        if calls is not None:
            calls.append((tree, list(argv)))
        if tree in error_states:
            return 2, ""
        ids = [item for item in argv if "::" in item]
        failing = outcomes[tree][used[tree]] & set(ids)
        used[tree] += 1
        out = "\n".join("FAILED %s - AssertionError" % item for item in sorted(failing))
        return (1 if failing else 0), out

    monkeypatch.setattr(replay, "_run", run)
    monkeypatch.setattr(replay, "_test_python", lambda copy: ["fake-python"])


def test_only_one_state_failures_rerun(monkeypatch):
    """Adversarial where: the rerun also runs tests failing in both states,
    run markers or crashed worker ids, which names no test and wastes a
    rerun of the whole suite. Only the buggy-only and the fixed-only test ids
    may reach pytest."""
    calls = []
    scripted_pytest(monkeypatch, {
        BUGGY: [{"t.py::catch"}] * 2,
        FIXED: [{"t.py::alarm"}] * 2,
    }, calls)
    buggy = ["t.py::catch", "t.py::both", "<run t.py exit 124>", "gw0"]
    fixed = ["t.py::alarm", "t.py::both", "gw1"]
    assert replay._unstable_tests(BUGGY, FIXED, buggy, fixed) == []
    ran = {item for _, argv in calls for item in argv if "::" in item or item.startswith("<") or item.startswith("gw")}
    assert ran == {"t.py::catch", "t.py::alarm"}, ran
    assert len(calls) == 2 * replay.CONFIRM_RERUNS, calls


def test_a_test_that_keeps_its_outcome_is_stable(monkeypatch):
    """Adversarial where: a catch that reproduces in every rerun is still
    called unstable, so every real catch is thrown away. A buggy-only
    failure that fails again on the buggy copy and passes again on the
    fixed copy in every rerun must be stable."""
    scripted_pytest(monkeypatch, {
        BUGGY: [{"t.py::catch"}] * replay.CONFIRM_RERUNS,
        FIXED: [set()] * replay.CONFIRM_RERUNS,
    })
    assert replay._unstable_tests(BUGGY, FIXED, ["t.py::catch"], []) == []


@pytest.mark.parametrize("state, reruns", [
    (BUGGY, [{"t.py::catch"}, set()]),
    (FIXED, [set(), {"t.py::catch"}]),
])
def test_a_test_whose_outcome_changes_in_any_rerun_is_unstable(monkeypatch, state, reruns):
    """Adversarial where: only the first rerun or only the buggy state is
    compared, so a test that flips in the second rerun, or flips on the
    fixed copy, still reads as a catch. A change in any rerun of either
    state must make the test unstable."""
    outcomes = {
        BUGGY: [{"t.py::catch"}] * replay.CONFIRM_RERUNS,
        FIXED: [set()] * replay.CONFIRM_RERUNS,
    }
    outcomes[state] = reruns
    scripted_pytest(monkeypatch, outcomes)
    assert replay._unstable_tests(BUGGY, FIXED, ["t.py::catch"], []) == ["t.py::catch"]


def test_a_fixed_only_failure_that_flips_is_unstable(monkeypatch):
    """Adversarial where: only buggy-only failures are checked, so a flaky
    alarm stays an alarm. A fixed-only failure that passes on the fixed copy
    in a rerun must be unstable, and a stable fixed-only failure beside it
    must not be."""
    scripted_pytest(monkeypatch, {
        BUGGY: [set()] * replay.CONFIRM_RERUNS,
        FIXED: [{"t.py::real"}, {"t.py::real", "t.py::flaky"}],
    })
    assert replay._unstable_tests(BUGGY, FIXED, [], ["t.py::flaky", "t.py::real"]) == ["t.py::flaky"]


def test_an_errored_rerun_leaves_its_tests_unstable(monkeypatch):
    """Adversarial where: an errored rerun reports no failure, so every test
    of the batch looks like it passed and a buggy-only failure is called
    unstable for the wrong reason, or a fixed-only failure reads as stable.
    A rerun that exits with an error code must leave each of its tests
    unstable."""
    scripted_pytest(monkeypatch, {
        BUGGY: [{"t.py::catch"}] * replay.CONFIRM_RERUNS,
        FIXED: [set()] * replay.CONFIRM_RERUNS,
    }, error_states=(FIXED,))
    assert replay._unstable_tests(BUGGY, FIXED, ["t.py::catch"], []) == ["t.py::catch"]


def test_failure_code_with_no_failure_reported_leaves_the_batch_unknown(monkeypatch):
    """Adversarial where: pytest exits 1 but prints no FAILED line (a
    collection problem), and the batch's tests read as passing. The batch's
    ids must be unknown."""
    monkeypatch.setattr(replay, "_run", lambda argv, cwd, *, env=None, timeout=None: (1, "collection trouble"))
    monkeypatch.setattr(replay, "_test_python", lambda copy: ["fake-python"])
    failing, unknown = replay._rerun_ids(BUGGY, ["t.py::a", "t.py::b"])
    assert failing == set() and unknown == {"t.py::a", "t.py::b"}


def test_node_ids_run_in_bounded_batches(monkeypatch):
    """Adversarial where: every one-state id goes into one pytest call, and
    a bug with many one-state failures passes Windows' command-line cap.
    No call may carry more than TEST_ID_BATCH ids, and every id must run."""
    ids = ["t.py::test_%03d" % index for index in range(replay.TEST_ID_BATCH * 2 + 3)]
    calls = []

    def run(argv, cwd, *, env=None, timeout=None):
        calls.append([item for item in argv if "::" in item])
        return 0, ""

    monkeypatch.setattr(replay, "_run", run)
    monkeypatch.setattr(replay, "_test_python", lambda copy: ["fake-python"])
    replay._rerun_ids(BUGGY, ids, test_workers=8)
    assert max(len(batch) for batch in calls) <= replay.TEST_ID_BATCH
    assert sorted(item for batch in calls for item in batch) == ids


def test_tester_pre_record_carries_the_unstable_list(scratch, monkeypatch):
    """Adversarial where: the rerun runs but its result never reaches the
    record, so the grader cannot leave unstable tests out. The record's
    tests must carry `unstable` with the ids the rerun named."""
    copy = scratch / "copy"
    (copy / "tests").mkdir(parents=True)
    (copy / "tests" / "test_a.py").write_text("", encoding="utf-8")
    fixed = scratch / "fixed"
    monkeypatch.setattr(replay, "_existing_test_files", lambda copy, patterns=None: ["tests/test_a.py"])
    monkeypatch.setattr(replay, "_fix_patch_text", lambda row: "patch")
    monkeypatch.setattr(replay, "_make_fixed", lambda copy, patch, subroot: (fixed, None))
    monkeypatch.setattr(replay, "_setup_python", lambda tree, install: None)
    monkeypatch.setattr(replay.sandbox, "record_manifest", lambda tree: {})
    monkeypatch.setattr(replay, "_run_tests", lambda tree, files, workers=1: {
        "failing": ["tests/test_a.py::flaky"] if tree == copy else [],
        "run_errors": [],
    })
    seen = []

    def unstable(buggy_tree, fixed_tree, buggy, fixed_failing, workers=1):
        seen.append((buggy_tree, fixed_tree, list(buggy), list(fixed_failing)))
        return ["tests/test_a.py::flaky"]

    monkeypatch.setattr(replay, "_unstable_tests", unstable)
    tests, _, _ = replay._tester_pre_tests(copy, {}, scratch)
    assert tests["unstable"] == ["tests/test_a.py::flaky"], tests
    assert seen == [(copy, fixed, ["tests/test_a.py::flaky"], [])], seen
