"""Tests for the scope check and Compass's own bookkeeping.

A dispatched child runs Compass's hooks and CLI in its worktree, and those
rewrite the usage record, the capture settings, sync's indexes, the run logs
and the `tmp/` scratch folder whatever the task is. The scope check leaves
those files out of the measurement, and still fails every undeclared write
and every deletion under `.compass/` outside `tmp/`.

Adversarial themes: hook bookkeeping failing a run that wrote only its
declared file, an undeclared artifact hidden among bookkeeping, a lookalike
path (a bookkeeping name in another folder, a prefix match, a path outside
the vault) passing as bookkeeping, a deleted bookkeeping record passing, and
the scope check and sync disagreeing about what sync writes.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
import vaultlib  # noqa: E402
from commands import sync  # noqa: E402
from tests.test_dispatch_scope import (  # noqa: E402
    dispatch_args,
    header_fields,
    init_repo,
    invoke,
    make_project,
    route_rows,
    set_scope,
    work_root,  # noqa: F401  (pytest fixture)
)

HOOK_WRITES = [
    ".compass/meta/usage.yaml",
    ".compass/meta/capture.json",
    ".compass/meta/tag-index.yaml",
    ".compass/meta/lessons-catalog.yaml",
    ".compass/meta/working-set.yaml",
    ".compass/meta/installed.json",
    ".compass/meta/route-log.jsonl",
    ".compass/meta/station-log.jsonl",
    ".compass/meta/clone-log.jsonl",
    ".compass/index.md",
    ".compass/conventions/index.md",
    ".compass/tmp/capture-state.json",
    ".compass/tmp/dispatch/x/report.md",
]


def write(path, text="x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(work_root):  # noqa: F811
    """A committed repository holding a vault with existing bookkeeping."""
    root = work_root / "repo"
    write(root / "src" / "a.py")
    write(root / ".compass" / "meta" / "usage.yaml", "since: x\n")
    write(root / ".compass" / "meta" / "capture.json", "{}\n")
    write(root / ".compass" / "meta" / "models.yaml", "families: {}\n")
    write(root / ".compass" / "index.md", "# index\n")
    write(root / ".compass" / "tmp" / "old.lock", "lock\n")
    write(root / ".compass" / "specs" / "SPEC-001-x.md", "# spec\n")
    init_repo(root)
    return root


# ---------------------------------------------------------------------------
# vaultlib.is_bookkeeping: the shared list
# ---------------------------------------------------------------------------


def test_sync_reads_its_outputs_from_the_shared_list():
    """Adversarial where: sync's own outputs drift from the list the scope
    check uses, so a file sync rewrites fails a dispatched run."""
    assert sync.GENERATED_OUTPUTS is vaultlib.SYNC_OUTPUTS
    assert vaultlib.SYNC_OUTPUTS <= vaultlib.BOOKKEEPING_FILES


@pytest.mark.parametrize("rel", [
    "meta/usage.yaml", "meta/capture.json", "index.md",
    "meta\\usage.yaml", "./meta/capture.json", "tmp/a/b.log",
])
def test_bookkeeping_names_the_files_hooks_write(rel):
    assert vaultlib.is_bookkeeping(rel)


@pytest.mark.parametrize("rel", [
    "meta/models.yaml", "meta/dispatch.json", "meta/plugin.yaml",
    "specs/index.md", "research/index.md", "meta/usage.yaml.bak",
    "meta/usage.yaml/x", "tmpx/a.md", "tmp", "archive/tmp/a.md",
    "specs/meta/usage.yaml", "",
])
def test_bookkeeping_refuses_lookalikes_and_project_config(rel):
    """Adversarial where: a project's own config or an artifact passes as
    bookkeeping because its name resembles one."""
    assert not vaultlib.is_bookkeeping(rel)


# ---------------------------------------------------------------------------
# scope_check against a real worktree
# ---------------------------------------------------------------------------


def test_hook_bookkeeping_beside_a_declared_write_passes(repo):
    """Adversarial where: the hooks' own writes fail every run."""
    write(repo / "src" / "a.py", "changed\n")
    for rel in HOOK_WRITES:
        write(repo / rel, "rewritten\n")
    result = dispatchlib.scope_check(repo, "t", files=["src/a.py"])
    assert result["scope"] == "ok", result["message"]
    assert result["paths"] == ["src/a.py"]


def test_only_bookkeeping_changed_passes_an_empty_declaration(repo):
    """Adversarial where: a task that may write nothing fails because its
    session recorded usage."""
    write(repo / ".compass" / "meta" / "usage.yaml", "since: y\n")
    write(repo / ".compass" / "meta" / "capture.json", '{"a": 1}\n')
    result = dispatchlib.scope_check(repo, "t", files=[])
    assert result["scope"] == "ok", result["message"]
    assert result["paths"] == []


def test_an_undeclared_artifact_among_bookkeeping_still_fails(repo):
    """Adversarial where: an undeclared write hides among the hook files."""
    for rel in HOOK_WRITES:
        write(repo / rel, "rewritten\n")
    write(repo / ".compass" / "specs" / "SPEC-002-new.md", "# new\n")
    result = dispatchlib.scope_check(repo, "t", files=["src/a.py"])
    assert result["scope"] == "failed"
    assert result["paths"] == [".compass/specs/SPEC-002-new.md"]


@pytest.mark.parametrize("rel", [
    ".compass/meta/models.yaml",
    ".compass/specs/meta/usage.yaml",
    "meta/usage.yaml",
    "tmp/scratch.txt",
    ".compass/meta/usage.yaml.bak",
])
def test_a_lookalike_path_is_measured(repo, rel):
    """Adversarial where: project config, a bookkeeping name outside the
    vault's own folders, or a prefix match is skipped as bookkeeping."""
    write(repo / rel, "child\n")
    result = dispatchlib.scope_check(repo, "t", files=[])
    assert result["scope"] == "failed"
    assert result["paths"] == [rel]


def test_a_deleted_bookkeeping_record_fails(repo):
    """Adversarial where: a child deletes the usage record and the run
    passes because the file is bookkeeping."""
    (repo / ".compass" / "meta" / "usage.yaml").unlink()
    result = dispatchlib.scope_check(repo, "t", files=[])
    assert result["scope"] == "failed"
    assert result["paths"] == [".compass/meta/usage.yaml"]
    assert "deleted" in result["message"]


@pytest.mark.skipif(os.name != "nt", reason="Windows paths compare without case")
def test_a_vault_path_spelled_in_another_case_is_the_vault_on_windows():
    """Adversarial where: `.COMPASS/meta/usage.yaml` on a case-insensitive
    file system is measured as a project file, or its deletion is missed."""
    assert dispatchlib._is_bookkeeping_path(".COMPASS/Meta/Usage.yaml")
    assert dispatchlib._is_vault_path(".Compass/specs/SPEC-001-x.md")
    assert not dispatchlib._is_bookkeeping_path(".COMPASS/meta/models.yaml")


def test_a_removed_scratch_file_passes(repo):
    """Adversarial where: a lock released in the scratch folder counts as a
    vault deletion."""
    (repo / ".compass" / "tmp" / "old.lock").unlink()
    result = dispatchlib.scope_check(repo, "t", files=[])
    assert result["scope"] == "ok", result["message"]


# ---------------------------------------------------------------------------
# End to end through `compass dispatch`
# ---------------------------------------------------------------------------


def test_a_dispatched_builder_whose_hooks_wrote_bookkeeping_passes(
        work_root, monkeypatch):  # noqa: F811
    """Adversarial where: the run that wrote its declared file and nothing
    else of its own exits 1 because hooks recorded usage in its worktree."""
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"],
        committed=[("b.py", "old\n")])
    set_scope(monkeypatch, "WRITES", [
        "b.py", ".compass/meta/usage.yaml", ".compass/meta/capture.json",
        ".compass/meta/tag-index.yaml", ".compass/tmp/capture-state.json"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 0, err
    assert header_fields(out)[0]["scope"] == "ok"
    assert route_rows(vault)[0]["scope"] == "ok"


def test_a_dispatched_builder_with_an_undeclared_write_still_fails(
        work_root, monkeypatch):  # noqa: F811
    _root, vault, plan = make_project(
        work_root, monkeypatch,
        ["- [ ] TASK-2: a thing - complexity: M, files: [b.py]"],
        committed=[("b.py", "old\n")])
    set_scope(monkeypatch, "WRITES", [
        "b.py", ".compass/meta/usage.yaml", "c.py"])
    code, out, err = invoke(dispatch_args(plan))
    assert code == 1
    assert header_fields(out)[0]["scope"] == "failed"
    assert "'c.py'" in err
    assert "usage.yaml" not in err
