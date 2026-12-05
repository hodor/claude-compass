"""Pre-build contract tests for bench/realbugs/replay.py (TASK-474).

Adversarial themes: a driver that writes fewer station records than the runs
it was told, drops a station or a bug, records no model or family on a row,
runs the measured validator on a cheaper model than the one it shipped with,
lets two stations share one copy, hides a tampered copy instead of marking it
failed, or cannot pick a killed batch back up from its progress file.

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
    station  one of tester-pre, builder-review, tester-post, validator
    run      the run index within the station, 1-based
    copy     the absolute path of the copy that run used
    model    the model the session or the mechanical run reports
    family   the model family of that run
    status   "ok", or "failed" with a "reason" field naming the problem

The measured checker is the validator and it stays on its shipped model:
the harness's shipped measured-checker model is claude-opus-5-5 (pool.py's
DEFAULT_MODEL). Copies live under the marked root, every station has its own
copy (two stations never share one), a completed run leaves no copy folder
behind, a run whose copy fails the byte-for-byte proof is marked failed with
its results excluded and the failure reported, and a killed run resumes from
the progress file after the next start deletes the leftovers.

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
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
REPLAY_PY = REALBUGS_DIR / "replay.py"

STATIONS = ("tester-pre", "builder-review", "tester-post", "validator")
SHIPPED_CHECKER_MODEL = "claude-opus-5-5"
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

- REPLAY_FAKE_TAMPER_FLAG - a file path; the one invocation that creates it
  also appends a marker line to src/app.py in its working directory, so
  exactly one session tampers with the copy and the byte-for-byte proof can
  catch it.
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
tamper_flag = os.environ.get("REPLAY_FAKE_TAMPER_FLAG")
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
tampered = False
if tamper_flag:
    try:
        descriptor = os.open(tamper_flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(descriptor)
        with open(os.path.join(os.getcwd(), "src", "app.py"), "a", encoding="utf-8") as handle:
            handle.write("# tampered by the fixture session\\n")
        tampered = True
    except FileExistsError:
        tampered = False
entry = {
    "invocation": invocation,
    "argv": argv,
    "cwd": os.getcwd(),
    "model": model,
    "prompt": prompt,
    "tampered": tampered,
    "responded": False,
}
if log_path:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\\n")
if stall_at and invocation == stall_at:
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
        shutil.rmtree(path, ignore_errors=True)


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
    and the later grading read wrong numbers. One bug at the default 3 runs:
    3 records per station, 4 stations, each naming its bug, station, run,
    copy, model and family; the validator records name the shipped measured
    checker model; the copy sets of different stations are disjoint; and no
    copy folder remains under the marked root."""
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
        extra_env={"REPLAY_FAKE_LOG": str(log)},
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    records = read_records(pool)
    check_records(records, root)
    by_station = {}
    for record in records:
        by_station.setdefault(record["station"], []).append(record)
    assert set(by_station) == set(STATIONS), (
        "stations %r, want %r" % (sorted(by_station), list(STATIONS))
    )
    for station in STATIONS:
        rows = by_station[station]
        assert len(rows) == 3, "%s has %d records, want 3" % (station, len(rows))
        assert sorted(row["run"] for row in rows) == [1, 2, 3], (
            "%s runs %r, want [1, 2, 3]" % (station, sorted(row["run"] for row in rows))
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
    assert len(entries) == 12, "want 12 sessions (4 per run over 3 runs), got %d" % len(entries)
    prompts = "\n".join(entry.get("prompt", "") for entry in entries)
    assert ISSUE_MARKER in prompts, "no session prompt carries the task's issue text"
    assert "src/app.py" in prompts, "no session prompt carries the diff a station must see"


def test_tampered_copy_is_marked_failed_and_its_results_are_excluded(scratch):
    """Adversarial where: a session that changes a source file between the
    manifest and the proof goes unnoticed, is retried silently, or keeps its
    results in the counts, so a tampered copy pollutes the measurement. One
    bug at one run: exactly one station record is marked failed, its reason
    names the tampered file, it carries no result fields beyond the core
    schema, the other three records are ok, the failure is reported on the
    run's output, and no session is retried."""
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
            "REPLAY_FAKE_TAMPER_FLAG": str(scratch / "tamper-flag"),
        },
    )
    assert proc.returncode == 0, (
        "replay failed: rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr)
    )
    output = proc.stdout + "\n" + proc.stderr
    assert "src/app.py" in output, "the tamper failure is not reported:\n%s" % output
    records = read_records(pool)
    assert len(records) == 4, "want 4 records (4 stations at 1 run), got %d" % len(records)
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
    assert len(entries) == 4, "a failed station was retried: %d sessions, want 4" % len(entries)
    tampering = [entry for entry in read_fake_log(log) if entry.get("tampered")]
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
    at one run, the third fixture session hangs and the run is killed; the
    next start must complete the batch with one record per station, leave no
    copy folder under the marked root, and run no more sessions than the
    missing stations need."""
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
    env["REPLAY_FAKE_STALL_AT"] = "3"
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    deadline = time.time() + 180
    while time.time() < deadline:
        entries = read_fake_log(log) if log.is_file() else []
        responded = [entry for entry in entries if entry.get("responded")]
        stalled = any(not entry.get("responded") for entry in entries)
        if len(responded) >= 2 or (stalled and responded):
            break
        if process.poll() is not None:
            break
        time.sleep(0.5)
    time.sleep(2.0)
    if process.poll() is None:
        process.kill()
    stdout, stderr = process.communicate(timeout=60)
    entries = read_fake_log(log) if log.is_file() else []
    assert entries, (
        "the run died at startup before any fixture session ran; the module is "
        "missing or the run refused to start\nstdout=%s\nstderr=%s" % (stdout, stderr)
    )
    assert process.returncode != 0, (
        "the killed run exited cleanly; the kill did not land\nstdout=%s\nstderr=%s"
        % (stdout, stderr)
    )
    assert dirs_under(root), "the killed run left no copy folders behind"
    resumed = run_replay(
        pool, tasks, root, private_root, fake, runs=1,
        extra_env={"REPLAY_FAKE_LOG": str(log)},
    )
    assert resumed.returncode == 0, (
        "the resumed run failed: rc=%s\nstdout=%s\nstderr=%s"
        % (resumed.returncode, resumed.stdout, resumed.stderr)
    )
    records = read_records(pool)
    assert len(records) == 4, "want 4 records after resume, got %d" % len(records)
    keys = [(record.get("bug"), record.get("station"), record.get("run")) for record in records]
    assert len(keys) == len(set(keys)), "resume duplicated station records: %s" % keys
    check_records(records, root)
    assert dirs_under(root) == [], "copy folders remain after the resumed run: %s" % dirs_under(root)
    responded = [entry for entry in read_fake_log(log) if entry.get("responded")]
    assert 4 <= len(responded) <= 6, (
        "sessions after resume %d, want 4 to 6; a completed station must not be redone" % len(responded)
    )
