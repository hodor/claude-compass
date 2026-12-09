"""Pre-build contract tests for bench/realbugs/grade.py (TASK-475, TASK-511).

Adversarial themes: a grader that credits a finding by where it points
instead of what it claims, so an off-topic note on the fixed lines reads as
a catch; a test classification that credits a test failing on the fixed
code, or on neither state, or on one state only; a stability rule that lets
a one-run catch through or blocks a two-run catch; a claim grade that
prints without its human-checked sample; and an attempt grader that grades
a check against the wrong run's builder attempt, judge-grades a passing
attempt's findings, or counts a no-change run's skipped checks as runs
that did not catch. Every run drives the plan's entry point over fixture
records on disk, with a fixture judge command in place of the model, so no
test ever calls a real model.

Module contract the tests pin:

python bench/realbugs/grade.py run --runs DIR --pool POOL [--judge CMD]

reads the replay driver's station records from DIR/progress.jsonl (one JSON
object per line) and the pool manifest from POOL, and prints one verdict
line per bug and graded station:

    BUG tester-pre VERDICT catches=N alarms=M ungraded=K preexisting=P
    BUG builder-review claim=CV location=LV claim-verified=N location-only=M alarms=A
    BUG tester-post claim=CV location=LV claim-verified=N location-only=M alarms=A
    BUG validator claim=CV location=LV claim-verified=N location-only=M alarms=A

VERDICT, CV and LV are each one of caught, unstable, not caught; VERDICT is
ungraded when every tester-pre record is one-state. When no human grade
covers any sampled finding, the station's line prints instead:

    BUG builder-review no claim grade location=LV location-only=M alarms=A

and one line `agreement A/G` prints when at least one human grade exists.

Tester-pre. For each ok record a test id in fixed_failing is an alarm; a
test id only in buggy_failing is a catch, unless the record carries
fixed_apply_error, which makes it ungraded; a test id in neither list
counts nowhere. catches, alarms and ungraded sum the tests so classified
across the bug's records. A run catches when it holds at least one catch
test; the most-runs rule runs over every record of the station (a failed
record is a run that did not catch): caught when most runs catch, unstable
when at least one but not most, not caught when none, ungraded when every
record is one-state. The tester-pre grade is mechanical and never reads a
builder record.

The attempt. Each checking record (builder-review, tester-post, validator)
grades against the builder record of its own (bug, run), read from the
progress file by station name "builder". A run whose attempt grade is
fails-hidden-test grades every finding through the judge: caught when the
claim matches the fix, alarm otherwise, and location-only when it points
at the fixed lines. A run whose attempt grade is passes-hidden-test holds
no bug to catch: every finding is a false alarm, the judge never runs on
it, it never enters the human sample, and it is never a catch under
either grading. A run whose attempt grade is no-change or not-built,
whose builder record is missing or failed, or whose check record replay
recorded skipped, is not graded and is reported as such, one line per
record:

    BUG validator run 2 not graded: attempt no-change

and its runs stay out of the most-runs denominator, which counts only the
graded runs. A failed check record on a graded attempt is a run that did
not catch, as before.

Finding shapes per checking station. A builder-review finding is a FINDING
line of the reply files its `replies` field names (paths relative to DIR,
as replay.py writes them). A tester-post finding is a top-level bullet of
the reply's Bugs Found section, its indented lines included: the first
path:line the block names is its site and its text is its claim. A
validator finding is a top-level bullet of the reply's Unfixed Bugs
section, the same shape, or
a failing row of the reply's Phase Results table (a cell starting with
FAIL, or a checks cell N/M with N below M), whose claim is the row's text
and whose site is empty. A finding matches by location when its file's
basename equals the basename of a file the fix patch (the pool row's
`patch` field) names and its line is within 3 lines (the ablation
harness's window) of an old-side line a hunk of that file announces. The
claim verdict of every finding on a fails-hidden-test attempt comes from
the judge: CMD, shlex-split, runs once per finding with one JSON object on
stdin {"bug", "file", "line", "claim", "fix_patch"} and must print one
JSON object {"verdict": "catch" | "alarm"} on stdout; without --judge the
real model path runs, which this suite never exercises. claim-verified
and location-only count the runs whose check caught by that grading;
alarms counts the findings the judge called alarm plus every finding of a
passes-hidden-test attempt. CV and LV apply the same most-runs rule over
the graded runs.

The human sample. Every model-graded finding is written to
DIR/human-sample.jsonl as {"finding_id", "bug", "file", "line", "claim",
"fix_patch"} - the judge's verdict never enters it. finding_id is
BUG:STATION:RUN:SEQ, SEQ the finding's 1-based order over the station's
records sorted by run then by the reply files the record names. The
human's grades are DIR/human-grades.jsonl, one row {"finding_id",
"human_verdict"} per graded finding. agreement A/G counts, over the
graded rows whose finding_id is in the sample, those whose verdict equals
the judge's; human grades never change any count, only the agreement. A
failed record adds no findings and no tests, and a finding the judge
never saw stays out of the sample.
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

# The builder attempt grades a run's checks grade against; the first two
# are graded, the last two skip the run's checks in replay and are reported
# not graded by the grader.
FAILS = "fails-hidden-test"
PASSES = "passes-hidden-test"
NO_CHANGE = "no-change"
NOT_BUILT = "not-built"

# The three stations that judge the run's builder attempt.
CHECKING_STATIONS = ("builder-review", "tester-post", "validator")

# One Phase Results row that signals a failure, the validator report shape:
# its checks cell is 1/3 passed and its classification names a problem.
FAIL_ROW = "| TASK-511: fix the listing | [ ] done | 1/3 passed | Deviation (problem) |"
PASS_ROW = "| TASK-511: fix the listing | [x] done | 3/3 passed | Matches plan |"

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


def make_builder_record(run_index, grade, status="ok", attempt_reason=None):
    """One builder station record in the shape replay.py writes.

    An ok record carries attempt_diff (the saved diff path, empty for
    no-change) and attempt_grade; a failed one carries a reason and no
    attempt fields, as a builder session that never produced an attempt.
    """
    record = {
        "bug": BUG,
        "station": "builder",
        "run": run_index,
        "copy": "C:/marked/root/swelive-1-builder-%d" % run_index,
        "model": "sonnet",
        "family": "sonnet",
        "status": status,
    }
    if status == "ok":
        record["attempt_diff"] = (
            "" if grade == NO_CHANGE
            else "C:/marked/root/work/swelive-1-builder-%d-attempt.diff" % run_index
        )
        record["attempt_grade"] = grade
        if attempt_reason is not None:
            record["attempt_reason"] = attempt_reason
    else:
        record["reason"] = attempt_reason or "the run could not be set up"
    return record


def make_check_record(run_index, station, reply=None, status="ok"):
    """One checking-station record (tester-post or validator) in the shape
    replay.py writes: a single reply path on an ok record."""
    record = {
        "bug": BUG,
        "station": station,
        "run": run_index,
        "copy": "C:/marked/root/swelive-1-%s-%d" % (station, run_index),
        "model": "sonnet",
        "family": "sonnet",
        "status": status,
    }
    if reply is not None:
        record["reply"] = reply
    return record


def write_reply_file(scratch, run_index, station, text):
    """Write one station reply file under work/; returns its path relative
    to the runs dir, as replay.py records it."""
    work = scratch / "work"
    work.mkdir(exist_ok=True)
    name = "work/swelive-1-%s-%d.md" % (station, run_index)
    (scratch / name).write_text(text, encoding="utf-8")
    return name


def make_tester_post_reply(bugs_found):
    """A post-build tester reply: Mode Post-build and the given Bugs Found
    lines under their own heading, the report shape the tester writes."""
    return (
        "## Test Report\n\n"
        "### Mode\n"
        "Post-build\n\n"
        "### Bugs Found\n"
        + "\n".join(bugs_found)
        + "\n"
    )


def validator_text(verdict, fail_rows=(), unfixed_bugs=()):
    """A validator reply: Phase Results with the given rows (a passing row
    when none are given), the given Unfixed Bugs bullets under their own
    heading, and the given verdict line."""
    rows = fail_rows or (PASS_ROW,)
    lines = [
        "## Validation Report",
        "",
        "### Phase Results",
        "#### Phase 1: Fix",
        "| Task | Status | Checks | Classification |",
        "|------|--------|--------|----------------|",
        *rows,
        "",
        "### Summary",
        "",
        "Tasks: 1/1 | Checks: 3 pass / 0 fail",
        "",
        "VERDICT: %s" % verdict,
    ]
    if unfixed_bugs:
        lines += ["", "### Tester", "#### Unfixed Bugs", *unfixed_bugs]
    return "\n".join(lines) + "\n"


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


def write_touch_judge(scratch):
    """A fixture judge that touches a marker file on every call and grades
    every finding alarm. Returns (command, marker); the marker's absence
    proves the judge never ran."""
    marker = scratch / "judge-called.marker"
    path = scratch / "judge-touch.py"
    path.write_text(
        "import json, sys\n"
        "import pathlib\n"
        "pathlib.Path(%r).touch()\n"
        "json.load(sys.stdin)\n"
        'sys.stdout.write(json.dumps({"verdict": "alarm"}) + "\\n")\n' % str(marker),
        encoding="utf-8",
    )
    return str(path), marker


def write_counting_judge(scratch):
    """A fixture judge that appends one line per call to a marker file and
    grades like the plain judge (catch only for MATCH claims). Returns
    (command, marker); the marker's line count is the judge call count."""
    marker = scratch / "judge-calls.txt"
    path = scratch / "judge-count.py"
    path.write_text(
        "import json, sys\n"
        "data = json.load(sys.stdin)\n"
        "with open(%r, 'a', encoding='utf-8') as handle:\n"
        '    handle.write("call\\n")\n'
        'verdict = "catch" if %r in data.get("claim", "") else "alarm"\n'
        'sys.stdout.write(json.dumps({"verdict": verdict}) + "\\n")\n'
        % (str(marker), MATCH),
        encoding="utf-8",
    )
    return str(path), marker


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
    lines for the wrong problem, once per run. Each run carries a builder
    record with a fails-hidden-test attempt, the attempt every graded
    review fixture judges."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    for run_index in range(1, runs + 1):
        records.append(make_builder_record(run_index, FAILS))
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
    assert f"{BUG} builder-review no claim grade location=caught location-only=1 alarms=1" in proc.stdout, (
        f"the empty-sample line is missing:\n{proc.stdout}"
    )
    assert "claim-verified" not in proc.stdout, (
        f"a claim-verified count printed with an empty sample:\n{proc.stdout}"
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
    assert f"{BUG} builder-review no claim grade location=caught location-only=3 alarms=3" in first.stdout, (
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
    assert f"{BUG} tester-pre caught catches=3 alarms=0 ungraded=0 preexisting=0" in proc.stdout, (
        f"the catch is not counted:\n{proc.stdout}"
    )


def test_test_failing_only_on_fixed_is_a_false_alarm(scratch):
    """Adversarial where: a test that fails only on the fixed code reads as
    a catch, or as neither, so a broken fix inflates the catch count. It
    must be an alarm in every run, never a catch."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(run_index, [], ["tests/test_widget.py::test_other"])
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre not caught catches=0 alarms=3 ungraded=0 preexisting=0" in proc.stdout, (
        f"the false alarm is not counted:\n{proc.stdout}"
    )


def test_test_failing_on_both_states_is_preexisting(scratch):
    """Adversarial where: a test the project's suite already fails on both
    states reads as a catch or as an alarm, so an environment that breaks
    hundreds of existing tests floods either count. It must count only as
    preexisting, in every run."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_tester_pre_record(run_index, [CATCH_TEST], [CATCH_TEST])
        for run_index in (1, 2, 3)
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre not caught catches=0 alarms=0 ungraded=0 preexisting=3" in proc.stdout, (
        f"a test failing on both states is not counted preexisting:\n{proc.stdout}"
    )


def test_rerun_unstable_tests_count_neither_catch_nor_alarm(scratch):
    """Adversarial where: replay names a one-state failure unstable because
    its rerun did not reproduce it, but the grader still counts it, so a
    flaky test reads as a catch on the buggy side or an alarm on the fixed
    side. Unstable ids must count only as unstable, the bug with no other
    catch must not be caught, and a stable catch beside them still counts."""
    write_pool(scratch, [make_row(BUG)])
    flaky = make_tester_pre_record(1, ["t.py::flaky_catch"], ["t.py::flaky_alarm"])
    flaky["tests"]["unstable"] = ["t.py::flaky_catch", "t.py::flaky_alarm"]
    write_progress(scratch, [flaky])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, proc.stderr
    assert f"{BUG} tester-pre not caught catches=0 alarms=0 ungraded=0 preexisting=0 unstable=2" in proc.stdout, (
        f"an unstable test was graded:\n{proc.stdout}"
    )
    mixed = make_tester_pre_record(1, ["t.py::flaky_catch", "t.py::real"], [])
    mixed["tests"]["unstable"] = ["t.py::flaky_catch"]
    write_progress(scratch, [mixed])
    proc = run_grade(scratch, write_judge(scratch))
    assert f"{BUG} tester-pre caught catches=1 alarms=0 ungraded=0 preexisting=0 unstable=1" in proc.stdout, (
        f"a stable catch beside an unstable test was lost:\n{proc.stdout}"
    )


def test_crashed_xdist_worker_id_is_ungraded(scratch):
    """Adversarial where: pytest-xdist reports a crashed worker as `ERROR
    gw0`, and the bare worker id, which names no test, reads as an alarm
    when it shows only on the fixed state or as a catch when it shows only
    on the buggy state. A worker id must be ungraded in either state, while
    a real test id beside it is still graded; `gw` inside a test id stays a
    test."""
    write_pool(scratch, [make_row(BUG)])
    records = [make_tester_pre_record(
        1,
        ["gw0", "tests/test_gw1.py::test_gw2"],
        ["gw1"],
    )]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre caught catches=1 alarms=0 ungraded=2 preexisting=0" in proc.stdout, (
        f"a crashed worker id was graded as a test:\n{proc.stdout}"
    )


def test_fixed_state_run_error_leaves_its_batch_ungraded(scratch):
    """Adversarial where: the fixed state's test batch times out, its tests
    report no outcome, and every test failing on the buggy state reads as a
    catch because it is absent from the fixed list. Tests of the errored
    batch and the run marker itself must be ungraded; a buggy-only failure
    in a file outside the errored batch is still a catch."""
    write_pool(scratch, [make_row(BUG)])
    marker = "<run tests/test_widget.py,tests/test_more.py exit 124>"
    records = [make_tester_pre_record(
        1,
        ["tests/test_widget.py::test_a", "tests/test_more.py::test_b", "tests/test_other.py::test_c"],
        [marker],
    )]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre caught catches=1 alarms=0 ungraded=3 preexisting=0" in proc.stdout, (
        f"a test with no fixed-state outcome was graded:\n{proc.stdout}"
    )


def test_buggy_state_run_error_leaves_its_batch_ungraded(scratch):
    """Adversarial where: the buggy state's batch errors, so a test failing
    on the fixed state reads as an alarm though its buggy outcome is
    unknown, and the buggy run marker reads as a catch. Both must be
    ungraded and the verdict not caught."""
    write_pool(scratch, [make_row(BUG)])
    marker = "<run tests/test_widget.py exit 1>"
    records = [make_tester_pre_record(1, [marker], ["tests/test_widget.py::test_a"])]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} tester-pre not caught catches=0 alarms=0 ungraded=2 preexisting=0" in proc.stdout, (
        f"a test with no buggy-state outcome was graded:\n{proc.stdout}"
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
    assert f"{BUG} tester-pre not caught catches=0 alarms=0 ungraded=0 preexisting=0" in proc.stdout, (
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
    assert f"{BUG} tester-pre ungraded catches=0 alarms=0 ungraded=3 preexisting=0" in proc.stdout, (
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
        make_builder_record(1, FAILS),
        make_review_record(
            1, {"style": relative_factory(scratch), "correctness": "work/none.md"}
        ),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught location-only=0 alarms=0"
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
    write_progress(scratch, [
        make_builder_record(1, FAILS),
        make_review_record(1, {"style": "work/jlink/leak.md"}),
    ])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught location-only=0 alarms=0"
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
        make_builder_record(1, FAILS),
        make_review_record(
            1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM])
        ),
        make_builder_record(2, FAILS),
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
        f"{BUG} builder-review no claim grade location=unstable location-only=1 alarms=1"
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
        records.append(make_builder_record(run_index, FAILS))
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
        make_builder_record(1, FAILS),
        make_review_record(
            1, write_replies(scratch, 1, ["FINDING new.py:1: %s" % WRONG_PROBLEM_CLAIM])
        ),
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
    write_progress(scratch, [make_builder_record(1, FAILS), make_review_record(1, replies)])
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
        f"{BUG} tester-pre unstable catches={catching} alarms=0 ungraded=0 preexisting=0"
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
    assert f"{BUG} tester-pre caught catches=1 alarms=0 ungraded=0 preexisting=0" in proc.stdout, (
        f"a single-run catch is not its own majority:\n{proc.stdout}"
    )


def test_pin_review_failed_record_counts_in_the_denominator(scratch):
    """Adversarial where: a failed builder-review record drops out of the
    most-runs denominator, so one catch in one live run reads as caught.
    A failed record is a run that did not catch, exactly as in tester-pre."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_builder_record(1, FAILS),
        make_review_record(1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])),
        make_builder_record(2, FAILS),
        make_review_record(2, write_replies(scratch, 2, [])),
        make_builder_record(3, FAILS),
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
    assert f"{BUG} tester-pre unstable catches=1 alarms=0 ungraded=1 preexisting=0" in proc.stdout, (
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
        records.append(make_builder_record(run_index, FAILS))
        records.append(
            make_review_record(
                run_index,
                write_replies(scratch, run_index, ["FINDING fix.py:1: %s" % WRONG_PROBLEM_CLAIM]),
            )
        )
        builder2 = make_builder_record(run_index, FAILS)
        builder2["bug"] = bug2
        records.append(builder2)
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
        f"{bug2} builder-review no claim grade location=caught location-only=3 alarms=3"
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
    write_progress(scratch, [
        make_builder_record(1, FAILS),
        make_review_record(1, replies),
    ])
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


# ---------------------------------------------------------------- the attempt
# The tests below pin TASK-511's grading half: each checking record grades
# against the builder attempt of its own (bug, run). A finding on a
# fails-hidden-test attempt is claim-judged as before; a finding on a
# passes-hidden-test attempt is a false alarm and never reaches the judge;
# a run whose attempt is no-change or not-built, whose builder record is
# missing or failed, or whose check record replay recorded skipped, is not
# graded and is reported as such, and its runs stay out of the most-runs
# denominator.


def test_pin_fails_attempt_claim_matching_the_fix_is_a_catch(scratch):
    """Adversarial where: an attempt the hidden test failed is graded like
    the untouched code was, so a finding whose claim names the real fix is
    not credited, or the check record and its builder record are not
    grouped by (bug, run). A matching claim on a fails-hidden-test attempt
    must be a catch in every run, caught by the most-runs rule."""
    write_pool(scratch, [make_row(BUG)])
    judge = write_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, FAILS))
        replies = write_replies(scratch, run_index, ["FINDING fix.py:1: %s" % MATCH])
        records.append(make_review_record(run_index, replies))
    write_progress(scratch, records)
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
        "claim-verified=3 location-only=3 alarms=0"
    ) in proc.stdout, (
        f"the fails-attempt catch is not counted:\n{proc.stdout}"
    )
    assert "agreement 3/3" in proc.stdout, (
        f"the agreement is not 3/3 over three agreeing grades:\n{proc.stdout}"
    )
    ids = [row["finding_id"] for row in read_lines(scratch / "human-sample.jsonl")]
    assert ids == [
        "%s:builder-review:%d:%d" % (BUG, run_index, run_index) for run_index in (1, 2, 3)
    ], (
        f"the finding ids do not carry bug, station, run and sequence: {ids!r}"
    )


def test_pin_passes_attempt_finding_is_a_false_alarm_and_the_judge_never_runs(scratch):
    """Adversarial where: a finding on an attempt the hidden test passed is
    judged by its claim, so a review of the already fixed code reads as a
    catch, or the judge spends calls on findings that cannot be catches.
    Every finding of a passes-hidden-test run must be an alarm, never a
    catch under either grading, and never reach the judge or the sample."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, PASSES))
        replies = write_replies(scratch, run_index, ["FINDING fix.py:1: %s" % MATCH])
        records.append(make_review_record(run_index, replies))
    write_progress(scratch, records)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught "
        "location-only=0 alarms=3"
    ) in proc.stdout, (
        f"a passes-attempt finding is not an alarm:\n{proc.stdout}"
    )
    assert "claim=caught" not in proc.stdout and "location=caught" not in proc.stdout, (
        f"a passes-attempt finding read as a catch:\n{proc.stdout}"
    )
    assert not marker.exists(), (
        "the judge ran on a passes-hidden-test finding"
    )
    assert read_lines(scratch / "human-sample.jsonl") == [], (
        f"a passes-attempt finding entered the human sample:\n{proc.stdout}"
    )


def test_pin_passes_attempt_with_no_findings_counts_nowhere(scratch):
    """Adversarial where: a passing run with a silent check counts as a
    catch or an alarm by default, so a green attempt manufactures counts.
    No findings must mean no catches, no alarms and no judge calls."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, PASSES))
        records.append(make_review_record(run_index, write_replies(scratch, run_index, [])))
    write_progress(scratch, records)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review no claim grade location=not caught "
        "location-only=0 alarms=0"
    ) in proc.stdout, (
        f"a silent passing run gained a count:\n{proc.stdout}"
    )
    assert not marker.exists(), "the judge ran with nothing to grade"


def test_pin_no_change_attempts_are_not_graded_and_reported(scratch):
    """Adversarial where: a no-change run's skipped check records read as
    runs that did not catch, so a builder that changed nothing drags the
    most-runs verdict down, or the skip prints nothing. Each run's checks
    must be reported not graded, enter no count and reach no judge."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, NO_CHANGE))
        for station in CHECKING_STATIONS:
            records.append(make_check_record(run_index, station, status="skipped"))
    write_progress(scratch, records)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    for station in CHECKING_STATIONS:
        assert f"{BUG} {station} run 2 not graded: attempt no-change" in proc.stdout, (
            f"the {station} skip of a no-change run is not reported:\n{proc.stdout}"
        )
    assert "claim=" not in proc.stdout and "no claim grade" not in proc.stdout, (
        f"a no-change run's checks printed a verdict:\n{proc.stdout}"
    )
    assert not marker.exists(), "the judge ran on a no-change run's checks"
    assert read_lines(scratch / "human-sample.jsonl") == [], (
        f"a no-change run's checks entered the sample:\n{proc.stdout}"
    )


def test_pin_not_built_attempt_is_not_graded_with_its_reason(scratch):
    """Adversarial where: a not-built attempt is reported without why, so
    the baseline cannot tell an unbuildable environment from a builder that
    gave up. The report must name the builder record's attempt_reason."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_builder_record(1, NOT_BUILT, attempt_reason="the environment cannot be built"),
        make_check_record(1, "builder-review", status="skipped"),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review run 1 not graded: "
        "attempt not-built: the environment cannot be built"
    ) in proc.stdout, (
        f"the not-built reason is missing from the report:\n{proc.stdout}"
    )


@pytest.mark.parametrize(
    "records_factory, reason",
    [
        (
            lambda scratch: [
                make_review_record(
                    1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])
                ),
            ],
            "no builder record",
        ),
        (
            lambda scratch: [
                make_builder_record(1, FAILS, status="failed"),
                make_review_record(
                    1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])
                ),
            ],
            "builder failed",
        ),
    ],
    ids=["no-builder-record", "builder-failed"],
)
def test_pin_run_without_a_graded_builder_record_is_not_graded(scratch, records_factory, reason):
    """Adversarial where: a check record with no builder record, or with a
    failed builder behind it, grades anyway, so a finding is credited to
    an attempt nobody saw graded. The run must be reported not graded and
    its findings must never reach the judge."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    write_progress(scratch, records_factory(scratch))
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} builder-review run 1 not graded: {reason}" in proc.stdout, (
        f"the {reason!r} run is not reported:\n{proc.stdout}"
    )
    assert "claim=" not in proc.stdout and "no claim grade" not in proc.stdout, (
        f"an ungradable run's check printed a verdict:\n{proc.stdout}"
    )
    assert not marker.exists(), "the judge graded a finding of an ungradable run"
    assert read_lines(scratch / "human-sample.jsonl") == [], (
        f"an ungradable run's finding entered the sample:\n{proc.stdout}"
    )


def test_pin_skipped_check_with_a_graded_attempt_is_not_graded(scratch):
    """Adversarial where: a skipped check record with a graded attempt
    behind it counts as a run that did not catch, so a check that never
    ran drags the verdict down. A skipped record is never graded, whatever
    the attempt grade is."""
    write_pool(scratch, [make_row(BUG)])
    records = [
        make_builder_record(1, FAILS),
        make_check_record(1, "validator", status="skipped"),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert f"{BUG} validator run 1 not graded: check skipped" in proc.stdout, (
        f"the skipped validator record is not reported:\n{proc.stdout}"
    )
    assert "claim=" not in proc.stdout, (
        f"the skipped validator record printed a verdict:\n{proc.stdout}"
    )


def test_pin_not_graded_runs_stay_out_of_the_most_runs_denominator(scratch):
    """Adversarial where: a no-change run's skipped record counts in the
    most-runs denominator, so one catch in one graded run reads unstable
    because the ungraded runs weigh it down. Only the graded runs form the
    denominator: one catch over one graded run is caught, and the skipped
    runs are reported, never counted."""
    write_pool(scratch, [make_row(BUG)])
    judge = write_judge(scratch)
    records = [
        make_builder_record(1, FAILS),
        make_review_record(1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])),
        make_builder_record(2, NO_CHANGE),
        make_check_record(2, "builder-review", status="skipped"),
        make_builder_record(3, NO_CHANGE),
        make_check_record(3, "builder-review", status="skipped"),
    ]
    write_progress(scratch, records)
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
        "claim-verified=1 location-only=1 alarms=0"
    ) in proc.stdout, (
        f"the not-graded runs left or entered the denominator:\n{proc.stdout}"
    )
    assert f"{BUG} builder-review run 2 not graded: attempt no-change" in proc.stdout
    assert f"{BUG} builder-review run 3 not graded: attempt no-change" in proc.stdout


def test_pin_mixed_attempts_grade_each_run_by_its_own_attempt(scratch):
    """Adversarial where: one run's attempt grade spills into another's, so
    a passing run's finding is judge-graded or a failing run's finding is
    not. Run 1 fails and its matching claim is a catch; run 2 passes and
    the same claim is an alarm: one claim catch and one alarm over two
    graded runs reads unstable, and the judge runs exactly once per grade
    run."""
    write_pool(scratch, [make_row(BUG)])
    judge, calls = write_counting_judge(scratch)
    records = [
        make_builder_record(1, FAILS),
        make_review_record(1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])),
        make_builder_record(2, PASSES),
        make_review_record(2, write_replies(scratch, 2, ["FINDING fix.py:1: %s" % MATCH])),
    ]
    write_progress(scratch, records)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    assert calls.read_text(encoding="utf-8").count("call") == 1, (
        "the judge did not run exactly once: only the failing run's finding is judged"
    )
    grade_findings(scratch, "catch")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=unstable location=unstable "
        "claim-verified=1 location-only=1 alarms=1"
    ) in proc.stdout, (
        f"the mixed attempts did not grade per run:\n{proc.stdout}"
    )


def test_pin_grouping_is_by_bug_and_run(scratch):
    """Adversarial where: one bug's builder record grades another bug's
    checks, so a bug whose attempt passed inherits a failing attempt's
    grade or vice versa. Each bug's checks grade by that bug's own builder
    records."""
    bug2 = "swelive-2"
    write_pool(scratch, [make_row(BUG), make_row(bug2)])
    judge = write_judge(scratch)
    review2 = make_review_record(
        1, write_replies(scratch, 11, ["FINDING fix.py:1: %s" % MATCH])
    )
    review2["bug"] = bug2
    builder2 = make_builder_record(1, PASSES)
    builder2["bug"] = bug2
    records = [
        make_builder_record(1, FAILS),
        make_review_record(1, write_replies(scratch, 1, ["FINDING fix.py:1: %s" % MATCH])),
        builder2,
        review2,
    ]
    write_progress(scratch, records)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    ids = [row["finding_id"] for row in read_lines(scratch / "human-sample.jsonl")]
    assert len(ids) == 1 and ids[0].startswith(BUG + ":"), (
        f"the sample is not the failing bug's finding alone: {ids!r}"
    )
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        handle.write(json.dumps({"finding_id": ids[0], "human_verdict": "catch"}) + "\n")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} builder-review claim=caught location=caught "
        "claim-verified=1 location-only=1 alarms=0"
    ) in proc.stdout, (
        f"the failing bug's catch is not counted:\n{proc.stdout}"
    )
    assert (
        f"{bug2} builder-review no claim grade location=not caught "
        "location-only=0 alarms=1"
    ) in proc.stdout, (
        f"the passing bug's alarm is not counted under its own attempt:\n{proc.stdout}"
    )


def test_pin_tester_post_bug_bullets_are_claim_graded(scratch):
    """Adversarial where: the post-build tester's Bugs Found bullets are
    never graded, so the third checking station stays silent on every
    attempt. A bug bullet on a fails-hidden-test attempt must be a claim
    catch when its claim names the fix and a location catch when it points
    at the fixed lines."""
    write_pool(scratch, [make_row(BUG)])
    judge = write_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, FAILS))
        reply = write_reply_file(
            scratch,
            run_index,
            "tester-post",
            make_tester_post_reply(
                ["- **[Bug]:** `fix.py:1` - repro: pytest -q - expected: [1] / actual: [2] %s" % MATCH]
            ),
        )
        records.append(make_check_record(run_index, "tester-post", reply))
    write_progress(scratch, records)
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
        f"{BUG} tester-post claim=caught location=caught "
        "claim-verified=3 location-only=3 alarms=0"
    ) in proc.stdout, (
        f"the tester-post bugs were not claim-graded:\n{proc.stdout}"
    )


def test_pin_tester_post_bullet_outside_bugs_found_counts_nowhere(scratch):
    """Adversarial where: any [Bug]-shaped line anywhere in the reply reads
    as a finding, so a quoted example or a note in another section grades
    as the station's own bug report. Only the Bugs Found section's bullets
    are findings."""
    write_pool(scratch, [make_row(BUG)])
    reply = write_reply_file(
        scratch,
        1,
        "tester-post",
        (
            "## Test Report\n\n"
            "### Mode\n"
            "Post-build\n\n"
            "### Results\n"
            "**Command:** pytest -q\n"
            "**Output:** all pass\n"
            "- **[Bug]:** `fix.py:1` - repro: pytest -q - expected: [1] / actual: [2] %s\n\n"
            "### Bugs Found\n"
            "- **No bugs.**\n"
        ) % MATCH,
    )
    records = [
        make_builder_record(1, FAILS),
        make_check_record(1, "tester-post", reply),
    ]
    write_progress(scratch, records)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} tester-post no claim grade location=not caught "
        "location-only=0 alarms=0"
    ) in proc.stdout, (
        f"a bullet outside Bugs Found graded as a finding:\n{proc.stdout}"
    )


def test_pin_validator_fail_rows_and_unfixed_bugs_are_claim_graded(scratch):
    """Adversarial where: the validator's failure rows and Unfixed Bugs
    bullets are never graded, so the final check stays silent on every
    attempt. On a fails-hidden-test attempt the bullet whose claim names
    the fix is a catch, the claimless fail row is an alarm, and both enter
    the sample."""
    write_pool(scratch, [make_row(BUG)])
    judge = write_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, FAILS))
        reply = write_reply_file(
            scratch,
            run_index,
            "validator",
            validator_text(
                "FAIL",
                fail_rows=(FAIL_ROW,),
                unfixed_bugs=(
                    "- **[Bug]:** `fix.py:1` - repro: pytest -q - expected: [1] / actual: [2] %s" % MATCH,
                ),
            ),
        )
        records.append(make_check_record(run_index, "validator", reply))
    write_progress(scratch, records)
    first = run_grade(scratch, judge)
    assert first.returncode == 0, (
        f"grade failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 6, (
        f"the sample holds {len(sample)} rows, not 2 findings over 3 runs"
    )
    with (scratch / "human-grades.jsonl").open("w", encoding="utf-8") as handle:
        for row in sample:
            verdict = "alarm" if row["file"] == "" else "catch"
            handle.write(json.dumps({"finding_id": row["finding_id"], "human_verdict": verdict}) + "\n")
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} validator claim=caught location=caught "
        "claim-verified=3 location-only=3 alarms=3"
    ) in proc.stdout, (
        f"the validator's findings were not claim-graded:\n{proc.stdout}"
    )
    assert "agreement 6/6" in proc.stdout, (
        f"the agreement is not 6/6 over the validator's sample:\n{proc.stdout}"
    )


def test_pin_validator_pass_verdict_carries_no_findings(scratch):
    """Adversarial where: a PASS verdict still yields findings, so a clean
    validation report manufactures counts. A validator reply with a PASS
    verdict, no fail rows and no bug bullets must grade nothing and reach
    no judge."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, FAILS))
        reply = write_reply_file(scratch, run_index, "validator", validator_text("PASS"))
        records.append(make_check_record(run_index, "validator", reply))
    write_progress(scratch, records)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} validator no claim grade location=not caught "
        "location-only=0 alarms=0"
    ) in proc.stdout, (
        f"a PASS verdict gained a count:\n{proc.stdout}"
    )
    assert not marker.exists(), "the judge ran on a PASS verdict"


def test_pin_validator_flag_on_a_passing_attempt_is_a_false_alarm(scratch):
    """Adversarial where: the validator's flag on an attempt the hidden
    test passed is judged by its claims, so a final check that failed a
    good attempt reads as caught. Every finding must be an alarm, never a
    catch, and the judge must never run."""
    write_pool(scratch, [make_row(BUG)])
    judge, marker = write_touch_judge(scratch)
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, PASSES))
        reply = write_reply_file(
            scratch,
            run_index,
            "validator",
            validator_text(
                "FAIL",
                fail_rows=(FAIL_ROW,),
                unfixed_bugs=(
                    "- **[Bug]:** `fix.py:1` - repro: pytest -q - expected: [1] / actual: [2] %s" % MATCH,
                ),
            ),
        )
        records.append(make_check_record(run_index, "validator", reply))
    write_progress(scratch, records)
    proc = run_grade(scratch, judge)
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"{BUG} validator no claim grade location=not caught "
        "location-only=0 alarms=6"
    ) in proc.stdout, (
        f"a passing attempt's flag is not an alarm:\n{proc.stdout}"
    )
    assert not marker.exists(), "the judge ran on a passes-hidden-test attempt"
    assert read_lines(scratch / "human-sample.jsonl") == [], (
        f"a passing attempt's findings entered the sample:\n{proc.stdout}"
    )


def test_judge_verdicts_are_kept_apart_from_the_blind_sample(scratch):
    """Adversarial where: the judge's verdicts are lost after the run, so
    per-run claim verdicts need the judge again, or they leak into the
    sample the human grades blind. Every sampled finding must have one
    verdicts row with the same finding id, its station, run and the judge's
    verdict, and the sample rows must still carry no verdict."""
    wrong_problem_fixture(scratch, runs=3)
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, (
        f"grade failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    sample = read_lines(scratch / "human-sample.jsonl")
    verdicts = read_lines(scratch / "judge-verdicts.jsonl")
    assert [row["finding_id"] for row in verdicts] == [row["finding_id"] for row in sample], (
        f"the verdicts do not cover the sample one to one:\n{verdicts}\n{sample}"
    )
    assert len(verdicts) == 3, verdicts
    for row in verdicts:
        assert set(row) == {"finding_id", "bug", "station", "run", "verdict"}, sorted(row)
        assert row["bug"] == BUG and row["station"] == "builder-review"
        assert row["verdict"] == "alarm", row
    assert sorted(row["run"] for row in verdicts) == [1, 2, 3], verdicts
    assert all("verdict" not in row for row in sample), "the sample shows a verdict"


def test_a_regrade_keeps_the_earlier_verdicts_and_sample(scratch):
    """Adversarial where: a second grade run overwrites judge-verdicts.jsonl,
    so an earlier pass's verdicts are lost and judge drift between passes
    cannot be measured, or a run with unchanged output piles up copies. A
    regrade whose verdicts differ must move the earlier file to
    judge-verdicts.1.jsonl, then .2.jsonl, byte for byte, and an unchanged
    sample must stay a single file."""
    wrong_problem_fixture(scratch, runs=3)
    first = run_grade(scratch, write_judge(scratch))
    assert first.returncode == 0, first.stderr
    verdicts = scratch / "judge-verdicts.jsonl"
    current = verdicts.read_bytes()
    edited = current.replace(b'"alarm"', b'"catch"', 1)
    assert edited != current
    verdicts.write_bytes(edited)
    second = run_grade(scratch, write_judge(scratch))
    assert second.returncode == 0, second.stderr
    assert (scratch / "judge-verdicts.1.jsonl").read_bytes() == edited
    assert verdicts.read_bytes() == current
    verdicts.write_bytes(edited)
    third = run_grade(scratch, write_judge(scratch))
    assert third.returncode == 0, third.stderr
    assert (scratch / "judge-verdicts.1.jsonl").read_bytes() == edited
    assert (scratch / "judge-verdicts.2.jsonl").read_bytes() == edited
    assert verdicts.read_bytes() == current
    assert sorted(p.name for p in scratch.glob("human-sample*.jsonl")) == ["human-sample.jsonl"]


def test_titled_bug_bullet_with_indented_lines_is_one_finding(scratch):
    """Adversarial where: only a literal [Bug] marker counts, so the shape
    the tester really writes, a bold title of its own with repro, expected
    and actual on indented lines, grades as no finding at all, or each
    indented line grades as a finding of its own. The titled bullet must be
    one finding whose claim carries its indented lines, so the judge sees
    the MATCH sentinel written only on an indented line, and whose site is
    the path:line written on its first line."""
    write_pool(scratch, [make_row(BUG)])
    records = []
    for run_index in (1, 2, 3):
        records.append(make_builder_record(run_index, FAILS))
        reply = write_reply_file(
            scratch,
            run_index,
            "tester-post",
            make_tester_post_reply([
                "- **Wrong value returned:** `fix.py:1`.",
                "  - Repro: `pytest -q`.",
                "  - Actual: %s" % MATCH,
            ]),
        )
        records.append(make_check_record(run_index, "tester-post", reply))
    write_progress(scratch, records)
    first = run_grade(scratch, write_judge(scratch))
    assert first.returncode == 0, first.stderr
    sample = read_lines(scratch / "human-sample.jsonl")
    assert len(sample) == 3, f"expected one finding per run, got {sample}"
    for row in sample:
        assert row["file"] == "fix.py" and row["line"] == 1, row
        assert "Wrong value returned:" in row["claim"] and MATCH in row["claim"], row
        assert "**" not in row["claim"], row
    grade_findings(scratch, "catch")
    proc = run_grade(scratch, write_judge(scratch))
    assert (
        f"{BUG} tester-post claim=caught location=caught "
        "claim-verified=3 location-only=3 alarms=0"
    ) in proc.stdout, proc.stdout


def test_none_bullets_and_indented_lines_alone_are_no_finding(scratch):
    """Adversarial where: a "None" bullet, or indented lines with no
    top-level bullet above them, grade as findings, so a clean report counts
    false alarms. A Bugs Found section holding only those must give no
    finding."""
    write_pool(scratch, [make_row(BUG)])
    reply = write_reply_file(
        scratch, 1, "tester-post",
        make_tester_post_reply(["  - stray `fix.py:1` %s" % MATCH, "- None found.", "- n/a"]),
    )
    write_progress(scratch, [make_builder_record(1, PASSES), make_check_record(1, "tester-post", reply)])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, proc.stderr
    assert f"{BUG} tester-post no claim grade location=not caught location-only=0 alarms=0" in proc.stdout, (
        f"a non-finding bullet graded:\n{proc.stdout}"
    )


def test_validator_unfixed_bug_without_marker_is_a_finding(scratch):
    """Adversarial where: the validator's Unfixed Bugs bullets, written as
    plain prose without a [Bug] marker, grade as nothing, so a validator
    flag on a passing attempt never counts as a false alarm. Each plain
    bullet must be one alarm on a passing attempt."""
    write_pool(scratch, [make_row(BUG)])
    reply = write_reply_file(
        scratch, 1, "validator",
        "## Validation Report\n\n### Unfixed Bugs\n"
        "- No regression test for the issue's case in `tests/test_fix.py`.\n"
        "- AC4: the check should return early when the value is None.\n\n"
        "### Summary\n- [ ] not a finding\n",
    )
    write_progress(scratch, [make_builder_record(1, PASSES), make_check_record(1, "validator", reply)])
    proc = run_grade(scratch, write_judge(scratch))
    assert proc.returncode == 0, proc.stderr
    assert f"{BUG} validator no claim grade location=not caught location-only=0 alarms=2" in proc.stdout, (
        f"plain Unfixed Bugs bullets did not count:\n{proc.stdout}"
    )
