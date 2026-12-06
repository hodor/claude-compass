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
