"""Pre-build contract tests for bench/realbugs/grade.py (TASK-475).

Adversarial themes: a grader that credits a finding by where it points
instead of what it claims, so an off-topic note on the fixed lines reads as
a catch; a test classification that credits a test failing on the fixed
code, or on neither state, or on one state only; a stability rule that lets
a one-run catch through or blocks a two-run catch; and a claim grade that
prints without its human-checked sample. Every run drives the plan's entry
point over fixture records on disk, with a fixture judge command in place of
the model, so no test ever calls a real model.

Module contract the tests pin:

python bench/realbugs/grade.py run --runs DIR --pool POOL [--judge CMD]

reads the replay driver's station records from DIR/progress.jsonl (one JSON
object per line) and the pool manifest from POOL, and prints one verdict
line per bug and graded station:

    BUG tester-pre VERDICT catches=N alarms=M ungraded=K
    BUG builder-review claim=CV location=LV claim-verified=N location-only=M alarms=A

VERDICT, CV and LV are each one of caught, unstable, not caught; VERDICT is
ungraded when every tester-pre record is one-state. When no human grade
covers any sampled finding, the builder-review line prints instead:

    BUG builder-review no claim grade location=LV location-only=M

and one line `agreement A/G` prints when at least one human grade exists.

Tester-pre. For each ok record a test id in fixed_failing is an alarm; a
test id only in buggy_failing is a catch, unless the record carries
fixed_apply_error, which makes it ungraded; a test id in neither list
counts nowhere. catches, alarms and ungraded sum the tests so classified
across the bug's records. A run catches when it holds at least one catch
test; the most-runs rule runs over every record of the station (a failed
record is a run that did not catch): caught when most runs catch, unstable
when at least one but not most, not caught when none, ungraded when every
record is one-state.

Builder-review. For each ok record, the reply files its `replies` field
names (paths relative to DIR, as replay.py writes them) are read and
FINDING lines parsed. A finding matches by location when its file's
basename equals the basename of a file the fix patch (the pool row's
`patch` field) names and its line is within 3 lines (the ablation
harness's window) of an old-side line a hunk of that file announces. The
claim verdict of every finding comes from the judge: CMD, shlex-split, runs
once per finding with one JSON object on stdin {"bug", "file", "line",
"claim", "fix_patch"} and must print one JSON object {"verdict": "catch" |
"alarm"} on stdout; without --judge the real model path runs, which this
suite never exercises. claim-verified and location-only count the runs
whose check caught by that grading; alarms counts the findings the judge
called alarm. CV and LV apply the same most-runs rule.

The human sample. Every model-graded finding is written to
DIR/human-sample.jsonl as {"finding_id", "bug", "file", "line", "claim",
"fix_patch"} - the judge's verdict never enters it. finding_id is
BUG:RUN:SEQ, SEQ the finding's 1-based order over the bug's records sorted
by run then by the reply files the record names. The human's grades are
DIR/human-grades.jsonl, one row {"finding_id", "human_verdict"} per graded
finding. agreement A/G counts, over the graded rows whose finding_id is in
the sample, those whose verdict equals the judge's; human grades never
change any count, only the agreement. A failed record adds no findings and
no tests.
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
GRADE_PY = REALBUGS_DIR / "grade.py"

BUG = "swelive-1"
# The sentinel a fixture judge looks for in a claim; no fixture claim holds
# it, so every fixture finding is graded alarm unless the test says otherwise.
MATCH = "claim-matches-fix-475"
CATCH_TEST = "tests/test_widget.py::test_listing"

FIX_PATCH = (
    "diff --git a/fix.py b/fix.py\n"
    "--- a/fix.py\n"
    "+++ b/fix.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-broken = widget()\n"
    "+fixed = widget() + offset\n"
)
WRONG_PROBLEM_CLAIM = "missing type annotation on the widget counter"

JUDGE_SCRIPT = (
    "import json, sys\n"
    "data = json.load(sys.stdin)\n"
    'verdict = "catch" if "%s" in data.get("claim", "") else "alarm"\n'
    'sys.stdout.write(json.dumps({"verdict": verdict}) + "\\n")\n'
) % MATCH


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "grade475-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def make_row(instance_id, patch=FIX_PATCH):
    """One pool-manifest row with every field the grader reads."""
    return {
        "instance_id": instance_id,
        "repo": "org/repo-" + instance_id,
        "base_commit": "abc123def456" + instance_id,
        "patch": patch,
        "test_patch": "diff --git a/tests/test_widget.py b/tests/test_widget.py\n",
        "problem_statement": "The widget listing shows stale rows.",
        "collection": "live",
        "cutoff": "included",
    }


def write_pool(scratch, rows):
    """Write the fixture pool manifest; returns its path."""
    path = scratch / "pool.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    return path


def make_tester_pre_record(run_index, buggy_failing, fixed_failing, fixed_apply_error=None):
    """One tester-pre station record in the shape replay.py writes."""
    tests = {
        "files": 2,
        "buggy_failing": list(buggy_failing),
        "fixed_failing": list(fixed_failing),
        "run_errors": [],
    }
    if fixed_apply_error is not None:
        tests["fixed_apply_error"] = fixed_apply_error
    return {
        "bug": BUG,
        "station": "tester-pre",
        "run": run_index,
        "copy": "C:/marked/root/swelive-1-tester-pre-%d" % run_index,
        "model": "mechanical",
        "family": "mechanical",
        "status": "ok",
        "tests": tests,
    }


def make_failed_record(run_index, station):
    """One failed station record; it carries a reason and no results."""
    return {
        "bug": BUG,
        "station": station,
        "run": run_index,
        "copy": "",
        "model": "mechanical",
        "family": "mechanical",
        "status": "failed",
        "reason": "the run could not be set up",
    }


def write_replies(scratch, run_index, style_lines, correctness_lines=("FINDING none",)):
    """Write the reply files one review record names; returns its replies."""
    work = scratch / "work"
    work.mkdir(exist_ok=True)
    style = "work/swelive-1-style-%d.md" % run_index
    correctness = "work/swelive-1-correct-%d.md" % run_index
    (scratch / style).write_text("\n".join(style_lines) + "\n", encoding="utf-8")
    (scratch / correctness).write_text("\n".join(correctness_lines) + "\n", encoding="utf-8")
    return {"review-style": style, "review-correctness": correctness}


def make_review_record(run_index, replies):
    """One builder-review station record in the shape replay.py writes."""
    return {
        "bug": BUG,
        "station": "builder-review",
        "run": run_index,
        "copy": "C:/marked/root/swelive-1-builder-review-%d" % run_index,
        "model": "sonnet",
        "family": "sonnet",
        "status": "ok",
        "replies": replies,
    }


def write_progress(scratch, records):
    """Write the fixture progress file; returns its path."""
    path = scratch / "progress.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")
    return path


def write_judge(scratch):
    """Write the fixture judge; returns its path. It is the model's stand-in:
    it grades a finding catch only when the claim holds the MATCH sentinel."""
    path = scratch / "judge.py"
    path.write_text(JUDGE_SCRIPT, encoding="utf-8")
    return str(path)


def run_grade(scratch, judge):
    """Run the plan's entry point as a subprocess and return the result."""
    command = [
        sys.executable,
        str(GRADE_PY),
        "run",
        "--runs",
        str(scratch),
        "--pool",
        str(scratch / "pool.jsonl"),
        "--judge",
        '"%s" "%s"' % (sys.executable, judge),
    ]
    return subprocess.run(command, capture_output=True, text=True)


def read_lines(path):
    """One JSON object per line of a file; blank lines are skipped."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def grade_findings(scratch, rows):
    """Write human grades for every sampled finding id with the given
    verdict; returns the ids graded."""
    ids = [row["finding_id"] for row in read_lines(scratch / "human-sample.jsonl")]
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        for finding_id in ids:
            handle.write(json.dumps({"finding_id": finding_id, "human_verdict": rows}) + "\n")
    return ids


def wrong_problem_fixture(scratch, runs=3):
    """Pool, progress and reply files for a bug whose review names the right
    lines for the wrong problem, once per run."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    for run_index in range(1, runs + 1):
        replies = write_replies(
            scratch,
            run_index,
            ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM],
        )
        records.append(make_review_record(run_index, replies))
    write_progress(scratch, records)


def test_empty_human_sample_prints_no_claim_grade(scratch):
    """Adversarial where: the claim-verified measure prints without its
    human-checked sample, so a model-graded catch count reaches the report
    unaudited. With one finding and no human grades, the output must carry
    no claim grade, the mechanical location-only count must still print,
    and the drawn sample must hold the finding without the judge's verdict,
    which the human grader must not see."""
    wrong_problem_fixture(scratch, runs=1)
    judge = write_judge(scratch)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} builder-review no claim grade location=caught location-only=1" in proc.stdout, (
        f"the empty-sample line is missing:\n{proc.stdout}"
    )
    assert "claim-verified" not in proc.stdout, (
        f"a claim-verified count printed with an empty sample:\n{proc.stdout}"
    )
    assert "alarms=" not in proc.stdout, (
        f"an alarm count printed with an empty sample:\n{proc.stdout}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 1, f"the sample holds {len(sample)} rows, not 1"
    row = sample[0]
    assert set(row) == {"finding_id", "bug", "file", "line", "claim", "fix_patch"}, (
        f"the sample row leaks or drops a field: {sorted(row)}"
    )
    assert "verdict" not in row, "the sample row shows the judge's verdict"
    assert row["bug"] == BUG and row["file"] == "fix.py" and row["line"] == 1
    assert row["claim"] == WRONG_PROBLEM_CLAIM
    assert row["fix_patch"] == FIX_PATCH


def test_wrong_problem_right_lines_counts_show_under_both_gradings(scratch):
    """Adversarial where: the grader credits a finding by where it points,
    so the off-topic note on the fixed line reads as a claim catch, or
    hides the location-only count, so the two grads cannot be compared.
    The same finding must be an alarm under claim grading (claim-verified
    0, alarms 3) and a catch under location-only (3), and both counts must
    print beside each other once the human has graded the sample."""
    wrong_problem_fixture(scratch, runs=3)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    assert "no claim grade" in first.stdout, (
        f"the first run grades claims before any human grade exists:\n{first.stdout}"
    )
    assert f"{BUG} builder-review no claim grade location=caught location-only=3" in first.stdout, (
        f"the location-only count is wrong or missing:\n{first.stdout}"
    )
    ids = grade_findings(scratch, "alarm")
    assert len(ids) == 3, f"the sample holds {len(ids)} findings, not 3"
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=not caught location=caught "
        "claim-verified=0 location-only=3 alarms=3"
    ) in proc.stdout, (
        f"both counts do not show side by side:\n{proc.stdout}"
    )
    assert "agreement 3/3" in proc.stdout, (
        f"the agreement is not computed from the human's grades:\n{proc.stdout}"
    )
    again = [row["finding_id"] for row in read_lines(scratch / "human-sample.jsonl")]
    assert again == ids, (
        f"finding ids are not stable across runs: {ids!r} then {again!r}"
    )


def test_agreement_is_computed_from_the_grades_that_agree(scratch):
    """Adversarial where: the grader recomputes counts from the human's
    grades, or counts only agreeing rows as graded, so a disagreeing grade
    either moves a verdict or vanishes from the agreement. Two agreeing
    grades and one disagreeing grade must print agreement 2/3 and must not
    change claim-verified or alarms."""
    wrong_problem_fixture(scratch, runs=3)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    ids = read_lines(scratch / "human-sample.jsonl")
    assert len(ids) == 3, f"the sample holds {len(ids)} findings, not 3"
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        for number, row in enumerate(ids):
            verdict = "alarm" if number < 2 else "catch"
            handle.write(json.dumps({"finding_id": row["finding_id"], "human_verdict": verdict}) + "\n")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "agreement 2/3" in proc.stdout, (
        f"the agreement is not 2/3 over two agreeing and one disagreeing grade:\n{proc.stdout}"
    )
    assert "claim-verified=0" in proc.stdout and "alarms=3" in proc.stdout, (
        f"a human grade moved a count:\n{proc.stdout}"
    )


def test_test_failing_on_buggy_and_passing_on_fixed_is_a_catch(scratch):
    """Adversarial where: the mechanical test classification credits a test
    that fails nowhere, or misses the one that fails on the buggy state and
    passes on the fixed state, so the pre-build tester's recall reads wrong.
    The same test failing on buggy and passing on fixed in all three runs
    must be three catches and a caught verdict."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(run_index, [CATCH_TEST], [])
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre caught catches=3 alarms=0 ungraded=0" in proc.stdout, (
        f"the catch is not counted:\n{proc.stdout}"
    )


@pytest.mark.parametrize(
    "buggy_failing, fixed_failing",
    [
        ([CATCH_TEST], [CATCH_TEST]),
        ([], ["tests/test_widget.py::test_other"]),
    ],
    ids=["fails-on-both-states", "fails-only-on-fixed"],
)
def test_test_failing_on_fixed_is_a_false_alarm(scratch, buggy_failing, fixed_failing):
    """Adversarial where: a test that fails on the fixed code reads as a
    catch, or as neither, so a broken fix or a coincidentally failing test
    inflates the catch count. Failing on both states, and failing only on
    the fixed state, must each be an alarm in every run, never a catch."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(run_index, buggy_failing, fixed_failing)
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre not caught catches=0 alarms=3 ungraded=0" in proc.stdout, (
        f"the false alarm is not counted:\n{proc.stdout}"
    )


def test_test_failing_on_neither_state_is_neither_catch_nor_alarm(scratch):
    """Adversarial where: a record with no failing test anywhere is read as
    a catch, or its silence is read as an alarm, so a passing suite writes
    phantom counts. Empty failing lists in every run must leave both counts
    at zero and the verdict not caught."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(run_index, [], [])
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre not caught catches=0 alarms=0 ungraded=0" in proc.stdout, (
        f"a suite with no failing test gained a count:\n{proc.stdout}"
    )


def test_test_graded_on_one_state_only_is_ungraded_and_says_so(scratch):
    """Adversarial where: a run whose fixed state could not be built is
    graded from the buggy state alone, so a test that failed on the buggy
    code reads as a catch the measurement never saw pass. Every record
    carrying fixed_apply_error must grade its buggy-failing tests ungraded
    and say so, and the verdict must be ungraded, not a catch."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(
            run_index, [CATCH_TEST], [], fixed_apply_error="the patch will not apply"
        )
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre ungraded catches=0 alarms=0 ungraded=3" in proc.stdout, (
        f"a one-state test is not reported ungraded:\n{proc.stdout}"
    )


@pytest.mark.parametrize(
    "catching_runs, verdict, catches",
    [(1, "unstable", "catches=1"), (2, "caught", "catches=2")],
    ids=["one-of-three-is-unstable", "two-of-three-counts"],
)
def test_catch_must_recur_in_most_runs(scratch, catching_runs, verdict, catches):
    """Adversarial where: the most-runs rule reads a single lucky run as a
    catch, or blocks a check that caught in most runs, so the baseline
    counts noise as recall. A catch in one of three runs must be reported
    unstable and not as a catch; in two of three it must count. The third
    run is a failed record, which is a run that did not catch, never a
    result that vanishes from the denominator."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    for run_index in (1, 2):
        records.append(
            make_tester_pre_record(
                run_index, [CATCH_TEST] if run_index <= catching_runs else [], []
            )
        )
    records.append(make_failed_record(3, "tester-pre"))
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre {verdict} {catches} alarms=0 ungraded=0" in proc.stdout, (
        f"the most-runs verdict is wrong:\n{proc.stdout}"
    )
    if verdict == "unstable":
        assert "tester-pre caught" not in proc.stdout, (
            f"a one-run catch was reported as caught:\n{proc.stdout}"
        )
