"""Parse Vitest evidence and judge frontend fix cycles."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from commands import test_checkpoint  # noqa: E402


VERBOSE_PASSING = """
 RUN  v2.1.9 /workspace/frontend

 ✓ src/frameCapture.test.js > frameCapture > captures a frame 3ms
 ✓ src/frameCapture.test.js > frameCapture > releases the stream 1ms
 ✓ src/components/Preview.test.tsx > Preview > renders the captured frame 12ms

 Test Files  2 passed (2)
      Tests  3 passed (3)
   Start at  10:12:42
   Duration  492ms (transform 48ms, setup 0ms, collect 62ms, tests 16ms)
"""

VERBOSE_MIXED = """
 RUN  v2.1.9 /workspace/frontend

 ❯ src/frameCapture.test.js (3 tests | 1 failed | 1 skipped) 9ms
   ✓ src/frameCapture.test.js > frameCapture > releases the stream 4ms
   × src/frameCapture.test.js > frameCapture > captures a frame 5ms
     → expected undefined to be defined
   ↓ src/frameCapture.test.js > frameCapture > captures audio
 ✓ src/preview.test.ts > Preview > renders the captured frame 3ms

 FAIL  src/frameCapture.test.js > frameCapture > captures a frame
AssertionError: expected undefined to be defined
 ❯ src/frameCapture.test.js:24:19

 Test Files  1 failed | 1 passed (2)
      Tests  1 failed | 2 passed | 1 skipped (4)
   Duration  510ms (transform 50ms, setup 0ms, collect 60ms, tests 12ms)
"""

DEFAULT_PASSING = """
 RUN  v2.1.9 /workspace/frontend

 ✓ src/a.test.js (4 tests) 12ms
 ✓ src/b.test.ts (3 tests) 5ms
 ↓ src/c.test.tsx (2 tests | 2 skipped)

 Test Files  2 passed | 1 skipped (3)
      Tests  7 passed | 2 skipped (9)
   Duration  480ms (transform 40ms, setup 0ms, collect 55ms, tests 17ms)
"""

DEFAULT_MIXED = """
 RUN  v2.1.9 /workspace/frontend

 ❯ src/a.test.js (4 tests | 1 failed | 1 skipped) 12ms
 ✓ src/b.test.ts (3 tests) 5ms
 ✓ src/c.test.tsx (2 tests) 8ms

 FAIL  src/a.test.js > suite > captures a frame
AssertionError: expected undefined to be defined
 ❯ src/a.test.js:24:19

 Test Files  1 failed | 2 passed (3)
      Tests  1 failed | 7 passed | 1 skipped (9)
   Duration  480ms (transform 40ms, setup 0ms, collect 55ms, tests 25ms)
"""

ANSI_MIXED = """
\x1b[1m\x1b[46m RUN \x1b[49m\x1b[22m v2.1.9 /workspace/frontend

 \x1b[32m✓\x1b[39m src/a.test.js\x1b[2m > \x1b[22msuite > passes \x1b[2m3ms\x1b[22m
 \x1b[31m×\x1b[39m src/a.test.js > suite > fails \x1b[2m5ms\x1b[22m
 \x1b[33m↓\x1b[39m src/a.test.js > suite > skips

\x1b[41m FAIL \x1b[49m src/a.test.js\x1b[2m > \x1b[22msuite > fails

\x1b[2m Test Files \x1b[22m \x1b[31m1 failed\x1b[39m (1)
\x1b[2m      Tests \x1b[22m \x1b[31m1 failed\x1b[39m | \x1b[32m1 passed\x1b[39m | \x1b[33m1 skipped\x1b[39m (3)
"""


@pytest.fixture
def run_cycle(tmp_path, monkeypatch, capsys):
    vault = tmp_path / "vault"
    monkeypatch.setattr(test_checkpoint.vaultlib, "find_vault_root", lambda: vault)
    evidence = tmp_path / "vitest.txt"
    log = vault.joinpath(*test_checkpoint.CHECKPOINTS_DIR, "TASK-79.cycles.jsonl")

    def invoke(text):
        evidence.write_text(text, encoding="utf-8")
        code = test_checkpoint.run(["cycle", "TASK-79", "--evidence", str(evidence)])
        captured = capsys.readouterr()
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        return code, captured.out, captured.err, rows

    return invoke


def test_parse_verbose_vitest_passes_with_the_file_and_all_suite_names():
    assert test_checkpoint._parse_run_evidence(VERBOSE_PASSING) == {
        (None, "src/frameCapture.test.js > frameCapture > captures a frame"): "ok",
        (None, "src/frameCapture.test.js > frameCapture > releases the stream"): "ok",
        (None, "src/components/Preview.test.tsx > Preview > renders the captured frame"): "ok",
    }


def test_parse_verbose_vitest_failures_and_skips_without_counting_file_headers_twice():
    assert test_checkpoint._parse_run_evidence(VERBOSE_MIXED) == {
        (None, "src/frameCapture.test.js > frameCapture > releases the stream"): "ok",
        (None, "src/frameCapture.test.js > frameCapture > captures a frame"): "fail",
        (None, "src/frameCapture.test.js > frameCapture > captures audio"): "skipped",
        (None, "src/preview.test.ts > Preview > renders the captured frame"): "ok",
    }


@pytest.mark.parametrize("marker", ["×", "❯", "FAIL"])
def test_parse_each_vitest_failure_marker_as_a_failed_test(marker):
    duration = "" if marker == "FAIL" else " 5ms"
    text = f" {marker} src/a.test.js > suite > name{duration}\n"
    assert test_checkpoint._parse_run_evidence(text) == {
        (None, "src/a.test.js > suite > name"): "fail",
    }


@pytest.mark.parametrize("duration", ["3ms", "12.50ms", "1.2s"])
def test_keep_vitest_test_ids_stable_when_timings_change(duration):
    text = f" ✓ src/a.test.js > suite > name {duration}\n"
    assert test_checkpoint._parse_run_evidence(text) == {
        (None, "src/a.test.js > suite > name"): "ok",
    }


def test_keep_identical_vitest_names_in_different_files_distinct():
    text = """
 × src/a.test.js > suite > name 5ms
 ✓ src/b.test.js > suite > name 3ms
"""
    assert test_checkpoint._parse_run_evidence(text) == {
        (None, "src/a.test.js > suite > name"): "fail",
        (None, "src/b.test.js > suite > name"): "ok",
    }


def test_keep_duration_text_in_a_failed_test_name_when_reading_failure_details():
    text = """
 × src/a.test.js > suite > finishes within 5ms 3ms
 FAIL  src/a.test.js > suite > finishes within 5ms
"""
    assert test_checkpoint._parse_run_evidence(text) == {
        (None, "src/a.test.js > suite > finishes within 5ms"): "fail",
    }


def test_keep_duration_text_in_a_skipped_test_name():
    text = " ↓ src/a.test.js > suite > finishes within 5ms\n"
    assert test_checkpoint._parse_run_evidence(text) == {
        (None, "src/a.test.js > suite > finishes within 5ms"): "skipped",
    }


def test_parse_default_vitest_results_using_only_reported_file_names():
    assert test_checkpoint._parse_run_evidence(DEFAULT_PASSING) == {
        (None, "src/a.test.js"): "ok",
        (None, "src/b.test.ts"): "ok",
        (None, "src/c.test.tsx"): "skipped",
    }


def test_parse_default_vitest_failures_using_only_reported_file_names():
    assert test_checkpoint._parse_run_evidence(DEFAULT_MIXED) == {
        (None, "src/a.test.js"): "fail",
        (None, "src/b.test.ts"): "ok",
        (None, "src/c.test.tsx"): "ok",
    }


def test_strip_ansi_codes_from_vitest_outcomes_and_test_names():
    assert test_checkpoint._parse_run_evidence(ANSI_MIXED) == {
        (None, "src/a.test.js > suite > passes"): "ok",
        (None, "src/a.test.js > suite > fails"): "fail",
        (None, "src/a.test.js > suite > skips"): "skipped",
    }


@pytest.mark.parametrize("text", [VERBOSE_PASSING, DEFAULT_PASSING], ids=["verbose", "default"])
def test_record_a_passing_vitest_run_as_a_neutral_cycle(run_cycle, text):
    code, out, err, rows = run_cycle(text)
    assert code == 0, err
    assert "cycle 0: neutral - fixed 0, new 0, still failing 0" in out
    assert "escalate: no" in out
    assert rows[0]["failing"] == []


def test_record_default_vitest_summary_counts_separately_from_file_failures(run_cycle):
    code, out, err, rows = run_cycle(DEFAULT_MIXED)
    assert code == 0, err
    assert "still failing 1" in out
    assert rows[0]["failing"] == [[None, "src/a.test.js"]]
    assert rows[0]["counts"] == {
        "files": {"failed": 1, "passed": 2, "skipped": 0, "total": 3},
        "tests": {"failed": 1, "passed": 7, "skipped": 1, "total": 9},
    }


def test_record_ansi_vitest_summary_counts_and_failure_names(run_cycle):
    code, out, err, rows = run_cycle(ANSI_MIXED)
    assert code == 0, err
    assert "still failing 1" in out
    assert rows[0]["failing"] == [[None, "src/a.test.js > suite > fails"]]
    assert rows[0]["counts"] == {
        "files": {"failed": 1, "passed": 0, "skipped": 0, "total": 1},
        "tests": {"failed": 1, "passed": 1, "skipped": 1, "total": 3},
    }


def test_judge_a_fixed_verbose_vitest_failure_as_helpful(run_cycle):
    code, _, err, rows = run_cycle(VERBOSE_MIXED)
    assert code == 0, err
    assert rows[0]["failing"] == [[None, "src/frameCapture.test.js > frameCapture > captures a frame"]]
    code, out, err, rows = run_cycle(VERBOSE_PASSING)
    assert code == 0, err
    assert "cycle 1: helpful - fixed 1, new 0, still failing 0" in out
    assert rows[1]["failing"] == []


def test_judge_a_fixed_default_vitest_file_as_helpful(run_cycle):
    code, _, err, _ = run_cycle(DEFAULT_MIXED)
    assert code == 0, err
    code, out, err, rows = run_cycle(DEFAULT_PASSING)
    assert code == 0, err
    assert "cycle 1: helpful - fixed 1, new 0, still failing 0" in out
    assert rows[1]["counts"]["tests"] == {
        "failed": 0, "passed": 7, "skipped": 2, "total": 9,
    }


@pytest.mark.parametrize("outcome", ["↓", ""])
def test_judge_a_skipped_or_missing_vitest_failure_as_harmful(run_cycle, outcome):
    code, _, err, _ = run_cycle(VERBOSE_MIXED)
    assert code == 0, err
    text = " ✓ src/preview.test.ts > Preview > renders the captured frame 3ms\n"
    if outcome:
        text += f" {outcome} src/frameCapture.test.js > frameCapture > captures a frame\n"
    code, out, err, rows = run_cycle(text)
    assert code == 0, err
    assert "cycle 1: harmful" in out
    assert "escalate: yes" in out
    assert rows[1]["verdict"] == "harmful"


def test_reject_an_empty_evidence_file_without_recording_a_cycle(run_cycle):
    code, out, err, rows = run_cycle("")
    assert code == 1
    assert out == ""
    assert "no test results found" in err
    assert rows == []


def test_preserve_pytest_and_unittest_status_keys_and_outcomes():
    text = """
tests/test_a.py::Suite::test_pass PASSED [ 25%]
tests/test_a.py::Suite::test_fail[first] FAILED [ 50%]
tests/test_a.py::Suite::test_fail[second] PASSED [ 75%]
tests/test_a.py::Suite::test_skip SKIPPED [100%]
test_error (tests.test_b.Other) ... ERROR
test_ok (tests.test_b.Other.test_ok) ... ok
"""
    assert test_checkpoint._parse_run_evidence(text) == {
        ("Suite", "test_pass"): "ok", (None, "test_pass"): "ok",
        ("Suite", "test_fail"): "fail", (None, "test_fail"): "fail",
        ("Suite", "test_skip"): "skipped", (None, "test_skip"): "skipped",
        ("Other", "test_error"): "error", (None, "test_error"): "error",
        ("Other", "test_ok"): "ok", (None, "test_ok"): "ok",
    }
