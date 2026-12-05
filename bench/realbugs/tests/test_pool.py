"""Pre-build contract tests for bench/realbugs/pool.py (TASK-471).

Adversarial themes: a pool that drops subjects with the wrong filter, lets
duplicate issue ids or unmarked Verified rows pass, or guesses a cutoff for a
model the run names but the table lacks. Every test drives the CLI the plan
names, `python bench/realbugs/pool.py build --snapshot ... --out ...`, against
fixture snapshots on disk, so green certifies the public contract the replay
driver and grader parse, not an internal helper.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
POOL_PY = REALBUGS_DIR / "pool.py"
MODEL = "claude-sonnet-4-5"  # model named by each run; pool.py's cutoff table must carry this row

FIX_PATCH = (
    "diff --git a/fix.py b/fix.py\n"
    "--- a/fix.py\n"
    "+++ b/fix.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-old = broken()\n"
    "+new = fixed()\n"
)
TEST_PATCH = (
    "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
    "--- a/tests/test_fix.py\n"
    "+++ b/tests/test_fix.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-def test_none():\n"
    "+def test_catches_the_bug():\n"
)


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "pool471-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def make_row(instance_id, created_at="2099-01-01T00:00:00Z", **overrides):
    """One SWE-bench-shaped snapshot subject, with every field the pool reads."""
    row = {
        "instance_id": instance_id,
        "repo": "org/repo-" + instance_id,
        "base_commit": "abc123def456" + instance_id,
        "patch": FIX_PATCH,
        "test_patch": TEST_PATCH,
        "problem_statement": "Problem for " + instance_id,
        "created_at": created_at,
    }
    row.update(overrides)
    return row


def write_snapshot(scratch, dirname, files):
    """Write a snapshot directory; `files` is (filename, rows) pairs."""
    directory = scratch / dirname
    directory.mkdir()
    for filename, rows in files:
        path = directory / filename
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
    return directory


def run_build(snapshot=None, verified=None, model=MODEL, out=None):
    """Run the plan's entry point as a subprocess and return the result."""
    command = [sys.executable, str(POOL_PY), "build"]
    if snapshot is not None:
        command += ["--snapshot", str(snapshot)]
    if verified is not None:
        command += ["--verified", str(verified)]
    command += ["--model", model, "--out", str(out)]
    return subprocess.run(command, capture_output=True, text=True)


def read_manifest(out):
    """Parse the manifest, one JSON object per line."""
    rows = []
    with open(out, encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                rows.append(json.loads(stripped))
    return rows


def test_manifest_records_pinned_fields_for_kept_subjects(scratch):
    """Adversarial where: the manifest the grader parses loses a field, swaps
    the fix patch with the test patch, or drops the collection marker, so
    grading measures the wrong artifact."""
    live = write_snapshot(scratch, "live", [("live.jsonl", [make_row("swelive-1")])])
    verified = write_snapshot(
        scratch,
        "verified",
        [("verified.jsonl", [make_row("swebv-1", collection="verified")])],
    )
    out = scratch / "pool.jsonl"
    proc = run_build(snapshot=live, verified=verified, out=out)
    assert proc.returncode == 0, (
        f"build failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    rows = {row["instance_id"]: row for row in read_manifest(out)}
    assert set(rows) == {"swelive-1", "swebv-1"}
    live_row = rows["swelive-1"]
    assert live_row["repo"] == "org/repo-swelive-1"
    assert live_row["base_commit"] == "abc123def456swelive-1"
    assert live_row["patch"] == FIX_PATCH
    assert live_row["test_patch"] == TEST_PATCH
    assert live_row["problem_statement"] == "Problem for swelive-1"
    assert live_row["collection"] == "live"
    assert live_row["cutoff"] == "included"
    verified_row = rows["swebv-1"]
    assert verified_row["collection"] == "verified"
    assert verified_row["cutoff"] == "included"


@pytest.mark.parametrize(
    "missing",
    ["absent", "empty", "whitespace"],
    ids=["absent-key", "empty-string", "whitespace-only"],
)
def test_subject_without_test_patch_is_dropped(scratch, missing):
    """Adversarial where: the fixing-test filter catches only one way of
    having no test, so a subject with no fixing test reaches the replay
    driver and a run that can never be graded."""
    bad = make_row("swelive-bad")
    if missing == "absent":
        del bad["test_patch"]
    elif missing == "empty":
        bad["test_patch"] = ""
    else:
        bad["test_patch"] = " \n\t"
    live = write_snapshot(
        scratch, "live", [("live.jsonl", [bad, make_row("swelive-good")])]
    )
    out = scratch / "pool.jsonl"
    proc = run_build(snapshot=live, out=out)
    assert proc.returncode == 0, (
        f"build failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    ids = [row["instance_id"] for row in read_manifest(out)]
    assert ids == ["swelive-good"]


def test_issue_predating_model_cutoff_is_excluded_with_reason(scratch):
    """Adversarial where: the cutoff check keeps an issue the model may have
    memorized, or records the exclusion without its reason, so the baseline
    silently counts trained-on bugs."""
    old = make_row("swelive-old", created_at="2019-06-15T12:00:00Z")
    future = make_row("swelive-future", created_at="2099-01-01T00:00:00Z")
    live = write_snapshot(scratch, "live", [("live.jsonl", [old, future])])
    out = scratch / "pool.jsonl"
    proc = run_build(snapshot=live, out=out)
    assert proc.returncode == 0, (
        f"build failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    rows = {row["instance_id"]: row for row in read_manifest(out)}
    assert rows["swelive-future"]["cutoff"] == "included"
    excluded = rows["swelive-old"]
    assert excluded["cutoff"] == "excluded"
    reason = excluded.get("reason")
    assert isinstance(reason, str) and reason.strip(), (
        f"exclusion without a reason: {excluded!r}"
    )
    assert "cutoff" in reason.lower(), f"reason does not name the cutoff: {reason!r}"


def test_model_missing_from_cutoff_table_fails_build(scratch):
    """Adversarial where: the pool guesses a cutoff or falls back to another
    model when the run names one the table lacks, measuring a model the run
    never asked for."""
    live = write_snapshot(scratch, "live", [("live.jsonl", [make_row("swelive-1")])])
    out = scratch / "pool.jsonl"
    proc = run_build(snapshot=live, model="model-that-is-not-in-the-table", out=out)
    assert proc.returncode != 0, "build of a model the table lacks must fail, not guess"
    assert "model-that-is-not-in-the-table" in proc.stderr
    assert "cutoff" in proc.stderr.lower()


@pytest.mark.parametrize(
    "files",
    [
        [("a.jsonl", [make_row("swelive-dup"), make_row("swelive-dup")])],
        [
            ("a.jsonl", [make_row("swelive-dup")]),
            ("b.jsonl", [make_row("swelive-dup")]),
        ],
    ],
    ids=["same-file", "across-files"],
)
def test_duplicate_issue_ids_fail_build(scratch, files):
    """Adversarial where: duplicates are deduped silently or only within one
    file, so one issue is measured twice and inflates the baseline."""
    live = write_snapshot(scratch, "live", files)
    out = scratch / "pool.jsonl"
    proc = run_build(snapshot=live, out=out)
    assert proc.returncode != 0, "duplicate issue ids in a snapshot must fail the build"
    assert "duplicate" in proc.stderr.lower()


@pytest.mark.parametrize(
    "marker",
    ["absent", "wrong"],
    ids=["marker-absent", "marker-wrong-value"],
)
def test_verified_row_without_marker_fails_validation(scratch, marker):
    """Adversarial where: the Verified marker is not enforced, so an unmarked
    Verified bug is later reported as Live, and a report can show Verified
    without Live beside it."""
    good = make_row("swebv-good", collection="verified")
    bad = make_row("swebv-bad", collection="verified")
    if marker == "absent":
        del bad["collection"]
    else:
        bad["collection"] = "live"
    verified = write_snapshot(scratch, "verified", [("verified.jsonl", [good, bad])])
    out = scratch / "pool.jsonl"
    proc = run_build(verified=verified, out=out)
    assert proc.returncode != 0, (
        "a Verified row without its marker must fail validation"
    )
    assert "verified" in proc.stderr.lower()
