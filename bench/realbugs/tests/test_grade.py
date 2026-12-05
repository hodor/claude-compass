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


# ---------------------------------------------------------------- post-build
# The tests below were added by the post-build station: each targets a defect
# class only the implementation reveals, named in its docstring. The test_pin_
# names assert the implementation already holds against the attack; the rest
# document defects the implementation still carries and fail until the
# builder repairs them.

OUTSIDE_SENTINEL = "escaped-the-runs-dir-475"
FAILME = "judge-fails-this-475"


def write_failing_judge(scratch):
    """A fixture judge that refuses claims holding FAILME with exit code 1,
    so one finding gets no verdict while its neighbours grade normally."""
    path = scratch / "judge-fail.py"
    path.write_text(
        "import json, sys\n"
        "data = json.load(sys.stdin)\n"
        'if "%s" in data.get("claim", ""):\n'
        "    sys.exit(1)\n"
        'sys.stdout.write(json.dumps({"verdict": "alarm"}) + "\\n")\n' % FAILME,
        encoding="utf-8",
    )
    return str(path)


@pytest.mark.parametrize(
    "relative_factory",
    [
        lambda scratch: "../" + OUTSIDE_SENTINEL + ".md",
        lambda scratch: "work/../../" + OUTSIDE_SENTINEL + ".md",
        lambda scratch: str(scratch.parent / (OUTSIDE_SENTINEL + ".md")),
    ],
    ids=["dotdot", "dotdot-deep", "absolute-outside"],
)
def test_pin_reply_path_escaping_the_runs_dir_is_never_read(scratch, relative_factory):
    """Adversarial where: a reply path that walks out of the runs dir (or
    names a file outside it absolutely) is read anyway, so a finding planted
    outside the run folder grades as the station's own. Every escape vector
    must grade nothing: no finding, no location-only run, and an empty
    human sample."""
    write_pool(scratch, [make_row(BUG)])
    outside = scratch.parent / (OUTSIDE_SENTINEL + ".md")
    outside.write_text("FINDING fix.py:1: %s\n" % OUTSIDE_SENTINEL, encoding="utf-8")
    (scratch / "work").mkdir(exist_ok=True)
    (scratch / "work" / "none.md").write_text("", encoding="utf-8")
    records = [
        make_review_record(
            1, {"style": relative_factory(scratch), "correctness": "work/none.md"}
        )
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught location-only=0"
    ) in proc.stdout, (
        f"an escaped reply file was graded:\n{proc.stdout}"
    )
    assert read_lines(scratch / "human-sample.jsonl") == [], (
        f"the sample holds a finding read from outside the runs dir:\n{proc.stdout}"
    )


def test_pin_reply_path_through_a_junction_is_never_read(scratch):
    """Adversarial where: a reply path passes through a junction that
    points outside the runs dir; resolve() follows it, so the escape must
    still be refused. Skipped where the machine cannot make junctions."""
    write_pool(scratch, [make_row(BUG)])
    outside = scratch.parent / ("jtarget-" + uuid.uuid4().hex)
    outside.mkdir()
    (outside / "leak.md").write_text(
        "FINDING fix.py:1: %s\n" % OUTSIDE_SENTINEL, encoding="utf-8"
    )
    link = scratch / "work" / "jlink"
    link.parent.mkdir(parents=True, exist_ok=True)
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True,
        text=True,
    ).returncode == 0
    if not made:
        pytest.skip("this machine cannot make junctions")
    write_progress(scratch, [make_review_record(1, {"style": "work/jlink/leak.md"})])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught location-only=0"
    ) in proc.stdout, (
        f"a finding behind a junction was graded:\n{proc.stdout}"
    )
    assert read_lines(scratch / "human-sample.jsonl") == []


def test_reply_path_with_a_null_byte_is_skipped_not_fatal(scratch):
    """Adversarial where: one record carries a reply path holding a null
    byte; reading it raises ValueError, which the reader's OSError guard
    misses, so the whole grade run dies with exit code 2 and every other
    bug's verdicts are lost. An unreadable reply file must add nothing,
    exactly like a missing one: the run continues, the healthy records
    still grade, and the sample holds only the readable findings."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_review_record(
            1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM])
        ),
        make_review_record(2, {"style": "work/bad\x00name.md"}),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"one null-byte path aborted the grade run: "
        f"rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "embedded null" not in proc.stderr, (
        f"the null-byte path leaked out of the reply reader:\n{proc.stderr}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=unstable location-only=1"
    ) in proc.stdout, (
        f"the healthy record's finding was lost with the crash:\n{proc.stdout}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 1, (
        f"the sample holds {len(sample)} rows, not the one readable finding"
    )


def test_pin_wrong_and_right_problem_in_one_record_stay_separate(scratch):
    """Adversarial where: within one record the two gradings bleed into
    each other, so a wrong-problem finding on the fixed lines carries the
    record's claim verdict, or a right-problem finding on foreign lines
    carries the location verdict. The wrong-problem finding must inflate
    location-only only, and the right-problem finding claim-verified only."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    for run_index in (1, 2, 3):
        replies = write_replies(
            scratch,
            run_index,
            [
                "FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM,
                "FINDING fix.py:999: %s" % MATCH,
            ],
        )
        records.append(make_review_record(run_index, replies))
    write_progress(scratch, records)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    grade_findings(scratch, "catch")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=caught location=caught "
        "claim-verified=3 location-only=3 alarms=3"
    ) in proc.stdout, (
        f"the two gradings bled into each other:\n{proc.stdout}"
    )
    assert "agreement 3/6" in proc.stdout, (
        f"the wrong-problem findings' disagreeing grades vanished:\n{proc.stdout}"
    )


def test_pin_location_never_matches_a_new_file_with_no_old_lines(scratch):
    """Adversarial where: a finding on a file the fix creates counts as
    location-only even though no pre-fix line exists for it to point at.
    A new-file hunk announces no old lines, so the finding must grade by
    claim alone."""
    new_file_patch = (
        "diff --git a/new.py b/new.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/new.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+line one\n"
        "+line two\n"
    )
    write_pool(scratch, [make_row(BUG, patch=new_file_patch)])
    records = [
        make_review_record(
            1, write_replies(scratch, 1, ["FINDING new.py:1: %s" % WRONG_PROBLEM_CLAIM])
        )
    ]
    write_progress(scratch, records)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    grade_findings(scratch, "alarm")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=not caught location=not caught "
        "claim-verified=0 location-only=0 alarms=1"
    ) in proc.stdout, (
        f"a finding on a new file gained a location match:\n{proc.stdout}"
    )


def test_pin_location_matches_either_name_of_a_rename(scratch):
    """Adversarial where: a rename's second name drops out of the location
    match, so a finding that points at the renamed file under its new name
    never counts as location-only. Both sides of the rename must match."""
    rename_patch = (
        "diff --git a/old.py b/new.py\n"
        "similarity index 90%\n"
        "--- a/old.py\n"
        "+++ b/new.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-old line\n"
        "+new line\n"
    )
    write_pool(scratch, [make_row(BUG, patch=rename_patch)])
    replies = write_replies(
        scratch,
        1,
        [
            "FINDING old.py:1: %s" % WRONG_PROBLEM_CLAIM,
            "FINDING new.py:1: %s" % WRONG_PROBLEM_CLAIM,
        ],
    )
    write_progress(scratch, [make_review_record(1, replies)])
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    grade_findings(scratch, "alarm")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=not caught location=caught "
        "claim-verified=0 location-only=1 alarms=2"
    ) in proc.stdout, (
        f"one side of the rename lost its location match:\n{proc.stdout}"
    )


@pytest.mark.parametrize(
    "catching, empty",
    [(2, 2), (1, 1)],
    ids=["two-of-four-is-a-tie", "one-of-two-is-a-tie"],
)
def test_pin_most_runs_tie_is_unstable(scratch, catching, empty):
    """Adversarial where: the most-runs rule reads a tied vote as a catch,
    so half the runs agreeing counts as recall. A tie is not most: at least
    one catch but not a majority must report unstable, never caught."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    run_index = 1
    for _ in range(catching):
        records.append(make_tester_pre_record(run_index, [CATCH_TEST], []))
        run_index += 1
    for _ in range(empty):
        records.append(make_tester_pre_record(run_index, [], []))
        run_index += 1
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} tester-pre unstable catches={catching} alarms=0 ungraded=0"
    ) in proc.stdout, (
        f"a tied vote is not reported unstable:\n{proc.stdout}"
    )
    assert "tester-pre caught" not in proc.stdout, (
        f"a tied vote was reported as caught:\n{proc.stdout}"
    )


def test_pin_single_run_catch_is_most_runs(scratch):
    """Adversarial where: the most-runs rule refuses a lone record's catch
    (or credits a catch over zero runs), so a single-run station can never
    be caught. One record is its own majority: one catch in one run
    counts."""
    write_pool(scratch, [make_row(BUG)])
    write_progress(scratch, [make_tester_pre_record(1, [CATCH_TEST], [])])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre caught catches=1 alarms=0 ungraded=0" in proc.stdout, (
        f"a single-run catch is not its own majority:\n{proc.stdout}"
    )


def test_pin_review_failed_record_counts_in_the_denominator(scratch):
    """Adversarial where: a failed builder-review record drops out of the
    most-runs denominator, so one catch in one live run reads as caught.
    A failed record is a run that did not catch, exactly as in tester-pre."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_review_record(1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])),
        make_review_record(2, write_replies(scratch, 2, [])),
        make_failed_record(3, "builder-review"),
    ]
    write_progress(scratch, records)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    grade_findings(scratch, "catch")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=unstable location=unstable "
        "claim-verified=1 location-only=1 alarms=0"
    ) in proc.stdout, (
        f"the failed record left the denominator:\n{proc.stdout}"
    )


def test_pin_one_state_record_mixes_ungraded_into_the_count(scratch):
    """Adversarial where: a record whose fixed state never built feeds its
    buggy-failing tests into the catch count, or its record into the
    caught-runs majority, so one-state luck reads as recall. Its tests
    grade ungraded and its run still counts in the denominator."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(1, [CATCH_TEST], []),
        make_tester_pre_record(
            2, ["tests/test_widget.py::test_other"], [], fixed_apply_error="no apply"
        ),
        make_tester_pre_record(3, [], []),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre unstable catches=1 alarms=0 ungraded=1" in proc.stdout, (
        f"a one-state record moved the counts:\n{proc.stdout}"
    )


def test_zero_agreement_demotes_the_claim_grade(scratch):
    """Adversarial where: a claim grade prints as verified while the human
    sample disagrees with the judge on every finding, so a judge the sample
    says is unreliable keeps its unaudited claim counts. The plan requires
    a low agreement to demote the claim grade to location-only with the
    demotion printed; zero agreement is the clearest low."""
    wrong_problem_fixture(scratch, runs=3)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    grade_findings(scratch, "catch")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "agreement 0/3" in proc.stdout, (
        f"the zero agreement is not printed:\n{proc.stdout}"
    )
    assert "claim=" not in proc.stdout, (
        f"a zero-agreement sample still prints the claim grade:\n{proc.stdout}"
    )
    assert "demoted" in proc.stdout, (
        f"the demotion is not printed:\n{proc.stdout}"
    )


def test_bug_claim_counts_print_only_when_its_own_findings_are_graded(scratch):
    """Adversarial where: one bug's human grades unlock the claim counts of
    every other bug, so a bug whose sampled findings no human graded prints
    an audited-looking claim-verified count. A bug with no graded finding
    of its own must print no claim grade, whatever another bug's sample
    says."""
    bug2 = "swelive-2"
    write_pool(scratch, [make_row(BUG), make_row(bug2)])
    records = []
    for run_index in (1, 2, 3):
        records.append(
            make_review_record(
                run_index,
                write_replies(scratch, run_index, ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM]),
            )
        )
        other = make_review_record(
            run_index,
            write_replies(
                scratch, 10 + run_index, ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM]
            ),
        )
        other["bug"] = bug2
        records.append(other)
    write_progress(scratch, records)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    ids = [row["finding_id"] for row in read_lines(scratch / "human-sample.jsonl")]
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        for finding_id in ids:
            if finding_id.startswith(BUG + ":"):
                handle.write(
                    json.dumps({"finding_id": finding_id, "human_verdict": "alarm"}) + "\n"
                )
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} builder-review claim=not caught" in proc.stdout, (
        f"the graded bug lost its claim grade:\n{proc.stdout}"
    )
    assert (
        f"{bug2} builder-review no claim grade location=caught location-only=3"
    ) in proc.stdout, (
        f"a bug with no graded finding printed claim counts:\n{proc.stdout}"
    )


def test_judge_failed_findings_stay_out_of_the_human_sample(scratch):
    """Adversarial where: a finding the judge never graded enters the human
    sample anyway, so the human spends grades on rows the model never
    judged and the agreement counts those grades as disagreements with a
    verdict that does not exist. The sample must hold only model-graded
    findings; a no-verdict finding belongs in the stderr count, not the
    sample."""
    write_pool(scratch, [make_row(BUG)])
    replies = write_replies(
        scratch,
        1,
        [
            "FINDING fix.py:1: %s" % FAILME,
            "FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM,
        ],
    )
    write_progress(scratch, [make_review_record(1, replies)])
    proc = run_grade(scratch, write_failing_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 1, (
        f"the sample holds {len(sample)} rows, not the one model-graded finding"
    )
    assert sample[0]["claim"] == WRONG_PROBLEM_CLAIM, (
        f"the wrong finding survived into the sample: {sample[0]!r}"
    )
    assert "got no verdict" in proc.stderr, (
        f"the judge failure is not reported on stderr:\n{proc.stderr}"
    )


def test_pin_human_grades_unknown_invalid_and_duplicate_rows_do_not_move_counts(scratch):
    """Adversarial where: human-grades rows the sample does not hold, or
    verdicts outside catch and alarm, or duplicate rows for one id, change
    the agreement or the counts. Unknown ids and invalid verdicts must be
    ignored, a duplicate row's last valid verdict must win, and no count
    may move."""
    wrong_problem_fixture(scratch, runs=1)
    judge = write_judge(scratch)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 1
    finding_id = sample[0]["finding_id"]
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        handle.write(json.dumps({"finding_id": "unknown:9:9", "human_verdict": "catch"}) + "\n")
        handle.write(json.dumps({"finding_id": finding_id, "human_verdict": "maybe"}) + "\n")
        handle.write(json.dumps({"finding_id": finding_id, "human_verdict": "catch"}) + "\n")
        handle.write(json.dumps({"finding_id": finding_id, "human_verdict": "alarm"}) + "\n")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "agreement 1/1" in proc.stdout, (
        f"the agreement is not 1/1 over one valid final grade:\n{proc.stdout}"
    )
    assert (
        f"{BUG} builder-review claim=not caught location=caught "
        "claim-verified=0 location-only=1 alarms=1"
    ) in proc.stdout, (
        f"a stray human-grades row moved a count:\n{proc.stdout}"
    )
