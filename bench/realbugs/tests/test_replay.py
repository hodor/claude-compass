"""Contract tests for bench/realbugs/replay.py (TASK-474, updated by TASK-511).

Adversarial themes: a driver that writes fewer station records than the runs
it was told, drops a station or a bug, records no model or family on a row,
runs the measured validator on a cheaper model than the one it shipped with,
lets two stations share one copy, hides a tampered copy instead of marking it
failed, or cannot pick a killed batch back up from its progress file.

TASK-511 changes what the checking stations judge: every run index starts
with a builder session that tries to fix the bug from its task in a confined
copy, the attempt is graded by the real fix's hidden test before any check
sees it, and the review, the post-build tester and the validator then judge
that attempt's diff, never the untouched files and never the attempt's
grade.

The post-build tester station added the last five tests, which pin the
defect classes only the implementation reveals: patch-derived file names
that escape the copy and leak the fix patch or the test patch into the
prompts, real patch shapes the fixed-state build must survive (mode-only
changes, git-quoted paths, renames), a repository file that is not valid
UTF-8, and the untouched proof's allowance for the post-build tester's own
test files.

Module contract the tests pin:

replay.py run
    --pool POOL        the JSONL pool manifest written by pool.py
    --tasks DIR        the task files written by taskwriter.py
    --runs N           station runs per bug, default 3 (the final-check
                       measure passes 10)
    --root DIR         the marked root the blind copies live under
    --private-root DIR the isolated session configuration root
    --claude-cmd CMD   the session command override the fixture sessions use;
                       the value is split into an argument list (shlex.split)
                       and resolved through the headless launcher, as the
                       ablation harness's claude_cmd is; without it the real
                       claude command runs

One completed run leaves `<pool dir>/progress.jsonl`, one JSON object per
line, one station record per line, with these fields:

    bug      the pool row's instance id
    station  one of builder, tester-pre, builder-review, tester-post,
             validator
    run      the run index within the station, 1-based
    copy     the absolute path of the copy that run used
    model    the model the session or the mechanical run reports
    family   the model family of that run
    status   "ok", "skipped", or "failed" with a "reason" field naming the
             problem

The builder station runs first in its run index; its record adds
`attempt_diff`, the absolute path of the saved attempt diff (empty for a
no-change attempt, which saves none), and `attempt_grade`, one of
`passes-hidden-test`, `fails-hidden-test`, `no-change` or `not-built`. A
no-change or not-built attempt records its run's three checking stations
skipped, never run.

The measured checker is the validator and it stays on its shipped model:
the harness's shipped measured-checker model is claude-opus-5-5 (pool.py's
DEFAULT_MODEL); the volume stations, the builder included, run on the
shipped sonnet tier. Copies live under the marked root, every station has
its own copy (two stations never share one), a completed run leaves no copy
folder behind, a run whose copy fails the byte-for-byte proof is marked
failed with its results excluded and the failure reported, and a killed run
resumes from the progress file after the next start deletes the leftovers.

Pool row fields the tests write (the union of the names the sibling modules
read): instance_id/issue_id, repo/repository, base_commit/pre_fix_commit,
patch/fix_patch, test_patch, problem_statement, collection, model, cutoff.

The tests drive the module through its CLI as a subprocess and never import
it, so the pre-build contract is checkable while the module does not exist.
Every session is a fixture script that replays one clean done session and
never a real model.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugin" / "cli"))

import proctree  # noqa: E402
import runtmp  # noqa: E402
import tmplib  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
REPLAY_PY = REALBUGS_DIR / "replay.py"

STATIONS = ("builder", "tester-pre", "builder-review", "tester-post", "validator")
SHIPPED_CHECKER_MODEL = "claude-opus-5-5"
ATTEMPT_APP = "def f():\n    return 2\n"
CORE_FIELDS = ("bug", "station", "run", "copy", "model", "family", "status")
ISSUE_MARKER = "listing shows stale rows"
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md")
MARKER_FILE = ".compass-realbugs-copies"

FAKE_CLAUDE_SOURCE = '''"""A fixture `claude` that replays one clean done session, never a real model.

Reads the prompt from stdin and emits a stream-json session: a system init
event, one assistant event and one success result event. The model it
reports is the value after `--model` in its arguments (a tier alias resolves
like the project's own model table resolves it), or claude-sonnet-5-5 when
no model is named. Every invocation is appended as one JSON line to the file
named by REPLAY_FAKE_LOG, with its arguments, working directory, model, the
whole prompt and whether it responded.

Fixture controls, all read from the environment:

- REPLAY_FAKE_EDIT - a JSON object mapping a 1-based invocation index to an
  edit directive {"path": "src/app.py", "text": "..."}; the invocation whose
  index is a key writes `text` to `path` inside its working directory before
  anything else, standing in for the builder's attempt.
- REPLAY_FAKE_TAMPER_AT - an invocation index; that invocation also appends
  a marker line to src/app.py in its working directory, so exactly one
  session tampers with the copy and the byte-for-byte proof can catch it.
- REPLAY_FAKE_STALL_AT - an invocation index; that invocation is logged as
  not responded, then sleeps far past any session timeout, simulating a
  session a killed run left hanging.
"""

import json
import os
import sys
import tempfile
import time

TIERS = {
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
}

log_path = os.environ.get("REPLAY_FAKE_LOG")
stall_at = int(os.environ.get("REPLAY_FAKE_STALL_AT", "0") or "0")
tamper_at = int(os.environ.get("REPLAY_FAKE_TAMPER_AT", "0") or "0")
prompt = sys.stdin.read()
argv = sys.argv[1:]
model = "claude-sonnet-5-5"
for index, argument in enumerate(argv):
    if argument == "--model" and index + 1 < len(argv):
        model = TIERS.get(argv[index + 1], argv[index + 1])
invocation = 0
if log_path and os.path.exists(log_path):
    with open(log_path, "r", encoding="utf-8") as handle:
        invocation = sum(1 for line in handle if line.strip())
invocation += 1
edited = None
edits_text = os.environ.get("REPLAY_FAKE_EDIT")
if edits_text:
    directive = json.loads(edits_text).get(str(invocation))
    if directive:
        target = os.path.join(os.getcwd(), directive["path"])
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\\n") as handle:
            handle.write(directive["text"])
        edited = directive["path"]
tampered = False
if tamper_at and invocation == tamper_at:
    with open(os.path.join(os.getcwd(), "src", "app.py"), "a", encoding="utf-8") as handle:
        handle.write("# tampered by the fixture session\\n")
    tampered = True
entry = {
    "invocation": invocation,
    "pid": os.getpid(),
    "argv": argv,
    "cwd": os.getcwd(),
    "model": model,
    "prompt": prompt,
    "tampered": tampered,
    "edited": edited,
    "responded": False,
}
if stall_at and invocation == stall_at:
    entry["pid"] = os.getpid()
    if log_path:
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\\n")
    os.chdir(tempfile.gettempdir())
    time.sleep(120)
    sys.exit(0)
session_id = "fixture-session-%d" % invocation
print(json.dumps({
    "type": "system", "subtype": "init", "cwd": os.getcwd(),
    "session_id": session_id, "model": model,
}))
print(json.dumps({
    "type": "assistant",
    "message": {
        "id": "msg-%d" % invocation, "type": "message", "role": "assistant",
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
    entry["responded"] = True
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\\n")
sys.exit(0)
'''

FAKE_CLAUDE_WRITER_SOURCE = '''"""A fixture `claude` that writes one file when the tester agent runs, then replays one clean done session.

Reads the prompt from stdin and emits a stream-json session: a system init
event, one assistant event and one success result event. When its arguments
hold `--agent tester` and REPLAY_FAKE_WRITE names a path, the file named by
REPLAY_FAKE_WRITE (relative to the working directory) gets one marker line
appended, its folders created first; the write stands in for the post-build
tester's own file. REPLAY_FAKE_EDIT, when set, names a JSON object mapping a
1-based invocation index to an edit directive {"path": ..., "text": ...};
the invocation whose index is a key writes `text` to `path` inside its
working directory before anything else, standing in for the builder's
attempt. The model it reports is the value after `--model` in its arguments
(a tier alias resolves like the project's own model table resolves it), or
claude-sonnet-5-5 when no model is named. Every invocation is appended once,
as one JSON line, to the file named by REPLAY_FAKE_LOG, with its arguments,
working directory, model, the whole prompt, whether it edited, whether it
wrote and whether it responded. A real model never runs.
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
write_path = os.environ.get("REPLAY_FAKE_WRITE")
prompt = sys.stdin.read()
argv = sys.argv[1:]
model = "claude-sonnet-5-5"
agent = None
for index, argument in enumerate(argv):
    if argument == "--model" and index + 1 < len(argv):
        model = TIERS.get(argv[index + 1], argv[index + 1])
    if argument == "--agent" and index + 1 < len(argv):
        agent = argv[index + 1]
invocation = 0
if log_path and os.path.exists(log_path):
    with open(log_path, "r", encoding="utf-8") as handle:
        invocation = sum(1 for line in handle if line.strip())
invocation += 1
edited = None
edits_text = os.environ.get("REPLAY_FAKE_EDIT")
if edits_text:
    directive = json.loads(edits_text).get(str(invocation))
    if directive:
        target = os.path.join(os.getcwd(), directive["path"])
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\\n") as handle:
            handle.write(directive["text"])
        edited = directive["path"]
wrote = False
if write_path and agent == "tester":
    target = os.path.join(os.getcwd(), write_path)
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(target, "a", encoding="utf-8") as handle:
        handle.write("# written by the fixture tester session\\n")
    wrote = True
session_id = "fixture-writer-session"
print(json.dumps({
    "type": "system", "subtype": "init", "cwd": os.getcwd(),
    "session_id": session_id, "model": model,
}))
print(json.dumps({
    "type": "assistant",
    "message": {
        "id": "msg-fixture-writer", "type": "message", "role": "assistant",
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
            "argv": argv, "cwd": os.getcwd(), "model": model,
            "prompt": prompt, "edited": edited, "wrote": wrote, "responded": True,
        }) + "\\n")
sys.exit(0)
'''


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "replay474-tests"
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


def require_clean_temp(tmp_path):
    """Skip when the temporary base itself would trip the sandbox's checks."""
    probe = Path(os.path.abspath(tmp_path))
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    done = subprocess.run(
        ["git", "-C", str(probe), "rev-parse", "--is-inside-work-tree"],
        capture_output=True, text=True,
    )
    if done.returncode == 0 and done.stdout.strip() == "true":
        pytest.skip("the temporary folder is inside a git work tree")
    here = Path(os.path.abspath(tmp_path))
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


def build_fixture_repo(scratch):
    """A committed repository with the bug on its last commit, plus the fix
    and test patches as text. Returns (repo, pre_sha, fix_patch, test_patch).

    src/app.py carries the bug (f returns 0); the fix patch changes it to
    return 1; the test patch adds tests/test_fix.py, which fails on the
    buggy state and passes on the fixed state. Files are written with LF
    line endings so the patches apply cleanly on every platform.
    """
    def write(path, text):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)

    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    write(repo / "src" / "app.py", "def f():\n    return 1\n")
    write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
    write(repo / "README.md", "fixture\n")
    write(repo / ".gitignore", "cache/\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "initial")
    write(repo / "src" / "app.py", "def f():\n    return 0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "pre-fix: the bug lives here")
    pre_sha = git(repo, "rev-parse", "HEAD")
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


def write_pool(pool_path, repo, pre_sha, fix_patch, test_patch):
    """A one-row JSONL pool manifest naming the fixture bug, carrying both
    field spellings the sibling modules read."""
    row = {
        "instance_id": "bug-1",
        "issue_id": "bug-1",
        "repo": "fixture/fixture-repo",
        "repository": str(repo),
        "base_commit": pre_sha,
        "pre_fix_commit": pre_sha,
        "patch": fix_patch,
        "fix_patch": fix_patch,
        "test_patch": test_patch,
        "problem_statement": (
            "The widget " + ISSUE_MARKER + ".\n"
            "The listing is rebuilt from the query log but misses entries.\n"
        ),
        "collection": "live",
        "model": SHIPPED_CHECKER_MODEL,
        "cutoff": "included",
    }
    with open(pool_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row) + "\n")


def write_task(tasks_dir):
    """One task file for bug-1 in taskwriter's shape: frontmatter, a task
    line in the planner's format and the issue text."""
    text = (
        "---\n"
        "instance_id: bug-1\n"
        "label: complete\n"
        "writer_model: claude-sonnet-5-5\n"
        "writer_kind: template\n"
        "---\n"
        "\n"
        "- [ ] TASK-bug-1: deliver what the issue below asks for - complexity: M, depends_on: none, files: [fixture/fixture-repo]\n"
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
    )
    with open(tasks_dir / "bug-1.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_fake_claude(scratch):
    """Write the fixture session script and return its path."""
    path = scratch / "fake_claude.py"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(FAKE_CLAUDE_SOURCE)
    return path


def write_writer_fake(scratch):
    """Write the fixture writer session script and return its path."""
    path = scratch / "fake_writer.py"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(FAKE_CLAUDE_WRITER_SOURCE)
    return path


def make_edit_directives(*pairs):
    """The REPLAY_FAKE_EDIT value: invocation index to an src/app.py edit.

    The builder session of each run index is scripted to write the text, so
    the attempt is a real change the checks then judge."""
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
        build_command(pool, tasks, root, private_root, fake, runs),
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
    for line in Path(log).read_text(encoding="utf-8").splitlines():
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


def check_records(records, root):
    """The field, status and copy rules every station record must satisfy."""
    for record in records:
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["bug"] == "bug-1", "record names the wrong bug: %s" % json.dumps(record)
        assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
        assert isinstance(record["model"], str) and record["model"].strip(), (
            "record names no model: %s" % json.dumps(record)
        )
        assert isinstance(record["family"], str) and record["family"].strip(), (
            "record names no family: %s" % json.dumps(record)
        )
        assert os.path.isabs(record["copy"]), "copy path not absolute: %s" % record["copy"]
        assert norm(record["copy"]).startswith(norm(root)), (
            "copy %r is outside the marked root %r" % (record["copy"], root)
        )


def test_one_bug_at_three_runs_yields_three_records_per_station_each_naming_its_model(scratch):
    """Adversarial where: the driver writes fewer station records than the
    runs it was told, drops a station, records no model or family on a row,
    moves the measured validator off its shipped model, lets two stations
    share one copy, or leaves copy folders behind, so the baseline counts
    and the later grading read wrong numbers. One bug at the default 3 runs,
    each run's builder scripted to attempt a change: 3 records per station
    and 1 for the mechanical tester-pre, which runs once per bug in run 1,
    5 stations with the builder first in each run index, each naming its
    bug, station, run, copy, model and family; the validator records name
    the shipped measured checker model; the copy sets of different stations
    are disjoint; and no copy folder remains under the marked root."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives(
                (1, ATTEMPT_APP), (5, ATTEMPT_APP), (9, ATTEMPT_APP),
            ),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 13, (
        "want 13 records (4 stations at 3 runs, tester-pre once), got %d" % len(records)
    )
    check_records(records, root)
    by_station = {}
    for record in records:
        by_station.setdefault(record["station"], []).append(record)
    assert set(by_station) == set(STATIONS), (
        "stations %r, want %r" % (sorted(by_station), list(STATIONS))
    )
    for station in STATIONS:
        rows = by_station[station]
        want = [1] if station == "tester-pre" else [1, 2, 3]
        assert sorted(row["run"] for row in rows) == want, (
            "%s runs %r, want %r" % (station, sorted(row["run"] for row in rows), want)
        )
    assert all(
        row["model"] == SHIPPED_CHECKER_MODEL for row in by_station["validator"]
    ), "validator records name %r, want the shipped %r" % (
        sorted(set(row["model"] for row in by_station["validator"])), SHIPPED_CHECKER_MODEL
    )
    copies = {station: {norm(row["copy"]) for row in rows} for station, rows in by_station.items()}
    for first in STATIONS:
        for second in STATIONS:
            if first >= second:
                continue
            shared = copies[first] & copies[second]
            assert not shared, "%s and %s share copy paths: %s" % (first, second, sorted(shared))
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)
    assert (Path(root) / MARKER_FILE).is_file(), "the marked root has no marker file"
    entries = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert len(entries) == 12, (
        "want 12 sessions (builder + 3 checks per run over 3 runs), got %d" % len(entries)
    )
    prompts = "\n".join(entry.get("prompt", "") for entry in entries)
    assert ISSUE_MARKER in prompts, "no session prompt carries the task's issue text"
    assert "src/app.py" in prompts, "no session prompt carries the diff a station must see"


def test_tampered_copy_is_marked_failed_and_its_results_are_excluded(scratch):
    """Adversarial where: a session that changes a source file between the
    manifest and the proof goes unnoticed, is retried silently, or keeps its
    results in the counts, so a tampered copy pollutes the measurement. The
    builder's copy is exempt from the proof (its change is the attempt), so
    the tamper lands on a checking station. One bug at one run whose builder
    is scripted to attempt a change and whose review session tampers: exactly
    one station record is marked failed, its reason names the tampered file,
    it carries no result fields beyond the core schema, the other four
    records are ok, the failure is reported on the run's output, and no
    session is retried."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, ATTEMPT_APP)),
            "REPLAY_FAKE_TAMPER_AT": "2",
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    output = proc.stdout + "\n" + proc.stderr
    assert "src/app.py" in output, "the tamper failure is not reported:\n%s" % output
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    failed = [record for record in records if record["status"] != "ok"]
    assert len(failed) == 1, "want exactly one failed record, got %s" % json.dumps(failed)
    bad = failed[0]
    assert "reason" in bad and "src/app.py" in bad["reason"], (
        "the failed record's reason does not name the tampered file: %s" % json.dumps(bad)
    )
    assert set(bad) <= set(CORE_FIELDS) | {"reason"}, (
        "the failed record carries result fields; its results must be excluded: %s" % json.dumps(bad)
    )
    entries = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert len(entries) == 4, (
        "a failed station was retried: %d sessions, want 4 (builder + 3 checks)" % len(entries)
    )
    tampering = [entry for entry in entries if entry.get("tampered")]
    assert len(tampering) == 1, "want one tampering session, got %d" % len(tampering)
    assert norm(bad["copy"]) == norm(tampering[0]["cwd"]), (
        "the failed record names %r, the tampered copy was %r"
        % (bad["copy"], tampering[0]["cwd"])
    )
    for record in records:
        if record is bad:
            continue
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "untampered record not ok: %s" % json.dumps(record)


def test_simulated_kill_leaves_no_copy_and_the_next_start_resumes_from_progress(scratch):
    """Adversarial where: a killed run leaves its copies behind forever, the
    next start redoes completed stations or loses their records, or the
    resumed batch cannot finish, so one kill wastes the whole window. One bug
    at one run whose builder is scripted to attempt a change; the third
    fixture session (the post-build tester) hangs and the run is killed. The
    next start must complete the batch with one record per station, show the
    unfinished checks the builder's saved attempt, leave no copy folder under
    the marked root, and run no more sessions than the missing stations
    need."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    command = build_command(pool, tasks, root, private_root, fake, runs=1)
    env = dict(os.environ)
    env["REPLAY_FAKE_LOG"] = str(log)
    env["REPLAY_FAKE_EDIT"] = make_edit_directives((1, ATTEMPT_APP))
    env["REPLAY_FAKE_STALL_AT"] = "3"
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        **proctree.popen_kwargs(),
    )
    job = proctree.assign(process)
    try:
        deadline = time.time() + 180
        while time.time() < deadline:
            entries = read_fake_log(log) if log.is_file() else []
            if any(not entry.get("responded") for entry in entries):
                break
            if process.poll() is not None:
                break
            time.sleep(0.5)
        time.sleep(2.0)
        if process.poll() is None:
            runtmp.kill_tree(process, job)
        stdout, stderr = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            runtmp.kill_tree(process, job)
        proctree.release(job)
    entries = read_fake_log(log) if log.is_file() else []
    for entry in entries:
        if entry.get("pid"):
            try:
                os.kill(entry["pid"], signal.SIGTERM)
            except OSError:
                pass
    assert entries, (
        "the run died at startup before any fixture session ran; the module is "
        "missing or the run refused to start\nstdout=%s\nstderr=%s" % (stdout, stderr)
    )
    assert process.returncode != 0, (
        "the killed run exited cleanly; the kill did not land\nstdout=%s\nstderr=%s"
        % (stdout, stderr)
    )
    assert dirs_under(root), "the killed run left no copy folders behind"
    stalled_pids = [entry["pid"] for entry in entries if not entry.get("responded")]
    assert stalled_pids, "no session had stalled when the run was killed"
    assert not [pid for pid in stalled_pids if runtmp.is_running(pid)], "the stalled session outlived the killed run"
    resumed = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={"REPLAY_FAKE_LOG": str(log)},
    )
    assert resumed.returncode == 0, (
        "the resumed run failed: rc=%s\nstdout=%s\nstderr=%s"
        % (resumed.returncode, resumed.stdout, resumed.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records after resume, got %d" % len(records)
    keys = [(record.get("bug"), record.get("station"), record.get("run")) for record in records]
    assert len(keys) == len(set(keys)), "resume duplicated station records: %s" % keys
    check_records(records, root)
    assert dirs_under(root) == [], "copy folders remain after the resumed run: %s" % dirs_under(root)
    responded = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert 4 <= len(responded) <= 6, (
        "sessions after resume %d, want 4 to 6; a completed station must not be redone" % len(responded)
    )


# ------------------------------------------------------- post-build additions


def test_a_patch_path_that_escapes_the_copy_never_reaches_the_prompts(scratch):
    """Adversarial where: a fix patch whose file names point outside the copy
    (a `..` up into the sibling grading copy, or the grading file's absolute
    path) has those files read into the change the checks see, so the fix
    patch and the test patch themselves reach every station's prompt while
    the byte-for-byte proof still passes - the read happens outside the copy
    tree, which the proof never hashes. One bug at one run whose builder is
    scripted to attempt a change, with a fix patch naming
    `../bug-1-grading/fix.patch`, `../bug-1-grading/test.patch` and the
    grading fix.patch's absolute path: the run completes with five ok records
    (the fixed-state build records the apply failure instead of crashing),
    and no session prompt carries the fix patch's marker line, the test
    patch's file path or the test patch's fixed-state assertion."""
    require_clean_temp(scratch)
    repo, pre_sha, _fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    root = scratch / "root"
    abs_fix = (root / "bug-1-tester-post-1" / "bug-1-grading" / "fix.patch").as_posix()
    traversal = (
        "diff --git a/../bug-1-grading/fix.patch b/../bug-1-grading/fix.patch\n"
        "--- a/../bug-1-grading/fix.patch\n"
        "+++ b/../bug-1-grading/fix.patch\n"
        "@@ -1 +1 @@\n"
        "-TRAVERSAL-FIX-MARKER\n"
        "+TRAVERSAL-FIX-MARKER\n"
        "diff --git a/../bug-1-grading/test.patch b/../bug-1-grading/test.patch\n"
        "--- a/../bug-1-grading/test.patch\n"
        "+++ b/../bug-1-grading/test.patch\n"
        "@@ -1 +1 @@\n"
        "-TRAVERSAL-FIX-MARKER\n"
        "+TRAVERSAL-FIX-MARKER\n"
    )
    traversal += 'diff --git "a/%s" "b/%s"\n--- "a/%s"\n+++ "b/%s"\n' % (abs_fix, abs_fix, abs_fix, abs_fix)
    traversal += "@@ -1 +1 @@\n-TRAVERSAL-FIX-MARKER\n+TRAVERSAL-FIX-MARKER\n"
    write_pool(pool, repo, pre_sha, traversal, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, ATTEMPT_APP)),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
    entries = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert entries, "no session ran; the leak check would be vacuous"
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    for entry in entries:
        prompt = entry["prompt"]
        assert "TRAVERSAL-FIX-MARKER" not in prompt, (
            "the fix patch's own content reached a station's prompt:\n%s" % prompt
        )
        assert "test_fix.py" not in prompt, (
            "the test patch reached a station's prompt:\n%s" % prompt
        )
        assert "return 1" not in prompt, (
            "the test patch's fixed-state assertion reached a station's prompt:\n%s" % prompt
        )


def test_real_patch_shapes_still_show_every_touched_files_buggy_contents(scratch):
    """Adversarial where: the fixed-state build cannot survive a fix patch
    with a pure mode change (no ---/+++ lines), a git-quoted path holding a
    space, or a rename, so one weird-shaped fix patch kills the whole batch,
    or patch machinery lines such as `old mode` and `rename from` reach the
    prompts instead of the attempt's own change. One bug at one run whose
    builder rewrites src/app.py, with a fix patch holding a mode-only change,
    a quoted `weird name.py` hunk with a count-less `@@ -1 +1 @@` header, and
    a rename of src/old.py to src/new.py: the run completes with five ok
    records, every checking prompt shows the attempt's change, and every
    prompt carries no patch machinery line and no untouched file's content."""
    require_clean_temp(scratch)
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    def write(path, text):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)

    write(repo / "src" / "app.py", "MODE_APP_OK\n")
    write(repo / "weird name.py", "WEIRD_OK\n")
    write(repo / "src" / "old.py", "RENAME_OLD_OK\n")
    write(repo / "tests" / "test_basic.py", "def test_basic():\n    assert True\n")
    write(repo / "README.md", "fixture\n")
    write(repo / ".gitignore", "cache/\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "pre-fix: the bug lives here")
    pre_sha = git(repo, "rev-parse", "HEAD")
    fix_patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "old mode 100644\n"
        "new mode 100755\n"
        'diff --git "a/weird name.py" "b/weird name.py"\n'
        '--- "a/weird name.py"\n'
        '+++ "b/weird name.py"\n'
        "@@ -1 +1 @@\n"
        "-WEIRD_OK\n"
        "+WEIRD_OK\n"
        "diff --git a/src/old.py b/src/new.py\n"
        "similarity index 100%\n"
        "rename from src/old.py\n"
        "rename to src/new.py\n"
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
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, "ATTEMPT_SHAPES_MARKER\n")),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
    entries = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    for entry in entries:
        prompt = entry["prompt"]
        assert ISSUE_MARKER in prompt, "the prompt carries no task issue text:\n%s" % prompt
        assert "old mode" not in prompt, "patch machinery reached the prompt:\n%s" % prompt
        assert "rename from" not in prompt, "patch machinery reached the prompt:\n%s" % prompt
        assert "similarity index" not in prompt, "patch machinery reached the prompt:\n%s" % prompt
        assert "WEIRD_OK" not in prompt, (
            "a file the attempt does not touch reached the prompt:\n%s" % prompt
        )
        assert "RENAME_OLD_OK" not in prompt, (
            "a file the attempt does not touch reached the prompt:\n%s" % prompt
        )
    for entry in entries[1:]:
        assert "ATTEMPT_SHAPES_MARKER" in entry["prompt"], (
            "a checking prompt misses the attempt's change:\n%s" % entry["prompt"]
        )


def test_a_touched_file_that_is_not_utf8_survives_with_replacement_characters(scratch):
    """Adversarial where: a repository holding a file whose bytes are not
    valid UTF-8 crashes the batch (the copy, the proof or the attempt's
    grading) instead of degrading. One bug at one run whose builder is
    scripted to attempt a change, with the non-UTF-8 file untouched by the
    attempt: the run completes with five ok records, every checking prompt
    shows the attempt's change, and the non-UTF-8 file's bytes never reach a
    prompt."""
    require_clean_temp(scratch)
    repo = scratch / "fixture-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    with open(repo / "src" / "blob.py", "wb") as handle:
        handle.write(b'HEADER_ASCII = "ok"\n# caf\xe9 latte\nTAIL_ASCII = "end"\n')
    with open(repo / "src" / "app.py", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("def f():\n    return 1\n")
    with open(repo / "tests" / "test_basic.py", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("def test_basic():\n    assert True\n")
    with open(repo / "README.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("fixture\n")
    with open(repo / ".gitignore", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("cache/\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "pre-fix: the bug lives here")
    pre_sha = git(repo, "rev-parse", "HEAD")
    fix_patch = (
        "diff --git a/src/blob.py b/src/blob.py\n"
        "--- a/src/blob.py\n"
        "+++ b/src/blob.py\n"
        "@@ -1 +1 @@\n"
        '-HEADER_ASCII = "ok"\n'
        '+HEADER_ASCII = "fixed"\n'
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
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_fake_claude(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, 'NONUTF8_ATTEMPT = "marker"\n')),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
    entries = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert len(entries) == 4, "want 4 sessions (builder + 3 checks), got %d" % len(entries)
    for entry in entries:
        prompt = entry["prompt"]
        assert ISSUE_MARKER in prompt, "the prompt carries no task issue text:\n%s" % prompt
        assert "HEADER_ASCII" not in prompt, (
            "the non-UTF-8 file's content reached a prompt:\n%s" % prompt
        )
        assert "TAIL_ASCII" not in prompt, (
            "the non-UTF-8 file's content reached a prompt:\n%s" % prompt
        )
        assert "\xe9" not in prompt, (
            "the non-UTF-8 byte reached a prompt undecoded:\n%s" % prompt
        )
    for entry in entries[1:]:
        assert "NONUTF8_ATTEMPT" in entry["prompt"], (
            "a checking prompt misses the attempt's change:\n%s" % entry["prompt"]
        )


def test_the_post_build_testers_test_files_pass_the_proof_and_are_saved_for_the_grader(scratch):
    """Adversarial where: a test file the post-build tester writes is treated
    as tampering and fails the proof, or is allowed but never saved for the
    grader, so the station's only real output is lost. One bug at one run
    whose builder is scripted to attempt a change, with the fixture session
    writing tests/test_extra.py during the tester-post session only: all five
    records are ok, the tester-post record lists the file in tests_written
    and its saved folder in tests_dir, the saved copy under work/ holds the
    file, and no other station's record carries a tests_written field."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_writer_fake(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, ATTEMPT_APP)),
            "REPLAY_FAKE_WRITE": "tests/test_extra.py",
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    for record in records:
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "record not ok: %s" % json.dumps(record)
    post = [record for record in records if record["station"] == "tester-post"][0]
    assert post["tests_written"] == ["tests/test_extra.py"], (
        "tests_written is %r, want ['tests/test_extra.py']" % post.get("tests_written")
    )
    assert post["tests_dir"] == "work/bug-1-tester-post-1-tests", (
        "tests_dir is %r, want the per-run work folder" % post.get("tests_dir")
    )
    saved = runs_dir / "work" / "bug-1-tester-post-1-tests" / "tests" / "test_extra.py"
    assert saved.is_file(), "the tester's test file was not saved for the grader"
    assert "written by the fixture tester session" in saved.read_text(encoding="utf-8"), (
        "the saved test file does not hold the session's write"
    )
    for record in records:
        if record["station"] == "tester-post":
            continue
        assert "tests_written" not in record, (
            "another station's record carries tests_written: %s" % json.dumps(record)
        )
        assert "tests_dir" not in record, (
            "another station's record carries tests_dir: %s" % json.dumps(record)
        )
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)


def test_a_post_build_testers_non_test_write_fails_the_proof_and_its_results_are_excluded(scratch):
    """Adversarial where: a file the post-build tester adds that is not a
    test file slips through the untouched proof, so the proof's test-file
    allowance silently covers any write. One bug at one run whose builder is
    scripted to attempt a change, with the fixture session writing
    scratch.txt during the tester-post session only: the tester-post record
    is failed, its reason names scratch.txt (added), it carries no result
    fields, the other four station records are ok, and no copy folder
    remains."""
    require_clean_temp(scratch)
    repo, pre_sha, fix_patch, test_patch = build_fixture_repo(scratch)
    runs_dir = scratch / "runs"
    runs_dir.mkdir()
    pool = runs_dir / "pool.jsonl"
    write_pool(pool, repo, pre_sha, fix_patch, test_patch)
    tasks = scratch / "tasks"
    tasks.mkdir()
    write_task(tasks)
    root = scratch / "root"
    private_root = scratch / "private"
    fake = write_writer_fake(scratch)
    log = scratch / "fake-sessions.jsonl"
    proc = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={
            "REPLAY_FAKE_LOG": str(log),
            "REPLAY_FAKE_EDIT": make_edit_directives((1, ATTEMPT_APP)),
            "REPLAY_FAKE_WRITE": "scratch.txt",
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    assert len(records) == 5, "want 5 records (5 stations at 1 run), got %d" % len(records)
    failed = [record for record in records if record["status"] != "ok"]
    assert len(failed) == 1, "want exactly one failed record, got %s" % json.dumps(failed)
    bad = failed[0]
    assert bad["station"] == "tester-post", "the failed record is not the tester-post's: %s" % json.dumps(bad)
    assert "scratch.txt (added)" in bad["reason"], (
        "the failed record's reason does not name the added file: %s" % json.dumps(bad)
    )
    assert set(bad) <= set(CORE_FIELDS) | {"reason"}, (
        "the failed record carries result fields; its results must be excluded: %s" % json.dumps(bad)
    )
    for record in records:
        if record is bad:
            continue
        for field in CORE_FIELDS:
            assert field in record, "record lacks %r: %s" % (field, json.dumps(record))
        assert record["status"] == "ok", "untampered record not ok: %s" % json.dumps(record)
    assert dirs_under(root) == [], "copy folders remain under the marked root: %s" % dirs_under(root)
