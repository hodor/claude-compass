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
