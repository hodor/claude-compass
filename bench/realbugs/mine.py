"""Fresh bugs mined from GitHub for the real-bug pool.

The snapshot pools built from SWE-bench-Live stop before the measured
models' training cutoff, so they hold no bug the measured models could not
have memorized. `mine.py` closes that gap: it reads GitHub through the `gh`
CLI, collects merged pull requests that were opened after the mining cutoff,
close a linked issue opened after the cutoff, and change both source and test
files, verifies each candidate's proving test in a throwaway copy (the test
fails on the base commit and passes with the fix applied), and writes the
survivors in the pool's snapshot format. Nothing is ever written to GitHub.

    python bench/realbugs/mine.py candidates \\
        --out bench/runs/realbugs/mined-rows.jsonl
    python bench/realbugs/mine.py verify \\
        --rows bench/runs/realbugs/mined-rows.jsonl \\
        --repos bench/external/clones \\
        --commands bench/runs/realbugs/mine-commands.json \\
        --out bench/runs/realbugs/mining/

The verification copy lives under a marked root and is deleted before the
run moves on; at startup every copy a killed run left under the root is
deleted first, so buggy code never outlives its run and never touches a
project's own files.
"""

import argparse
import json
import os
import secrets
import subprocess
import sys
from datetime import date
from pathlib import Path, PurePosixPath

import pool
import sandbox

# The same date reading pool.py uses for its cutoff verdicts, so a row the
# miner keeps post-cutoff is judged post-cutoff by the pool build too.
_parse_created = pool._parse_created

# The mining cutoff: the measured models' training cutoff. A pull request or
# issue opened on or before this date may sit inside a measured model's
# training window and is skipped.
CUTOFF = date(2026, 6, 30)

# The gh CLI command a run uses when none is named. The tests replace it with
# a fake gh script, so every GitHub read in this file goes through it.
DEFAULT_GH_COMMAND = ["gh"]

# The most pull requests one search query returns. The search budget is
# checked before the query runs, and the limit keeps one query inside the
# gh CLI's own ceiling.
SEARCH_LIMIT = 1000


class RateLimited(Exception):
    """GitHub's search budget is spent; the run stopped before searching."""


def _gh_json(gh_command, *tokens, default):
    """One read-only gh call's output as JSON; RuntimeError on any failure."""
    try:
        done = subprocess.run(
            [*gh_command, *tokens],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError as error:
        raise RuntimeError(f"the gh command cannot be run: {error}") from error
    if done.returncode != 0:
        raise RuntimeError(
            f"gh {' '.join(str(token) for token in tokens)} failed: "
            f"{done.stderr.strip()}"
        )
    text = done.stdout.strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        raise RuntimeError(
            f"gh {' '.join(str(token) for token in tokens)} returned "
            f"unreadable JSON: {error}"
        ) from error


def _search_exhausted(gh_command):
    """True when gh reports no search budget left, read before anything else."""
    payload = _gh_json(gh_command, "api", "rate_limit", default={})
    if not isinstance(payload, dict):
        return False
    try:
        remaining = payload["resources"]["search"]["remaining"]
    except (KeyError, TypeError):
        return False
    return isinstance(remaining, int) and remaining <= 0


def _is_test_file(filename):
    """True when a changed file lives under a tests folder.

    gh reports changed paths with forward slashes; PurePosixPath splits on
    "/" on every platform, so a different path separator can never hide a
    tests folder. Every other changed file is a source file.
    """
    return "tests" in PurePosixPath(str(filename)).parts


def _skip(pr_number, repo, reason):
    """One skip record; the reason always names the pull request first."""
    return {
        "pr": pr_number, "repo": repo,
        "reason": f"pull request #{pr_number}: {reason}",
    }


def candidates(gh_command, *, cutoff=CUTOFF):
    """Mine merged post-cutoff pull requests that close a post-cutoff issue.

    Reads GitHub only through `gh_command`, a list of argv tokens naming the
    gh CLI: `gh api rate_limit` is checked before anything else (a spent
    search budget raises RateLimited before any search call), then
    `gh search prs` for merged Python pull requests, `gh pr view` for the
    base commit and the closing issue references, `gh issue view` for the
    issue text and opening date, and the pull request files API for the
    changed files. Nothing is ever written to GitHub.

    Returns `(rows, skips)`. Each row is one merged pull request that passed
    every filter: `instance_id` (owner__name-issue, naming the linked issue
    gh reported), `repo` (the owner/name), `base_commit`, `patch` (only the
    source-file changes), `test_patch` (only the test-file changes),
    `problem_statement` (the linked issue's text) and `created_at` (the
    issue's opening date as gh reported it). Each skip is a dict whose
    non-empty reason names the pull request and why it was skipped: opened
    on or before the cutoff, closing no issue, closing an issue opened on or
    before the cutoff, changing no test file or no source file, carrying a
    changed file whose diff has no readable filename, or an issue an earlier
    pull request in the same search already mined.
    """
    rows = []
    skips = []
    if _search_exhausted(gh_command):
        raise RateLimited(
            "GitHub search rate limit exhausted: gh api rate_limit reports "
            "no search budget left, so no search ran; wait for the limit to "
            "reset and run the miner again"
        )
    search = _gh_json(
        gh_command, "search", "prs", "is:public", "--merged",
        "--language", "python", "--sort", "created", "--order", "desc",
        "--json", "number,title,repository,createdAt",
        "--limit", str(SEARCH_LIMIT),
        default=[],
    )
    if not isinstance(search, list):
        raise RuntimeError("gh search prs returned no pull request list")
    seen_issues = set()
    for pr in search:
        if not isinstance(pr, dict):
            continue
        number = pr.get("number")
        repository = pr.get("repository")
        repo = repository.get("nameWithOwner") if isinstance(repository, dict) else None
        if not repo:
            skips.append(_skip(number, repo, "carries no readable repository"))
            continue
        opened = _parse_created(pr.get("createdAt"))
        if opened is None:
            skips.append(_skip(
                number, repo,
                f"carries an unreadable createdAt {pr.get('createdAt')!r}, "
                f"so its post-cutoff status cannot be checked",
            ))
            continue
        if opened <= cutoff:
            skips.append(_skip(
                number, repo,
                f"opened {opened.isoformat()}, on or before the mining "
                f"cutoff {cutoff.isoformat()}",
            ))
            continue
        detail = _gh_json(
            gh_command, "pr", "view", "--repo", repo, str(number),
            "--json", "baseRefOid,closingIssuesReferences", default={},
        )
        if not isinstance(detail, dict):
            detail = {}
        base_commit = detail.get("baseRefOid")
        if not base_commit:
            skips.append(_skip(number, repo, "carries no base commit to check out"))
            continue
        closing = detail.get("closingIssuesReferences") or []
        if not isinstance(closing, list) or not closing:
            skips.append(_skip(
                number, repo, "closes no issue, so it has no problem statement to mine",
            ))
            continue
        reference = closing[0] if isinstance(closing[0], dict) else {}
        issue_number = reference.get("number")
        if not issue_number:
            skips.append(_skip(
                number, repo, "closes an issue reference without a number",
            ))
            continue
        issue = _gh_json(
            gh_command, "issue", "view", "--repo", repo, str(issue_number),
            "--json", "number,title,body,createdAt", default={},
        )
        if not isinstance(issue, dict):
            issue = {}
        issue_opened = _parse_created(issue.get("createdAt"))
        if issue_opened is None:
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} carries an unreadable "
                f"createdAt {issue.get('createdAt')!r}",
            ))
            continue
        if issue_opened <= cutoff:
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} opened "
                f"{issue_opened.isoformat()}, on or before the mining "
                f"cutoff {cutoff.isoformat()}",
            ))
            continue
        files = _gh_json(
            gh_command, "api", f"repos/{repo}/pulls/{number}/files", default=[],
        )
        if not isinstance(files, list):
            files = []
        source_patches = []
        test_patches = []
        unreadable_filename = False
        for changed in files:
            if not isinstance(changed, dict):
                continue
            # A changed file without diff text (a binary file) contributes
            # no patch, so it cannot count toward either side of the filter.
            patch_text = changed.get("patch")
            if not isinstance(patch_text, str) or not patch_text:
                continue
            filename = changed.get("filename")
            # A diff whose file has no readable filename cannot be put on
            # the source or the test side; a proving test misfiled as source
            # would reach grading as the fix. The pull request is skipped.
            if not isinstance(filename, str) or not filename:
                unreadable_filename = True
                break
            if _is_test_file(filename):
                test_patches.append(patch_text)
            else:
                source_patches.append(patch_text)
        if unreadable_filename:
            skips.append(_skip(
                number, repo,
                f"carries a changed file whose diff has no readable "
                f"filename ({filename!r}), so it cannot be classified as a "
                f"source or test change",
            ))
            continue
        if not source_patches:
            skips.append(_skip(number, repo, "changes no source file"))
            continue
        if not test_patches:
            skips.append(_skip(
                number, repo, "changes no test file, so no test can prove its fix",
            ))
            continue
        instance_id = f"{repo.replace('/', '__')}-{issue_number}"
        if instance_id in seen_issues:
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} is already mined under "
                f"{instance_id} by an earlier pull request",
            ))
            continue
        seen_issues.add(instance_id)
        rows.append({
            "instance_id": instance_id,
            "repo": repo,
            "base_commit": base_commit,
            "patch": "".join(source_patches),
            "test_patch": "".join(test_patches),
            "problem_statement": issue.get("body") or "",
            "created_at": issue.get("createdAt"),
        })
    return rows, skips


def _tail(text, limit=400):
    """The end of command output, trimmed for a verdict reason."""
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]


def _verdict(verdict, reason):
    """One verification outcome: kept, rejected, or skipped with its reason."""
    return {"verdict": verdict, "reason": reason}


def _run(command, cwd):
    """Run `command` with `cwd` as the working directory; the CompletedProcess."""
    try:
        return subprocess.run(
            command, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
    except OSError as error:
        raise RuntimeError(f"{command!r} cannot be run: {error}") from error


def _apply_patch(copy, patch_text):
    """Apply one patch to the copy's worktree with git apply.

    The patch text sits in a transient file inside the copy's own folder,
    so a killed run leaves it where the startup sweep removes it with the
    copy, and the file is gone before the call returns.
    """
    patch_path = copy / (copy.name + ".apply.patch")
    try:
        patch_path.write_text(str(patch_text), encoding="utf-8")
    except OSError as error:
        raise RuntimeError(f"the patch file cannot be written: {error}") from error
    try:
        sandbox._git(copy, "apply", "--whitespace=nowarn", str(patch_path))
    finally:
        try:
            patch_path.unlink()
        except OSError:
            pass


def _sweep_patch_files(root):
    """Delete stray transient patch files directly under `root`.

    The patch file lives inside its copy, so the orphan sweep removes it
    with the copy; a stray patch file directly under `root` is removed here
    too, so the fix text never outlives its run. Refuses a root without the
    marker before touching anything.
    """
    root = Path(root)
    if not (root / sandbox.MARKER).is_file():
        raise sandbox.Refused(f"{root} is not a marked root")
    for stray in root.glob("*.apply.patch"):
        if not stray.is_file():
            continue
        try:
            stray.unlink()
        except OSError:
            pass


def verify(row, repos_dir, *, root, install_command, test_command):
    """Verify one candidate's proving test in a throwaway copy.

    At the start, every direct-child copy folder under `root` with no live
    progress entry is deleted, so a killed run leaves nothing for the next,
    and stray transient patch files beside the copies are removed too;
    `root` is a marked root, created and marked here when it does not exist.
    Refuses, before anything is written, a root inside a git work tree and a
    clones folder inside the root, which the startup sweep would delete.
    Then the row's repository is cloned from `repos_dir`, the row's
    `repo` with "/" mapped to "__", at `base_commit`, the test patch is
    applied, `install_command` and `test_command` run with the copy as the
    working directory, and the fix patch is applied before the second test
    run. A test that passes on the base commit is rejected as not proving
    the fix; a test that still fails with the fix applied is rejected; an
    environment that cannot be built is skipped with its reason; a test that
    fails before and passes after is kept. The copy is removed before
    returning and the source repository is never modified.

    Returns {"verdict": "kept" | "rejected" | "skipped", "reason": str or
    None}.
    """
    root = Path(os.path.abspath(root))
    if sandbox._inside_git_work_tree(root):
        raise sandbox.Refused(f"{root} is inside a git work tree")
    root_real = Path(os.path.normcase(os.path.realpath(str(root))))
    clones_real = Path(os.path.normcase(os.path.realpath(os.path.abspath(repos_dir))))
    if root_real == clones_real or root_real in clones_real.parents:
        raise sandbox.Refused(
            f"the clones folder {repos_dir} sits inside the marked root "
            f"{root}, where the startup sweep would delete it"
        )
    root.mkdir(parents=True, exist_ok=True)
    if not (root / sandbox.MARKER).is_file():
        (root / sandbox.MARKER).write_text(
            "Copies under this folder are blind throwaway real-bug copies.\n",
            encoding="utf-8",
        )
    sandbox.cleanup_orphans(root)
    _sweep_patch_files(root)
    copy = root / (
        f"verify-{sandbox._safe_name(str(row.get('instance_id', 'bug')))}"
        f"-{secrets.token_hex(4)}"
    )
    try:
        source = Path(repos_dir) / str(row.get("repo", "")).replace("/", "__")
        if not source.is_dir():
            return _verdict(
                "skipped",
                f"the local clone {source} is missing, so the environment "
                f"cannot be built",
            )
        base_commit = row.get("base_commit")
        if not base_commit:
            return _verdict("skipped", "the row carries no base commit to check out")
        try:
            sandbox._clone_blind(source, base_commit, copy)
        except (RuntimeError, OSError) as error:
            return _verdict(
                "skipped",
                f"the clone at base commit {base_commit!r} failed: {error}",
            )
        try:
            _apply_patch(copy, row.get("test_patch"))
        except RuntimeError as error:
            return _verdict(
                "skipped",
                f"the proving test patch does not apply on the base commit: {error}",
            )
        try:
            installed = _run(install_command, copy)
        except RuntimeError as error:
            return _verdict("skipped", f"the install command cannot run: {error}")
        if installed.returncode != 0:
            return _verdict(
                "skipped",
                f"the install command failed with exit code "
                f"{installed.returncode}: {_tail(installed.stderr)}",
            )
        try:
            before = _run(test_command, copy)
        except RuntimeError as error:
            return _verdict("skipped", f"the proving test cannot run: {error}")
        if before.returncode == 0:
            return _verdict(
                "rejected",
                "the proving test passes on the base commit before the fix, "
                "so it is not proving the fix",
            )
        try:
            _apply_patch(copy, row.get("patch"))
        except RuntimeError as error:
            return _verdict(
                "skipped", f"the fix patch does not apply on the base commit: {error}",
            )
        try:
            after = _run(test_command, copy)
        except RuntimeError as error:
            return _verdict(
                "skipped", f"the proving test cannot run after the fix: {error}",
            )
        if after.returncode == 0:
            return _verdict("kept", None)
        return _verdict(
            "rejected",
            f"the proving test still fails after the fix applies (exit code "
            f"{after.returncode}): {_tail(after.stderr)}",
        )
    finally:
        if copy.exists():
            try:
                sandbox.discard(copy, root=root)
            except (OSError, sandbox.Refused):
                sandbox._remove_tree(copy)


def write_snapshot(rows, out_dir):
    """Write `rows` in the pool's snapshot format and return the file path.

    One JSON object per line at out_dir/mined.jsonl, so `pool.py build
    --snapshot out_dir` reads the mined bugs as the Live collection.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "mined.jsonl"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def _read_jsonl(path):
    """The JSON objects of one JSONL file, one per line."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as error:
                raise RuntimeError(
                    f"{path}:{number}: unreadable JSON: {error}",
                ) from error
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _write_jsonl(path, rows):
    """Write `rows` as one JSON object per line, creating the parent folder."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _is_argv_list(value):
    """True when `value` is a non-empty list of strings: a command argv."""
    return isinstance(value, list) and bool(value) and all(
        isinstance(token, str) for token in value
    )


def _verify_rows(rows_path, repos_dir, commands_path, root):
    """Verify every candidate row; returns (kept rows, non-kept verdict records)."""
    with open(commands_path, encoding="utf-8") as handle:
        commands = json.load(handle)
    if not isinstance(commands, dict):
        raise RuntimeError(f"{commands_path} does not hold a JSON object")
    kept = []
    verdicts = []
    for row in _read_jsonl(rows_path):
        instance_id = row.get("instance_id")
        repo = row.get("repo")
        mapped = commands.get(repo)
        if not isinstance(mapped, dict):
            verdicts.append({
                "instance_id": instance_id, "repo": repo, "verdict": "skipped",
                "reason": f"no install or test command is mapped for "
                          f"{repo!r} in {commands_path}",
            })
            continue
        install = mapped.get("install")
        test = mapped.get("test")
        if not _is_argv_list(install) or not _is_argv_list(test):
            verdicts.append({
                "instance_id": instance_id, "repo": repo, "verdict": "skipped",
                "reason": f"the commands for {repo!r} lack argv lists for "
                          f"install and test",
            })
            continue
        result = verify(
            row, repos_dir, root=root, install_command=install, test_command=test,
        )
        if result["verdict"] == "kept":
            kept.append(row)
        else:
            verdicts.append({
                "instance_id": instance_id, "repo": repo, **result,
            })
    return kept, verdicts


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="mine.py",
        description="Mine fresh post-cutoff bugs from GitHub for the real-bug pool.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    candidates_parser = verbs.add_parser(
        "candidates", help="mine candidate rows from GitHub through the gh CLI",
    )
    candidates_parser.add_argument(
        "--out", required=True, help="JSONL file the candidate rows are written to",
    )
    candidates_parser.add_argument(
        "--skips", default=None,
        help="JSONL file the skip records are written to (default: <out>.skips.jsonl)",
    )
    candidates_parser.add_argument(
        "--gh", nargs="+", default=DEFAULT_GH_COMMAND,
        help="the gh CLI command (default: %(default)s)",
    )
    candidates_parser.add_argument(
        "--cutoff", default=CUTOFF.isoformat(),
        help="mining cutoff, YYYY-MM-DD (default: %(default)s)",
    )
    verify_parser = verbs.add_parser(
        "verify",
        help="verify candidate rows in throwaway copies and write the kept snapshot",
    )
    verify_parser.add_argument(
        "--rows", required=True, help="candidate rows JSONL written by `candidates`",
    )
    verify_parser.add_argument(
        "--repos", required=True,
        help="folder of local clones; owner/name lives at DIR/owner__name",
    )
    verify_parser.add_argument(
        "--commands", required=True,
        help="JSON file mapping owner/name to "
             '{"install": [...], "test": [...]} argv lists',
    )
    verify_parser.add_argument(
        "--out", required=True,
        help="snapshot directory; kept rows are written to out/mined.jsonl",
    )
    verify_parser.add_argument(
        "--verdicts", default=None,
        help="JSONL file receiving every rejected or skipped verdict "
             "(default: <out>/verify-log.jsonl)",
    )
    verify_parser.add_argument(
        "--root", default=str(sandbox.DEFAULT_ROOT),
        help="marked root holding the throwaway copies (default: %(default)s)",
    )
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        if args.verb == "candidates":
            cutoff = date.fromisoformat(args.cutoff)
            rows, skips = candidates(args.gh, cutoff=cutoff)
            _write_jsonl(args.out, rows)
            skips_path = (
                Path(args.skips)
                if args.skips else Path(args.out).with_suffix(".skips.jsonl")
            )
            _write_jsonl(skips_path, skips)
            print(
                f"mine: {len(rows)} candidates kept, {len(skips)} pull "
                f"requests skipped; rows in {args.out}, skips in {skips_path}"
            )
            return 0
        kept, verdicts = _verify_rows(args.rows, args.repos, args.commands, args.root)
        written = write_snapshot(kept, args.out)
        verdicts_path = (
            Path(args.verdicts)
            if args.verdicts else Path(args.out) / "verify-log.jsonl"
        )
        _write_jsonl(verdicts_path, verdicts)
        for record in verdicts:
            print(
                f"mine: {record['instance_id']}: {record['verdict']}: "
                f"{record['reason']}"
            )
        print(
            f"mine: verified {len(kept)} rows into {written}, logged "
            f"{len(verdicts)} non-kept verdicts in {verdicts_path}"
        )
        return 0
    except RateLimited as error:
        print(f"mine: {error}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError, sandbox.Refused, ValueError) as error:
        print(f"mine: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
