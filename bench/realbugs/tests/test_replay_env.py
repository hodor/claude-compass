"""Tests for the replay driver's per-copy Python environment.

A repository's tests run in the copy's own virtual environment, built from
the repository's install commands, so a station measures the bug rather
than the harness's own interpreter; a large suite runs in batches small
enough for a Windows command line; build output folders are not tests.
"""

import sys
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parent.parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import replay  # noqa: E402


def test_install_commands_build_the_copys_own_environment_and_tests_run_in_it(tmp_path):
    """Adversarial where: the repository's install commands are ignored, so
    its tests run in the interpreter running the harness, which lacks the
    project's dependencies, and every test file fails as one collection
    error. With install commands, the copy gets its own .venv, each command
    runs in it, and the test command is that environment's interpreter."""
    tree = tmp_path / "copy"
    tree.mkdir()
    replay._setup_python(tree, [["python", "-c", "import sys; open('where.txt','w').write(sys.prefix)"]])
    venv = tree / ".venv"
    assert venv.is_dir(), "no environment was made in the copy"
    where = Path((tree / "where.txt").read_text(encoding="utf-8"))
    assert where.resolve() == venv.resolve(), f"the install ran outside the copy's environment: {where}"
    python = replay._test_python(tree)
    assert Path(python[0]).resolve().is_relative_to(venv.resolve()), python


def test_a_failing_install_command_fails_the_setup_naming_the_command(tmp_path):
    """Adversarial where: a failed install is ignored and the tests run
    without their dependencies, so the station measures the environment."""
    tree = tmp_path / "copy"
    tree.mkdir()
    with pytest.raises(RuntimeError, match="exit code 3"):
        replay._setup_python(tree, [["python", "-c", "raise SystemExit(3)"]])


def test_a_large_suite_runs_in_batches_whose_failures_are_merged(tmp_path, monkeypatch):
    """Adversarial where: every test path goes into one command line, which
    Windows caps at 32,767 characters, so a large suite fails as one run
    error; or only the last batch's failures are kept."""
    files = []
    for n in range(replay.TEST_BATCH * 2 + 1):
        name = "tests/test_%04d.py" % n
        (tmp_path / "tests").mkdir(exist_ok=True)
        (tmp_path / name).write_text("", encoding="utf-8")
        files.append(name)
    calls = []

    def run(argv, cwd, *, env=None, timeout=None):
        batch = [arg for arg in argv if arg.startswith("tests/")]
        calls.append(batch)
        return 1, "FAILED %s::test_x - boom\n" % batch[0]

    monkeypatch.setattr(replay, "_run", run)
    result = replay._run_tests(tmp_path, files)
    assert len(calls) == 3, f"expected three batches, got {len(calls)}"
    assert all(len(batch) <= replay.TEST_BATCH for batch in calls), [len(b) for b in calls]
    assert sorted(sum(calls, [])) == sorted(files), "a test file was dropped or repeated"
    assert len(result["failing"]) == 3, f"failures from some batches were lost: {result!r}"


def test_build_output_folders_are_not_the_project_s_tests(tmp_path):
    """Adversarial where: a package build's copy of the sources under build/
    is walked as the project's tests, so every test runs twice and the
    build copies fail to import."""
    for name in ("tests/test_a.py", "build/lib/pkg/tests/test_a.py", "node_modules/x/test_b.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    assert replay._existing_test_files(tmp_path) == ["tests/test_a.py"]


def test_mechanical_suite_scratch_files_and_agent_notes_pass_the_proof(tmp_path):
    """Adversarial where: a scratch file the project's own suite leaves, or
    a session agent's notes under .claude/agent-memory/, fail the untouched
    proof, so the station's results are dropped for no leak; or the
    allowance lets an edited or deleted source file through."""
    import json
    import sandbox
    copy = tmp_path / "copy"
    (copy / "src").mkdir(parents=True)
    (copy / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (copy / "src" / "gone.py").write_text("y = 1\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)
    (copy / "foo.bar").write_text("scratch\n", encoding="utf-8")
    notes = copy / ".claude" / "agent-memory" / "validator"
    notes.mkdir(parents=True)
    (notes / "MEMORY.md").write_text("note\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False, allow_added=True)
    assert error is None, error
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error and "foo.bar" in error and "agent-memory" not in error, error
    (copy / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (copy / "src" / "gone.py").unlink()
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False, allow_added=True)
    assert error and "src/app.py" in error and "src/gone.py (deleted)" in error, error


def test_sample_inputs_under_tests_are_not_run_as_tests(tmp_path):
    """Adversarial where: a linter keeps hundreds of sample input files under
    tests/functional; walked as tests, each is handed to pytest and the
    mechanical run spends its time collecting data files."""
    for name in (
        "tests/test_a.py", "tests/b_test.py", "tests/functional/u/unused_import.py",
        "tests/regrtest_data/sample.py", "tests/conftest.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    assert replay._existing_test_files(tmp_path) == ["tests/b_test.py", "tests/test_a.py"]


def test_repository_test_globs_replace_the_default(tmp_path):
    """Adversarial where: a repository's own test_files globs are ignored, so
    a test module named outside pytest's default is never run, or a default
    match the repository excludes is run anyway."""
    for name in ("tests/test_a.py", "tests/b_test.py", "tests/check_c.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    assert replay._existing_test_files(tmp_path, ("test_*.py", "check_*.py")) == [
        "tests/check_c.py", "tests/test_a.py",
    ]


def test_run_threads_the_repository_globs_to_tester_pre(tmp_path, monkeypatch):
    """Adversarial where: the commands file's test_files globs are read but
    never reach the tester-pre walk, sequential or parallel."""
    import json as _json
    from types import SimpleNamespace

    commands = tmp_path / "commands.json"
    commands.write_text(_json.dumps({
        "o/r": {"install": ["pip install -e ."], "test": ["pytest {tests}"], "test_files": ["check_*.py"]},
    }), encoding="utf-8")
    pool = tmp_path / "pool.jsonl"
    pool.write_text(_json.dumps({"instance_id": "o__r-1", "repo": "o/r"}) + "\n", encoding="utf-8")
    seen = []

    def station(*args, **kwargs):
        if args[5] == "tester-pre":
            seen.append(kwargs.get("test_patterns"))
        return {"status": "ok"}

    monkeypatch.setattr(replay, "_resolve_source", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(replay, "_task_text", lambda *a, **k: "task")
    monkeypatch.setattr(replay, "_run_builder", lambda *a, **k: {"status": "ok", "attempt_grade": "no-change"})
    monkeypatch.setattr(replay, "_run_station", station)
    monkeypatch.setattr(replay, "_unrun_check", lambda *a, **k: None)
    monkeypatch.setattr(replay, "_sweep", lambda root: None)
    for jobs in (1, 2):
        (tmp_path / "progress.jsonl").unlink(missing_ok=True)
        args = SimpleNamespace(
            pool=str(pool), tasks=str(tmp_path), root=str(tmp_path / "root"), repos=None,
            private_root=None, claude_cmd=None, commands_from=str(commands), runs=1,
            jobs=jobs, test_workers=1,
        )
        monkeypatch.setattr(replay, "_refuse_bad_root", lambda root: None)
        replay.run(args)
    assert seen == [("check_*.py",), ("check_*.py",)], seen


def _git_copy(tmp_path):
    """A git repository with one committed source file, LF endings kept."""
    import subprocess
    copy = tmp_path / "copy"
    (copy / "pkg").mkdir(parents=True)
    (copy / "pkg" / "mod.py").write_bytes(b"def f():\n    return 1\n")
    for argv in (
        ["git", "init", "-q"], ["git", "config", "core.autocrlf", "false"],
        ["git", "add", "-A"],
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base"],
    ):
        subprocess.run(argv, cwd=copy, check=True, capture_output=True)
    return copy


ATTEMPT = (
    "diff --git a/pkg/mod.py b/pkg/mod.py\n"
    "--- a/pkg/mod.py\n+++ b/pkg/mod.py\n"
    "@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2\n"
    "diff --git a/pkg/new.py b/pkg/new.py\nnew file mode 100644\n"
    "--- /dev/null\n+++ b/pkg/new.py\n@@ -0,0 +1 @@\n+X = 1\n"
)


def test_a_check_copy_holds_the_builder_attempt_uncommitted(tmp_path):
    """Adversarial where: a checking station's copy holds the unchanged code
    while its prompt shows the attempt, so the checker judges code the
    builder never left, or edits the source to put the attempt in place."""
    import subprocess
    copy = _git_copy(tmp_path)
    subroot = tmp_path / "sub"
    subroot.mkdir()
    replay._apply_attempt(copy, ATTEMPT, subroot)
    assert (copy / "pkg" / "mod.py").read_bytes() == b"def f():\n    return 2\n"
    assert (copy / "pkg" / "new.py").read_bytes() == b"X = 1\n"
    head = subprocess.run(["git", "log", "--oneline"], cwd=copy, capture_output=True, text=True).stdout
    assert len(head.splitlines()) == 1, "the attempt must stay uncommitted: %r" % head
    assert not (copy / "attempt.diff").exists(), "the diff file must stay outside the copy"


def test_an_attempt_that_does_not_apply_fails_the_setup(tmp_path):
    """Adversarial where: a diff that does not apply is swallowed and the
    check runs on the unchanged code as if it were the attempt."""
    copy = _git_copy(tmp_path)
    subroot = tmp_path / "sub"
    subroot.mkdir()
    bad = ATTEMPT.replace("-    return 1", "-    return 99")
    with pytest.raises(RuntimeError, match="does not apply"):
        replay._apply_attempt(copy, bad, subroot)
    assert (copy / "pkg" / "mod.py").read_bytes() == b"def f():\n    return 1\n"


def test_a_post_build_tester_may_add_test_data_but_not_edit_source(tmp_path):
    """Adversarial where: a functional test's expected-output file under
    tests/ fails the proof, dropping a legitimate post-build test, or the
    widened allowance lets an edited source file through."""
    import sandbox
    copy = tmp_path / "copy"
    (copy / "pkg").mkdir(parents=True)
    (copy / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)
    data = copy / "tests" / "functional" / "t"
    data.mkdir(parents=True)
    (data / "case.py").write_text("x = 1\n", encoding="utf-8")
    (data / "case.txt").write_text("too-many-locals:1\n", encoding="utf-8")
    (data / "case.rc").write_text("[MAIN]\n", encoding="utf-8")
    error, written = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=True)
    assert error is None, error
    assert sorted(written) == [
        "tests/functional/t/case.py", "tests/functional/t/case.rc", "tests/functional/t/case.txt",
    ], written
    (copy / "pkg" / "mod.py").write_text("x = 2\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=True)
    assert error and "pkg/mod.py" in error, error


def test_the_final_check_s_compass_records_pass_but_project_vault_edits_fail(tmp_path):
    """Adversarial where: the evidence files and usage counts the compass
    CLI writes while the final check runs its audits fail the proof, so
    every final check is dropped; or the allowance lets a source edit or
    another .compass file through."""
    import sandbox
    copy = tmp_path / "copy"
    (copy / "pkg").mkdir(parents=True)
    (copy / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)
    evidence = copy / ".compass" / "evidence" / "TASK-1"
    evidence.mkdir(parents=True)
    (evidence / "reach.json").write_text("{}\n", encoding="utf-8")
    (copy / ".compass" / "meta").mkdir()
    (copy / ".compass" / "meta" / "usage.yaml").write_text("n: 1\n", encoding="utf-8")
    reach = copy / ".compass" / "tmp" / "reach" / "20261208T123236615666Z"
    reach.mkdir(parents=True)
    (reach / ".coverage").write_bytes(b"sqlite")
    (reach / "coverage.xml").write_text("<coverage/>\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error is None, error
    (copy / ".compass" / "tmpx.md").write_text("x\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error and ".compass/tmpx.md" in error, error
    (copy / ".compass" / "tmpx.md").unlink()
    (copy / ".compass" / "active.md").write_text("x\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error and ".compass/active.md" in error, error


def test_the_hidden_test_replaces_a_builder_test_in_the_same_file(tmp_path):
    """Adversarial where: a builder that wrote its own test into the file the
    hidden test patch also changes makes the patch fail to apply, or the
    single-commit grading clone has no pre-fix parent to restore from, so
    the attempt grades not-built and its run is lost; or the restore also
    reverts the attempt's source change, so every attempt grades as the
    untouched code."""
    import subprocess
    copy = _git_copy(tmp_path)
    (copy / "tests").mkdir()
    (copy / "tests" / "data.py").write_bytes(b"a = 1\n")
    for argv in (["git", "add", "-A"], ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base2"]):
        subprocess.run(argv, cwd=copy, check=True, capture_output=True)
    (copy / "pkg" / "mod.py").write_bytes(b"def f():\n    return 2\n")
    (copy / "tests" / "data.py").write_bytes(b"a = 1\nbuilder = 1\n")
    (copy / "tests" / "builder_new.py").write_bytes(b"x = 1\n")
    for argv in (["git", "add", "-A"], ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "attempt"]):
        subprocess.run(argv, cwd=copy, check=True, capture_output=True)
    test_patch = (
        "diff --git a/tests/data.py b/tests/data.py\n--- a/tests/data.py\n+++ b/tests/data.py\n"
        "@@ -1 +1,2 @@\n a = 1\n+hidden = 1\n"
        "diff --git a/tests/builder_new.py b/tests/builder_new.py\nnew file mode 100644\n"
        "--- /dev/null\n+++ b/tests/builder_new.py\n@@ -0,0 +1 @@\n+y = 2\n"
    )
    grade = tmp_path / "grade"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", "-c", "core.autocrlf=false", copy.as_uri(), str(grade)],
        check=True, capture_output=True,
    )
    replay._restore_test_files(copy, grade, test_patch)
    import mine
    mine._apply_patch(grade, test_patch)
    assert (grade / "tests" / "data.py").read_bytes() == b"a = 1\nhidden = 1\n"
    assert (grade / "tests" / "builder_new.py").read_bytes() == b"y = 2\n"
    assert (grade / "pkg" / "mod.py").read_bytes() == b"def f():\n    return 2\n"


def _stash_round_trip(copy):
    import subprocess
    for argv in (["git", "stash", "-u", "-q"], ["git", "stash", "pop", "-q"]):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t"] + argv[1:],
            cwd=copy, check=True, capture_output=True,
        )


def test_a_stash_round_trip_leaves_the_harness_install_byte_for_byte(tmp_path):
    """Adversarial where: a checker runs `git stash -u` and `git stash pop`
    to compare against the unchanged code, and a repository whose
    `.gitattributes` says `* text=auto` checks the LF harness files back
    out with CRLF endings on Windows, so the untouched proof drops the run."""
    import subprocess
    import sandbox
    copy = _git_copy(tmp_path)
    (copy / ".gitattributes").write_bytes(b"* text=auto\n")
    subprocess.run(["git", "add", "-A"], cwd=copy, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "attrs"],
        cwd=copy, check=True, capture_output=True,
    )
    subprocess.run(["git", "config", "core.eol", "crlf"], cwd=copy, check=True, capture_output=True)
    (copy / ".claude" / "cli").mkdir(parents=True)
    (copy / ".claude" / "cli" / "tool.py").write_bytes(b"A = 1\nB = 2\n")
    (copy / ".compass" / "meta").mkdir(parents=True)
    (copy / ".compass" / "meta" / "plugin.yaml").write_bytes(b"v: 1\n")
    replay._exclude_harness(copy)
    (copy / "pkg" / "mod.py").write_bytes(b"def f():\r\n    return 2\r\n")
    manifest = sandbox.record_manifest(copy)
    _stash_round_trip(copy)
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=True)
    assert error is None, error


def test_without_the_exclude_a_stash_round_trip_rewrites_the_install(tmp_path):
    """Adversarial where: the round trip is byte-exact anyway, so the
    exclude test above passes without proving the exclude does anything."""
    import subprocess
    import sandbox
    copy = _git_copy(tmp_path)
    (copy / ".gitattributes").write_bytes(b"* text=auto\n")
    subprocess.run(["git", "add", "-A"], cwd=copy, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "attrs"],
        cwd=copy, check=True, capture_output=True,
    )
    subprocess.run(["git", "config", "core.eol", "crlf"], cwd=copy, check=True, capture_output=True)
    (copy / ".claude" / "cli").mkdir(parents=True)
    (copy / ".claude" / "cli" / "tool.py").write_bytes(b"A = 1\nB = 2\n")
    manifest = sandbox.record_manifest(copy)
    _stash_round_trip(copy)
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=True)
    assert error and ".claude/cli/tool.py" in error, error


def test_the_exclude_keeps_the_attempt_visible_to_git(tmp_path):
    """Adversarial where: the exclude hides the builder's own source change
    from `git status`, so a checker diffing the copy sees no attempt."""
    import subprocess
    copy = _git_copy(tmp_path)
    replay._exclude_harness(copy)
    (copy / "pkg" / "mod.py").write_bytes(b"def f():\n    return 2\n")
    (copy / "pkg" / "new.py").write_bytes(b"X = 1\n")
    (copy / ".claude").mkdir()
    (copy / ".claude" / "settings.json").write_bytes(b"{}\n")
    status = subprocess.run(
        ["git", "status", "--short"], cwd=copy, capture_output=True, text=True, check=True,
    ).stdout
    assert "pkg/mod.py" in status and "pkg/new.py" in status, status
    assert ".claude" not in status, status


def test_an_attempt_on_a_crlf_file_applies_to_a_check_copy(tmp_path):
    """Adversarial where: the attempt's diff is read through text-mode
    newline translation, so the `\r` of a file stored with CRLF endings
    (a `-text` test data file) drops out of its context lines and the diff
    no longer applies to the checking station's copy."""
    import subprocess

    def repo(name):
        copy = tmp_path / name
        (copy / "tests").mkdir(parents=True)
        (copy / ".gitattributes").write_bytes(b"* text=auto\ntests/** -text\n")
        (copy / "tests" / "case.py").write_bytes(b"a = 1\r\nb = 2\r\n")
        for argv in (
            ["git", "init", "-q"], ["git", "config", "core.autocrlf", "false"],
            ["git", "add", "-A"],
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base"],
        ):
            subprocess.run(argv, cwd=copy, check=True, capture_output=True)
        return copy

    builder = repo("builder")
    (builder / "tests" / "case.py").write_bytes(b"a = 1\r\nb = 2\r\nc = 3\r\n")
    subprocess.run(["git", "add", "-A"], cwd=builder, check=True, capture_output=True)
    done = replay._git_diff_bytes(builder)
    assert done.returncode == 0, done.stderr
    assert "b = 2\r\n" in done.stdout, repr(done.stdout)
    saved = tmp_path / "attempt.diff"
    saved.write_text(done.stdout, encoding="utf-8", newline="")
    text = replay._attempt_diff_text({"attempt_diff": str(saved)}, "bug")
    check = repo("check")
    subroot = tmp_path / "sub"
    subroot.mkdir()
    replay._apply_attempt(check, text, subroot)
    assert (check / "tests" / "case.py").read_bytes() == b"a = 1\r\nb = 2\r\nc = 3\r\n"


def test_a_crashed_shell_tool_s_dump_passes_but_an_edited_one_fails(tmp_path):
    """Adversarial where: the `grep.exe.stackdump` a crashed MSYS tool
    writes into the copy fails the final check's proof and drops the run;
    or the allowance lets through any file ending in the suffix that the
    copy already held, or a change outside the artifact allowance."""
    import sandbox
    copy = tmp_path / "copy"
    (copy / "pkg").mkdir(parents=True)
    (copy / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (copy / "pkg" / "old.exe.stackdump").write_text("kept\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)
    (copy / "grep.exe.stackdump").write_text("Exception: STATUS_ACCESS_VIOLATION\n", encoding="utf-8")
    (copy / "pkg" / "sed.exe.stackdump").write_text("dump\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error is None, error
    error, _ = replay._prove(copy, manifest, allow_artifacts=False, allow_tests=False)
    assert error and "grep.exe.stackdump" in error, error
    (copy / "pkg" / "old.exe.stackdump").write_text("changed\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error and "pkg/old.exe.stackdump" in error, error


def test_an_install_s_packaging_metadata_passes_but_a_nested_one_fails(tmp_path):
    """Adversarial where: a final check that installs the project into its
    own environment rewrites `pylint.egg-info/SOURCES.txt` and the proof
    drops the run; or the allowance reaches a source file, a nested folder
    whose name merely ends in `.egg-info`, or a top-level file so named."""
    import sandbox
    copy = tmp_path / "copy"
    (copy / "pkg" / "fake.egg-info").mkdir(parents=True)
    (copy / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (copy / "pkg" / "fake.egg-info" / "a.txt").write_text("a\n", encoding="utf-8")
    (copy / "proj.egg-info").mkdir()
    (copy / "proj.egg-info" / "SOURCES.txt").write_text("pkg/mod.py\n", encoding="utf-8")
    (copy / "top.egg-info.py").write_text("y = 1\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)
    (copy / "proj.egg-info" / "SOURCES.txt").write_text("pkg/mod.py\npkg/new.py\n", encoding="utf-8")
    (copy / "proj.egg-info" / "PKG-INFO").write_text("Name: proj\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error is None, error
    error, _ = replay._prove(copy, manifest, allow_artifacts=False, allow_tests=False)
    assert error and "proj.egg-info/SOURCES.txt" in error, error
    (copy / "pkg" / "fake.egg-info" / "a.txt").write_text("b\n", encoding="utf-8")
    (copy / "top.egg-info.py").write_text("y = 2\n", encoding="utf-8")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error and "pkg/fake.egg-info/a.txt" in error and "top.egg-info.py" in error, error


def test_files_the_project_ignores_pass_but_harness_and_tracked_files_fail(tmp_path):
    """Adversarial where: a framework's test run writes its state and build
    folders (reflex's `.states/` and `.web/`, both in its `.gitignore`) and
    the proof drops the run; or the allowance lets through a tracked file's
    edit under an ignored pattern, a file added under `.claude/` such as a
    settings override, or a file the project does not ignore."""
    import subprocess
    import sandbox
    copy = _git_copy(tmp_path)
    (copy / ".gitignore").write_bytes(b".states\n.web\n*.local.json\n")
    (copy / ".web").mkdir()
    (copy / ".web" / "tracked.css").write_bytes(b"a{}\n")
    subprocess.run(["git", "add", "-A", "-f"], cwd=copy, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "ignore"],
        cwd=copy, check=True, capture_output=True,
    )
    replay._exclude_harness(copy)
    manifest = sandbox.record_manifest(copy)
    (copy / ".states").mkdir()
    (copy / ".states" / "abc.pkl").write_bytes(b"\x80state")
    (copy / ".web" / "styles").mkdir()
    (copy / ".web" / "styles" / "style.css").write_bytes(b"b{}\n")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error is None, error
    error, _ = replay._prove(copy, manifest, allow_artifacts=False, allow_tests=False)
    assert error and ".states/abc.pkl" in error, error
    (copy / ".claude").mkdir()
    (copy / ".claude" / "settings.local.json").write_bytes(b"{}\n")
    (copy / ".web" / "tracked.css").write_bytes(b"changed{}\n")
    (copy / "pkg" / "notes.txt").write_bytes(b"x\n")
    error, _ = replay._prove(copy, manifest, allow_artifacts=True, allow_tests=False)
    assert error, error
    for name in (".claude/settings.local.json", ".web/tracked.css", "pkg/notes.txt"):
        assert name in error, (name, error)
    assert ".states/abc.pkl" not in error, error


def test_the_attempt_leaves_out_a_tracked_harness_file(tmp_path):
    """Adversarial where: a repository that tracks its own
    `.claude/settings.json` carries the harness's settings rewrite into the
    attempt diff the checks are shown and the grade commits; or the unstage
    drops the builder's source change, an untracked new module, or a file
    whose name merely contains `.claude`."""
    import subprocess
    copy = _git_copy(tmp_path)
    (copy / ".claude").mkdir()
    (copy / ".claude" / "settings.json").write_bytes(b'{"project": 1}\n')
    (copy / "pkg" / "x.claude.py").write_bytes(b"a = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=copy, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "claude"],
        cwd=copy, check=True, capture_output=True,
    )
    (copy / ".claude" / "settings.json").write_bytes(b'{"harness": 1}\n')
    (copy / ".claude" / "agents").mkdir()
    (copy / ".claude" / "agents" / "builder.md").write_bytes(b"x\n")
    (copy / "pkg" / "mod.py").write_bytes(b"def f():\n    return 2\n")
    (copy / "pkg" / "new.py").write_bytes(b"X = 1\n")
    (copy / "pkg" / "x.claude.py").write_bytes(b"a = 2\n")
    assert replay._stage_attempt(copy) is None
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=copy, capture_output=True, text=True, check=True,
    ).stdout.split()
    assert sorted(staged) == ["pkg/mod.py", "pkg/new.py", "pkg/x.claude.py"], staged


def test_an_install_command_that_fails_once_is_run_again(tmp_path):
    """Adversarial where: an install command that fails once under load
    (a build backend whose git call for the version fails) drops the run,
    though a second try succeeds; or a command that fails every time is
    retried without end or passes, or its error is cut before the cause."""
    tree = tmp_path / "copy"
    tree.mkdir()
    flaky = (
        "import os, sys\n"
        "if not os.path.exists('tried'):\n"
        "    open('tried', 'w').close(); sys.exit(1)\n"
        "open('done', 'w').close()\n"
    )
    replay._setup_python(tree, [["python", "-c", flaky]])
    assert (tree / "done").is_file()
    tree2 = tmp_path / "copy2"
    tree2.mkdir()
    always = (
        "import sys\n"
        "open('count', 'a').write('x')\n"
        "sys.stderr.write('ROOT CAUSE ' + 'y' * 2000 + ' END')\n"
        "sys.exit(4)\n"
    )
    with pytest.raises(RuntimeError) as caught:
        replay._setup_python(tree2, [["python", "-c", always]])
    assert (tree2 / "count").read_text() == "xx"
    assert "exit code 4" in str(caught.value) and "ROOT CAUSE" in str(caught.value)
