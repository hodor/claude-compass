"""Vault layouts other than a vault repository nested in a project that already
has commits: the vault inside the project's own repository, a vault repository
with no enclosing project repository, and a nested vault repository with no
commit yet.

Every site that asks git about a vault file from the file's own folder must
answer the same as it did when git was asked from the project root, where the
two are one repository, and must fail closed where HEAD does not exist.

Adversarial theme: a rewrite, a move or a commit lookup must never act on a
vault document that git cannot vouch for.
"""

import os
import subprocess
from pathlib import Path

import pytest

import decklib
import driftlib
from commands import conventions, promote, session_state
from commands.session_state import UsageError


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


def _same(first, second):
    return os.path.realpath(first) == os.path.realpath(second)


def _project(tmp_path, ignore_vault):
    """A project repository with `src/a.py` committed at 2020-01-01 and an empty
    `.compass/specs`; `.compass/` is ignored when `ignore_vault`."""
    root = tmp_path / "proj"
    (root / ".compass" / "specs").mkdir(parents=True)
    (root / "src").mkdir()
    _git(root, "init", "-q")
    if ignore_vault:
        (root / ".gitignore").write_text(".compass/\n", encoding="utf-8")
    (root / "src" / "a.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    _commit(root, "code", when="2020-01-01T00:00:00Z")
    return root


@pytest.fixture
def same_repo(tmp_path):
    """The vault is tracked by the project's own repository."""
    root = _project(tmp_path, ignore_vault=False)
    return root, root / ".compass"


@pytest.fixture
def vault_only(tmp_path):
    """No project repository; the vault is a repository of its own."""
    root = tmp_path / "proj"
    vault = root / ".compass"
    (vault / "specs").mkdir(parents=True)
    _git(vault, "init", "-q")
    return root, vault


@pytest.fixture
def fresh_nested(tmp_path):
    """A nested vault repository that has no commit yet."""
    root = _project(tmp_path, ignore_vault=True)
    vault = root / ".compass"
    _git(vault, "init", "-q")
    return root, vault


def _cite_and_shift(root, vault, doc_when, shift_when):
    """A vault document citing `src/a.py:3` committed in the vault at
    `doc_when`, and a project commit at `shift_when` moving that line to 4."""
    doc = vault / "specs" / "s.md"
    doc.write_text("# S\n\nSee `src/a.py:3`.\n", encoding="utf-8")
    shared = _same(_git(vault, "rev-parse", "--show-toplevel"), root)
    _commit(root if shared else vault, "doc", when=doc_when)
    (root / "src" / "a.py").write_text("zero\none\ntwo\nthree\nfour\n",
                                       encoding="utf-8")
    _commit(root, "shift", when=shift_when or "2020-01-03T00:00:00Z")
    return doc


def test_same_repository_vault_record_lookups_agree_with_the_project_repository(same_repo):
    """Adversarial where: resolving the record's repository from its own folder
    must not change the answer when vault and project share one repository:
    the commit is the project's, a dirty record is refused, a foreign hash is
    refused."""
    root, vault = same_repo
    record = vault / "specs" / "r.md"
    record.write_text("alpha\nbeta\n", encoding="utf-8")
    sha = _commit(root, "record")
    relative = ".compass/specs/r.md"
    assert decklib._record_commit(root, relative) == sha
    assert decklib._verified_commit(root, relative, sha, "x") == sha
    assert decklib._record_lines_at(root, sha, relative) == ["alpha", "beta"]
    record.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    with pytest.raises(decklib.DeckError, match="not committed"):
        decklib._record_commit(root, relative)
    with pytest.raises(decklib.DeckError, match="not in this repository"):
        decklib._verified_commit(root, relative, "0" * 40, "x")


@pytest.mark.parametrize("layout", ["same_repo", "project_without_repository"])
def test_project_root_from_inside_the_vault_is_the_project_folder(
        layout, request, monkeypatch):
    """Adversarial where: the vault-repository step-out must not fire when the
    git top is the project itself (name is not `.compass`), and must land on
    the project folder when only the vault is a repository."""
    root, vault = request.getfixturevalue(
        "same_repo" if layout == "same_repo" else "vault_only")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(vault / "specs")
    assert _same(decklib._project_root(), root)


def test_vault_repository_without_a_project_repository_answers_record_commit(vault_only):
    """Adversarial where: with no project repository at all, a record lookup
    must come from the vault repository and not report 'not in a git
    repository'."""
    root, vault = vault_only
    (vault / "specs" / "r.md").write_text("# R\n", encoding="utf-8")
    sha = _commit(vault, "record")
    assert decklib._record_commit(root, ".compass/specs/r.md") == sha


def test_apply_rewrites_a_clean_citation_and_spares_a_dirty_one_in_one_repository(
        same_repo):
    """Adversarial where: a vault document tracked by the project's own
    repository must still be rewritten when clean and skipped when it has
    uncommitted edits; the per-document repository lookup must not read
    every document as dirty or as clean."""
    root, vault = same_repo
    doc = _cite_and_shift(root, vault, "2020-01-02T00:00:00Z", None)
    records = driftlib.scan_refs(root, vault)
    assert [r["class"] for r in records] == ["shifted"]
    edited = doc.read_text(encoding="utf-8") + "\nUnsaved.\n"
    doc.write_text(edited, encoding="utf-8")
    applied, skipped = driftlib.apply_fixes(root, records)
    assert applied == []
    assert [item["reason"] for item in skipped] == ["uncommitted changes"]
    assert doc.read_text(encoding="utf-8") == edited
    _git(root, "checkout", "--", ".compass/specs/s.md")
    applied, skipped = driftlib.apply_fixes(root, records)
    assert skipped == [] and len(applied) == 1
    assert "`src/a.py:4`" in doc.read_text(encoding="utf-8")


def test_dirty_documents_keeps_each_repository_to_its_own_files(tmp_path):
    """Adversarial where: a project document and a vault document whose names
    are equal inside their own repositories (`specs/s.md` and
    `.compass/specs/s.md`) must not make one repository's edit mark the
    other's document dirty."""
    root = _project(tmp_path, ignore_vault=True)
    vault = root / ".compass"
    (root / "specs").mkdir()
    (root / "specs" / "s.md").write_text("project\n", encoding="utf-8")
    _commit(root, "project doc")
    _git(vault, "init", "-q")
    (vault / "specs" / "s.md").write_text("vault\n", encoding="utf-8")
    _commit(vault, "vault doc")
    both = ["specs/s.md", ".compass/specs/s.md"]
    assert driftlib._dirty_documents(str(root), both) == set()
    (vault / "specs" / "s.md").write_text("vault edited\n", encoding="utf-8")
    assert driftlib._dirty_documents(str(root), both) == {".compass/specs/s.md"}
    _git(vault, "checkout", "--", "specs/s.md")
    (root / "specs" / "s.md").write_text("project edited\n", encoding="utf-8")
    assert driftlib._dirty_documents(str(root), both) == {"specs/s.md"}


@pytest.mark.parametrize("name,shift_when,expected", [
    ("project commit in the same second as the vault commit",
     "2020-01-02T00:00:00Z", "unchanged"),
    ("project commit one second after the vault commit",
     "2020-01-02T00:00:01Z", "shifted"),
])
def test_base_commit_carried_from_vault_to_project_is_at_or_before_the_vault_time(
        tmp_path, name, shift_when, expected):
    """Adversarial where: the carried base is the project's last commit AT OR
    before the vault commit's time, so a project commit in the very same
    second is the base (the citation was written against it) and one a second
    later is not."""
    root = _project(tmp_path, ignore_vault=True)
    vault = root / ".compass"
    _git(vault, "init", "-q")
    _cite_and_shift(root, vault, "2020-01-02T00:00:00Z", shift_when)
    records = driftlib.scan_refs(root, vault)
    assert [r["class"] for r in records] == [expected], name


def test_vault_commit_older_than_every_project_commit_is_never_rewritten(tmp_path):
    """Adversarial where: when no project commit exists at or before the vault
    commit's time there is no base to carry; the citation must not be
    classified against HEAD's parent by accident or rewritten."""
    root = _project(tmp_path, ignore_vault=True)
    vault = root / ".compass"
    _git(vault, "init", "-q")
    doc = _cite_and_shift(root, vault, "2019-06-01T00:00:00Z",
                          "2020-01-03T00:00:00Z")
    before = doc.read_text(encoding="utf-8")
    records = driftlib.scan_refs(root, vault)
    assert "shifted" not in [r["class"] for r in records]
    driftlib.apply_fixes(root, records)
    assert doc.read_text(encoding="utf-8") == before


def test_git_mv_in_one_repository_keeps_history_and_refuses_untracked(same_repo):
    """Adversarial where: running git from the source's own folder must still
    move a tracked file with history, accept an absolute source, and return
    False for an untracked file so callers fall back to a plain rename."""
    root, vault = same_repo
    (vault / "specs" / "old.md").write_text("# O\n", encoding="utf-8")
    _commit(root, "old")
    assert promote.git_mv(root, Path(".compass/specs/old.md"),
                          Path(".compass/specs/new.md"))
    assert _git(root, "status", "--short").startswith("R")
    assert (vault / "specs" / "new.md").is_file()
    (vault / "specs" / "loose.md").write_text("# L\n", encoding="utf-8")
    assert promote.git_mv(root, vault / "specs" / "loose.md",
                          vault / "specs" / "moved.md") is False
    assert (vault / "specs" / "loose.md").is_file()
    assert promote.git_mv(root, vault / "specs" / "new.md",
                          vault / "specs" / "again.md") is True


def test_git_mv_moves_a_folder_inside_a_nested_vault_repository(tmp_path):
    """Adversarial where: the source's own folder is a folder being moved; git
    must run from its parent, not from inside the folder it renames."""
    root = _project(tmp_path, ignore_vault=True)
    vault = root / ".compass"
    _git(vault, "init", "-q")
    (vault / "unit").mkdir()
    (vault / "unit" / "index.md").write_text("# U\n", encoding="utf-8")
    _commit(vault, "unit")
    assert promote.git_mv(root, Path(".compass/unit"), Path(".compass/renamed"))
    assert (vault / "renamed" / "index.md").is_file()
    assert not (vault / "unit").exists()
    assert "renamed" in _git(vault, "status", "--short")


def test_nested_vault_without_a_commit_fails_closed_everywhere(fresh_nested):
    """Adversarial where: with no HEAD in the vault repository every lookup
    must refuse in its own error type rather than crash or act: a record is
    not committed, a hash is not in the repository, a document counts as
    unverifiable for rewrite, an untracked file is not moved with git."""
    root, vault = fresh_nested
    doc = vault / "specs" / "s.md"
    doc.write_text("# S\n\nSee `src/a.py:3`.\n", encoding="utf-8")
    relative = ".compass/specs/s.md"
    with pytest.raises(decklib.DeckError):
        decklib._record_commit(root, relative)
    with pytest.raises(decklib.DeckError):
        decklib._verified_commit(root, relative, "a" * 40, "x")
    with pytest.raises(decklib.DeckError):
        decklib._record_lines_at(root, "a" * 40, relative)
    assert driftlib._dirty_documents(str(root), [relative]) is None
    before = doc.read_text(encoding="utf-8")
    records = driftlib.scan_refs(root, vault)
    applied, _skipped = driftlib.apply_fixes(root, records)
    assert applied == []
    assert doc.read_text(encoding="utf-8") == before
    assert promote.git_mv(root, Path(relative), Path(".compass/specs/t.md")) is False
    assert doc.is_file()


def test_nested_vault_without_a_commit_still_lists_its_untracked_files(fresh_nested):
    """Adversarial where: a vault repository with no HEAD makes `git diff
    <ref>` and `git diff HEAD` both fail; the untracked listing must still
    run so the new vault file is reported and no error is returned."""
    root, vault = fresh_nested
    (vault / "specs" / "s.md").write_text("# S\n", encoding="utf-8")
    base = _git(root, "rev-parse", "HEAD")
    paths, error = conventions._changed_files(root, base)
    assert error is None
    assert paths == [".compass/specs/s.md"]


def test_same_repository_vault_files_are_listed_once(same_repo):
    """Adversarial where: when the vault shares the project's repository the
    nested-vault pass must not run, or each vault file appears twice, once
    spelled by the project and once re-prefixed."""
    root, vault = same_repo
    base = _git(root, "rev-parse", "HEAD")
    (vault / "specs" / "s.md").write_text("# S\n", encoding="utf-8")
    (root / "src" / "a.py").write_text("changed\n", encoding="utf-8")
    paths, error = conventions._changed_files(root, base)
    assert error is None
    assert sorted(paths) == [".compass/specs/s.md", "src/a.py"]


def test_session_state_refuses_a_commit_the_vault_repository_lacks(fresh_nested):
    """Adversarial where: a commit known to the project but not to the empty
    vault repository must raise the usage error naming it, and reading tasks
    at it must give no tasks, not tasks from the project repository."""
    root, vault = fresh_nested
    (vault / "active.md").write_text("- [ ] TASK-001 first\n", encoding="utf-8")
    project_commit = _git(root, "rev-parse", "HEAD")
    with pytest.raises(UsageError, match="unknown commit"):
        session_state._resolve_commit(root, project_commit)
    assert session_state._open_tasks(root, project_commit) == []


def test_session_state_reads_a_commit_of_the_shared_repository(same_repo):
    """Adversarial where: vault and project in one repository must still
    resolve a commit and read active.md at it through the vault folder's
    `./active.md` spelling."""
    root, vault = same_repo
    (vault / "active.md").write_text("- [ ] TASK-001 first\n", encoding="utf-8")
    sha = _commit(root, "active")
    (vault / "active.md").write_text("- [ ] TASK-002 second\n", encoding="utf-8")
    assert session_state._open_tasks(root, sha) == ["- [ ] TASK-001 first"]
    assert session_state._resolve_commit(root, sha[:8]) == sha
