"""A project commit named where a vault commit is expected.

A vault that is a repository of its own does not know the project's commits.
`session-state --at` and a `conventions` diff range given as project commits
map each one to the vault's last commit at or before its time; a commit the
vault knows is taken as it is, and a vault sharing the project's repository
needs no mapping.

Adversarial theme: a mapping that reaches too far (the vault's uncommitted
edits, a vault commit made after the named time) or too little (a project
commit refused, a range end dropped).
"""

import os
import subprocess

import pytest

from commands import conventions, session_state
from commands.session_state import UsageError


def _git(folder, *args, when=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    if when:
        env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, env=env)
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout.decode().strip()


def _commit(folder, message, when):
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", message, when=when)
    return _git(folder, "rev-parse", "HEAD")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _day(number):
    return f"2020-01-{number:02d}T00:00:00Z"


def _project(tmp_path, nested):
    """A project repository with commits on days 1, 3 and 5 changing `src/`,
    and a vault with commits on days 2, 4 and 6 adding `specs/one.md`,
    `specs/two.md` and `specs/three.md`, `active.md` naming the day of the
    commit. The vault is a repository of its own when `nested`, else tracked
    by the project's repository. Returns
    `(root, vault, project_commits, vault_commits)`."""
    root = tmp_path / "proj"
    vault = root / ".compass"
    vault.mkdir(parents=True)
    _git(root, "init", "-q")
    if nested:
        _write(root / ".gitignore", ".compass/\n")
        _git(vault, "init", "-q")
    code, notes = [], []
    code_repo = root
    note_repo = vault if nested else root
    plan = [("code", 1), ("note", 2), ("code", 3), ("note", 4), ("code", 5), ("note", 6)]
    names = {2: "one", 4: "two", 6: "three"}
    for kind, day in plan:
        if kind == "code":
            _write(root / "src" / "a.py", f"day {day}\n")
            code.append(_commit(code_repo, f"code {day}", _day(day)))
        else:
            _write(vault / "specs" / f"{names[day]}.md", f"# {names[day]}\n")
            _write(vault / "active.md", f"- [ ] TASK-{day:03d} day {day}\n")
            notes.append(_commit(note_repo, f"note {day}", _day(day)))
    return root, vault, code, notes


@pytest.fixture
def nested(tmp_path):
    return _project(tmp_path, nested=True)


@pytest.fixture
def shared(tmp_path):
    return _project(tmp_path, nested=False)


def test_project_commit_maps_to_the_last_vault_commit_at_or_before_its_time(nested):
    """Adversarial where: the day-3 project commit lies between the vault's
    day-2 and day-4 commits; it must resolve to day 2, not to the newer day-4
    commit and not to the vault's HEAD."""
    root, vault, code, notes = nested
    assert session_state._resolve_commit(root, code[1]) == notes[0]
    assert session_state._open_tasks(root, notes[0]) == ["- [ ] TASK-002 day 2"]
    assert session_state._resolve_commit(root, code[2]) == notes[1]


def test_project_commit_made_at_the_time_of_a_vault_commit_maps_to_it(tmp_path):
    """Adversarial where: the boundary is inclusive; a project commit stamped
    the very second of a vault commit must map to that vault commit, not to the
    one before it."""
    root, vault, code, notes = _project(tmp_path, nested=True)
    _write(root / "src" / "a.py", "same second\n")
    same = _commit(root, "same second", _day(4))
    assert session_state._resolve_commit(root, same) == notes[1]


def test_vault_commit_is_taken_as_it_is(nested):
    """Adversarial where: a vault hash, full or abbreviated, must still
    resolve to itself; the project mapping applies only to a name the vault
    does not know."""
    root, vault, code, notes = nested
    assert session_state._resolve_commit(root, notes[0]) == notes[0]
    assert session_state._resolve_commit(root, notes[1][:9]) == notes[1]


def test_project_commit_older_than_every_vault_commit_is_refused(nested):
    """Adversarial where: the day-1 project commit predates the vault's first
    commit, so the vault has nothing standing for it; mapping to the vault's
    first or newest commit instead would show tasks from the wrong time."""
    root, vault, code, notes = nested
    with pytest.raises(UsageError, match="unknown commit"):
        session_state._resolve_commit(root, code[0])


@pytest.mark.parametrize("ref", ["no-such-commit", "--all", "", "0" * 40])
def test_unknown_or_option_like_names_are_refused_in_a_nested_vault(nested, ref):
    """Adversarial where: a name neither repository knows, a name that reads
    as a git option, an empty name and an all-zero hash must each give the
    usage error, never a crash or a mapped commit."""
    root, vault, code, notes = nested
    with pytest.raises(UsageError, match="unknown commit"):
        session_state._resolve_commit(root, ref)


def test_shared_repository_resolves_a_commit_to_itself(shared):
    """Adversarial where: with one repository for project and vault no time
    mapping applies, so the day-3 commit resolves to itself even though a
    vault file commit sits at day 2."""
    root, vault, code, notes = shared
    assert session_state._resolve_commit(root, code[1]) == code[1]
    assert session_state._resolve_commit(root, notes[0]) == notes[0]


def test_range_lists_vault_files_committed_between_the_mapped_ends(nested):
    """Adversarial where: `day 3..day 5` maps to the vault's day-2 and day-4
    commits, so only the day-4 file is listed: not the day-2 file already
    present at the start, not the day-6 file committed after the range."""
    root, vault, code, notes = nested
    paths, error = conventions._changed_files(root, f"{code[1]}..{code[2]}")
    assert error is None
    assert sorted(path for path in paths if path.startswith(".compass/")) == [
        ".compass/active.md", ".compass/specs/two.md"]
    assert "src/a.py" in paths


def test_range_from_before_the_vault_began_lists_everything_committed_to_the_end(nested):
    """Adversarial where: a range starting at a project commit older than any
    vault commit has no vault start; it must read from an empty vault so the
    day-2 file counts as added, rather than dropping the vault or failing."""
    root, vault, code, notes = nested
    paths, error = conventions._changed_files(root, f"{code[0]}..{code[2]}")
    assert error is None
    assert sorted(path for path in paths if path.startswith(".compass/")) == [
        ".compass/active.md", ".compass/specs/one.md", ".compass/specs/two.md"]


def test_range_ends_before_the_vault_began_lists_no_vault_file(nested):
    """Adversarial where: when the end of the range predates every vault
    commit, no vault file was committed in it; none may be listed, and the
    vault's later commits must not leak in."""
    root, vault, code, notes = nested
    paths, error = conventions._changed_files(root, f"{code[0]}..{code[0]}")
    assert error is None
    assert not [path for path in paths if path.startswith(".compass/")]


def test_range_leaves_out_the_vaults_uncommitted_edits(nested):
    """Adversarial where: an edit to a tracked vault file and a new untracked
    one are not committed changes; a range names committed changes only, so
    neither may appear, as it would under a single commit."""
    root, vault, code, notes = nested
    _write(vault / "specs" / "one.md", "# edited\n")
    _write(vault / "specs" / "draft.md", "# draft\n")
    paths, error = conventions._changed_files(root, f"{code[1]}..{code[2]}")
    assert error is None
    vault_paths = [path for path in paths if path.startswith(".compass/")]
    assert ".compass/specs/one.md" not in vault_paths
    assert ".compass/specs/draft.md" not in vault_paths


def test_range_with_an_open_end_reads_to_the_project_head(nested):
    """Adversarial where: `A..` leaves the end empty, which git reads as HEAD;
    the mapping must do the same, here the day-5 project HEAD standing for the
    vault's day-4 commit, not drop the end or map the vault's HEAD."""
    root, vault, code, notes = nested
    paths, error = conventions._changed_files(root, f"{code[1]}..")
    assert error is None
    assert sorted(path for path in paths if path.startswith(".compass/")) == [
        ".compass/active.md", ".compass/specs/two.md"]


def test_three_dot_range_maps_both_ends(nested):
    """Adversarial where: `A...B` carries three dots; a split on two dots
    would leave a stray dot on the end and refuse the ref."""
    root, vault, code, notes = nested
    paths, error = conventions._changed_files(root, f"{code[1]}...{code[2]}")
    assert error is None
    assert ".compass/specs/two.md" in paths
    assert ".compass/specs/one.md" not in paths


def test_range_in_a_shared_repository_lists_each_file_once(shared):
    """Adversarial where: with one repository the vault is read through the
    project, and the nested pass must not run: each vault file appears once
    under its project spelling."""
    root, vault, code, notes = shared
    paths, error = conventions._changed_files(root, f"{code[1]}..{code[2]}")
    assert error is None
    assert len(paths) == len(set(paths))
    assert ".compass/specs/two.md" in paths
