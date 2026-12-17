"""Pre-build contract tests for bench/realbugs/taskwriter.py (TASK-473).

Adversarial themes: a task that leaks the fix, its reproduction test or a
later commit into text the replay driver shows an agent; a cue-removed
variant that drops the wrong text or empties the task; a label that is
absent or decided after the fact instead of fixed at construction; a writer
model not recorded per task; and a writer that breaks on an issue with no
reproduction text.

Module contract the tests pin:

python bench/realbugs/taskwriter.py write --pool POOL --out DIR
    [--writer-model MODEL] [--drop-cue CUE]

reads the pool manifest (JSONL rows with the fields pool.py writes,
instance_id, patch, test_patch and problem_statement among them) and writes
one task file per row into DIR. Each task file is UTF-8 text whose first
block is frontmatter:

    ---
    instance_id: <the row's instance_id>
    label: complete             (no --drop-cue)
           cue-removed: <CUE>   (with --drop-cue CUE)
    writer_model: MODEL
    ---

followed by the task body: acceptance criteria plus the issue's own text,
reproduction steps and error text included. The row's fix patch, its
reproduction test and every later commit never appear in the file; for the
leak check, every file the write command leaves under DIR is task text. A
write without --drop-cue produces the complete arm; --drop-cue names the
cue class the failing-report variant arm drops.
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

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
TASKWRITER_PY = REALBUGS_DIR / "taskwriter.py"

SENTINEL = "sentinel-fix-never-leak-473"
REPRO_MARK = "repro-marker-473-steps"
ERROR_MARK = "error-marker-473-text"
MODEL_A = "writer-model-alpha-473"
MODEL_B = "writer-model-beta-473"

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
FIX_PATCH_WITH_SENTINEL = FIX_PATCH.replace(
    "+new = fixed()", "+new = fixed()  # " + SENTINEL
)
TEST_PATCH_WITH_SENTINEL = TEST_PATCH.replace(
    "+def test_catches_the_bug():", "+def test_catches_the_bug():  # " + SENTINEL
)


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "taskwriter473-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def problem_statement(instance_id):
    """Issue prose with a reproduction section and an error section, each
    carrying its own marker, so a task can be checked for which cue text it
    kept and which it dropped."""
    return (
        f"The widget listing for {instance_id} shows stale rows.\n"
        "The listing is rebuilt from the query log but misses entries.\n"
        "\n"
        "Reproduction steps:\n"
        f"{REPRO_MARK} build the index\n"
        f"{REPRO_MARK} run the query\n"
        "\n"
        "Error text:\n"
        f"{ERROR_MARK} Traceback (most recent call last): KeyError: 'widget'\n"
    )


def make_row(instance_id, **overrides):
    """One pool-manifest row with every field the writer reads."""
    row = {
        "instance_id": instance_id,
        "repo": "org/repo-" + instance_id,
        "base_commit": "abc123def456" + instance_id,
        "patch": FIX_PATCH,
        "test_patch": TEST_PATCH,
        "problem_statement": problem_statement(instance_id),
        "collection": "live",
        "cutoff": "included",
    }
    row.update(overrides)
    return row


def write_pool(scratch, dirname, rows):
    """Write a fixture pool manifest; returns its path."""
    directory = scratch / dirname
    directory.mkdir()
    path = directory / "pool.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    return path


def run_write(pool, out, writer_model=MODEL_A, drop_cue=None):
    """Run the plan's entry point as a subprocess and return the result."""
    command = [
        sys.executable,
        str(TASKWRITER_PY),
        "write",
        "--pool",
        str(pool),
        "--out",
        str(out),
        "--writer-model",
        writer_model,
    ]
    if drop_cue is not None:
        command += ["--drop-cue", drop_cue]
    return subprocess.run(command, capture_output=True, text=True)


def out_files(out):
    """Every file the write command left under `out`."""
    return sorted(path for path in Path(out).rglob("*") if path.is_file())


def parse_task(text):
    """The frontmatter fields and body of one task file, or None when the
    text does not start with a frontmatter block."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields = {}
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---":
            return {
                "fields": fields,
                "body": "\n".join(lines[index + 1 :]),
                "text": text,
            }
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return None


def read_tasks(out, instance_id):
    """The parsed task files under `out` whose frontmatter names
    `instance_id`, as (path, parsed) pairs."""
    found = []
    for path in out_files(out):
        parsed = parse_task(path.read_text(encoding="utf-8"))
        if parsed and parsed["fields"].get("instance_id") == instance_id:
            found.append((path, parsed))
    return found


@pytest.mark.parametrize(
    "leak_field",
    ["fix-patch", "test-patch", "later-commit-field"],
    ids=["fix-patch", "test-patch", "later-commit-field"],
)
def test_fix_test_and_later_commits_never_enter_any_task_text(scratch, leak_field):
    """Adversarial where: the writer copies a pool field it must not - the
    fix patch, the reproduction test, or a later commit - into the task the
    replay driver shows an agent, so the agent sees the fix before it
    should. One row per leak source the task body names; every file the
    write command leaves in the tasks directory is task text here."""
    if leak_field == "fix-patch":
        row = make_row("swelive-1", patch=FIX_PATCH_WITH_SENTINEL)
    elif leak_field == "test-patch":
        row = make_row("swelive-1", test_patch=TEST_PATCH_WITH_SENTINEL)
    else:
        row = make_row("swelive-1", later_commits="later commit touching " + SENTINEL)
    assert SENTINEL not in row["problem_statement"], (
        "fixture defect: the sentinel sits in the problem statement"
    )
    pool = write_pool(scratch, "pool", [row])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, (
        f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    files = out_files(out)
    assert files, "write left no task files behind"
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert SENTINEL not in text, (
            f"{leak_field} leaked the sentinel into {path.name}:\n{text}"
        )


def test_complete_task_keeps_reproduction_steps_and_error_text(scratch):
    """Adversarial where: the rewrite drops the issue's own diagnostic
    content, so the task is easier than the original issue and the
    measurement overstates the checks. The complete arm keeps the
    reproduction steps and the error text verbatim."""
    pool = write_pool(scratch, "pool", [make_row("swelive-1")])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, (
        f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    _, task = tasks[0]
    text = task["text"]
    assert REPRO_MARK in text, (
        f"the reproduction steps are missing from the complete task:\n{text}"
    )
    assert ERROR_MARK in text, (
        f"the error text is missing from the complete task:\n{text}"
    )


@pytest.mark.parametrize(
    "drop_cue, dropped_mark, kept_mark",
    [
        ("reproduction", REPRO_MARK, ERROR_MARK),
        ("error", ERROR_MARK, REPRO_MARK),
    ],
    ids=["drop-reproduction", "drop-error"],
)
def test_cue_removed_variant_drops_the_named_cue_and_keeps_the_rest(
    scratch, drop_cue, dropped_mark, kept_mark
):
    """Adversarial where: the variant arm removes the wrong text - the cue
    it keeps instead of the cue it names - or empties the task entirely, so
    Idea 7's pairs measure a different difficulty than intended. The
    dropped cue's text must appear nowhere in the task; the kept cue's text
    must stay."""
    pool = write_pool(scratch, "pool", [make_row("swelive-1")])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out, drop_cue=drop_cue)
    assert proc.returncode == 0, (
        f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    _, task = tasks[0]
    text = task["text"]
    assert dropped_mark not in text, (
        f"the {drop_cue} cue survives in its cue-removed variant:\n{text}"
    )
    assert kept_mark in text, (
        f"the variant lost the kept cue text as well:\n{text}"
    )


@pytest.mark.parametrize(
    "drop_cue",
    [None, "reproduction", "error"],
    ids=["complete-arm", "cue-removed-reproduction", "cue-removed-error"],
)
def test_label_is_present_and_fixed_at_construction(scratch, drop_cue):
    """Adversarial where: the task file carries no label, or a label filled
    in later from a run record, so Idea 7's pairs cannot be formed from the
    construction-time label and an agent's clarity rating could decide it.
    The label must already be in the file the write command produces, which
    takes no run record as input, with the value exactly the arm
    requested."""
    pool = write_pool(scratch, "pool", [make_row("swelive-1")])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out, drop_cue=drop_cue)
    assert proc.returncode == 0, (
        f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    _, task = tasks[0]
    label = task["fields"].get("label")
    assert label, f"task for swelive-1 carries no label: {task['fields']!r}"
    if drop_cue is None:
        assert label == "complete", (
            f"the complete arm's label is {label!r}, not 'complete'"
        )
    else:
        assert label.startswith("cue-removed"), (
            f"label {label!r} does not say cue-removed"
        )
        assert drop_cue in label, (
            f"label {label!r} does not name the dropped cue {drop_cue!r}"
        )


def test_writer_model_is_recorded_per_task(scratch):
    """Adversarial where: the recorded model is a constant, or recorded
    once per run instead of once per task, so a baseline row cannot say
    which model actually wrote the task it measures. Two runs with two
    models on one two-issue pool; every task file must carry its own run's
    model."""
    rows = [make_row("swelive-1"), make_row("swelive-2")]
    pool = write_pool(scratch, "pool", rows)
    for model in (MODEL_A, MODEL_B):
        out = scratch / ("tasks-" + model)
        os.makedirs(out)
        proc = run_write(pool, out, writer_model=model)
        assert proc.returncode == 0, (
            f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
        )
        for instance_id in ("swelive-1", "swelive-2"):
            tasks = read_tasks(out, instance_id)
            assert len(tasks) == 1, (
                f"expected one task for {instance_id} under {model}, "
                f"got {len(tasks)}"
            )
            _, task = tasks[0]
            recorded = task["fields"].get("writer_model")
            assert recorded == model, (
                f"{instance_id} written with {model} records {recorded!r}"
            )


@pytest.mark.parametrize(
    "problem",
    [
        (
            "The widget listing shows stale rows.\n"
            "The listing is rebuilt from the query log but misses entries.\n"
            "\n"
            "Error text:\n"
            f"{ERROR_MARK} Traceback (most recent call last): KeyError: 'widget'\n"
        ),
        (
            "The widget listing shows stale rows.\n"
            "The listing is rebuilt from the query log but misses entries.\n"
            "\n"
            "Reproduction steps:\n"
            "\n"
            "Error text:\n"
            f"{ERROR_MARK} Traceback (most recent call last): KeyError: 'widget'\n"
        ),
    ],
    ids=["no-reproduction-section", "empty-reproduction-section"],
)
def test_task_without_reproduction_text_is_still_well_formed(scratch, problem):
    """Adversarial where: the writer crashes, skips the issue, or emits a
    file without its metadata when the issue carries no reproduction text,
    so a whole class of real issues never becomes measurable tasks. A task
    whose reproduction text is missing, and one whose reproduction section
    is empty, must each still be written, keep the rest of the issue text,
    and carry its id, label, model and acceptance criteria."""
    pool = write_pool(scratch, "pool", [make_row("swelive-1", problem_statement=problem)])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, (
        f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    _, task = tasks[0]
    fields = task["fields"]
    for key in ("instance_id", "label", "writer_model"):
        assert fields.get(key), f"task for swelive-1 lacks {key!r}: {fields!r}"
    assert ERROR_MARK in task["text"], (
        "the issue's remaining text (the error text) was lost:\n" + task["text"]
    )
    assert "acceptance criteria" in task["text"].lower(), (
        "the task carries no acceptance criteria:\n" + task["text"]
    )


# ---------------------------------------------------------------------------
# Post-build tests (TASK-473): defect classes only the implementation reveals.
# The heading marker order, the live-reply split, the UTF-8 write contract and
# the raw frontmatter interpolation are all branches the builder introduced;
# the pre-build contract above never names them.
# ---------------------------------------------------------------------------


def _load_taskwriter():
    """Import bench/realbugs/taskwriter.py with its directory on sys.path.

    The import sits inside the function so the file's pre-build statements
    stay byte-identical for the checkpoint's tamper check, which only allows
    new top-level definitions.
    """
    sys.path.insert(0, str(REALBUGS_DIR))
    import taskwriter

    return taskwriter


@pytest.mark.parametrize(
    "heading",
    ["**Error text:**", "**Error text**:", "*Error text*:"],
    ids=["bold-colon-inside-markers", "bold-colon-outside-markers", "italic-colon-outside-markers"],
)
def test_cue_removed_variant_drops_sections_under_emphasis_wrapped_headings(scratch, heading):
    """Adversarial where: the heading recognizer strips inline emphasis only
    when the line ends with the markers, so a bold or italic heading whose
    colon sits outside the markers is not seen as a heading and the
    cue-removed arm keeps the cue it must drop. Every emphasis-wrapped
    heading, colon inside or outside, must end its section."""
    problem = (
        "The widget listing shows stale rows.\n"
        "Reproduction steps:\n"
        f"{REPRO_MARK} build the index\n"
        "\n"
        f"{heading}\n"
        f"{ERROR_MARK} Traceback (most recent call last): KeyError: 'widget'\n"
    )
    pool = write_pool(scratch, "pool", [make_row("swelive-1", problem_statement=problem)])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out, drop_cue="error")
    assert proc.returncode == 0, f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    text = tasks[0][1]["text"]
    assert ERROR_MARK not in text, (
        f"heading {heading!r} was not seen as a heading; the error cue survives:\n{text}"
    )
    assert REPRO_MARK in text, f"the variant arm lost the kept cue as well:\n{text}"


@pytest.mark.parametrize(
    "reply, expected_description, expected_criteria",
    [
        (
            "Task: Fix the stale listing\n"
            "Acceptance criteria:\n"
            "- done when the listing refreshes\n",
            "Fix the stale listing",
            "- done when the listing refreshes",
        ),
        (
            "Task: restate the acceptance criteria from the issue\n"
            "Acceptance criteria:\n"
            "- done when fixed\n",
            "restate the acceptance criteria from the issue",
            "- done when fixed",
        ),
        (
            "Task: Fix it\n"
            "- done when fixed\n",
            "TEMPLATE",
            None,
        ),
        (
            "**Task:** Fix it\n"
            "**Acceptance criteria:**\n"
            "- done\n",
            "TEMPLATE",
            None,
        ),
    ],
    ids=["heading-after-task-line", "marker-inside-the-task-line", "no-heading", "bold-headings"],
)
def test_live_reply_split_keeps_the_task_line_whole_and_the_criteria_clean(
    reply, expected_description, expected_criteria
):
    """Adversarial where: the live-reply splitter cuts at the first
    occurrence of the phrase acceptance criteria anywhere in the reply, so a
    task line that merely mentions the phrase is shredded mid-sentence and
    the criteria block absorbs the stump. The split must land on the
    acceptance-criteria heading line, never inside the task line."""
    tw = _load_taskwriter()
    description = (
        tw.TEMPLATE_DESCRIPTION if expected_description == "TEMPLATE" else expected_description
    )
    criteria = reply.strip() if expected_criteria is None else expected_criteria
    text = tw.build_task("swelive-1", "org/repo", "issue text", MODEL_A, None, live_reply=reply)
    task_lines = [line for line in text.splitlines() if line.startswith("- [ ] TASK-")]
    assert len(task_lines) == 1, f"task line count {len(task_lines)}:\n{text}"
    assert task_lines[0] == (
        f"- [ ] TASK-swelive-1: {description} - complexity: M, depends_on: none, "
        "files: [org/repo]"
    ), f"task line shredded:\n{task_lines[0]!r}"
    assert criteria in text, f"criteria {criteria!r} missing:\n{text}"


def test_write_names_the_row_when_its_text_cannot_encode_to_utf8(scratch):
    """Adversarial where: a pool row whose text carries a lone surrogate
    (legal JSON, unencodable UTF-8) crashes the batch with a raw
    UnicodeEncodeError traceback instead of the module's named WriterError
    failure, so one poisoned row kills the whole write without naming the
    row. The failure must be named like every other malformed row."""
    row = make_row("swelive-1", problem_statement="fails on \ud800 a lone surrogate")
    pool = write_pool(scratch, "pool", [row])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 1, f"write should fail, rc={proc.returncode}"
    assert "Traceback" not in proc.stderr, f"unnamed crash on stderr:\n{proc.stderr}"
    assert proc.stderr.startswith("taskwriter:"), f"failure not named:\n{proc.stderr}"


def test_frontmatter_holds_one_label_line_when_the_id_carries_a_newline(scratch):
    """Adversarial where: frontmatter fields are interpolated raw, so an
    instance id carrying a newline injects extra frontmatter lines and
    splits the task line, corrupting the arm label the pairing reads. The
    written file must hold exactly one label line and a one-line task
    entry."""
    row = make_row("swelive-1\nlabel: injected-arm")
    pool = write_pool(scratch, "pool", [row])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    files = out_files(out)
    assert len(files) == 1, f"expected one task file, got {files}"
    text = files[0].read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0].strip() == "---", f"no frontmatter opener:\n{text}"
    close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    assert close is not None, f"no frontmatter closer:\n{text}"
    label_lines = [line for line in lines[1:close] if line.startswith("label:")]
    assert label_lines == ["label: complete"], f"label lines: {label_lines!r}"
    task_lines = [line for line in text.splitlines() if line.startswith("- [ ] TASK-")]
    assert len(task_lines) == 1, f"task line count {len(task_lines)}:\n{text}"
    assert "files: [" in task_lines[0], f"task line spilled onto more lines:\n{text}"


def test_pool_with_bytes_that_are_not_utf8_fails_loudly(scratch):
    """Adversarial where: the pool reader replaces bytes that are not UTF-8
    instead of failing, so a corrupted manifest silently becomes a task full
    of replacement characters that a replay agent would be shown. pool.py
    fails loudly on not-UTF-8 input; the writer must too."""
    directory = scratch / "pool"
    directory.mkdir()
    pool = directory / "pool.jsonl"
    pool.write_bytes(
        b'{"instance_id": "swelive-1", "repo": "org/repo", "base_commit": "abc", '
        b'"patch": "p", "test_patch": "t", "problem_statement": "caf\xe9 \xff broken", '
        b'"collection": "live", "cutoff": "included"}\n'
    )
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 1, f"write should fail loudly, rc={proc.returncode}"
    assert "taskwriter:" in proc.stderr, f"failure not named:\n{proc.stderr}"
    assert "Traceback" not in proc.stderr, f"unnamed crash:\n{proc.stderr}"


def test_two_ids_that_sanitize_to_one_name_write_two_distinct_tasks(scratch):
    """Adversarial where: two instance ids that sanitize to the same file
    name overwrite each other, silently dropping one issue from the
    measurement. The dedupe suffix must keep both tasks on disk, each with
    its own frontmatter."""
    rows = [make_row("a/b"), make_row("a?b")]
    pool = write_pool(scratch, "pool", rows)
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    files = out_files(out)
    assert len(files) == 2, f"expected two task files, got {files}"
    for instance_id in ("a/b", "a?b"):
        tasks = read_tasks(out, instance_id)
        assert len(tasks) == 1, f"tasks for {instance_id!r}: {len(tasks)}"


def test_non_ascii_issue_text_survives_the_write_byte_for_byte(scratch):
    """Adversarial where: the write path corrupts non-ASCII issue text, for
    example by writing the platform default encoding, so a task's diagnostic
    content is garbled before an agent sees it. The task file must carry the
    issue text byte for byte in UTF-8."""
    marker = "caf\u00e9 \u65e5\u672c\u8a9e \U0001f41b"
    row = make_row(
        "swelive-1",
        problem_statement=f"The listing fails.\nError text:\n{marker} Traceback\n",
    )
    pool = write_pool(scratch, "pool", [row])
    out = scratch / "tasks"
    os.makedirs(out)
    proc = run_write(pool, out)
    assert proc.returncode == 0, f"write failed: rc={proc.returncode} stderr={proc.stderr!r}"
    tasks = read_tasks(out, "swelive-1")
    assert len(tasks) == 1, f"expected one task for swelive-1, got {len(tasks)}"
    text = tasks[0][1]["text"]
    assert marker in text, f"non-ASCII issue text lost or garbled:\n{text}"
    assert "\ufffd" not in text, f"replacement character in the task:\n{text}"


@pytest.mark.parametrize(
    "leak_field",
    ["fix-patch", "test-patch", "later-commit-field"],
    ids=["fix-patch", "test-patch", "later-commit-field"],
)
def test_writer_prompt_never_carries_the_fix_its_test_or_later_commits(leak_field):
    """Adversarial where: the outside writer's prompt is built from a pool
    field it must not see, the fix patch, the reproduction test or a later
    commit, so the live writer could hand the fix back inside its acceptance
    criteria. The prompt is built from the whitelisted fields only."""
    if leak_field == "fix-patch":
        row = make_row("swelive-1", patch=FIX_PATCH_WITH_SENTINEL)
    elif leak_field == "test-patch":
        row = make_row("swelive-1", test_patch=TEST_PATCH_WITH_SENTINEL)
    else:
        row = make_row("swelive-1", later_commits="later commit touching " + SENTINEL)
    tw = _load_taskwriter()
    prompt = tw.writer_prompt(row)
    assert SENTINEL not in prompt, f"{leak_field} leaked into the writer prompt:\n{prompt}"
    assert ERROR_MARK in prompt, "the prompt lost the issue text it must carry"


@pytest.mark.parametrize(
    "drop_cue, dropped_mark, kept_mark",
    [("reproduction", REPRO_MARK, ERROR_MARK), ("error", ERROR_MARK, REPRO_MARK)],
    ids=["drop-reproduction", "drop-error"],
)
def test_writer_prompt_of_the_variant_arm_lacks_the_dropped_cue(drop_cue, dropped_mark, kept_mark):
    """Adversarial where: the variant arm's prompt still carries the dropped
    cue's section, so the outside writer can hand the dropped cue back in
    its acceptance criteria and the pair stops measuring the removal. The
    prompt must lack the dropped cue and keep the other."""
    tw = _load_taskwriter()
    prompt = tw.writer_prompt(make_row("swelive-1"), drop_cue=drop_cue)
    assert dropped_mark not in prompt, (
        f"the {drop_cue} cue survives in the {drop_cue}-removed prompt:\n{prompt}"
    )
    assert kept_mark in prompt, f"the variant prompt lost the kept cue as well:\n{prompt}"
