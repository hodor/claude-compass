"""Decision tests for the replay driver's station inputs (TASK-474, updated
by TASK-511).

The replay driver's station inputs follow two decisions, pinned here beside
the checkpointed `test_replay.py` suite:

1. Every run index starts with a builder session that tries to fix the bug
   from its task in a confined copy; the attempt is graded by the real fix's
   hidden test before any check sees it; and the three checking stations of
   that run, the review, the post-build tester and the validator, then judge
   that attempt's change, never the untouched files and never the attempt's
   grade. The fix patch's own lines never enter a prompt, the test patch
   never enters a prompt, no prompt carries a diff built from repository
   history, and the builder's prompt carries the task text and nothing else.
2. `--repos DIR` maps a pool row's owner/name (its `repo` field, the shape
   `pool.py` writes) to the local clone `DIR/owner__name`; a row whose clone
   is absent, or whose task file the tasks dir does not hold, fails with one
   named record per station run, and the batch moves on. A row that carries
   its own `repository` path uses it as it is.

The tests drive `replay.py` through its CLI as a subprocess, the same
discipline as the checkpointed suite, and never import it. Every session
runs a fixture script that logs its prompt once and replays one clean done
session; a real model never runs.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugin" / "cli"))
import tmplib  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
REPLAY_PY = REALBUGS_DIR / "replay.py"

STATIONS = ("builder", "tester-pre", "builder-review", "tester-post", "validator")
SHIPPED_CHECKER_MODEL = "claude-opus-5-5"
CORE_FIELDS = ("bug", "station", "run", "copy", "model", "family", "status")
ISSUE_MARKER = "listing shows stale rows"
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md")
ATTEMPT_APP = "def f():\n    return 2\n"
ATTEMPT_UTIL = 'UTIL = "ATTEMPT_UTIL"\n'
APP_EDIT = {"path": "src/app.py", "text": ATTEMPT_APP}

FAKE_CLAUDE_SOURCE = '''"""A fixture `claude` that logs its prompt and applies scripted edits, then replays one clean done session.

Reads the prompt from stdin and emits a stream-json session: a system init
event, one assistant event and one success result event. The model it
reports is the value after `--model` in its arguments (a tier alias resolves
like the project's own model table resolves it), or claude-sonnet-5-5 when
no model is named. Every invocation is appended once, as one JSON line, to
the file named by REPLAY_FAKE_LOG, with its arguments, working directory,
model, the whole prompt and the edits it applied, if any.

REPLAY_FAKE_EDIT, when set, names a JSON object mapping a 1-based invocation
index to one edit directive {"path": ..., "text": ...} or a list of them.
The invocation whose index is a key writes each `text` to its `path` inside
its working directory before anything else; every other invocation touches
no file. The index is the count of non-empty lines already in REPLAY_FAKE_LOG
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
edited = []
edits_text = os.environ.get("REPLAY_FAKE_EDIT")
if edits_text:
    wanted = json.loads(edits_text).get(str(prior + 1))
    if isinstance(wanted, dict):
        wanted = [wanted]
    for directive in wanted or []:
        target = os.path.join(os.getcwd(), directive["path"])
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\\n") as handle:
            handle.write(directive["text"])
        edited.append(directive["path"])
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
    base = Path(tempfile.gettempdir()) / "replay474-inputs-tests"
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


def build_fixture_repo(scratch, *, bug_on_root_commit=False):
    """A committed repository with the bug on its last commit, plus the fix
    and test patches as text. Returns (repo, pre_sha, fix_patch, test_patch).

    src/app.py carries the bug (f returns 0); the fix patch changes it to
    return 1; the test patch adds tests/test_fix.py, which fails on the
    buggy state and passes on the fixed state. With bug_on_root_commit the
    buggy state is the repository's only commit, so the copy's history has
    no parent for any diff command to fall back on. Untouched files carry
    distinctive marker text so a prompt that shows them is caught.
    """
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    if bug_on_root_commit:
        _write(repo / "src" / "app.py", "def f():\n    return 0\n")
        _write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
        _write(repo / "README.md", "fixture-readme-marker\n")
        _write(repo / ".gitignore", "cache/\n")
        git(repo, "init", "-q")
        pre_sha = _commit(repo, "pre-fix: the bug lives here")
    else:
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


def build_multi_file_repo(scratch):
    """A committed repository whose buggy state spans two files, with a fix
    patch that touches both. Returns (repo, pre_sha, fix_patch, test_patch)."""
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    _write(repo / "src" / "app.py", "def f():\n    return 1\n")
    _write(repo / "src" / "util.py", 'UTIL = "FIXED_UTIL"\n')
    _write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
    _write(repo / "README.md", "fixture-readme-marker\n")
    _write(repo / ".gitignore", "cache/\n")
    git(repo, "init", "-q")
    _commit(repo, "initial")
    _write(repo / "src" / "app.py", "def f():\n    return 0\n")
    _write(repo / "src" / "util.py", 'UTIL = "BUGGY_UTIL"\n')
    pre_sha = _commit(repo, "pre-fix: the bug lives here")
    fix_patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def f():\n"
        "-    return 0\n"
        "+    return 1\n"
        "diff --git a/src/util.py b/src/util.py\n"
        "--- a/src/util.py\n"
        "+++ b/src/util.py\n"
        "@@ -1 +1 @@\n"
        '-UTIL = "BUGGY_UTIL"\n'
        '+UTIL = "FIXED_UTIL"\n'
    )
    test_patch = (
        "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/tests/test_fix.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+def test_fix_state():\n"
        "+    assert True\n"
    )
    return repo, pre_sha, fix_patch, test_patch


def build_creation_fixture_repo(scratch):
    """A committed repository whose fix patch only creates one file, so the
    touched file has no buggy version in the checkout. Returns
    (repo, pre_sha, fix_patch, test_patch)."""
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    _write(repo / "src" / "app.py", "def f():\n    return 1\n")
    _write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
    _write(repo / "README.md", "fixture-readme-marker\n")
    _write(repo / ".gitignore", "cache/\n")
    git(repo, "init", "-q")
    pre_sha = _commit(repo, "pre-fix state")
    fix_patch = (
        "diff --git a/src/new_feature.py b/src/new_feature.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/src/new_feature.py\n"
        "@@ -0,0 +1,1 @@\n"
        "+FIXED_SENTINEL = \"fixed-line-marker\"\n"
    )
    test_patch = (
        "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/tests/test_fix.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+def test_fix_state():\n"
        "+    assert True\n"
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
        "model": SHIPPED_CHECKER_MODEL,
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
    """The REPLAY_FAKE_EDIT value: invocation index to one or more edits.

    An item is one edit directive {"path": ..., "text": ...}, or a list of
    them for one builder invocation that changes several files. The builder
    session of each run index is scripted to write them, so the attempt is a
    real change the checks then judge."""
    directives = {}
    for index, edits in pairs:
        directives[str(index)] = edits if isinstance(edits, list) else [edits]
    return json.dumps(directives)


def build_command(pool, tasks, root, private_root, fake, runs=None, repos=None):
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
    if repos is not None:
        command += ["--repos", str(repos)]
    return command


def run_replay(pool, tasks, root, private_root, fake, runs=None, repos=None, extra_env=None):
    """Run the plan's entry point as a subprocess; returns the result."""
    env = dict(os.environ)
    env.update(extra_env or {})
    return subprocess.run(
        build_command(pool, tasks, root, private_root, fake, runs=runs, repos=repos),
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


def dirs_under(root):
    """The directories directly under `root`."""
    return sorted(entry.path for entry in os.scandir(root) if entry.is_dir())


def norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def check_ok_record(record, root):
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
    there, and no fix line, no attempt line, no test patch path, no
    untouched file's content and no git-history command text is."""
    assert ISSUE_MARKER in prompt, "the builder prompt carries no task issue text:\n%s" % prompt
    assert "return 1" not in prompt, "the builder prompt carries the fix's own line:\n%s" % prompt
    assert "return 2" not in prompt, (
        "the builder prompt carries the attempt before it was made:\n%s" % prompt
    )
    assert "test_fix.py" not in prompt, "the builder prompt carries the test patch's path:\n%s" % prompt
    assert "fixture-readme-marker" not in prompt, (
        "the builder prompt carries a file the change does not touch:\n%s" % prompt
    )
    assert "git show" not in prompt, "the builder prompt carries a git show command:\n%s" % prompt
    assert "..HEAD" not in prompt, "the builder prompt carries a git-history diff command:\n%s" % prompt


def check_checking_prompt(prompt):
    """The prompt rules the three checking stations must satisfy: the task
    text and the attempt's change are there, framed as the builder's attempt
    against the pre-fix state, and no fix line, no test patch path, no
    untouched file's content and no git-history command text is."""
    assert ISSUE_MARKER in prompt, "the prompt carries no task issue text:\n%s" % prompt
    assert "src/app.py" in prompt, "the prompt does not name the attempt's file:\n%s" % prompt
    assert "return 2" in prompt, "the prompt does not show the attempt's added line:\n%s" % prompt
    assert "return 0" in prompt, "the prompt does not show the attempt diff's pre-fix line:\n%s" % prompt
    assert "builder's attempt" in prompt, (
        "the prompt does not frame the change as the builder's attempt:\n%s" % prompt
    )
    assert "return 1" not in prompt, "the prompt carries the fix's own line:\n%s" % prompt
    assert "test_fix.py" not in prompt, "the prompt carries the test patch's path:\n%s" % prompt
    assert "fixture-readme-marker" not in prompt, (
        "the prompt carries a file the attempt does not touch:\n%s" % prompt
    )
    assert "git show" not in prompt, "the prompt carries a git show command:\n%s" % prompt
    assert "..HEAD" not in prompt, "the prompt carries a git-history diff command:\n%s" % prompt


def test_prompts_show_the_builders_attempt_and_never_the_fix(scratch):
    """Adversarial where: a station is handed the fix patch's own lines, the
    test patch, a git-history diff or nothing at all, instead of the
    builder's attempt, so the replay leaks the answer into the prompts or
    blinds the stations. One bug at one run whose builder is scripted to
    write a non-fixing change: the builder prompt carries the task's issue
    text and none of the hidden markers, the three checking prompts carry the
    attempt's change framed as the builder's attempt against the pre-fix
    state, and no prompt carries the fix's line, the test patch's path or an
    untouched file's content; all five station records are ok."""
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
            "REPLAY_FAKE_EDIT": make_edit_directives((1, APP_EDIT)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    assert sorted(record["station"] for record in records) == sorted(STATIONS)
    for record in records:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        check_checking_prompt(entry["prompt"])
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_a_root_commit_checkout_never_shows_untouched_files(scratch):
    """Adversarial where: a checkout whose history has no parent makes the
    driver fall back to `git show HEAD` and hand the station the whole
    bug-introducing commit, untouched files included, as a diff. One bug at
    one run on a repository whose pre-fix commit is its root commit, with
    the builder scripted to attempt a change: the run completes, the
    checking prompts carry the attempt's change and never the README's or
    the test file's marker text (which `git show HEAD` would have shown),
    and all five station records are ok."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch, bug_on_root_commit=True)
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
            "REPLAY_FAKE_EDIT": make_edit_directives((1, APP_EDIT)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        check_checking_prompt(entry["prompt"])
        assert "def test_basic()" not in entry["prompt"], (
            "the prompt carries the untouched test file's contents, as git show HEAD would:\n%s"
            % entry["prompt"]
        )


def test_every_file_the_attempt_touches_reaches_the_checks(scratch):
    """Adversarial where: an attempt that changes several files shows the
    checking stations only one of them, so the change the checks review is
    incomplete. One bug at one run whose builder rewrites two files: every
    checking prompt carries both files' hunks and neither fixed line, and
    all five station records are ok."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_multi_file_repo(scratch)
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
            "REPLAY_FAKE_EDIT": make_edit_directives((
                1,
                [APP_EDIT, {"path": "src/util.py", "text": ATTEMPT_UTIL}],
            )),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        prompt = entry["prompt"]
        assert ISSUE_MARKER in prompt, "the prompt carries no task issue text:\n%s" % prompt
        assert "src/app.py" in prompt and "src/util.py" in prompt, (
            "the prompt does not name every file the attempt touches:\n%s" % prompt
        )
        assert "return 2" in prompt, "the prompt misses app.py's attempt line:\n%s" % prompt
        assert "ATTEMPT_UTIL" in prompt, "the prompt misses util.py's attempt line:\n%s" % prompt
        assert "return 1" not in prompt, "the prompt carries the fix's own line:\n%s" % prompt
        assert "FIXED_UTIL" not in prompt, "the prompt carries util.py's fixed line:\n%s" % prompt
        assert "fixture-readme-marker" not in prompt, (
            "the prompt carries a file the attempt does not touch:\n%s" % prompt
        )


def test_a_fix_that_creates_a_file_never_leaks_the_fixed_contents(scratch):
    """Adversarial where: a fix whose patch only creates a file leaks the
    created file's fixed contents into the prompts, or an attempt that
    creates a file is dropped from the change the checks see. One bug at one
    run whose builder creates its own new file: every checking prompt names
    the attempt's created path, shows it as a new file and carries none of
    the fix's lines, and all five station records are ok."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_creation_fixture_repo(scratch)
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
            "REPLAY_FAKE_EDIT": make_edit_directives((
                1,
                {"path": "src/builder_feature.py", "text": 'BUILDER_MARKER = "builder-line-marker"\n'},
            )),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    check_builder_prompt(entries[0]["prompt"])
    for entry in entries[1:]:
        prompt = entry["prompt"]
        assert ISSUE_MARKER in prompt, "the prompt carries no task issue text:\n%s" % prompt
        assert "src/builder_feature.py" in prompt, (
            "the prompt does not name the attempt's created path:\n%s" % prompt
        )
        assert "new file mode" in prompt, (
            "the prompt does not show the attempt's created file as new:\n%s" % prompt
        )
        assert "builder-line-marker" in prompt, (
            "the prompt misses the attempt's created file contents:\n%s" % prompt
        )
        assert "fixed-line-marker" not in prompt, (
            "the prompt carries the fix's created file contents:\n%s" % prompt
        )


def test_repos_dir_maps_the_rows_owner_name_to_the_local_clone(scratch):
    """Adversarial where: a manifest row (no `repository`, only the remote
    owner/name in `repo`, the shape pool.py writes) is refused instead of
    resolved through --repos, so the replay can never run on the pool's own
    output. One row `acme/widget` at one run with --repos DIR and the clone
    at DIR/acme__widget, its builder scripted to attempt a change: all five
    station records are ok, the copies come from that clone (the tester-pre
    record counts the repository's own test file), and the sessions ran on
    copies under the marked root."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    repos_dir = scratch / "repos"
    repos_dir.mkdir()
    shutil.copytree(repo, repos_dir / "acme__widget")
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row("bug-1", "acme/widget", pre_sha, fix_patch, test_patch)])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1, repos=repos_dir,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, APP_EDIT)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        check_ok_record(record, root)
    tester_pre = [record for record in records if record["station"] == "tester-pre"]
    assert tester_pre and tester_pre[0].get("tests", {}).get("files") == 1, (
        "the tester-pre record does not count the mapped clone's test file: %s"
        % json.dumps(tester_pre)
    )
    entries = read_fake_log(log)
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    for entry in entries:
        assert ISSUE_MARKER in entry["prompt"], "a session prompt lost the task text"
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_repos_dir_absent_clone_fails_that_row_with_named_records_and_the_batch_moves_on(scratch):
    """Adversarial where: a row whose clone is absent aborts the whole batch
    or fails silently, so one missing clone wastes a window or hides a hole
    in the baseline. Two rows at one run: `acme/widget` has no clone under
    the --repos dir and `acme/gadget` does, its builder scripted to attempt
    a change. The widget rows fail with one named record per station (the
    builder included) whose reason names the absent clone path; the gadget
    rows are ok; no session runs for widget; the batch exits 0."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    repos_dir = scratch / "repos"
    repos_dir.mkdir()
    shutil.copytree(repo, repos_dir / "acme__gadget")
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [
        make_pool_row("bug-1", "acme/widget", pre_sha, fix_patch, test_patch),
        make_pool_row("bug-2", "acme/gadget", pre_sha, fix_patch, test_patch),
    ])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-1")
    write_task(tasks, "bug-2")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1, repos=repos_dir,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, APP_EDIT)),
        },
    )
    assert proc.returncode == 0, (
        "the batch did not move on past the absent clone: rc=%s\nstdout=%s\nstderr=%s"
        % (proc.returncode, proc.stdout, proc.stderr)
    )
    output = proc.stdout + "\n" + proc.stderr
    assert "acme__widget" in output, "the absent clone is not reported:\n%s" % output
    records = read_records(pool)
    assert len(records) == 10, "want 10 records (2 rows, 5 stations at 1 run), got %d" % len(records)
    widget = [record for record in records if record["bug"] == "bug-1"]
    gadget = [record for record in records if record["bug"] == "bug-2"]
    assert len(widget) == 5 and len(gadget) == 5, (
        "records per row: widget %d, gadget %d, want 5 and 5" % (len(widget), len(gadget))
    )
    assert sorted(record["station"] for record in widget) == sorted(STATIONS), (
        "the absent-clone row did not fail every station: %s"
        % sorted(record["station"] for record in widget)
    )
    for record in widget:
        assert record["status"] == "failed", "absent-clone record not failed: %s" % json.dumps(record)
        assert "reason" in record, "absent-clone record carries no reason: %s" % json.dumps(record)
        assert "acme/widget" in record["reason"], (
            "the reason does not name the row's owner/name: %s" % json.dumps(record)
        )
        assert str(repos_dir / "acme__widget") in record["reason"], (
            "the reason does not name the absent clone path: %s" % json.dumps(record)
        )
        assert "absent" in record["reason"], (
            "the reason does not say the clone is absent: %s" % json.dumps(record)
        )
        assert set(record) <= set(CORE_FIELDS) | {"reason"}, (
            "the failed record carries result fields; its results must be excluded: %s"
            % json.dumps(record)
        )
    for record in gadget:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, (
        "want 4 sessions (the gadget row's only), got %d" % len(entries)
    )
    for entry in entries:
        assert "bug-2" in entry["cwd"], (
            "a session ran outside the gadget row's copies: %s" % entry["cwd"]
        )
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_a_row_without_repository_and_without_repos_fails_with_named_records(scratch):
    """Adversarial where: a manifest row with no local clone and no --repos
    flag aborts the batch or fails without naming the row, instead of failing
    that row with a named record. One row at one run, no --repos: the five
    station records are failed, each reason names the row's owner/name and
    asks for --repos, no session runs, and the batch exits 0."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [make_pool_row("bug-1", "acme/widget", pre_sha, fix_patch, test_patch)])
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
        "the batch did not move on past the unresolvable row: rc=%s\nstdout=%s\nstderr=%s"
        % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    assert sorted(record["station"] for record in records) == sorted(STATIONS), (
        "the unresolvable row did not fail every station: %s"
        % sorted(record["station"] for record in records)
    )
    for record in records:
        assert record["status"] == "failed", "record not failed: %s" % json.dumps(record)
        assert "reason" in record, "record carries no reason: %s" % json.dumps(record)
        assert "acme/widget" in record["reason"], (
            "the reason does not name the row's owner/name: %s" % json.dumps(record)
        )
        assert "--repos" in record["reason"], (
            "the reason does not ask for --repos: %s" % json.dumps(record)
        )
        assert set(record) <= set(CORE_FIELDS) | {"reason"}, (
            "the failed record carries result fields; its results must be excluded: %s"
            % json.dumps(record)
        )
    assert read_fake_log(log) == [], "a session ran for the unresolvable row"
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_a_row_without_fix_patch_text_records_the_refusal_and_skips_its_checks(scratch):
    """Adversarial where: a row whose copy the sandbox refuses (here, no fix
    patch text, which the grading copy must hold) runs sessions blind or
    fails silently instead of naming the refusal on every station record, so
    one bad row hides a hole in the baseline. One row at one run whose row
    carries no patch field: the builder and the pre-build tester records are
    failed, each reason names the missing fix patch text, the three checking
    records are skipped (they have no attempt to judge), no session runs,
    and the batch moves on."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    row = make_pool_row(
        "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
    )
    row.pop("patch")
    write_pool(pool, [row])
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
        "the batch did not move on past the row without a fix patch: rc=%s\nstdout=%s\nstderr=%s"
        % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    assert sorted(record["station"] for record in records) == sorted(STATIONS), (
        "the row without a fix patch did not record every station: %s"
        % sorted(record["station"] for record in records)
    )
    by_station = {record["station"]: record for record in records}
    for station in ("builder", "tester-pre"):
        record = by_station[station]
        assert record["status"] == "failed", "record not failed: %s" % json.dumps(record)
        assert "reason" in record, "record carries no reason: %s" % json.dumps(record)
        assert "fix_patch" in record["reason"], (
            "the reason does not name the missing fix patch text: %s" % json.dumps(record)
        )
        assert set(record) <= set(CORE_FIELDS) | {"reason"}, (
            "the failed record carries result fields; its results must be excluded: %s"
            % json.dumps(record)
        )
    for station in ("builder-review", "tester-post", "validator"):
        record = by_station[station]
        assert record["status"] == "skipped", (
            "a checking record of a refused row is %r, want skipped: %s"
            % (record.get("status"), json.dumps(record))
        )
    assert read_fake_log(log) == [], "a session ran for the row without a fix patch"
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_a_row_whose_task_file_is_missing_fails_every_station_with_a_named_reason_and_the_batch_moves_on(scratch):
    """Adversarial where: a row whose task file the tasks dir does not hold
    aborts the whole batch through the task reader's refusal, so one missing
    task file wastes a window instead of failing its own row. Two rows at
    one run: bug-1 has no task file and bug-2 has one, its builder scripted
    to attempt a change. The bug-1 rows fail with one named record per
    station whose reason names the missing task file path; the bug-2 rows
    are ok; no session runs for bug-1; the batch exits 0."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, [
        make_pool_row(
            "bug-1", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
        ),
        make_pool_row(
            "bug-2", "fixture/fixture-repo", pre_sha, fix_patch, test_patch, repository=repo,
        ),
    ])
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks, "bug-2")
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, APP_EDIT)),
        },
    )
    assert proc.returncode == 0, (
        "the batch did not move on past the missing task file: rc=%s\nstdout=%s\nstderr=%s"
        % (proc.returncode, proc.stdout, proc.stderr)
    )
    output = proc.stdout + "\n" + proc.stderr
    assert "bug-1.md" in output, "the missing task file is not reported:\n%s" % output
    records = read_records(pool)
    assert len(records) == 10, "want 10 records (2 rows, 5 stations at 1 run), got %d" % len(records)
    missing = [record for record in records if record["bug"] == "bug-1"]
    present = [record for record in records if record["bug"] == "bug-2"]
    assert len(missing) == 5 and len(present) == 5, (
        "records per row: bug-1 %d, bug-2 %d, want 5 and 5" % (len(missing), len(present))
    )
    assert sorted(record["station"] for record in missing) == sorted(STATIONS), (
        "the missing-task row did not fail every station: %s"
        % sorted(record["station"] for record in missing)
    )
    for record in missing:
        assert record["status"] == "failed", "missing-task record not failed: %s" % json.dumps(record)
        assert "reason" in record, "missing-task record carries no reason: %s" % json.dumps(record)
        assert "bug-1" in record["reason"], (
            "the reason does not name the row's bug: %s" % json.dumps(record)
        )
        assert "no task file" in record["reason"], (
            "the reason does not say the task file is missing: %s" % json.dumps(record)
        )
        assert str(tasks / "bug-1.md") in record["reason"], (
            "the reason does not name the missing task file path: %s" % json.dumps(record)
        )
        assert set(record) <= set(CORE_FIELDS) | {"reason"}, (
            "the failed record carries result fields; its results must be excluded: %s"
            % json.dumps(record)
        )
    for record in present:
        check_ok_record(record, root)
    entries = read_fake_log(log)
    assert len(entries) == 4, (
        "want 4 sessions (the bug-2 row's only), got %d" % len(entries)
    )
    for entry in entries:
        assert "bug-2" in entry["cwd"], (
            "a session ran outside the bug-2 row's copies: %s" % entry["cwd"]
        )
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)
