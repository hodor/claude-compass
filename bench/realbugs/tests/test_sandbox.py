"""Tests for sandbox.py: blind copies, the byte-for-byte proof and discards.

Adversarial themes: a copy that fetched anything past the pre-fix commit leaks
the fix into `git log --all`; a proof that trusts `git status` misses bytes
changed inside ignored paths; a manifest that hashes `.git` fails every run,
because git rewrites its index on ordinary status calls; a startup sweep that
deletes without the Windows read-only handler dies on git object files; a
discard that skips the marked-root check can delete a folder it does not own.

Module contract the tests pin:

sandbox.py
    MARKER            the marker file whose presence makes a folder a marked root
    PROGRESS_FILE     per-copy progress file, one JSON object per line; a copy
                      with at least one line is live
    Refused           raised when an operation is refused before touching the disk
    Touched           raised when the untouched proof finds differences; str(exc)
                      names each changed file by its path relative to the copy

    prepare(pool_path, bug_id, root) -> Prepared
        reads the JSONL pool, clones the row's repository single-branch at the
        pre-fix commit under `root`, and writes the fix and test patches into a
        separate grading copy; refuses a root inside any git work tree, a root
        with a memory file (CLAUDE.md, CLAUDE.local.md) in or above it, and a
        bug id the pool does not carry
        Prepared.agent_copy / Prepared.grading_copy: Paths, both direct children
        of `root`; the grading copy holds fix.patch and test.patch with the
        row's patch texts

    record_manifest(copy) -> Path       per-file manifest of every worktree file,
                                        ignored paths included, .git excluded
    prove_untouched(copy, manifest)     raises Touched on any byte difference
    cleanup_orphans(root)               deletes every direct-child copy (a folder
                                        with a .git directory) that has no live
                                        progress entry, keeps live copies and
                                        folders that are not copies, refuses a
                                        root with no marker
    discard(path, *, root=None)         resolves the real path, then deletes it
                                        only when it is a direct child of a
                                        marked root (and of `root` when given);
                                        refuses anything else before touching
                                        the disk

pool row fields the tests write: issue_id, repository (a local path),
pre_fix_commit, fix_patch, test_patch.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REALBUGS_DIR = TESTS_DIR.parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import sandbox

FIX_SENTINEL = "fix-sentinel-472-do-not-leak"
FIX_PATCH_TEXT = "fix-patch-sentinel-472"
TEST_PATCH_TEXT = "test-patch-sentinel-472"
INITIAL_APP = "def f():\n    return 1\n"
PRE_FIX_APP = "def f():\n    return 0\n"
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md")


def git(cwd, *args):
    """Run git in `cwd` with a fixed identity; return stripped stdout."""
    command = [
        "git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid",
        "-c", "commit.gpgsign=false", *args,
    ]
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def same(left, right):
    return os.path.normcase(os.path.realpath(str(left))) == os.path.normcase(os.path.realpath(str(right)))


def inside_git_work_tree(path):
    done = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
        capture_output=True, text=True,
    )
    return done.returncode == 0 and done.stdout.strip() == "true"


def memory_file_above(path):
    """The first memory file in `path` or any folder above it, or None."""
    here = Path(os.path.abspath(path))
    for folder in (here, *here.parents):
        for name in MEMORY_FILES:
            if (folder / name).exists():
                return folder / name
    return None


def require_clean_temp(tmp_path):
    """Skip when the temporary base itself would trip the checks under test."""
    if inside_git_work_tree(tmp_path):
        pytest.skip("the temporary folder is inside a git work tree")
    found = memory_file_above(tmp_path)
    if found is not None:
        pytest.skip("a memory file sits above the temporary folder: %s" % found)


def build_source_repo(root, *, fix_on_second_branch=False):
    """A committed repository with a pre-fix commit and a later fix commit.

    The fix commit adds FIX_SENTINEL to src/app.py; it sits either on the main
    branch as a descendant of the pre-fix commit, or on a second branch.
    """
    repo = root / "source-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text(INITIAL_APP, encoding="utf-8")
    (repo / "README.md").write_text("fixture\n", encoding="utf-8")
    (repo / ".gitignore").write_text("cache/\n", encoding="utf-8")
    git(repo, "init", "-q")
    main_branch = git(repo, "symbolic-ref", "--short", "HEAD")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "initial")
    (repo / "src" / "app.py").write_text(PRE_FIX_APP, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "pre-fix: the bug lives here")
    pre_sha = git(repo, "rev-parse", "HEAD")
    if fix_on_second_branch:
        git(repo, "checkout", "-q", "-b", "fixup", pre_sha)
    (repo / "src" / "app.py").write_text(PRE_FIX_APP + FIX_SENTINEL + "\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "fix: repair the bug")
    fix_sha = git(repo, "rev-parse", "HEAD")
    if fix_on_second_branch:
        git(repo, "checkout", "-q", main_branch)
    return repo, pre_sha, fix_sha


def write_pool(pool_path, repo, pre_sha, bug_id="bug-1"):
    """A one-row JSONL pool for the fixture repository."""
    rows = [{
        "issue_id": bug_id,
        "repository": str(repo),
        "pre_fix_commit": pre_sha,
        "fix_patch": FIX_PATCH_TEXT + "\n",
        "test_patch": TEST_PATCH_TEXT + "\n",
    }]
    pool_path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return pool_path


def marked_root(tmp_path, name="root"):
    """A folder under the temporary base carrying the sandbox marker."""
    root = tmp_path / name
    root.mkdir(parents=True)
    (root / sandbox.MARKER).write_text("marked realbugs root\n", encoding="utf-8")
    return root


def worktree_text(root):
    """The joined text of every file under `root`, `.git` excluded."""
    parts = []
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and ".git" not in path.parts:
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "".join(parts)


def make_copy(root, name):
    """A copy folder with its own git repository, as a killed run would leave."""
    copy = root / name
    (copy / "src").mkdir(parents=True)
    (copy / "src" / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    git(copy, "init", "-q")
    return copy


def make_dir_link(link, target):
    """Create a directory link at `link` pointing at `target`; skip when the
    platform offers no way to create one."""
    if hasattr(os, "symlink"):
        try:
            os.symlink(str(target), str(link), target_is_directory=True)
            return
        except OSError:
            pass
    if sys.platform == "win32":
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True,
        )
        if done.returncode == 0:
            return
    pytest.skip("no way to create a directory link on this platform")


def names(message, relative):
    """The message names the file in either path spelling."""
    return (relative.as_posix() in message) or (str(relative) in message)


@pytest.mark.parametrize(
    "fix_on_second_branch",
    [False, True],
    ids=["fix-descendant-of-the-pre-fix-commit", "fix-on-a-second-branch"],
)
def test_agent_copy_is_a_single_branch_clone_at_the_pre_fix_commit_without_the_fix(tmp_path, fix_on_second_branch):
    """Adversarial where: a clone that fetched the branch past the pre-fix
    commit, or a second branch, leaves the fix reachable in `git log --all`,
    and the measured agent reads the fix from its own working directory."""
    require_clean_temp(tmp_path)
    repo, pre_sha, fix_sha = build_source_repo(tmp_path, fix_on_second_branch=fix_on_second_branch)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)

    prepared = sandbox.prepare(str(pool), "bug-1", root)

    copy = prepared.agent_copy
    assert same(copy.parent, root)
    assert (copy / ".git").is_dir()
    assert fix_sha not in git(copy, "log", "--all", "--format=%H")
    assert FIX_SENTINEL not in worktree_text(copy)
    assert (copy / "src" / "app.py").read_text(encoding="utf-8") == PRE_FIX_APP


def test_grading_copy_holds_the_fix_and_test_patches_and_the_agent_copy_never_sees_them(tmp_path):
    """Adversarial where: the fix and test patches shipped into the agent copy
    tell the measured agent the answer; the grading copy must hold them while
    the agent copy stays blind."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)

    prepared = sandbox.prepare(str(pool), "bug-1", root)

    assert same(prepared.grading_copy.parent, root)
    assert not same(prepared.grading_copy, prepared.agent_copy)
    assert (prepared.grading_copy / "fix.patch").read_text(encoding="utf-8") == FIX_PATCH_TEXT + "\n"
    assert (prepared.grading_copy / "test.patch").read_text(encoding="utf-8") == TEST_PATCH_TEXT + "\n"
    assert FIX_PATCH_TEXT not in worktree_text(prepared.agent_copy)
    assert TEST_PATCH_TEXT not in worktree_text(prepared.agent_copy)


@pytest.mark.parametrize(
    "root_builder",
    ["the-work-tree-itself", "a-folder-inside-a-work-tree"],
)
def test_prepare_refuses_a_destination_inside_any_git_work_tree(tmp_path, root_builder):
    """Adversarial where: a copy planted inside a repository means agent writes
    to the copy are writes to that repository; the refusal must cover the work
    tree itself and any folder inside it."""
    repo, pre_sha, _ = build_source_repo(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    if root_builder == "the-work-tree-itself":
        root = repo
    else:
        root = repo / "nested" / "marked"
        root.mkdir(parents=True)
    before = sorted(p.name for p in root.iterdir())

    with pytest.raises(sandbox.Refused):
        sandbox.prepare(str(pool), "bug-1", root)

    assert sorted(p.name for p in root.iterdir()) == before


@pytest.mark.parametrize(
    "name,place",
    [
        ("CLAUDE.md", "the-root"),
        ("CLAUDE.md", "the-parent"),
        ("CLAUDE.md", "two-levels-up"),
        ("CLAUDE.local.md", "the-root"),
    ],
    ids=["claude-md-in-the-root", "claude-md-in-the-parent", "claude-md-two-levels-up",
         "claude-local-md-in-the-root"],
)
def test_prepare_refuses_a_root_with_a_memory_file_in_or_above_it(tmp_path, name, place):
    """Adversarial where: a memory file in the root or any ancestor loads into
    every measured session below it; the refusal must reach the farthest
    ancestor and every memory file name, not only the immediate parent."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    root = tmp_path / "x" / "y" / "marked"
    root.mkdir(parents=True)
    holder = {"the-root": root, "the-parent": root.parent, "two-levels-up": root.parent.parent}[place]
    memory = holder / name
    memory.write_text("memory\n", encoding="utf-8")

    with pytest.raises(sandbox.Refused) as caught:
        sandbox.prepare(str(pool), "bug-1", root)

    assert str(memory) in str(caught.value)
    assert not any(p.is_dir() for p in root.iterdir())


def test_prepare_refuses_an_unknown_bug_id(tmp_path):
    """Adversarial where: a typo in the bug id would silently prepare the wrong
    bug, or nothing, and the run would measure garbage as if it were the
    subject; the id must be in the pool or the call is refused."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha, bug_id="bug-1")

    with pytest.raises(sandbox.Refused):
        sandbox.prepare(str(pool), "bug-404", root)

    assert not any(p.is_dir() for p in root.iterdir())


@pytest.mark.parametrize(
    "tamper",
    ["tracked-byte-flip", "ignored-byte-flip", "added-file", "deleted-file"],
)
def test_proof_fails_on_any_byte_difference_and_names_the_file(tmp_path, tamper):
    """Adversarial where: a proof that trusts `git status`, or that compares
    only tracked files, or only file sizes, misses a touched copy; every
    difference between the manifest and the tree must fail the run and name
    the file."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    copy = sandbox.prepare(str(pool), "bug-1", root).agent_copy

    if tamper == "ignored-byte-flip":
        (copy / "cache").mkdir()
        (copy / "cache" / "ignored.bin").write_text("original\n", encoding="utf-8")
    manifest = sandbox.record_manifest(copy)

    if tamper == "tracked-byte-flip":
        app = copy / "src" / "app.py"
        app.write_bytes(app.read_bytes()[:-1] + b"X")
        changed = Path("src") / "app.py"
    elif tamper == "ignored-byte-flip":
        assert git(copy, "status", "--porcelain") == ""
        (copy / "cache" / "ignored.bin").write_bytes(b"originax\n")
        assert git(copy, "status", "--porcelain") == ""
        changed = Path("cache") / "ignored.bin"
    elif tamper == "added-file":
        (copy / "extra.txt").write_text("x\n", encoding="utf-8")
        changed = Path("extra.txt")
    else:
        (copy / "README.md").unlink()
        changed = Path("README.md")

    with pytest.raises(sandbox.Touched) as caught:
        sandbox.prove_untouched(copy, manifest)
    assert names(str(caught.value), changed)


@pytest.mark.parametrize("extra", ["none", "git-status"], ids=["untouched", "git-rewrites-its-index"])
def test_proof_passes_on_an_untouched_copy(tmp_path, extra):
    """Adversarial where: a manifest that hashes `.git` fails every run,
    because git rewrites its index on an ordinary status call; the proof must
    compare worktree files only."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    copy = sandbox.prepare(str(pool), "bug-1", root).agent_copy

    manifest = sandbox.record_manifest(copy)
    if extra == "git-status":
        assert git(copy, "status", "--porcelain") == ""
    sandbox.prove_untouched(copy, manifest)


def test_startup_deletes_copies_with_no_live_progress_entry_and_keeps_live_ones(tmp_path):
    """Adversarial where: a killed session leaves its copy behind and the next
    run measures a stale copy; the sweep must also delete copies holding git's
    read-only object files, which plain removal refuses on Windows, and it
    must not delete folders that are not copies."""
    root = marked_root(tmp_path)
    orphan = make_copy(root, "bug-orphan")
    (orphan / "vendor").mkdir()
    locked = orphan / "vendor" / "locked.bin"
    locked.write_text("locked\n", encoding="utf-8")
    os.chmod(locked, stat.S_IRUSR | stat.S_IRGRP)
    empty_entry = make_copy(root, "bug-empty-progress")
    (empty_entry / sandbox.PROGRESS_FILE).write_text("", encoding="utf-8")
    live = make_copy(root, "bug-live")
    (live / sandbox.PROGRESS_FILE).write_text(
        json.dumps({"station": "tester-pre", "run": 1}) + "\n", encoding="utf-8")
    stray = root / "notes"
    stray.mkdir()
    (stray / "notes.txt").write_text("not a copy\n", encoding="utf-8")

    sandbox.cleanup_orphans(root)

    assert not orphan.exists()
    assert not empty_entry.exists()
    assert live.exists()
    assert (live / "src" / "app.py").exists()
    assert stray.exists()
    assert (root / sandbox.MARKER).is_file()


def test_startup_refuses_a_root_that_is_not_marked(tmp_path):
    """Adversarial where: the sweep pointed at an unmarked folder would delete
    folders it does not own; only a marked root is ever swept."""
    root = tmp_path / "unmarked"
    copy = make_copy(root, "bug-1")

    with pytest.raises(sandbox.Refused):
        sandbox.cleanup_orphans(root)
    assert copy.exists()


def test_discard_deletes_a_direct_child_of_a_marked_root(tmp_path):
    """Adversarial where: a discard that cannot delete git's read-only object
    files leaves a half-deleted copy the next run measures; the marker itself
    must survive a discard of one of its children."""
    root = marked_root(tmp_path)
    copy = make_copy(root, "bug-1")
    locked = copy / "locked.bin"
    locked.write_text("locked\n", encoding="utf-8")
    os.chmod(locked, stat.S_IRUSR | stat.S_IRGRP)

    sandbox.discard(copy)

    assert not copy.exists()
    assert (root / sandbox.MARKER).is_file()


@pytest.mark.parametrize(
    "target",
    [
        "nested-inside-a-copy",
        "outside-any-marked-root",
        "child-of-an-unmarked-folder",
        "the-marked-root-itself",
        "a-copy-of-another-marked-root",
    ],
)
def test_discard_refuses_anything_but_a_direct_child_of_a_marked_root(tmp_path, target):
    """Adversarial where: a discard that checks only the parent's name, or
    skips the check for a nesting level, deletes a folder it does not own;
    every refusal must happen before anything is deleted."""
    root = marked_root(tmp_path)
    copy = make_copy(root, "bug-1")
    nested = copy / "sub"
    nested.mkdir()
    (nested / "keep.txt").write_text("nested keep\n", encoding="utf-8")
    unmarked = tmp_path / "unmarked"
    make_copy(unmarked, "bug-1")
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "bug-1").mkdir(parents=True)
    (elsewhere / "bug-1" / "keep.txt").write_text("elsewhere keep\n", encoding="utf-8")
    other_root = marked_root(tmp_path, name="other-root")
    other_copy = make_copy(other_root, "bug-1")

    path = {
        "nested-inside-a-copy": nested,
        "outside-any-marked-root": elsewhere / "bug-1",
        "child-of-an-unmarked-folder": unmarked / "bug-1",
        "the-marked-root-itself": root,
        "a-copy-of-another-marked-root": other_copy,
    }[target]
    if target == "a-copy-of-another-marked-root":
        with pytest.raises(sandbox.Refused):
            sandbox.discard(path, root=root)
    else:
        with pytest.raises(sandbox.Refused):
            sandbox.discard(path)
    assert path.exists()
    if target == "the-marked-root-itself":
        assert (root / sandbox.MARKER).is_file()


@pytest.mark.parametrize(
    "points_inside",
    [True, False],
    ids=["link-to-a-copy", "link-outside-any-marked-root"],
)
def test_discard_resolves_the_real_path_before_acting(tmp_path, points_inside):
    """Adversarial where: a link at a plausible path could carry the discard
    past the marked-root check and delete a folder the link does not own; the
    real path decides."""
    root = marked_root(tmp_path)
    copy = make_copy(root, "bug-1")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep\n", encoding="utf-8")
    target = copy if points_inside else outside
    link = tmp_path / "link"
    make_dir_link(link, target)

    if points_inside:
        sandbox.discard(link)
        assert not copy.exists()
    else:
        with pytest.raises(sandbox.Refused):
            sandbox.discard(link)
        assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep\n"


def test_proof_fails_when_a_directory_link_can_carry_writes_outside_the_copy(tmp_path):
    """Adversarial where: a directory link planted inside the copy carries a
    write to a real project file outside the copy while the proof sees
    neither the link nor the write, because the walk does not descend into
    links; the proof must fail and name the link, or a touched project file
    goes undetected."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    copy = sandbox.prepare(str(pool), "bug-1", root).agent_copy
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("project file\n", encoding="utf-8")
    make_dir_link(copy / "escape-link", outside)
    manifest = sandbox.record_manifest(copy)

    (copy / "escape-link" / "keep.txt").write_text("touched through the link\n", encoding="utf-8")
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "touched through the link\n"

    with pytest.raises(sandbox.Touched) as caught:
        sandbox.prove_untouched(copy, manifest)
    assert "escape-link" in str(caught.value)


def test_proof_covers_files_under_nested_git_directories(tmp_path):
    """Adversarial where: the exclusion matches any path component named
    .git, so a write planted under a nested .git folder passes the proof
    unseen; only the copy's own top-level .git may be excluded, and a file
    added under a nested one must fail the proof and name the file."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)
    copy = sandbox.prepare(str(pool), "bug-1", root).agent_copy
    manifest = sandbox.record_manifest(copy)

    planted = copy / "vendor" / ".git" / "planted.txt"
    planted.parent.mkdir(parents=True)
    planted.write_text("hidden write\n", encoding="utf-8")

    with pytest.raises(sandbox.Touched) as caught:
        sandbox.prove_untouched(copy, manifest)
    assert names(str(caught.value), Path("vendor") / ".git" / "planted.txt")


def test_prepare_refuses_a_pre_fix_commit_that_is_not_a_commit_hash(tmp_path):
    """Adversarial where: a pre-fix commit naming a branch is fetched as the
    branch tip, so the fix commit enters the agent copy's history and the
    measured agent reads the answer from its own working directory; a row
    whose pre-fix commit is not a full commit hash must be refused before
    anything is cloned."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    branch = git(repo, "symbolic-ref", "--short", "HEAD")
    root = marked_root(tmp_path)
    pool = tmp_path / "pool.jsonl"
    pool.write_text(
        json.dumps({
            "issue_id": "bug-1",
            "repository": str(repo),
            "pre_fix_commit": branch,
            "fix_patch": FIX_PATCH_TEXT + "\n",
            "test_patch": TEST_PATCH_TEXT + "\n",
        }) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(sandbox.Refused):
        sandbox.prepare(str(pool), "bug-1", root)
    assert not any(p.is_dir() for p in root.iterdir())


@pytest.mark.parametrize(
    "tamper",
    ["git-directory-removed", "git-directory-replaced-by-a-file"],
)
def test_startup_deletes_a_killed_sessions_copy_whose_git_directory_is_gone(tmp_path, tamper):
    """Adversarial where: a killed session whose copy lost its .git directory
    survives the sweep forever, because cleanup only recognizes folders with
    a .git directory, and the next prepare for the same bug id then refuses
    permanently; a direct child of the marked root left by a run with no live
    progress entry must be deleted even when its .git directory is gone."""
    root = marked_root(tmp_path)
    copy = make_copy(root, "bug-1")
    import shutil

    shutil.rmtree(copy / ".git")
    if tamper == "git-directory-replaced-by-a-file":
        (copy / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")

    sandbox.cleanup_orphans(root)

    assert not copy.exists()


@pytest.mark.parametrize("field", ["fix_patch", "test_patch"])
def test_prepare_refuses_a_pool_row_whose_patch_field_is_not_text(tmp_path, field):
    """Adversarial where: the row checks ask whether the patch fields are
    present but not whether they are text, so a row carrying a JSON object
    for a patch crashes prepare with an uncaught TypeError instead of the
    refusal the module contract promises; the row must be refused cleanly
    before anything is cloned."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    row = {
        "issue_id": "bug-1",
        "repository": str(repo),
        "pre_fix_commit": pre_sha,
        "fix_patch": FIX_PATCH_TEXT + "\n",
        "test_patch": TEST_PATCH_TEXT + "\n",
    }
    row[field] = {"oops": "not text"}
    pool = tmp_path / "pool.jsonl"
    pool.write_text(json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(sandbox.Refused):
        sandbox.prepare(str(pool), "bug-1", root)
    assert not any(p.is_dir() for p in root.iterdir())


def test_cli_accepts_root_after_the_verb_as_the_module_documents(tmp_path):
    """Adversarial where: the parser registers --root only on the top-level
    parser, so the documented entry point `prepare --pool P --bug B --root
    DIR` exits 2 with an unrecognized-arguments error; the shape the module
    docstring documents is the one the replay driver will call."""
    require_clean_temp(tmp_path)
    repo, pre_sha, _ = build_source_repo(tmp_path)
    root = marked_root(tmp_path)
    pool = write_pool(tmp_path / "pool.jsonl", repo, pre_sha)

    code = sandbox.main(["prepare", "--pool", str(pool), "--bug", "bug-1", "--root", str(root)])

    assert code == 0
    assert any(p.is_dir() for p in root.iterdir())


@pytest.mark.parametrize("transport", ["fetch", "bundle"])
def test_a_copy_keeps_the_commit_bytes_when_git_converts_line_endings(
    tmp_path, monkeypatch, transport,
):
    """Adversarial where: the machine's git configuration sets
    core.autocrlf=true, as Git for Windows ships it, so the copy checks
    files out with CRLF and every LF patch fails to apply. Through either
    clone path the copy's file must hold the commit's LF bytes and an LF
    patch must apply."""
    global_config = tmp_path / "gitconfig"
    global_config.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    source = tmp_path / "source"
    source.mkdir()

    def git(cwd, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=cwd, check=True, capture_output=True,
        )

    git(source, "init", "-q")
    (source / "data.txt").write_bytes(b"one\ntwo\nthree\n")
    git(source, "add", "data.txt")
    git(source, "commit", "-q", "-m", "base")
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    destination = tmp_path / "copy"
    if transport == "fetch":
        assert sandbox._clone_via_fetch(source, commit, destination)
    else:
        sandbox._clone_via_bundle(source, commit, destination)
    assert (destination / "data.txt").read_bytes() == b"one\ntwo\nthree\n", (
        "the copy converted line endings"
    )
    patch = tmp_path / "fix.patch"
    patch.write_bytes(
        b"--- a/data.txt\n+++ b/data.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"
    )
    done = subprocess.run(
        ["git", "apply", "--check", str(patch)], cwd=destination,
        capture_output=True, text=True,
    )
    assert done.returncode == 0, f"an LF patch does not apply: {done.stderr}"
