"""Tests for the worktree and environment isolation of a dispatch run.

Adversarial themes: a child started in the orchestrator's checkout instead of
its own worktree, a worktree forked from somewhere other than the recorded
HEAD, two runs of one task sharing a worktree, a child's file landing in the
checkout, a non git project running in place, a failed worktree creation
falling back to the checkout, a stale setting that switches isolation off, a
child inheriting the whole process environment, another family's credential
reaching a child, an unrelated secret slipping through, a `COMPASS_` value
matching a secret word slipping through, and the interpreter variables a CLI
needs being dropped.

The interface pinned here: `run(...)` always takes a worktree and returns
`worktree`, `worktree_head` and `isolated`; `prepare_worktree` raises
DispatcherError naming why a project outside git cannot run; `git_toplevel`
and `git_head` read the repository; `build_environment` is the allowlist.
There is no worktree setting and no route to running in the checkout.
"""

import inspect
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


@pytest.fixture
def work_root():
    """A fresh folder under the system temp area, removed after the test."""
    root = (Path(tempfile.gettempdir())
            / f"dispatch-isolation-{uuid.uuid4().hex}")
    root.mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)

PLAN = """---
title: "Fixture plan"
type: plan
status: active
summary: "fixture"
tags: [x]
---

# Fixture plan

## Wave 1

- [ ] TASK-2: a medium thing - complexity: M, depends_on: none, files: [b.py, child-work.txt]
"""

STUB_BODY = '''import json
import os
import sys

FAMILY = os.path.basename(__file__).split("_")[1]
target = os.environ.get("COMPASS_DISPATCH_ENVFILE")
if target:
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "family": FAMILY,
            "argv": sys.argv[1:],
            "cwd": os.getcwd(),
            "stdin": sys.stdin.read(),
            "env": dict(os.environ),
        }) + "\\n")
write = os.environ.get("COMPASS_DISPATCH_WRITE")
if write:
    with open(write, "w", encoding="utf-8") as handle:
        handle.write("child work\\n")
sys.stdout.write("done\\n")
'''


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def git(repo, *args):
    """One git command in `repo`, captured as text."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def init_repo(root):
    """A git repository with one commit, returning the commit's sha."""
    root.mkdir(parents=True, exist_ok=True)
    started = git(root, "init", "-q")
    assert started.returncode == 0, started.stderr
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Fixture")
    (root / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    git(root, "add", "tracked.txt")
    committed = git(root, "commit", "-q", "-m", "initial")
    assert committed.returncode == 0, committed.stderr
    return git(root, "rev-parse", "HEAD").stdout.strip()


def make_bin(root, *families):
    """A bin directory holding one fixture CLI per requested family.

    Each CLI records its family, argv, working directory, stdin and complete
    environment to the file named by `COMPASS_DISPATCH_ENVFILE`, and writes
    the file named by `COMPASS_DISPATCH_WRITE` into its working directory.
    Both names survive the environment allowlist because they carry the
    `COMPASS_` prefix."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for family in families:
        body = bin_dir / f"stub_{family}_body.py"
        body.write_text(STUB_BODY, encoding="utf-8")
        if os.name == "nt":
            launcher = bin_dir / f"{family}.bat"
            launcher.write_text(
                '@echo off\r\n"' + sys.executable + '" "' + str(body)
                + '" %*\r\n', encoding="utf-8")
        else:
            launcher = bin_dir / family
            launcher.write_text(
                '#!/bin/sh\nexec "' + sys.executable + '" "' + str(body)
                + '" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)
    return bin_dir


def make_project(work_root, monkeypatch, *, repo=False, clis=("dsh",),
                 routing=None, config=None):
    """A project with a plan, an agent definition, fixture CLIs on PATH and,
    when `repo` is true, a git repository with one commit.

    Returns `(root, vault, plan, envfile, head)`; `head` is None outside
    git."""
    root = work_root / "project"
    head = init_repo(root) if repo else None
    if not repo:
        root.mkdir()
    vault = root / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "plans").mkdir()
    plan = vault / "plans" / "PLAN-001-fixture.md"
    plan.write_text(PLAN, encoding="utf-8")
    agents = root / ".claude" / "agents"
    agents.mkdir(parents=True)
    (agents / "builder.md").write_text(
        "---\nname: builder\ntools: Read, Write, Edit\n---\n\nBody.\n",
        encoding="utf-8")
    if routing is not None:
        order, enabled = routing
        (vault / "meta" / "models.yaml").write_text(
            "routing:\n"
            f"  order: [{', '.join(order)}]\n"
            f"  enabled: [{', '.join(enabled)}]\n", encoding="utf-8")
    if config is not None:
        (vault / "meta" / "dispatch.json").write_text(
            json.dumps(config), encoding="utf-8")
    bin_dir = make_bin(root, *clis)
    envfile = work_root / "env.jsonl"

    monkeypatch.setenv(
        "PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setenv("DSH_HOME", str(root / "no-harness-home"))
    monkeypatch.setenv("COMPASS_DISPATCH_ENVFILE", str(envfile))
    for name in [key for key in os.environ
                 if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))]:
        monkeypatch.delenv(name, raising=False)
    return root, vault, plan, envfile, head


def invoke(argv):
    """Run the CLI command and capture its exit code, stdout and stderr."""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["dispatch"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def calls(envfile):
    """Every invocation the fixture CLIs recorded."""
    if not Path(envfile).is_file():
        return []
    return [json.loads(line) for line in
            Path(envfile).read_text(encoding="utf-8").splitlines()
            if line.strip()]


def route_rows(vault):
    return dispatchlib.read_route_rows(vault)


def dispatch_args(plan, task="TASK-2"):
    return ["builder", "--task", task, "--plan", str(plan)]


# ---------------------------------------------------------------------------
# Environment allowlist
# ---------------------------------------------------------------------------


def test_a_deepseek_run_sees_its_own_credential_and_no_other(
        work_root, monkeypatch):
    """Adversarial where: the child inherits the whole process environment,
    so every family's key and unrelated secrets reach the cheapest CLI."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-fixture-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-fixture-value")
    monkeypatch.setenv("KIMI_API_KEY", "kimi-fixture-value")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-fixture-value")
    monkeypatch.setenv("SOMETHING_SECRET", "unrelated-fixture-value")
    code, _out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    recorded = calls(envfile)
    assert len(recorded) == 1
    env = recorded[0]["env"]
    assert env["DEEPSEEK_API_KEY"] == "deepseek-fixture-value"
    assert "ANTHROPIC_API_KEY" not in env
    assert "KIMI_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
    assert "SOMETHING_SECRET" not in env
    assert "PATH" in env
    assert "COMPASS_DISPATCH_ENVFILE" in env


def test_a_claude_run_sees_no_deepseek_key(work_root, monkeypatch):
    """Adversarial where: the family that is running is not the only
    credential the allowlist keys on, so Claude inherits DeepSeek's key."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True, clis=("claude",),
        routing=(["claude"], ["claude"]))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-fixture-value")
    monkeypatch.setenv("SOMETHING_SECRET", "unrelated-fixture-value")
    code, _out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    env = calls(envfile)[0]["env"]
    assert "DEEPSEEK_API_KEY" not in env
    assert "SOMETHING_SECRET" not in env


@pytest.mark.parametrize("family,cli", [
    ("deepseek", "dsh"),
    ("kimi", "kimi"),
    ("chatgpt", "codex"),
    ("claude", "claude"),
])
def test_an_unrelated_secret_is_absent_from_every_family(
        family, cli, work_root, monkeypatch):
    """Adversarial where: only the DeepSeek and Claude paths are filtered,
    so an unrelated secret reaches Kimi or ChatGPT."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True, clis=(cli,),
        routing=([family], [family]))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-fixture-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-fixture-value")
    monkeypatch.setenv("KIMI_API_KEY", "kimi-fixture-value")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-fixture-value")
    monkeypatch.setenv("SOMETHING_SECRET", "unrelated-fixture-value")
    code, _out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    recorded = calls(envfile)
    assert len(recorded) == 1
    assert recorded[0]["family"] == cli
    env = recorded[0]["env"]
    assert "SOMETHING_SECRET" not in env
    for other, name in (("deepseek", "DEEPSEEK_API_KEY"),
                        ("claude", "ANTHROPIC_API_KEY"),
                        ("kimi", "KIMI_API_KEY"),
                        ("chatgpt", "OPENAI_API_KEY")):
        if other == family:
            continue
        assert name not in env, name
    if family == "deepseek":
        assert env["DEEPSEEK_API_KEY"] == "deepseek-fixture-value"


def test_a_compass_value_with_a_secret_word_is_still_dropped(
        work_root, monkeypatch):
    """Adversarial where: the `COMPASS_` prefix is treated as an exception
    to the secret rule, so a token or password reaches the child."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    monkeypatch.setenv("COMPASS_SOMETHING_TOKEN", "fixture-token-value")
    monkeypatch.setenv("COMPASS_OTHER_PASSWORD", "fixture-password-value")
    monkeypatch.setenv("COMPASS_PLAIN_VALUE", "kept")
    code, _out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    env = calls(envfile)[0]["env"]
    assert "COMPASS_SOMETHING_TOKEN" not in env
    assert "COMPASS_OTHER_PASSWORD" not in env
    assert env["COMPASS_PLAIN_VALUE"] == "kept"


def test_the_allowlist_keeps_the_interpreter_variables():
    """Adversarial where: a CLI is started without the variables an
    interpreter and a shell need, so it never starts."""
    base = {
        "PATH": "/fixture/bin",
        "PATHEXT": ".EXE;.BAT",
        "SystemRoot": "C:\\fixture\\root",
        "HOME": "/fixture/home",
        "USERPROFILE": "C:\\fixture\\home",
        "TEMP": "/fixture/temp",
        "TMP": "/fixture/tmp",
        "UNRELATED_VARIABLE": "dropped",
    }
    env = dispatchlib.build_environment("deepseek", base)
    for name in ("PATH", "PATHEXT", "SystemRoot", "HOME", "USERPROFILE",
                 "TEMP", "TMP"):
        assert name in env, name
    assert "UNRELATED_VARIABLE" not in env


def test_the_environment_factory_drops_another_family_credential():
    """Adversarial where: the allowlist is applied to one family only, so a
    helper asked for Claude still returns the DeepSeek key."""
    base = {
        "PATH": "/fixture/bin",
        "DEEPSEEK_API_KEY": "deepseek-value",
        "COMPASS_TASK": "TASK-2",
        "SOMETHING_SECRET": "secret-value",
    }
    env = dispatchlib.build_environment("claude", base)
    assert env == {"PATH": "/fixture/bin", "COMPASS_TASK": "TASK-2"}
    env = dispatchlib.build_environment("deepseek", base)
    assert env["DEEPSEEK_API_KEY"] == "deepseek-value"
    assert "SOMETHING_SECRET" not in env


# ---------------------------------------------------------------------------
# Worktree
# ---------------------------------------------------------------------------


def test_a_run_creates_a_worktree_at_head_and_keeps_the_checkout_untouched(
        work_root, monkeypatch):
    """Adversarial where: the child works in the orchestrator's checkout, the
    worktree forks from another commit, or the child's file lands in the
    checkout. The fixture task declares `child-work.txt`, so the run's scope
    check passes and the isolation assertions are the thing under test."""
    root, vault, plan, envfile, head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    assert head
    monkeypatch.setenv("COMPASS_DISPATCH_WRITE", "child-work.txt")
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    rows = route_rows(vault)
    dispatch = rows[0]["dispatch_id"]
    worktree = root / ".claude" / "worktrees" / f"dispatch-{dispatch}"
    assert worktree.is_dir()
    assert git(worktree, "rev-parse", "HEAD").stdout.strip() == head
    assert git(root, "rev-parse", "HEAD").stdout.strip() == head
    recorded = calls(envfile)
    assert len(recorded) == 1
    assert Path(recorded[0]["cwd"]).resolve() == worktree.resolve()
    assert (worktree / "child-work.txt").is_file()
    assert not (root / "child-work.txt").exists()
    assert (root / "tracked.txt").read_text(encoding="utf-8") == "tracked\n"
    assert str(worktree) in out


def test_two_runs_of_one_task_get_two_worktrees(work_root, monkeypatch):
    """Adversarial where: both runs of one task reuse one worktree, so their
    files mix and neither can be merged on its own."""
    root, vault, plan, _envfile, _head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    for _ in range(2):
        code, _out, err = invoke(dispatch_args(plan))
        assert code == 0, err
    rows = route_rows(vault)
    dispatches = [row["dispatch_id"] for row in rows]
    assert len(dispatches) == 2
    assert len(set(dispatches)) == 2
    worktrees = [root / ".claude" / "worktrees" / f"dispatch-{dispatch}"
                 for dispatch in dispatches]
    for worktree in worktrees:
        assert worktree.is_dir(), worktree
    listing = git(root, "worktree", "list", "--porcelain").stdout
    for worktree in worktrees:
        assert worktree.as_posix() in listing


def test_an_isolated_run_reports_its_worktree_head(work_root, monkeypatch):
    """Adversarial where: the result does not name the worktree or its base
    commit, so the orchestrator cannot find or merge it."""
    root, vault, plan, _envfile, head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    result = dispatchlib.run(
        "builder", "TASK-2", ["deepseek"],
        config={"timeout_seconds": 30}, vault_root=vault, project_root=root,
        plan=str(plan))
    assert result["isolated"] is True
    assert result["worktree_head"] == head
    assert Path(result["worktree"]).is_dir()
    assert result["worktree"] in result["reason"]


# ---------------------------------------------------------------------------
# Refusing a project that cannot be isolated
# ---------------------------------------------------------------------------


def test_a_non_git_project_refuses_the_run(work_root, monkeypatch):
    """Adversarial where: a run in a directory with no git repository writes
    into the checkout instead, half applying work the human has not seen."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, clis=("dsh",),
        routing=(["deepseek"], ["deepseek"]))
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert out == ""
    assert "git repository" in err
    assert "worktree" in err
    assert calls(envfile) == []
    assert route_rows(vault) == []
    assert not (vault / "tmp").exists()


def test_run_refuses_a_non_git_project(work_root, monkeypatch):
    """Adversarial where: the library called directly bypasses the refusal
    the command enforces."""
    root, vault, plan, _envfile, _head = make_project(
        work_root, monkeypatch, clis=("dsh",),
        routing=(["deepseek"], ["deepseek"]))
    with pytest.raises(dispatchlib.DispatcherError) as raised:
        dispatchlib.run(
            "builder", "TASK-2", ["deepseek"],
            config={"timeout_seconds": 30},
            vault_root=vault, project_root=root, plan=str(plan))
    assert "git repository" in str(raised.value)


def test_a_failed_worktree_creation_refuses_the_run(work_root, monkeypatch):
    """Adversarial where: a worktree git refuses falls back to the checkout,
    so the run continues without isolation."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]))
    (root / ".claude" / "worktrees").write_text("not a folder",
                                                encoding="utf-8")
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert out == ""
    assert "worktree" in err
    assert calls(envfile) == []
    assert route_rows(vault) == []


def test_a_stale_setting_cannot_switch_isolation_off(work_root, monkeypatch):
    """Adversarial where: a project that once asked for `worktree: false`
    keeps a route to running in the checkout after that route is removed."""
    assert "worktree" not in dispatchlib.DEFAULT_CONFIG
    assert not hasattr(dispatchlib, "worktree_mode")
    assert not any(name.startswith("WORKTREE_")
                   for name in dir(dispatchlib))
    assert "worktree" not in inspect.signature(dispatchlib.run).parameters
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, clis=("dsh",),
        routing=(["deepseek"], ["deepseek"]),
        config={"worktree": False})
    code, _out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert "git repository" in err
    assert calls(envfile) == []
    assert route_rows(vault) == []
    assert not (root / ".claude" / "worktrees").exists()


def test_a_stale_setting_off_inside_git_still_gets_a_worktree(
        work_root, monkeypatch):
    """Adversarial where: `worktree: false` in an existing project file is
    honored, so a run inside git keeps writing into the checkout."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True,
        routing=(["deepseek"], ["deepseek"]),
        config={"worktree": False})
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    recorded = calls(envfile)
    assert len(recorded) == 1
    child_cwd = Path(recorded[0]["cwd"]).resolve()
    assert child_cwd != root.resolve()
    dispatch = route_rows(vault)[0]["dispatch_id"]
    assert child_cwd == (root / ".claude" / "worktrees"
                         / f"dispatch-{dispatch}").resolve()
    assert str(child_cwd) in out
