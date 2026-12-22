"""Temporary files of a project live in its `.tmp-tests/` folder."""

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import runtmp
import vaultlib
from commands import cache, guard

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI = REPO_ROOT / "plugin" / "cli" / "compass"
PROJECT_TEMP = ".tmp-tests"

PROBE = textwrap.dedent(
    """
    import json, os, subprocess, tempfile
    from pathlib import Path


    def test_probe():
        folder = Path(tempfile.mkdtemp())
        (folder / "a.txt").write_text("a", encoding="utf-8")
        git = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=folder,
                             capture_output=True, text=True)
        Path(os.environ["PROBE_RECORD"]).write_text(
            json.dumps({"temp": str(folder), "git": git.returncode}), encoding="utf-8")
    """
)


def plain_environment(**extra):
    """The environment of a run that starts outside any test run."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTEST_", "COMPASS_TEST_", "COMPASS_REAL_TEMP"))
        and name != "GIT_CEILING_DIRECTORIES"
    }
    env.update(PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


def test_a_pytest_run_writes_only_inside_the_project_temp_folder(tmp_path):
    """Adversarial where: the default base is outside the project, or a test's
    files land in the system temp folder or stay after the run."""
    system_temp = tmp_path / "system-temp"
    work = tmp_path / "work"
    system_temp.mkdir()
    work.mkdir()
    (work / "test_session.py").write_text(PROBE, encoding="utf-8")
    (work / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    record = work / "record.json"
    env = plain_environment(
        TEMP=str(system_temp), TMP=str(system_temp), TMPDIR=str(system_temp),
        PYTHONPATH=str(REPO_ROOT), PROBE_RECORD=str(record))

    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-q",
         "test_session.py"],
        cwd=work, env=env, capture_output=True, text=True, timeout=300)

    assert done.returncode == 0, done.stdout + done.stderr
    seen = json.loads(record.read_text(encoding="utf-8"))
    temp = Path(seen["temp"]).resolve()
    assert temp.is_relative_to((REPO_ROOT / PROJECT_TEMP).resolve())
    assert not temp.parent.exists()
    assert os.listdir(system_temp) == []
    assert seen["git"] != 0


def test_the_project_temp_folder_is_ignored_by_git():
    """Adversarial where: run folders show up as untracked project files."""
    done = subprocess.run(["git", "check-ignore", "-q", f"{PROJECT_TEMP}/run-1/a.txt"], cwd=REPO_ROOT)
    assert done.returncode == 0


def test_the_vault_walk_stops_at_the_project_temp_folder(tmp_path, monkeypatch):
    """Adversarial where: a test folder with no vault of its own finds the
    project's real vault above it, and writes there."""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    (tmp_path / "project" / ".compass").mkdir(parents=True)
    inside = tmp_path / "project" / PROJECT_TEMP / "run-1" / "case"
    inside.mkdir(parents=True)

    with pytest.raises(FileNotFoundError):
        vaultlib.find_vault_root(inside)

    (inside / ".compass").mkdir()
    assert vaultlib.find_vault_root(inside) == (inside / ".compass").resolve()


def test_a_path_in_the_project_temp_folder_is_in_no_git_work_tree(tmp_path):
    """Adversarial where: the check for a committable place reads a scratch
    path as part of the project's repository."""
    (tmp_path / "project" / ".git").mkdir(parents=True)

    assert not cache._inside_git_work_tree(tmp_path / "project" / PROJECT_TEMP / "a" / "f.json")
    assert cache._inside_git_work_tree(tmp_path / "project" / "a" / "f.json")


@pytest.mark.parametrize("place", ["plain", ".claude/worktrees/w/.tmp-tests/run-1/plain"])
def test_the_guard_judges_a_file_by_its_place_in_the_project(tmp_path, place):
    """Adversarial where: a project that itself sits under a worktree or temp
    folder has every file of its own judged scratch."""
    project = tmp_path / place
    project.mkdir(parents=True)

    assert not guard._is_scratch("notes.md", project)
    assert not guard._is_scratch("src/.compass-like/notes.md", project)
    assert guard._is_scratch(f"{PROJECT_TEMP}/run-1/notes.md", project)
    assert guard._is_scratch(".compass/tmp/notes.md", project)
    assert guard._is_scratch(".claude/worktrees/w/notes.md", project)


def test_the_guard_keeps_a_whole_worktree_scratch(tmp_path):
    """Adversarial where: an agent can no longer clean up its own worktree."""
    project = tmp_path / ".claude" / "worktrees" / "agent-1"
    project.mkdir(parents=True)

    assert guard._is_scratch("notes.md", project)


def with_tmp(project, *command):
    return subprocess.run(
        [sys.executable, str(CLI), "with-tmp", *command], cwd=project,
        env=plain_environment(), capture_output=True, text=True, timeout=120)


def test_with_tmp_runs_a_command_in_a_temp_folder_it_removes(tmp_path):
    """Adversarial where: the command's temp files go elsewhere, stay behind,
    or its exit code is lost."""
    project = tmp_path / "project"
    below = project / "src"
    below.mkdir(parents=True)
    (project / ".git").mkdir()
    code = ("import tempfile, sys\n"
            "handle, name = tempfile.mkstemp()\n"
            "print(name)\n"
            "sys.exit(7)\n")

    done = with_tmp(below, "--", sys.executable, "-c", code)

    assert done.returncode == 7, done.stderr
    written = Path(done.stdout.strip()).resolve()
    base = (project / PROJECT_TEMP).resolve()
    assert written.is_relative_to(base)
    assert os.listdir(base) == [".gitignore"]
    assert (base / ".gitignore").read_text(encoding="utf-8") == "*\n"


@pytest.mark.parametrize("command", [(), ("--",), ("--", "no-such-program-xyz")])
def test_with_tmp_without_a_command_it_can_run_fails(tmp_path, command):
    """Adversarial where: a missing program or command reports success."""
    (tmp_path / ".git").mkdir()

    done = with_tmp(tmp_path, *command)

    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert not list((tmp_path / PROJECT_TEMP).glob("run-*"))


SETS_TEMP = re.compile(r"(?:\$env:)?\b(?:TEMP|TMP|TMPDIR)\s*=\s*[\"']?([^\s\"';&|]*)")


def shipped_documents():
    for folder in ("templates", "skills", "hooks"):
        for path in (REPO_ROOT / "plugin" / folder).rglob("*"):
            if path.suffix in (".md", ".json"):
                yield path


def test_no_shipped_document_points_temp_outside_the_project():
    """Adversarial where: an agent guide names a temp folder of its own."""
    offenders = []
    for path in shipped_documents():
        text = path.read_text(encoding="utf-8")
        offenders += [
            f"{path.name}: {match.group(0)}"
            for match in SETS_TEMP.finditer(text)
            if not match.group(1).startswith((PROJECT_TEMP, "$(mktemp -d .tmp-tests/"))
            and match.group(1) != "$(mktemp"
        ]
        offenders += [f"{path.name}: {line.strip()}" for line in text.splitlines()
                      if "test-tmp" in line or re.search(r"mktemp(?!.*\.tmp-tests/)", line)]
    assert offenders == []


@pytest.mark.parametrize("name", ["agents/tester.md", "agents/builder.md", "rules/compass-pipeline.md"])
def test_the_shipped_guides_name_the_project_temp_folder(name):
    """Adversarial where: an installed agent is left to choose a folder."""
    text = (REPO_ROOT / "plugin" / "templates" / name).read_text(encoding="utf-8")

    assert PROJECT_TEMP in text
    assert "compass with-tmp" in text


def test_the_default_base_is_the_project_temp_folder(monkeypatch):
    monkeypatch.delenv("COMPASS_TEST_TMP", raising=False)

    assert runtmp.base_folder() == REPO_ROOT / PROJECT_TEMP
