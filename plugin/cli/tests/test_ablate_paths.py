"""Repository path handling, scratch directory cleanup, and command errors."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ablatelib  # noqa: E402
from commands import ablate  # noqa: E402
from tests.test_ablatelib import (  # noqa: E402
    BASE_CALC, DEPENDENT_TESTS, FIXED_CALC, PYTEST_CMD, build_repo, count_worktrees, git,
)


def build_dependent_repo(tmp_path):
    return build_repo(
        tmp_path, {"calc.py": BASE_CALC},
        {"calc.py": FIXED_CALC, "tests/test_calc.py": DEPENDENT_TESTS})[0]


@pytest.mark.parametrize("location", ["parent", "sibling", "repo"])
def test_ablate_gives_relative_and_absolute_repositories_the_same_result(
        tmp_path, monkeypatch, location):
    repo = build_dependent_repo(tmp_path / "project space")
    caller = {"parent": tmp_path, "sibling": tmp_path / "caller", "repo": repo}[location]
    caller.mkdir(exist_ok=True)
    monkeypatch.chdir(caller)

    absolute = ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)
    relative = ablatelib.ablate(os.path.relpath(repo, caller), "TASK-402", PYTEST_CMD)

    assert relative == absolute
    assert relative["verdict"] == "PASS"
    assert relative["flipped"] == ["TestCalc.test_class_add", "test_add"]
    assert list(tmp_path.rglob(".claude")) == []
    assert count_worktrees(repo) == 1
    assert git(repo, "status", "--porcelain") == ""
    assert (repo / "calc.py").read_text(encoding="utf-8") == FIXED_CALC


@pytest.mark.parametrize("failed_run", [1, 2])
def test_ablate_removes_created_directories_when_the_test_process_cannot_start(
        tmp_path, monkeypatch, failed_run):
    repo = build_dependent_repo(tmp_path)
    run_process = subprocess.run
    test_runs = []

    def run_with_failed_test_process(*args, **kwargs):
        if kwargs.get("shell"):
            test_runs.append(kwargs["cwd"])
            if len(test_runs) == failed_run:
                raise NotADirectoryError("The directory name is invalid")
        return run_process(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_with_failed_test_process)

    with pytest.raises(NotADirectoryError, match="The directory name is invalid"):
        ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)

    assert len(test_runs) == failed_run
    assert list(tmp_path.rglob(".claude")) == []
    assert count_worktrees(repo) == 1
    assert git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("failure", ["git error", "os error"])
def test_ablate_removes_partial_worktrees_when_creation_fails(tmp_path, monkeypatch, failure):
    repo = build_dependent_repo(tmp_path)
    run_git = ablatelib._git

    def run_with_failed_worktree_add(repo, *args, **kwargs):
        done = run_git(repo, *args, **kwargs)
        if args[:2] == ("worktree", "add"):
            assert done.returncode == 0
            if failure == "os error":
                raise OSError("cannot finish creating worktree")
            return subprocess.CompletedProcess(done.args, 1, b"", b"cannot finish creating worktree")
        return done

    monkeypatch.setattr(ablatelib, "_git", run_with_failed_worktree_add)

    if failure == "os error":
        with pytest.raises(OSError, match="cannot finish creating worktree"):
            ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)
    else:
        result = ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)
        assert (result["verdict"], result["reason"]) == (
            "SKIP", "cannot finish creating worktree")

    assert list(tmp_path.rglob(".claude")) == []
    assert count_worktrees(repo) == 1
    assert git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("existing", [".claude", ".claude/worktrees"])
def test_ablate_preserves_existing_parent_directories_when_a_run_fails(
        tmp_path, monkeypatch, existing):
    repo = build_dependent_repo(tmp_path)
    parent = repo / existing
    parent.mkdir(parents=True)
    run_process = subprocess.run

    def run_with_failed_test_process(*args, **kwargs):
        if kwargs.get("shell"):
            raise NotADirectoryError("The directory name is invalid")
        return run_process(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_with_failed_test_process)

    with pytest.raises(NotADirectoryError, match="The directory name is invalid"):
        ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)

    assert parent.is_dir()
    assert list(parent.iterdir()) == []
    assert count_worktrees(repo) == 1


def test_ablate_preserves_files_added_to_parent_directories_during_a_run(tmp_path, monkeypatch):
    repo = build_dependent_repo(tmp_path)
    run_process = subprocess.run

    def run_with_added_sibling(*args, **kwargs):
        if kwargs.get("shell"):
            sibling = Path(kwargs["cwd"]).parent / "other-worktree"
            sibling.mkdir()
            (sibling / "keep.txt").write_text("keep", encoding="utf-8")
            raise NotADirectoryError("The directory name is invalid")
        return run_process(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_with_added_sibling)

    with pytest.raises(NotADirectoryError, match="The directory name is invalid"):
        ablatelib.ablate(repo, "TASK-402", PYTEST_CMD)

    root = repo / ".claude" / "worktrees"
    assert list(root.iterdir()) == [root / "other-worktree"]
    assert (root / "other-worktree" / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert count_worktrees(repo) == 1


def test_command_gives_relative_and_absolute_repo_options_the_same_report(
        tmp_path, monkeypatch, capsys):
    repo = build_dependent_repo(tmp_path / "project space")
    monkeypatch.chdir(tmp_path)
    args = ["TASK-402", "--cmd", PYTEST_CMD, "--repo"]

    absolute_code = ablate.run(args + [str(repo)])
    absolute_output = capsys.readouterr()
    relative_code = ablate.run(args + [os.path.relpath(repo)])
    relative_output = capsys.readouterr()

    assert relative_code == absolute_code == 0
    assert relative_output == absolute_output
    assert relative_output.out.splitlines()[-1] == "ABLATE: PASS"
    assert list(tmp_path.rglob(".claude")) == []


@pytest.mark.parametrize("stage", ["validation", "test process"])
def test_command_reports_operating_system_errors_without_a_traceback(
        tmp_path, monkeypatch, capsys, stage):
    repo = build_dependent_repo(tmp_path)
    run_process = subprocess.run
    failures = []

    def run_with_directory_error(*args, **kwargs):
        if stage == "validation" or kwargs.get("shell"):
            failures.append(kwargs["cwd"])
            raise NotADirectoryError("[WinError 267] The directory name is invalid")
        return run_process(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_with_directory_error)

    code = ablate.run(["TASK-402", "--cmd", PYTEST_CMD, "--repo", str(repo)])
    output = capsys.readouterr()

    assert len(failures) == 1
    assert code == 1
    assert output.out == ""
    assert output.err == "compass ablate: [WinError 267] The directory name is invalid\n"
    assert list(tmp_path.rglob(".claude")) == []
