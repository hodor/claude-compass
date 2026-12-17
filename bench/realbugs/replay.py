"""The real-bug replay driver: the checks judge a real builder's attempt.

`replay.py run` replays the checking stations of a Compass build on each pool
bug: every run index starts with a builder session that tries to fix the bug
from its task in a confined blind copy; the attempt is graded by the real
fix's hidden test before any check sees it; and the three checking stations
of that run, the review, the post-build tester and the validator, then judge
that attempt's diff, never the untouched files and never the attempt's grade.
The pre-build tester runs the repository's existing tests mechanically on the
buggy state and on a fixed state built from the pool's fix patch. Each
station runs `--runs` times per bug (default 3; the final-check measure
passes 10), each run on its own copy under the marked root, and no session
ever sees the fix patch, the test patch or repository history past the
pre-fix commit.

    python bench/realbugs/replay.py run --pool bench/runs/realbugs/pool.jsonl \\
        --tasks bench/runs/realbugs/tasks/ --runs 3 \\
        [--root DIR] [--private-root DIR] [--claude-cmd CMD] [--repos DIR] \\
        [--commands-from FILE] [--test-workers N] [--jobs N]

A pool row names its project as `repo`, the remote owner/name; a row that
carries its own `repository` field uses that local path as it is. `--repos
DIR` maps an owner/name row to the local clone `DIR/owner__name` its copies
are made from; a row whose clone cannot be resolved, or whose task file the
tasks dir does not hold, gets one failed record per station run naming the
reason, and the batch moves on.

The builder session carries the task text and never the fix, its test or a
grading path, and is confined exactly like every other session. After it
ends, its copy's change is graded: the change is committed into the copy's
own history (the copy is discarded with its run), a clone of the copy has the
row's test patch applied, and the repository's test commands run in that
clone with the copy's own interpreter, expanded over the test patch's files
by `mine._expand_tests`. All commands passing means the attempt carries no
bug (`passes-hidden-test`); a failing one means it still does
(`fails-hidden-test`); an attempt that changes no file grades `no-change`;
a grading environment that cannot be built grades `not-built` with its
reason. A no-change or not-built attempt skips its run's three checks, each
recorded skipped, so no check ever judges the untouched files.

Progress is one JSON record per completed station run in
`<pool dir>/progress.jsonl`, appended as the run finishes, so a killed batch
resumes from it: the next start deletes every copy the killed run left behind
(the sandbox's orphan sweep runs first, then every marked subfolder under the
root is discarded) and skips the runs the progress file already holds. A
usage limit stops the batch with exit code 3 and the same command resumes it;
a model that cannot be reached stops it with exit code 4, as the ablation
harness does.

Two flags speed the batch up without changing what it measures or records.
`--test-workers N` hands every mechanical test batch of `_run_tests` to
pytest-xdist as `-n N` (xdist is installed in each copy's environment by the
install commands); with the default 1 pytest runs without `-n`.
`--jobs N` schedules up to N bugs at once on worker threads: a run index's
tester-pre rides alongside its builder, the three checking stations of a run
start together once the builder record is appended, and one bug's run
indexes overlap. With the default 1 every station runs in sequence. Progress
appends, saved work files and report lines serialize through one lock, so
concurrent jobs never interleave them; a usage limit or an unreachable model
in any worker stops new starts, lets the running work finish and exits as
above, and any other worker error propagates.

Each record carries `bug`, `station`, `run`, `copy`, `model`, `family` and
`status`; a builder record adds `attempt_diff`, the absolute path of the
saved attempt diff (empty for no-change, which saves none), and
`attempt_grade`. A failed record carries `reason` and
no result fields, so none of its results reach the counts. The measured
checker is the validator, and it stays on its shipped model
(`pool.DEFAULT_MODEL`, claude-opus-5-5); the other stations, the builder
included, are volume work and run on `VOLUME_MODEL`, the shipped sonnet tier.
The model and family a session reports are recorded on its row; the
mechanical tester-pre row records `mechanical` for both.

A station session is confined to its copy: deny rules in the copy's own
settings name the grading copy and the repos clones, and each finished
session's transcript is audited for tool calls naming any path outside the
copy; a session that read outside its copy fails its run, naming the path
and the tool, and its results are excluded.

The byte-for-byte proof: before each run the copy's manifest is recorded and
after the run it is recomputed; a difference marks the record failed, names
each changed file and keeps the run's results out of the counts. Two kinds
of change are a station's own output and pass the proof: bytecode and pytest
cache files a session's test runs leave (`__pycache__`, `.pytest_cache`), and
on the post-build tester, test files it adds or edits, which are saved under
`<pool dir>/work/` and listed on the record for the grader. A deleted file
and any other change fail. The builder's copy is exempt: its change is the
attempt itself, saved as the attempt diff under `<pool dir>/work/` and graded
before the copy is discarded with its run. The project's environment (`uv
sync` and its requirements files, as the ablation harness sets it up) is
built before the manifest, so it is part of the hashed baseline. The fixed
copy the pre-build tester runs on is hashed the same way. A bug whose copy
cannot be prepared gets a failed record naming the error, and the batch moves
on. Copies live under the root only while their run is live and are discarded
when the record is written; a completed run leaves no copy folder behind.
"""

import argparse
import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

REALBUGS_DIR = Path(__file__).resolve().parent
BENCH_DIR = REALBUGS_DIR.parent
OVERHEAD_DIR = BENCH_DIR / "overhead"
REPO_ROOT = BENCH_DIR.parent
CLI_DIR = REPO_ROOT / "plugin" / "cli"
# The overhead folder holds its own `sandbox.py`; the real-bug folder goes
# first on the path so `import sandbox` resolves to the real-bug sandbox.
for directory in (CLI_DIR, OVERHEAD_DIR, REALBUGS_DIR):
    while str(directory) in sys.path:
        sys.path.remove(str(directory))
    sys.path.insert(0, str(directory))

import ablation  # noqa: E402
import confine  # noqa: E402
import launch  # noqa: E402
import mine  # noqa: E402
import modelslib  # noqa: E402
import pool  # noqa: E402
import records  # noqa: E402
import sandbox  # noqa: E402
import taskwriter  # noqa: E402

STATIONS = ("builder", "tester-pre", "builder-review", "tester-post", "validator")
# The three stations that judge one run's builder attempt; a no-change or
# not-built attempt skips them, so they never see the untouched files.
CHECKING_STATIONS = ("builder-review", "tester-post", "validator")
EXIT_USAGE_LIMIT = 3
EXIT_MODEL_UNREACHABLE = 4
# A session that runs past an hour is stopped and its run recorded failed;
# a final check may run the full suite twice while other jobs share the CPU.
SESSION_TIMEOUT = 3600
COMMAND_TIMEOUT = 900
# One mechanical test batch runs a project's whole suite, which takes minutes
# alone and several times longer while other jobs share the CPU.
TEST_TIMEOUT = 3600

# The model the measured checker shipped with, read from the pool module so
# the measurement does not move when the shipped opus id is updated.
SHIPPED_CHECKER_MODEL = pool.DEFAULT_MODEL
# The tier the volume stations (the builder, the review, the post-build
# tester) run on: the shipped balanced tier. Routing volume to a cheaper
# family changes this value only; the measured checker's model is separate.
VOLUME_MODEL = "sonnet"
# The builder agent's file tool grants; its `Agent` tool cannot be granted
# as a tool name, and no web tool is in the agent's list.
BUILDER_TOOLS = "Read,Grep,Glob,Write,Edit,Bash"
# Paths a session's own test runs write: bytecode and the pytest cache.
RUN_ARTIFACT_PARTS = ("__pycache__", ".pytest_cache")
# The file a crashed MSYS or Cygwin tool (the `grep.exe` a Bash line runs)
# writes into its working folder: `<program>.exe.stackdump`, never a file
# the copy held before.
CRASH_DUMP_SUFFIX = ".exe.stackdump"
# How much of a failed install command's error output a record keeps: enough
# for a build backend's whole traceback.
INSTALL_ERROR_CHARS = 4000
# The harness's own top-level folders in a copy: the Compass install and
# vault. A file added under them is judged by the agent-records allowance
# alone, never cleared as an ignored file.
HARNESS_FOLDERS = (".claude", ".compass")
# The packaging metadata folder an install of the project (`pip install -e .`)
# writes at the copy's top level: `<name>.egg-info/`, build output that no
# test or source file reads.
BUILD_METADATA_SUFFIX = ".egg-info"
# A session agent's own records: its notes under the copy's `.claude/`, and
# the evidence files, usage counts and scratch (the coverage runs of
# `compass reach` under `.compass/tmp/`) the compass CLI writes under
# `.compass/` while the final check runs its audits.
AGENT_NOTES_PREFIX = (
    ".claude/agent-memory/", ".compass/evidence/", ".compass/meta/usage.yaml", ".compass/tmp/",
)
# The attempt grades whose run's checks are recorded skipped, never run.
SKIPPED_GRADES = ("no-change", "not-built")
# Folders the attempt diff never carries: the harness's own scaffolding, the
# copy's environment and test-run caches, all added before or by the session,
# not the builder's change.
ATTEMPT_EXCLUDED_PARTS = (".claude", ".venv", "__pycache__", ".pytest_cache")
# The hidden-test command a row runs when the commands file names no test
# commands for its repository: the test patch's own files through pytest,
# with the cache provider off so the grading clone stays deletable.
DEFAULT_ATTEMPT_TEST_COMMANDS = [["pytest", "-q", "-p", "no:cacheprovider", "{tests}"]]
# Folders the existing-test walk never enters.
SKIPPED_TEST_DIRS = (
    ".git", ".claude", ".venv", "venv", ".tox", ".nox", "site-packages", "__pycache__", ".pytest_cache",
    "build", "node_modules",
)
# Test files per pytest call: Windows caps a command line at 32,767
# characters, and a large suite's paths run past it in one call.
TEST_BATCH = 150
# Pytest node ids per rerun call: a node id runs longer than a file path, and
# the batch stays well under the same command-line cap.
TEST_ID_BATCH = 40
# Extra runs of each test that failed in only one state, in both states, to
# tell a test the bug or the fix moves from one whose result changes alone.
CONFIRM_RERUNS = 2
# The id pytest-xdist reports for a worker that crashed (`ERROR gw0`).
XDIST_WORKER = re.compile(r"^gw\d+$")
# The model and family a mechanical run (the pre-build tester's test runs)
# reports: no session ran, so no model did.
MECHANICAL = "mechanical"
# The one lock every progress append, saved work write and report line takes,
# so concurrent jobs never interleave a progress.jsonl line or a report line.
OUTPUT_LOCK = threading.Lock()


class Refused(Exception):
    """The batch was not started or cannot continue; the message says why."""


class UsageLimit(Exception):
    """A session ended at a usage limit; resume later."""


class ModelUnreachable(Exception):
    """A session ended before any model answered; every later session would too."""


# ------------------------------------------------------------ pool and tasks


def _read_pool(pool_path):
    """The pool rows, one JSON object per line; blank lines are skipped."""
    path = Path(pool_path)
    if not path.is_file():
        raise Refused(f"the pool {path} cannot be read")
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise Refused(f"the pool row {number} is not JSON: {error}") from error
        if not isinstance(row, dict):
            raise Refused(f"the pool row {number} is not a JSON object")
        rows.append(row)
    return rows


def _row_id(row, number):
    """The row's instance id, which names its task file and its records."""
    instance_id = row.get("instance_id")
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise Refused(f"the pool row {number} lacks an instance_id")
    return instance_id.strip()


def _resolve_source(pool_path, row, bug, repos_dir):
    """The absolute local clone path a row's copies are made from.

    A row's `repository` field is a local clone path, resolved against the
    pool's folder. A row without one names its project through `repo`, the
    remote owner/name; `repos_dir` maps that to the local clone
    `DIR/owner__name`. A row whose clone cannot be resolved refuses with the
    problem named, so the row fails with named records instead of aborting
    the batch.
    """
    pool_dir = Path(pool_path).resolve().parent
    repository = row.get("repository")
    if isinstance(repository, str) and repository.strip():
        source = Path(repository)
        if not source.is_absolute():
            source = pool_dir / source
        if not source.is_dir():
            raise Refused(
                f"the local clone {source} the pool row for {bug} names as its `repository` is absent"
            )
        return str(source.resolve())
    repo = row.get("repo")
    if not isinstance(repo, str) or repo.count("/") != 1 or not all(repo.split("/")):
        raise Refused(
            f"the pool row for {bug} carries no local repository clone and its `repo` "
            f"{repo!r} is not an owner/name to map through --repos"
        )
    owner, name = repo.split("/")
    if repos_dir is None:
        raise Refused(
            f"the pool row for {bug} names no local repository clone for `repo` {repo!r}; "
            f"pass --repos DIR holding the clone {owner}__{name}"
        )
    clone = repos_dir / ("%s__%s" % (owner, name))
    if not clone.is_dir():
        raise Refused(
            f"the local clone {clone} for `repo` {repo} is absent; put a clone of {repo} "
            f"there and run again"
        )
    return str(clone.resolve())


def _sandbox_pool(pool_path, row, bug, safe, source):
    """A one-row pool in the field names the sandbox reads; returns its path.

    The pool manifest names a bug's fields `instance_id`, `base_commit` and
    `patch`; the sandbox reads `issue_id`, `pre_fix_commit` and `fix_patch`.
    The row is rewritten under `<pool dir>/work/pool/`, outside the copy
    root, with each sandbox field taken from either spelling. `source` is the
    local clone the copy is made from, already resolved to an absolute path
    by `_resolve_source`.
    """
    pool_dir = Path(pool_path).resolve().parent
    sandbox_row = {
        "issue_id": bug,
        "repository": source,
        "pre_fix_commit": row.get("pre_fix_commit") or row.get("base_commit"),
        "fix_patch": _fix_patch_text(row),
        "test_patch": row.get("test_patch"),
    }
    folder = pool_dir / "work" / "pool"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (safe + ".jsonl")
    # The builder and the tester-pre of one bug write the same file from
    # concurrent jobs; the lock keeps the one write whole.
    with OUTPUT_LOCK:
        path.write_text(json.dumps(sandbox_row) + "\n", encoding="utf-8", newline="\n")
    return path


def _task_text(tasks_dir, bug):
    """The body of the bug's task file, frontmatter stripped.

    The frontmatter is four single-line fields between `---` lines, so the
    first `---` line after the opening one closes it; the body starts after
    that line. A file with no frontmatter comes back whole.
    """
    path = Path(tasks_dir) / (taskwriter._safe_name(bug) + ".md")
    if not path.is_file():
        raise Refused(f"the tasks dir has no task file for {bug} at {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---\n"):
        return text.strip()
    rest = text[4:]
    end = rest.find("\n---\n")
    if end < 0:
        return text.strip()
    return rest[end + len("\n---\n") :].strip()


# ------------------------------------------------------------------ progress


def _progress_path(pool_path):
    return Path(pool_path).resolve().parent / "progress.jsonl"


def _read_done(pool_path):
    """The (bug, station, run) keys the progress file already holds.

    One record per line; a blank or unreadable line is skipped, so a line a
    kill cut in half never blocks the resume and the run it belongs to runs
    again.
    """
    path = _progress_path(pool_path)
    if not path.is_file():
        return set()
    done = set()
    for record in _progress_records(pool_path):
        if all(key in record for key in ("bug", "station", "run")):
            done.add((record["bug"], record["station"], record["run"]))
    return done


def _append_record(pool_path, record):
    """Append one station record; the file is the resume source of truth.

    The write takes OUTPUT_LOCK, so records appended by concurrent jobs stay
    whole JSON lines, one record per line.
    """
    with OUTPUT_LOCK:
        with open(_progress_path(pool_path), "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record) + "\n")
            handle.flush()


def _save_reply(pool_path, safe, suffix, run_index, reply):
    """Keep one session reply under `<pool dir>/work/` for the grader; return its path."""
    with OUTPUT_LOCK:
        work = Path(pool_path).resolve().parent / "work"
        work.mkdir(parents=True, exist_ok=True)
        name = f"{safe}-{suffix}-{run_index}.md"
        with open(work / name, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(reply)
    return "work/" + name


def _save_tests(pool_path, safe, run_index, copy, paths):
    """Copy the test files a post-build tester wrote under `<pool dir>/work/`.

    Each file keeps its path relative to the project root inside one folder
    per run, so the grader can lay them over the buggy and the fixed state.
    Returns the folder's path relative to the pool folder. The write takes
    OUTPUT_LOCK so concurrent jobs never share the folder's cleanup.
    """
    with OUTPUT_LOCK:
        folder = "%s-tester-post-%d-tests" % (safe, run_index)
        target_root = Path(pool_path).resolve().parent / "work" / folder
        if target_root.exists():
            shutil.rmtree(target_root)
        for relative in paths:
            target = target_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(copy) / relative, target)
    return "work/" + folder


def _save_attempt_diff(pool_path, safe, run_index, diff_text):
    """Save one run's attempt diff under `<pool dir>/work/`; return its
    absolute path, the path the builder record carries. The write takes
    OUTPUT_LOCK so concurrent builders never share the file's creation."""
    with OUTPUT_LOCK:
        work = Path(pool_path).resolve().parent / "work"
        work.mkdir(parents=True, exist_ok=True)
        path = work / ("%s-builder-%d-attempt.diff" % (safe, run_index))
        path.write_text(diff_text, encoding="utf-8", newline="")
    return str(path.resolve())


def _git_diff_bytes(copy):
    """`git diff --cached` of `copy` with its bytes kept: the output is read
    as bytes and decoded without newline translation, so a file stored with
    CRLF endings keeps its `\\r` in the diff's context and added lines."""
    try:
        done = subprocess.run(
            ["git", "-C", str(copy), "diff", "--cached", "--no-ext-diff"],
            capture_output=True, env=launch.git_environment(), **launch.NO_WINDOW,
        )
    except OSError as error:
        return subprocess.CompletedProcess([], 1, "", "git cannot be run: %s" % error)
    return subprocess.CompletedProcess(
        done.args, done.returncode,
        done.stdout.decode("utf-8", errors="replace"),
        done.stderr.decode("utf-8", errors="replace"),
    )


def _attempt_diff_text(record, bug):
    """The saved attempt diff a checking station is shown, read back from the
    builder record's `attempt_diff` path. Line endings are kept as saved, so
    a diff of a file stored with CRLF endings still applies to it."""
    path = record.get("attempt_diff")
    if not isinstance(path, str) or not path.strip():
        raise Refused("the builder record for %s names no attempt diff to show the checks" % bug)
    try:
        return Path(path).read_bytes().decode("utf-8", errors="replace")
    except OSError as error:
        raise Refused("the attempt diff %s for %s cannot be read: %s" % (path, bug, error)) from error


def _attempt_test_command(python, command):
    """One repository test command run through the copy's own interpreter.

    A leading `pytest`, `python` or `python3` resolves to the copy's own
    environment, the one `_setup_python` built and `_test_python` names, so
    the hidden test measures the attempt, not the harness's interpreter.
    """
    head = Path(str(command[0])).name.lower()
    if head.endswith(".exe"):
        head = head[:-4]
    if head == "pytest":
        return list(python) + ["-m", "pytest", *command[1:]]
    if head in ("python", "python3"):
        return list(python) + command[1:]
    return list(command)


def _restore_test_files(copy, grade_copy, test_patch):
    """Put every file the test patch touches back to its pre-fix state.

    `copy` is the builder's copy, whose history holds the pre-fix commit as
    the parent of the attempt commit; `grade_copy` is the single-commit
    grading clone of the attempt, whose files are restored. A builder that wrote its own
    test into a file the hidden test patch also changes would make the patch
    fail to apply; the hidden test replaces the builder's version of those
    files, and every source change of the attempt stays. A file absent before
    the fix is removed so the patch can add it.
    """
    paths = []
    for line in str(test_patch).splitlines():
        if line.startswith("diff --git a/"):
            for part in line[len("diff --git "):].split(" b/", 1):
                path = part[2:] if part.startswith("a/") else part
                if path and path not in paths:
                    paths.append(path)
    for path in paths:
        target = Path(grade_copy) / path
        shown = subprocess.run(
            ["git", "-C", str(copy), "show", "HEAD~1:%s" % path],
            capture_output=True, env=launch.git_environment(),
        )
        if shown.returncode == 0:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(shown.stdout)
        elif target.is_file():
            target.unlink()


def _stage_attempt(copy):
    """Stage the builder's change in `copy`'s index; None, or the reason it failed.

    Every change is staged except the harness's own folders
    (ATTEMPT_EXCLUDED_PARTS): `.git/info/exclude` hides their untracked
    files, and a file the repository tracks under one of them (a project's
    own `.claude/settings.json`, which the harness's settings overwrite) is
    unstaged after `git add -A`, so the attempt holds the builder's work
    alone.
    """
    info = Path(copy) / ".git" / "info" / "exclude"
    try:
        with open(info, "a", encoding="utf-8", newline="\n") as handle:
            for part in ATTEMPT_EXCLUDED_PARTS:
                handle.write("%s/\n" % part)
    except OSError as error:
        return "the attempt's excludes cannot be written: %s" % error
    try:
        sandbox._git(copy, "add", "-A")
    except RuntimeError as error:
        return "the attempt cannot be staged: %s" % error
    specs = [":(glob)**/%s/**" % part for part in ATTEMPT_EXCLUDED_PARTS]
    done = sandbox._git(copy, "reset", "-q", "--", *specs, check=False)
    if done.returncode != 0:
        return "the harness folders cannot be unstaged: %s" % done.stderr.strip()[-300:]
    return None


def _grade_attempt(pool_path, row, bug, safe, run_index, copy, test_commands, test_patterns=None):
    """`(grade, reason, diff path)` for one builder attempt.

    The attempt is every tracked and untracked change the builder left in its
    copy, read from the copy's git index with the harness's own folders
    (`.claude`, the environment, caches) excluded. A change is committed into
    the copy's own history, never pushed and discarded with the copy, so a
    blind clone of the copy at that commit (the sandbox's fetch with bundle
    fallback) reproduces it; the files the row's test patch touches are put
    back to their pre-fix state and the test patch is applied to that clone,
    and the repository's test commands run in it with the copy's own
    interpreter, each command expanded over the test patch's files by
    `mine._expand_tests` with the repository's `test_patterns` globs. All commands passing means the attempt carries no
    bug (`passes-hidden-test`); a failing one means it still does
    (`fails-hidden-test`); an attempt that changes no file grades
    `no-change`; a grading environment that cannot be built grades
    `not-built` with its reason. The saved diff path is empty only for
    no-change, which has no diff to save.
    """
    staging_error = _stage_attempt(copy)
    if staging_error is not None:
        return "not-built", staging_error, ""
    changed = sandbox._git(copy, "diff", "--cached", "--name-only", "--no-ext-diff", check=False)
    if changed.returncode != 0:
        return (
            "not-built",
            "the attempt's changed files cannot be listed: %s" % changed.stderr.strip()[-300:],
            "",
        )
    names = [name for name in changed.stdout.splitlines() if name.strip()]
    if not names:
        return "no-change", None, ""
    diff_done = _git_diff_bytes(copy)
    if diff_done.returncode != 0:
        return (
            "not-built",
            "the attempt's diff cannot be read: %s" % diff_done.stderr.strip()[-300:],
            "",
        )
    try:
        diff_path = _save_attempt_diff(pool_path, safe, run_index, diff_done.stdout)
    except OSError as error:
        return "not-built", "the attempt's diff cannot be saved: %s" % error, ""
    test_patch = row.get("test_patch")
    if not isinstance(test_patch, str) or not test_patch.strip():
        return "not-built", "the pool row carries no test patch to grade the attempt", diff_path
    test_files = mine._patch_test_files(test_patch)
    commands = []
    for command in test_commands or DEFAULT_ATTEMPT_TEST_COMMANDS:
        expanded = mine._expand_tests(
            command, test_files, tuple(test_patterns or mine.DEFAULT_TEST_PATTERNS),
        )
        if expanded is not None:
            commands.append(expanded)
    if not commands:
        return (
            "not-built",
            "the test patch touches no test the repository's test commands can run: %s"
            % (", ".join(test_files) or "no files"),
            diff_path,
        )
    try:
        sandbox._git(
            copy,
            "-c", "user.name=replay", "-c", "user.email=replay@example.invalid",
            "-c", "commit.gpgsign=false",
            "commit", "-q", "--no-verify", "-m", "builder attempt",
        )
    except RuntimeError as error:
        return "not-built", "the attempt cannot be committed for grading: %s" % error, diff_path
    grade_copy = copy.parent / (copy.name + "-grade")
    if grade_copy.exists():
        shutil.rmtree(grade_copy, ignore_errors=True)
    try:
        attempt_sha = sandbox._git(copy, "rev-parse", "HEAD").stdout.strip()
        sandbox._clone_blind(copy, attempt_sha, grade_copy)
    except (RuntimeError, OSError) as error:
        return "not-built", "the attempt's grading clone failed: %s" % error, diff_path
    try:
        _restore_test_files(copy, grade_copy, test_patch)
        mine._apply_patch(grade_copy, test_patch)
    except RuntimeError as error:
        return "not-built", "the test patch does not apply on the attempt: %s" % error, diff_path
    python = _test_python(copy)
    for command in commands:
        argv = _attempt_test_command(python, command)
        code, out = _run(argv, grade_copy, env=_python_env())
        if code in (126, 127):
            return "not-built", "the test command cannot run: %s" % " ".join(argv), diff_path
        if any("pytest" in str(part) for part in argv) and code in mine.PYTEST_NOT_RUN:
            return (
                "not-built",
                "%s: %s: %s" % (mine.PYTEST_NOT_RUN[code], " ".join(argv), mine._tail(out)),
                diff_path,
            )
        if code != 0:
            return "fails-hidden-test", None, diff_path
    return "passes-hidden-test", None, diff_path


def _progress_records(pool_path):
    """The progress file's records, one dict per readable line.

    The resume path reads the builder record of a finished run back from
    here, so a batch that died between the builder and the checks shows the
    checks the same saved attempt diff.
    """
    path = _progress_path(pool_path)
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            entries.append(record)
    return entries


def _unrun_check(pool_path, bug, run_index, station, status, reason=None):
    """Append one checking station's record with no session behind it.

    A no-change or not-built attempt is never shown to the checks, recorded
    `skipped`; a saved attempt diff that cannot be read back records the
    check `failed` with its reason. Either way the record carries no result
    fields and the run's checks are not graded.
    """
    model = _requested_model(station)
    record = {
        "bug": bug,
        "station": station,
        "run": run_index,
        "copy": "",
        "model": model,
        "family": modelslib.family(model),
        "status": status,
    }
    if reason is not None:
        record["reason"] = reason
    _append_record(pool_path, record)
    with OUTPUT_LOCK:
        if status == "skipped":
            print("replay: %s %s run %d skipped (no attempt to check)" % (bug, station, run_index))
        else:
            print("replay: %s %s run %d failed: %s" % (bug, station, run_index, reason), file=sys.stderr)


def _sweep(root):
    """Delete every copy a killed run left under `root`.

    The sandbox sweep first removes copies with no live progress entry. A
    station subfolder carries the marker and a progress entry written by the
    dead process, so the sandbox keeps it as live; this batch is one process,
    so every marked subfolder that remains at startup belongs to a dead run
    and is discarded through the sandbox's own marked-root discipline.
    """
    sandbox.cleanup_orphans(root)
    for child in sorted(root.iterdir()):
        if not child.is_dir() or os.path.islink(child):
            continue
        if (child / sandbox.MARKER).is_file():
            sandbox.discard(child, root=root)


# ------------------------------------------------------------------ commands


def _refuse_bad_root(root):
    """Refuse, before the disk is touched, a root the sandbox would refuse.

    A root inside any git work tree would put a marked root inside a project,
    and a memory file in or above it would load into every session started
    below. The marker is only written after both checks pass.
    """
    probe = Path(os.path.abspath(root))
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    code, out = _run(
        ["git", "-C", str(probe), "rev-parse", "--is-inside-work-tree"],
        probe, env=launch.git_environment(),
    )
    if code == 0 and out.strip() == "true":
        raise Refused(f"{root} is inside a git work tree")
    here = Path(os.path.abspath(root))
    for folder in (here, *here.parents):
        for name in sandbox.MEMORY_FILES:
            if (folder / name).exists():
                raise Refused(f"{folder / name} would load into every session below {root}")


def _run(argv, cwd, *, env=None, timeout=COMMAND_TIMEOUT):
    """`(returncode, stdout + stderr)` of a command through the ablation
    harness's runner, which never raises on a failing exit or a timeout."""
    return ablation._run(argv, cwd, env=env, timeout=timeout)


def _python_env():
    """The environment a project's Python runs in: no inherited virtualenv
    and no bytecode writes."""
    env = {key: value for key, value in os.environ.items() if key.upper() != "VIRTUAL_ENV"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _setup_python(tree, install=None):
    """Build `tree`'s own environment. Runs before the tree's manifest is
    recorded, so the environment and any lock file it writes are part of the
    hashed baseline.

    With `install`, the repository's install commands as argv lists (the
    bug miner's `--commands-from` list), a virtual environment is made at
    `tree/.venv` and every command runs in it; a failing command raises
    RuntimeError naming it, since tests run without their dependencies
    would measure the environment instead of the bug. A failed command runs
    once more before it fails the setup, since a build backend that asks git
    for the version can fail under load and pass on a second try. Without `install`, the
    ablation harness's setup commands run and a failing command leaves the
    tests to report the missing dependency.
    """
    if install:
        venv = mine._make_venv(tree)
        for argv in install:
            done = mine._run(argv, tree, venv)
            if done.returncode != 0:
                done = mine._run(argv, tree, venv)
            if done.returncode != 0:
                raise RuntimeError(
                    "install command %r failed twice, the second time with exit code %d: %s"
                    % (" ".join(argv), done.returncode, mine._tail(done.stderr, INSTALL_ERROR_CHARS))
                )
        return
    for argv in ablation.setup_commands(tree):
        _run(argv, tree, env=_python_env())


def _test_python(tree):
    """The command that runs `tree`'s Python: the tree's own `.venv` when
    `_setup_python` made one, else the ablation harness's choice."""
    venv_python = mine._venv_python(Path(tree) / ".venv")
    if venv_python.is_file():
        return [str(venv_python)]
    return ablation._uv_python(tree)


def _fix_patch_text(row):
    """The row's fix patch text, from `fix_patch` or else `patch`; None when
    neither field holds non-blank text."""
    for key in ("fix_patch", "patch"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _builder_prompt(bug, task_name, task_text):
    """The builder session's prompt: the task text and nothing else.

    The builder builds the fix the task asks for, so its prompt carries the
    task body only; the fix patch, the test patch and every grading path stay
    out, and no prompt names a git-history command.
    """
    return (
        "You are the builder agent for %s of `%s` in this project. Build the change the task "
        "asks for and edit the project's files to make it; the checking stations review your "
        "change afterwards. Read any file you need.\n\nThe task:\n%s\n"
        % (bug, task_name, task_text)
    )


def _exclude_harness(copy):
    """Name the harness folders `.claude/` and `.compass/` in the copy's `.git/info/exclude`.

    Git then treats them as ignored files: a session's `git stash -u` and
    `git stash pop` leave them in place, so a repository whose
    `.gitattributes` converts line endings on checkout never rewrites them.
    """
    exclude = Path(copy) / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n/.claude/\n/.compass/\n")


def _apply_attempt(copy, attempt_diff, subroot):
    """Apply the run's builder attempt to a checking station's copy.

    The attempt lands in the copy's working tree, uncommitted, the state a
    checking agent meets after a real build: the changed files hold the
    builder's code and `git diff` shows the change. The diff is written into
    the station's subfolder, outside the copy, and applied with git apply; a
    diff that does not apply raises RuntimeError naming the reason, so the
    run records a setup failure instead of a check on the unchanged code.
    """
    patch = Path(subroot) / "attempt.diff"
    patch.write_text(str(attempt_diff), encoding="utf-8", newline="")
    code, out = _run(
        ["git", "-C", str(copy), "apply", "--whitespace=nowarn", str(patch)],
        Path(subroot), env=launch.git_environment(),
    )
    if code != 0:
        raise RuntimeError("the builder attempt does not apply to the copy: %s" % out.strip()[-300:])


def _prompt_set(bug, task_name, task_text, attempt_diff):
    """The three checking-station prompts built on one run's builder attempt.

    The attempt's diff, saved by the builder station of the same run, is the
    change the review, the post-build tester and the validator judge; the
    untouched files never stand in for it. The attempt's grade and the fix
    patch and its test never enter any prompt, and no prompt names a
    git-history command.
    """
    style, correctness = ablation._review_charters()
    sentence = (
        "The change below is the builder's attempt for %s. It is applied, uncommitted, in "
        "this project's working tree; the diff shows it against the project's pre-fix "
        "state. The project's dependencies are installed in its own `.venv` folder." % bug
    )
    common = (
        "You review the builder's change for %s of `%s` in this project. %s Read any file you "
        "need.\n\nThe task:\n%s\n\nThe diff:\n```diff\n%s\n```\n\n"
        % (bug, task_name, sentence, task_text, attempt_diff)
    )
    return {
        "builder-review": (
            common + "Your charter:\n" + style + "\n\n" + correctness
            + "\n\nThe output of `compass requirements`:\n(no requirement rows for this task)\n\n"
            + ablation.FINDING_RULE
        ),
        "tester-post": (
            "You are in post-build mode for %s of `%s`. The builder has finished. %s In this "
            "project `compass` means `python .claude/cli/compass`.\n\nThe task:\n%s\n\nThe "
            "builder's diff:\n```diff\n%s\n```\n"
            % (bug, task_name, sentence, task_text, attempt_diff)
        ),
        "validator": (
            "Validate %s of `%s` as a phase of one task. %s In this project `compass` means "
            "`python .claude/cli/compass`. End with your report in your report format, with its "
            "VERDICT line.\n\nThe task:\n%s\n\nThe change under validation:\n```diff\n%s\n```\n"
            % (bug, task_name, sentence, task_text, attempt_diff)
        ),
    }


def _session_model(events, requested):
    """The model a finished session reports, else the model the run asked for."""
    model = records.init_model(events)
    if model is not None:
        return model
    model = records.build_model(records.count_tokens(events), events)
    return model if model is not None else requested


def _session_confinement(copy, private_root, started, events, *, grading=None, forbidden=()):
    """`(transcripts, failure)` for one finished session.

    The audit reads the transcript files the session wrote under the private
    configuration root, then the stream-json events the launcher parsed, and
    fails on the first tool call naming a path outside the copy or the first
    tool result carrying a line only the real fix adds; the failure names
    the path and the tool. Both sources are audited because the deny rules
    block the named places while the audit is what catches reads through
    Bash, which stays for the stations that run tests. `grading` names the
    grading copy whose fix patch supplies the fix-only lines, and `forbidden`
    the roots a Bash line must never name.
    """
    private_root = Path(private_root) if private_root is not None else launch.default_private_root()
    transcripts = confine.transcripts_since(private_root, copy, started)
    fix_lines = set()
    if grading is not None:
        try:
            patch = (Path(grading) / "fix.patch").read_text(encoding="utf-8", errors="replace")
        except OSError:
            patch = ""
        fix_lines = confine.fix_added_lines(patch)
    for transcript in transcripts:
        try:
            confine.audit_transcript(transcript, copy, forbidden=forbidden, fix_lines=fix_lines)
        except (confine.Unconfined, confine.FixLineLeak) as error:
            return transcripts, "confinement failed: %s" % error
        except RuntimeError as error:
            return transcripts, "confinement audit failed: %s" % error
    try:
        confine.audit_events(events, copy, forbidden=forbidden, fix_lines=fix_lines)
    except (confine.Unconfined, confine.FixLineLeak) as error:
        return transcripts, "confinement failed: %s" % error
    return transcripts, None


def _session_extra_args(charter):
    """The per-station grants for one session: the builder's file tools for
    the builder session, the ablation harness's grants otherwise."""
    if charter == "builder":
        return ["--agent", "builder", "--allowedTools", BUILDER_TOOLS]
    return list(ablation.session_extra_args(charter))


def _run_session(copy, prompt, charter, private_root, claude_cmd, *, grading=None, forbidden=()):
    """One station session; `(reply, model, returncode, transcripts, confinement)`.

    `transcripts` lists the transcript files the confinement audit read and
    `confinement` is the first failure's text, or None: the deny rules in the
    copy's settings block the named places and the audit catches every other
    path a tool call named outside the copy, so a session that read outside
    its copy fails its run. `grading` and `forbidden` feed the audit the
    grading copy's fix-only lines and the roots a Bash line must never name.
    The extra arguments are the per-station grants with the model pinned:
    the measured validator on its shipped model, the volume stations, the
    builder included, on the shipped balanced tier. A usage limit or an
    unreachable model aborts the whole batch through the named exceptions.
    """
    extra = _session_extra_args(charter)
    requested = SHIPPED_CHECKER_MODEL if charter == "validator" else VOLUME_MODEL
    if "--model" not in extra:
        extra += ["--model", requested]
    started = time.time()
    result = launch.run_session(
        copy, prompt, repo_root=REPO_ROOT, private_root=private_root,
        claude_cmd=claude_cmd, extra_args=extra, timeout=SESSION_TIMEOUT,
    )
    transcripts, confinement = _session_confinement(
        copy, private_root, started, result.events, grading=grading, forbidden=forbidden,
    )
    if result.status == launch.USAGE_LIMIT:
        tail = " (resets at %s)" % result.resets_at if result.resets_at else ""
        raise UsageLimit("usage limit reached%s" % tail)
    if result.status == launch.MODEL_UNREACHABLE:
        raise ModelUnreachable("%s session reached no model" % charter)
    model = _session_model(result.events, requested)
    if result.status != launch.DONE:
        return None, model, result.returncode, transcripts, confinement
    finals = [event for event in result.events if event.get("type") == "result"]
    reply = finals[-1].get("result") if finals else None
    return (reply if isinstance(reply, str) else ""), model, result.returncode, transcripts, confinement


# ------------------------------------------------------------ mechanical runs


def _existing_test_files(copy, patterns=None):
    """The repository's own test modules, relative paths, in the copy.

    A test module is a python file the ablation harness's test-path rule
    recognizes whose file name matches one of `patterns`, the file-name globs
    pytest collects: the repository's `test_files` setting from the commands
    file, else pytest's default `test_*.py` and `*_test.py`. Sample inputs
    kept under a tests folder (a linter's functional test data) match the
    path rule but not the globs, so they are not run as tests. The walk never enters `.git`, `.claude`, an environment
    folder (`.venv`, `venv`, `.tox`, `.nox`, `site-packages`) or a cache
    folder, so installed packages' own tests are not the project's.
    """
    files = []
    for folder, dirnames, filenames in os.walk(copy):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIPPED_TEST_DIRS)
        for name in filenames:
            relative = (Path(folder) / name).relative_to(copy).as_posix()
            if (
                name.endswith(".py") and ablation.is_test_path(relative, "python")
                and mine._is_test_module(relative, tuple(patterns or mine.DEFAULT_TEST_PATTERNS))
            ):
                files.append(relative)
    return sorted(files)


def _run_tests(copy, files, test_workers=1):
    """The failing tests of `files` run in `copy`, with the run's own writes off.

    The command is the ablation harness's (`uv run` where the project uses
    uv, else this interpreter). Bytecode and the pytest cache are disabled so
    the run leaves the copy byte for byte untouched; a collection or runner
    error counts as a failure of the files' tests under the harness's
    `<run ...>` marker. A test module that fails to import is reported as
    an error and the batch's other modules still run. With `test_workers` above 1, the pytest batch gains
    `-n N` for pytest-xdist (installed in the copy by the install commands);
    with the default 1 pytest runs without `-n`.
    """
    files = [name for name in files if (Path(copy) / name).is_file()]
    if not files:
        return {"failing": [], "run_errors": []}
    failing = set()
    for start in range(0, len(files), TEST_BATCH):
        batch = files[start:start + TEST_BATCH]
        flags = ["-m", "pytest"]
        if test_workers > 1:
            flags += ["-n", str(test_workers)]
        argv = _test_python(copy) + flags + [
            "-q", "-rfE", "-p", "no:cacheprovider", "--continue-on-collection-errors", *batch,
        ]
        code, out = _run(argv, copy, env=_python_env(), timeout=TEST_TIMEOUT)
        found = ablation.failing_tests(out, "python")
        if code != 0 and not found:
            found = {ablation.RUN_ERROR % (",".join(batch), code)}
        failing |= set(found)
    return {"failing": sorted(failing), "run_errors": sorted(ablation.run_errors(failing))}


def _make_fixed(copy, fix_patch, subroot):
    """`(fixed copy, error)` for the fix applied to a clone of `copy`.

    The fixed state is a second clone inside the same station subfolder, with
    the pool row's fix patch applied with git apply; it is a grading-side
    artifact no session ever enters. When the clone or the apply fails, the
    fixed copy is removed and the error text comes back instead, so the run
    records a one-state test outcome rather than a silent one.
    """
    fixed = copy.parent / (copy.name + "-fixed")
    if fixed.exists():
        shutil.rmtree(fixed, ignore_errors=True)
    code, out = _run(["git", "clone", "-q", str(copy), str(fixed)], copy.parent, env=launch.git_environment())
    if code != 0:
        return None, "clone failed: %s" % out.strip()[-300:]
    patch = subroot / "fix.patch"
    patch.write_text(str(fix_patch), encoding="utf-8", newline="")
    code, out = _run(
        ["git", "-C", str(fixed), "apply", "--whitespace=nowarn", str(patch)],
        copy.parent, env=launch.git_environment(),
    )
    if code != 0:
        shutil.rmtree(fixed, ignore_errors=True)
        return None, "apply failed: %s" % out.strip()[-300:]
    return fixed, None


def _tester_pre_tests(copy, row, subroot, install=None, test_workers=1, test_patterns=None):
    """The pre-build tester's mechanical run: `(tests, fixed, fixed manifest)`.

    The repository's existing tests run on the buggy copy and on the fixed
    copy with the row's fix patch applied; both failing sets and the run
    errors are recorded. The fixed copy and its manifest come back so the
    caller proves both copies untouched. A row with no fix patch text, or a
    patch that will not apply, records the error and no fixed outcomes, and a
    repository with no test files records zero outcomes. `test_workers` above
    1 hands every pytest batch to pytest-xdist through `-n N`, and
    `test_patterns` are the repository's test-module file-name globs.
    """
    files = _existing_test_files(copy, test_patterns)
    tests = {"files": len(files), "buggy_failing": [], "fixed_failing": [], "run_errors": []}
    if not files:
        return tests, None, None
    buggy = _run_tests(copy, files, test_workers)
    tests["buggy_failing"] = buggy["failing"]
    tests["run_errors"] = buggy["run_errors"]
    fix_patch = _fix_patch_text(row)
    if fix_patch is None:
        tests["fixed_apply_error"] = "the pool row carries no fix patch text"
        return tests, None, None
    fixed, apply_error = _make_fixed(copy, fix_patch, subroot)
    if fixed is None:
        tests["fixed_apply_error"] = apply_error
        return tests, None, None
    _setup_python(fixed, install)
    fixed_manifest = sandbox.record_manifest(fixed)
    fixed_outcome = _run_tests(fixed, files, test_workers)
    tests["fixed_failing"] = fixed_outcome["failing"]
    tests["run_errors"] = sorted(set(tests["run_errors"]) | set(fixed_outcome["run_errors"]))
    tests["unstable"] = _unstable_tests(copy, fixed, tests["buggy_failing"], tests["fixed_failing"], test_workers)
    return tests, fixed, fixed_manifest


def _one_state_test_ids(buggy_failing, fixed_failing):
    """The test ids failing in exactly one of the two states, leaving out
    the `<run ...>` markers of errored batches and a crashed pytest-xdist
    worker's id (`gw0`), which name no test."""
    return sorted(
        item for item in set(buggy_failing) ^ set(fixed_failing)
        if not item.startswith("<run ") and not XDIST_WORKER.match(item)
    )


def _rerun_ids(copy, ids, test_workers=1):
    """`(failing, unknown)` for the pytest node `ids` run again in `copy`.

    The ids run in batches of TEST_ID_BATCH with the same flags as the full
    suite run. A batch whose run ends in an error code other than pytest's
    test-failure code 1, or in code 1 with no failure reported, leaves every
    id of the batch in `unknown`.
    """
    failing, unknown = set(), set()
    for start in range(0, len(ids), TEST_ID_BATCH):
        batch = ids[start:start + TEST_ID_BATCH]
        flags = ["-m", "pytest"]
        if test_workers > 1:
            flags += ["-n", str(min(test_workers, len(batch)))]
        argv = _test_python(copy) + flags + ["-q", "-rfE", "-p", "no:cacheprovider", *batch]
        code, out = _run(argv, copy, env=_python_env(), timeout=TEST_TIMEOUT)
        found = ablation.failing_tests(out, "python")
        if code not in (0, 1) or (code == 1 and not found):
            unknown.update(batch)
            continue
        failing.update(found)
    return failing, unknown


def _unstable_tests(copy, fixed, buggy_failing, fixed_failing, test_workers=1):
    """The one-state failures whose outcome a rerun does not reproduce.

    Every test id failing in exactly one state runs CONFIRM_RERUNS more
    times in both the buggy `copy` and the `fixed` copy. An id whose
    outcome in either state differs from the full suite run in any rerun,
    or whose rerun errored, is unstable: its first result tells nothing
    about the bug.
    """
    ids = _one_state_test_ids(buggy_failing, fixed_failing)
    if not ids:
        return []
    first = {"buggy": set(buggy_failing), "fixed": set(fixed_failing)}
    unstable = set()
    for _ in range(CONFIRM_RERUNS):
        for state, tree in (("buggy", copy), ("fixed", fixed)):
            failing, unknown = _rerun_ids(tree, ids, test_workers)
            unstable |= unknown
            unstable |= {item for item in ids if item not in unknown and (item in failing) != (item in first[state])}
    return sorted(unstable)


# ------------------------------------------------------------------- stations


def _prepared_copy(pool_path, row, bug, safe, station, run_index, root, source):
    """`(subroot, prepared, copy, forbidden)` one station's blind copy.

    The copy is prepared under the station's per-run subfolder of the marked
    root and marked live with a progress entry the sandbox recognizes;
    `forbidden` names the grading copy and the repos clone (with its parent),
    the roots the session's Bash lines must never name.
    """
    subroot = root / ("%s-%s-%d" % (safe, station, run_index))
    copy = subroot / sandbox._safe_name(bug)
    prepared = sandbox.prepare(str(_sandbox_pool(pool_path, row, bug, safe, source)), bug, subroot)
    copy = prepared.agent_copy
    forbidden = [prepared.grading_copy, Path(source)]
    if Path(source).parent != Path(source):
        forbidden.append(Path(source).parent)
    with open(subroot / sandbox.PROGRESS_FILE, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"bug": bug, "station": station, "run": run_index, "pid": os.getpid()}) + "\n")
    return subroot, prepared, copy, forbidden


def _run_station(pool_path, row, bug, safe, task_text, station, run_index, root, private_root, claude_cmd, source,
                 install=None, attempt_diff=None, test_workers=1, test_patterns=None):
    """One station run on its own blind copy; returns the record.

    The copy is prepared under a per-station subfolder of the marked root,
    marked live with a progress entry the sandbox recognizes, installed with
    the station's harness files where a session will run, and hashed. Session
    stations are confined to the copy: deny rules land in the copy's own
    settings naming the grading copy and the repos clone, and each finished
    session's transcript is audited, so a tool call naming a path outside the
    copy or a tool result carrying a line only the real fix adds fails the
    record the way a failed proof does. A session station's copy has its run's
    builder attempt (`attempt_diff`, saved by the builder of the same run)
    applied before the manifest is recorded, and its prompt shows the diff; the review runs one session carrying both review charters. After the
    station's work the proof is recomputed; a difference marks the record
    failed with its reason and drops the run's results. The subfolder is then
    discarded through the sandbox's own discipline, so a completed run leaves
    no copy behind. A usage limit or an unreachable model propagates and stops
    the batch; the progress entry stays behind and the next start deletes the
    leftover. `test_workers` above 1 fans the mechanical tester-pre's pytest
    batches out over pytest-xdist.
    """
    subroot = root / ("%s-%s-%d" % (safe, station, run_index))
    copy = subroot / sandbox._safe_name(bug)
    try:
        subroot, prepared, copy, forbidden = _prepared_copy(
            pool_path, row, bug, safe, station, run_index, root, source,
        )
        if station != "tester-pre":
            if attempt_diff is None:
                raise Refused("the %s station has no builder attempt to judge" % station)
            _apply_attempt(copy, attempt_diff, subroot)
        _setup_python(copy, install)
        if station != "tester-pre":
            ablation._install(copy)
            confine.write_settings(copy, repos=[Path(source)], grading=prepared.grading_copy)
            _exclude_harness(copy)
        manifest = sandbox.record_manifest(copy)
        if station == "tester-pre":
            prompts = None
        else:
            prompts = _prompt_set(bug, safe + ".md", task_text, attempt_diff)
    except (Refused, sandbox.Refused, RuntimeError, OSError, ValueError) as error:
        return _finish(pool_path, root, subroot, {
            "bug": bug, "station": station, "run": run_index, "copy": str(copy),
            "model": MECHANICAL if station == "tester-pre" else _requested_model(station),
            "family": MECHANICAL if station == "tester-pre" else modelslib.family(_requested_model(station)),
            "status": "failed", "reason": "the run could not be set up (copy, environment, manifest or prompts): %s" % error,
        })

    extras = {}
    session_error = None
    model = None
    fixed = None
    fixed_manifest = None
    if station == "tester-pre":
        model = MECHANICAL
        extras["tests"], fixed, fixed_manifest = _tester_pre_tests(
            copy, row, subroot, install, test_workers, test_patterns,
        )
    else:
        audited = []
        # The review runs one session carrying both review charters under
        # the review-style grant, which gives it the review agent's tools.
        charter = "review-style" if station == "builder-review" else station
        reply, session_model, code, transcripts, confinement = _run_session(
            copy, prompts[station], charter, private_root, claude_cmd,
            grading=prepared.grading_copy, forbidden=forbidden,
        )
        audited.extend(str(transcript) for transcript in transcripts)
        model = session_model
        if confinement is not None:
            session_error = confinement
        elif reply is None:
            session_error = "%s session exited %s" % (charter, code)
        elif station == "builder-review":
            extras["replies"] = {"review": _save_reply(pool_path, safe, "review", run_index, reply)}
        else:
            extras["reply"] = _save_reply(pool_path, safe, charter, run_index, reply)
        if audited:
            extras["transcripts"] = list(dict.fromkeys(audited))

    if station == "tester-pre":
        proof_error, written = _prove(
            copy, manifest, allow_artifacts=True, allow_tests=False, allow_added=True,
        )
        if fixed is not None and proof_error is None:
            proof_error, _ = _prove(
                fixed, fixed_manifest, allow_artifacts=True, allow_tests=False, allow_added=True,
            )
    else:
        proof_error, written = _prove(
            copy, manifest, allow_artifacts=True, allow_tests=station == "tester-post",
        )
    if station == "tester-post" and proof_error is None and session_error is None:
        extras["tests_written"] = written
        extras["tests_dir"] = _save_tests(pool_path, safe, run_index, copy, written) if written else None

    model_value = model or _requested_model(station)
    family = MECHANICAL if station == "tester-pre" else modelslib.family(model_value)
    record = {
        "bug": bug,
        "station": station,
        "run": run_index,
        "copy": str(copy),
        "model": model_value,
        "family": family,
        "status": "ok" if not proof_error and not session_error else "failed",
    }
    reasons = [reason for reason in (proof_error, session_error) if reason]
    if reasons:
        record["reason"] = "; ".join(reasons)
    else:
        record.update(extras)
    return _finish(pool_path, root, subroot, record)


def _requested_model(station):
    """The model a station's sessions are asked to run on: the measured
    checker's shipped model for the validator, the volume tier otherwise."""
    return SHIPPED_CHECKER_MODEL if station == "validator" else VOLUME_MODEL


def _run_builder(pool_path, row, bug, safe, task_text, run_index, root, private_root, claude_cmd, source,
                 install=None, test_commands=None, test_patterns=None):
    """One builder attempt on its own blind copy; returns the record.

    The builder station runs first in its run index: one session that builds
    the fix the task asks for, in a copy confined exactly like every other
    session's (deny rules in the copy's own settings naming the grading copy
    and the repos clones, and the same transcript audit), on the builder's
    shipped volume model, with no web tools and never the fix, its test or a
    grading path in the prompt. After the session ends, the attempt is graded
    by the real fix's hidden test before any check sees it; the record
    carries `attempt_diff`, the absolute path of the saved diff (empty for
    no-change, which saves none), and `attempt_grade`, one of
    `passes-hidden-test`, `fails-hidden-test`, `no-change` or `not-built`
    (the last with its reason in `attempt_reason`). A session that read
    outside its copy or ended without a reply fails the record and leaves no
    attempt; the attempt's change is the station's own output, so the
    builder copy is exempt from the untouched proof and is discarded with
    its run.
    """
    subroot = root / ("%s-builder-%d" % (safe, run_index))
    copy = subroot / sandbox._safe_name(bug)
    try:
        subroot, prepared, copy, forbidden = _prepared_copy(
            pool_path, row, bug, safe, "builder", run_index, root, source,
        )
        _setup_python(copy, install)
        ablation._install(copy)
        agents = Path(copy) / ".claude" / "agents"
        agents.mkdir(parents=True, exist_ok=True)
        builder_agent = REPO_ROOT / "plugin" / "templates" / "agents" / "builder.md"
        shutil.copyfile(builder_agent, agents / "builder.md")
        confine.write_settings(copy, repos=[Path(source)], grading=prepared.grading_copy)
        _exclude_harness(copy)
    except (Refused, sandbox.Refused, RuntimeError, OSError, ValueError) as error:
        return _finish(pool_path, root, subroot, {
            "bug": bug, "station": "builder", "run": run_index, "copy": str(copy),
            "model": VOLUME_MODEL,
            "family": modelslib.family(VOLUME_MODEL),
            "status": "failed",
            "reason": "the run could not be set up (copy, environment or settings): %s" % error,
        })

    reply, model, code, transcripts, confinement = _run_session(
        copy, _builder_prompt(bug, safe + ".md", task_text), "builder",
        private_root, claude_cmd, grading=prepared.grading_copy, forbidden=forbidden,
    )
    model_value = model or VOLUME_MODEL
    if confinement is not None or reply is None:
        reason = confinement if confinement is not None else "builder session exited %s" % code
        return _finish(pool_path, root, subroot, {
            "bug": bug, "station": "builder", "run": run_index, "copy": str(copy),
            "model": model_value,
            "family": modelslib.family(model_value),
            "status": "failed", "reason": reason,
        })
    grade, grade_reason, diff_path = _grade_attempt(
        pool_path, row, bug, safe, run_index, copy, test_commands, test_patterns,
    )
    extras = {
        "attempt_diff": diff_path,
        "attempt_grade": grade,
    }
    if grade_reason:
        extras["attempt_reason"] = grade_reason
    if transcripts:
        extras["transcripts"] = list(dict.fromkeys(str(transcript) for transcript in transcripts))
    return _finish(pool_path, root, subroot, {
        "bug": bug, "station": "builder", "run": run_index, "copy": str(copy),
        "model": model_value,
        "family": modelslib.family(model_value),
        "status": "ok",
        **extras,
    })


def _runs_in(station, run_index):
    """True when `station` runs in run `run_index`.

    The mechanical tester-pre runs the repository's existing tests on the
    buggy and the fixed state, both fixed by the pool row, so it runs once
    per bug, in run 1; every other station runs in every run.
    """
    return station != "tester-pre" or run_index == 1


def _fail_row(pool_path, bug, runs, done, reason):
    """One failed record per station run for a row the batch cannot run: a
    copy source that cannot be resolved (a missing clone, a `repo` that is
    not an owner/name, or no --repos to map it through) or a task file the
    tasks dir does not hold.

    Each record names the bug and the reason and carries no result fields,
    so nothing of the row reaches the counts. The batch moves on to the next
    row, and a resume skips the recorded runs through the progress file.
    Returns the number of records written.
    """
    written = 0
    for run_index in range(1, runs + 1):
        for station in STATIONS:
            if (bug, station, run_index) in done or not _runs_in(station, run_index):
                continue
            model = MECHANICAL if station == "tester-pre" else _requested_model(station)
            _append_record(pool_path, {
                "bug": bug,
                "station": station,
                "run": run_index,
                "copy": "",
                "model": model,
                "family": MECHANICAL if station == "tester-pre" else modelslib.family(model),
                "status": "failed",
                "reason": reason,
            })
            written += 1
    with OUTPUT_LOCK:
        print("replay: %s failed: %s" % (bug, reason), file=sys.stderr)
    return written


def _project_ignored(copy, relatives):
    """The subset of `relatives` the repository's own ignore rules ignore.

    `git check-ignore` reads the copy's `.gitignore` files and its
    `.git/info/exclude`; the machine's global excludes file is replaced by
    the null device, so only the project's rules decide. A git failure
    returns the empty set, so every path stays judged.
    """
    if not relatives:
        return set()
    try:
        done = subprocess.run(
            ["git", "-c", "core.excludesFile=%s" % os.devnull, "-C", str(copy),
             "check-ignore", "--stdin", "-z"],
            input="\0".join(relatives).encode("utf-8"), capture_output=True,
            env=launch.git_environment(), **launch.NO_WINDOW,
        )
    except OSError:
        return set()
    if done.returncode not in (0, 1):
        return set()
    return {
        name for name in done.stdout.decode("utf-8", errors="replace").split("\0")
        if name in relatives
    }


def _prove(copy, manifest, *, allow_artifacts, allow_tests, allow_added=False):
    """`(proof error or None, test files written)` for one copy after its run.

    Every file in the manifest is compared with the copy as it is now. With
    `allow_artifacts`, a path under `__pycache__` or `.pytest_cache` is a
    test run's output, an added `<program>.exe.stackdump` is a crashed
    shell tool's dump, a file under a top-level `<name>.egg-info/`
    is an install's packaging metadata, a file added outside `.claude/` and `.compass/`
    that the repository's own ignore rules ignore is a run's output (a
    framework's state or build folder), and a path under `.claude/agent-memory/` or
    `.compass/evidence/` or `.compass/tmp/`, or `.compass/meta/usage.yaml`, is a session
    agent's own record, and both pass. With `allow_added`, a file absent from
    the manifest passes: a project's own test suite, run mechanically, may
    leave scratch files, while a changed or deleted file still fails. With `allow_tests`, an added or edited
    file on a test path (the ablation harness's test-path rule, outside
    `.claude/`), a test module or a test's data file such as a functional
    test's expected output, passes and is returned. Every other difference, and any deleted file,
    fails the proof and is named in the error.
    """
    try:
        sandbox.prove_untouched(copy, manifest)
        return None, []
    except sandbox.Touched as error:
        if not allow_artifacts and not allow_tests:
            return str(error), []
    recorded = json.loads(Path(manifest).read_text(encoding="utf-8", errors="replace")).get("files", {})
    current = sandbox._worktree_hashes(copy)
    written = []
    changed = []
    ignored = set()
    if allow_artifacts:
        ignored = _project_ignored(copy, [
            relative for relative in current
            if relative not in recorded and relative.split("/")[0] not in HARNESS_FOLDERS
        ])
    for relative in sorted(set(recorded) | set(current)):
        if recorded.get(relative) == current.get(relative):
            continue
        parts = relative.split("/")
        if relative in ignored:
            continue
        if allow_artifacts and any(part in RUN_ARTIFACT_PARTS for part in parts):
            continue
        if allow_artifacts and relative not in recorded and parts[-1].endswith(CRASH_DUMP_SUFFIX):
            continue
        if allow_artifacts and len(parts) > 1 and parts[0].endswith(BUILD_METADATA_SUFFIX):
            continue
        if allow_artifacts and relative.startswith(AGENT_NOTES_PREFIX):
            continue
        if allow_added and relative not in recorded:
            continue
        if relative not in current:
            changed.append("%s (deleted)" % relative)
        elif (
            allow_tests and parts[0] != ".claude"
            and ablation.is_test_path(relative, "python")
        ):
            written.append(relative)
        else:
            changed.append(relative if relative in recorded else "%s (added)" % relative)
    if changed:
        return "untouched proof failed: " + ", ".join(changed), []
    return None, written


def _finish(pool_path, root, subroot, record):
    """Append `record`, report it, discard the station's subfolder; return it.

    The report line takes OUTPUT_LOCK, so concurrent jobs' report lines never
    interleave each other.
    """
    _append_record(pool_path, record)
    bug, station, run_index = record["bug"], record["station"], record["run"]
    with OUTPUT_LOCK:
        if record["status"] == "ok":
            print("replay: %s %s run %d ok" % (bug, station, run_index))
        else:
            print("replay: %s %s run %d failed: %s" % (bug, station, run_index, record["reason"]), file=sys.stderr)
    if subroot.exists():
        sandbox.discard(subroot, root=root)
    return record


# --------------------------------------------------------------- parallel batch


def _run_builder_unit(pool_path, row, bug, safe, task_text, run_index, root, private_root, claude_cmd, source,
                      install, test_commands, test_patterns=None):
    """One builder unit: the attempt session and its grading; returns the
    builder record, the dict the run's checking units wait on."""
    return _run_builder(
        pool_path, row, bug, safe, task_text, run_index, root, private_root, claude_cmd, source,
        install=install, test_commands=test_commands, test_patterns=test_patterns,
    )


def _run_tester_pre_unit(pool_path, row, bug, safe, task_text, run_index, root, private_root, claude_cmd,
                         source, install, test_workers, test_patterns=None):
    """One mechanical tester-pre unit: the repository's tests on the buggy and
    the fixed state; returns 1 for the one record the unit writes."""
    _run_station(
        pool_path, row, bug, safe, task_text, "tester-pre", run_index, root, private_root,
        claude_cmd, source, install=install, test_workers=test_workers,
        test_patterns=test_patterns,
    )
    return 1


def _run_check_unit(pool_path, row, bug, safe, task_text, station, run_index, root, private_root, claude_cmd,
                    source, install, test_workers, attempts, builder_key):
    """One checking station unit, scheduled only after its run's builder unit.

    The builder record is read from `attempts`; for a run whose builder was
    already recorded when the batch started, the record was read back from
    progress into `attempts` up front, so a resume shows the checks the same
    saved attempt diff. A failed builder or a no-change or not-built attempt
    skips the check with a recorded skip, and a saved attempt diff that
    cannot be read back records the check failed, exactly as the sequential
    batch does. Returns 1 for the one record the unit writes.
    """
    attempt = attempts.get(builder_key)
    if not isinstance(attempt, dict):
        attempt = {}
    grade_ok = attempt.get("status") == "ok"
    grade = attempt.get("attempt_grade")
    if not grade_ok or grade in SKIPPED_GRADES:
        _unrun_check(pool_path, bug, run_index, station, "skipped")
        return 1
    try:
        attempt_diff = _attempt_diff_text(attempt, bug)
    except Refused as error:
        _unrun_check(pool_path, bug, run_index, station, "failed", str(error))
        return 1
    _run_station(
        pool_path, row, bug, safe, task_text, station, run_index, root, private_root, claude_cmd,
        source, install=install, attempt_diff=attempt_diff, test_workers=test_workers,
    )
    return 1


class _Task:
    """One station run unit of the parallel schedule.

    `key` is the (bug, station, run) progress key, `work` a zero-argument
    callable returning the unit's record or record count, and `deps` the
    keys whose units must finish first. The scheduler holds the per-unit
    ready count and waiter list.
    """

    def __init__(self, key, work, deps=()):
        self.key = key
        self.work = work
        self.deps = set(deps)
        self.remaining = len(self.deps)
        self.waiters = []


def _run_parallel_batch(pool_path, rows, done, done_records, tasks_dir, root, private_root, claude_cmd, repos,
                        runs, installs, attempt_tests, jobs, test_workers, test_patterns=None):
    """Run the grid with up to `jobs` units in flight; returns the record count.

    Every pool row's units form one dependency graph: a run index's builder
    and its mechanical tester-pre start together, the run's three checking
    stations wait for the builder unit (whose record is appended before the
    unit returns), and one bug's run indexes are independent, so they overlap
    too. A UsageLimit or ModelUnreachable from any unit stops the batch: no
    further unit starts, the units already running finish, and the exception
    is raised for `run` to report and exit on. Any other unit
    exception is raised too, never swallowed.
    """
    test_patterns = test_patterns or {}
    tasks = []
    attempts = {}
    written = 0
    for number, row in enumerate(rows, start=1):
        bug = _row_id(row, number)
        if row.get("cutoff") == "excluded":
            with OUTPUT_LOCK:
                print("replay: skipped %s: the pool marks it cutoff excluded" % bug)
            continue
        safe = taskwriter._safe_name(bug)
        try:
            source = _resolve_source(pool_path, row, bug, repos)
        except Refused as error:
            written += _fail_row(pool_path, bug, runs, done, str(error))
            continue
        try:
            task_text = _task_text(tasks_dir, bug)
        except Refused as error:
            written += _fail_row(pool_path, bug, runs, done, str(error))
            continue
        install = installs.get(row.get("repo"))
        test_commands = attempt_tests.get(row.get("repo"))
        for run_index in range(1, runs + 1):
            builder_key = (bug, "builder", run_index)
            if builder_key in done:
                attempts[builder_key] = done_records.get(builder_key)
            else:
                tasks.append(_Task(
                    builder_key,
                    functools.partial(
                        _run_builder_unit, pool_path, row, bug, safe, task_text, run_index, root,
                        private_root, claude_cmd, source, install, test_commands,
                        test_patterns.get(row.get("repo")),
                    ),
                ))
            tester_key = (bug, "tester-pre", run_index)
            if tester_key not in done and _runs_in("tester-pre", run_index):
                tasks.append(_Task(
                    tester_key,
                    functools.partial(
                        _run_tester_pre_unit, pool_path, row, bug, safe, task_text, run_index, root,
                        private_root, claude_cmd, source, install, test_workers,
                        test_patterns.get(row.get("repo")),
                    ),
                ))
            for station in CHECKING_STATIONS:
                key = (bug, station, run_index)
                if key in done:
                    continue
                # A run whose builder is already recorded has no builder
                # unit to wait for; its record was seeded into `attempts`.
                tasks.append(_Task(
                    key,
                    functools.partial(
                        _run_check_unit, pool_path, row, bug, safe, task_text, station, run_index,
                        root, private_root, claude_cmd, source, install, test_workers, attempts,
                        builder_key,
                    ),
                    deps=() if builder_key in done else (builder_key,),
                ))
    by_key = {task.key: task for task in tasks}
    for task in tasks:
        task.remaining = len(task.deps)
        for dependency in task.deps:
            by_key[dependency].waiters.append(task)
    ready = deque(task for task in tasks if not task.remaining)
    executor = ThreadPoolExecutor(max_workers=jobs)
    futures = {}
    stop = False
    terminal_error = None
    fatal_error = None

    def settle(future):
        """(stopped, records) for one finished unit: a UsageLimit, a
        ModelUnreachable or any other unit exception sets the stop flags and
        is kept for the raise; a finished builder unit's record feeds the
        units that waited on it."""
        nonlocal terminal_error, fatal_error
        task = futures.pop(future)
        try:
            result = future.result()
        except UsageLimit as error:
            if terminal_error is None:
                terminal_error = error
            return True, 0
        except ModelUnreachable as error:
            if terminal_error is None:
                terminal_error = error
            return True, 0
        except BaseException as error:
            if fatal_error is None:
                fatal_error = error
            return True, 0
        if isinstance(result, dict) and task.key[1] == "builder":
            attempts[task.key] = result
        for waiter in task.waiters:
            waiter.remaining -= 1
            if not waiter.remaining:
                ready.append(waiter)
        return False, (result if isinstance(result, int) else 1)

    def submit_ready():
        while ready and not stop:
            task = ready.popleft()
            futures[executor.submit(task.work)] = task

    try:
        submit_ready()
        while futures:
            finished, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in finished:
                stopped, count = settle(future)
                written += count
                if stopped:
                    stop = True
            if stop:
                # Cancel every unit that never started and let the units
                # already running finish, then check their outcomes too.
                executor.shutdown(wait=True, cancel_futures=True)
                for future in list(futures):
                    if future.cancelled():
                        futures.pop(future)
                        continue
                    _, count = settle(future)
                    written += count
                break
            submit_ready()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    if fatal_error is not None:
        raise fatal_error
    if terminal_error is not None:
        raise terminal_error
    return written


def run(args):
    """Run the replay grid and return the exit code; resumes from progress."""
    pool_path = Path(os.path.abspath(args.pool))
    tasks_dir = Path(os.path.abspath(args.tasks))
    root = Path(os.path.abspath(args.root))
    repos = Path(os.path.abspath(args.repos)) if args.repos else None
    _refuse_bad_root(root)
    root.mkdir(parents=True, exist_ok=True)
    marker = root / sandbox.MARKER
    if not marker.is_file():
        marker.write_text(
            "Copies under this folder are blind throwaway real-bug copies.\n", encoding="utf-8",
        )
    _sweep(root)
    rows = _read_pool(pool_path)
    done = _read_done(pool_path)
    done_records = {
        (record.get("bug"), record.get("station"), record.get("run")): record
        for record in _progress_records(pool_path)
    }
    claude_cmd = shlex.split(args.claude_cmd) if args.claude_cmd else None
    installs = {}
    attempt_tests = {}
    test_patterns = {}
    if args.commands_from:
        for repo, record in mine._read_json_object(args.commands_from).items():
            listed = record.get("install") if isinstance(record, dict) else None
            installs[repo] = mine._split_commands(listed) or list(mine.DEFAULT_INSTALL_COMMANDS)
            test_listed = record.get("test") if isinstance(record, dict) else None
            attempt_tests[repo] = mine._split_commands(test_listed)
            globs = record.get("test_files") if isinstance(record, dict) else None
            if globs:
                test_patterns[repo] = tuple(globs)
    written = 0
    try:
        if args.jobs > 1:
            written = _run_parallel_batch(
                pool_path, rows, done, done_records, tasks_dir, root, args.private_root, claude_cmd,
                repos, args.runs, installs, attempt_tests, args.jobs, args.test_workers,
                test_patterns,
            )
        else:
            for number, row in enumerate(rows, start=1):
                bug = _row_id(row, number)
                if row.get("cutoff") == "excluded":
                    with OUTPUT_LOCK:
                        print("replay: skipped %s: the pool marks it cutoff excluded" % bug)
                    continue
                safe = taskwriter._safe_name(bug)
                try:
                    source = _resolve_source(pool_path, row, bug, repos)
                except Refused as error:
                    written += _fail_row(pool_path, bug, args.runs, done, str(error))
                    continue
                try:
                    task_text = _task_text(tasks_dir, bug)
                except Refused as error:
                    written += _fail_row(pool_path, bug, args.runs, done, str(error))
                    continue
                for run_index in range(1, args.runs + 1):
                    builder_key = (bug, "builder", run_index)
                    if builder_key in done:
                        attempt = done_records.get(builder_key)
                    else:
                        attempt = _run_builder(
                            pool_path, row, bug, safe, task_text, run_index,
                            root, args.private_root, claude_cmd, source,
                            install=installs.get(row.get("repo")),
                            test_commands=attempt_tests.get(row.get("repo")),
                            test_patterns=test_patterns.get(row.get("repo")),
                        )
                        written += 1
                    if not isinstance(attempt, dict):
                        attempt = {}
                    for station in STATIONS:
                        if (bug, station, run_index) in done:
                            continue
                        if station == "builder" or not _runs_in(station, run_index):
                            continue
                        attempt_diff = None
                        if station in CHECKING_STATIONS:
                            grade_ok = attempt.get("status") == "ok"
                            grade = attempt.get("attempt_grade")
                            if not grade_ok or grade in SKIPPED_GRADES:
                                _unrun_check(pool_path, bug, run_index, station, "skipped")
                                written += 1
                                continue
                            try:
                                attempt_diff = _attempt_diff_text(attempt, bug)
                            except Refused as error:
                                _unrun_check(pool_path, bug, run_index, station, "failed", str(error))
                                written += 1
                                continue
                        _run_station(
                            pool_path, row, bug, safe, task_text, station, run_index,
                            root, args.private_root, claude_cmd, source,
                            install=installs.get(row.get("repo")),
                            attempt_diff=attempt_diff,
                            test_workers=args.test_workers,
                            test_patterns=test_patterns.get(row.get("repo")),
                        )
                        written += 1
    except UsageLimit as error:
        with OUTPUT_LOCK:
            print("usage limit: %s; run the same command again to resume" % error, file=sys.stderr)
        return EXIT_USAGE_LIMIT
    except ModelUnreachable as error:
        with OUTPUT_LOCK:
            print(
                "model unreachable: %s; sign the sandbox Claude config in again, then run the same "
                "command to resume" % error,
                file=sys.stderr,
            )
        return EXIT_MODEL_UNREACHABLE
    with OUTPUT_LOCK:
        print(
            "replay: wrote %d station records this run; progress in %s"
            % (written, _progress_path(pool_path))
        )
    return 0


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="replay.py", description="Replay the checking stations, each run starting with a builder attempt.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    run_parser = verbs.add_parser("run", help="run the replay grid, resuming from the progress file")
    run_parser.add_argument("--pool", required=True, help="pool JSONL written by pool.py")
    run_parser.add_argument("--tasks", required=True, help="directory of task files written by taskwriter.py")
    run_parser.add_argument(
        "--runs", type=int, default=3,
        help="station runs per bug (default: %(default)s); the final-check measure passes 10",
    )
    run_parser.add_argument(
        "--root", default=str(sandbox.DEFAULT_ROOT), help="marked root the blind copies live under",
    )
    run_parser.add_argument(
        "--private-root", default=None, help="isolated session configuration root",
    )
    run_parser.add_argument(
        "--claude-cmd", default=None,
        help="the session command, shlex.split into an argument list and resolved through the "
        "headless launcher; without it the real claude command runs",
    )
    run_parser.add_argument(
        "--commands-from", default=None,
        help="JSON file keyed by owner/name with each repository's install and test command "
        "strings, the bug miner's verify-commands shape; a listed repository's copies get their "
        "own .venv built with its install commands, its tests run in it, the attempt's "
        "hidden tests run through its test commands, and its optional test_files globs name "
        "the test modules the mechanical tester-pre runs (pytest's test_*.py and *_test.py "
        "otherwise)",
    )
    run_parser.add_argument(
        "--repos", default=None,
        help="directory of local clones named owner__name: a pool row's owner/name (`repo`) "
        "maps to the clone DIR/owner__name its copies are made from; a row whose clone is "
        "absent fails with named records",
    )
    run_parser.add_argument(
        "--test-workers", type=int, default=1,
        help="pytest-xdist workers for every mechanical tester-pre test batch, passed to pytest "
        "as -n N (xdist is installed in each copy by the install commands); the default "
        "%(default)s runs pytest without -n",
    )
    run_parser.add_argument(
        "--jobs", type=int, default=1,
        help="station runs scheduled at once across the pool rows (default: %(default)s, the "
        "exact sequential order); with more, a run index's tester-pre runs alongside its "
        "builder, the checking stations of a finished builder run start side by side, and one "
        "bug's run indexes overlap",
    )
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if args.runs < 1:
        print("replay: --runs must be at least 1", file=sys.stderr)
        return 2
    if args.jobs < 1:
        print("replay: --jobs must be at least 1", file=sys.stderr)
        return 2
    if args.test_workers < 1:
        print("replay: --test-workers must be at least 1", file=sys.stderr)
        return 2
    try:
        return run(args)
    except (Refused, sandbox.Refused, launch.Refused, OSError, RuntimeError) as error:
        print("replay: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
