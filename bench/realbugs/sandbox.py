"""Blind throwaway copies for the real-bug measurement, with the untouched proof.

A marked root holds the copies. `prepare` clones one pool row's repository at
its pre-fix commit under the root, so the fix is absent from the copy's
history, and writes the fix and test patches into a separate grading copy no
agent session ever enters. `record_manifest` hashes every worktree file,
ignored paths included, before a run; `prove_untouched` recomputes the same
hashes after and fails the run on any byte difference. `cleanup_orphans`
deletes copies a killed run left behind, and `discard` deletes one copy,
refusing anything but a direct child of a marked root.

    python sandbox.py prepare --pool POOL --bug ID [--root DIR]
    python sandbox.py manifest --copy DIR
    python sandbox.py prove --copy DIR [--manifest FILE]
    python sandbox.py cleanup [--root DIR]
    python sandbox.py discard DIR [--root DIR]

Two rules keep the proof workable and are stated here for readers of this
file:

- Only the copy's own top-level `.git` directory is excluded from the
  manifest. Git rewrites its index on ordinary status calls, so hashing
  `.git` would fail every run, and git's change listing would miss bytes
  changed inside ignored paths and bytes changed and restored. The manifest
  therefore hashes the worktree itself, byte for byte, and never trusts
  `git status`; a `.git` folder nested anywhere else is project content and
  is hashed, and directory links are walked through, so a write that escapes
  the copy through a planted link fails the proof under the link's name.
- The per-copy progress file is excluded from the manifest. It is harness
  state, like `.git`, not project state: replay appends progress entries to
  it while the project's files must stay untouched.

`prepare` refuses a root inside any git work tree, a root with a `CLAUDE.md`
or `CLAUDE.local.md` in it or any folder above it, a bug id the pool does
not carry, a repository or patch field that is not text, and a pre-fix
commit that is not a full commit hash. These refusals happen before anything
is written.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# The overhead folder holds its own `sandbox.py` and `grade.py`. It goes last
# on the path, so it supplies `launch` and never shadows a real-bug module.
_OVERHEAD_DIR = Path(__file__).resolve().parent.parent / "overhead"
if str(_OVERHEAD_DIR) not in sys.path:
    sys.path.append(str(_OVERHEAD_DIR))

import launch  # noqa: E402

MARKER = ".compass-realbugs-copies"
PROGRESS_FILE = ".compass-realbugs-progress.jsonl"
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md")
DEFAULT_ROOT = (
    Path("D:/compass/compass-realbugs") if sys.platform == "win32" else Path("/var/tmp/compass-realbugs")
)
# The verifier's own marked root. Its startup sweep deletes every copy with
# no progress line yet, so it must never share a root with a replay, whose
# copies exist for a moment before their progress line is written.
VERIFY_ROOT = DEFAULT_ROOT.with_name(DEFAULT_ROOT.name + "-verify")
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")
FULL_COMMIT_HASH = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
_HASH_BLOCK = 64 * 1024


class Refused(Exception):
    """The operation was not carried out."""


class Touched(Exception):
    """The untouched proof found differences; the message names each changed file."""


@dataclass
class Prepared:
    """The two folders one prepared bug occupies under the marked root."""

    agent_copy: Path
    grading_copy: Path


def _same(left, right):
    return os.path.normcase(os.path.realpath(str(left))) == os.path.normcase(os.path.realpath(str(right)))


def _is_link(path):
    return os.path.islink(path) or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def _make_writable_and_retry(function, path, _error):
    os.chmod(path, stat.S_IRWXU if os.path.isdir(path) else stat.S_IWRITE)
    function(path)


def _remove_tree(path):
    """Delete a folder, including read-only files such as git objects."""
    shutil.rmtree(path, onexc=_make_writable_and_retry)


def _git(cwd, *args, check=True):
    """Run git in `cwd`; raise RuntimeError on failure when `check` is set."""
    try:
        done = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=launch.git_environment(), **launch.NO_WINDOW,
        )
    except OSError as error:
        raise RuntimeError(f"git cannot be run: {error}") from error
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(str(argument) for argument in args)} failed: {done.stderr.strip()}")
    return done


def _inside_git_work_tree(path):
    """True when `path` is a git work tree or a folder inside one."""
    probe = Path(os.path.abspath(path))
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    done = _git(probe, "rev-parse", "--is-inside-work-tree", check=False)
    return done.returncode == 0 and done.stdout.strip() == "true"


def _memory_file_above(root):
    """The first memory file in `root` or any folder above it, or None."""
    here = Path(os.path.abspath(root))
    for folder in (here, *here.parents):
        for name in MEMORY_FILES:
            if (folder / name).exists():
                return folder / name
    return None


def _read_pool(pool_path):
    """The pool rows, one JSON object per line; blank lines are skipped."""
    path = Path(pool_path)
    if not path.is_file():
        raise Refused(f"the pool {path} cannot be read")
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise Refused(f"the pool row {number} is not JSON: {error}") from error
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _safe_name(bug_id):
    """The bug id as a folder name, characters outside [A-Za-z0-9._-] replaced."""
    name = SAFE_NAME.sub("-", str(bug_id))
    return name or "bug"


def _clone_blind(source, pre_fix_commit, destination):
    """Make `destination` a repository whose history ends at the pre-fix commit.

    The fetch path gives a single-commit checkout and is the normal route.
    When the fetch transport cannot run, a bundle cut at the same commit is
    cloned instead; the bundle path needs `source` to be a local folder.
    Either way the copy keeps no remote, so nothing past the pre-fix commit is
    reachable from its history.
    """
    if _clone_via_fetch(source, pre_fix_commit, destination):
        return
    if destination.exists():
        _remove_tree(destination)
    if not source.is_dir():
        raise RuntimeError(f"the repository {source} cannot be fetched and is not a local folder to bundle")
    _clone_via_bundle(source, pre_fix_commit, destination)


def _clone_via_fetch(source, pre_fix_commit, destination):
    """True when the copy was made; False when the fetch transport is unusable.

    The copy checks files out with the bytes the commit holds: line-ending
    conversion is off in the copy, whatever the machine's git configuration
    says, so a patch written against the repository applies to it.
    """
    destination.mkdir(parents=True)
    try:
        _git(destination, "init", "-q")
        _git(destination, "config", "core.autocrlf", "false")
        _git(destination, "remote", "add", "origin", str(source))
        done = _git(destination, "fetch", "--depth", "1", "origin", pre_fix_commit, check=False)
        if done.returncode != 0:
            return False
        _git(destination, "checkout", "-q", "--detach", "FETCH_HEAD")
        _git(destination, "remote", "remove", "origin")
    except Exception:
        if destination.exists():
            _remove_tree(destination)
        raise
    return True


def _clone_via_bundle(source, pre_fix_commit, destination):
    """Clone through a bundle cut at the pre-fix commit, without a transport process.

    The bundle records one temporary branch in the source at the pre-fix
    commit, so its history ends there; the temporary branch is removed before
    anything else runs. The bundle file sits in a temporary folder beside the
    destination, which the finally clause deletes.
    """
    ref = f"refs/heads/realbugs-tmp-{secrets.token_hex(4)}"
    branch = ref.rsplit("/", 1)[-1]
    temp = destination.parent / (destination.name + ".bundle-tmp")
    if temp.exists():
        _remove_tree(temp)
    temp.mkdir()
    bundle = temp / "out.bundle"
    try:
        _git(source, "update-ref", ref, pre_fix_commit)
        try:
            _git(source, "bundle", "create", str(bundle), ref)
        finally:
            _git(source, "update-ref", "-d", ref, check=False)
        _git(
            destination.parent, "clone", "-q", "-c", "core.autocrlf=false",
            str(bundle), str(destination),
        )
        _git(destination, "checkout", "-q", branch)
        _git(destination, "remote", "remove", "origin")
        _git(destination, "branch", "-m", branch, "pre-fix")
    finally:
        _remove_tree(temp)


def prepare(pool_path, bug_id, root):
    """Clone `bug_id`'s row from `pool_path` at its pre-fix commit under `root`.

    Returns the agent-facing copy, a repository whose history ends at the
    pre-fix commit, and the grading copy holding the row's fix and test
    patches. Refuses, before touching the disk, a root inside any git work
    tree, a root with a memory file in or above it, a bug id the pool does
    not carry, a repository or patch field that is not text, and a pre-fix
    commit that is not a full commit hash.
    """
    root = Path(os.path.abspath(root))
    if _inside_git_work_tree(root):
        raise Refused(f"{root} is inside a git work tree")
    found = _memory_file_above(root)
    if found is not None:
        raise Refused(f"{found} would load into every session below {root}")
    row = next(
        (candidate for candidate in _read_pool(pool_path) if str(candidate.get("issue_id")) == str(bug_id)),
        None,
    )
    if row is None:
        raise Refused(f"the pool carries no bug {bug_id}")
    repository = row.get("repository")
    pre_fix_commit = row.get("pre_fix_commit")
    if not repository or not pre_fix_commit:
        raise Refused(f"the pool row for {bug_id} lacks its repository or pre-fix commit")
    if not isinstance(repository, str):
        raise Refused(f"the pool row for {bug_id} carries a repository that is not a text path")
    if not isinstance(pre_fix_commit, str) or FULL_COMMIT_HASH.fullmatch(pre_fix_commit) is None:
        raise Refused(f"the pool row for {bug_id} carries a pre-fix commit that is not a full hash")
    for name in ("fix_patch", "test_patch"):
        if not isinstance(row.get(name), str):
            raise Refused(f"the pool row for {bug_id} lacks a text {name}")
    source = Path(repository)
    if not source.is_absolute():
        source = Path(pool_path).resolve().parent / source
    source = source.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not (root / MARKER).is_file():
        (root / MARKER).write_text(
            "Copies under this folder are blind throwaway real-bug copies.\n", encoding="utf-8",
        )
    name = _safe_name(bug_id)
    agent_copy = root / name
    grading_copy = root / (name + "-grading")
    if agent_copy.exists() or grading_copy.exists():
        raise Refused(f"{agent_copy} or {grading_copy} already exists; run cleanup first")
    try:
        _clone_blind(source, str(pre_fix_commit), agent_copy)
        grading_copy.mkdir()
        (grading_copy / "fix.patch").write_text(row["fix_patch"], encoding="utf-8", newline="")
        (grading_copy / "test.patch").write_text(row["test_patch"], encoding="utf-8", newline="")
    except Exception:
        if agent_copy.exists():
            _remove_tree(agent_copy)
        if grading_copy.exists():
            _remove_tree(grading_copy)
        raise
    return Prepared(agent_copy=agent_copy, grading_copy=grading_copy)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(_HASH_BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def _worktree_hashes(copy):
    """{relative posix path: sha256 hex} for every worktree file, `.git` excluded.

    The walk reads the folder directly and never asks git which files it
    tracks, so ignored paths are covered. Only the copy's own top-level
    `.git` is excluded; the per-copy progress file is excluded too, as
    harness state. Directory links are walked through under a visited set of
    real paths, so a write that escapes the copy through a planted link still
    fails the proof, named under the link's own path.
    """
    copy = Path(copy)
    hashes = {}
    visited = set()

    def walk(folder, top):
        real = os.path.normcase(os.path.realpath(str(folder)))
        if real in visited:
            return
        visited.add(real)
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            return
        for entry in entries:
            if top and entry.name == ".git":
                continue
            relative = Path(entry.path).relative_to(copy)
            if relative.as_posix() == PROGRESS_FILE:
                continue
            if entry.is_file():
                hashes[relative.as_posix()] = _sha256_file(entry.path)
            elif entry.is_dir():
                walk(entry.path, False)

    walk(copy, True)
    return hashes


def _manifest_path(copy):
    """The manifest sibling path for a copy folder."""
    copy = Path(copy)
    return copy.parent / (copy.name + ".manifest.json")


def record_manifest(copy):
    """Record the per-file hash manifest of `copy` and return its path.

    The manifest is a sibling of the copy, so it never appears in the tree it
    describes.
    """
    copy = Path(copy)
    manifest = _manifest_path(copy)
    manifest.write_text(
        json.dumps({"copy": copy.name, "files": _worktree_hashes(copy)}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def prove_untouched(copy, manifest):
    """Raise Touched, naming each changed file, when `copy` differs from `manifest`."""
    copy = Path(copy)
    try:
        recorded = json.loads(Path(manifest).read_text(encoding="utf-8", errors="replace"))
    except ValueError as error:
        raise RuntimeError(f"the manifest {manifest} cannot be read: {error}") from error
    if not isinstance(recorded, dict):
        raise RuntimeError(f"the manifest {manifest} does not hold a JSON object")
    if recorded.get("copy") is not None and recorded["copy"] != copy.name:
        raise Touched(f"untouched proof failed: the manifest belongs to {recorded['copy']}, not {copy.name}")
    recorded = recorded.get("files", {})
    current = _worktree_hashes(copy)
    changed = []
    for relative in sorted(set(recorded) | set(current)):
        if relative not in recorded:
            changed.append(f"{relative} (added)")
        elif relative not in current:
            changed.append(f"{relative} (deleted)")
        elif current[relative] != recorded[relative]:
            changed.append(relative)
    if changed:
        raise Touched("untouched proof failed: " + ", ".join(changed))


def cleanup_orphans(root):
    """Delete every direct-child copy under `root` with no live progress entry.

    A copy is a folder with its own `.git` directory, a `.git` file (a gitdir
    pointer), or the nested worktree a killed copy leaves behind once its
    `.git` directory is gone: a folder holding at least one subfolder. A flat
    folder with no `.git` is not provably a copy and is kept, which keeps a
    stray folder safe and leaves a flat killed copy in place, since without
    git metadata nothing separates the two. Grading copies, named with the
    `-grading` suffix, are never swept. A live progress entry is at least one
    non-blank line in the per-copy progress file. Refuses a root without the
    marker before touching anything.
    """
    root = Path(os.path.abspath(root))
    if not (root / MARKER).is_file():
        raise Refused(f"{root} is not a marked root")
    for child in root.iterdir():
        if not child.is_dir() or _is_link(child):
            continue
        if child.name.endswith("-grading"):
            continue
        if not (child / ".git").exists() and not any(
            entry.is_dir() for entry in child.iterdir()
        ):
            continue
        progress = child / PROGRESS_FILE
        if progress.is_file() and any(
            line.strip() for line in progress.read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            continue
        _remove_tree(child)


def discard(path, *, root=None):
    """Delete `path`, acting on its real path, after it proves to be a copy.

    The real path must be a direct child of a folder carrying the marker; when
    `root` is given it must be that folder. Anything else is refused before
    the disk is touched, so a link at a plausible path cannot carry the delete
    somewhere the link does not own.
    """
    original = Path(os.path.abspath(path))
    resolved = Path(os.path.realpath(str(original)))
    parent = resolved.parent
    if root is not None and not _same(parent, root):
        raise Refused(f"{resolved} is not directly inside {root}")
    if not (parent / MARKER).is_file():
        raise Refused(f"{resolved} is not directly inside a marked root")
    if resolved.exists():
        _remove_tree(resolved)
    if _is_link(original) and original.exists():
        try:
            original.rmdir() if original.is_dir() else original.unlink()
        except OSError:
            pass


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="sandbox.py", description="Blind throwaway real-bug copies and their untouched proof.",
    )
    root_default = str(DEFAULT_ROOT)
    root_help = "marked root holding the copies"
    parser.add_argument("--root", default=root_default, help=root_help)
    verbs = parser.add_subparsers(dest="verb", required=True)
    prepare_parser = verbs.add_parser("prepare", help="clone a bug at its pre-fix commit and write the grading copy")
    prepare_parser.add_argument("--pool", required=True, help="pool JSONL written by pool.py")
    prepare_parser.add_argument("--bug", required=True, help="issue id of the row to prepare")
    prepare_parser.add_argument("--root", default=root_default, help=root_help)
    manifest = verbs.add_parser("manifest", help="record the per-file hash manifest of a copy")
    manifest.add_argument("--copy", required=True, help="the copy to hash")
    prove = verbs.add_parser("prove", help="verify a copy against its recorded manifest")
    prove.add_argument("--copy", required=True, help="the copy to verify")
    prove.add_argument("--manifest", default=None, help="manifest file (default: the sibling of the copy)")
    cleanup = verbs.add_parser("cleanup", help="delete copies with no live progress entry")
    cleanup.add_argument("--root", default=root_default, help=root_help)
    discard_parser = verbs.add_parser("discard", help="delete one copy inside the marked root")
    discard_parser.add_argument("path", help="the copy to delete")
    discard_parser.add_argument("--root", default=root_default, help=root_help)
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        if args.verb == "prepare":
            prepared = prepare(args.pool, args.bug, args.root)
            print(prepared.agent_copy)
            print(prepared.grading_copy)
        elif args.verb == "manifest":
            print(record_manifest(args.copy))
        elif args.verb == "prove":
            manifest = args.manifest or str(_manifest_path(args.copy))
            prove_untouched(args.copy, manifest)
            print(f"untouched: {args.copy}")
        elif args.verb == "cleanup":
            cleanup_orphans(args.root)
            print(f"cleaned orphans under {args.root}")
        else:
            discard(args.path, root=args.root)
            print(f"discarded {args.path}")
    except (Refused, Touched, OSError, RuntimeError) as error:
        print(f"sandbox: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
