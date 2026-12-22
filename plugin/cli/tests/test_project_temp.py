"""Temporary files of a project live in one folder of its own, beside its
outermost git work tree: `../.compass-test-runs/<name>/`."""

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import runtmp
import tmplib
from commands import guard

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI = REPO_ROOT / "plugin" / "cli" / "compass"
TEST_RUNS = ".compass-test-runs"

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
    assert temp.is_relative_to(tmplib.project_temp(REPO_ROOT).resolve())
    assert not temp.parent.exists()
    assert os.listdir(system_temp) == []
    assert seen["git"] != 0


def test_the_project_temp_folder_is_outside_every_git_work_tree():
    """Adversarial where: a tool that refuses to work inside a repository, or
    that reads the memory files above its folder, meets the project's own."""
    base = tmplib.project_temp(REPO_ROOT)

    assert base.parent.name == TEST_RUNS
    assert not any((folder / ".git").exists() for folder in [base, *base.parents])
    assert not base.is_relative_to(REPO_ROOT)


@pytest.mark.parametrize("inner", ["outer", "outer/.claude/worktrees/w", "outer/vendor/sub"])
def test_a_project_and_what_nests_in_it_share_one_temp_folder(tmp_path, inner):
    """Adversarial where: a worktree or nested repository gets its temp folder
    inside the work tree around it."""
    (tmp_path / "outer" / ".git").mkdir(parents=True)
    project = tmp_path / inner
    project.mkdir(parents=True, exist_ok=True)
    if project.name != "outer":
        (project / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")

    assert tmplib.project_temp(project) == (tmp_path / TEST_RUNS / "outer").resolve()


def test_a_home_folder_under_git_does_not_move_the_temp_folder_above_it(tmp_path, monkeypatch):
    """Adversarial where: a dotfiles repository at home puts every project's
    temp folder above the home folder."""
    home = tmp_path / "home"
    (home / ".git").mkdir(parents=True)
    (home / "project" / ".git").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)

    assert tmplib.project_temp(home / "project") == (home / TEST_RUNS / "project").resolve()


def test_the_guard_counts_the_temp_folder_beside_the_project_as_scratch(tmp_path):
    """Adversarial where: a subagent cannot clean up what its own run left."""
    project = tmp_path / "project"
    project.mkdir()

    assert guard._is_scratch(f"/work/{TEST_RUNS}/project/run-1/a.txt", project)
    assert not guard._is_scratch("/work/other/a.txt", project)
    assert not guard._is_scratch(f"{TEST_RUNS}-notes.md", project)


def git_project(tmp_path):
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    return project


def with_tmp(project, *command):
    return subprocess.run(
        [sys.executable, str(CLI), "with-tmp", *command], cwd=project,
        env=plain_environment(), capture_output=True, text=True, timeout=120)


def test_with_tmp_names_the_project_temp_folder(tmp_path):
    """Adversarial where: an agent that keeps a file for later steps has to
    work out the folder itself."""
    project = git_project(tmp_path)

    done = with_tmp(project, "--folder")

    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()) == tmplib.project_temp(project)
    assert Path(done.stdout.strip()).is_dir()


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
    base = tmplib.project_temp(project)
    assert written.is_relative_to(base)
    assert os.listdir(base) == []


@pytest.mark.parametrize("command", [(), ("--",), ("--", "no-such-program-xyz")])
def test_with_tmp_without_a_command_it_can_run_fails(tmp_path, command):
    """Adversarial where: a missing program or command reports success."""
    (tmp_path / ".git").mkdir()

    done = with_tmp(tmp_path, *command)

    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert not list(tmplib.project_temp(tmp_path).glob("run-*"))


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
            if match.group(1) != "$(mktemp"
        ]
        offenders += [f"{path.name}: {line.strip()}" for line in text.splitlines()
                      if "test-tmp" in line or re.search(r"mktemp(?!.*\$TEST_RUNS_DIR/)", line)]
    assert offenders == []


@pytest.mark.parametrize("name, words", [
    ("agents/tester.md", (".compass-test-runs", "compass with-tmp")),
    ("agents/builder.md", (".compass-test-runs", "compass with-tmp")),
    ("rules/compass-pipeline.md", ("compass with-tmp", "temp files")),
])
def test_the_shipped_guides_name_the_project_temp_folder(name, words):
    """Adversarial where: an installed agent is left to choose a folder."""
    text = (REPO_ROOT / "plugin" / "templates" / name).read_text(encoding="utf-8")

    assert [word for word in words if word not in text] == []


def test_the_default_base_is_the_project_temp_folder(monkeypatch):
    monkeypatch.delenv("COMPASS_TEST_TMP", raising=False)

    assert runtmp.base_folder() == tmplib.project_temp(REPO_ROOT)


def test_with_tmp_hands_help_flags_to_the_command(tmp_path):
    """Adversarial where: `-h` or `--help` of the wrapped command is answered
    by compass, so the command never runs and the exit code is 0."""
    project = git_project(tmp_path)

    done = with_tmp(project, "--", sys.executable, "-c", "import sys; print(sys.argv[1:])", "-h", "--help")
    own = with_tmp(project, "--help")

    assert done.stdout.strip() == "['-h', '--help']", done.stderr
    assert own.returncode == 0
    assert "compass with-tmp --" in own.stdout


@pytest.mark.skipif(os.name != "nt", reason="batch shims are a Windows thing")
def test_with_tmp_passes_arguments_through_a_batch_shim_unchanged(tmp_path):
    """Adversarial where: npm and npx are `.cmd` files, and cmd.exe reads `|`,
    `&` and `>` in their arguments as operators."""
    project = git_project(tmp_path)
    (project / "show.py").write_text("import sys, json; print(json.dumps(sys.argv[1:]))", encoding="utf-8")
    shim = project / "shim.cmd"
    shim.write_text(f'@"{sys.executable}" "{project / "show.py"}" %*\n', encoding="utf-8")
    arguments = ["foo|bar", "a&b", "x>made", "two words", "C:\\dir\\"]

    done = with_tmp(project, "--", str(shim), *arguments)

    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == arguments
    assert not (project / "made").exists()


def test_with_tmp_inside_a_vault_repository_uses_the_project_temp_folder(tmp_path):
    """Adversarial where: a vault that is its own repository gets a temp folder
    inside it, whose files the vault lookups read as documents."""
    project = git_project(tmp_path)
    (project / ".compass" / ".git").mkdir(parents=True)

    done = with_tmp(project / ".compass", "--", sys.executable, "-c",
                    "import tempfile; print(tempfile.gettempdir())")

    assert Path(done.stdout.strip()).resolve().is_relative_to(tmplib.project_temp(project)), done.stderr


ELSEWHERE = re.compile(r"(?i)<scratchpad>|\b(?:a|the) (?:session scratchpad|temp (?:folder|dir|directory)\b)")


def test_no_shipped_agent_or_skill_sends_temporary_files_elsewhere():
    """Adversarial where: a guide names the scratchpad or an unnamed temp
    folder as the place for an agent's files."""
    offenders = [
        f"{path.parent.name}/{path.name}: {match.group(0)}"
        for path in shipped_documents() if path.parent.name != "rules"
        for match in ELSEWHERE.finditer(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
