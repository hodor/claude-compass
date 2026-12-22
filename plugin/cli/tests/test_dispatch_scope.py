"""Tests for the scope check that keeps a dispatched run inside its task.

Adversarial themes: a child that writes a path the task never declared and
still exits 0, a write outside the list that is hidden by a passing model, a
`.compass/` file deleted under a task that named it, a task whose `files:` is
empty writing anything at all, a rename read as one path and judged wrong, a
path with spaces split into two paths, a non-git worktree read as a pass, a
git failure read as a clean tree, a plan that names no task line read as an
empty declaration, a scope failure handed to another model as though it were
a model failure, and the route row not carrying the result.

The interface pinned here: `task_files(text, task)` reads a task line's
`files:` list; `scope_check(worktree, task, plan, files)` returns `scope` in
`ok`, `failed` or `unknown` plus the paths and the message; `run(...)` returns
`scope`, `scope_paths` and `scope_message`, writes `scope` on the final route
row when the run changed anything or did not pass, and the command exits 1 on
a scope that is not `ok`.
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
import maincli  # noqa: E402
import tmplib  # noqa: E402

# The real git, resolved before a test replaces PATH with its fixture bin.
GIT = shutil.which("git") or "git"

# A child that changes its worktree from environment values, so one fixture
# serves every scenario. Every name carries the COMPASS_ prefix, which the
# dispatch environment allowlist keeps.
STUB_BODY = '''import json
import os
import shutil
import subprocess
import sys


def values(name):
    raw = os.environ.get("COMPASS_SCOPE_" + name)
    return json.loads(raw) if raw else []


for relative in values("WRITES"):
    target = os.path.join(os.getcwd(), relative)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("child work\\n")

for old, new in values("RENAMES"):
    os.replace(os.path.join(os.getcwd(), old), os.path.join(os.getcwd(), new))

for relative in values("DELETES"):
    target = os.path.join(os.getcwd(), relative)
    if os.path.isdir(target):
        shutil.rmtree(target)
    else:
        os.remove(target)

if os.environ.get("COMPASS_SCOPE_STAGE"):
    git = os.environ.get("COMPASS_SCOPE_GIT") or "git"
    subprocess.run([git, "add", "-A"], cwd=os.getcwd(), check=False)

marker = os.environ.get("COMPASS_SCOPE_MARKER")
if marker:
    with open(marker, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "cwd": os.getcwd(),
            "argv": sys.argv[1:],
        }) + "\\n")

sys.stdout.write("scope child done\\n")
'''


@pytest.fixture
def work_root():
    """A fresh folder under the system temp area, removed after the test."""
    root = (Path(tempfile.gettempdir())
            / f"dispatch-scope-{uuid.uuid4().hex}")
    root.mkdir()
    try:
        yield root
    finally:
        tmplib.remove_tree(root)


def git(repo, *args):
    """One git command in `repo`, captured as text."""
    return subprocess.run(
        [GIT, "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def init_repo(root):
    """A git repository with one commit holding every file already written."""
    root.mkdir(parents=True, exist_ok=True)
    started = git(root, "init", "-q")
    assert started.returncode == 0, started.stderr
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Fixture")
    git(root, "add", "-A")
    committed = git(root, "commit", "-q", "-m", "initial")
    assert committed.returncode == 0, committed.stderr


def make_bin(root):
    """A bin directory with the DeepSeek fixture CLI and the real git."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    body = bin_dir / "stub_deepseek_body.py"
    body.write_text(STUB_BODY, encoding="utf-8")
    if os.name == "nt":
        launcher = bin_dir / "dsh.bat"
        launcher.write_text(
            '@echo off\r\n"' + sys.executable + '" "' + str(body)
            + '" %*\r\n', encoding="utf-8")
        git_launcher = bin_dir / "git.bat"
        git_launcher.write_text('@echo off\r\n"' + GIT + '" %*\r\n',
                                encoding="utf-8")
    else:
        launcher = bin_dir / "dsh"
        launcher.write_text(
            '#!/bin/sh\nexec "' + sys.executable + '" "' + str(body)
            + '" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
        git_launcher = bin_dir / "git"
        git_launcher.write_text('#!/bin/sh\nexec "' + GIT + '" "$@"\n',
                                encoding="utf-8")
        git_launcher.chmod(0o755)
    return bin_dir


def plan_text(task_lines):
    """A fixture plan with the given task lines under one wave."""
    return (
        "---\n"
        'title: "Fixture plan"\n'
        "type: plan\n"
        "status: active\n"
        'summary: "fixture"\n'
        "tags: [x]\n"
        "---\n"
        "\n"
        "# Fixture plan\n"
        "\n"
        "## Wave 1\n"
        "\n"
        + "\n".join(task_lines)
        + "\n"
    )


def make_project(work_root, monkeypatch, task_lines, committed=()):
    """A git project with a plan, an agent definition, fixture CLIs on PATH
    and the files a task may change already committed."""
    root = work_root / "project"
    root.mkdir()
    for relative, content in committed:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    vault = root / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "plans").mkdir()
    plan = vault / "plans" / "PLAN-001-fixture.md"
    plan.write_text(plan_text(task_lines), encoding="utf-8")
    agents = root / ".claude" / "agents"
    agents.mkdir(parents=True)
    (agents / "builder.md").write_text(
        "---\nname: builder\ntools: Read, Write, Edit\n---\n\nBody.\n",
        encoding="utf-8")
    init_repo(root)
    bin_dir = make_bin(work_root)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setenv("DSH_HOME", str(root / "no-harness-home"))
    monkeypatch.setenv("COMPASS_SCOPE_GIT", GIT)
    monkeypatch.setenv("COMPASS_SCOPE_MARKER", str(work_root / "marker.jsonl"))
    for name in [key for key in os.environ
                 if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))]:
        monkeypatch.delenv(name, raising=False)
    return root, vault, plan


def invoke(argv):
    """Run the CLI command and capture its exit code, stdout and stderr."""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["dispatch"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def dispatch_args(plan, task="TASK-2"):
    return ["builder", "--task", task, "--plan", str(plan)]


def header_fields(out):
    """The first line's `key=value` tokens, read up to the reason field."""
    line = out.splitlines()[0]
    fields = {}
    for token in line[len("dispatch: "):].split(" "):
        name, separator, value = token.partition("=")
        if separator and name in ("id", "agent", "task", "family", "model",
                                  "attempts", "scope"):
            fields[name] = value
    return fields, line


def route_rows(vault):
    return dispatchlib.read_route_rows(vault)


def marker_rows(work_root):
    path = work_root / "marker.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def set_scope(monkeypatch, name, value):
    monkeypatch.setenv("COMPASS_SCOPE_" + name, json.dumps(value)
                       if not isinstance(value, str) else value)


# ---------------------------------------------------------------------------
# task_files: the declaration the check rules on
# ---------------------------------------------------------------------------


def test_task_files_reads_the_inline_list_and_an_empty_one():
    """Adversarial where: a task's files list is read from the wrong line, a
    path with a space is split, or an empty declaration becomes just the
    indented continuation of a previous line."""
    text = plan_text([
        "- [ ] TASK-1: first - complexity: M, files: [a.py, dir/b c.py]",
        "  continued prose",
        "- [ ] TASK-2: second - complexity: S, files: []",
        "- [ ] TASK-3: third - complexity: L",
    ])
    assert dispatchlib.task_files(text, "TASK-1") == ["a.py", "dir/b c.py"]
    assert dispatchlib.task_files(text, "TASK-2") == []
    assert dispatchlib.task_files(text, "TASK-3") == []
    assert dispatchlib.task_files(text, "TASK-4") is None
    assert dispatchlib.task_files(None, "TASK-1") is None


def test_a_fenced_example_is_not_a_task_line():
    """Adversarial where: a task line quoted in a fence supplies a files list
    for a task the plan does not really carry."""
    text = plan_text([
        "- [ ] TASK-1: first - complexity: M, files: [real.py]",
        "",
        "```markdown",
        "- [ ] TASK-9: example - files: [invented.py]",
        "```",
    ])
    assert dispatchlib.task_files(text, "TASK-9") is None


# ---------------------------------------------------------------------------
# Pass: every changed path is declared
# ---------------------------------------------------------------------------


def test_permitted_paths_only_pass_and_record_scope_ok(
        work_root, monkeypatch):
    """Adversarial where: a child that changed only its declared files is
    failed, or its row does not record that the scope passed."""
    root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py, notes/a b.txt]"])
    set_scope(monkeypatch, "WRITES", ["b.py", "notes/a b.txt"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    fields, _line = header_fields(out)
    assert fields["scope"] == "ok"
    assert "scope failed" not in err
    rows = route_rows(vault)
    assert len(rows) == 1
    assert rows[0]["scope"] == "ok"
    assert rows[0]["outcome"] == "ok"
    assert rows[0]["failure"] is None
    worktree = (root / ".claude" / "worktrees"
                / f"dispatch-{rows[0]['dispatch_id']}")
    assert (worktree / "b.py").is_file()
    assert (worktree / "notes" / "a b.txt").is_file()
    assert not (root / "b.py").exists()


def test_a_deleted_declared_file_passes(work_root, monkeypatch):
    """Adversarial where: a deletion is failed even though the task declared
    the file it removed, which a builder may legitimately do."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"],
        committed=[("b.py", "old\n")])
    set_scope(monkeypatch, "DELETES", ["b.py"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    assert route_rows(vault)[0]["scope"] == "ok"


def test_paths_with_spaces_and_a_rename_compare_correctly(
        work_root, monkeypatch):
    """Adversarial where: a rename's old and new paths are read as one path,
    or a path with a space is split, so a declared rename fails."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: "
         "[dir/old name.txt, dir/new name.txt, notes/with space.txt]"],
        committed=[("dir/old name.txt", "old\n")])
    set_scope(monkeypatch, "WRITES", ["notes/with space.txt"])
    set_scope(monkeypatch, "RENAMES", [["dir/old name.txt",
                                       "dir/new name.txt"]])
    monkeypatch.setenv("COMPASS_SCOPE_STAGE", "1")
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    rows = route_rows(vault)
    assert rows[0]["scope"] == "ok"


def test_a_rename_from_an_undeclared_path_fails_and_names_the_old_path(
        work_root, monkeypatch):
    """Adversarial where: only the new name of a rename is compared, so the
    deleted original slips past the check."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [dir/new name.txt]"],
        committed=[("dir/old name.txt", "old\n")])
    set_scope(monkeypatch, "RENAMES", [["dir/old name.txt",
                                       "dir/new name.txt"]])
    monkeypatch.setenv("COMPASS_SCOPE_STAGE", "1")
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert "dir/old name.txt" in out
    assert "dir/old name.txt" in err
    assert route_rows(vault)[0]["scope"] == "failed"


# ---------------------------------------------------------------------------
# Fail: a path outside the declaration, or a vault deletion
# ---------------------------------------------------------------------------


def test_one_extra_path_fails_and_names_the_path(work_root, monkeypatch):
    """Adversarial where: a child writes outside its task's files, exits 0,
    and the run is passed as a success."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    set_scope(monkeypatch, "WRITES", ["b.py", "extra.py"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    fields, line = header_fields(out)
    assert fields["scope"] == "failed"
    assert "extra.py" in line
    assert "extra.py" in err
    assert "TASK-2" in err
    rows = route_rows(vault)
    assert len(rows) == 1
    assert rows[0]["scope"] == "failed"
    assert rows[0]["outcome"] == "ok"


def test_a_vault_file_deletion_fails_even_when_the_task_declared_it(
        work_root, monkeypatch):
    """Adversarial where: a task declares a `.compass/` file, so the check
    treats its deletion as permitted though no task may delete one."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: "
         "[.compass/specs/foo.md, b.py]"],
        committed=[(".compass/specs/foo.md", "keep\n")])
    set_scope(monkeypatch, "DELETES", [".compass/specs/foo.md"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert ".compass/specs/foo.md" in out
    assert ".compass/specs/foo.md" in err
    assert "no task may delete" in err
    rows = route_rows(vault)
    assert rows[0]["scope"] == "failed"


def test_an_empty_files_list_fails_on_any_change(work_root, monkeypatch):
    """Adversarial where: a task that declares no files may still write, so
    the run passes with work nobody declared."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: []"])
    set_scope(monkeypatch, "WRITES", ["anything.txt"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert "anything.txt" in out
    assert route_rows(vault)[0]["scope"] == "failed"


def test_an_empty_files_list_passes_a_run_that_changes_nothing(
        work_root, monkeypatch):
    """Adversarial where: an empty declaration fails a child that stayed
    inside it by changing nothing."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: []"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    assert route_rows(vault)[0].get("scope") is None


def test_a_scope_failure_is_not_handed_to_the_next_family(
        work_root, monkeypatch):
    """Adversarial where: a run that exited 0 outside its files is treated as
    a model failure and the task climbs to a dearer family."""
    _root, _vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-3: a large thing - complexity: L, files: [b.py]"],
        )
    bin_dir = work_root / "bin"
    body = bin_dir / "stub_claude_body.py"
    body.write_text(STUB_BODY, encoding="utf-8")
    if os.name == "nt":
        launcher = bin_dir / "claude.bat"
        launcher.write_text(
            '@echo off\r\n"' + sys.executable + '" "' + str(body)
            + '" %*\r\n', encoding="utf-8")
    else:
        launcher = bin_dir / "claude"
        launcher.write_text(
            '#!/bin/sh\nexec "' + sys.executable + '" "' + str(body)
            + '" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    set_scope(monkeypatch, "WRITES", ["outside.py"])
    code, out, err = invoke(dispatch_args(plan, task="TASK-3"))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert len(marker_rows(work_root)) == 1
    rows = route_rows(_vault)
    assert [row["family"] for row in rows] == ["deepseek"]


# ---------------------------------------------------------------------------
# Unknown: the run could not be measured
# ---------------------------------------------------------------------------


def test_a_non_git_worktree_reports_scope_unknown(work_root, monkeypatch):
    """Adversarial where: a directory outside git is read as a clean tree,
    so a run nobody measured passes."""
    _root, _vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    plain = work_root / "plain"
    plain.mkdir()
    (plain / "b.py").write_text("not in git\n", encoding="utf-8")

    def outside_git(*args, **kwargs):
        return subprocess.CompletedProcess(
            ["git"], 128, "", "fatal: not a git repository")

    monkeypatch.setattr(dispatchlib, "_git", outside_git)
    result = dispatchlib.scope_check(plain, "TASK-2", plan=str(plan))
    assert result["scope"] == dispatchlib.SCOPE_UNKNOWN
    assert "git cannot report" in result["message"]


def test_a_git_failure_reports_scope_unknown(work_root, monkeypatch):
    """Adversarial where: git returning nothing is taken for an empty status,
    which would pass every run."""
    _root, _vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    worktree = work_root / "worktree"
    worktree.mkdir()
    monkeypatch.setattr(dispatchlib, "_git", lambda *args, **kwargs: None)
    result = dispatchlib.scope_check(worktree, "TASK-2", plan=str(plan))
    assert result["scope"] == dispatchlib.SCOPE_UNKNOWN
    assert result["paths"] == []


def test_a_missing_plan_or_absent_task_line_reports_scope_unknown(
        work_root, monkeypatch):
    """Adversarial where: a run with no readable declaration is measured
    against an empty list instead of being reported as unmeasured."""
    _root, _vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    worktree = work_root / "worktree"
    worktree.mkdir()
    missing = dispatchlib.scope_check(worktree, "TASK-2")
    assert missing["scope"] == dispatchlib.SCOPE_UNKNOWN
    assert "cannot be measured" in missing["message"]
    unreadable = dispatchlib.scope_check(
        worktree, "TASK-2", plan=str(work_root / "no-such-plan.md"))
    assert unreadable["scope"] == dispatchlib.SCOPE_UNKNOWN
    absent = dispatchlib.scope_check(worktree, "TASK-99", plan=str(plan))
    assert absent["scope"] == dispatchlib.SCOPE_UNKNOWN
    assert "no task line" in absent["message"]


# ---------------------------------------------------------------------------
# A brief's --files declaration: work with no task line
# ---------------------------------------------------------------------------


def brief_args(*extra, task="research-probe"):
    """The command for a brief run over an explicit files list."""
    return ["researcher", "--task", task,
            "--brief", "List the files that mention route-log.",
            "--complexity", "S"] + list(extra)


def test_a_brief_run_is_measured_against_its_files_list(
        work_root, monkeypatch):
    """Adversarial where: a brief run is measured against a plan it never
    named, so a declared write fails or an undeclared one passes."""
    root, vault, _plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    set_scope(monkeypatch, "WRITES", ["notes/out.md"])
    code, out, err = invoke(brief_args("--files", "notes/out.md"))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    rows = route_rows(vault)
    assert len(rows) == 1
    assert rows[0]["task"] == "research-probe"
    assert rows[0]["scope"] == "ok"
    worktree = (root / ".claude" / "worktrees"
                / f"dispatch-{rows[0]['dispatch_id']}")
    assert (worktree / "notes" / "out.md").is_file()


def test_a_brief_run_writing_an_undeclared_path_fails(
        work_root, monkeypatch):
    """Adversarial where: a brief's files list is advisory, so a child that
    writes a path nobody declared still passes."""
    _root, vault, _plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    set_scope(monkeypatch, "WRITES", ["notes/out.md", "extra.py"])
    code, out, err = invoke(
        brief_args("--files", "notes/out.md,notes/second.md"))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert "extra.py" in out
    assert "extra.py" in err
    assert route_rows(vault)[0]["scope"] == "failed"


def test_an_empty_files_list_permits_no_change(work_root, monkeypatch):
    """Adversarial where: `--files` with no path is read as an absent
    declaration and the run is failed unmeasured, or read as an unlimited
    one."""
    _root, vault, _plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    code, out, err = invoke(brief_args("--files="))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    rows = route_rows(vault)
    assert rows[0].get("scope") is None


def test_an_empty_files_flag_fails_on_any_change(work_root, monkeypatch):
    """Adversarial where: an empty `--files` declaration passes a child that
    wrote a file anyway, because nothing listed the path it used."""
    _root, vault, _plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    set_scope(monkeypatch, "WRITES", ["anything.txt"])
    code, out, err = invoke(brief_args("--files="))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert "anything.txt" in out
    assert route_rows(vault)[0]["scope"] == "failed"


def test_a_brief_with_a_plan_reads_the_plans_declaration(
        work_root, monkeypatch):
    """Adversarial where: a brief overrides the plan's files list as well as
    its prompt, so a permitted write fails or a plan task's size is lost."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"])
    set_scope(monkeypatch, "WRITES", ["b.py"])
    code, out, err = invoke([
        "researcher", "--task", "TASK-2",
        "--brief", "List the files that mention route-log.",
        "--plan", str(plan)])
    assert code == 0, err
    fields, _line = header_fields(out)
    assert fields["scope"] == "ok"
    assert fields["task"] == "TASK-2"
    rows = route_rows(vault)
    assert rows[0]["task"] == "TASK-2"
    assert rows[0]["scope"] == "ok"
