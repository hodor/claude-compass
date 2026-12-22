"""Pre-build contract tests for the builder attempt in replay.py (TASK-511).

TASK-511 changes what the checking stations judge: every run index starts
with a builder session that tries to fix the bug from its task in a confined
copy, the attempt is graded by the real fix's hidden test before any check
sees it, and the three checking stations of that run then judge that
attempt's change instead of the untouched files. The contract the tests pin:

- The builder is a station named "builder" and runs first in each run
  index; its record carries `attempt_diff`, the path of the saved diff, and
  `attempt_grade`, one of `fails-hidden-test`, `passes-hidden-test`,
  `no-change` or `not-built` (the last with a reason).
- The builder's prompt carries the task text and never the fix's own lines,
  the test patch's text or the grading copy's path. No prompt of any
  checking station ever carries the attempt grade.
- One attempt per bug and run, shared by the three checking stations of
  that run: the attempt's change reaches the builder-review, tester-post
  and validator prompts of its own run index and no other run's.
- An attempt whose clone passes the hidden test grades `passes-hidden-test`;
  one whose clone fails it grades `fails-hidden-test`. An attempt that
  changes no file grades `no-change` and its three checks are recorded
  skipped, never run.

The tests drive `replay.py` through its CLI as a subprocess, the same
discipline as the checkpointed suites, and never import it. Every session
runs a fixture `claude` script that logs its prompt once, applies a scripted
edit to its working directory when REPLAY_FAKE_EDIT names one for its
invocation index, and replays one clean done session; a real model never
runs. The fixture repository and pool row reuse the shapes the checkpointed
test_replay_inputs.py pins.
"""

import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugin" / "cli"))
import tmplib  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
REPLAY_PY = REALBUGS_DIR / "replay.py"

STATIONS = ("tester-pre", "builder-review", "tester-post", "validator")
ALL_STATIONS = ("builder", "tester-pre", "builder-review", "tester-post", "validator")
CHECKING_STATIONS = ("builder-review", "tester-post", "validator")
GRADE_VALUES = ("passes-hidden-test", "fails-hidden-test", "no-change", "not-built")
CORE_FIELDS = ("bug", "station", "run", "copy", "model", "family", "status")
ISSUE_MARKER = "listing shows stale rows"
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md")

FIXED_APP = "def f():\n    return 1\n"
UNFIXED_APP = "def f():\n    return 2\n"
ATTEMPT_ONE_APP = "def f():\n    return 0\n# attempt-one-marker\n"
ATTEMPT_TWO_APP = "def f():\n    return 0\n# attempt-two-marker\n"

FAKE_CLAUDE_SOURCE = '''"""A fixture `claude` that logs its prompt and applies scripted edits.

Reads the prompt from stdin and emits a stream-json session: a system init
event, one assistant event and one success result event. The model it
reports is the value after `--model` in its arguments (a tier alias resolves
like the project's own model table resolves it), or claude-sonnet-5-5 when
no model is named. Every invocation is appended once, as one JSON line, to
the file named by REPLAY_FAKE_LOG, with its arguments, working directory,
model, the whole prompt and the edit it applied, if any.

REPLAY_FAKE_EDIT, when set, names a JSON object mapping a 1-based
invocation index to an edit directive: {"path": "src/app.py", "text": "..."}.
The invocation whose index is a key writes `text` to `path` inside its
working directory before anything else; every other invocation touches no
file. The index is the count of non-empty lines already in REPLAY_FAKE_LOG
plus one, so the first session of a batch is invocation 1. A real model
never runs.
"""

import json
import os
import sys

TIERS = {
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
}

log_path = os.environ.get("REPLAY_FAKE_LOG")
prompt = sys.stdin.read()
argv = sys.argv[1:]
model = "claude-sonnet-5-5"
for index, argument in enumerate(argv):
    if argument == "--model" and index + 1 < len(argv):
        model = TIERS.get(argv[index + 1], argv[index + 1])

prior = 0
if log_path and os.path.exists(log_path):
    with open(log_path, "r", encoding="utf-8") as handle:
        prior = sum(1 for line in handle if line.strip())

edited = None
edits_text = os.environ.get("REPLAY_FAKE_EDIT")
if edits_text:
    directive = json.loads(edits_text).get(str(prior + 1))
    if directive:
        target = os.path.join(os.getcwd(), directive["path"])
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\\n") as handle:
            handle.write(directive["text"])
        edited = directive["path"]

session_id = "fixture-session-%s" % os.path.basename(os.getcwd())
print(json.dumps({
    "type": "system", "subtype": "init", "cwd": os.getcwd(),
    "session_id": session_id, "model": model,
}))
print(json.dumps({
    "type": "assistant",
    "message": {
        "id": "msg-fixture", "type": "message", "role": "assistant",
        "model": model, "content": [{"type": "text", "text": "fixture reply"}],
    },
    "session_id": session_id,
}))
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "duration_ms": 1, "duration_api_ms": 1, "num_turns": 1,
    "result": "fixture reply", "session_id": session_id,
    "total_cost_usd": 0,
    "usage": {
        "input_tokens": 1, "output_tokens": 1,
        "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
    },
    "modelUsage": {},
    "model": model,
}))
if log_path:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "argv": argv, "cwd": os.getcwd(), "model": model, "prompt": prompt,
            "edited": edited,
        }) + "\\n")
sys.exit(0)
'''


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "replay511-attempt-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        gone = tmplib.remove_tree(path)
        try:
            base.rmdir()
        except OSError:
            pass
        assert gone, "scratch folder left behind: %s" % path


def require_clean_temp(scratch):
    """Skip when the temporary base itself would trip the sandbox's checks."""
    probe = Path(os.path.abspath(scratch))
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    done = subprocess.run(
        ["git", "-C", str(probe), "rev-parse", "--is-inside-work-tree"],
        capture_output=True, text=True,
    )
    if done.returncode == 0 and done.stdout.strip() == "true":
        pytest.skip("the temporary folder is inside a git work tree")
    here = Path(os.path.abspath(scratch))
    for folder in (here, *here.parents):
        for name in MEMORY_FILES:
            if (folder / name).exists():
                pytest.skip("a memory file sits above the temporary folder: %s" % (folder / name))


def git(cwd, *args):
    """Run git in `cwd` with a fixed identity; return stripped stdout."""
    command = [
        "git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid",
        "-c", "commit.gpgsign=false", *args,
    ]
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _commit(repo, message):
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def build_fixture_repo(scratch):
    """A committed repository with the bug on its last commit, plus the fix
    and test patches as text. Returns (repo, pre_sha, fix_patch, test_patch).

    src/app.py carries the bug (f returns 0); the fix patch changes it to
    return 1; the test patch adds tests/test_fix.py, which fails on the
    buggy state and passes on the fixed state.
    """
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    _write(repo / "src" / "app.py", "def f():\n    return 1\n")
    _write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
    _write(repo / "README.md", "fixture-readme-marker\n")
    _write(repo / ".gitignore", "cache/\n")
    git(repo, "init", "-q")
    _commit(repo, "initial")
    _write(repo / "src" / "app.py", "def f():\n    return 0\n")
    pre_sha = _commit(repo, "pre-fix: the bug lives here")
    fix_patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def f():\n"
        "-    return 0\n"
        "+    return 1\n"
    )
    test_patch = (
        "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/tests/test_fix.py\n"
        "@@ -0,0 +1,4 @@\n"
        "+def test_fix_state():\n"
        "+    with open(\"src/app.py\", encoding=\"utf-8\") as handle:\n"
        "+        text = handle.read()\n"
        "+    assert \"return 1\" in text\n"
    )
    return repo, pre_sha, fix_patch, test_patch


def make_pool_row(instance_id, repo_name, pre_sha, fix_patch, test_patch, *, repository=None):
    """One pool row in the manifest's field names; `repository` is the local
    clone path when the row carries one (the prompt fixtures do, the pool.py
    manifest rows do not)."""
    row = {
        "instance_id": instance_id,
        "repo": repo_name,
        "base_commit": pre_sha,
        "patch": fix_patch,
        "test_patch": test_patch,
        "problem_statement": (
            "The widget " + ISSUE_MARKER + ".\n"
            "The listing is rebuilt from the query log but misses entries.\n"
        ),
        "collection": "live",
        "model": "claude-opus-5-5",
        "cutoff": "included",
    }
    if repository is not None:
        row["repository"] = str(repository)
    return row


def write_pool(pool_path, rows):
    """A JSONL pool manifest holding `rows`, one JSON object per line."""
    with open(pool_path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def write_task(tasks_dir, instance_id):
    """One task file for `instance_id` in taskwriter's shape: frontmatter, a
    task line in the planner's format and the issue text."""
    text = (
        "---\n"
        "instance_id: %s\n"
        "label: complete\n"
        "writer_model: claude-sonnet-5-5\n"
        "writer_kind: template\n"
        "---\n"
        "\n"
        "- [ ] TASK-%s: deliver what the issue below asks for - complexity: M, depends_on: none, files: [fixture/fixture-repo]\n"
        "\n"
        "## The issue\n"
        "\n"
        "The widget " + ISSUE_MARKER + ".\n"
        "\n"
        "## Acceptance criteria\n"
        "\n"
        "- The reported defect no longer reproduces.\n"
        "\n"
        "## Automated verification\n"
        "\n"
        "- The repository's existing test suite still passes.\n"
    ) % (instance_id, instance_id)
    with open(tasks_dir / (instance_id + ".md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_fake_claude(scratch):
    """Write the fixture session script and return its path."""
    path = scratch / "fake_claude.py"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(FAKE_CLAUDE_SOURCE)
    return path


def make_edit_directives(*pairs):
    """The REPLAY_FAKE_EDIT value: invocation index to an app.py edit."""
    directives = {}
    for index, text in pairs:
        directives[str(index)] = {"path": "src/app.py", "text": text}
    return json.dumps(directives)


def build_command(pool, tasks, root, private_root, fake, runs=None):
    """The replay run command line, with the fixture session wired in."""
    command = [
        sys.executable, str(REPLAY_PY),
        "run", "--pool", str(pool), "--tasks", str(tasks),
        "--root", str(root), "--private-root", str(private_root),
        "--claude-cmd",
        "%s %s" % (sys.executable.replace(os.sep, "/"), str(fake).replace(os.sep, "/")),
    ]
    if runs is not None:
        command += ["--runs", str(runs)]
    return command


def run_replay(pool, tasks, root, private_root, fake, runs=None, extra_env=None):
    """Run the plan's entry point as a subprocess; returns the result."""
    env = dict(os.environ)
    env.update(extra_env or {})
    return subprocess.run(
        build_command(pool, tasks, root, private_root, fake, runs=runs),
        capture_output=True, text=True, env=env, timeout=600,
    )


def read_records(pool):
    """The station records of the run, one dict per progress line."""
    path = Path(pool).resolve().parent / "progress.jsonl"
    if not path.is_file():
        raise AssertionError("no progress file at %s" % path)
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def read_fake_log(log):
    """The fake session log entries; lines that do not parse are skipped."""
    entries = []
    path = Path(log)
    if not path.is_file():
        return entries
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def check_record_ok(record, root):
    """The field and status rules an ok station record must satisfy."""
    for field in CORE_FIELDS:
        assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
    assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
    assert os.path.isabs(record["copy"]), "copy path not absolute: %s" % record["copy"]
    assert norm(record["copy"]).startswith(norm(root)), (
        "copy %r is outside the marked root %r" % (record["copy"], root)
    )


def check_builder_prompt(prompt):
    """The prompt rules the builder session must satisfy: the task text is
    there, and no fix line, no test patch path or text and no grading copy
    path is."""
    assert ISSUE_MARKER in prompt, "the builder prompt carries no task issue text:\n%s" % prompt
    assert "return 1" not in prompt, "the builder prompt carries the fix's own line:\n%s" % prompt
    assert "test_fix.py" not in prompt, "the builder prompt carries the test patch's path:\n%s" % prompt
    assert "test_fix_state" not in prompt, (
        "the builder prompt carries the test patch's text:\n%s" % prompt
    )
    assert "bug-1-grading" not in prompt, (
        "the builder prompt carries the grading copy's path:\n%s" % prompt
    )
    assert "fix.patch" not in prompt, (
        "the builder prompt carries the grading copy's fix file:\n%s" % prompt
    )
    assert "test.patch" not in prompt, (
        "the builder prompt carries the grading copy's test file:\n%s" % prompt
    )


def check_no_grade_leak(prompt):
    """The prompt rules no station may break: the attempt grade never reaches
    any checking prompt."""
    for grade in GRADE_VALUES:
        assert grade not in prompt, (
            "the prompt carries the attempt grade %r:\n%s" % (grade, prompt)
        )


def check_attempt_diff(record, marker):
    """The builder record's saved diff exists and carries the attempt's
    change."""
    assert "attempt_diff" in record, "builder record lacks attempt_diff: %s" % json.dumps(record)
    diff_path = Path(record["attempt_diff"])
    assert diff_path.is_file(), "the saved attempt diff does not exist: %s" % diff_path
    assert marker in diff_path.read_text(encoding="utf-8"), (
        "the saved attempt diff does not carry %r:\n%s" % (marker, diff_path)
    )


def test_builder_prompt_carries_the_task_and_never_the_fix_its_test_or_a_grading_path(scratch):
    """Adversarial where: the builder prompt leaks the real fix's line, the
    test patch's path or text, or the grading copy's path, so the builder is
    handed the answer the measurement must keep hidden, or the task text is
    dropped, so the builder builds blind. One bug at one run whose builder is
    scripted to write a non-fixing app.py: the one session whose prompt
    predates the attempt (the builder's) carries the task's issue text and
    none of the hidden markers, the other three sessions' prompts carry the
    attempt's added line, and no prompt of any session carries an attempt
    grade string."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, UNFIXED_APP)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    assert sorted(record["station"] for record in records) == sorted(ALL_STATIONS)
    builders = [record for record in records if record["station"] == "builder"]
    assert len(builders) == 1, "want one builder record, got %d" % len(builders)
    check_record_ok(builders[0], root)
    assert builders[0]["attempt_grade"] == "fails-hidden-test", (
        "the non-fixing attempt graded %r: %s"
        % (builders[0].get("attempt_grade"), json.dumps(builders[0]))
    )
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    edited = [entry for entry in entries if entry.get("edited")]
    assert len(edited) == 1, (
        "want exactly one editing session (the builder), got %d" % len(edited)
    )
    assert entries[0] is edited[0], "the editing session is not the first session"
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        assert entry.get("edited") is None, "a checking session edited its copy"
        assert "return 2" in entry["prompt"], (
            "a checking prompt does not carry the attempt's added line:\n%s" % entry["prompt"]
        )
    for entry in entries:
        check_no_grade_leak(entry["prompt"])


def test_an_attempts_change_reaches_its_own_runs_three_checks_and_no_other_runs(scratch):
    """Adversarial where: the same attempt is shown to every run index's
    checking stations, or one run's attempt leaks into another run's prompts,
    so the runs stop measuring independent attempts. One bug at two runs
    whose builders write distinct markers: each run's builder session is the
    first session of its run and edits once, the three checking prompts of
    run 1 carry run 1's marker and never run 2's, run 2's carry run 2's
    marker and never run 1's, each builder record's saved diff holds its own
    marker, and no prompt carries an attempt grade string."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=2,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, ATTEMPT_ONE_APP), (5, ATTEMPT_TWO_APP)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 9, (
        "want 9 records (4 stations at 2 runs, tester-pre once), got %d" % len(records)
    )
    builders = [record for record in records if record["station"] == "builder"]
    assert len(builders) == 2, "want two builder records, got %d" % len(builders)
    assert sorted(record["run"] for record in builders) == [1, 2]
    for record in builders:
        check_record_ok(record, root)
        assert record["attempt_grade"] == "fails-hidden-test", (
            "the marker attempt graded %r: %s"
            % (record.get("attempt_grade"), json.dumps(record))
        )
    run_one = [record for record in builders if record["run"] == 1][0]
    run_two = [record for record in builders if record["run"] == 2][0]
    check_attempt_diff(run_one, "attempt-one-marker")
    check_attempt_diff(run_two, "attempt-two-marker")
    entries = read_fake_log(log)
    assert len(entries) == 8, "want 8 sessions (4 per run over 2 runs), got %d" % len(entries)
    assert entries[0].get("edited") == "src/app.py", "the first session did not edit: it is not the run 1 builder"
    assert entries[4].get("edited") == "src/app.py", "the fifth session did not edit: the run 2 builder did not run first in its run"
    assert "attempt-one-marker" not in entries[0]["prompt"], (
        "the run 1 builder prompt carries the attempt before it was made:\n%s" % entries[0]["prompt"]
    )
    assert "attempt-two-marker" not in entries[4]["prompt"], (
        "the run 2 builder prompt carries the attempt before it was made:\n%s" % entries[4]["prompt"]
    )
    for entry in entries[1:4]:
        assert entry.get("edited") is None, "a run 1 checking session edited its copy"
        assert "attempt-one-marker" in entry["prompt"], (
            "a run 1 checking prompt misses its run's attempt:\n%s" % entry["prompt"]
        )
        assert "attempt-two-marker" not in entry["prompt"], (
            "a run 1 checking prompt carries the other run's attempt:\n%s" % entry["prompt"]
        )
    for entry in entries[5:8]:
        assert entry.get("edited") is None, "a run 2 checking session edited its copy"
        assert "attempt-two-marker" in entry["prompt"], (
            "a run 2 checking prompt misses its run's attempt:\n%s" % entry["prompt"]
        )
        assert "attempt-one-marker" not in entry["prompt"], (
            "a run 2 checking prompt carries the other run's attempt:\n%s" % entry["prompt"]
        )
    for entry in entries:
        check_no_grade_leak(entry["prompt"])


def test_an_attempt_that_fixes_the_fixture_passes_the_hidden_test(scratch):
    """Adversarial where: the hidden test runs against the wrong clone or the
    wrong state, so a builder's real fix is graded failed and the checks that
    flag the buggy attempt are never counted as catches. One bug at one run
    whose builder writes the fixed line: the builder record's attempt_grade
    is passes-hidden-test, its saved diff carries the fixed line, and the
    three checking prompts carry the attempt's fixed line with no grade
    string."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, FIXED_APP)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    builders = [record for record in records if record["station"] == "builder"]
    assert len(builders) == 1, "want one builder record, got %d" % len(builders)
    check_record_ok(builders[0], root)
    assert builders[0]["attempt_grade"] == "passes-hidden-test", (
        "the fixing attempt graded %r: %s"
        % (builders[0].get("attempt_grade"), json.dumps(builders[0]))
    )
    check_attempt_diff(builders[0], "return 1")
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        assert "return 1" in entry["prompt"], (
            "a checking prompt misses the attempt's fixed line:\n%s" % entry["prompt"]
        )
        check_no_grade_leak(entry["prompt"])


def test_an_attempt_that_keeps_the_bug_fails_the_hidden_test(scratch):
    """Adversarial where: the hidden test passes on a still-buggy attempt, so
    a check's finding on it is graded a false alarm instead of a catch, or
    the real fix's line leaks into the checking prompts instead of the
    attempt's own change. One bug at one run whose builder writes a wrong
    line: attempt_grade is fails-hidden-test, the saved diff carries the
    wrong line and never the fix's, and the checking prompts carry the wrong
    line, never the fix's, with no grade string."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, UNFIXED_APP)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    builders = [record for record in records if record["station"] == "builder"]
    assert len(builders) == 1, "want one builder record, got %d" % len(builders)
    check_record_ok(builders[0], root)
    assert builders[0]["attempt_grade"] == "fails-hidden-test", (
        "the still-buggy attempt graded %r: %s"
        % (builders[0].get("attempt_grade"), json.dumps(builders[0]))
    )
    check_attempt_diff(builders[0], "return 2")
    diff_text = Path(builders[0]["attempt_diff"]).read_text(encoding="utf-8")
    assert "return 1" not in diff_text, (
        "the saved attempt diff carries the real fix's line:\n%s" % diff_text
    )
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        assert "return 2" in entry["prompt"], (
            "a checking prompt misses the attempt's wrong line:\n%s" % entry["prompt"]
        )
        assert "return 1" not in entry["prompt"], (
            "a checking prompt carries the real fix's line instead of the attempt:\n%s"
            % entry["prompt"]
        )
        check_no_grade_leak(entry["prompt"])


def test_a_no_change_attempt_records_no_change_and_skips_its_three_checks(scratch):
    """Adversarial where: a builder that changed no file is graded
    fails-hidden-test and its checks run against the untouched code, so every
    check flags every bug the moment the builder gives up and the no-change
    rows pollute the catch counts. One bug at one run whose builder writes
    nothing: the builder record's attempt_grade is no-change, the three
    checking records are skipped (never run), the pre-build tester still runs
    and is ok, and only the builder's session ran."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={"REPLAY_FAKE_LOG": str(log)},
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    builders = [record for record in records if record["station"] == "builder"]
    assert len(builders) == 1, "want one builder record, got %d" % len(builders)
    check_record_ok(builders[0], root)
    assert builders[0]["attempt_grade"] == "no-change", (
        "the empty attempt graded %r: %s"
        % (builders[0].get("attempt_grade"), json.dumps(builders[0]))
    )
    skipped = [
        record for record in records if record["station"] in CHECKING_STATIONS
    ]
    assert sorted(record["station"] for record in skipped) == sorted(CHECKING_STATIONS), (
        "the skipped records are not the three checking stations: %s" % json.dumps(skipped)
    )
    for record in skipped:
        assert record["status"] == "skipped", (
            "a checking record of a no-change attempt is %r, want skipped: %s"
            % (record.get("status"), json.dumps(record))
        )
        assert record["bug"] == "bug-1" and record["run"] == 1, (
            "a skipped record names the wrong bug or run: %s" % json.dumps(record)
        )
    tester_pre = [record for record in records if record["station"] == "tester-pre"]
    assert len(tester_pre) == 1, "want one tester-pre record, got %d" % len(tester_pre)
    check_record_ok(tester_pre[0], root)
    entries = read_fake_log(log)
    assert len(entries) == 1, (
        "want 1 session (the builder's only), got %d; a skipped check ran" % len(entries)
    )
    assert ISSUE_MARKER in entries[0]["prompt"], (
        "the only session's prompt carries no task issue text:\n%s" % entries[0]["prompt"]
    )
    assert entries[0].get("edited") is None, "the builder was scripted to write nothing"
