"""Tests for `triallib`: preparing and finishing the run folder of a token
trial, with Compass in it or taken out.

Every repository, Compass home, Claude Code config folder and session file is
invented in a temporary folder, and no Claude Code is started. Git reads no
system or personal config and has no identity. The adversarial themes: a strip
that leaves Compass in a run without it or removes what the person owns, a
prepared state that leaks into the saved changes, a test command that outlives
its limit, and a run that reads another run's sessions."""

import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import proctree  # noqa: E402
import sessionslib  # noqa: E402
from compassapi import parts, tokens, trials  # noqa: E402

PYTHON = '"%s"' % sys.executable
SONNET = "claude-sonnet-5-5"
NAME = "t1-with-1-a1"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

COMPASS_HOOK = ('[ -f "$CLAUDE_PROJECT_DIR/.claude/cli/compass" ] || exit 0; '
                'python "$CLAUDE_PROJECT_DIR/.claude/cli/compass" sync --hook')
OWN_HOOK = 'sh "$CLAUDE_PROJECT_DIR/.claude/hooks/mine.sh"'

CLAUDE_BEFORE = "# Demo project\n\nCaf\u00e9 rules.\n\n## Build\n\nRun make.\n\n"
CLAUDE_SECTION = ("## Compass\n\n`.compass/` is the vault.\n\n"
                  "### Pipeline\n\nSpec, then plan.\n\n")
CLAUDE_AFTER = ("## Compassionate defaults\n\nBe kind.\n\n"
                "## Release\n\nTag it.\n")

COMPASS_ONLY_FILES = [
    ".claude/skills/build/SKILL.md",
    ".claude/skills/compass-usage/SKILL.md",
    ".claude/skills/obsidian/documents.md",
    ".claude/agents/builder.md",
    ".claude/rules/compass-pipeline.md",
    ".claude/commands/tree.md",
    ".claude/cli/compass",
    ".claude/cli/maincli.py",
    ".claude/obsidian/snippet.css",
    ".claude/vscode/review.vsix",
    ".claude/hooks/hooks.json",
]
OWN_FILES = [
    ".claude/skills/my-notes/SKILL.md",
    ".claude/agents/my-reviewer.md",
    ".claude/rules/house.md",
    ".claude/commands/deploy.md",
    ".claude/hooks/mine.sh",
]


def lib():
    return importlib.import_module("triallib")


# ----- files and git

def put(root, relative, content):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)
    return path


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def git(folder, *args):
    done = subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return done.stdout.decode("utf-8", "replace").strip()


def commit(folder, message):
    git(folder, "add", "-A")
    git(folder, "commit", "--allow-empty", "-m", message)
    return git(folder, "rev-parse", "HEAD")


def worktrees(project):
    listed = git(project, "worktree", "list", "--porcelain")
    return [Path(line[len("worktree "):]).resolve()
            for line in listed.splitlines() if line.startswith("worktree ")]


def tree_bytes(root):
    """Every file of a working tree, `.git` left out, with its bytes."""
    found = {}
    for path in Path(root).rglob("*"):
        relative = path.relative_to(root)
        if ".git" not in relative.parts and path.is_file():
            found[relative.as_posix()] = path.read_bytes()
    return found


@pytest.fixture
def root(tmp_path_factory, monkeypatch):
    """A short temporary folder holding the machine's Claude Code config, its
    Compass home and a git config with no identity."""
    base = tmp_path_factory.mktemp("w").resolve()
    put(base, "gitconfig",
        "[core]\n\tautocrlf = false\n[user]\n\tuseConfigOnly = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(base / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(base))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_AUTHOR_NAME",
                 "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL", "EMAIL", "CLAUDE_PROJECT_DIR",
                 "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(base / "claude"))
    monkeypatch.setenv("COMPASS_HOME", str(base / "home"))
    monkeypatch.setenv("HOME", str(base / "user"))
    monkeypatch.setenv("USERPROFILE", str(base / "user"))
    put(base, "claude/settings.json", json.dumps(
        {"enabledPlugins": {"compass@market": True, "other@user": True}}))
    (base / "out").mkdir()
    return base


def settings_files():
    """The invented `.claude/settings.json` and `settings.local.json`."""
    shared = {
        "permissions": {"allow": ["Bash(make:*)"]},
        "autoMemoryEnabled": True,
        "enabledPlugins": {"compass@proj": True},
        "hooks": {
            "PostToolUse": [{"matcher": "Write", "hooks": [
                {"type": "command", "command": COMPASS_HOOK},
                {"type": "command", "command": OWN_HOOK}]}],
            "Stop": [{"hooks": [
                {"type": "command", "command": COMPASS_HOOK}]}],
        },
    }
    local = {
        "env": {"MINE": "1"},
        "enabledPlugins": {"compass@local": True, "other@market": True,
                           "compass-lite@market": True},
        "hooks": {
            "PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": COMPASS_HOOK}]}],
            "SessionStart": [{"hooks": [
                {"type": "command", "command": OWN_HOOK}]}],
        },
    }
    return json.dumps(shared, indent=2), json.dumps(local, indent=2)


def make_project(root, layout="ignored", install=True, newline="\n",
                 name="project"):
    """A repository with two commits. `tracked` commits `.claude/` and
    `.compass/`; `ignored` leaves both out of git."""
    project = root / name
    project.mkdir()
    git(project, "init", "-q")
    ignored = ["/.claude/settings.local.json", "/.claude/worktrees/",
               "/.compass/tmp/"]
    if layout == "ignored":
        ignored += ["/.claude/", "/.compass/"]
    put(project, ".gitignore", "\n".join(ignored) + "\n")
    put(project, "pytest.ini", "[pytest]\n")
    put(project, "src/app.py", "VALUE = 1\n")
    put(project, "src/gone.py", "OLD = True\n")
    claude_md = CLAUDE_BEFORE + CLAUDE_SECTION + CLAUDE_AFTER
    put(project, "CLAUDE.md", claude_md.replace("\n", newline))
    if install:
        for relative in COMPASS_ONLY_FILES + OWN_FILES:
            put(project, relative, "content of %s\n" % relative)
        shared, local = settings_files()
        put(project, ".claude/settings.json", shared)
        put(project, ".claude/settings.local.json", local)
        put(project, ".claude/worktrees/agent-1/junk.txt", "another agent\n")
        put(project, ".compass/index.md", "# Map\n")
        put(project, ".compass/meta/plugin.yaml",
            "plugin:\n  version: 1.0.0\n  commit: aaa111\n"
            "  installed_at: 2026-12-01\n")
        put(project, ".compass/lessons/tmp/kept.md", "a nested tmp folder\n")
        put(project, ".compass/tmp/scratch.txt", "scratch\n")
    commit(project, "first")
    put(project, "src/app.py", "VALUE = 2\n")
    commit(project, "second")
    return project


def run_folder(root, name=NAME):
    return root / "home" / "runs" / name


def prepared(root, arm="with", layout="ignored", **kwargs):
    """A project and a prepared run folder of it: (project, folder, base)."""
    project = make_project(root, layout, **kwargs)
    folder = run_folder(root)
    start = git(project, "rev-parse", "HEAD")
    base = lib().prepare(project, folder, start, arm)
    return project, folder, base


# ----- invented session files

def stamp(days=0, seconds=60):
    moment = datetime.now(timezone.utc) - timedelta(days=days, seconds=seconds)
    return moment.isoformat().replace("+00:00", "Z")


def request(folder, msg, compass=False, days=0):
    """The records of one request whose context holds the person's own file
    and, with `compass`, a Compass rule file."""
    files = [{"path": "CLAUDE.md", "content": "c" * 400}]
    if compass:
        files.append({"path": "proj/.claude/rules/compass-pipeline.md",
                      "content": "p" * 400})
    return [
        {"type": "api-request-shape", "shapeHash": "h1",
         "timestamp": stamp(days), "shape": {
             "system": [{"type": "text", "text": "s" * 100}], "tools": []}},
        {"type": "api-request", "id": "q1", "shapeHash": "h1",
         "timestamp": stamp(days)},
        {"type": "attachment", "timestamp": stamp(days), "cwd": str(folder),
         "attachment": {"type": "instructions", "files": files},
         "rendered": [{"content": "x" * 800}]},
        {"type": "user", "timestamp": stamp(days), "cwd": str(folder),
         "message": {"role": "user", "content": "u" * 80}},
        {"type": "assistant", "timestamp": stamp(days), "cwd": str(folder),
         "requestId": "req-" + msg, "requestRef": "q1",
         "message": {"id": msg, "model": SONNET,
                     "content": [{"type": "text", "text": "t" * 40}],
                     "usage": {"input_tokens": 100, "output_tokens": 20,
                               "cache_read_input_tokens": 0,
                               "cache_creation_input_tokens": 500}}},
    ]


def session_file(path, records, age=3600):
    put(path.parent, path.name,
        "".join(json.dumps(record) + "\n" for record in records))
    then = time.time() - age
    os.utime(path, (then, then))
    return path


def session_dir(folder):
    return sessionslib.transcripts_dir(Path(folder).resolve())


def give_session(folder, compass=True, age=3600):
    return session_file(session_dir(folder) / "s1.jsonl",
                        request(folder, "m1", compass), age)


def subagent_path(where):
    side = where / "s1" / "subagents"
    put(side, "agent-a1.meta.json",
        json.dumps({"agentType": "general-purpose"}))
    return side / "agent-a1.jsonl"


def finish(root, folder, base, test=None, arm="with", **kwargs):
    test = test or '%s -c "pass"' % PYTHON
    return lib().finish(folder, test, base, root / "out", arm, NAME, **kwargs)


def script(root, name, body):
    path = put(root, "scripts/" + name, body)
    return '%s "%s"' % (PYTHON, path)


# ----- resolve_start

def test_a_start_is_the_full_commit_id_read_in_the_main_checkout(root):
    """Adversarial where: an annotated tag must give its commit and not the tag
    object, and `HEAD` asked from a linked worktree must give the main
    checkout's commit and not the worktree's own."""
    project = make_project(root, install=False)
    head = git(project, "rev-parse", "HEAD")
    first = git(project, "rev-parse", "HEAD~1")
    git(project, "tag", "-a", "v1", "-m", "v1", first)
    linked = root / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(linked), first)
    ahead = commit(linked, "only in the worktree")
    assert ahead != head
    found = {
        "head": lib().resolve_start(project, "HEAD"),
        "short id": lib().resolve_start(project, first[:8]),
        "annotated tag": lib().resolve_start(project, "v1"),
        "head from a worktree": lib().resolve_start(linked, "HEAD"),
    }
    assert found == {"head": head, "short id": first,
                     "annotated tag": first, "head from a worktree": head}


@pytest.mark.parametrize("rev", [
    "no-such-branch", "0" * 40, "HEAD^{tree}", "--all", ""],
    ids=["unknown-name", "unknown-id", "tree", "option", "empty"])
def test_a_revision_that_is_not_a_commit_is_refused(root, rev):
    """Adversarial where: a tree, a full id no object has, or an option in
    place of a revision must be refused and not handed on as a start."""
    project = make_project(root, install=False)
    triallib = lib()
    with pytest.raises(triallib.TrialRunError):
        triallib.resolve_start(project, rev)


def test_a_folder_that_is_not_a_git_repository_is_refused(root):
    """Adversarial where: a plain folder must raise the module's refusal and not
    a `CalledProcessError`."""
    plain = root / "plain"
    plain.mkdir()
    triallib = lib()
    with pytest.raises(triallib.TrialRunError):
        triallib.resolve_start(plain, "HEAD")
    with pytest.raises(triallib.TrialRunError):
        triallib.prepare(plain, run_folder(root), "HEAD", "with")
    assert not run_folder(root).exists()


# ----- prepare: refusals

@pytest.mark.parametrize("case", [
    "folder-exists", "session-file", "subagent-file-only",
    "session-found-by-cwd", "unknown-start"])
def test_a_refused_prepare_changes_nothing(root, case):
    """Adversarial where: a run must never start on a folder or on session
    files of an earlier run, and a refusal must leave no worktree behind."""
    project = make_project(root)
    folder = run_folder(root)
    start = git(project, "rev-parse", "HEAD")
    if case == "folder-exists":
        folder.mkdir(parents=True)
    elif case == "session-file":
        give_session(folder)
    elif case == "subagent-file-only":
        session_file(subagent_path(session_dir(folder)),
                     request(folder, "m1"))
    elif case == "session-found-by-cwd":
        session_file(root / "claude" / "projects" / "shortened-1a2b" /
                     "s1.jsonl", request(folder, "m1"))
    else:
        start = "1" * 40
    triallib = lib()
    with pytest.raises(triallib.TrialRunError):
        triallib.prepare(project, folder, start, "with")
    assert worktrees(project) == [project]
    assert folder.exists() == (case == "folder-exists")
    assert not folder.exists() or list(folder.iterdir()) == []


@pytest.mark.parametrize("given,place", [
    (".", "project/runs"), (".", "project/.claude/worktrees"),
    ("src", "project/runs"), (".", "linked/runs")],
    ids=["main-checkout", "below-claude", "project-given-as-subfolder",
         "linked-worktree"])
def test_a_run_folder_inside_the_project_is_refused_and_changes_nothing(
        root, given, place):
    """Adversarial where: a run folder below any checkout of the project reads
    that checkout's `CLAUDE.md` in both arms, also when the project is given as
    one of its subfolders."""
    project = make_project(root)
    linked = root / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(linked))
    folder = root / place / NAME
    before = tree_bytes(project), tree_bytes(linked), worktrees(project)
    triallib = lib()
    with pytest.raises(triallib.TrialRunError, match="inside the project"):
        triallib.prepare(project / given, folder,
                         git(project, "rev-parse", "HEAD"), "with")
    assert not folder.exists()
    assert (tree_bytes(project), tree_bytes(linked),
            worktrees(project)) == before


# ----- prepare: the base commit and the project

@pytest.mark.parametrize("arm", ["with", "without"])
@pytest.mark.parametrize("layout", ["tracked", "ignored"])
def test_the_prepared_state_is_committed_over_the_start(root, layout, arm):
    """Adversarial where: with no git identity, a failing commit hook and forced
    signing, the base commit must still be made on top of the chosen start,
    leave the run folder clean and leave the person's working tree unchanged."""
    project = make_project(root, layout)
    start = git(project, "rev-parse", "HEAD~1")
    put(project, ".git/hooks/pre-commit", "#!/bin/sh\nexit 1\n").chmod(0o755)
    git(project, "config", "commit.gpgsign", "true")
    git(project, "config", "gpg.program", "no-such-gpg-program")
    head = git(project, "rev-parse", "HEAD")
    before = tree_bytes(project)
    folder = run_folder(root)

    base = lib().prepare(project, folder, start, arm)

    assert base == git(folder, "rev-parse", "HEAD")
    assert git(folder, "rev-parse", "HEAD^") == start
    assert git(folder, "log", "-1", "--format=%an <%ae>") == (
        "Compass trial <trial@compass.invalid>")
    assert git(folder, "status", "--porcelain") == ""
    assert git(folder, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    assert (folder / "src/app.py").read_bytes() == b"VALUE = 1\n"
    assert git(project, "rev-parse", "HEAD") == head
    assert tree_bytes(project) == before


@pytest.mark.parametrize("arm", ["with", "without"])
def test_a_project_with_nothing_installed_prepares_in_both_arms(root, arm):
    """Adversarial where: with no `.claude/` to copy, the three folders Claude
    Code would otherwise take from the main checkout must still exist, empty,
    and auto memory must still be off."""
    _, folder, _ = prepared(root, arm, install=False)
    for name in ("skills", "agents", "commands"):
        assert (folder / ".claude" / name).is_dir(), name
        assert list((folder / ".claude" / name).iterdir()) == [], name
    settings = read_json(folder / ".claude/settings.json")
    assert settings["autoMemoryEnabled"] is False


# ----- prepare: what each arm holds

@pytest.mark.parametrize("layout", ["tracked", "ignored"])
def test_a_run_with_compass_holds_the_install_and_the_vault(root, layout):
    """Adversarial where: the copy must take every `.claude/` file but the other
    agents' worktrees, and the vault without its top `tmp/` only, keeping a
    `tmp` folder deeper down."""
    _, folder, _ = prepared(root, "with", layout)
    for relative in COMPASS_ONLY_FILES + OWN_FILES:
        assert (folder / relative).read_bytes() == (
            "content of %s\n" % relative).encode(), relative
    assert (folder / ".compass/index.md").is_file()
    assert (folder / ".compass/lessons/tmp/kept.md").is_file()
    assert not (folder / ".compass/tmp").exists()
    assert not (folder / ".claude/worktrees").exists()
    settings = read_json(folder / ".claude/settings.json")
    assert settings["autoMemoryEnabled"] is False
    assert settings["permissions"] == {"allow": ["Bash(make:*)"]}
    assert settings["hooks"]["Stop"][0]["hooks"][0]["command"] == COMPASS_HOOK
    local = read_json(folder / ".claude/settings.local.json")
    assert local["enabledPlugins"]["compass@local"] is True
    assert local["enabledPlugins"].get("compass@market") is not False
    assert "## Compass\n" in (folder / "CLAUDE.md").read_text(encoding="utf-8")


def test_a_file_the_start_commit_holds_is_not_overwritten_by_the_copy(root):
    """Adversarial where: an uncommitted edit of a tracked `.claude/` file in
    the main checkout must not replace the start commit's version."""
    project = make_project(root, "tracked")
    put(project, ".claude/skills/my-notes/SKILL.md", "edited, not committed\n")
    put(project, ".claude/skills/draft/SKILL.md", "never committed\n")
    folder = run_folder(root)
    lib().prepare(project, folder, git(project, "rev-parse", "HEAD"), "with")
    assert (folder / ".claude/skills/my-notes/SKILL.md").read_bytes() == (
        b"content of .claude/skills/my-notes/SKILL.md\n")
    assert (folder / ".claude/skills/draft/SKILL.md").is_file()


def test_a_project_given_as_a_linked_worktree_copies_the_main_checkout(root):
    """Adversarial where: a linked worktree lacks the ignored `.claude/` and
    vault, so copying from the given folder instead of the main checkout gives
    a run with no Compass in the arm that needs it."""
    project = make_project(root)
    linked = root / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(linked))
    folder = run_folder(root)
    lib().prepare(linked, folder, git(project, "rev-parse", "HEAD"), "with")
    assert (folder / ".claude/skills/build/SKILL.md").is_file()
    assert (folder / ".compass/index.md").is_file()


@pytest.mark.parametrize("layout", ["tracked", "ignored"])
def test_a_run_without_compass_keeps_only_what_is_the_persons(root, layout):
    """Adversarial where: the strip must take every shipped file, take a Compass
    hook out of a group that also holds the person's own command, and turn off
    `compass@` plugins of all three settings files but no other plugin."""
    _, folder, _ = prepared(root, "without", layout)
    assert not (folder / ".compass").exists()
    for relative in COMPASS_ONLY_FILES:
        assert not (folder / relative).exists(), relative
    for name in ("cli", "obsidian", "vscode", "skills/build",
                 "skills/obsidian", "skills/compass-usage"):
        assert not (folder / ".claude" / name).exists(), name
    for relative in OWN_FILES:
        assert (folder / relative).is_file(), relative

    shared = read_json(folder / ".claude/settings.json")
    local = read_json(folder / ".claude/settings.local.json")
    for settings in (shared, local):
        assert "cli/compass" not in json.dumps(settings.get("hooks", {}))
    for event, settings in (("PostToolUse", shared), ("SessionStart", local)):
        commands = [hook["command"] for group in settings["hooks"][event]
                    for hook in group["hooks"]]
        assert commands == [OWN_HOOK], event
    assert shared["permissions"] == {"allow": ["Bash(make:*)"]}
    assert shared["autoMemoryEnabled"] is False
    assert local["env"] == {"MINE": "1"}

    plugins = local["enabledPlugins"]
    for key in ("compass@market", "compass@proj", "compass@local"):
        assert plugins[key] is False, key
    assert plugins["other@market"] is True
    assert plugins["compass-lite@market"] is True
    assert plugins.get("other@user") is not False


def test_only_compass_items_leave_empty_skill_agent_and_command_folders(root):
    """Adversarial where: removing the last skill, agent or command must not
    remove its folder, or Claude Code reads the main checkout's."""
    project = make_project(root)
    for relative in OWN_FILES:
        (project / relative).unlink()
    (project / ".claude/skills/my-notes").rmdir()
    folder = run_folder(root)
    lib().prepare(project, folder, git(project, "rev-parse", "HEAD"),
                  "without")
    for name in ("skills", "agents", "commands"):
        assert (folder / ".claude" / name).is_dir(), name
        assert list((folder / ".claude" / name).iterdir()) == [], name


@pytest.mark.parametrize("layout", ["tracked", "ignored"])
@pytest.mark.parametrize("newline,at_end", [
    ("\n", False), ("\r\n", False), ("\n", True)],
    ids=["lf", "crlf", "section-last"])
def test_only_the_compass_section_of_claude_md_is_removed(
        root, layout, newline, at_end):
    """Adversarial where: a text-mode rewrite changes line endings or non-ASCII
    bytes, a `###` heading ends the section early, a section at the end of the
    file is left, or a `## Compassionate` heading is taken for Compass's."""
    project = make_project(root, layout, newline=newline)
    if at_end:
        put(project, "CLAUDE.md", CLAUDE_BEFORE + CLAUDE_SECTION.rstrip("\n")
            + "\n")
        commit(project, "section at the end")
        expected = CLAUDE_BEFORE
    else:
        expected = CLAUDE_BEFORE + CLAUDE_AFTER
    folder = run_folder(root)
    lib().prepare(project, folder, git(project, "rev-parse", "HEAD"),
                  "without")
    found = (folder / "CLAUDE.md").read_bytes()
    wanted = expected.replace("\n", newline).encode("utf-8")
    if at_end:
        assert found.rstrip() == wanted.rstrip()
    else:
        assert found == wanted


def test_a_vault_that_is_its_own_repository_prepares(root):
    """Adversarial where: an ignored vault holding its own `.git` must be copied
    or removed like any other, without breaking the base commit."""
    project = make_project(root)
    git(project / ".compass", "init", "-q")
    commit(project / ".compass", "vault")
    start = git(project, "rev-parse", "HEAD")
    for arm in ("with", "without"):
        folder = run_folder(root, "t1-%s-1-a1" % arm)
        lib().prepare(project, folder, start, arm)
        assert (folder / ".compass/index.md").is_file() == (arm == "with")


# ----- finish and discard: refusals

@pytest.mark.parametrize("case,message", [
    ("no-session-folder", "no Claude Code session found in the run folder"),
    ("empty-session-folder", "no Claude Code session found in the run folder"),
    ("fresh-main-file", "close the Claude Code session in the run folder first"),
    ("fresh-subagent-file-only",
     "close the Claude Code session in the run folder first"),
    ("no-request", None)],
    ids=["no-session-folder", "empty-session-folder", "fresh-main-file",
         "fresh-subagent-file-only", "no-request"])
def test_a_run_that_cannot_be_read_is_refused_and_left_as_it_is(
        root, case, message):
    """Adversarial where: a session still being written, possibly only in a
    subagent file, or one with no request, must not run the tests, save a file
    or remove the run folder."""
    project, folder, base = prepared(root)
    if case == "empty-session-folder":
        session_dir(folder).mkdir(parents=True)
    elif case == "fresh-main-file":
        give_session(folder, age=8)
    elif case == "fresh-subagent-file-only":
        give_session(folder)
        session_file(subagent_path(session_dir(folder)),
                     request(folder, "m2"), age=8)
    elif case == "no-request":
        session_file(session_dir(folder) / "s1.jsonl", [
            {"type": "user", "timestamp": stamp(), "cwd": str(folder),
             "message": {"role": "user", "content": "hello"}}])
    triallib = lib()
    marker = script(root, "mark.py", "open('ran.txt', 'w').close()\n")
    with pytest.raises(triallib.TrialRunError, match=message):
        finish(root, folder, base, marker)
    assert folder.resolve() in worktrees(project)
    assert not (folder / "ran.txt").exists()
    assert list((root / "out").iterdir()) == []


def test_a_session_file_older_than_ten_seconds_is_read(root):
    """Adversarial where: the quiet time is 10 seconds, so a file changed 12
    seconds ago must not be refused."""
    _, folder, base = prepared(root)
    give_session(folder, age=12)
    result = finish(root, folder, base)
    assert result["reading"]["totals"]["requests"] == 1


# ----- finish: the reading and the arm

def test_the_result_holds_the_reading_of_every_session_of_the_run(root):
    """Adversarial where: subagent requests and a request older than the
    default 7-day period belong to the run, and the result must be storable as
    JSON with the saved files' names."""
    _, folder, base = prepared(root)
    where = session_dir(folder)
    session_file(where / "s1.jsonl", request(folder, "m1", True))
    session_file(subagent_path(where), request(folder, "m2"))
    session_file(where / "s2.jsonl", request(folder, "m3", days=30))
    expected = tokens.read_folder(where).as_dict()

    result = finish(root, folder, base)

    json.dumps(result)
    assert set(result) == {"tests", "reading", "arm_check", "compass_changed",
                           "patch", "output", "removed"}
    assert set(result["tests"]) == {"exit", "passed", "failed", "timed_out"}
    assert result["reading"]["totals"] == expected["totals"]
    assert result["reading"]["totals"]["requests"] == 3
    assert result["reading"]["by_part"] == expected["by_part"]
    assert result["patch"] == NAME + ".patch"
    assert result["output"] == NAME + ".tests.txt"
    assert (root / "out" / result["patch"]).is_file()
    assert (root / "out" / result["output"]).is_file()


@pytest.mark.parametrize("arm,where,expected", [
    ("with", "main", "ok"),
    ("with", "none", "no Compass text in a run with Compass"),
    ("without", "none", "ok"),
    ("without", "main", "Compass text in a run without Compass"),
    ("without", "subagent", "Compass text in a run without Compass"),
    ("with", "subagent", "ok")],
    ids=["with-main", "with-none", "without-none", "without-main",
         "without-subagent", "with-subagent"])
def test_the_arm_check_compares_the_reading_with_the_arm(
        root, arm, where, expected):
    """Adversarial where: Compass text that reaches only a subagent file still
    spoils a run without Compass."""
    _, folder, base = prepared(root, arm)
    give_session(folder, compass=where == "main")
    if where == "subagent":
        session_file(subagent_path(session_dir(folder)),
                     request(folder, "m2", True))
    assert finish(root, folder, base, arm=arm)["arm_check"] == expected


def test_a_session_folder_with_a_shortened_name_is_found_by_its_cwd(root):
    """Adversarial where: the folder Claude Code shortened must be found by the
    recorded `cwd`, past a neighbour whose `cwd` only starts with the run
    folder's path."""
    _, folder, base = prepared(root)
    projects = root / "claude" / "projects"
    neighbour = str(folder) + "0"
    session_file(projects / "aaa-neighbour" / "s1.jsonl",
                 request(neighbour, "n1") + request(neighbour, "n2"))
    session_file(projects / "shortened-9f8e" / "s1.jsonl",
                 [{"type": "mode"}] + request(folder, "m1", True))
    result = finish(root, folder, base)
    assert result["reading"]["totals"]["requests"] == 1
    assert result["arm_check"] == "ok"


@pytest.mark.parametrize("layout", ["tracked", "ignored"])
@pytest.mark.parametrize("edit,changed", [
    (None, False),
    (("installed_at: 2026-12-01", "installed_at: 2026-12-09"), False),
    (("commit: aaa111", "commit: bbb222"), True)],
    ids=["untouched", "other-line", "commit-line"])
def test_compass_changed_follows_the_installed_commit(
        root, layout, edit, changed):
    """Adversarial where: only the `commit:` line says Compass updated itself,
    also when the vault is ignored and so absent from the base commit."""
    project, folder, base = prepared(root, "with", layout)
    give_session(folder)
    if edit:
        path = folder / ".compass/meta/plugin.yaml"
        path.write_bytes(path.read_bytes().replace(edit[0].encode(),
                                                   edit[1].encode()))
    assert finish(root, folder, base)["compass_changed"] is changed


# ----- finish: the test command

PASSING = """\
def test_top():
    pass


class TestOne:
    def test_same(self):
        pass


class TestTwo:
    def test_same(self):
        pass
"""

MIXED = """\
import pytest


def test_top():
    pass


@pytest.fixture
def broken():
    raise RuntimeError("fixture")


def test_needs_broken(broken):
    pass


@pytest.mark.skip(reason="not here")
def test_skipped():
    pass


class TestOne:
    def test_same(self):
        pass


class TestTwo:
    def test_same(self):
        assert False
"""


@pytest.mark.parametrize("body,code,passed,failed", [
    (PASSING, 0, 3, 0), (MIXED, 1, 2, 2)], ids=["passing", "failing"])
def test_a_verbose_test_command_gives_its_exit_code_and_counts(
        root, body, code, passed, failed):
    """Adversarial where: a test in a class is counted once, the same name in
    two classes is two tests, a fixture error is a failure and a skip is
    neither."""
    _, folder, base = prepared(root)
    give_session(folder)
    put(folder, "test_run.py", body)
    result = finish(root, folder, base,
                    PYTHON + " -m pytest -v -p no:cacheprovider test_run.py")
    assert result["tests"] == {"exit": code, "passed": passed,
                               "failed": failed, "timed_out": False}


def test_the_whole_output_of_a_command_is_kept_with_unknown_counts(root):
    """Adversarial where: output with no per-test line gives None and not 0,
    stderr and bytes that are not UTF-8 must not be lost or crash the finish,
    and the command runs with bytecode writing off."""
    _, folder, base = prepared(root)
    give_session(folder)
    command = script(root, "noisy.py", (
        "import os, sys\n"
        "print('flag=' + os.environ.get('PYTHONDONTWRITEBYTECODE', 'unset'))\n"
        "print('start-' + 'x' * 300000 + '-end', flush=True)\n"
        "sys.stdout.buffer.write(b'raw \\xff\\xfe\\x81 bytes\\n')\n"
        "print('to-stderr', file=sys.stderr)\n"
        "sys.exit(3)\n"))
    result = finish(root, folder, base, command)
    assert result["tests"] == {"exit": 3, "passed": None, "failed": None,
                               "timed_out": False}
    output = (root / "out" / (NAME + ".tests.txt")).read_bytes()
    assert b"flag=1" in output
    assert b"start-" + b"x" * 300000 + b"-end" in output
    assert b"to-stderr" in output


def test_a_command_past_its_limit_is_ended_with_every_process_it_started(root):
    """Adversarial where: killing only the shell leaves a grandchild running and
    holding the output pipe, so the finish waits for it."""
    _, folder, base = prepared(root)
    give_session(folder)
    pid_file = root / "child.pid"
    command = script(root, "slow.py", (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(40)'])\n"
        "open(%r, 'w').write(str(child.pid))\n"
        "print('before the limit', flush=True)\n"
        "time.sleep(40)\n") % str(pid_file))
    began = time.monotonic()
    try:
        result = finish(root, folder, base, command, timeout=5)
        took = time.monotonic() - began
        child = int(pid_file.read_text())
        deadline = time.monotonic() + 5
        while proctree.is_running(child) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not proctree.is_running(child)
    finally:
        if pid_file.exists() and proctree.is_running(int(pid_file.read_text())):
            os.kill(int(pid_file.read_text()), 9)
    assert took < 30
    assert result["tests"]["timed_out"] is True
    assert result["tests"]["exit"] != 0
    assert b"before the limit" in (
        root / "out" / (NAME + ".tests.txt")).read_bytes()


# ----- the saved changes

def work_in(folder):
    """A run's own work: an edit, a deletion, a commit of its own and new
    files that are binary, CRLF with a byte that is not UTF-8, and non-ASCII
    by name."""
    put(folder, "src/committed.py", "IN_A_COMMIT = True\n")
    commit(folder, "the run commits")
    put(folder, "src/app.py", "VALUE = 3\n")
    (folder / "src/gone.py").unlink()
    wanted = {
        "src/new.py": b"NEW = 1\n",
        "data/blob.bin": bytes(range(256)) * 4,
        "data/windows.txt": b"a\r\nb \xe9\r\n",
        "data/caf\u00e9 notes.txt": b"notes\n",
    }
    for relative, content in wanted.items():
        put(folder, relative, content)
    wanted["src/app.py"] = b"VALUE = 3\n"
    wanted["src/committed.py"] = b"IN_A_COMMIT = True\n"
    return wanted


@pytest.mark.parametrize("closing", ["finish", "discard"])
@pytest.mark.parametrize("arm,layout", [
    ("with", "tracked"), ("with", "ignored"), ("without", "tracked")])
def test_the_patch_rebuilds_the_runs_work_and_nothing_else(
        root, closing, arm, layout):
    """Adversarial where: the patch applied to the base must give the run's
    files byte for byte, and hold no vault change and, after a finish, no file
    the test command wrote."""
    project, folder, base = prepared(root, arm, layout)
    wanted = work_in(folder)
    put(folder, ".compass/notes.md", "written during the run\n")
    if closing == "finish":
        give_session(folder, compass=arm == "with")
        leftovers = script(root, "leftovers.py", (
            "open('leftover.txt', 'w').write('left')\n"
            "open('src/app.py', 'w').write('VALUE = 99')\n"))
        finish(root, folder, base, leftovers, arm=arm)
    else:
        assert lib().discard(folder, base, root / "out", NAME) is True

    assert not folder.exists()
    assert folder.resolve() not in worktrees(project)
    patch = root / "out" / (NAME + ".patch")
    for absent in (b".compass/", b"leftover.txt", b"autoMemoryEnabled",
                   b"skills/build"):
        assert absent not in patch.read_bytes(), absent
    replay = root / "replay"
    git(project, "worktree", "add", "-q", "--detach", str(replay), base)
    git(replay, "apply", str(patch))
    assert {name: (replay / name).read_bytes() for name in wanted} == wanted
    assert not (replay / "src/gone.py").exists()


def test_discard_runs_no_test_and_reads_no_session(root):
    """Adversarial where: a run dropped with its session still open and nothing
    else in it must still be saved and removed."""
    project, folder, base = prepared(root)
    give_session(folder, age=0)
    assert lib().discard(folder, base, root / "out", NAME) is True
    assert [path.name for path in (root / "out").iterdir()] == [
        NAME + ".patch"]
    assert worktrees(project) == [project]


@pytest.mark.skipif(sys.platform != "win32",
                    reason="only Windows keeps a folder in use")
def test_a_folder_in_use_is_reported_and_removed_on_a_later_try(root):
    """Adversarial where: a removal that fails part way must still give the
    result, and the later try must finish it even when git already dropped the
    worktree."""
    project, folder, base = prepared(root)
    give_session(folder)
    holder = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=str(folder), creationflags=NO_WINDOW)
    try:
        result = finish(root, folder, base)
        assert result["removed"] is False
        assert folder.exists()
        assert (root / "out" / result["patch"]).is_file()
        assert lib().remove(folder) is False
    finally:
        holder.kill()
        holder.wait(timeout=30)
    assert lib().remove(folder) is True
    assert not folder.exists()
    assert worktrees(project) == [project]


# ----- links

def make_link(target, link):
    """Make `link` a junction on Windows and a symbolic link elsewhere, or
    where a junction cannot be made; skip when neither can."""
    link.parent.mkdir(parents=True, exist_ok=True)
    reasons = []
    if sys.platform == "win32":
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            return link
        except (ImportError, OSError) as exc:
            reasons.append("junction: %s" % exc)
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        reasons.append("symbolic link: %s" % exc)
        pytest.skip("no link can be made (%s)" % "; ".join(reasons))
    return link


def link_points_somewhere(path):
    try:
        os.readlink(path)
    except (OSError, ValueError):
        return False
    return True


@pytest.fixture
def links():
    """`make_link`, with every link it made taken down after the test, so no
    loop stays in the temporary folder."""
    made = []

    def make(target, link):
        made.append(make_link(target, link))
        return link

    yield make
    for link in reversed(made):
        if link_points_somewhere(link):
            try:
                os.unlink(link)
            except OSError:
                os.rmdir(link)


@pytest.mark.parametrize("case", [
    "to-its-own-folder", "two-folders-to-each-other", "to-a-folder-above",
    "one-folder-linked-twice"])
def test_a_link_under_claude_that_loops_back_is_not_followed_again(
        root, links, case):
    """Adversarial where: a link leading back to a folder already being copied,
    or above it, must end the descent there or the copy nests folders until the
    system refuses the path; two links to one folder are no loop and both are
    copied."""
    project = make_project(root)
    skills = project / ".claude" / "skills"
    outside = root / "outside"
    put(outside, "a/a.md", "a\n")
    put(outside, "b/b.md", "b\n")
    absent = None
    if case == "to-its-own-folder":
        links(skills, skills / "again")
        copied, absent = ["my-notes/SKILL.md"], "again"
    elif case == "two-folders-to-each-other":
        links(outside / "a", skills / "shared")
        links(outside / "b", outside / "a" / "to-b")
        links(outside / "a", outside / "b" / "to-a")
        copied = ["shared/a.md", "shared/to-b/b.md"]
        absent = "shared/to-b/to-a"
    elif case == "to-a-folder-above":
        links(project, skills / "up")
        copied, absent = ["my-notes/SKILL.md"], "up"
    else:
        links(outside / "a", skills / "first")
        links(outside / "a", skills / "second")
        copied = ["first/a.md", "second/a.md"]
    folder = run_folder(root)

    lib().prepare(project, folder, git(project, "rev-parse", "HEAD"), "with")

    for relative in copied:
        assert (folder / ".claude/skills" / relative).is_file(), relative
    if absent:
        assert not os.path.lexists(folder / ".claude/skills" / absent)


@pytest.mark.parametrize("points_at", ["plain-folder", "run-folder"])
def test_remove_given_a_link_leaves_the_folder_it_points_at(
        root, links, points_at):
    """Adversarial where: a link in place of the run folder must be refused, not
    resolved and its target deleted, whether the target is a folder of files or
    a run folder."""
    if points_at == "plain-folder":
        project = None
        target = root / "keep"
        put(target, "work/notes.md", "the only copy\n")
    else:
        project, target, _ = prepared(root)
    link = links(target, root / "alias")
    before = tree_bytes(target)
    assert before

    assert lib().remove(link) is False
    assert lib().remove(str(link) + "/") is False
    assert lib().remove(str(link) + os.sep) is False

    assert target.is_dir()
    assert tree_bytes(target) == before
    assert link_points_somewhere(link)
    if project:
        assert target.resolve() in worktrees(project)


@pytest.mark.parametrize("closing", ["finish", "discard"])
def test_a_link_given_as_the_run_folder_is_refused(root, links, closing):
    """Adversarial where: a link to a run folder must not end that run: no test
    run, no saved file, and the folder and its worktree entry stay."""
    project, folder, base = prepared(root)
    give_session(folder)
    link = links(folder, root / "alias")
    before = tree_bytes(folder)
    marker = script(root, "mark.py", "open('ran.txt', 'w').close()\n")
    triallib = lib()

    with pytest.raises(triallib.TrialRunError, match="is a link"):
        if closing == "finish":
            finish(root, link, base, marker)
        else:
            triallib.discard(link, base, root / "out", NAME)

    assert tree_bytes(folder) == before
    assert folder.resolve() in worktrees(project)
    assert list((root / "out").iterdir()) == []


@pytest.mark.parametrize("closing", ["finish", "discard", "remove"])
def test_a_run_folder_reached_through_a_linked_parent_is_closed(
        root, links, closing):
    """Adversarial where: only the run folder itself being a link is refused; a
    link above it, as when the folder of the runs is moved to another drive,
    must not stop the run from ending."""
    project, folder, base = prepared(root)
    give_session(folder)
    through = links(folder.parent, root / "moved-runs") / folder.name

    if closing == "finish":
        assert finish(root, through, base)["removed"] is True
    elif closing == "discard":
        assert lib().discard(through, base, root / "out", NAME) is True
    else:
        assert lib().remove(through) is True

    assert not folder.exists()
    assert worktrees(project) == [project]


@pytest.mark.parametrize("record", [
    None, "{\"installed\": ", "{\"other\": 1}", "[\"installed\"]",
    "made-by-hand"],
    ids=["gone", "cut-short", "no-installed", "not-an-object",
         "worktree-made-by-hand"])
def test_a_run_folder_with_no_record_of_its_preparation_is_refused(
        root, record):
    """Adversarial where: a record that is gone, damaged or never written must
    give the module's refusal before any test runs or any file is saved, not a
    raw file or key error."""
    if record == "made-by-hand":
        project = make_project(root)
        folder = run_folder(root)
        base = git(project, "rev-parse", "HEAD")
        git(project, "worktree", "add", "-q", "--detach", str(folder), base)
    else:
        project, folder, base = prepared(root)
        kept = Path(git(folder, "rev-parse", "--absolute-git-dir"),
                    "compass-trial.json")
        assert kept.is_file()
        if record is None:
            kept.unlink()
        else:
            kept.write_text(record, encoding="utf-8")
    give_session(folder)
    marker = script(root, "mark.py", "open('ran.txt', 'w').close()\n")
    triallib = lib()

    with pytest.raises(triallib.TrialRunError,
                       match="no record of its preparation"):
        finish(root, folder, base, marker)

    assert folder.resolve() in worktrees(project)
    assert not (folder / "ran.txt").exists()
    assert list((root / "out").iterdir()) == []


@pytest.mark.parametrize("which", ["main-file", "subagent-file"])
def test_a_session_file_that_vanishes_during_finish_is_a_refusal(
        root, monkeypatch, which):
    """Adversarial where: a session file listed and then gone before it is read
    belongs to a running session, so the finish must refuse and leave the run,
    not raise a `FileNotFoundError`."""
    project, folder, base = prepared(root)
    main = give_session(folder)
    side = session_file(subagent_path(session_dir(folder)),
                        request(folder, "m2"))
    gone = main if which == "main-file" else side
    listed = Path.is_file

    def listed_then_gone(path):
        found = listed(path)
        if found and path.name == gone.name:
            os.remove(path)
        return found

    monkeypatch.setattr(Path, "is_file", listed_then_gone)
    triallib = lib()

    with pytest.raises(triallib.TrialRunError,
                       match="close the Claude Code session"):
        finish(root, folder, base)

    assert not gone.exists()
    assert folder.resolve() in worktrees(project)
    assert list((root / "out").iterdir()) == []


# ----- the kept result

def kept_result(root):
    return root / "out" / (NAME + ".result.json")


def test_the_result_is_on_disk_before_the_run_folder_is_removed(
        root, monkeypatch):
    """Adversarial where: the process ends while the folder is being removed,
    after the tests ran, and nothing holds the result."""
    project, folder, base = prepared(root)
    give_session(folder)
    triallib = lib()

    def process_ends(path):
        raise KeyboardInterrupt

    monkeypatch.setattr(triallib, "remove", process_ends)
    with pytest.raises(KeyboardInterrupt):
        finish(root, folder, base)

    kept = read_json(kept_result(root))
    assert kept["arm_check"] == "ok" and kept["removed"] is False
    assert kept["tests"]["exit"] == 0
    assert kept["reading"]["totals"]["requests"] == 1
    assert (kept["patch"], kept["output"], kept["compass_changed"]) == (
        NAME + ".patch", NAME + ".tests.txt", False)


def test_the_kept_result_is_what_finish_returns_before_the_removal(root):
    """Adversarial where: the file on disk and the returned result differ, so
    a run recorded from the file is not the run that was measured."""
    _, folder, base = prepared(root)
    give_session(folder)

    result = finish(root, folder, base)

    assert result["removed"] is True
    assert read_json(kept_result(root)) == dict(result, removed=False)


def test_a_result_that_cannot_be_kept_leaves_the_run_folder(root):
    """Adversarial where: the folder is removed although nothing holds the
    result on disk, so the run cannot be finished again."""
    project, folder, base = prepared(root)
    give_session(folder)
    kept_result(root).mkdir()
    triallib = lib()

    with pytest.raises(triallib.TrialRunError, match="cannot be kept"):
        finish(root, folder, base)

    assert folder.resolve() in worktrees(project)
    assert [path.name for path in (root / "out").iterdir()
            if path.name.endswith(".tmp")] == []


# ----- a locked worktree entry

@pytest.mark.parametrize("releasing", ["prune_worktree", "remove"])
def test_a_locked_entry_of_a_deleted_run_folder_is_released(root, releasing):
    """Adversarial where: a `git worktree add` that was killed leaves the entry
    locked, prune passes over it, and git refuses the path ever after."""
    project, folder, _ = prepared(root)
    git(project, "worktree", "lock", str(folder))
    shutil.rmtree(folder)
    assert folder.resolve() in worktrees(project)

    if releasing == "remove":
        assert lib().remove(folder) is True
    else:
        assert lib().prune_worktree(project, folder) is True

    assert worktrees(project) == [project]


def test_releasing_one_run_folder_leaves_another_locked_worktree_alone(root):
    """Adversarial where: every locked entry of the project is unlocked, so a
    worktree the person locked on an absent drive is lost from the list."""
    project, folder, _ = prepared(root)
    other = root / "theirs"
    git(project, "worktree", "add", "-q", "--detach", str(other))
    git(project, "worktree", "lock", str(other))
    shutil.rmtree(other)
    shutil.rmtree(folder)

    assert lib().prune_worktree(project, folder) is True

    assert worktrees(project) == [project, other.resolve()]


# ----- long paths

def path_of_length(root, length):
    """A path below `root` of exactly `length` characters."""
    spare = length - len(str(root))
    assert spare > 1, "the temporary folder is too long for this test"
    names = []
    while spare > 42:
        names.append("d" * 40)
        spare -= 41
    names.append("d" * (spare - 1))
    found = root.joinpath(*names)
    assert len(str(found)) == length
    return found


@pytest.mark.parametrize("length", [150, 180])
def test_a_long_project_path_prepares_and_finishes_every_slot_of_a_trial(
        root, length):
    """Adversarial where: the run folder or its session folder repeats the
    project's path, so git refuses the folder, first for a run without Compass
    as its name is the longest, or the run's own sessions are not found."""
    parent = path_of_length(root, length - len("/project"))
    parent.mkdir(parents=True)
    project = make_project(parent)
    assert len(str(project)) == length
    start = git(project, "rev-parse", "HEAD")
    trial_id = trials.new(project)
    trials.add_task(project, trial_id, "task", "prompt", "test", start)

    for slot, arm in trials.SLOTS:
        run = trials.next_run(trials.load(project, trial_id))
        assert (run["slot"], run["arm"]) == (slot, arm)
        folder = (trials.folder(project, trial_id) / "runs"
                  / trials.run_name(run))
        base = lib().prepare(project, folder, start, arm)
        trials.open_run(project, trial_id, run, folder, base)
        give_session(folder, compass=arm == "with")
        result = finish(root, folder, base, arm=arm)
        assert result["arm_check"] == "ok"
        assert result["reading"]["totals"]["requests"] == 1
        assert result["removed"] is True
        trials.record_run(project, trial_id, result)

    assert trials.next_run(trials.load(project, trial_id)) is None
    assert worktrees(project) == [project]


AT_LIMIT = [("with", "t1-with-1-a1", 182), ("without", "t99-without-1-a99", 182),
            ("without", "n" * 30, 169)]


@pytest.mark.parametrize("arm,name,parent", AT_LIMIT)
def test_a_run_folder_at_the_length_limit_is_prepared(root, arm, name, parent):
    """Adversarial where: the limit refuses the longest folder it allows, or a
    name longer than any run name is counted at the usual length."""
    project = make_project(root, install=False)
    folder = path_of_length(root, parent) / name
    lib().prepare(project, folder, git(project, "rev-parse", "HEAD"), arm)
    assert (folder / "src/app.py").is_file()


@pytest.mark.parametrize("arm,name,parent", AT_LIMIT)
def test_a_run_folder_past_the_length_limit_is_refused_before_any_git_call(
        root, monkeypatch, arm, name, parent):
    """Adversarial where: an early run of a trial is prepared although a later
    one, with a longer name, cannot be, or the refusal comes from git as a
    half-made folder."""
    project = make_project(root, install=False)
    folder = path_of_length(root, parent + 1) / name
    triallib = lib()

    def no_process(*args, **kwargs):
        raise AssertionError("a process was started: %r" % (args,))

    with monkeypatch.context() as refused:
        refused.setattr(subprocess, "run", no_process)
        with pytest.raises(triallib.TrialRunError, match="too long"):
            triallib.prepare(project, folder, "HEAD", arm)
    assert not folder.exists()
    assert worktrees(project) == [project]


@pytest.mark.parametrize("closing", ["discard", "remove"])
def test_a_run_folder_deleted_by_hand_leaves_no_worktree_entry(root, closing):
    """Adversarial where: with the folder gone, nothing names the repository
    it belonged to, so `git worktree list` keeps naming it."""
    project, folder, base = prepared(root)
    shutil.rmtree(folder)
    assert folder.resolve() in worktrees(project)

    if closing == "discard":
        assert lib().discard(folder, base, root / "out", NAME) is True
    else:
        assert lib().remove(folder) is True

    assert worktrees(project) == [project]
    assert list((root / "home" / "trial-worktrees").iterdir()) == []


def test_a_removed_run_folder_leaves_no_record_of_its_repository(root):
    """Adversarial where: every run adds a file to Compass home that stays."""
    _, folder, _ = prepared(root)
    assert len(list((root / "home" / "trial-worktrees").iterdir())) == 1
    assert lib().remove(folder) is True
    assert list((root / "home" / "trial-worktrees").iterdir()) == []
