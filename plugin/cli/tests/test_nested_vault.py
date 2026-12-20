"""A vault that is a git repository of its own, nested in the project.

Every test builds a temporary project repository that ignores `.compass/`
and a second repository inside it holding the vault. Git asked from the
project root cannot see a vault file, so each site that resolves the
repository from the project root answers wrongly: a record reads as not
committed, a dirty document reads as clean, a move leaves no history.

Adversarial theme: a vault document with uncommitted edits must never be
rewritten by `drift --apply`, because the project repository reports nothing
about it.
"""

import os
import subprocess
from pathlib import Path

import pytest

import decklib
import driftlib
import repolib
from commands import conventions, promote, session_state


def _git(folder, *args, when=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    if when:
        env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True,
                          env=env)
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout.decode().strip()


def _commit(folder, message, when=None):
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", message, when=when)
    return _git(folder, "rev-parse", "HEAD")


@pytest.fixture
def project(tmp_path):
    """A project repository ignoring `.compass/`, and the nested vault
    repository; returns `(project, vault)`."""
    root = tmp_path / "proj"
    vault = root / ".compass"
    (vault / "specs").mkdir(parents=True)
    _git(root, "init", "-q")
    (root / ".gitignore").write_text(".compass/\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    _commit(root, "code", when="2020-01-01T00:00:00Z")
    _git(vault, "init", "-q")
    return root, vault


def _shifted_citation(project):
    """A vault document citing `src/a.py:3`, committed in the vault, and a
    later project commit that moves the cited line to 4."""
    root, vault = project
    doc = vault / "specs" / "s.md"
    doc.write_text("# S\n\nSee `src/a.py:3`.\n", encoding="utf-8")
    _commit(vault, "doc", when="2020-01-02T00:00:00Z")
    (root / "src" / "a.py").write_text("zero\none\ntwo\nthree\nfour\n", encoding="utf-8")
    _commit(root, "shift", when="2020-01-03T00:00:00Z")
    return doc


def test_locate_names_the_nested_repository(project):
    root, vault = project
    top, rel = repolib.locate(vault / "specs" / "s.md")
    assert os.path.realpath(top) == os.path.realpath(vault)
    assert rel == "specs/s.md"
    assert repolib.locate(root.parent / "nowhere" / "x.md") is None


def test_apply_rewrites_a_clean_vault_citation(project):
    root, vault = project
    doc = _shifted_citation(project)
    records = driftlib.scan_refs(root, vault)
    assert [r["class"] for r in records] == ["shifted"]
    applied, skipped = driftlib.apply_fixes(root, records)
    assert skipped == []
    assert len(applied) == 1
    assert "`src/a.py:4`" in doc.read_text(encoding="utf-8")


def test_apply_leaves_a_vault_document_with_uncommitted_edits(project):
    root, vault = project
    doc = _shifted_citation(project)
    records = driftlib.scan_refs(root, vault)
    edited = "# S\n\nSee `src/a.py:3`.\n\nUnsaved thought.\n"
    doc.write_text(edited, encoding="utf-8")
    applied, skipped = driftlib.apply_fixes(root, records)
    assert applied == []
    assert [item["reason"] for item in skipped] == ["uncommitted changes"]
    assert doc.read_text(encoding="utf-8") == edited


def test_dirty_documents_sees_a_nested_vault_edit(project):
    root, vault = project
    doc = _shifted_citation(project)
    rel = ".compass/specs/s.md"
    assert driftlib._dirty_documents(str(root), [rel]) == set()
    doc.write_text(doc.read_text(encoding="utf-8") + "x\n", encoding="utf-8")
    assert driftlib._dirty_documents(str(root), [rel]) == {rel}


def test_dirty_documents_fails_closed_outside_any_repository(tmp_path):
    (tmp_path / "d.md").write_text("x\n", encoding="utf-8")
    assert driftlib._dirty_documents(str(tmp_path), ["d.md"]) is None


def test_record_commit_is_the_vault_commit(project):
    root, vault = project
    record = vault / "specs" / "r.md"
    record.write_text("# R\n", encoding="utf-8")
    sha = _commit(vault, "record")
    assert decklib._record_commit(root, ".compass/specs/r.md") == sha
    record.write_text("# R\nmore\n", encoding="utf-8")
    with pytest.raises(decklib.DeckError, match="not committed"):
        decklib._record_commit(root, ".compass/specs/r.md")


def test_record_lines_and_commit_check_read_the_vault_repository(project):
    root, vault = project
    (vault / "specs" / "r.md").write_text("alpha\nbeta\n", encoding="utf-8")
    sha = _commit(vault, "record")
    assert decklib._verified_commit(root, ".compass/specs/r.md", sha, "x") == sha
    assert decklib._record_lines_at(root, sha, ".compass/specs/r.md") == ["alpha", "beta"]
    with pytest.raises(decklib.DeckError):
        decklib._verified_commit(root, "src/a.py", sha, "x")


def test_project_root_steps_out_of_a_vault_repository(project, monkeypatch):
    root, vault = project
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(vault / "specs")
    assert os.path.realpath(decklib._project_root()) == os.path.realpath(root)


def test_git_mv_moves_inside_the_vault_repository(project):
    root, vault = project
    (vault / "specs" / "old.md").write_text("# O\n", encoding="utf-8")
    _commit(vault, "old")
    assert promote.git_mv(root, Path(".compass/specs/old.md"), Path(".compass/specs/new.md"))
    assert "R" in _git(vault, "status", "--short").split()[0]
    assert (vault / "specs" / "new.md").is_file()


def test_session_state_reads_tasks_from_a_vault_commit(project):
    root, vault = project
    (vault / "active.md").write_text("- [ ] TASK-001 first\n", encoding="utf-8")
    sha = _commit(vault, "active")
    (vault / "active.md").write_text("- [ ] TASK-002 second\n", encoding="utf-8")
    assert session_state._open_tasks(root, sha) == ["- [ ] TASK-001 first"]
    assert session_state._resolve_commit(root, sha[:8]) == sha


def test_conventions_list_vault_files_of_a_nested_repository(project):
    root, vault = project
    (vault / "specs" / "s.md").write_text("# S\n", encoding="utf-8")
    base = _git(root, "rev-parse", "HEAD")
    paths, error = conventions._changed_files(root, base)
    assert error is None
    assert ".compass/specs/s.md" in paths


def test_guard_hook_in_a_nested_vault_runs_the_enclosing_projects_script(project):
    from compassapi import privacy

    root, vault = project
    script = root / "plugin" / "cli" / "compassapi" / "privacy.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import sys, pathlib\n"
        "open(pathlib.Path(sys.argv[0]).with_name('ran.txt'), 'a').write(sys.argv[1] + '\\n')\n",
        encoding="utf-8")
    assert privacy.install_hooks(str(vault))["pre-commit"] == "installed"
    (vault / "note.md").write_text("# N\n", encoding="utf-8")
    _commit(vault, "note")
    ran = (script.parent / "ran.txt").read_text(encoding="utf-8").split()
    assert ran == ["pre-commit", "commit-msg"]


def test_tracked_hooks_of_the_code_repository_carry_the_guard_block():
    from compassapi import privacy

    hooks = Path(__file__).resolve().parents[3] / ".githooks"
    for name in ("pre-commit", "commit-msg", "pre-push"):
        text = (hooks / name).read_text(encoding="utf-8")
        assert privacy._has_block(text), name


def test_pre_commit_hook_skips_when_the_vault_sensor_is_absent(tmp_path):
    hook = Path(__file__).resolve().parents[3] / ".githooks" / "pre-commit"
    repo = tmp_path / "clone"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "f.txt").write_text("x\n", encoding="utf-8")
    _git(repo, "add", "-A")
    done = subprocess.run(["sh", str(hook)], cwd=str(repo), capture_output=True)
    assert done.returncode == 0, done.stderr.decode()
